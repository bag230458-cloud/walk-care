from __future__ import annotations

import copy
import json
import math
from collections import deque
from datetime import datetime, timezone
from typing import Any

import numpy as np

from .imu_contract import (
    IMU_ACCEL_INCLUDES_GRAVITY,
    IMU_ACCEL_UNIT,
    IMU_CONTRACT_VERSION,
    IMU_GYRO_UNIT,
    IMU_TARGET_FS_HZ,
    IMU_WINDOW_SAMPLES,
    IMU_WINDOW_SECONDS,
)
from .calibration import transform_packet_rows
from .gait_features import new_gait_state, summarize_gait
from .pressure_quality import new_pressure_state, summarize as summarize_pressure_sensors
from .imu_features import extract_imu_features
from .ml_model import ModelRunner, extract_features
from .slipper import detect_steps

SENSOR_SOURCES = ("sensor_simulator", "arduino_realtime")
SOURCE_INFO = {
    "sensor_simulator": {
        "source_label": "센서 시뮬레이터 (가상 원시 입력 · 물리 단위)",
        "data_kind": "simulation",
        "source_note": "가상 원시 센서 데이터(물리 단위 m/s²·rad/s) — 실제 아두이노 실측 아님",
    },
    "arduino_realtime": {
        "source_label": "실제 아두이노 (실시간 수신 · 물리 단위)",
        "data_kind": "arduino_realtime",
        "source_note": "실제 아두이노 수신 데이터 — 실측 보정 상태 확인 필요",
    },
    "simul_public_replay": {
        "source_label": "SIMUL 공개 데이터 재생 (IMU 전용 · 물리 단위)",
        "data_kind": "public_replay_imu",
        "source_note": "SIMUL 공개 IMU 데이터 재생 — 압력센서 없음, 실제 아두이노 실측 아님",
    },
}
ACTIVITY_LABELS = {
    "walking": "걷기",
    "stationary": "정지",
    "measurement_stopped": "측정 중단",
    "not_worn": "미착용",
    "insufficient": "측정 불충분",
    "pending": "판정 보류",
}
CONNECTION_LABELS = {
    "connected": "연결됨 · 수신 중",
    "stale": "수신 지연",
    "offline": "연결 끊김",
    "no_data": "수신 없음",
}
WEAR_LABELS = {"worn": "착용 확인", "not_worn": "미착용", "unconfirmed": "착용 미확인"}
QUALITY_LABELS = {"valid": "유효", "insufficient": "측정 불충분", "pending": "판정 보류"}
DISPLAY_LABELS = {
    "walking": "현재 걷고 있어요",
    "pending": "양발 패킷 대기 중",
    "standing": "현재 서 있어요",
    "checking": "움직임 확인 중",
    "preparing": "측정 준비 중",
    "disconnected": "슬리퍼 연결 끊김",
    "measurement_stopped": "측정 중단",
    "not_worn": "미착용",
    "wear_unconfirmed": "착용 미확인",
    "calibration_required": "센서 보정 미완료",
    "insufficient": "측정 불충분",
    "hold": "판정 보류",
    "model_not_connected": "모델 미연결",
}


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def connection_status(last_packet_at: Any, now: datetime | None, stale_after_sec: float, offline_after_sec: float) -> str:
    last = _parse_dt(last_packet_at)
    if last is None:
        return "no_data"
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    age = max(0.0, (current - last).total_seconds())
    if age <= stale_after_sec:
        return "connected"
    if age <= offline_after_sec:
        return "stale"
    return "offline"



def apply_processing_gates(base: dict[str, Any]) -> dict[str, Any]:
    """패킷 처리 결과 중 보정 불가 항목을 스냅샷 상태·품질에 반영한다."""
    processing = base.get("processing")
    if not isinstance(processing, dict):
        return base
    if int(processing.get("pressure_adc_missing_calibration_packets") or 0) > 0:
        calibration = copy.deepcopy(base.get("calibration") or {})
        calibration["adc_calibration"] = {
            "required": True,
            "calibrated": False,
            "reason": "압력 ADC 무부하·착용 보정값이 없거나 두 값이 같아 변환할 수 없음",
        }
        if calibration.get("required") is True:
            if calibration.get("status") == "calibrated":
                calibration["status"] = "partial"
                calibration["label"] = "부분 보정 · 압력 ADC 보정 미완료"
            calibration["note"] = "압력 ADC 보정값이 없거나 무부하·착용 기준값이 같아 압력 측정이 불충분함"
        base["calibration"] = calibration
        if base.get("quality") == "valid":
            base["quality"] = "insufficient"
            base["quality_label"] = "측정 불충분"
        reasons = list(base.get("reasons") or [])
        reason = "압력 ADC 보정 미완료 — 압력 측정 불충분"
        if reason not in reasons:
            reasons.append(reason)
        base["reasons"] = list(dict.fromkeys(reasons))
    pressure_sensors = base.get("pressure_sensors")
    if isinstance(pressure_sensors, dict) and pressure_sensors.get("pressure_available"):
        foot_rel = pressure_sensors.get("foot_timing_reliable") or {}
        unreliable = [side for side in ("left", "right") if foot_rel.get(side) is False]
        if unreliable:
            base["rule_available"] = False
            base["rule_reliability"] = "pressure_saturation_contact_timing_uncertain"
            if base.get("quality") == "valid":
                base["quality"] = "insufficient"
                base["quality_label"] = "측정 불충분"
            reasons = list(base.get("reasons") or [])
            reason = "압력센서 장시간/반복 포화로 접촉·해제 시점 신뢰 불가 — 압력 기반 규칙·지표 판정 보류(IMU 모델과 분리)"
            if reason not in reasons:
                reasons.append(reason)
            base["reasons"] = list(dict.fromkeys(reasons))
            steps = base.get("steps") if isinstance(base.get("steps"), dict) else {"left": None, "right": None, "total": None}
            new_steps = {
                "left": None if not foot_rel.get("left", True) else steps.get("left"),
                "right": None if not foot_rel.get("right", True) else steps.get("right"),
                "total": None,
            }
            base["steps"] = new_steps
            base["stationary_seconds"] = None
            gait = base.get("gait_features")
            if isinstance(gait, dict):
                gait["steps"] = copy.deepcopy(new_steps)
                gait["stationary_seconds"] = None
                for side in unreliable:
                    for key in ("contact_time_ms", "step_interval_ms", "same_foot_contact_interval_ms", "heel_to_ball_ms"):
                        container = gait.get(key)
                        if isinstance(container, dict) and isinstance(container.get(side), dict):
                            emptied = {k: (0 if k == "count" else None) for k in container[side].keys()}
                            container[side] = emptied
                gait["contact_time_asymmetry_ms"] = None
                gait["contact_time_asymmetry_pct"] = None
                alt = gait.get("alternating_step_interval_ms")
                if isinstance(alt, dict):
                    gait["alternating_step_interval_ms"] = {k: (0 if k == "count" else None) for k in alt.keys()}
                gait["pressure_reliability"] = {
                    "overall": pressure_sensors.get("overall_reliability"),
                    "unreliable_feet": unreliable,
                    "note": "포화로 접촉·해제 시점을 신뢰할 수 없는 발의 압력 기반 지표는 null로 보류한다. IMU 기반 모델 추론과는 분리한다.",
                }
    return base

def _stopped_reasons(reasons: list[str], stopped_windows: set[int]) -> list[str]:
    mapped: list[str] = []
    for reason in reasons:
        updated = reason
        for window in stopped_windows:
            prefix = f"{window}ms 창: 미착용 구간"
            if updated.startswith(prefix):
                updated = updated.replace("미착용 구간", "측정 중단", 1)
        mapped.append(updated)
    return mapped


def _not_connected_ml(note: str) -> dict[str, Any]:
    return {
        "status": "not_connected",
        "enabled": False,
        "used": False,
        "prediction_status": "not_run",
        "hold_reason": None,
        "model": None,
        "model_label": None,
        "contract_version": "v1",
        "feature_window_ms": 2000,
        "feature_names": list(extract_features([])["values"].keys()),
        "model_version": None,
        "label": None,
        "label_ko": None,
        "probabilities": None,
        "inference_ms": None,
        "note": note,
    }


IMU_GRID_INTERVAL_MS = 1000.0 / float(IMU_TARGET_FS_HZ)  # 20ms @ 50Hz
IMU_GRID_SPAN_MS = float(IMU_WINDOW_SAMPLES - 1) * IMU_GRID_INTERVAL_MS  # 1980ms for 100 samples
IMU_GRID_JITTER_TOLERANCE_MS = 8.0  # 20ms 간격의 절반 미만: 이전 구간 샘플로 100개를 채우지 못하게 함
IMU_DUPLICATE_TIME_EPS_MS = 1e-6


PACKET_SAMPLE_SLOTS = IMU_TARGET_FS_HZ  # 1초 패킷 = 50Hz 기준 50행
PACKET_LAST_REL_MS = float(PACKET_SAMPLE_SLOTS - 1) * IMU_GRID_INTERVAL_MS  # 980ms
PACKET_T0_MATCH_TOLERANCE_MS = IMU_GRID_JITTER_TOLERANCE_MS


def _parse_received_ms(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp() * 1000.0
    return None


def derive_packet_timing(
    feature_series: dict[str, Any],
    packet_timing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """좌우 마지막 패킷의 t0_ms(패킷 측정 시작축)와 수신 시각을 구한다.

    feature_series 샘플은 abs_ms = t0_ms + rel_ms 관계를 보존하므로 마지막 샘플이
    누락돼도(예: 980ms 없음) 최신 샘플의 rel_ms로 원래 t0_ms를 복원할 수 있다.
    """
    result: dict[str, Any] = {}
    for side in ("left", "right"):
        info = packet_timing.get(side) if isinstance(packet_timing, dict) and isinstance(packet_timing.get(side), dict) else None
        t0_ms = None
        received_ms = None
        seq = None
        if info is not None:
            if isinstance(info.get("t0_ms"), (int, float)) and not isinstance(info["t0_ms"], bool):
                t0_ms = float(info["t0_ms"])
            received_ms = _parse_received_ms(info.get("received_at_ms") if info.get("received_at_ms") is not None else info.get("received_at"))
            seq = info.get("seq")
        if t0_ms is None:
            samples = sorted(feature_series.get(side) or [], key=lambda s: float(s["abs_ms"]))
            if samples:
                latest = samples[-1]
                t0_ms = float(latest["abs_ms"]) - float(latest.get("rel_ms", 0.0))
                if received_ms is None:
                    received_ms = _parse_received_ms(latest.get("received_at_ms"))
        result[side] = {"t0_ms": t0_ms, "received_at_ms": received_ms, "seq": seq}
    return result


def packet_interval_state(
    feature_series: dict[str, Any],
    packet_timing: dict[str, Any] | None = None,
    *,
    peer_wait_ms: float = 2000.0,
) -> dict[str, Any]:
    """좌우 최신 패킷의 t0_ms를 비교해 같은 1초 구간 확보/대기/종료 격자를 계산한다."""
    timing = derive_packet_timing(feature_series, packet_timing)
    left_t0 = timing["left"]["t0_ms"]
    right_t0 = timing["right"]["t0_ms"]
    base: dict[str, Any] = {
        "left_t0_ms": left_t0,
        "right_t0_ms": right_t0,
        "has_both_packets": left_t0 is not None and right_t0 is not None,
        "pending": False,
        "waiting_for": None,
        "arrived_side": None,
        "interval_t0_ms": None,
        "common_t0_ms": None,
        "first_packet_received_at_ms": None,
        "allowed_wait_ms": float(peer_wait_ms),
        "deadline_ms": None,
        "grid_end_ms": None,
        "grid_start_ms": None,
    }
    if left_t0 is None or right_t0 is None:
        return base
    if abs(left_t0 - right_t0) <= PACKET_T0_MATCH_TOLERANCE_MS:
        # 좌우 t0가 같은 1초 구간: 격자는 패킷 t0와 예정 슬롯(t0+980ms)으로 고정한다.
        common_t0 = max(left_t0, right_t0)
        grid_end = common_t0 + PACKET_LAST_REL_MS
        base.update(
            {
                "interval_t0_ms": common_t0,
                "common_t0_ms": common_t0,
                "grid_end_ms": grid_end,
                "grid_start_ms": grid_end - IMU_GRID_SPAN_MS,
            }
        )
        return base
    # 한쪽 패킷만 새 구간에 도착: 공통 구간이 확보될 때까지 pending
    if left_t0 > right_t0:
        arrived_side, waiting_for, newer_t0, received_ms = "left", "right", left_t0, timing["left"]["received_at_ms"]
        common_t0 = right_t0
    else:
        arrived_side, waiting_for, newer_t0, received_ms = "right", "left", right_t0, timing["right"]["received_at_ms"]
        common_t0 = left_t0
    deadline = (float(received_ms) + float(peer_wait_ms)) if received_ms is not None else None
    base.update(
        {
            "pending": True,
            "waiting_for": waiting_for,
            "arrived_side": arrived_side,
            "interval_t0_ms": newer_t0,
            "common_t0_ms": common_t0,
            "first_packet_received_at_ms": received_ms,
            "deadline_ms": deadline,
        }
    )
    return base


def pending_window_info(
    feature_series: dict[str, Any],
    interval_state: dict[str, Any],
) -> dict[str, Any]:
    left_all = sorted(feature_series.get("left") or [], key=lambda s: float(s["abs_ms"]))
    right_all = sorted(feature_series.get("right") or [], key=lambda s: float(s["abs_ms"]))
    return {
        "valid": False,
        "reason": "awaiting_peer_packet",
        "reason_detail": f"waiting_for_{interval_state.get('waiting_for')}_side_t0={interval_state.get('interval_t0_ms')}",
        "sample_rate_hz": IMU_TARGET_FS_HZ,
        "window_samples": IMU_WINDOW_SAMPLES,
        "window_seconds": IMU_WINDOW_SECONDS,
        "expected_samples": IMU_WINDOW_SAMPLES,
        "expected_interval_ms": IMU_GRID_INTERVAL_MS,
        "window_span_ms": IMU_GRID_SPAN_MS,
        "grid_tolerance_ms": IMU_GRID_JITTER_TOLERANCE_MS,
        "grid_start_ms": None,
        "grid_end_ms": None,
        "sample_count_left": len(left_all),
        "sample_count_right": len(right_all),
        "available_sample_count_left": len(left_all),
        "available_sample_count_right": len(right_all),
        "span_ms_left": (float(left_all[-1]["abs_ms"]) - float(left_all[0]["abs_ms"])) if len(left_all) > 1 else None,
        "span_ms_right": (float(right_all[-1]["abs_ms"]) - float(right_all[0]["abs_ms"])) if len(right_all) > 1 else None,
        "sync_offset_ms": None,
        "left": None,
        "right": None,
        "raw": None,
        "features": None,
    }


def _grid_side(
    samples: list[dict[str, Any]],
    *,
    side: str,
    grid_start_ms: float,
    grid_end_ms: float,
    tolerance_ms: float = IMU_GRID_JITTER_TOLERANCE_MS,
) -> tuple[list[dict[str, Any]] | None, str | None, dict[str, Any]]:
    """한 발의 최근 공통 2초 격자(50Hz 100슬롯)를 검증한다.

    - 마지막 100개를 무조건 자르지 않고 grid_start..grid_end 시간 범위 안의 샘플만 사용한다.
    - 각 슬롯(tolerance 포함)에 정확히 1개 샘플이 있어야 하며, 중복 시각·슬롯 중복·미할당 샘플은 불충분이다.
    - 작은 타임스탬프 지터는 슬롯 tolerance로 허용하지만, 빠진 슬롯을 이전 샘플로 채우지 않는다.
    """
    meta: dict[str, Any] = {
        "side": side,
        "available_samples": len(samples),
        "sample_count": 0,
        "unique_count": 0,
        "span_ms": None,
        "grid_start_ms": grid_start_ms,
        "grid_end_ms": grid_end_ms,
        "expected_samples": IMU_WINDOW_SAMPLES,
        "expected_interval_ms": IMU_GRID_INTERVAL_MS,
        "grid_tolerance_ms": tolerance_ms,
        "missing_slots_ms": [],
        "duplicate_times_ms": [],
        "duplicate_slots_ms": [],
        "unassigned_sample_times_ms": [],
        "max_jitter_ms": None,
        "valid": False,
    }
    if not samples:
        meta["reason_detail"] = f"{side}_no_samples"
        return None, "insufficient_window", meta
    ordered = sorted(samples, key=lambda s: float(s["abs_ms"]))
    lower = grid_start_ms - tolerance_ms - 1e-9
    upper = grid_end_ms + tolerance_ms + 1e-9
    candidates = [s for s in ordered if lower <= float(s["abs_ms"]) <= upper]
    meta["sample_count"] = len(candidates)
    # 비유한 센서값은 결측으로 처리
    for sample in candidates:
        for key in ("ax", "ay", "az", "gx", "gy", "gz"):
            if not math.isfinite(float(sample[key])):
                meta["reason_detail"] = f"{side}_non_finite_sensor_value"
                meta["span_ms"] = float(candidates[-1]["abs_ms"] - candidates[0]["abs_ms"]) if len(candidates) > 1 else 0.0
                return None, "sensor_missing", meta
    times = [float(s["abs_ms"]) for s in candidates]
    meta["unique_count"] = len({round(t, 6) for t in times})
    if len(times) > 1:
        meta["span_ms"] = float(times[-1] - times[0])
    else:
        meta["span_ms"] = 0.0 if times else None
    duplicate_times = [
        times[i] for i in range(1, len(times)) if abs(times[i] - times[i - 1]) <= IMU_DUPLICATE_TIME_EPS_MS
    ]
    meta["duplicate_times_ms"] = duplicate_times
    slots: dict[int, list[dict[str, Any]]] = {i: [] for i in range(IMU_WINDOW_SAMPLES)}
    unassigned: list[float] = []
    jitters: list[float] = []
    for sample in candidates:
        t = float(sample["abs_ms"])
        idx = int(round((t - grid_start_ms) / IMU_GRID_INTERVAL_MS))
        slot_t = grid_start_ms + idx * IMU_GRID_INTERVAL_MS
        if idx < 0 or idx >= IMU_WINDOW_SAMPLES or abs(t - slot_t) > tolerance_ms + 1e-9:
            unassigned.append(t)
            continue
        slots[idx].append(sample)
        jitters.append(abs(t - slot_t))
    missing_slots = [grid_start_ms + i * IMU_GRID_INTERVAL_MS for i in range(IMU_WINDOW_SAMPLES) if not slots[i]]
    duplicate_slots = [grid_start_ms + i * IMU_GRID_INTERVAL_MS for i in range(IMU_WINDOW_SAMPLES) if len(slots[i]) > 1]
    meta["missing_slots_ms"] = missing_slots
    meta["duplicate_slots_ms"] = duplicate_slots
    meta["unassigned_sample_times_ms"] = unassigned
    meta["max_jitter_ms"] = max(jitters) if jitters else None
    if duplicate_times or missing_slots or duplicate_slots or unassigned or len(candidates) != IMU_WINDOW_SAMPLES:
        parts = []
        if duplicate_times:
            parts.append(f"{side}_duplicate_times={len(duplicate_times)}")
        if missing_slots:
            parts.append(f"{side}_missing_slots={len(missing_slots)}")
        if duplicate_slots:
            parts.append(f"{side}_duplicate_slots={len(duplicate_slots)}")
        if unassigned:
            parts.append(f"{side}_unassigned={len(unassigned)}")
        if len(candidates) != IMU_WINDOW_SAMPLES:
            parts.append(f"{side}_candidate_count={len(candidates)}")
        meta["reason_detail"] = ",".join(parts) or f"{side}_incomplete_grid"
        return None, "insufficient_window", meta
    matched = [slots[i][0] for i in range(IMU_WINDOW_SAMPLES)]
    # 파형/센서값 유한성 재확인 및 메타 갱신
    meta["valid"] = True
    meta["sample_count"] = IMU_WINDOW_SAMPLES
    meta["unique_count"] = IMU_WINDOW_SAMPLES
    meta["span_ms"] = float(matched[-1]["abs_ms"] - matched[0]["abs_ms"])
    return matched, None, meta


def _build_imu_window(
    feature_series: dict[str, deque[dict[str, Any]]],
    *,
    packet_timing: dict[str, Any] | None = None,
    peer_wait_ms: float = 2000.0,
) -> dict[str, Any]:
    left_all = sorted(feature_series["left"], key=lambda s: float(s["abs_ms"]))
    right_all = sorted(feature_series["right"], key=lambda s: float(s["abs_ms"]))
    interval = packet_interval_state(feature_series, packet_timing, peer_wait_ms=peer_wait_ms)
    if interval.get("pending"):
        return pending_window_info({"left": left_all, "right": right_all}, interval)
    info: dict[str, Any] = {
        "valid": False,
        "reason": None,
        "reason_detail": None,
        "sample_rate_hz": IMU_TARGET_FS_HZ,
        "window_samples": IMU_WINDOW_SAMPLES,
        "window_seconds": IMU_WINDOW_SECONDS,
        "expected_samples": IMU_WINDOW_SAMPLES,
        "expected_interval_ms": IMU_GRID_INTERVAL_MS,
        "window_span_ms": IMU_GRID_SPAN_MS,
        "grid_tolerance_ms": IMU_GRID_JITTER_TOLERANCE_MS,
        "grid_start_ms": interval.get("grid_start_ms"),
        "grid_end_ms": interval.get("grid_end_ms"),
        "sample_count_left": 0,
        "sample_count_right": 0,
        "available_sample_count_left": len(left_all),
        "available_sample_count_right": len(right_all),
        "span_ms_left": None,
        "span_ms_right": None,
        "sync_offset_ms": None,
        "left": None,
        "right": None,
        "raw": None,
        "features": None,
    }
    if not left_all or not right_all:
        info["reason"] = "insufficient_window"
        info["reason_detail"] = "left_missing" if not left_all else "right_missing"
        return info
    # 공통 패킷 t0_ms와 예정 샘플링 축(t0+980ms)으로 2초 격자를 고정한다.
    # 양쪽 마지막 샘플이 함께 누락돼도 격자가 이동해 이전 샘플로 채워지지 않는다.
    grid_start = interval.get("grid_start_ms")
    grid_end = interval.get("grid_end_ms")
    if grid_start is None or grid_end is None:
        # 패킷 t0를 복원할 수 없는 특수 입력은 최신 샘플 기준으로 임의 보정하지 않고 보류한다.
        info["reason"] = "insufficient_window"
        info["reason_detail"] = "packet_t0_unavailable"
        return info
    grid_start = float(grid_start)
    grid_end = float(grid_end)
    info["grid_start_ms"] = grid_start
    info["grid_end_ms"] = grid_end
    # 기존 최신 시각 급차이 오류 코드(연결/시간 동기화)는 격자 검사 전에 유지한다.
    latest_diff = abs(float(left_all[-1]["abs_ms"]) - float(right_all[-1]["abs_ms"]))
    info["sync_offset_ms"] = latest_diff
    if latest_diff > 500.0:
        info["reason"] = "sensor_missing"
        info["reason_detail"] = f"latest_sample_gap_ms={latest_diff}"
        return info
    if latest_diff > 60.0:
        info["reason"] = "sensor_sync_mismatch"
        info["reason_detail"] = f"latest_sample_gap_ms={latest_diff}"
        return info
    left_win, left_reason, left_meta = _grid_side(left_all, side="left", grid_start_ms=grid_start, grid_end_ms=grid_end)
    right_win, right_reason, right_meta = _grid_side(right_all, side="right", grid_start_ms=grid_start, grid_end_ms=grid_end)
    info["sample_count_left"] = left_meta["sample_count"]
    info["sample_count_right"] = right_meta["sample_count"]
    info["span_ms_left"] = left_meta["span_ms"]
    info["span_ms_right"] = right_meta["span_ms"]
    info["left"] = {k: v for k, v in left_meta.items() if k not in ("side",)}
    info["right"] = {k: v for k, v in right_meta.items() if k not in ("side",)}
    if left_win is None or right_win is None:
        info["reason"] = left_reason or right_reason or "insufficient_window"
        details = [m.get("reason_detail") for m in (left_meta, right_meta) if m.get("reason_detail")]
        info["reason_detail"] = "; ".join(details) or info["reason"]
        return info
    sync_offset = float(abs(float(left_win[-1]["abs_ms"]) - float(right_win[-1]["abs_ms"])))
    info["sync_offset_ms"] = sync_offset
    if sync_offset > 60.0:
        info["reason"] = "sensor_sync_mismatch"
        info["reason_detail"] = f"matched_last_sample_gap_ms={sync_offset}"
        return info
    la = np.array([[s["ax"], s["ay"], s["az"]] for s in left_win], dtype=np.float64)
    lg = np.array([[s["gx"], s["gy"], s["gz"]] for s in left_win], dtype=np.float64)
    ra = np.array([[s["ax"], s["ay"], s["az"]] for s in right_win], dtype=np.float64)
    rg = np.array([[s["gx"], s["gy"], s["gz"]] for s in right_win], dtype=np.float64)
    features = extract_imu_features(la, lg, ra, rg, sample_rate_hz=IMU_TARGET_FS_HZ, window_samples=IMU_WINDOW_SAMPLES)
    if not features["valid"]:
        info["reason"] = "insufficient_window"
        info["reason_detail"] = "feature_extraction_invalid"
        return info
    raw_window = np.concatenate([la, lg, ra, rg], axis=1).T.astype(np.float32)
    info["valid"] = True
    info["raw"] = raw_window
    info["features"] = features
    info["sample_count_left"] = IMU_WINDOW_SAMPLES
    info["sample_count_right"] = IMU_WINDOW_SAMPLES
    info["last_sample_abs_ms"] = max(float(left_win[-1]["abs_ms"]), float(right_win[-1]["abs_ms"]))
    return info


def _imu_series(feature_series: dict[str, deque[dict[str, Any]]], limit: int = 60) -> dict[str, Any]:
    out = {"left": [], "right": [], "units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY}, "sample_rate_hz": IMU_TARGET_FS_HZ}
    for side in ("left", "right"):
        samples = sorted(feature_series[side], key=lambda s: s["abs_ms"])[-limit:]
        out[side] = [
            {
                "abs_ms": s["abs_ms"],
                "rel_ms": s["rel_ms"],
                "ax": s["ax"], "ay": s["ay"], "az": s["az"],
                "gx": s["gx"], "gy": s["gy"], "gz": s["gz"],
            }
            for s in samples
        ]
    return out


def evaluate_session(
    session: dict[str, Any],
    packet_rows: list[dict[str, Any]],
    *,
    ml_runner: ModelRunner | None = None,
    model_runtime: Any | None = None,
    calibration: dict[str, Any] | None = None,
) -> dict[str, Any]:
    replay_source = session.get("replay_source") or ""
    is_public_replay = replay_source == "simul_public_imu"
    source = "simul_public_replay" if is_public_replay else session["source"]
    source_info = SOURCE_INFO.get(source, {"source_label": source, "data_kind": "unknown", "source_note": ""})
    pressure_available = not is_public_replay
    calibration_info = calibration or {
        "required": session["source"] == "arduino_realtime" and not is_public_replay,
        "status": "simulation" if session["source"] != "arduino_realtime" else "uncalibrated",
        "label": "시뮬레이션 · 실측 보정 아님" if session["source"] != "arduino_realtime" else "보정 미완료",
        "sides": {},
        "note": "",
    }
    base: dict[str, Any] = {
        "snapshot_version": "2e",
        "source": source,
        "source_label": source_info["source_label"],
        "data_kind": source_info["data_kind"],
        "source_note": source_info["source_note"],
        "replay": {
            "source": replay_source,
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
        "wear_label": WEAR_LABELS.get(session["wear_state"], session["wear_state"]),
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
        "quality_label": QUALITY_LABELS["pending"],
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
        "ml": _not_connected_ml("학습된 모델 파일 미연결 — 예측값·정확도를 표시하지 않음"),
        "ml_models": {},
        "active_model": None,
        "active_model_label": None,
        "processing": {
            "actual_calibration_allowed": session["source"] == "arduino_realtime" and not is_public_replay,
            "packet_count": len(packet_rows),
            "unit_conversion_applied_packets": 0,
            "register_lsb_conversion_packets": 0,
            "imu_calibration_applied_packets": 0,
            "pressure_adc_conversion_applied_packets": 0,
            "pressure_adc_missing_calibration_packets": 0,
            "firmware_calibrated_packets": 0,
        },
        "gait_features": summarize_gait(
            new_gait_state(),
            pressure_available=pressure_available,
            steps={"left": None if not pressure_available else 0, "right": None if not pressure_available else 0, "total": None if not pressure_available else 0},
            stationary_seconds=None if not pressure_available else 0,
            activity_by_minute=[],
        ),
        "pressure_sensors": summarize_pressure_sensors(new_pressure_state(), pressure_available=pressure_available),
    }
    if not packet_rows:
        if model_runtime is not None:
            context = {
                "wear_state": session["wear_state"],
                "measurement_active": bool(session["measurement_active"]) and not bool(session["closed"]),
                "connection_status": "no_data",
                "both_feet_valid": False,
                "sensor_missing_reason": "no_data",
                "sensor_units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
                "sample_rate_hz": IMU_TARGET_FS_HZ,
                "window_samples": IMU_WINDOW_SAMPLES,
                "calibration": calibration_info,
            }
            runtime = model_runtime.predict_all(None, None, context)
            base.update(
                {
                    "ml_models": runtime["models"],
                    "ml": runtime["active_result"],
                    "active_model": runtime["active_model"],
                    "active_model_label": runtime["active_model_label"],
                }
            )
        return base

    v1_packets: list[dict[str, Any]] = []
    min_abs: float | None = None
    max_abs: float | None = None
    window_states: dict[int, dict[str, Any]] = {}
    pressure_series: dict[str, deque[dict[str, Any]]] = {
        "left": deque(maxlen=60),
        "right": deque(maxlen=60),
    }
    feature_series: dict[str, deque[dict[str, Any]]] = {
        "left": deque(maxlen=240),
        "right": deque(maxlen=240),
    }

    processing = base["processing"]
    for packet in packet_rows:
        side = packet["side"]
        t0_ms = float(packet["t0_ms"])
        raw_rows = json.loads(packet["rows_json"])
        try:
            sensor_meta = json.loads(packet.get("meta_json") or "{}")
        except (TypeError, ValueError):
            sensor_meta = {}
        rows, processing_info = transform_packet_rows(
            raw_rows,
            side=side,
            source=session["source"],
            is_public_replay=is_public_replay,
            sensor_meta=sensor_meta,
            calibration=calibration_info,
        )
        if processing_info["unit_conversion_applied"]:
            processing["unit_conversion_applied_packets"] += 1
        if processing_info.get("register_lsb_conversion_applied"):
            processing["register_lsb_conversion_packets"] += 1
        if processing_info["imu_calibration_applied"]:
            processing["imu_calibration_applied_packets"] += 1
        if processing_info["pressure_adc_conversion_applied"]:
            processing["pressure_adc_conversion_applied_packets"] += 1
        if processing_info["pressure_adc_missing_calibration"]:
            processing["pressure_adc_missing_calibration_packets"] += 1
        if processing_info["firmware_calibrated"]:
            processing["firmware_calibrated_packets"] += 1
        v1_packets.append(
            {
                "format_version": "v1",
                "session_id": session["session_id"],
                "device_pair_id": packet.get("device_pair_id") or session["device_pair_id"],
                "side": side,
                "device_id": packet["device_id"],
                "boot_id": packet["boot_id"],
                "seq": packet["seq"],
                "t0_ms": t0_ms,
                "rows": rows,
            }
        )
        for row in rows:
            abs_ms = t0_ms + float(row[0])
            min_abs = abs_ms if min_abs is None else min(min_abs, abs_ms)
            max_abs = abs_ms if max_abs is None else max(max_abs, abs_ms)
            window_start = int(math.floor(abs_ms / 1000)) * 1000
            state = window_states.setdefault(window_start, {"measuring": True, "wear": set()})
            if int(packet["measuring"]) == 0:
                state["measuring"] = False
            state["wear"].add(packet["wear_state"])
            sample = {
                "side": side,
                "abs_ms": abs_ms,
                "rel_ms": float(row[0]),
                "heel": float(row[1]),
                "ball": float(row[2]),
                "ax": float(row[5]),
                "ay": float(row[6]),
                "az": float(row[7]),
                "gx": float(row[8]),
                "gy": float(row[9]),
                "gz": float(row[10]),
            }
            feature_series[side].append(sample)
            if pressure_available:
                pressure_series[side].append(
                    {"abs_ms": abs_ms, "rel_ms": float(row[0]), "heel": float(row[1]), "ball": float(row[2])}
                )

    if min_abs is None or max_abs is None:
        return base

    first_window = int(math.floor(min_abs / 1000)) * 1000
    last_window_start = int(math.floor(max_abs / 1000)) * 1000
    observation_end = last_window_start + 1000
    stopped_windows: set[int] = set()
    wear_intervals: list[dict[str, Any]] = []
    for window_start in range(first_window, observation_end, 1000):
        state = window_states.get(window_start)
        if state is None:
            continue
        if not state["measuring"]:
            wear_intervals.append({"start_ms": window_start, "end_ms": window_start + 1000, "worn": False})
            stopped_windows.add(window_start)
        elif state["wear"] == {"worn"}:
            wear_intervals.append({"start_ms": window_start, "end_ms": window_start + 1000, "worn": True})
        elif "not_worn" in state["wear"]:
            wear_intervals.append({"start_ms": window_start, "end_ms": window_start + 1000, "worn": False})
        elif "worn" in state["wear"] and len(state["wear"]) > 1:
            continue

    bundle = {
        "session_id": session["session_id"],
        "device_pair_id": session["device_pair_id"],
        "test_meta": {
            "closed": True,
            "observation_start_ms": first_window,
            "observation_end_ms": observation_end,
            "wear_intervals": wear_intervals,
        },
        "packets": v1_packets,
    }
    result = detect_steps(bundle)

    reasons = _stopped_reasons(list(result["reasons"]), stopped_windows)
    evidence = []
    for item in result["evidence"]:
        copied = dict(item)
        if copied["window_start_ms"] in stopped_windows:
            copied["reasons"] = _stopped_reasons(list(copied["reasons"]), stopped_windows)
            copied["wear_state"] = "measurement_stopped"
        evidence.append(copied)
    minute_buckets = []
    for bucket in result["minute_buckets"]:
        copied_bucket = copy.deepcopy(bucket)
        copied_bucket["reasons"] = _stopped_reasons(list(copied_bucket["reasons"]), stopped_windows)
        minute_buckets.append(copied_bucket)
    if int(session.get("conflict_count", 0)) > 0:
        result["quality"] = "insufficient"
        reasons.insert(0, f"중복 키 내용 충돌 {int(session['conflict_count'])}건 — 품질 불충분")
    quality = result["quality"]
    last_window = None
    if evidence:
        last = evidence[-1]
        last_window = {
            "window_start_ms": last["window_start_ms"],
            "window_end_ms": last["window_end_ms"],
            "status": last["status"],
            "pairing_status": last["pairing_status"],
            "wear_state": last["wear_state"],
            "stationary": bool(last["stationary"]),
            "left_steps": int(last["left_steps"]),
            "right_steps": int(last["right_steps"]),
            "time_range_ok": bool(last["time_range_ok"]),
            "reasons": list(last["reasons"]),
        }

    pressure_output: dict[str, Any] = {}
    for side in ("left", "right"):
        if not pressure_available:
            pressure_output[side] = {"heel": None, "ball": None, "series": []}
            continue
        samples = sorted(pressure_series[side], key=lambda s: s["abs_ms"])
        latest = samples[-1] if samples else None
        pressure_output[side] = {
            "heel": latest["heel"] if latest else None,
            "ball": latest["ball"] if latest else None,
            "series": list(samples),
        }

    imu_window = _build_imu_window(feature_series)
    imu_series = _imu_series(feature_series)
    if model_runtime is not None:
        context = {
            "wear_state": session["wear_state"],
            "measurement_active": bool(session["measurement_active"]) and not bool(session["closed"]),
            "connection_status": "connected",
            "both_feet_valid": bool(imu_window["valid"]),
            "sensor_missing_reason": imu_window.get("reason") or "sensor_missing",
            "sensor_units": {"accel": IMU_ACCEL_UNIT, "gyro": IMU_GYRO_UNIT, "accel_includes_gravity": IMU_ACCEL_INCLUDES_GRAVITY},
            "sample_rate_hz": IMU_TARGET_FS_HZ,
            "window_samples": IMU_WINDOW_SAMPLES,
            "calibration": calibration_info,
        }
        runtime = model_runtime.predict_all(imu_window.get("features"), imu_window.get("raw"), context)
        ml_models = runtime["models"]
        ml_output = runtime["active_result"]
        active_model = runtime["active_model"]
        active_model_label = runtime["active_model_label"]
    elif ml_runner is not None:
        feature_samples = sorted(
            list(feature_series["left"]) + list(feature_series["right"]),
            key=lambda s: (s["abs_ms"], s["side"]),
        )
        features_v1 = extract_features(feature_samples)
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
        ml_output = _not_connected_ml("학습된 모델 파일 미연결 — 예측값·정확도를 표시하지 않음")
        ml_models = {}
        active_model = None
        active_model_label = None

    if not pressure_available:
        reasons.append("압력센서 없음(IMU 전용 공개 데이터) — 규칙 기반 걸음 검출 미측정")
        steps_output = {"left": None, "right": None, "total": None}
        stationary_output = None
        minute_output: list[Any] = []
        last_window_output = None
        rule_available = False
    else:
        steps_output = result["steps"]
        stationary_output = result["stationary_seconds"]
        minute_output = minute_buckets
        last_window_output = last_window
        rule_available = True

    base.update(
        {
            "steps": steps_output,
            "stationary_seconds": stationary_output,
            "valid_seconds": result["valid_seconds"],
            "insufficient_seconds": result["insufficient_seconds"],
            "window_count": result["window_count"],
            "minute_buckets": minute_output,
            "quality": quality,
            "quality_label": QUALITY_LABELS.get(quality, quality),
            "reasons": list(dict.fromkeys(reasons)),
            "last_window": last_window_output,
            "last_measurement_ms": max_abs,
            "pressure": pressure_output,
            "imu_series": imu_series,
            "thresholds": result["thresholds"],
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
        }
    )
    # 전체 평가 경로에서도 증분 처리기와 동일한 방식으로 보행 특징을 계산한다.
    from . import sensor_incremental
    if pressure_available:
        gait_activity = [
            {
                "minute_start_ms": b["minute_start_ms"],
                "steps_total": b["steps"]["total"],
                "stationary_seconds": b["stationary_seconds"],
                "valid_seconds": b["valid_seconds"],
                "insufficient_seconds": b["insufficient_seconds"],
            }
            for b in minute_output
        ]
    else:
        gait_activity = []
    gait_state = None
    pressure_state = None
    try:
        state = sensor_incremental.build_state_by_replay(packet_rows, session, calibration_info)
        if state is not None:
            gait_state = state.get("gait")
            pressure_state = state.get("pressure_sensors")
    except Exception:
        gait_state = None
        pressure_state = None
    base["gait_features"] = summarize_gait(
        gait_state,
        pressure_available=pressure_available,
        steps=steps_output,
        stationary_seconds=stationary_output,
        activity_by_minute=gait_activity,
    )
    base["pressure_sensors"] = summarize_pressure_sensors(pressure_state, pressure_available=pressure_available)
    return apply_processing_gates(base)


def _activity_state(session: dict[str, Any], base: dict[str, Any], conn_status: str) -> str:
    if not bool(session["measurement_active"]) or bool(session["closed"]):
        return "measurement_stopped"
    if session["wear_state"] == "not_worn":
        return "not_worn"
    if session["wear_state"] != "worn":
        return "pending"
    if conn_status != "connected":
        return "pending"
    if not base.get("rule_available", True):
        return "pending"
    last = base.get("last_window")
    if not isinstance(last, dict):
        return "pending"
    if last.get("status") != "valid":
        return "insufficient"
    if int(last.get("left_steps", 0)) + int(last.get("right_steps", 0)) > 0:
        return "walking"
    if last.get("stationary"):
        return "stationary"
    return "pending"


def _force_hold(result: dict[str, Any], reason: str, note: str, *, clear_probabilities: bool) -> dict[str, Any]:
    updated = dict(result)
    updated.update(
        {
            "used": False,
            "prediction_status": "hold",
            "hold_reason": reason,
            "label": None,
            "label_ko": None,
            "probabilities": None if clear_probabilities else updated.get("probabilities"),
            "note": note,
        }
    )
    return updated


def _display_from_ml(base: dict[str, Any], session: dict[str, Any], conn_status: str, ml: dict[str, Any], ml_window: dict[str, Any], calibration: dict[str, Any]) -> dict[str, Any]:
    if not bool(session["measurement_active"]) or bool(session["closed"]):
        state, hold_reason = "measurement_stopped", "measurement_stopped"
    elif conn_status != "connected":
        state, hold_reason = "disconnected", "connection_not_connected"
    elif session["wear_state"] == "not_worn":
        state, hold_reason = "not_worn", "wear_not_worn"
    elif session["wear_state"] != "worn":
        state, hold_reason = "wear_unconfirmed", "wear_not_confirmed"
    elif isinstance(calibration, dict) and calibration.get("required") is True and calibration.get("status") != "calibrated":
        state, hold_reason = "calibration_required", "calibration_required"
    elif ml.get("prediction_status") == "predicted" and ml.get("label") in ("walking", "standing"):
        state, hold_reason = ml["label"], None
    elif ml.get("status") in ("not_connected", "error"):
        state, hold_reason = "model_not_connected", "model_not_connected"
    else:
        reason = ml.get("hold_reason")
        hold_reason = reason
        if reason == "awaiting_peer_packet":
            state, hold_reason = "pending", "awaiting_peer_packet"
        elif reason == "peer_packet_timeout":
            state, hold_reason = "insufficient", "peer_packet_timeout"
        elif reason in ("sensor_missing", "insufficient_window", "no_data", "sensor_missing_reason") or not ml_window.get("valid", False):
            if not ml_window.get("valid", False) and int(ml_window.get("sample_count_left") or 0) < 100 and int(ml_window.get("sample_count_right") or 0) < 100:
                state = "preparing"
            elif reason in ("insufficient_window", "no_data") and int(ml_window.get("sample_count_left") or 0) < 100 and int(ml_window.get("sample_count_right") or 0) < 100:
                state = "preparing"
            else:
                state = "checking" if reason in ("sensor_sync_mismatch", "low_confidence") else "hold"
        elif reason == "low_confidence":
            state = "checking"
        elif reason in ("model_disagreement", "model_rule_conflict"):
            state = "checking"
        elif reason == "feature_contract_mismatch" or reason == "unit_mismatch":
            state = "hold"
        else:
            state = "hold"
    return {
        "state": state,
        "label": DISPLAY_LABELS.get(state, "판정 보류"),
        "hold_reason": hold_reason,
        "model": ml.get("model"),
        "model_label": ml.get("model_label"),
        "model_version": ml.get("model_version"),
        "label_ko": ml.get("label_ko"),
        "probabilities": ml.get("probabilities"),
        "inference_ms": ml.get("inference_ms"),
    }


def finalize_snapshot(
    base: dict[str, Any],
    session: dict[str, Any],
    *,
    now: datetime | None = None,
    stale_after_sec: float = 2.5,
    offline_after_sec: float = 6.0,
) -> dict[str, Any]:
    snapshot = copy.deepcopy(base)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    conn_status = connection_status(session.get("last_packet_at"), current, stale_after_sec, offline_after_sec)
    state = _activity_state(session, snapshot, conn_status)
    snapshot.update(
        {
            "generated_at": current.isoformat(timespec="seconds"),
            "last_inference_at": session.get("latest_result_at"),
            "connection_status": conn_status,
            "connection_label": CONNECTION_LABELS[conn_status],
            "measurement_active": bool(session["measurement_active"]),
            "wear_state": session["wear_state"],
            "wear_label": WEAR_LABELS.get(session["wear_state"], session["wear_state"]),
            "closed": bool(session["closed"]),
            "activity_state": state,
            "activity_label": ACTIVITY_LABELS[state],
            "last_packet_at": session.get("last_packet_at"),
            "packet_count": int(session.get("packet_count", 0)),
            "duplicate_count": int(session.get("duplicate_count", 0)),
            "conflict_count": int(session.get("conflict_count", 0)),
        }
    )
    calibration = snapshot.get("calibration") or {}
    ml_window = snapshot.get("ml_window") or {}

    dynamic_reason = None
    dynamic_note = None
    if not bool(session["measurement_active"]) or bool(session["closed"]):
        dynamic_reason, dynamic_note = "measurement_stopped", "측정 중단으로 기존 예측값을 유지하지 않고 판정 보류"
    elif conn_status != "connected":
        dynamic_reason, dynamic_note = "connection_not_connected", "기기 연결이 끊겨 기존 예측값을 유지하지 않고 판정 보류"
    elif session["wear_state"] == "not_worn":
        dynamic_reason, dynamic_note = "wear_not_worn", "미착용으로 판정 보류"
    elif session["wear_state"] != "worn":
        dynamic_reason, dynamic_note = "wear_not_confirmed", "착용 미확인으로 판정 보류"
    elif isinstance(calibration, dict) and calibration.get("required") is True and calibration.get("status") != "calibrated":
        dynamic_reason, dynamic_note = "calibration_required", "실제 센서 보정이 완료되지 않아 판정 보류"

    ml_models = snapshot.get("ml_models")
    if not isinstance(ml_models, dict):
        ml_models = {}
    models_out: dict[str, Any] = {}
    for key, result in ml_models.items():
        if not isinstance(result, dict):
            continue
        if dynamic_reason:
            models_out[key] = _force_hold(result, dynamic_reason, dynamic_note or "판정 보류", clear_probabilities=True)
        else:
            models_out[key] = copy.deepcopy(result)
    snapshot["ml_models"] = models_out

    active_key = snapshot.get("active_model")
    active_raw = models_out.get(active_key) if active_key else None
    if active_raw is None and models_out:
        active_key = next(iter(models_out.keys()))
        active_raw = models_out.get(active_key)
    if active_raw is not None:
        active_effective = copy.deepcopy(active_raw)
    else:
        active_effective = copy.deepcopy(snapshot.get("ml") or _not_connected_ml("모델 미연결"))

    predicted = {k: v.get("label") for k, v in models_out.items() if v.get("used") and v.get("label") in ("walking", "standing")}
    disagreement = len(set(predicted.values())) > 1
    disagreeing_models = sorted(k for k in predicted if predicted[k] != (active_raw or {}).get("label")) if active_raw and active_raw.get("label") in ("walking", "standing") else []
    rule_available = bool(snapshot.get("rule_available", True))
    rule_state = snapshot.get("activity_state")
    model_label = active_raw.get("label") if active_raw and active_raw.get("label") in ("walking", "standing") else None
    rule_conflict = False
    rule_agreement = None
    if rule_available and model_label and rule_state in ("walking", "stationary"):
        rule_agreement = (model_label == ("walking" if rule_state == "walking" else "standing"))
        rule_conflict = not rule_agreement

    if active_effective.get("prediction_status") == "predicted" and active_effective.get("used") and active_effective.get("label"):
        if rule_conflict:
            active_effective = _force_hold(active_effective, "model_rule_conflict", "모델 예측과 압력센서 기반 규칙 결과가 달라 판정 보류", clear_probabilities=False)
        elif disagreement:
            active_effective = _force_hold(active_effective, "model_disagreement", "모델 간 예측 결과가 달라 판정 보류", clear_probabilities=False)
    snapshot["ml"] = active_effective
    snapshot["active_model"] = active_key
    snapshot["model_agreement"] = {
        "active_model": active_key,
        "predicted_labels": predicted,
        "all_agree": len(set(predicted.values())) <= 1,
        "disagreement": disagreement,
        "disagreeing_models": disagreeing_models,
        "agreeing_models": sorted(k for k, v in predicted.items() if (active_raw or {}).get("label") and v == (active_raw or {}).get("label")),
    }
    snapshot["model_rule"] = {
        "rule_available": rule_available,
        "rule_state": rule_state if rule_available else None,
        "model_label": model_label,
        "agreement": rule_agreement,
        "conflict": rule_conflict,
        "comparison": "available" if (rule_available and rule_agreement is not None) else "unavailable",
        "reason": None if rule_available else (snapshot.get("rule_reliability") or "rule_unavailable"),
    }
    alerts: list[dict[str, Any]] = []
    if conn_status != "connected":
        alerts.append({"code": "connection", "label": CONNECTION_LABELS[conn_status], "severity": "warn"})
    if not bool(session["measurement_active"]) or bool(session["closed"]):
        alerts.append({"code": "measurement_stopped", "label": "측정 중단", "severity": "warn"})
    if session["wear_state"] == "not_worn":
        alerts.append({"code": "not_worn", "label": "미착용", "severity": "info"})
    elif session["wear_state"] != "worn":
        alerts.append({"code": "wear_unconfirmed", "label": "착용 미확인", "severity": "warn"})
    if isinstance(calibration, dict) and calibration.get("required") is True and calibration.get("status") != "calibrated":
        alerts.append({"code": "calibration_required", "label": calibration.get("label") or "보정 미완료", "severity": "warn"})
    if not ml_window.get("valid", False):
        reason = ml_window.get("reason") or "sensor_missing"
        label = {"insufficient_window": "측정 데이터 부족", "sensor_missing": "한쪽/센서 데이터 누락", "sensor_sync_mismatch": "좌우 센서 시간 동기화 오차"}.get(reason, "센서 데이터 부족")
        if session["source"] != "sensor_simulator" or True:
            alerts.append({"code": reason, "label": label, "severity": "info" if reason == "insufficient_window" else "warn"})
    if active_raw and active_raw.get("hold_reason") == "low_confidence":
        alerts.append({"code": "low_confidence", "label": "분류 신뢰도 부족", "severity": "info"})
    if disagreement:
        alerts.append({"code": "model_disagreement", "label": "모델 간 예측 불일치", "severity": "warn"})
    if rule_conflict:
        alerts.append({"code": "model_rule_conflict", "label": "모델-압력 규칙 불일치", "severity": "warn"})
    snapshot["alerts"] = alerts
    snapshot["display"] = _display_from_ml(snapshot, session, conn_status, active_effective, ml_window, calibration)
    snapshot["model_inferred_at"] = snapshot.get("last_inference_at")
    pending_info = snapshot.get("pending_inference")
    if isinstance(pending_info, dict) and pending_info.get("pending"):
        now_ms = current.timestamp() * 1000.0
        deadline_ms = pending_info.get("deadline_ms")
        timed_out = bool(deadline_ms is not None and now_ms > float(deadline_ms))
        pending_info["timed_out"] = timed_out
        pending_info["remaining_wait_ms"] = max(0.0, float(deadline_ms) - now_ms) if deadline_ms is not None else None
        if timed_out:
            snapshot["quality"] = "insufficient"
            snapshot["quality_label"] = "측정 불충분"
            reasons = list(snapshot.get("reasons") or [])
            reason_text = "상대 발 패킷 대기 시간 초과 — 측정 불충분"
            if reason_text not in reasons:
                reasons.append(reason_text)
            snapshot["reasons"] = list(dict.fromkeys(reasons))
            snapshot["ml"] = _force_hold(
                active_effective,
                "peer_packet_timeout",
                "동일 시간 구간의 상대 발 패킷이 허용 대기 시간 안에 도착하지 않아 측정 불충분으로 판정 보류",
                clear_probabilities=True,
            )
            snapshot["ml_models"] = {
                key: _force_hold(value, "peer_packet_timeout", "상대 발 패킷 대기 시간 초과", clear_probabilities=True)
                if isinstance(value, dict)
                else value
                for key, value in (snapshot.get("ml_models") or {}).items()
            }
            if conn_status == "connected":
                snapshot["display"] = {
                    "state": "insufficient",
                    "label": DISPLAY_LABELS["insufficient"],
                    "hold_reason": "peer_packet_timeout",
                    "model": active_effective.get("model"),
                    "model_label": active_effective.get("model_label"),
                    "model_version": active_effective.get("model_version"),
                    "label_ko": active_effective.get("label_ko"),
                    "probabilities": None,
                    "inference_ms": active_effective.get("inference_ms"),
                }
    if conn_status in ("stale", "offline") and state == "pending":
        reasons = list(snapshot.get("reasons") or [])
        note = "기기 수신 지연으로 현재 상태 판정 보류" if conn_status == "stale" else "기기 연결 끊김으로 현재 상태 판정 보류"
        if note not in reasons:
            reasons.append(note)
        snapshot["reasons"] = reasons
    return snapshot
