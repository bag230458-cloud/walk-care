"""2A/2B: v1 가상 슬리퍼 묶음 검증, 짝짓기, 걸음/정지 검출.

이 모듈의 수치(압력 0/0.3/0.6/0.8, 각속도 0.1/0.5/0.7)는 합성 시험 전용이다.
실물 펌웨어의 보정값으로 사용하지 않는다.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Iterable

FORMAT_VERSION = "v1"
ROW_WIDTH = 11
SIDES = ("left", "right")
REQUIRED_NUMERIC_COLUMNS = (0, 1, 2, 5, 6, 7, 8, 9, 10)
NULL_COLUMNS = (3, 4)
SUB_BIN_MS = 100
WINDOW_MS = 1000
SUB_BINS_PER_WINDOW = WINDOW_MS // SUB_BIN_MS

# 2B 합성 시험 전용 문턱값
PRESSURE_START = 0.6
PRESSURE_RELEASE = 0.3
BALL_STEP = 0.6
GYRO_STEP = 0.5
GYRO_STILL = 0.1
STILL_PRESSURE = 0.6


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _fail(errors: list[str], message: str) -> None:
    errors.append(message)


def validate_row(row: Any, row_index: int | None = None) -> list[str]:
    """v1 한 행을 검증한다. 원시값 0은 유효하다."""
    where = f"행 {row_index}" if row_index is not None else "행"
    errors: list[str] = []
    if not isinstance(row, (list, tuple)):
        return [f"{where}: 배열이 아님"]
    if len(row) != ROW_WIDTH:
        return [f"{where}: 11칸이어야 함(현재 {len(row)}칸)"]
    for idx in REQUIRED_NUMERIC_COLUMNS:
        if not _is_number(row[idx]):
            _fail(errors, f"{where}: {idx}번째 값이 유한한 숫자가 아님")
    if _is_number(row[0]) and row[0] < 0:
        _fail(errors, f"{where}: 상대ms는 0 이상이어야 함")
    for idx in NULL_COLUMNS:
        if row[idx] is not None:
            _fail(errors, f"{where}: {idx}번째 값은 null이어야 함")
    return errors


def normalize_packet(packet: Any) -> tuple[dict[str, Any] | None, list[str]]:
    """패킷 하나를 검증하고 정규화한다."""
    errors: list[str] = []
    if not isinstance(packet, dict):
        return None, ["패킷이 객체가 아님"]
    version = packet.get("format_version")
    if version != FORMAT_VERSION:
        return None, [f"지원하지 않는 형식 버전: {version!r} (v1만 허용)"]
    session_id = packet.get("session_id")
    if not isinstance(session_id, str) or not session_id.strip():
        _fail(errors, "session_id가 비어 있음")
    side = packet.get("side")
    if side not in SIDES:
        _fail(errors, "side는 left 또는 right여야 함")
    for name in ("device_id", "boot_id"):
        value = packet.get(name)
        if not isinstance(value, str) or not value.strip():
            _fail(errors, f"{name}가 비어 있음")
    seq = packet.get("seq")
    if not _is_int(seq) or seq < 0:
        _fail(errors, "seq는 0 이상의 정수여야 함")
    device_pair_id = packet.get("device_pair_id")
    if device_pair_id is not None and (not isinstance(device_pair_id, str) or not device_pair_id.strip()):
        _fail(errors, "device_pair_id가 비어 있음")
    t0_ms = packet.get("t0_ms")
    if not _is_number(t0_ms) or t0_ms < 0:
        _fail(errors, "t0_ms는 0 이상의 유한한 숫자여야 함")
    rows = packet.get("rows")
    if not isinstance(rows, list):
        _fail(errors, "rows는 배열이어야 함")
        rows = []
    sensor_meta = {
        "imu_units": packet.get("imu_units", "common"),
        "imu_calibrated": packet.get("imu_calibrated", False),
        "pressure_mode": packet.get("pressure_mode", "normalized"),
    }
    if sensor_meta["imu_units"] not in ("common", "mpu6050_raw", "mpu6050_lsb"):
        _fail(errors, "imu_units는 common, mpu6050_raw, mpu6050_lsb 중 하나여야 함")
    if not isinstance(sensor_meta["imu_calibrated"], bool):
        _fail(errors, "imu_calibrated는 불리언이어야 함")
    if sensor_meta["pressure_mode"] not in ("normalized", "adc"):
        _fail(errors, "pressure_mode는 normalized 또는 adc여야 함")
    accel_range = packet.get("mpu6050_accel_range_g")
    gyro_range = packet.get("mpu6050_gyro_range_dps")
    if accel_range is not None:
        if accel_range not in (2, 4, 8, 16):
            _fail(errors, "mpu6050_accel_range_g는 2, 4, 8, 16 중 하나여야 함")
        else:
            sensor_meta["mpu6050_accel_range_g"] = accel_range
    if gyro_range is not None:
        if gyro_range not in (250, 500, 1000, 2000):
            _fail(errors, "mpu6050_gyro_range_dps는 250, 500, 1000, 2000 중 하나여야 함")
        else:
            sensor_meta["mpu6050_gyro_range_dps"] = gyro_range
    if sensor_meta["imu_units"] == "mpu6050_lsb":
        if sensor_meta.get("mpu6050_accel_range_g") is None:
            _fail(errors, "imu_units=mpu6050_lsb에는 mpu6050_accel_range_g가 필요함")
        if sensor_meta.get("mpu6050_gyro_range_dps") is None:
            _fail(errors, "imu_units=mpu6050_lsb에는 mpu6050_gyro_range_dps가 필요함")
    meta_provided = any(name in packet for name in ("imu_units", "imu_calibrated", "pressure_mode", "mpu6050_accel_range_g", "mpu6050_gyro_range_dps"))
    normalized_rows: list[list[Any]] = []
    for idx, row in enumerate(rows):
        row_errors = validate_row(row, idx)
        if row_errors:
            errors.extend(row_errors)
        else:
            if sensor_meta["pressure_mode"] == "adc":
                for col, label in ((1, "heel"), (2, "ball")):
                    value = row[col]
                    if not _is_number(value) or not (0.0 <= float(value) <= 4095.0):
                        errors.append(f"행 {idx}: ADC {label} 값은 0~4095 범위여야 함(현재 {value!r})")
            normalized_rows.append([row[0]] + [None if row[i] is None else row[i] for i in range(1, ROW_WIDTH)])
    if errors:
        return None, errors
    normalized_rows.sort(key=lambda r: (r[0], json.dumps(r, sort_keys=True, ensure_ascii=False)))
    canonical = {
        "format_version": FORMAT_VERSION,
        "session_id": session_id,
        "side": side,
        "device_id": packet["device_id"],
        "boot_id": packet["boot_id"],
        "device_pair_id": device_pair_id,
        "seq": seq,
        "t0_ms": t0_ms,
        "rows": normalized_rows,
    }
    hash_payload = dict(canonical)
    if meta_provided:
        hash_payload["sensor_meta"] = sensor_meta
    digest = hashlib.sha256(
        json.dumps(hash_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    return {**canonical, "sensor_meta": sensor_meta, "content_hash": digest}, []


def _extract_bundle(bundle: Any) -> tuple[dict[str, Any], list[Any], list[str]]:
    errors: list[str] = []
    if isinstance(bundle, list):
        return {}, bundle, errors
    if not isinstance(bundle, dict):
        return {}, [], ["묶음이 객체 또는 패킷 배열이 아님"]
    packets = bundle.get("packets")
    if not isinstance(packets, list):
        errors.append("packets는 패킷 배열이어야 함")
        packets = []
    session = bundle.get("session") if isinstance(bundle.get("session"), dict) else {}
    meta = bundle.get("test_meta") if isinstance(bundle.get("test_meta"), dict) else session.get("test_meta", {})
    info = {
        "session_id": bundle.get("session_id") or session.get("session_id"),
        "device_pair_id": bundle.get("device_pair_id") or session.get("device_pair_id"),
        "test_meta": meta if isinstance(meta, dict) else {},
    }
    return info, packets, errors


def _wear_state(meta: dict[str, Any], start_ms: int, end_ms: int) -> str:
    """[start,end) 전체가 착용으로 확인되는지 판정한다.

    worn=true 구간이 전체를 덮고, worn=false 구간이 겹치지 않아야 'worn'.
    착용 아님 구간이 겹치면 'not_worn', 덮이지 않은 틈이 있으면 'unconfirmed'.
    """
    intervals = meta.get("wear_intervals")
    if not isinstance(intervals, list) or not intervals:
        return "unconfirmed"
    parsed: list[tuple[float, float, bool]] = []
    for item in intervals:
        if not isinstance(item, dict):
            continue
        start, end, worn = item.get("start_ms"), item.get("end_ms"), item.get("worn")
        if _is_number(start) and _is_number(end) and end > start and isinstance(worn, bool):
            parsed.append((float(start), float(end), worn))
    if not parsed:
        return "unconfirmed"
    for start, end, worn in parsed:
        if not worn and start < end_ms and end > start_ms:
            return "not_worn"
    covered: list[tuple[float, float]] = []
    for start, end, worn in parsed:
        if worn and start < end_ms and end > start_ms:
            covered.append((max(start, start_ms), min(end, end_ms)))
    if not covered:
        return "unconfirmed"
    covered.sort()
    cursor = float(start_ms)
    for start, end in covered:
        if start > cursor + 1e-9:
            return "unconfirmed"
        cursor = max(cursor, end)
    return "worn" if cursor >= end_ms - 1e-9 else "unconfirmed"


def _window_starts(info_meta: dict[str, Any], samples: list[dict[str, Any]]) -> tuple[list[int], list[int], list[int]]:
    """평가할 1초 창 목록과 (관찰 범위 밖 샘플 수)를 반환한다."""
    start = info_meta.get("observation_start_ms")
    end = info_meta.get("observation_end_ms")
    if _is_number(start) and _is_number(end) and end > start and start >= 0:
        first = int(math.floor(start / WINDOW_MS)) * WINDOW_MS
        last = int(math.floor(math.nextafter(float(end), -math.inf) / WINDOW_MS)) * WINDOW_MS
        windows = list(range(first, last + 1, WINDOW_MS))
        outside = [s for s in samples if s["abs_ms"] < first or s["abs_ms"] >= last + WINDOW_MS]
        return windows, outside, []
    if not samples:
        return [], [], ["평가할 샘플이 없어 시간 창을 정할 수 없음"]
    first = min(s["window_start_ms"] for s in samples)
    last = max(s["window_start_ms"] for s in samples)
    return list(range(first, last + 1, WINDOW_MS)), [], []


def pair_bundle(bundle: Any) -> dict[str, Any]:
    """v1 묶음의 중복 제거·충돌 표시·정렬·1초 창 짝짓기."""
    info, raw_packets, bundle_errors = _extract_bundle(bundle)
    meta = info["test_meta"]
    closed = meta.get("closed") is True
    errors: list[str] = list(bundle_errors)
    rejected: list[dict[str, Any]] = []
    normalized: list[dict[str, Any]] = []

    for index, raw in enumerate(raw_packets):
        packet, packet_errors = normalize_packet(raw)
        if packet is None:
            rejected.append({"index": index, "errors": packet_errors})
            continue
        sid = info.get("session_id")
        if sid is not None and packet["session_id"] != sid:
            rejected.append({"index": index, "errors": [f"세션 불일치: {packet['session_id']!r} != {sid!r}"]})
            continue
        pair_id = info.get("device_pair_id")
        if pair_id is not None and raw.get("device_pair_id") is not None and raw.get("device_pair_id") != pair_id:
            rejected.append({"index": index, "errors": ["기기 쌍 불일치"]})
            continue
        normalized.append({"index": index, "packet": packet})

    # 중복 키: 세션·좌우·장치·부팅 ID·순번
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for item in normalized:
        p = item["packet"]
        key = (p["session_id"], p["side"], p["device_id"], p["boot_id"], p["seq"])
        groups.setdefault(key, []).append(item)

    duplicates: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    conflict_keys: set[tuple[Any, ...]] = set()
    accepted_packets: list[dict[str, Any]] = []
    for key, items in groups.items():
        hashes = {it["packet"]["content_hash"] for it in items}
        if len(hashes) > 1:
            conflict_keys.add(key)
            conflicts.append(
                {
                    "key": {
                        "session_id": key[0],
                        "side": key[1],
                        "device_id": key[2],
                        "boot_id": key[3],
                        "seq": key[4],
                    },
                    "content_hashes": sorted(hashes),
                    "packet_indexes": [it["index"] for it in items],
                    "reason": "같은 중복 키에 서로 다른 내용",
                }
            )
        else:
            accepted_packets.append(items[0]["packet"])
            for dup in items[1:]:
                duplicates.append(
                    {
                        "packet_index": dup["index"],
                        "kept_packet_index": items[0]["index"],
                        "key": {
                            "session_id": key[0],
                            "side": key[1],
                            "device_id": key[2],
                            "boot_id": key[3],
                            "seq": key[4],
                        },
                    }
                )

    identity_conflict = False
    session_ids = sorted({p["session_id"] for p in accepted_packets})
    if info.get("session_id") is None and len(session_ids) == 1:
        info["session_id"] = session_ids[0]
    elif info.get("session_id") is None and len(session_ids) > 1:
        errors.append(f"묶음 안에 서로 다른 세션이 있음: {session_ids}")
        identity_conflict = True
    pair_id = info.get("device_pair_id")
    if pair_id is None and accepted_packets:
        packet_pairs = sorted(
            {p.get("device_pair_id") for p in accepted_packets if p.get("device_pair_id")}
        )
        if len(packet_pairs) == 1:
            pair_id = packet_pairs[0]
            info["device_pair_id"] = pair_id
        elif len(packet_pairs) > 1:
            errors.append(f"묶음 안에 서로 다른 기기 쌍이 있음: {packet_pairs}")
            identity_conflict = True
        else:
            pair_id = "unpaired-device-pair"
            info["device_pair_id"] = pair_id
    if identity_conflict:
        accepted_packets = []

    samples: list[dict[str, Any]] = []
    out_of_order_packets = 0
    last_seq_by_side: dict[str, int] = {}
    for packet in accepted_packets:
        side = packet["side"]
        prev = last_seq_by_side.get(side)
        if prev is not None and packet["seq"] < prev:
            out_of_order_packets += 1
        last_seq_by_side[side] = max(prev if prev is not None else packet["seq"], packet["seq"])
        for row in packet["rows"]:
            abs_ms = float(packet["t0_ms"]) + float(row[0])
            window_start = int(math.floor(abs_ms / WINDOW_MS)) * WINDOW_MS
            bin_idx = int(math.floor((abs_ms - window_start) / SUB_BIN_MS))
            bin_idx = max(0, min(SUB_BINS_PER_WINDOW - 1, bin_idx))
            samples.append(
                {
                    "side": side,
                    "abs_ms": abs_ms,
                    "rel_ms": row[0],
                    "heel": row[1],
                    "ball": row[2],
                    "ax": row[5],
                    "ay": row[6],
                    "az": row[7],
                    "gx": row[8],
                    "gy": row[9],
                    "gz": row[10],
                    "window_start_ms": window_start,
                    "bin_idx": bin_idx,
                    "seq": packet["seq"],
                    "device_id": packet["device_id"],
                    "boot_id": packet["boot_id"],
                }
            )
    samples.sort(key=lambda s: (s["abs_ms"], s["side"], s["seq"]))

    window_starts, outside_samples, window_errors = _window_starts(meta, samples)
    errors.extend(window_errors)
    in_range = [s for s in samples if s["window_start_ms"] in set(window_starts)]
    by_window: dict[int, dict[str, list[dict[str, Any]]]] = {
        w: {"left": [], "right": []} for w in window_starts
    }
    for sample in in_range:
        by_window[sample["window_start_ms"]][sample["side"]].append(sample)
    for w in by_window:
        for side in SIDES:
            by_window[w][side].sort(key=lambda s: (s["abs_ms"], s["seq"]))

    windows: list[dict[str, Any]] = []
    for w in window_starts:
        left = by_window[w]["left"]
        right = by_window[w]["right"]
        left_bins = sorted({s["bin_idx"] for s in left})
        right_bins = sorted({s["bin_idx"] for s in right})
        missing_left = [i for i in range(SUB_BINS_PER_WINDOW) if i not in left_bins]
        missing_right = [i for i in range(SUB_BINS_PER_WINDOW) if i not in right_bins]
        time_range_ok = bool(left) and bool(right) and not missing_left and not missing_right
        if left and right:
            provisional = "complete" if time_range_ok else "pending"
            reason = "양발 공통 1초 묶음" if time_range_ok else "100ms 구간 범위 미달"
        elif left or right:
            provisional = "pending"
            reason = "한쪽 발만 도착"
        else:
            provisional = "pending"
            reason = "양발 모두 샘플 없음"
        status = provisional if not closed else ("complete" if (left and right and time_range_ok) else "incomplete")
        if closed and status == "incomplete":
            if not left and not right:
                reason = "양발 모두 누락"
            elif not left:
                reason = "왼발 누락"
            elif not right:
                reason = "오른발 누락"
            else:
                reason = "100ms 구간 범위 미달"
        windows.append(
            {
                "window_start_ms": w,
                "window_end_ms": w + WINDOW_MS,
                "status": status,
                "reason": reason,
                "left_count": len(left),
                "right_count": len(right),
                "sample_count": len(left) + len(right),
                "time_range_ok": time_range_ok,
                "missing_bins_left": missing_left,
                "missing_bins_right": missing_right,
                "left_samples": left,
                "right_samples": right,
            }
        )

    complete_count = sum(1 for w in windows if w["status"] == "complete")
    incomplete_count = sum(1 for w in windows if w["status"] == "incomplete")
    pending_count = sum(1 for w in windows if w["status"] == "pending")
    if errors or conflicts or rejected:
        pairing_status = "incomplete" if closed else "pending"
    elif not closed:
        pairing_status = "pending"
    elif windows and complete_count == len(windows):
        pairing_status = "complete"
    else:
        pairing_status = "incomplete"

    reasons: list[str] = []
    if conflicts:
        reasons.append("중복 키 내용 충돌")
    if rejected:
        reasons.append(f"거절된 패킷 {len(rejected)}개")
    if errors:
        reasons.extend(errors)
    if outside_samples:
        reasons.append(f"관찰 범위 밖 샘플 {len(outside_samples)}개")
    for w in windows:
        if w["status"] != "complete":
            reasons.append(f"{w['window_start_ms']}ms 창: {w['reason']}")

    summary = {
        "left_samples": sum(w["left_count"] for w in windows),
        "right_samples": sum(w["right_count"] for w in windows),
        "total_samples": sum(w["sample_count"] for w in windows),
        "window_count": len(windows),
        "complete_windows": complete_count,
        "incomplete_windows": incomplete_count,
        "pending_windows": pending_count,
        "time_range_ok": bool(windows) and complete_count == len(windows),
    }
    return {
        "format_version": FORMAT_VERSION,
        "session_id": info.get("session_id"),
        "device_pair_id": info.get("device_pair_id"),
        "closed": closed,
        "pairing_status": pairing_status,
        "summary": summary,
        "windows": windows,
        "duplicates": duplicates,
        "conflicts": conflicts,
        "rejected": rejected,
        "errors": errors,
        "reasons": reasons,
        "out_of_order_packets": out_of_order_packets,
        "out_of_range_samples": len(outside_samples),
        "samples": in_range,
    }


@dataclass
class FootState:
    armed: bool = False
    in_contact: bool = False
    ball_observed: bool = False
    gyro_observed: bool = False
    contact_started_ms: float | None = None
    contact_removed: bool = False

    def drop_contact(self) -> bool:
        """미완료 접촉을 미확인으로 버리고 초기 해제를 다시 요구한다."""
        had_contact = self.in_contact
        self.armed = False
        self.in_contact = False
        self.ball_observed = False
        self.gyro_observed = False
        self.contact_started_ms = None
        return had_contact


def _process_foot(
    samples: Iterable[dict[str, Any]],
    state: FootState,
    events: list[dict[str, Any]],
    side: str,
) -> dict[str, Any]:
    steps_before = len(events)
    for sample in samples:
        heel, ball = float(sample["heel"]), float(sample["ball"])
        mag = math.sqrt(float(sample["gx"]) ** 2 + float(sample["gy"]) ** 2 + float(sample["gz"]) ** 2)
        starts_contact = max(heel, ball) >= PRESSURE_START
        released = heel <= PRESSURE_RELEASE and ball <= PRESSURE_RELEASE
        if not state.in_contact:
            if released:
                state.armed = True
            elif starts_contact and state.armed:
                state.in_contact = True
                state.armed = False
                state.ball_observed = ball >= BALL_STEP
                state.gyro_observed = mag >= GYRO_STEP
                state.contact_started_ms = sample["abs_ms"]
                state.contact_removed = False
            continue
        # 접촉 중: 해제 샘플도 접촉 중 관찰로 포함한 뒤 해제를 판정한다.
        state.ball_observed = state.ball_observed or ball >= BALL_STEP
        state.gyro_observed = state.gyro_observed or mag >= GYRO_STEP
        if released:
            counted = state.ball_observed and state.gyro_observed
            if counted:
                events.append(
                    {
                        "side": side,
                        "type": "step",
                        "window_start_ms": sample["window_start_ms"],
                        "contact_started_ms": state.contact_started_ms,
                        "released_ms": sample["abs_ms"],
                        "ball_observed": state.ball_observed,
                        "gyro_observed": state.gyro_observed,
                    }
                )
            state.in_contact = False
            state.armed = True
            state.ball_observed = False
            state.gyro_observed = False
            state.contact_started_ms = None
    return {"steps": len(events) - steps_before}


def detect_steps(bundle: Any) -> dict[str, Any]:
    """2A 짝짓기 결과에 2B 걸음·정지 규칙을 적용한다."""
    pairing = pair_bundle(bundle)
    meta = _extract_bundle(bundle)[0]["test_meta"]
    left_state = FootState()
    right_state = FootState()
    events: list[dict[str, Any]] = []
    window_evidence: list[dict[str, Any]] = []
    stationary_seconds = 0
    valid_seconds = 0
    insufficient_seconds = 0
    reasons: list[str] = []
    unconfirmed_contacts_dropped = 0

    for w in pairing["windows"]:
        start, end = w["window_start_ms"], w["window_end_ms"]
        wear_state = _wear_state(meta, start, end)
        window_reasons: list[str] = []
        if w["status"] != "complete":
            window_reasons.append(f"불완전한 묶음: {w['reason']}")
        if wear_state != "worn":
            window_reasons.append("착용 미확인" if wear_state == "unconfirmed" else "미착용 구간")
        if window_reasons:
            if left_state.drop_contact():
                unconfirmed_contacts_dropped += 1
            if right_state.drop_contact():
                unconfirmed_contacts_dropped += 1
            insufficient_seconds += 1
            reasons.extend(f"{start}ms 창: {r}" for r in window_reasons)
            window_evidence.append(
                {
                    "window_start_ms": start,
                    "window_end_ms": end,
                    "status": "insufficient",
                    "pairing_status": w["status"],
                    "wear_state": wear_state,
                    "stationary": False,
                    "left_steps": 0,
                    "right_steps": 0,
                    "left_samples": w["left_count"],
                    "right_samples": w["right_count"],
                    "time_range_ok": w["time_range_ok"],
                    "missing_bins_left": w["missing_bins_left"],
                    "missing_bins_right": w["missing_bins_right"],
                    "reasons": window_reasons,
                }
            )
            continue

        valid_seconds += 1
        before = len(events)
        _process_foot(w["left_samples"], left_state, events, "left")
        _process_foot(w["right_samples"], right_state, events, "right")
        new_events = events[before:]
        left_steps = sum(1 for e in new_events if e["side"] == "left")
        right_steps = sum(1 for e in new_events if e["side"] == "right")

        all_samples = w["left_samples"] + w["right_samples"]
        stationary = bool(all_samples) and all(
            max(float(s["heel"]), float(s["ball"])) >= STILL_PRESSURE
            and math.sqrt(float(s["gx"]) ** 2 + float(s["gy"]) ** 2 + float(s["gz"]) ** 2) <= GYRO_STILL
            for s in all_samples
        )
        if stationary:
            stationary_seconds += 1
        window_evidence.append(
            {
                "window_start_ms": start,
                "window_end_ms": end,
                "status": "valid",
                "pairing_status": w["status"],
                "wear_state": wear_state,
                "stationary": stationary,
                "left_steps": left_steps,
                "right_steps": right_steps,
                "left_samples": w["left_count"],
                "right_samples": w["right_count"],
                "time_range_ok": w["time_range_ok"],
                "missing_bins_left": [],
                "missing_bins_right": [],
                "reasons": [],
            }
        )

    minute_map: dict[int, dict[str, Any]] = {}
    for item in window_evidence:
        minute_start = (int(item["window_start_ms"]) // 60_000) * 60_000
        bucket = minute_map.setdefault(
            minute_start,
            {
                "minute_start_ms": minute_start,
                "minute_end_ms": minute_start + 60_000,
                "steps": {"left": 0, "right": 0, "total": 0},
                "stationary_seconds": 0,
                "valid_seconds": 0,
                "insufficient_seconds": 0,
                "window_count": 0,
                "window_starts_ms": [],
                "reasons": [],
            },
        )
        bucket["window_count"] += 1
        bucket["window_starts_ms"].append(item["window_start_ms"])
        if item["status"] == "valid":
            bucket["valid_seconds"] += 1
            bucket["steps"]["left"] += item["left_steps"]
            bucket["steps"]["right"] += item["right_steps"]
            bucket["steps"]["total"] += item["left_steps"] + item["right_steps"]
            if item["stationary"]:
                bucket["stationary_seconds"] += 1
        else:
            bucket["insufficient_seconds"] += 1
            bucket["reasons"].extend(f"{item['window_start_ms']}ms 창: {r}" for r in item["reasons"])
    minute_buckets: list[dict[str, Any]] = []
    for minute_start in sorted(minute_map):
        bucket = minute_map[minute_start]
        bucket["quality"] = "insufficient" if bucket["insufficient_seconds"] > 0 else "valid"
        bucket["reasons"] = list(dict.fromkeys(bucket["reasons"]))
        minute_buckets.append(bucket)

    total_windows = len(pairing["windows"])
    final = pairing["closed"]
    batch_issues = bool(pairing["conflicts"] or pairing["rejected"] or pairing["errors"])
    quality = "valid"
    if not final:
        quality = "insufficient"
        reasons.append("시험 미마감: 명시적 마감 전에는 최종 판정하지 않음")
    if batch_issues:
        quality = "insufficient"
        if pairing["conflicts"]:
            reasons.append("중복 키 내용 충돌이 있어 묶음 품질이 불충분함")
        if pairing["rejected"]:
            reasons.append(f"거절된 패킷 {len(pairing['rejected'])}개가 있어 묶음 품질이 불충분함")
        reasons.extend(pairing["errors"])
    if total_windows == 0:
        quality = "insufficient"
        reasons.append("평가할 1초 창이 없음")
    if insufficient_seconds > 0:
        quality = "insufficient"
    if pairing["out_of_range_samples"] > 0:
        quality = "insufficient"
        reasons.append(f"관찰 범위 밖 샘플 {pairing['out_of_range_samples']}개")

    # 중복 이유 제거(순서 보존)
    reasons = list(dict.fromkeys(reasons))
    left_steps = sum(1 for e in events if e["side"] == "left")
    right_steps = sum(1 for e in events if e["side"] == "right")
    return {
        "format_version": FORMAT_VERSION,
        "session_id": pairing["session_id"],
        "device_pair_id": pairing["device_pair_id"],
        "final": final,
        "pairing_status": pairing["pairing_status"],
        "steps": {"left": left_steps, "right": right_steps, "total": left_steps + right_steps},
        "stationary_seconds": stationary_seconds,
        "valid_seconds": valid_seconds,
        "insufficient_seconds": insufficient_seconds,
        "window_count": total_windows,
        "minute_buckets": minute_buckets,
        "quality": quality,
        "reasons": reasons,
        "evidence": window_evidence,
        "events": events,
        "unconfirmed_contacts_dropped": unconfirmed_contacts_dropped,
        "pairing_summary": pairing["summary"],
        "duplicates": pairing["duplicates"],
        "conflicts": pairing["conflicts"],
        "rejected": pairing["rejected"],
        "thresholds": {
            "note": "합성 시험 전용 수치 — 실물에 적용하지 않음",
            "pressure_start": PRESSURE_START,
            "pressure_release": PRESSURE_RELEASE,
            "ball_step": BALL_STEP,
            "gyro_step": GYRO_STEP,
            "gyro_still": GYRO_STILL,
            "still_pressure": STILL_PRESSURE,
        },
    }
