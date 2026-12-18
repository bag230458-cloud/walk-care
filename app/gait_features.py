"""양발 압력 4채널 기반 보행 특징 누적기.

규칙 기반 걸음 이벤트(2B)와 검증된 압력 창만 사용한다. 임계값은 합성 시험 전용이며
실제 FSR402 보정 후 조정이 필요하다.
"""
from __future__ import annotations

import copy
import math
from typing import Any

from .slipper import BALL_STEP, PRESSURE_RELEASE, PRESSURE_START

SIDES = ("left", "right")


def new_gait_state() -> dict[str, Any]:
    return {
        "contact": {
            side: {"count": 0, "total_ms": 0.0, "sum_sq_ms": 0.0, "last_ms": None}
            for side in SIDES
        },
        "step_interval": {
            side: {"count": 0, "total_ms": 0.0, "sum_sq_ms": 0.0, "last_ms": None, "last_start_ms": None}
            for side in SIDES
        },
        "heel_to_ball": {
            side: {"count": 0, "total_ms": 0.0, "sum_sq_ms": 0.0, "last_ms": None}
            for side in SIDES
        },
        "alternating_interval": {
            "count": 0,
            "total_ms": 0.0,
            "sum_sq_ms": 0.0,
            "last_ms": None,
            "last_start_ms": None,
            "last_side": None,
        },
    }


def _record(stat: dict[str, Any], value_ms: float) -> None:
    stat["count"] = int(stat["count"]) + 1
    stat["total_ms"] = float(stat["total_ms"]) + value_ms
    stat["sum_sq_ms"] = float(stat["sum_sq_ms"]) + value_ms * value_ms
    stat["last_ms"] = value_ms


def _mean_std(stat: dict[str, Any]) -> tuple[float | None, float | None]:
    count = int(stat.get("count", 0))
    if count <= 0:
        return None, None
    mean = float(stat["total_ms"]) / count
    variance = max(0.0, float(stat["sum_sq_ms"]) / count - mean * mean)
    return mean, math.sqrt(variance)


def _first_crossing(samples: list[dict[str, Any]], started_ms: float, released_ms: float, key: str) -> float | None:
    for sample in samples:
        if float(sample["abs_ms"]) < started_ms - 1e-9:
            continue
        if float(sample["abs_ms"]) > released_ms + 1e-9:
            break
        if float(sample[key]) >= PRESSURE_START:
            return float(sample["abs_ms"])
    return None


def apply_window(
    gait: dict[str, Any],
    *,
    valid: bool,
    stationary: bool,
    events: list[dict[str, Any]],
    samples_by_side: dict[str, list[dict[str, Any]]],
) -> None:
    """한 1초 창의 결과를 누적한다. 불충분/정지 창에서는 걸음 간격 사슬을 끊는다."""
    alt = gait.setdefault("alternating_interval", {"count": 0, "total_ms": 0.0, "sum_sq_ms": 0.0, "last_ms": None, "last_start_ms": None, "last_side": None})
    if not valid or stationary:
        for side in SIDES:
            gait["step_interval"][side]["last_start_ms"] = None
        alt["last_start_ms"] = None
        alt["last_side"] = None
        return
    for side in SIDES:
        ordered_events = sorted(
            [e for e in events if e.get("side") == side],
            key=lambda e: (float(e["contact_started_ms"]), float(e["released_ms"])),
        )
        samples = sorted(samples_by_side.get(side) or [], key=lambda s: float(s["abs_ms"]))
        for event in ordered_events:
            started = float(event["contact_started_ms"])
            released = float(event["released_ms"])
            if released < started:
                continue
            _record(gait["contact"][side], released - started)
            interval_stat = gait["step_interval"][side]
            previous_start = interval_stat.get("last_start_ms")
            if previous_start is not None and started >= float(previous_start):
                _record(interval_stat, started - float(previous_start))
            interval_stat["last_start_ms"] = started
            heel_on = _first_crossing(samples, started, released, "heel")
            ball_on = _first_crossing(samples, started, released, "ball")
            if heel_on is not None and ball_on is not None and ball_on >= heel_on:
                _record(gait["heel_to_ball"][side], ball_on - heel_on)
    merged_events = sorted(
        events,
        key=lambda e: (float(e["contact_started_ms"]), float(e["released_ms"]), SIDES.index(e.get("side", "left")) if e.get("side") in SIDES else 0),
    )
    for event in merged_events:
        side = event.get("side")
        started = float(event["contact_started_ms"])
        previous_start = alt.get("last_start_ms")
        previous_side = alt.get("last_side")
        if previous_start is not None and previous_side is not None and previous_side != side and started >= float(previous_start):
            # 양발이 번갈아 접촉한 간격(같은 발 연속 접촉 간격과 별도 지표)
            _record(alt, started - float(previous_start))
        alt["last_start_ms"] = started
        alt["last_side"] = side


def summarize_gait(
    gait: dict[str, Any] | None,
    *,
    pressure_available: bool,
    steps: dict[str, Any],
    stationary_seconds: Any,
    activity_by_minute: list[dict[str, Any]] | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    state = gait if isinstance(gait, dict) and "contact" in gait else new_gait_state()
    contact_out: dict[str, Any] = {}
    interval_out: dict[str, Any] = {}
    transfer_out: dict[str, Any] = {}
    for side in SIDES:
        c_mean, c_std = _mean_std(state["contact"][side])
        i_mean, i_std = _mean_std(state["step_interval"][side])
        h_mean, h_std = _mean_std(state["heel_to_ball"][side])
        contact_out[side] = {
            "mean_ms": c_mean,
            "std_ms": c_std,
            "last_ms": state["contact"][side].get("last_ms") if state["contact"][side].get("count") else None,
            "count": int(state["contact"][side].get("count", 0)),
        }
        interval_count = int(state["step_interval"][side].get("count", 0))
        interval_out[side] = {
            "mean_ms": i_mean,
            "std_ms": i_std,
            "cv": (i_std / i_mean) if (i_mean is not None and i_mean > 0 and i_std is not None) else None,
            "variability_ms": i_std,
            "last_ms": state["step_interval"][side].get("last_ms") if interval_count else None,
            "count": interval_count,
        }
        transfer_out[side] = {
            "mean_ms": h_mean,
            "std_ms": h_std,
            "last_ms": state["heel_to_ball"][side].get("last_ms") if state["heel_to_ball"][side].get("count") else None,
            "count": int(state["heel_to_ball"][side].get("count", 0)),
        }
    alt_stat = state.get("alternating_interval") or {"count": 0, "total_ms": 0.0, "sum_sq_ms": 0.0, "last_ms": None}
    alt_mean, alt_std = _mean_std(alt_stat)
    alt_count = int(alt_stat.get("count", 0))
    alternating_out = {
        "mean_ms": alt_mean,
        "std_ms": alt_std,
        "cv": (alt_std / alt_mean) if (alt_mean is not None and alt_mean > 0 and alt_std is not None) else None,
        "variability_ms": alt_std,
        "last_ms": alt_stat.get("last_ms") if alt_count else None,
        "count": alt_count,
    }
    left_mean = contact_out["left"]["mean_ms"]
    right_mean = contact_out["right"]["mean_ms"]
    asymmetry_ms = abs(left_mean - right_mean) if left_mean is not None and right_mean is not None else None
    asymmetry_pct = None
    if asymmetry_ms is not None:
        denom = max(left_mean or 0.0, right_mean or 0.0)
        asymmetry_pct = (asymmetry_ms / denom * 100.0) if denom > 0 else None
    result = {
        "pressure_available": bool(pressure_available),
        "steps": copy.deepcopy(steps),
        "contact_time_ms": contact_out,
        "step_interval_ms": interval_out,
        "same_foot_contact_interval_ms": copy.deepcopy(interval_out),
        "alternating_step_interval_ms": alternating_out,
        "heel_to_ball_ms": transfer_out,
        "contact_time_asymmetry_ms": asymmetry_ms,
        "contact_time_asymmetry_pct": asymmetry_pct,
        "stationary_seconds": stationary_seconds,
        "activity_by_minute": copy.deepcopy(activity_by_minute or []),
        "note": note or "합성·검증용 압력 임계값(0.6/0.3) 기준. 실제 FSR402 보정·현장 검증 전 수치이며 의학적 진단이 아니다.",
    }
    return result
