"""세션별 센서 스트림 증분 처리기.

정상 순서로 도착하는 패킷은 최근 2초 IMU 버퍼·최근 그래프 샘플·누적 집계·분별 집계·
발별 접촉 상태만 갱신한다. 아주 오래된 역순/재전송이나 보정 변경처럼 전체 이력이
필요한 경우에만 호출자가 전체 재구성으로 되돌아간다.
"""
from __future__ import annotations

import copy
import json
import math
from typing import Any

import numpy as np

from .calibration import calibration_signature, transform_packet_rows
from .gait_features import apply_window as gait_apply_window, new_gait_state, summarize_gait
from .pressure_quality import add_walking_stats, current_foot_reliability, new_pressure_state, summarize as summarize_pressure_sensors, update_window as update_pressure_window
from .imu_contract import (
    IMU_ACCEL_INCLUDES_GRAVITY,
    IMU_ACCEL_UNIT,
    IMU_GYRO_UNIT,
    IMU_TARGET_FS_HZ,
    IMU_WINDOW_SAMPLES,
    IMU_WINDOW_SECONDS,
)
from .imu_features import extract_imu_features
from .ml_model import extract_features
from .slipper import (
    BALL_STEP,
    GYRO_STEP,
    GYRO_STILL,
    PRESSURE_RELEASE,
    PRESSURE_START,
    STILL_PRESSURE,
    SUB_BINS_PER_WINDOW,
    WINDOW_MS,
    FootState,
    _process_foot,
)

STATE_VERSION = 6
TAIL_WINDOWS = 6
FEATURE_BUFFER = 240
PRESSURE_BUFFER = 60

_IMU_DEFAULT = {
    "unit_conversion_applied": False,
    "imu_calibration_applied": False,
    "firmware_calibrated": False,
    "pressure_adc_conversion_applied": False,
    "pressure_adc_missing_calibration": False,
}


def _foot_to_dict(state: FootState) -> dict[str, Any]:
    return {
        "armed": bool(state.armed),
        "in_contact": bool(state.in_contact),
        "ball_observed": bool(state.ball_observed),
        "gyro_observed": bool(state.gyro_observed),
        "contact_started_ms": state.contact_started_ms,
        "contact_removed": bool(state.contact_removed),
    }


def _foot_from_dict(value: Any) -> FootState:
    data = value if isinstance(value, dict) else {}
    return FootState(
        armed=bool(data.get("armed", False)),
        in_contact=bool(data.get("in_contact", False)),
        ball_observed=bool(data.get("ball_observed", False)),
        gyro_observed=bool(data.get("gyro_observed", False)),
        contact_started_ms=data.get("contact_started_ms"),
        contact_removed=bool(data.get("contact_removed", False)),
    )


def _copy_foot(state: FootState) -> FootState:
    return _foot_from_dict(_foot_to_dict(state))


def new_state() -> dict[str, Any]:
    return {
        "version": STATE_VERSION,
        "calibration_signature": None,
        "source": None,
        "first_window": None,
        "last_window_start": None,
        "min_abs": None,
        "max_abs": None,
        "left_foot": _foot_to_dict(FootState()),
        "right_foot": _foot_to_dict(FootState()),
        "steps_left": 0,
        "steps_right": 0,
        "stationary_seconds": 0,
        "valid_seconds": 0,
        "insufficient_seconds": 0,
        "minute_buckets": {},
        "window_reason_map": {},
        "last_evidence": None,
        "tail_start": None,
        "tail_windows": {},
        "feature_series": {"left": [], "right": []},
        "pressure_series": {"left": [], "right": []},
        "last_packet_key": {"left": None, "right": None},
        "gait": new_gait_state(),
        "pressure_sensors": new_pressure_state(),
        "last_packet_info": {"left": None, "right": None},
        "inference_cache": None,
        "last_prediction": None,
        "daily": {},
        "processing": {
            "actual_calibration_allowed": False,
            "packet_count": 0,
            "unit_conversion_applied_packets": 0,
            "register_lsb_conversion_packets": 0,
            "imu_calibration_applied_packets": 0,
            "pressure_adc_conversion_applied_packets": 0,
            "pressure_adc_missing_calibration_packets": 0,
            "firmware_calibrated_packets": 0,
        },
    }


def _window_key(start: int) -> str:
    return str(int(start))


def kst_date_from_ms(abs_ms: float) -> str:
    """한국 시간(KST, UTC+9) 기준 날짜(YYYY-MM-DD)."""
    from datetime import datetime, timedelta, timezone

    return datetime.fromtimestamp(float(abs_ms) / 1000.0, tz=timezone(timedelta(hours=9))).date().isoformat()


def _parse_received_at_ms(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            from datetime import datetime, timezone

            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp() * 1000.0
    return None


def _new_daily_state() -> dict[str, Any]:
    return {
        "steps_left": 0,
        "steps_right": 0,
        "valid_seconds": 0,
        "insufficient_seconds": 0,
        "stationary_seconds": 0,
        "pressure_unreliable_seconds": 0,
        "window_count": 0,
        "observed_start_ms": None,
        "observed_end_ms": None,
        "gait": new_gait_state(),
    }


def _samples_by_bin(samples: list[dict[str, Any]]) -> list[int]:
    bins = set()
    for sample in samples:
        bins.add(int(sample.get("bin_idx", 0)))
    return [i for i in range(SUB_BINS_PER_WINDOW) if i not in bins]


def _pair_window_reason(left_count: int, right_count: int, complete: bool) -> str:
    if not left_count and not right_count:
        return "양발 모두 누락"
    if not left_count:
        return "왼발 누락"
    if not right_count:
        return "오른발 누락"
    if not complete:
        return "100ms 구간 범위 미달"
    return "양발 공통 1초 묶음"


def _wear_state(rec: dict[str, Any]) -> tuple[str, bool]:
    exists = rec.get("measuring") is not None
    if not exists:
        return "unconfirmed", False
    measuring = bool(rec.get("measuring"))
    wear = set(rec.get("wear") or [])
    if not measuring:
        return "not_worn", True
    if wear == {"worn"}:
        return "worn", False
    if "not_worn" in wear:
        return "not_worn", False
    return "unconfirmed", False


def _process_window(
    start: int,
    rec: dict[str, Any],
    left_state: FootState,
    right_state: FootState,
    *,
    pressure_unreliable: bool = False,
) -> tuple[dict[str, Any], FootState, FootState, dict[str, Any], list[dict[str, Any]]]:
    left = sorted(rec.get("left") or [], key=lambda s: (s["abs_ms"], s.get("seq", 0)))
    right = sorted(rec.get("right") or [], key=lambda s: (s["abs_ms"], s.get("seq", 0)))
    missing_left = _samples_by_bin(left)
    missing_right = _samples_by_bin(right)
    complete = bool(left) and bool(right) and not missing_left and not missing_right
    pair_reason = _pair_window_reason(len(left), len(right), complete)
    wear_state, stopped = _wear_state(rec)
    window_reasons: list[str] = []
    if not complete:
        window_reasons.append(f"불완전한 묶음: {pair_reason}")
    if wear_state != "worn":
        window_reasons.append("착용 미확인" if wear_state == "unconfirmed" else "미착용 구간")
    if pressure_unreliable:
        window_reasons.append("압력센서 포화/복구 확인 중")
    mapped_reasons = ["측정 중단" if stopped and r == "미착용 구간" else r for r in window_reasons]
    global_entries = [f"{start}ms 창: {r}" for r in mapped_reasons]

    evidence: dict[str, Any]
    contribution: dict[str, Any] = {
        "window_start_ms": start,
        "minute_start_ms": (start // 60_000) * 60_000,
        "valid": 0,
        "insufficient": 0,
        "steps_left": 0,
        "steps_right": 0,
        "stationary": False,
        "pressure_unreliable": bool(pressure_unreliable),
        "global_entries": global_entries,
    }
    if mapped_reasons:
        new_left = _copy_foot(left_state)
        new_right = _copy_foot(right_state)
        new_left.drop_contact()
        new_right.drop_contact()
        contribution["insufficient"] = 1
        evidence = {
            "window_start_ms": start,
            "window_end_ms": start + WINDOW_MS,
            "status": "insufficient",
            "pairing_status": "complete" if complete else "incomplete",
            "wear_state": "measurement_stopped" if stopped else wear_state,
            "stationary": False,
            "left_steps": 0,
            "right_steps": 0,
            "left_samples": len(left),
            "right_samples": len(right),
            "time_range_ok": complete,
            "missing_bins_left": missing_left,
            "missing_bins_right": missing_right,
            "reasons": mapped_reasons,
        }
        return contribution, new_left, new_right, evidence, []

    new_left = _copy_foot(left_state)
    new_right = _copy_foot(right_state)
    events: list[dict[str, Any]] = []
    _process_foot(left, new_left, events, "left")
    _process_foot(right, new_right, events, "right")
    left_steps = sum(1 for e in events if e["side"] == "left")
    right_steps = sum(1 for e in events if e["side"] == "right")
    all_samples = left + right
    stationary = bool(all_samples) and all(
        max(float(s["heel"]), float(s["ball"])) >= STILL_PRESSURE
        and math.sqrt(float(s["gx"]) ** 2 + float(s["gy"]) ** 2 + float(s["gz"]) ** 2) <= GYRO_STILL
        for s in all_samples
    )
    contribution.update(
        {
            "valid": 1,
            "insufficient": 0,
            "steps_left": left_steps,
            "steps_right": right_steps,
            "stationary": bool(stationary),
        }
    )
    evidence = {
        "window_start_ms": start,
        "window_end_ms": start + WINDOW_MS,
        "status": "valid",
        "pairing_status": "complete",
        "wear_state": "worn",
        "stationary": bool(stationary),
        "left_steps": left_steps,
        "right_steps": right_steps,
        "left_samples": len(left),
        "right_samples": len(right),
        "time_range_ok": True,
        "missing_bins_left": [],
        "missing_bins_right": [],
        "reasons": [],
    }
    return contribution, new_left, new_right, evidence, events


def _ensure_bucket(state: dict[str, Any], minute_start: int) -> dict[str, Any]:
    buckets = state["minute_buckets"]
    key = str(minute_start)
    bucket = buckets.get(key)
    if bucket is None:
        bucket = {
            "minute_start_ms": minute_start,
            "minute_end_ms": minute_start + 60_000,
            "steps": {"left": 0, "right": 0, "total": 0},
            "stationary_seconds": 0,
            "valid_seconds": 0,
            "insufficient_seconds": 0,
            "window_count": 0,
            "window_starts_ms": [],
            "reasons": [],
            "quality": "valid",
            "reasons_by_window": {},
        }
        buckets[key] = bucket
    return bucket


def _subtract_contribution(state: dict[str, Any], contribution: dict[str, Any] | None) -> None:
    if not contribution:
        return
    start = int(contribution["window_start_ms"])
    state["steps_left"] = max(0, int(state["steps_left"]) - int(contribution["steps_left"]))
    state["steps_right"] = max(0, int(state["steps_right"]) - int(contribution["steps_right"]))
    state["stationary_seconds"] = max(0, int(state["stationary_seconds"]) - (1 if contribution["stationary"] else 0))
    state["valid_seconds"] = max(0, int(state["valid_seconds"]) - int(contribution["valid"]))
    state["insufficient_seconds"] = max(0, int(state["insufficient_seconds"]) - int(contribution["insufficient"]))
    bucket = _ensure_bucket(state, int(contribution["minute_start_ms"]))
    bucket["steps"]["left"] = max(0, int(bucket["steps"]["left"]) - int(contribution["steps_left"]))
    bucket["steps"]["right"] = max(0, int(bucket["steps"]["right"]) - int(contribution["steps_right"]))
    bucket["steps"]["total"] = bucket["steps"]["left"] + bucket["steps"]["right"]
    bucket["stationary_seconds"] = max(0, int(bucket["stationary_seconds"]) - (1 if contribution["stationary"] else 0))
    bucket["valid_seconds"] = max(0, int(bucket["valid_seconds"]) - int(contribution["valid"]))
    bucket["insufficient_seconds"] = max(0, int(bucket["insufficient_seconds"]) - int(contribution["insufficient"]))
    bucket["reasons_by_window"].pop(str(start), None)
    bucket["window_count"] = len(bucket["window_starts_ms"])


def _add_contribution(state: dict[str, Any], contribution: dict[str, Any]) -> None:
    start = int(contribution["window_start_ms"])
    state["steps_left"] = int(state["steps_left"]) + int(contribution["steps_left"])
    state["steps_right"] = int(state["steps_right"]) + int(contribution["steps_right"])
    state["stationary_seconds"] = int(state["stationary_seconds"]) + (1 if contribution["stationary"] else 0)
    state["valid_seconds"] = int(state["valid_seconds"]) + int(contribution["valid"])
    state["insufficient_seconds"] = int(state["insufficient_seconds"]) + int(contribution["insufficient"])
    bucket = _ensure_bucket(state, int(contribution["minute_start_ms"]))
    bucket["steps"]["left"] = int(bucket["steps"]["left"]) + int(contribution["steps_left"])
    bucket["steps"]["right"] = int(bucket["steps"]["right"]) + int(contribution["steps_right"])
    bucket["steps"]["total"] = bucket["steps"]["left"] + bucket["steps"]["right"]
    bucket["stationary_seconds"] = int(bucket["stationary_seconds"]) + (1 if contribution["stationary"] else 0)
    bucket["valid_seconds"] = int(bucket["valid_seconds"]) + int(contribution["valid"])
    bucket["insufficient_seconds"] = int(bucket["insufficient_seconds"]) + int(contribution["insufficient"])
    if start not in bucket["window_starts_ms"]:
        bucket["window_starts_ms"].append(start)
        bucket["window_starts_ms"].sort()
    if contribution["global_entries"]:
        bucket["reasons_by_window"][str(start)] = list(contribution["global_entries"])
    else:
        bucket["reasons_by_window"].pop(str(start), None)
    bucket["window_count"] = len(bucket["window_starts_ms"])
    bucket["reasons"] = _bucket_reasons(bucket)
    bucket["quality"] = "insufficient" if bucket["insufficient_seconds"] > 0 else "valid"
    if contribution["global_entries"]:
        state["window_reason_map"][str(start)] = list(contribution["global_entries"])
    else:
        state["window_reason_map"].pop(str(start), None)


def _bucket_reasons(bucket: dict[str, Any]) -> list[str]:
    entries: list[str] = []
    for key in sorted(bucket["reasons_by_window"], key=lambda k: int(k)):
        entries.extend(bucket["reasons_by_window"][key])
    return list(dict.fromkeys(entries))


def _all_window_reasons(state: dict[str, Any]) -> list[str]:
    entries: list[str] = []
    for key in sorted(state["window_reason_map"], key=lambda k: int(k)):
        entries.extend(state["window_reason_map"][key])
    return entries


def _ensure_window(state: dict[str, Any], start: int) -> dict[str, Any]:
    key = _window_key(start)
    rec = state["tail_windows"].get(key)
    if rec is None:
        rec = {
            "measuring": None,
            "wear": [],
            "left": [],
            "right": [],
            "contribution": None,
            "foot_before": None,
            "gait_before": None,
            "pressure_before": None,
            "daily_before": None,
        }
        state["tail_windows"][key] = rec
    return rec


def append_packet(
    state: dict[str, Any] | None,
    packet: dict[str, Any],
    session: dict[str, Any],
    calibration: dict[str, Any] | None,
) -> tuple[dict[str, Any], bool]:
    """패킷 하나를 증분 반영한다. 전체 재구성이 필요하면 needs_rebuild=True."""
    signature = calibration_signature(calibration)
    is_public_replay = (session.get("replay_source") or "") == "simul_public_imu"
    if state is None or state.get("version") != STATE_VERSION:
        state = new_state()
        state["calibration_signature"] = signature
        state["source"] = session["source"]
        state["processing"]["actual_calibration_allowed"] = session["source"] == "arduino_realtime" and not is_public_replay
    if state.get("calibration_signature") != signature or state.get("source") != session["source"]:
        return state, True
    if state["processing"].get("actual_calibration_allowed") != (session["source"] == "arduino_realtime" and not is_public_replay):
        return state, True

    side = packet["side"]
    t0_ms = float(packet["t0_ms"])
    seq = int(packet["seq"])
    key = state["last_packet_key"].get(side)
    if key is not None and (t0_ms < float(key[0]) or (t0_ms == float(key[0]) and seq < int(key[1]))):
        return state, True

    try:
        raw_rows = json.loads(packet["rows_json"]) if isinstance(packet.get("rows_json"), str) else packet["rows_json"]
    except (TypeError, ValueError):
        return state, True
    try:
        sensor_meta = json.loads(packet.get("meta_json") or "{}") if isinstance(packet.get("meta_json"), str) else (packet.get("meta_json") or {})
    except (TypeError, ValueError):
        sensor_meta = {}
    rows, info = transform_packet_rows(
        raw_rows,
        side=side,
        source=session["source"],
        is_public_replay=is_public_replay,
        sensor_meta=sensor_meta,
        calibration=calibration,
    )
    abs_values = [t0_ms + float(row[0]) for row in rows]
    raw_pressure_rows = info.get("pressure_raw_rows") or []
    adc_directions = info.get("pressure_adc_direction") or {"heel": "unknown", "ball": "unknown"}
    window_starts = [int(math.floor(abs_ms / WINDOW_MS)) * WINDOW_MS for abs_ms in abs_values]
    first_new = min(window_starts) if window_starts else None
    last_new = max(window_starts) if window_starts else None
    state_first = state.get("first_window")
    state_last = state.get("last_window_start")
    tail_start = state.get("tail_start")
    if state_first is not None and first_new is not None:
        if first_new < int(state_first):
            return state, True
        if tail_start is not None and first_new < int(tail_start):
            return state, True
        if state.get("min_abs") is not None and min(abs_values) < float(state["min_abs"]) - 1e-9:
            return state, True
    if last_new is not None and state_last is not None and last_new < int(state_last):
        # 최근 테일 창이면 재처리 가능하지만, feature_series의 과거 순서 보존을 위해
        # 같은 발의 시간 역순은 전체 재구성으로 처리한다.
        return state, True

    state["last_packet_key"][side] = [t0_ms, seq]
    if not isinstance(state.get("last_packet_info"), dict):
        state["last_packet_info"] = {"left": None, "right": None}
    state["last_packet_info"][side] = {
        "t0_ms": t0_ms,
        "seq": seq,
        "received_at": packet.get("received_at"),
        "received_at_ms": _parse_received_at_ms(packet.get("received_at_ms") if packet.get("received_at_ms") is not None else packet.get("received_at")),
    }
    state["processing"]["packet_count"] = int(state["processing"].get("packet_count", 0)) + 1
    if info["unit_conversion_applied"]:
        state["processing"]["unit_conversion_applied_packets"] += 1
    if info.get("register_lsb_conversion_applied"):
        state["processing"]["register_lsb_conversion_packets"] += 1
    if info["imu_calibration_applied"]:
        state["processing"]["imu_calibration_applied_packets"] += 1
    if info["pressure_adc_conversion_applied"]:
        state["processing"]["pressure_adc_conversion_applied_packets"] += 1
    if info["pressure_adc_missing_calibration"]:
        state["processing"]["pressure_adc_missing_calibration_packets"] += 1
    if info["firmware_calibrated"]:
        state["processing"]["firmware_calibrated_packets"] += 1

    # 최근 버퍼는 전체 evaluate_session과 같은 패킷 도착 순서로 append한다.
    for row_index, (row, abs_ms) in enumerate(zip(rows, abs_values)):
        raw_pair = raw_pressure_rows[row_index] if row_index < len(raw_pressure_rows) else None
        sample = {
            "side": side,
            "abs_ms": abs_ms,
            "rel_ms": float(row[0]),
            "heel": float(row[1]),
            "ball": float(row[2]),
            "raw_heel": raw_pair[0] if raw_pair else None,
            "raw_ball": raw_pair[1] if raw_pair else None,
            "adc_direction_heel": adc_directions.get("heel", "unknown"),
            "adc_direction_ball": adc_directions.get("ball", "unknown"),
            "ax": float(row[5]),
            "ay": float(row[6]),
            "az": float(row[7]),
            "gx": float(row[8]),
            "gy": float(row[9]),
            "gz": float(row[10]),
            "window_start_ms": int(math.floor(abs_ms / WINDOW_MS)) * WINDOW_MS,
            "bin_idx": max(0, min(SUB_BINS_PER_WINDOW - 1, int(math.floor((abs_ms - int(math.floor(abs_ms / WINDOW_MS)) * WINDOW_MS) / 100.0)))),
            "seq": seq,
        }
        state["feature_series"][side].append(
            {"side": side, **{k: sample[k] for k in ("abs_ms", "rel_ms", "heel", "ball", "ax", "ay", "az", "gx", "gy", "gz")}}
        )
        if len(state["feature_series"][side]) > FEATURE_BUFFER:
            state["feature_series"][side] = state["feature_series"][side][-FEATURE_BUFFER:]
        if not is_public_replay:
            state["pressure_series"][side].append(
                {"abs_ms": sample["abs_ms"], "rel_ms": sample["rel_ms"], "heel": sample["heel"], "ball": sample["ball"]}
            )
            if len(state["pressure_series"][side]) > PRESSURE_BUFFER:
                state["pressure_series"][side] = state["pressure_series"][side][-PRESSURE_BUFFER:]

    if not rows or first_new is None or last_new is None:
        return state, False

    if state_first is None:
        state["first_window"] = first_new
        state["last_window_start"] = last_new
        state["min_abs"] = min(abs_values)
        state["max_abs"] = max(abs_values)
        state["tail_start"] = first_new
        for start in range(first_new, last_new + 1, WINDOW_MS):
            _ensure_window(state, start)
        affected = first_new
    else:
        old_last = int(state["last_window_start"])
        new_last = max(old_last, last_new)
        affected = first_new
        if last_new > old_last:
            for start in range(old_last + WINDOW_MS, new_last + WINDOW_MS, WINDOW_MS):
                _ensure_window(state, start)
            state["last_window_start"] = new_last
            affected = min(affected, old_last + WINDOW_MS)
        state["min_abs"] = min(float(state["min_abs"]), min(abs_values))
        state["max_abs"] = max(float(state["max_abs"]), max(abs_values))
        if tail_start is None:
            state["tail_start"] = affected

    for left_count, row in enumerate(rows):
        start = window_starts[left_count]
        rec = _ensure_window(state, start)
        if rec["measuring"] is None:
            rec["measuring"] = True
        if int(packet.get("measuring", 1)) == 0:
            rec["measuring"] = False
        wear_state = packet.get("wear_state") or "unconfirmed"
        if wear_state not in rec["wear"]:
            rec["wear"].append(wear_state)
        abs_ms = abs_values[left_count]
        raw_pair = raw_pressure_rows[left_count] if left_count < len(raw_pressure_rows) else None
        rec[side].append(
            {
                "side": side,
                "abs_ms": abs_ms,
                "rel_ms": float(row[0]),
                "heel": float(row[1]),
                "ball": float(row[2]),
                "raw_heel": raw_pair[0] if raw_pair else None,
                "raw_ball": raw_pair[1] if raw_pair else None,
                "adc_direction_heel": adc_directions.get("heel", "unknown"),
                "adc_direction_ball": adc_directions.get("ball", "unknown"),
                "ax": float(row[5]),
                "ay": float(row[6]),
                "az": float(row[7]),
                "gx": float(row[8]),
                "gy": float(row[9]),
                "gz": float(row[10]),
                "window_start_ms": start,
                "bin_idx": max(0, min(SUB_BINS_PER_WINDOW - 1, int(math.floor((abs_ms - start) / 100.0)))),
                "seq": seq,
            }
        )

    left_state = _foot_from_dict(state["left_foot"])
    right_state = _foot_from_dict(state["right_foot"])
    if not isinstance(state.get("gait"), dict) or "contact" not in state["gait"]:
        state["gait"] = new_gait_state()
    gait_state = state["gait"]
    starts_to_process = list(range(int(affected), int(state["last_window_start"]) + WINDOW_MS, WINDOW_MS))
    if not isinstance(state.get("daily"), dict):
        state["daily"] = {}
    if not isinstance(state.get("pressure_sensors"), dict) or "sensors" not in state["pressure_sensors"]:
        state["pressure_sensors"] = new_pressure_state()
    pressure_state = state["pressure_sensors"]
    restored_daily_dates: set[str] = set()
    for index, start in enumerate(starts_to_process):
        rec = _ensure_window(state, start)
        has_data = rec.get("measuring") is not None
        if index == 0:
            if rec.get("pressure_before") is not None:
                pressure_state = copy.deepcopy(rec["pressure_before"])
            else:
                rec["pressure_before"] = copy.deepcopy(pressure_state)
        else:
            rec["pressure_before"] = copy.deepcopy(pressure_state)
        day_key = kst_date_from_ms(start)
        if has_data:
            if day_key not in restored_daily_dates:
                if rec.get("daily_before") is not None:
                    state["daily"][day_key] = copy.deepcopy(rec["daily_before"])
                elif rec.get("contribution") is not None:
                    state["daily"].pop(day_key, None)
                else:
                    rec["daily_before"] = copy.deepcopy(state["daily"].get(day_key)) if day_key in state["daily"] else None
                restored_daily_dates.add(day_key)
            else:
                rec["daily_before"] = copy.deepcopy(state["daily"].get(day_key)) if day_key in state["daily"] else None
        if index == 0:
            if rec.get("foot_before") is not None:
                left_state = _foot_from_dict(rec["foot_before"].get("left"))
                right_state = _foot_from_dict(rec["foot_before"].get("right"))
            else:
                rec["foot_before"] = {"left": _foot_to_dict(left_state), "right": _foot_to_dict(right_state)}
            if rec.get("gait_before") is not None:
                gait_state = copy.deepcopy(rec["gait_before"])
            else:
                rec["gait_before"] = copy.deepcopy(gait_state)
        else:
            rec["foot_before"] = {"left": _foot_to_dict(left_state), "right": _foot_to_dict(right_state)}
            rec["gait_before"] = copy.deepcopy(gait_state)
        _subtract_contribution(state, rec.get("contribution"))
        window_samples = {"left": rec.get("left") or [], "right": rec.get("right") or []}
        pressure_unreliable = False
        if has_data:
            pressure_state = update_pressure_window(
                pressure_state,
                window_samples,
                valid=False,
                steps_total=0,
            )
            pressure_rel = current_foot_reliability(pressure_state, pressure_available=not is_public_replay)
            pressure_unreliable = bool((not is_public_replay) and not all(pressure_rel.values()))
        contribution, left_state, right_state, evidence, events = _process_window(
            start, rec, left_state, right_state, pressure_unreliable=pressure_unreliable
        )
        rec["contribution"] = contribution
        _add_contribution(state, contribution)
        state["last_evidence"] = evidence
        gait_samples = {"left": list(rec.get("left") or []), "right": list(rec.get("right") or [])}
        prev_key = _window_key(start - WINDOW_MS)
        prev_rec = state["tail_windows"].get(prev_key)
        if prev_rec is not None:
            gait_samples["left"].extend(prev_rec.get("left") or [])
            gait_samples["right"].extend(prev_rec.get("right") or [])
        gait_apply_window(
            gait_state,
            valid=evidence["status"] == "valid",
            stationary=bool(evidence.get("stationary")),
            events=events,
            samples_by_side=gait_samples,
        )
        if has_data:
            if evidence["status"] == "valid" and (int(contribution["steps_left"]) + int(contribution["steps_right"])) > 0:
                add_walking_stats(pressure_state, window_samples)
            day = state["daily"].setdefault(day_key, _new_daily_state())
            if not isinstance(day.get("gait"), dict) or "contact" not in day["gait"]:
                day["gait"] = new_gait_state()
            day["steps_left"] = int(day.get("steps_left", 0)) + int(contribution["steps_left"])
            day["steps_right"] = int(day.get("steps_right", 0)) + int(contribution["steps_right"])
            day["valid_seconds"] = int(day.get("valid_seconds", 0)) + int(contribution["valid"])
            day["insufficient_seconds"] = int(day.get("insufficient_seconds", 0)) + int(contribution["insufficient"])
            day["pressure_unreliable_seconds"] = int(day.get("pressure_unreliable_seconds", 0)) + (1 if contribution.get("pressure_unreliable") else 0)
            day["stationary_seconds"] = int(day.get("stationary_seconds", 0)) + (1 if contribution["stationary"] else 0)
            day["window_count"] = int(day.get("window_count", 0)) + 1
            abs_values = [float(sample["abs_ms"]) for side in ("left", "right") for sample in (rec.get(side) or [])]
            if abs_values:
                start_obs = min(abs_values)
                end_obs = max(abs_values)
                day["observed_start_ms"] = start_obs if day.get("observed_start_ms") is None else min(float(day["observed_start_ms"]), start_obs)
                day["observed_end_ms"] = end_obs if day.get("observed_end_ms") is None else max(float(day["observed_end_ms"]), end_obs)
            gait_apply_window(
                day["gait"],
                valid=evidence["status"] == "valid",
                stationary=bool(evidence.get("stationary")),
                events=events,
                samples_by_side=gait_samples,
            )
    state["left_foot"] = _foot_to_dict(left_state)
    state["right_foot"] = _foot_to_dict(right_state)
    state["gait"] = gait_state
    state["pressure_sensors"] = pressure_state

    # 오래된 테일 원본은 버리고 집계만 유지한다. 더 과거 패킷이 오면 전체 재구성한다.
    cutoff = int(state["last_window_start"]) - (TAIL_WINDOWS - 1) * WINDOW_MS
    new_tail_start = max(int(state["first_window"]), cutoff)
    state["tail_start"] = new_tail_start
    for key_str in list(state["tail_windows"].keys()):
        if int(key_str) < new_tail_start:
            del state["tail_windows"][key_str]
    return state, False


def _initial_base(session: dict[str, Any], calibration_info: dict[str, Any], *, is_public_replay: bool, source: str, source_info: dict[str, Any], pressure_available: bool) -> dict[str, Any]:
    return {
        "snapshot_version": "2e",
        "source": source,
        "source_label": source_info["source_label"],
        "data_kind": source_info["data_kind"],
        "source_note": source_info["source_note"],
        "replay": {
            "source": session.get("replay_source") or "",
            "file": session.get("replay_file") or None,
            "simul_participant_id": session.get("replay_participant_id") or None,
        }
        if is_public_replay
        else None,
        "session_id": session["session_id"],
        "participant_id": session["participant_id"],
        "device_pair_id": session["device_pair_id"],
        "measurement_active": bool(session["measurement_active"]),
        "wear_state": session["wear_state"],
        "wear_label": {"worn": "착용 확인", "not_worn": "미착용", "unconfirmed": "착용 미확인"}.get(session["wear_state"], session["wear_state"]),
        "closed": bool(session["closed"]),
        "last_packet_at": session.get("last_packet_at"),
        "packet_count": int(session.get("packet_count", 0)),
        "duplicate_count": int(session.get("duplicate_count", 0)),
        "conflict_count": int(session.get("conflict_count", 0)),
        "pressure_available": pressure_available,
        "rule_available": pressure_available,
        "steps": {"left": None if not pressure_available else 0, "right": None if not pressure_available else 0, "total": None if not pressure_available else 0},
        "stationary_seconds": None if not pressure_available else 0,
        "valid_seconds": 0,
        "insufficient_seconds": 0,
        "window_count": 0,
        "minute_buckets": [],
        "quality": "pending",
        "quality_label": "판정 보류",
        "reasons": ["수신된 패킷 없음"],
        "last_window": None,
        "last_measurement_ms": None,
        "pressure": {
            "left": {"heel": None, "ball": None, "series": []},
            "right": {"heel": None, "ball": None, "series": []},
        },
        "imu_series": {"left": [], "right": [], "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY}, "sample_rate_hz": IMU_TARGET_FS_HZ},
        "thresholds": None,
        "calibration": calibration_info,
        "ml_window": {
            "valid": False,
            "reason": "no_data",
            "sample_rate_hz": IMU_TARGET_FS_HZ,
            "window_samples": IMU_WINDOW_SAMPLES,
            "window_seconds": IMU_WINDOW_SECONDS,
            "sample_count_left": 0,
            "sample_count_right": 0,
            "span_ms_left": None,
            "span_ms_right": None,
            "sync_offset_ms": None,
        },
        "ml": None,
        "ml_models": {},
        "active_model": None,
        "active_model_label": None,
        "processing": {
            "actual_calibration_allowed": session["source"] == "arduino_realtime" and not is_public_replay,
            "packet_count": 0,
            "unit_conversion_applied_packets": 0,
            "register_lsb_conversion_packets": 0,
            "imu_calibration_applied_packets": 0,
            "pressure_adc_conversion_applied_packets": 0,
            "pressure_adc_missing_calibration_packets": 0,
            "firmware_calibrated_packets": 0,
        },
    }


def render_base(
    state: dict[str, Any],
    session: dict[str, Any],
    *,
    calibration_info: dict[str, Any],
    model_runtime: Any | None,
    ml_runner: Any | None,
    peer_wait_ms: float = 2000.0,
) -> dict[str, Any]:
    from . import realtime

    replay_source = session.get("replay_source") or ""
    is_public_replay = replay_source == "simul_public_imu"
    source = "simul_public_replay" if is_public_replay else session["source"]
    source_info = realtime.SOURCE_INFO.get(source, {"source_label": source, "data_kind": "unknown", "source_note": ""})
    pressure_available = not is_public_replay
    if state.get("first_window") is None:
        return realtime.evaluate_session(session, [], ml_runner=ml_runner, model_runtime=model_runtime, calibration=calibration_info)

    base = _initial_base(
        session,
        calibration_info,
        is_public_replay=is_public_replay,
        source=source,
        source_info=source_info,
        pressure_available=pressure_available,
    )
    feature_series = state.get("feature_series") or {"left": [], "right": []}
    pressure_series = state.get("pressure_series") or {"left": [], "right": []}
    packet_timing = state.get("last_packet_info") if isinstance(state.get("last_packet_info"), dict) else None
    interval_state = realtime.packet_interval_state(feature_series, packet_timing, peer_wait_ms=peer_wait_ms)
    pending_peer = bool(interval_state.get("pending"))
    if pending_peer:
        imu_window = realtime.pending_window_info(feature_series, interval_state)
    else:
        imu_window = realtime._build_imu_window(feature_series, packet_timing=packet_timing, peer_wait_ms=peer_wait_ms)
    imu_series = realtime._imu_series(feature_series)
    pressure_output: dict[str, Any] = {}
    for side in ("left", "right"):
        if not pressure_available:
            pressure_output[side] = {"heel": None, "ball": None, "series": []}
            continue
        samples = sorted(pressure_series.get(side) or [], key=lambda s: s["abs_ms"])
        latest = samples[-1] if samples else None
        pressure_output[side] = {
            "heel": latest["heel"] if latest else None,
            "ball": latest["ball"] if latest else None,
            "series": list(samples),
        }

    if model_runtime is not None:
        context = {
            "wear_state": session["wear_state"],
            "measurement_active": bool(session["measurement_active"]) and not bool(session["closed"]),
            "connection_status": "connected",
            "both_feet_valid": bool(imu_window["valid"]),
            "sensor_missing_reason": "awaiting_peer_packet" if pending_peer else (imu_window.get("reason") or "sensor_missing"),
            "sensor_units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
            "sample_rate_hz": IMU_TARGET_FS_HZ,
            "window_samples": IMU_WINDOW_SAMPLES,
            "calibration": calibration_info,
        }
        runtime = None
        if imu_window["valid"] and not pending_peer:
            # 동일 시간 구간(같은 격자·같은 원시 12채널)은 한 번만 추론하고 캐시를 재사용한다.
            import hashlib

            raw_window = imu_window.get("raw")
            raw_hash = hashlib.sha256(raw_window.tobytes()).hexdigest() if hasattr(raw_window, "tobytes") else ""
            active_name = getattr(model_runtime, "active_model", "")
            cache_key = f"{imu_window.get('grid_start_ms')}|{imu_window.get('grid_end_ms')}|{active_name}|{calibration_signature(calibration_info)}|{raw_hash}"
            cache = state.get("inference_cache") if isinstance(state.get("inference_cache"), dict) else None
            if cache is not None and cache.get("key") == cache_key and isinstance(cache.get("runtime"), dict):
                runtime = copy.deepcopy(cache["runtime"])
            else:
                runtime = model_runtime.predict_all(imu_window.get("features"), imu_window.get("raw"), context)
                state["inference_cache"] = {"key": cache_key, "runtime": copy.deepcopy(runtime)}
                active_result = runtime.get("active_result") or {}
                if active_result.get("prediction_status") == "predicted" and active_result.get("label"):
                    state["last_prediction"] = {
                        "label": active_result.get("label"),
                        "label_ko": active_result.get("label_ko"),
                        "model": active_result.get("model"),
                        "model_label": active_result.get("model_label"),
                        "model_version": active_result.get("model_version"),
                        "probabilities": copy.deepcopy(active_result.get("probabilities")),
                        "inference_ms": active_result.get("inference_ms"),
                        "window_start_ms": imu_window.get("grid_start_ms"),
                        "window_end_ms": imu_window.get("grid_end_ms"),
                        "last_measurement_ms": imu_window.get("last_sample_abs_ms", imu_window.get("grid_end_ms")),
                        "last_inference_at": session.get("latest_result_at"),
                        "ml": copy.deepcopy(active_result),
                    }
        else:
            # pending/불완전 창: 실제 모델 추론을 실행하지 않고 gating hold 결과만 만든다.
            runtime = model_runtime.predict_all(None, None, context)
        ml_models = runtime["models"]
        ml_output = runtime["active_result"]
        active_model = runtime["active_model"]
        active_model_label = runtime["active_model_label"]
    elif ml_runner is not None:
        feature_samples = sorted(
            list(feature_series.get("left") or []) + list(feature_series.get("right") or []),
            key=lambda s: (s["abs_ms"], s["side"]),
        )
        features_v1 = extract_features(feature_samples)
        max_abs = float(state["max_abs"])
        candidate_samples = [s for s in feature_samples if s["abs_ms"] >= max_abs - features_v1["window_ms"]]
        if features_v1["sample_count"] == 0 or not candidate_samples:
            ml_output = ml_runner.info()
            ml_output.update({"used": False, "label": None, "label_ko": None, "probabilities": None, "prediction_status": "hold", "hold_reason": "no_data", "note": "최근 2초 샘플 없음 — 추론 보류"})
        else:
            ml_output = ml_runner.predict(features_v1)
        ml_output["feature_sample_count"] = int(features_v1["sample_count"])
        ml_models = {}
        active_model = None
        active_model_label = None
    else:
        ml_output = realtime._not_connected_ml("학습된 모델 파일 미연결 — 예측값·정확도를 표시하지 않음")
        ml_models = {}
        active_model = None
        active_model_label = None

    entries = _all_window_reasons(state)
    reasons = list(entries)
    total_windows = int((int(state["last_window_start"]) - int(state["first_window"])) // WINDOW_MS) + 1
    if total_windows == 0:
        reasons.append("평가할 1초 창이 없음")
    if int(session.get("conflict_count", 0)) > 0:
        reasons.insert(0, f"중복 키 내용 충돌 {int(session['conflict_count'])}건 — 품질 불충분")
    if not pressure_available:
        reasons.append("압력센서 없음(IMU 전용 공개 데이터) — 규칙 기반 걸음 검출 미측정")
    reasons = list(dict.fromkeys(reasons))
    quality = "insufficient" if (state["insufficient_seconds"] > 0 or total_windows == 0 or int(session.get("conflict_count", 0)) > 0) else "valid"
    last_ev = state.get("last_evidence")
    last_window = None
    if pressure_available and isinstance(last_ev, dict):
        last_window = {
            "window_start_ms": last_ev["window_start_ms"],
            "window_end_ms": last_ev["window_end_ms"],
            "status": last_ev["status"],
            "pairing_status": last_ev["pairing_status"],
            "wear_state": last_ev["wear_state"],
            "stationary": bool(last_ev["stationary"]),
            "left_steps": int(last_ev["left_steps"]),
            "right_steps": int(last_ev["right_steps"]),
            "time_range_ok": bool(last_ev["time_range_ok"]),
            "reasons": list(last_ev["reasons"]),
        }
    minute_output: list[dict[str, Any]] = []
    if pressure_available:
        for key in sorted(state["minute_buckets"], key=lambda k: int(k)):
            bucket = state["minute_buckets"][key]
            copied = {k: copy.deepcopy(v) for k, v in bucket.items() if k != "reasons_by_window"}
            copied["reasons"] = _bucket_reasons(bucket)
            copied["quality"] = "insufficient" if copied["insufficient_seconds"] > 0 else "valid"
            copied["window_count"] = len(copied["window_starts_ms"])
            minute_output.append(copied)
    steps_output = {"left": int(state["steps_left"]), "right": int(state["steps_right"]), "total": int(state["steps_left"]) + int(state["steps_right"])} if pressure_available else {"left": None, "right": None, "total": None}
    stationary_output = int(state["stationary_seconds"]) if pressure_available else None
    rule_available = pressure_available

    base.update(
        {
            "steps": steps_output,
            "stationary_seconds": stationary_output,
            "valid_seconds": int(state["valid_seconds"]),
            "insufficient_seconds": int(state["insufficient_seconds"]),
            "window_count": total_windows,
            "minute_buckets": minute_output,
            "quality": quality,
            "quality_label": realtime.QUALITY_LABELS.get(quality, quality),
            "reasons": reasons,
            "last_window": last_window,
            "last_measurement_ms": float(state["max_abs"]),
            "pressure": pressure_output,
            "imu_series": imu_series,
            "thresholds": {
                "note": "합성 시험 전용 수치 — 실물에 적용하지 않음",
                "pressure_start": PRESSURE_START,
                "pressure_release": PRESSURE_RELEASE,
                "ball_step": BALL_STEP,
                "gyro_step": GYRO_STEP,
                "gyro_still": GYRO_STILL,
                "still_pressure": STILL_PRESSURE,
            },
            "rule_available": rule_available,
            "pressure_available": pressure_available,
            "ml": ml_output,
            "ml_models": ml_models,
            "active_model": active_model,
            "active_model_label": active_model_label,
            "ml_window": {k: v for k, v in imu_window.items() if k not in ("raw", "features")},
            "last_packet_at": session.get("last_packet_at"),
            "packet_count": int(session.get("packet_count", 0)),
            "duplicate_count": int(session.get("duplicate_count", 0)),
            "conflict_count": int(session.get("conflict_count", 0)),
            "processing": copy.deepcopy(state["processing"]),
            "pressure_sensors": summarize_pressure_sensors(state.get("pressure_sensors"), pressure_available=pressure_available),
            "gait_features": summarize_gait(
                state.get("gait"),
                pressure_available=pressure_available,
                steps=steps_output,
                stationary_seconds=stationary_output,
                activity_by_minute=[
                    {
                        "minute_start_ms": b["minute_start_ms"],
                        "steps_total": b["steps"]["total"],
                        "stationary_seconds": b["stationary_seconds"],
                        "valid_seconds": b["valid_seconds"],
                        "insufficient_seconds": b["insufficient_seconds"],
                    }
                    for b in minute_output
                ],
            ),
        }
    )
    if pending_peer:
        base["pending_inference"] = {
            "pending": True,
            "waiting_for": interval_state.get("waiting_for"),
            "arrived_side": interval_state.get("arrived_side"),
            "interval_t0_ms": interval_state.get("interval_t0_ms"),
            "common_t0_ms": interval_state.get("common_t0_ms"),
            "first_packet_received_at_ms": interval_state.get("first_packet_received_at_ms"),
            "allowed_wait_ms": interval_state.get("allowed_wait_ms"),
            "deadline_ms": interval_state.get("deadline_ms"),
            "remaining_wait_ms": None,
            "timed_out": False,
            "reason": "awaiting_peer_packet",
        }
        previous_prediction = state.get("last_prediction")
        if isinstance(previous_prediction, dict):
            base["previous_prediction"] = copy.deepcopy(previous_prediction)
        base["quality"] = "pending"
        base["quality_label"] = "판정 보류"
        reasons = list(base.get("reasons") or [])
        reason = "양발 동일 시간 구간 패킷 대기 중 — 대기 중에는 새 예측을 생성하지 않음"
        if reason not in reasons:
            reasons.append(reason)
        base["reasons"] = list(dict.fromkeys(reasons))
    return realtime.apply_processing_gates(base)


def build_state_by_replay(packets: list[dict[str, Any]], session: dict[str, Any], calibration: dict[str, Any] | None) -> dict[str, Any] | None:
    state = new_state()
    signature = calibration_signature(calibration)
    state["calibration_signature"] = signature
    state["source"] = session["source"]
    replay_source = session.get("replay_source") or ""
    is_public_replay = replay_source == "simul_public_imu"
    state["processing"]["actual_calibration_allowed"] = session["source"] == "arduino_realtime" and not is_public_replay
    for packet in packets:
        state, needs_rebuild = append_packet(state, packet, session, calibration)
        if needs_rebuild:
            # DB 정렬 순서(t0_ms, side, seq)로 재생하므로 정상적으로는 도달하지 않는다.
            # 보정값이 중간에 바뀐 경우 등은 새 상태로 다시 전체 재생한다.
            return None
    return state
