"""v3 slipper batch ingest and real-time query (source: slipper/replay).

Scope: POST /ingest/batch and GET /elders/{id}/live only.
No DB schema changes, no long-term baseline learning, no fabricated steps.
Synthetic tests are kept separate from real device data.
"""
from __future__ import annotations

import bisect
import copy
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any

from psycopg.types.json import Jsonb

from app.core.auth import verify_device_key
from app.core.consent import has_consent
from app.core.errors import ApiError
from app.core.time import iso

logger = logging.getLogger(__name__)

SAMPLE_HZ = 50
MAX_SAMPLES = 60
MAX_EVENTS_PER_BATCH = 24
LIVE_WINDOW_S = 10
LIVE_OUTPUT_HZ = 25
BUFFER_SECONDS = 60
FRESH_SECONDS = 3
SIGNAL_MAX_LATENESS_MS = 10_000
NTP_FUTURE_SKEW_MS = 10_000
GAP_RESET_MS = 200
MIN_STANCE_MS = 100
MAX_STANCE_MS = 3000
MIN_STRIDE_MS = 400
MAX_STRIDE_MS = 3000
EVENT_TYPES = {"heel_strike", "ball_load", "toe_off"}
INT16_MIN = -32768
INT16_MAX = 32767
FSR_MIN = 0
FSR_MAX = 4095
ACCESS_LOG_INTERVAL_MS = 60_000
SATURATION_RATIO_HIGH = 0.10
CLOCK_SYNC_MAX_SKEW_MS = 1_000
EXPECTED_ROWS_PER_BATCH = SAMPLE_HZ
MIN_BILATERAL_STEPS = 2

_LOCK = threading.RLock()
_BUFFERS: dict[tuple[int, str, str], list[dict[str, Any]]] = {}
_GAIT_STATE: dict[tuple[int, str, str], dict[str, Any]] = {}
_QUALITY_STATE: dict[tuple[int, str, str], dict[str, Any]] = {}
_CLOCK_OFFSETS: dict[tuple[str, int], int] = {}
_LAST_RECEIVED_MS: dict[tuple[int, str], int] = {}
_LIVE_ACCESS_LOG_MS: dict[tuple[int, int], int] = {}


def _now_ms() -> int:
    return int(time.time() * 1000)


def _ts(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _invalid(field: str, message: str = "입력값이 올바르지 않습니다") -> None:
    raise ApiError("VALIDATION", message, {"field": field})


def reset_memory_state() -> None:
    """Test helper: clear in-memory recent buffers, clock offsets and gait state."""
    with _LOCK:
        _BUFFERS.clear()
        _GAIT_STATE.clear()
        _QUALITY_STATE.clear()
        _CLOCK_OFFSETS.clear()
        _LAST_RECEIVED_MS.clear()
        _LIVE_ACCESS_LOG_MS.clear()


def _validate_batch(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        _invalid("body")
    device_id = body.get("device_id")
    if not isinstance(device_id, str) or not device_id.strip() or len(device_id) > 64:
        _invalid("device_id")
    side = body.get("side")
    if side not in ("L", "R"):
        _invalid("side")
    fw = body.get("fw", "")
    if not isinstance(fw, str) or len(fw) > 64:
        _invalid("fw")
    boot = body.get("boot")
    if not _is_int(boot) or boot < 0 or boot > 2**63 - 1:
        _invalid("boot")
    if body.get("hz") != SAMPLE_HZ or not _is_int(body.get("hz")):
        _invalid("hz")
    seq = body.get("seq")
    if not _is_int(seq) or seq < 1:
        _invalid("seq")
    t0_ms = body.get("t0_ms")
    if not _is_int(t0_ms) or t0_ms < 0:
        _invalid("t0_ms")
    clock = body.get("clock")
    if clock not in ("ntp", "uptime"):
        _invalid("clock")
    rssi = body.get("rssi", 0)
    if not _is_int(rssi) or not (-200 <= rssi <= 100):
        _invalid("rssi")

    samples = body.get("samples")
    if not isinstance(samples, list) or not (1 <= len(samples) <= MAX_SAMPLES):
        _invalid("samples")
    normalized_samples: list[list[Any]] = []
    previous_t = -1
    for row in samples:
        if not isinstance(row, list) or len(row) != 9:
            _invalid("samples")
        t = row[0]
        if not _is_int(t) or not (0 <= t <= 1999) or t < previous_t:
            _invalid("samples")
        previous_t = t
        imu = row[1:7]
        if all(v is None for v in imu):
            imu_clean: list[Any] = [None] * 6
        elif all(_is_int(v) and INT16_MIN <= v <= INT16_MAX for v in imu):
            imu_clean = list(imu)
        else:
            # Never coerce missing IMU rows to 0; mixed null rows are invalid.
            _invalid("samples")
        heel, ball = row[7], row[8]
        if not (_is_int(heel) and FSR_MIN <= heel <= FSR_MAX):
            _invalid("samples")
        if not (_is_int(ball) and FSR_MIN <= ball <= FSR_MAX):
            _invalid("samples")
        normalized_samples.append([t, *imu_clean, heel, ball])

    events = body.get("events", [])
    if not isinstance(events, list) or len(events) > MAX_EVENTS_PER_BATCH:
        _invalid("events")
    normalized_events = []
    for item in events:
        if not isinstance(item, dict):
            _invalid("events")
        kind = item.get("type")
        t = item.get("t")
        if kind not in EVENT_TYPES or not _is_int(t) or not (0 <= t <= 1999):
            _invalid("events")
        normalized_events.append({"type": kind, "t": t})

    minute = body.get("minute")
    normalized_minute = None
    if minute is not None:
        if not isinstance(minute, dict):
            _invalid("minute")
        start_ms = minute.get("start_ms")
        steps = minute.get("steps")
        still_s = minute.get("still_s")
        worn = minute.get("worn")
        if not _is_int(start_ms) or start_ms < 0:
            _invalid("minute")
        if not _is_int(steps) or steps < 0:
            _invalid("minute")
        if not _is_int(still_s) or not (0 <= still_s <= 60):
            _invalid("minute")
        if not isinstance(worn, bool):
            _invalid("minute")
        normalized_minute = {"start_ms": start_ms, "steps": steps, "still_s": still_s, "worn": worn}

    alert = body.get("alert")
    normalized_alert = None
    if alert is not None:
        if not isinstance(alert, dict) or alert.get("type") != "no_motion":
            _invalid("alert")
        still_s = alert.get("still_s")
        if not _is_int(still_s) or still_s < 0:
            _invalid("alert")
        normalized_alert = {"type": "no_motion", "still_s": still_s}

    return {
        "device_id": device_id.strip(),
        "side": side,
        "fw": fw,
        "boot": boot,
        "hz": SAMPLE_HZ,
        "seq": seq,
        "t0_ms": t0_ms,
        "clock": clock,
        "rssi": rssi,
        "samples": normalized_samples,
        "events": normalized_events,
        "minute": normalized_minute,
        "alert": normalized_alert,
    }


def _align_times(raw: dict[str, Any], received_ms: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return a copy whose t0_ms/minute.start_ms are server epoch ms, plus clock metadata."""
    last_t = int(raw["samples"][-1][0])
    raw_t0 = int(raw["t0_ms"])
    clock = raw["clock"]
    future_skew = clock == "ntp" and raw_t0 > received_ms + NTP_FUTURE_SKEW_MS
    use_uptime = clock == "uptime" or future_skew
    clock_anomaly = bool(future_skew)
    anomaly_reason = "ntp_timestamp_more_than_10s_ahead_of_server" if future_skew else None
    offset = 0
    if clock == "uptime":
        diff = received_ms - (raw_t0 + last_t)
        key = (raw["device_id"], int(raw["boot"]))
        with _LOCK:
            previous = _CLOCK_OFFSETS.get(key)
            offset = diff if previous is None or diff < previous else previous
            _CLOCK_OFFSETS[key] = offset
    elif future_skew:
        # Do not poison the uptime offset table with a huge epoch-sized raw_t0.
        offset = (received_ms - last_t) - raw_t0
    adjusted = dict(raw)
    adjusted["t0_ms"] = raw_t0 + offset
    if raw["minute"] is not None:
        minute = dict(raw["minute"])
        minute["start_ms"] = int(minute["start_ms"]) + offset
        adjusted["minute"] = minute
    sample_end_ms = int(adjusted["t0_ms"]) + last_t
    effective_clock = "uptime" if use_uptime else "ntp"
    if effective_clock == "ntp" and abs(sample_end_ms - received_ms) > NTP_FUTURE_SKEW_MS:
        clock_anomaly = True
        anomaly_reason = "ntp_sample_time_more_than_10s_from_server_receive_time"
    meta = {
        "raw_clock": clock,
        "effective_clock": effective_clock,
        "clock_anomaly": clock_anomaly,
        "clock_anomaly_reason": anomaly_reason,
        "time_shift_ms": int(offset),
        "raw_t0_ms": raw_t0,
        "adjusted_t0_ms": int(adjusted["t0_ms"]),
        "sample_end_ms": sample_end_ms,
    }
    return adjusted, meta


def _make_rows(elder_id: int, side: str, source: str, batch: dict[str, Any]) -> list[dict[str, Any]]:
    t0 = int(batch["t0_ms"])
    rows = []
    for sample in batch["samples"]:
        t = int(sample[0])
        rows.append(
            {
                "t_ms": t0 + t,
                "ax": sample[1],
                "ay": sample[2],
                "az": sample[3],
                "gx": sample[4],
                "gy": sample[5],
                "gz": sample[6],
                "heel": sample[7],
                "ball": sample[8],
            }
        )
    return rows


def _put_rows(elder_id: int, source: str, side: str, rows: list[dict[str, Any]], now_ms: int) -> None:
    cutoff = now_ms - BUFFER_SECONDS * 1000
    key = (elder_id, source, side)
    with _LOCK:
        buf = _BUFFERS.setdefault(key, [])
        for row in rows:
            ts = int(row["t_ms"])
            if ts < cutoff:
                continue
            idx = bisect.bisect_left(buf, ts, key=lambda item: item["t_ms"])
            if idx < len(buf) and buf[idx]["t_ms"] == ts:
                continue
            buf.insert(idx, dict(row))
        while buf and buf[0]["t_ms"] < cutoff:
            buf.pop(0)


def _snapshot_rows(elder_id: int, source: str, side: str, cutoff_ms: int, now_ms: int) -> list[dict[str, Any]]:
    key = (elder_id, source, side)
    with _LOCK:
        buf = _BUFFERS.get(key)
        if not buf:
            return []
        prune = now_ms - BUFFER_SECONDS * 1000
        while buf and buf[0]["t_ms"] < prune:
            buf.pop(0)
        start = bisect.bisect_left(buf, cutoff_ms, key=lambda item: item["t_ms"])
        return [dict(row) for row in buf[start:]]


def _clear_buffers(elder_id: int, source: str | None = None) -> None:
    with _LOCK:
        for key in [k for k in _BUFFERS if k[0] == elder_id and (source is None or k[1] == source)]:
            _BUFFERS.pop(key, None)


def recent_raw(elder_id: int, source: str, seconds: int) -> dict[str, Any]:
    now_ms = _now_ms()
    cutoff = now_ms - max(0, int(seconds)) * 1000
    out: dict[str, Any] = {}
    for side in ("L", "R"):
        rows = _snapshot_rows(elder_id, source, side, cutoff, now_ms)
        out[side] = [
            {
                "t_ms": row["t_ms"],
                "ax": row["ax"],
                "ay": row["ay"],
                "az": row["az"],
                "gx": row["gx"],
                "gy": row["gy"],
                "gz": row["gz"],
                "heel": row["heel"],
                "ball": row["ball"],
            }
            for row in rows
        ]
    return out


def recent_fsr(elder_id: int, source: str, seconds: int) -> dict[str, Any]:
    now_ms = _now_ms()
    cutoff = now_ms - max(0, int(seconds)) * 1000
    fresh_cutoff = now_ms - FRESH_SECONDS * 1000
    out: dict[str, Any] = {}
    for side in ("L", "R"):
        key = (elder_id, source, side)
        with _LOCK:
            buf = _BUFFERS.get(key) or []
            latest = buf[-1]["t_ms"] if buf else None
        if latest is None or latest < fresh_cutoff:
            out[side] = None
            continue
        rows = _snapshot_rows(elder_id, source, side, cutoff, now_ms)
        if not rows:
            out[side] = None
            continue
        out[side] = {
            "heel": [row["heel"] for row in rows],
            "ball": [row["ball"] for row in rows],
        }
    return out


def _new_state() -> dict[str, Any]:
    return {
        "boot": None,
        "last_start_ms": None,
        "last_end_ms": None,
        "open": None,
        "prev_heel_ms": None,
    }


def _peak(values: list[Any]) -> int | None:
    present = [int(v) for v in values if v is not None]
    return max(present) if present else None


def process_batch(conn: Any, elder_id: int, side: str, batch: dict[str, Any], source: str) -> dict[str, Any]:
    """Convert an epoch-aligned batch into step_cycles and minute_stats.

    Does not write gait_batches or devices. Replay uses the same function with source='replay'.
    Returns processing metadata used only for live-quality diagnostics.
    """
    if source not in ("slipper", "replay"):
        raise ValueError("unsupported source")
    if side not in ("L", "R"):
        raise ValueError("unsupported side")
    now_ms = _now_ms()
    t0 = int(batch["t0_ms"])
    samples = batch["samples"]
    last_t = int(samples[-1][0])
    batch_end = t0 + last_t
    events = sorted(batch.get("events") or [], key=lambda item: int(item["t"]))
    boot = batch.get("boot")
    key = (elder_id, side, source)
    created_steps = 0
    discarded_steps = 0
    gap_reset = False
    reboot = False
    out_of_order = False

    with _LOCK:
        state = _GAIT_STATE.get(key)
        if state is None:
            state = _new_state()
            _GAIT_STATE[key] = state

        reboot = boot is not None and state["boot"] is not None and int(boot) != state["boot"]
        if reboot:
            state["last_start_ms"] = None
            state["last_end_ms"] = None
            state["open"] = None
            state["prev_heel_ms"] = None
            _BUFFERS.pop(key, None)

        out_of_order = state["last_start_ms"] is not None and t0 < state["last_start_ms"]
        if not out_of_order:
            gap_reset = state["last_end_ms"] is not None and t0 - state["last_end_ms"] > GAP_RESET_MS
            if gap_reset:
                state["open"] = None
                state["prev_heel_ms"] = None

            rows = _make_rows(elder_id, side, source, batch)
            _put_rows(elder_id, source, side, rows, now_ms)

            for event in events:
                kind = event["type"]
                event_ms = t0 + int(event["t"])
                if kind == "heel_strike":
                    state["open"] = {
                        "heel_ms": event_ms,
                        "ball_ms": None,
                        "prev_heel_ms": state["prev_heel_ms"],
                        "peak_heel": None,
                        "peak_ball": None,
                    }
                    state["prev_heel_ms"] = event_ms
                elif kind == "ball_load":
                    opened = state["open"]
                    if opened is not None and opened["ball_ms"] is None:
                        opened["ball_ms"] = event_ms
                elif kind == "toe_off":
                    opened = state["open"]
                    if opened is None:
                        # Ball-first step without heel_strike: never carry an older heel.
                        state["prev_heel_ms"] = None
                        continue
                    state["open"] = None
                    heel_ms = int(opened["heel_ms"])
                    ball_ms = opened["ball_ms"]
                    stance_ms = event_ms - heel_ms
                    if MIN_STANCE_MS <= stance_ms <= MAX_STANCE_MS:
                        prev_heel = opened["prev_heel_ms"]
                        stride_ms = None
                        if prev_heel is not None:
                            candidate = heel_ms - int(prev_heel)
                            if MIN_STRIDE_MS <= candidate <= MAX_STRIDE_MS:
                                stride_ms = candidate
                        heel_to_ball_ms = None
                        if ball_ms is not None:
                            candidate_h2b = int(ball_ms) - heel_ms
                            if candidate_h2b >= 0:
                                heel_to_ball_ms = candidate_h2b
                        interval = [
                            row
                            for row in rows
                            if heel_ms <= row["t_ms"] <= event_ms
                        ]
                        peak_heel = _peak([opened["peak_heel"], *[r["heel"] for r in interval]])
                        peak_ball = _peak([opened["peak_ball"], *[r["ball"] for r in interval]])
                        inserted = conn.execute(
                            """
                            INSERT INTO step_cycles(
                                elder_id, side, source, heel_at, ball_at, toe_off_at,
                                stance_ms, stride_ms, heel_to_ball_ms, peak_heel, peak_ball
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (elder_id, side, source, heel_at) DO NOTHING
                            RETURNING id
                            """,
                            (
                                elder_id,
                                side,
                                source,
                                _ts(heel_ms),
                                _ts(int(ball_ms)) if ball_ms is not None else None,
                                _ts(event_ms),
                                stance_ms,
                                stride_ms,
                                heel_to_ball_ms,
                                peak_heel,
                                peak_ball,
                            ),
                        ).fetchone()
                        if inserted is not None:
                            created_steps += 1
                        else:
                            discarded_steps += 1
                    else:
                        # Standing/bounce interval: not a step, and do not link the next stride to it.
                        discarded_steps += 1
                        state["prev_heel_ms"] = None

            opened = state["open"]
            if opened is not None:
                heel_ms = int(opened["heel_ms"])
                interval = [row for row in rows if heel_ms <= row["t_ms"] <= batch_end]
                opened["peak_heel"] = _peak([opened["peak_heel"], *[r["heel"] for r in interval]])
                opened["peak_ball"] = _peak([opened["peak_ball"], *[r["ball"] for r in interval]])

            state["last_start_ms"] = t0
            state["last_end_ms"] = batch_end
            if boot is not None:
                state["boot"] = int(boot)

    minute = batch.get("minute")
    if minute is not None:
        minute_ms = int(minute["start_ms"])
        minute_ms -= minute_ms % 60000
        conn.execute(
            """
            INSERT INTO minute_stats(
                elder_id, minute, side, source, steps, still_s, worn, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (elder_id, minute, side, source) DO UPDATE SET
                steps = EXCLUDED.steps,
                still_s = EXCLUDED.still_s,
                worn = EXCLUDED.worn,
                updated_at = now()
            WHERE (minute_stats.steps, minute_stats.still_s, minute_stats.worn)
                  IS DISTINCT FROM (EXCLUDED.steps, EXCLUDED.still_s, EXCLUDED.worn)
            """,
            (
                elder_id,
                _ts(minute_ms),
                side,
                source,
                int(minute["steps"]),
                int(minute["still_s"]),
                bool(minute["worn"]),
            ),
        )
    return {
        "out_of_order": bool(out_of_order),
        "reboot": bool(reboot),
        "gap_reset": bool(gap_reset),
        "steps_created": int(created_steps),
        "steps_discarded": int(discarded_steps),
    }


def _slipper_last_received(conn: Any, elder_id: int) -> Any:
    row = conn.execute(
        """
        SELECT GREATEST(
            (SELECT max(d.last_seen_at) FROM devices d WHERE d.elder_id = %s),
            (SELECT max(r.accepted_at) FROM ingest_receipts r
             JOIN devices d ON d.device_id = r.device_id WHERE d.elder_id = %s),
            (SELECT max(b.received_at) FROM gait_batches b
             JOIN devices d ON d.device_id = b.device_id WHERE d.elder_id = %s)
        ) AS last_at
        """,
        (elder_id, elder_id, elder_id),
    ).fetchone()
    return row["last_at"] if row else None


def _run_signals(conn: Any, device_id: str, elder_id: int, raw: dict[str, Any], adjusted: dict[str, Any]) -> None:
    from app.analysis import service as analysis_service
    from app.cases import service as cases_service

    alert = raw.get("alert")
    if isinstance(alert, dict) and alert.get("type") == "no_motion":
        event_key = f"no_motion:{device_id}:{raw['boot']}:{raw['seq']}"
        try:
            cases_service.ensure_case(
                conn,
                elder_id,
                "edge_alert",
                event_key=event_key,
                text="오래 움직임이 없음",
            )
            conn.commit()
        except Exception as exc:  # noqa: BLE001 - storage is already committed; signals must not fail ingest
            conn.rollback()
            logger.warning("edge_alert signal skipped (%s): %s", type(exc).__name__, exc)

    try:
        result = analysis_service.check_posture(conn, elder_id, "slipper")
        if isinstance(result, dict) and result.get("event_key"):
            cases_service.ensure_case(
                conn,
                elder_id,
                "posture",
                event_key=result["event_key"],
                text=result.get("text", "자세 변화와 하중 감소 · 안부 확인 요청"),
            )
            conn.commit()
    except NotImplementedError:
        conn.rollback()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        logger.warning("posture signal skipped (%s): %s", type(exc).__name__, exc)


def _quality_key(elder_id: int, source: str, side: str) -> tuple[int, str, str]:
    return (elder_id, source, side)


def _new_quality_state() -> dict[str, Any]:
    return {
        "counts": {
            "stored_batches": 0,
            "duplicate_retransmissions": 0,
            "out_of_order_batches": 0,
            "reboot_count": 0,
            "sequence_gap_batches": 0,
            "sequence_gap_missing_packages": 0,
            "clock_anomalies": 0,
            "partial_batches": 0,
            "sample_gap_batches": 0,
            "missing_sample_rows": 0,
            "imu_missing_rows": 0,
            "saturation_brief_batches": 0,
            "saturation_high_batches": 0,
        },
        "recent_batches": [],
        "last_duplicate": None,
        "last_out_of_order": None,
        "last_reboot": None,
        "last_sequence_gap": None,
        "last_clock_anomaly": None,
        "last_saturation": None,
        "last_received_ms": None,
        "last_sample_end_ms": None,
        "last_raw_clock": None,
        "last_effective_clock": None,
        "last_seq": None,
        "last_boot": None,
        "last_batch_start_ms": None,
        "last_batch_end_ms": None,
    }


def _get_quality_state(elder_id: int, source: str, side: str) -> dict[str, Any]:
    key = _quality_key(elder_id, source, side)
    with _LOCK:
        state = _QUALITY_STATE.get(key)
        if state is None:
            state = _new_quality_state()
            _QUALITY_STATE[key] = state
        return state


def _clear_elder_slipper_state(conn: Any, elder_id: int) -> None:
    with _LOCK:
        for key in [k for k in _BUFFERS if k[0] == elder_id and k[1] == "slipper"]:
            _BUFFERS.pop(key, None)
        for key in [k for k in _GAIT_STATE if k[0] == elder_id and k[1] == "slipper"]:
            _GAIT_STATE.pop(key, None)
        for key in [k for k in _QUALITY_STATE if k[0] == elder_id and k[1] == "slipper"]:
            _QUALITY_STATE.pop(key, None)
        _LAST_RECEIVED_MS.pop((elder_id, "slipper"), None)
    device_ids = []
    try:
        device_ids = [row["device_id"] for row in conn.execute(
            "SELECT device_id FROM devices WHERE elder_id = %s", (elder_id,)
        ).fetchall()]
    except Exception:
        device_ids = []
    with _LOCK:
        for key in [k for k in _CLOCK_OFFSETS if k[0] in set(device_ids)]:
            _CLOCK_OFFSETS.pop(key, None)


def _missing_rows(samples: list[list[Any]]) -> tuple[int, int]:
    internal_missing = 0
    gap_batches = 0
    for previous, current in zip(samples, samples[1:]):
        delta = int(current[0]) - int(previous[0])
        if delta > 30:
            missing = max(1, int(round(delta / 20.0)) - 1)
            internal_missing += missing
            gap_batches += 1
    partial_missing = max(0, EXPECTED_ROWS_PER_BATCH - len(samples))
    return internal_missing + partial_missing, gap_batches


def _saturation_metrics(samples: list[list[Any]]) -> dict[str, Any]:
    total = len(samples)
    heel_sat = sum(1 for row in samples if int(row[7]) >= FSR_MAX)
    ball_sat = sum(1 for row in samples if int(row[8]) >= FSR_MAX)
    heel_ratio = heel_sat / total if total else None
    ball_ratio = ball_sat / total if total else None
    max_ratio = max(heel_ratio or 0.0, ball_ratio or 0.0)
    if max_ratio == 0:
        state = "none"
    elif max_ratio > SATURATION_RATIO_HIGH:
        state = "high"
    else:
        state = "brief"
    return {
        "heel_saturated_samples": heel_sat,
        "ball_saturated_samples": ball_sat,
        "heel_saturation_ratio": heel_ratio,
        "ball_saturation_ratio": ball_ratio,
        "state": state,
    }


def _record_duplicate_quality(elder_id: int, source: str, side: str, raw: dict[str, Any], received_ms: int) -> None:
    state = _get_quality_state(elder_id, source, side)
    with _LOCK:
        state["counts"]["duplicate_retransmissions"] += 1
        state["last_duplicate"] = {
            "seq": int(raw["seq"]),
            "boot": int(raw["boot"]),
            "received_at_ms": int(received_ms),
        }


def _record_batch_quality(
    *,
    elder_id: int,
    source: str,
    side: str,
    raw: dict[str, Any],
    adjusted: dict[str, Any],
    align_meta: dict[str, Any],
    received_ms: int,
    previous_boot: int | None,
    previous_seq: int | None,
    process_meta: dict[str, Any],
) -> None:
    state = _get_quality_state(elder_id, source, side)
    samples = raw["samples"]
    missing_rows, sample_gap_count = _missing_rows(samples)
    partial_batch = len(samples) < EXPECTED_ROWS_PER_BATCH
    imu_missing_rows = sum(1 for row in samples if all(v is None for v in row[1:7]))
    saturation = _saturation_metrics(samples)
    clock_anomaly = bool(align_meta.get("clock_anomaly"))
    seq = int(raw["seq"])
    boot = int(raw["boot"])
    same_boot_previous = previous_boot is not None and int(previous_boot) == boot
    seq_out_of_order = bool(same_boot_previous and previous_seq is not None and seq < int(previous_seq))
    out_of_order = bool(process_meta.get("out_of_order") or seq_out_of_order)
    reboot = bool(process_meta.get("reboot") or (previous_boot is not None and int(previous_boot) != boot))
    seq_gap_missing = 0
    if same_boot_previous and previous_seq is not None and not out_of_order:
        seq_gap_missing = max(0, seq - int(previous_seq) - 1)
    meta = {
        "received_ms": int(received_ms),
        "seq": seq,
        "boot": boot,
        "sample_count": len(samples),
        "partial_batch": bool(partial_batch),
        "missing_sample_rows": int(missing_rows),
        "sample_gap_count": int(sample_gap_count),
        "imu_missing_rows": int(imu_missing_rows),
        "pressure_saturation_state": saturation["state"],
        "heel_saturated_samples": saturation["heel_saturated_samples"],
        "ball_saturated_samples": saturation["ball_saturated_samples"],
        "heel_saturation_ratio": saturation["heel_saturation_ratio"],
        "ball_saturation_ratio": saturation["ball_saturation_ratio"],
        "out_of_order": out_of_order,
        "reboot": reboot,
        "sequence_gap_missing": int(seq_gap_missing),
        "gap_reset": bool(process_meta.get("gap_reset")),
        "clock_anomaly": clock_anomaly,
        "clock_anomaly_reason": align_meta.get("clock_anomaly_reason"),
        "raw_clock": align_meta.get("raw_clock"),
        "effective_clock": align_meta.get("effective_clock"),
        "batch_start_ms": int(adjusted["t0_ms"]),
        "batch_end_ms": int(align_meta["sample_end_ms"]),
        "last_sample_end_ms": int(align_meta["sample_end_ms"]),
        "steps_created": int(process_meta.get("steps_created", 0)),
        "steps_discarded": int(process_meta.get("steps_discarded", 0)),
    }
    with _LOCK:
        counts = state["counts"]
        counts["stored_batches"] += 1
        if partial_batch:
            counts["partial_batches"] += 1
        if missing_rows:
            counts["missing_sample_rows"] += int(missing_rows)
        if sample_gap_count:
            counts["sample_gap_batches"] += 1
        if imu_missing_rows:
            counts["imu_missing_rows"] += int(imu_missing_rows)
        if saturation["state"] == "brief":
            counts["saturation_brief_batches"] += 1
        elif saturation["state"] == "high":
            counts["saturation_high_batches"] += 1
        if out_of_order:
            counts["out_of_order_batches"] += 1
            state["last_out_of_order"] = {"seq": seq, "boot": boot, "received_at_ms": int(received_ms)}
        if reboot:
            counts["reboot_count"] += 1
            state["last_reboot"] = {"boot": boot, "seq": seq, "received_at_ms": int(received_ms)}
        if seq_gap_missing:
            counts["sequence_gap_batches"] += 1
            counts["sequence_gap_missing_packages"] += int(seq_gap_missing)
            state["last_sequence_gap"] = {
                "seq": seq, "boot": boot, "missing": int(seq_gap_missing), "received_at_ms": int(received_ms)
            }
        if clock_anomaly:
            counts["clock_anomalies"] += 1
            state["last_clock_anomaly"] = {
                "seq": seq, "boot": boot, "received_at_ms": int(received_ms),
                "reason": align_meta.get("clock_anomaly_reason"),
            }
        if saturation["state"] != "none":
            state["last_saturation"] = {
                "state": saturation["state"], "heel_ratio": saturation["heel_saturation_ratio"],
                "ball_ratio": saturation["ball_saturation_ratio"], "received_at_ms": int(received_ms),
            }
        state["recent_batches"].append(meta)
        cutoff = int(received_ms) - 120_000
        state["recent_batches"] = [b for b in state["recent_batches"] if b["received_ms"] >= cutoff][-300:]
        if state["last_received_ms"] is None or received_ms >= state["last_received_ms"]:
            state["last_received_ms"] = int(received_ms)
        state["last_sample_end_ms"] = max(
            filter(lambda value: value is not None, [state.get("last_sample_end_ms"), meta["last_sample_end_ms"]]),
            default=None,
        )
        state["last_raw_clock"] = meta["raw_clock"]
        state["last_effective_clock"] = meta["effective_clock"]
        state["last_seq"] = seq
        state["last_boot"] = boot
        state["last_batch_start_ms"] = meta["batch_start_ms"]
        state["last_batch_end_ms"] = max(
            filter(lambda value: value is not None, [state.get("last_batch_end_ms"), meta["batch_end_ms"]]),
            default=None,
        )


def receive_batch(conn: Any, body: Any, device_key: str | None) -> dict[str, Any]:
    raw = _validate_batch(body)
    device = verify_device_key(conn, raw["device_id"], device_key)
    if device["side"] != raw["side"]:
        _invalid("side", "등록된 기기의 발과 일치하지 않습니다")
    elder_id = int(device["elder_id"])

    if not has_consent(conn, elder_id, "gait"):
        _clear_elder_slipper_state(conn, elder_id)
        return {"stored": False, "reason": "consent_withdrawn"}

    received_ms = _now_ms()
    received_dt = _ts(received_ms)
    device_row = conn.execute(
        "SELECT device_id, elder_id, side, last_boot, last_seq FROM devices "
        "WHERE device_id = %s FOR UPDATE",
        (raw["device_id"],),
    ).fetchone()
    previous_boot = int(device_row["last_boot"]) if device_row and device_row.get("last_boot") is not None else None
    previous_seq = int(device_row["last_seq"]) if device_row and device_row.get("last_seq") is not None else None

    receipt = conn.execute(
        """
        INSERT INTO ingest_receipts(device_id, boot, seq, accepted_at)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (device_id, boot, seq) DO NOTHING
        RETURNING device_id
        """,
        (raw["device_id"], raw["boot"], raw["seq"], received_dt),
    ).fetchone()
    if receipt is None:
        _record_duplicate_quality(elder_id, "slipper", raw["side"], raw, received_ms)
        return {"stored": True, "seq": raw["seq"], "duplicate": True, "server_ms": _now_ms()}

    adjusted, align_meta = _align_times(raw, received_ms)
    batch_row = conn.execute(
        """
        INSERT INTO gait_batches(
            device_id, boot, seq, t0_ms, clock, hz, samples, events, alert,
            received_at, processed_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NULL)
        ON CONFLICT (device_id, boot, seq) DO NOTHING
        RETURNING id
        """,
        (
            raw["device_id"],
            raw["boot"],
            raw["seq"],
            adjusted["t0_ms"],
            raw["clock"],
            raw["hz"],
            Jsonb(raw["samples"]),
            Jsonb(raw["events"]),
            Jsonb(raw["alert"]) if raw["alert"] is not None else None,
            received_dt,
        ),
    ).fetchone()
    if batch_row is None:
        conn.rollback()
        _record_duplicate_quality(elder_id, "slipper", raw["side"], raw, received_ms)
        return {"stored": True, "seq": raw["seq"], "duplicate": True, "server_ms": _now_ms()}

    conn.execute(
        """
        UPDATE devices SET
            last_seen_at = %s,
            last_boot = %s,
            last_seq = CASE WHEN last_boot = %s
                            THEN GREATEST(COALESCE(last_seq, 0), %s)
                            ELSE %s END,
            last_rssi = %s,
            fw = %s
        WHERE device_id = %s
        """,
        (
            received_dt,
            raw["boot"],
            raw["boot"],
            raw["seq"],
            raw["seq"],
            raw["rssi"],
            raw["fw"],
            raw["device_id"],
        ),
    )
    process_meta = process_batch(conn, elder_id, raw["side"], adjusted, "slipper")
    conn.execute(
        "UPDATE gait_batches SET processed_at = now() WHERE device_id = %s AND boot = %s AND seq = %s",
        (raw["device_id"], raw["boot"], raw["seq"]),
    )
    conn.commit()
    with _LOCK:
        _LAST_RECEIVED_MS[(elder_id, "slipper")] = received_ms
    _record_batch_quality(
        elder_id=elder_id,
        source="slipper",
        side=raw["side"],
        raw=raw,
        adjusted=adjusted,
        align_meta=align_meta,
        received_ms=received_ms,
        previous_boot=previous_boot,
        previous_seq=previous_seq,
        process_meta=process_meta,
    )

    end_ms = int(adjusted["t0_ms"]) + int(raw["samples"][-1][0])
    now_ms = _now_ms()
    if abs(now_ms - end_ms) <= SIGNAL_MAX_LATENESS_MS:
        _run_signals(conn, raw["device_id"], elder_id, raw, adjusted)

    return {
        "stored": True,
        "seq": raw["seq"],
        "duplicate": False,
        "server_ms": _now_ms(),
    }


def _downsample(rows: list[dict[str, Any]]) -> dict[str, list[Any]]:
    heel: list[Any] = []
    ball: list[Any] = []
    for index in range(0, len(rows), 2):
        chunk = rows[index : index + 2]
        heel_values = [row["heel"] for row in chunk if row["heel"] is not None]
        ball_values = [row["ball"] for row in chunk if row["ball"] is not None]
        # Keep the larger of each pair so pressure peaks are not lost.
        heel.append(max(heel_values) if heel_values else None)
        ball.append(max(ball_values) if ball_values else None)
    return {"heel": heel, "ball": ball}


def _received_at_iso(conn: Any, elder_id: int, source: str | None, now_ms: int) -> str | None:
    with _LOCK:
        memory = _LAST_RECEIVED_MS.get((elder_id, source)) if source is not None else None
    if memory is not None:
        return iso(_ts(memory))
    if source != "slipper":
        return None
    last_at = _slipper_last_received(conn, elder_id)
    return iso(last_at) if last_at is not None else None


def _ms_iso(ms: int | None) -> str | None:
    return iso(_ts(int(ms))) if ms is not None else None


def _dt_ms(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp() * 1000)
    return None


def _snapshot_quality_state(elder_id: int, source: str, side: str) -> dict[str, Any] | None:
    with _LOCK:
        state = _QUALITY_STATE.get(_quality_key(elder_id, source, side))
        return copy.deepcopy(state) if state is not None else None


def _device_rows_by_side(conn: Any, elder_id: int) -> dict[str, dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT d.side, d.device_id, d.fw, d.last_seen_at, d.last_boot, d.last_seq, d.last_rssi,
               (SELECT max(b.received_at) FROM gait_batches b WHERE b.device_id = d.device_id) AS last_batch_at
        FROM devices d
        WHERE d.elder_id = %s
        ORDER BY d.side
        """,
        (elder_id,),
    ).fetchall()
    return {row["side"]: row for row in rows}


def _withdrawn_side_quality(side: str) -> dict[str, Any]:
    return {
        "side": side,
        "connected": False,
        "status": "withdrawn",
        "quality": "withdrawn",
        "issues": ["consent_withdrawn"],
        "last_received_at": None,
        "last_sample_at": None,
        "device_id": None,
        "last_seq": None,
        "last_boot": None,
        "last_clock": None,
        "effective_clock": None,
        "recent": {
            "sample_count": 0,
            "heel_min": None, "heel_max": None, "heel_last": None,
            "ball_min": None, "ball_max": None, "ball_last": None,
        },
        "pressure_saturation": {
            "state": "unknown", "heel_ratio": None, "ball_ratio": None,
            "heel_max": None, "ball_max": None,
        },
        "session_counts": _new_quality_state()["counts"],
        "retransmission": {"duplicate_retransmissions": 0, "last_at": None, "last_seq": None},
        "out_of_order": {"count": 0, "last_at": None, "last_seq": None},
        "reboot": {"detected_recent": False, "count": 0, "last_at": None, "last_boot": None},
        "sequence_gap": {"batches": 0, "missing_packages": 0, "last_at": None},
        "clock_anomaly": {"count": 0, "last_at": None, "reason": None},
    }


def _side_quality(
    side: str,
    device_row: dict[str, Any] | None,
    qstate: dict[str, Any] | None,
    rows_window: list[dict[str, Any]],
    now_ms: int,
    consent: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if not consent:
        return _withdrawn_side_quality(side), {
            "connected": False, "status": "withdrawn", "quality": "withdrawn",
            "effective_clock": None, "raw_clock": None, "last_sample_end_ms": None,
            "clock_anomaly_recent": False, "issues": ["consent_withdrawn"], "has_recent_buffer": False,
        }
    counts = dict(qstate["counts"]) if qstate else _new_quality_state()["counts"]
    recent_batches = []
    if qstate:
        recent_batches = [
            b for b in qstate["recent_batches"]
            if now_ms - LIVE_WINDOW_S * 1000 <= b["received_ms"] <= now_ms + 1000
        ]
    device_last_ms = None
    if device_row is not None:
        candidates = [
            _dt_ms(device_row.get("last_seen_at")),
            _dt_ms(device_row.get("last_batch_at")),
        ]
        present = [v for v in candidates if v is not None]
        device_last_ms = max(present) if present else None
    memory_last_ms = qstate.get("last_received_ms") if qstate else None
    present_last = [v for v in (device_last_ms, memory_last_ms) if v is not None]
    last_received_ms = max(present_last) if present_last else None
    last_sample_end_ms = qstate.get("last_sample_end_ms") if qstate else None
    last_sample_ms = int(rows_window[-1]["t_ms"]) if rows_window else None
    fresh_received = last_received_ms is not None and 0 <= now_ms - last_received_ms <= FRESH_SECONDS * 1000
    fresh_sample = last_sample_ms is not None and now_ms - last_sample_ms <= FRESH_SECONDS * 1000

    partial_batches = sum(1 for b in recent_batches if b["partial_batch"])
    missing_rows = sum(int(b["missing_sample_rows"]) for b in recent_batches)
    sample_gap_batches = sum(1 for b in recent_batches if b["sample_gap_count"] > 0)
    imu_missing_rows = sum(int(b["imu_missing_rows"]) for b in recent_batches)
    out_of_order_recent = sum(1 for b in recent_batches if b["out_of_order"])
    reboot_recent = sum(1 for b in recent_batches if b["reboot"])
    sequence_gap_missing = sum(int(b["sequence_gap_missing"]) for b in recent_batches)
    clock_anomaly_recent = sum(1 for b in recent_batches if b["clock_anomaly"])
    batch_gap_recent = sum(1 for b in recent_batches if b["gap_reset"])
    issues: list[str] = []
    if partial_batches:
        issues.append("partial_batch")
    if missing_rows:
        issues.append("missing_samples")
    if sample_gap_batches:
        issues.append("sample_gap")
    if imu_missing_rows:
        issues.append("imu_missing")
    if out_of_order_recent:
        issues.append("out_of_order")
    if reboot_recent:
        issues.append("reboot_detected")
    if sequence_gap_missing:
        issues.append("sequence_gap")
    if clock_anomaly_recent:
        issues.append("clock_anomaly")
    if batch_gap_recent:
        issues.append("batch_gap")

    total_recent_samples = sum(int(b["sample_count"]) for b in recent_batches)
    heel_sat_count = sum(int(b["heel_saturated_samples"]) for b in recent_batches)
    ball_sat_count = sum(int(b["ball_saturated_samples"]) for b in recent_batches)
    heel_ratio = heel_sat_count / total_recent_samples if total_recent_samples else None
    ball_ratio = ball_sat_count / total_recent_samples if total_recent_samples else None
    ratios = [r for r in (heel_ratio, ball_ratio) if r is not None]
    if not ratios:
        saturation_state = "unknown"
    elif max(ratios) == 0:
        saturation_state = "none"
    elif max(ratios) > SATURATION_RATIO_HIGH:
        saturation_state = "high"
    else:
        saturation_state = "brief"
    if saturation_state == "high":
        issues.append("pressure_saturation_high")
    elif saturation_state == "brief":
        issues.append("brief_pressure_saturation")

    heel_values = [int(row["heel"]) for row in rows_window if row["heel"] is not None]
    ball_values = [int(row["ball"]) for row in rows_window if row["ball"] is not None]
    recent_summary = {
        "sample_count": len(rows_window),
        "heel_min": min(heel_values) if heel_values else None,
        "heel_max": max(heel_values) if heel_values else None,
        "heel_last": int(rows_window[-1]["heel"]) if rows_window and rows_window[-1]["heel"] is not None else None,
        "ball_min": min(ball_values) if ball_values else None,
        "ball_max": max(ball_values) if ball_values else None,
        "ball_last": int(rows_window[-1]["ball"]) if rows_window and rows_window[-1]["ball"] is not None else None,
        "first_sample_at": _ms_iso(last_sample_ms and rows_window[0]["t_ms"]) if rows_window else None,
        "last_sample_at": _ms_iso(last_sample_ms) if last_sample_ms is not None else None,
    }

    if device_row is None and last_received_ms is None and not recent_batches:
        connection_status, quality_status, connected = "missing", "none", False
        issues = ["device_not_registered"]
    elif last_received_ms is None:
        connection_status, quality_status, connected = "missing", "none", False
        issues = _dedupe_issues(issues + ["no_data"])
    elif not fresh_received:
        connection_status, quality_status, connected = "stale", "stale", False
        issues = _dedupe_issues(issues + ["no_recent_data"])
    elif not rows_window or not fresh_sample:
        connection_status, quality_status, connected = "degraded", "limited", False
        issues = _dedupe_issues(issues + ["recent_buffer_unavailable"])
    else:
        connection_status, connected = "connected", True
        quality_status = "limited" if issues else "ok"
    issues = _dedupe_issues(issues)

    last_duplicate = qstate.get("last_duplicate") if qstate else None
    last_out_of_order = qstate.get("last_out_of_order") if qstate else None
    last_reboot = qstate.get("last_reboot") if qstate else None
    last_seq_gap = qstate.get("last_sequence_gap") if qstate else None
    last_clock_anomaly = qstate.get("last_clock_anomaly") if qstate else None
    public = {
        "side": side,
        "connected": connected,
        "status": connection_status,
        "quality": quality_status,
        "issues": issues,
        "last_received_at": _ms_iso(last_received_ms),
        "last_sample_at": _ms_iso(last_sample_end_ms),
        "device_id": device_row["device_id"] if device_row else None,
        "last_seq": int(device_row["last_seq"]) if device_row and device_row.get("last_seq") is not None else (qstate.get("last_seq") if qstate else None),
        "last_boot": int(device_row["last_boot"]) if device_row and device_row.get("last_boot") is not None else (qstate.get("last_boot") if qstate else None),
        "last_clock": qstate.get("last_raw_clock") if qstate else None,
        "effective_clock": qstate.get("last_effective_clock") if qstate else None,
        "recent": recent_summary,
        "pressure_saturation": {
            "state": saturation_state,
            "heel_ratio": heel_ratio,
            "ball_ratio": ball_ratio,
            "heel_max": max(heel_values) if heel_values else None,
            "ball_max": max(ball_values) if ball_values else None,
            "recent_heel_saturated_samples": heel_sat_count,
            "recent_ball_saturated_samples": ball_sat_count,
        },
        "session_counts": counts,
        "retransmission": {
            "duplicate_retransmissions": int(counts["duplicate_retransmissions"]),
            "last_at": _ms_iso(last_duplicate["received_at_ms"]) if last_duplicate else None,
            "last_seq": int(last_duplicate["seq"]) if last_duplicate else None,
        },
        "out_of_order": {
            "count": int(counts["out_of_order_batches"]),
            "last_at": _ms_iso(last_out_of_order["received_at_ms"]) if last_out_of_order else None,
            "last_seq": int(last_out_of_order["seq"]) if last_out_of_order else None,
        },
        "reboot": {
            "detected_recent": bool(reboot_recent),
            "count": int(counts["reboot_count"]),
            "last_at": _ms_iso(last_reboot["received_at_ms"]) if last_reboot else None,
            "last_boot": int(last_reboot["boot"]) if last_reboot else None,
        },
        "sequence_gap": {
            "batches": int(counts["sequence_gap_batches"]),
            "missing_packages": int(counts["sequence_gap_missing_packages"]),
            "last_at": _ms_iso(last_seq_gap["received_at_ms"]) if last_seq_gap else None,
        },
        "clock_anomaly": {
            "count": int(counts["clock_anomalies"]),
            "last_at": _ms_iso(last_clock_anomaly["received_at_ms"]) if last_clock_anomaly else None,
            "reason": last_clock_anomaly.get("reason") if last_clock_anomaly else None,
        },
    }
    internal = {
        "connected": connected,
        "status": connection_status,
        "quality": quality_status,
        "effective_clock": qstate.get("last_effective_clock") if qstate else None,
        "raw_clock": qstate.get("last_raw_clock") if qstate else None,
        "last_sample_end_ms": last_sample_end_ms,
        "clock_anomaly_recent": bool(clock_anomaly_recent),
        "issues": issues,
        "has_recent_buffer": bool(rows_window),
        "last_received_ms": last_received_ms,
    }
    return public, internal


def _dedupe_issues(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _clock_sync_quality(
    consent: bool,
    source: str | None,
    left_pub: dict[str, Any],
    right_pub: dict[str, Any],
    left_int: dict[str, Any],
    right_int: dict[str, Any],
) -> dict[str, Any]:
    base = {
        "verified": False,
        "status": "unverified",
        "reason": None,
        "left_clock": left_int.get("effective_clock"),
        "right_clock": right_int.get("effective_clock"),
        "left_last_sample_at": left_pub.get("last_sample_at"),
        "right_last_sample_at": right_pub.get("last_sample_at"),
        "last_sample_offset_ms": None,
        "max_allowed_skew_ms": CLOCK_SYNC_MAX_SKEW_MS,
        "definition": "두 발 모두 최근 수신·샘플이 살아 있고, 유효 시계가 ntp이며, 최근 시계 이상이 없고, 마지막 샘플 시각 차이가 1초 이내일 때만 검증됨",
    }
    if not consent:
        base.update({"status": "withdrawn", "reason": "consent_withdrawn"})
        return base
    if source not in ("slipper", "replay"):
        base.update({"status": "not_available", "reason": "source_has_no_sensor_stream"})
        return base
    if not left_int["connected"] or not right_int["connected"]:
        unavailable = []
        if not left_int["connected"]:
            unavailable.append("left")
        if not right_int["connected"]:
            unavailable.append("right")
        base.update({"status": "one_side_unavailable", "reason": "_and_".join(unavailable) + "_not_connected"})
        return base
    left_clock = left_int.get("effective_clock")
    right_clock = right_int.get("effective_clock")
    if left_clock is None or right_clock is None:
        base.update({"status": "unverified", "reason": "clock_mode_missing"})
    elif left_clock != right_clock:
        base.update({"status": "mismatch", "reason": "left_right_clock_modes_differ"})
    elif left_clock != "ntp":
        base.update({"status": "unverified", "reason": "both_feet_uptime_is_not_cross_foot_synchronized"})
    elif left_int.get("clock_anomaly_recent") or right_int.get("clock_anomaly_recent"):
        base.update({"status": "unverified", "reason": "clock_anomaly_in_recent_window"})
    elif left_int.get("last_sample_end_ms") is None or right_int.get("last_sample_end_ms") is None:
        base.update({"status": "unverified", "reason": "last_sample_time_missing"})
    else:
        skew = abs(int(left_int["last_sample_end_ms"]) - int(right_int["last_sample_end_ms"]))
        base["last_sample_offset_ms"] = skew
        if skew > CLOCK_SYNC_MAX_SKEW_MS:
            base.update({"status": "mismatch", "reason": "last_sample_time_offset_exceeds_1000ms"})
        else:
            base.update({"verified": True, "status": "verified", "reason": None})
    return base


def _bilateral_quality(
    conn: Any,
    elder_id: int,
    source: str | None,
    now_ms: int,
    consent: bool,
    sync: dict[str, Any],
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "available": False,
        "status": "not_compared",
        "reason": None,
        "quality": "unavailable",
        "rag_eligible": False,
        "recommendation_eligible": False,
        "validated_for_recommendation": False,
        "sync_verified": bool(sync.get("verified")),
        "window_s": LIVE_WINDOW_S,
        "left_steps": None,
        "right_steps": None,
        "left_mean_stance_ms": None,
        "right_mean_stance_ms": None,
        "stance_difference_ms": None,
        "stance_difference_pct": None,
        "reasons": ["measurement_unvalidated_for_recommendation"],
        "note": "보드 heel_strike→toe_off 이벤트 기반 heel 접지 시간 비교이며, 발 전체 접지나 임상 균형 지표가 아니다.",
    }
    if not consent:
        result["reason"] = "consent_withdrawn"
        return result
    if source not in ("slipper", "replay"):
        result["reason"] = "source_has_no_sensor_stream"
        return result
    if not sync.get("verified"):
        result["reason"] = sync.get("reason") or f"clock_sync_{sync.get('status')}"
        return result
    try:
        rows = conn.execute(
            """
            SELECT side, stance_ms
            FROM step_cycles
            WHERE elder_id = %s AND source = %s AND heel_at >= %s AND heel_at <= %s
            """,
            (
                elder_id, source,
                _ts(now_ms - LIVE_WINDOW_S * 1000),
                _ts(now_ms + 1000),
            ),
        ).fetchall()
    except Exception:
        conn.rollback()
        result["reason"] = "step_cycle_query_failed"
        return result
    stances: dict[str, list[float]] = {"L": [], "R": []}
    counts: dict[str, int] = {"L": 0, "R": 0}
    for row in rows:
        side = row["side"]
        if side not in stances:
            continue
        counts[side] += 1
        if row["stance_ms"] is not None:
            stances[side].append(float(row["stance_ms"]))
    result["left_steps"] = counts["L"]
    result["right_steps"] = counts["R"]
    if len(stances["L"]) < MIN_BILATERAL_STEPS or len(stances["R"]) < MIN_BILATERAL_STEPS:
        result.update({
            "status": "insufficient_steps",
            "reason": "fewer_than_two_completed_steps_each_side",
            "reasons": ["measurement_unvalidated_for_recommendation", "insufficient_steps"],
        })
        return result
    left_mean = sum(stances["L"]) / len(stances["L"])
    right_mean = sum(stances["R"]) / len(stances["R"])
    difference = abs(left_mean - right_mean)
    pct = difference / max(left_mean, right_mean) * 100.0 if max(left_mean, right_mean) > 0 else None
    result.update({
        "available": True,
        "status": "limited",
        "reason": None,
        "quality": "limited",
        "left_mean_stance_ms": left_mean,
        "right_mean_stance_ms": right_mean,
        "stance_difference_ms": difference,
        "stance_difference_pct": pct,
        "reasons": [
            "measurement_unvalidated_for_recommendation",
            "heel_event_timing_only_not_full_foot_contact",
        ],
    })
    return result


def _build_live_quality(
    conn: Any,
    elder_id: int,
    source: str | None,
    now_ms: int,
    consent: bool,
    device_rows: dict[str, dict[str, Any]],
    rows_by_side: dict[str, list[dict[str, Any]]],
    deviation: dict[str, Any] | None,
    profile_ready: bool,
) -> dict[str, Any]:
    side_public: dict[str, Any] = {}
    side_internal: dict[str, Any] = {}
    for side in ("L", "R"):
        qstate = _snapshot_quality_state(elder_id, source, side) if source is not None else None
        public, internal = _side_quality(
            side, device_rows.get(side), qstate, rows_by_side.get(side, []), now_ms, consent,
        )
        side_public[side] = public
        side_internal[side] = internal
    sync = _clock_sync_quality(
        consent, source, side_public["L"], side_public["R"], side_internal["L"], side_internal["R"],
    )
    bilateral = _bilateral_quality(conn, elder_id, source, now_ms, consent, sync)
    connected_count = sum(1 for value in side_internal.values() if value["connected"])
    any_received = any(value.get("last_received_ms") is not None for value in side_internal.values())
    if not consent:
        overall = "withdrawn"
    elif source not in ("slipper", "replay"):
        overall = "not_available"
    elif connected_count == 2 and not any(side_public[s]["issues"] for s in ("L", "R")) and sync["verified"]:
        overall = "ok"
    elif connected_count > 0:
        overall = "limited"
    elif any_received:
        overall = "stale"
    else:
        overall = "none"
    hold_reasons: list[str] = ["measurement_unvalidated_for_recommendation"]
    if not consent:
        hold_reasons.append("consent_withdrawn")
    else:
        if deviation is None:
            hold_reasons.append("profile_not_trained" if not profile_ready else "deviation_unavailable")
        elif isinstance(deviation, dict) and deviation.get("status") == "unknown":
            hold_reasons.append("deviation_unknown:" + str(deviation.get("reason") or "unspecified"))
        for side, side_name in (("L", "left"), ("R", "right")):
            if not side_public[side]["connected"]:
                hold_reasons.append(f"{side_name}_{side_public[side]['status']}")
            for issue in side_public[side]["issues"]:
                hold_reasons.append(f"{side_name}_{issue}")
        if not sync["verified"]:
            hold_reasons.append(f"bilateral_not_compared:{sync.get('reason') or sync.get('status')}")
        elif not bilateral["available"]:
            hold_reasons.append(f"bilateral_{bilateral['status']}:{bilateral.get('reason')}")
    hold_reasons = _dedupe_issues(hold_reasons)
    return {
        "status": overall,
        "source": source,
        "sides": side_public,
        "clock_sync": sync,
        "bilateral": bilateral,
        "measurement_validation": {
            "status": "unvalidated",
            "reason": "fsr_thresholds_board_events_clock_sync_and_welfare_eligibility_not_field_validated",
        },
        "recommendation_eligible": False,
        "rag_eligible": False,
        "hold_reasons": hold_reasons,
    }


def live_view(conn: Any, user: dict[str, Any], elder_id: int) -> dict[str, Any]:
    from app.analysis import service as analysis_service
    from app.core.access import check_elder
    from app.elders import service as elders_service

    now_ms = _now_ms()
    with _LOCK:
        last_log = _LIVE_ACCESS_LOG_MS.get((user["id"], elder_id))
        should_log = last_log is None or now_ms - last_log >= ACCESS_LOG_INTERVAL_MS
        if should_log:
            _LIVE_ACCESS_LOG_MS[(user["id"], elder_id)] = now_ms
    check_elder(conn, user, elder_id, log=should_log)

    source = elders_service.selected_source(conn, elder_id)
    consent = has_consent(conn, elder_id, "gait")
    cutoff = now_ms - LIVE_WINDOW_S * 1000
    fresh_cutoff = now_ms - FRESH_SECONDS * 1000
    sides: dict[str, Any] = {}
    rows_by_side: dict[str, list[dict[str, Any]]] = {"L": [], "R": []}
    for side in ("L", "R"):
        if source not in ("slipper", "replay") or not consent:
            sides[side] = None
            continue
        rows = _snapshot_rows(elder_id, source, side, cutoff, now_ms)
        rows_by_side[side] = rows
        if not rows or rows[-1]["t_ms"] < fresh_cutoff:
            sides[side] = None
            continue
        sides[side] = _downsample(rows)

    deviation = None
    if consent and source is not None:
        try:
            deviation = analysis_service.live_deviation(conn, elder_id, source)
        except NotImplementedError:
            deviation = None
    profile_ready = False
    if consent and source in ("slipper", "replay"):
        profile_row = conn.execute(
            "SELECT EXISTS(SELECT 1 FROM gait_profiles WHERE elder_id = %s AND window_s = 10) AS ok",
            (elder_id,),
        ).fetchone()
        profile_ready = bool(profile_row["ok"]) if profile_row is not None else False
    device_rows = _device_rows_by_side(conn, elder_id)
    quality = _build_live_quality(
        conn, elder_id, source, now_ms, consent, device_rows, rows_by_side, deviation, profile_ready,
    )
    reference: dict[str, Any] = {
        "status": "unavailable", "model": None, "reference_only": True,
        "validated_for_recommendation": False, "rag_eligible": False,
        "reason": "consent_withdrawn" if not consent else "source_has_no_sensor_stream",
        "label": None, "label_ko": None, "probabilities": None, "confidence": None,
    }
    any_live_side = any((quality["sides"].get(side) or {}).get("connected") for side in ("L", "R"))
    if consent and source in ("slipper", "replay") and any_live_side:
        try:
            from app.analysis.reference import reference_analysis

            reference = reference_analysis(elder_id, source)
        except Exception:
            reference["reason"] = "reference_analysis_unavailable"
    elif consent and source in ("slipper", "replay"):
        reference["reason"] = "no_live_sensor_window"
    return {
        "hz": LIVE_OUTPUT_HZ,
        "window_s": LIVE_WINDOW_S,
        "received_at": None if not consent else _received_at_iso(conn, elder_id, source, now_ms),
        "source": source,
        "L": sides["L"],
        "R": sides["R"],
        "deviation": deviation,
        "quality": quality,
        "reference_analysis": reference,
    }
