"""보행 균형·안정성 독립 특징 추출 (압력 접촉 시점 + 자이로).

이 모듈은 기존 `app/`·모델·DB를 사용하지 않는 독립 실험 코드다.
- 절대 압력(kgf)이나 하중 비율은 보정/비포화가 확인될 때만 계산한다.
- 포화가 심한 압력신호에서도 접촉/해제 시점, 접촉 지속시간, 반복 간격을
  품질 게이트와 함께 탐색적으로 계산하되, 결측/시간 gap이 걸친 접촉·간격은
  기간 계산에서 제외하고 세션 품질을 `valid`로 승격하지 않는다.
- heel-ball 쌍은 같은 보행 주기(다음 heel 접촉 시작 전)에 시작한 ball만 사용한다.
- 양발 지표는 left/right가 모두 있을 때만 계산하고, 없으면 null과 사유를 남긴다.
- heel-only 지지 비율과 heel/ball 두 관측 지점 기반 지지 비율을 구분하며,
  두 지점만으로 발 전체 접지면을 관측했다고 주장하지 않는다.
- 임상 진단·낙상 위험 점수·보행 이상 확정은 하지 않는다.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import time
from typing import Any

import numpy as np


@dataclass(frozen=True)
class BalanceConfig:
    fs_hz: float = 50.0
    adc_max: float = 4095.0
    saturation_adc: float = 4095.0
    contact_high_adc: float = 2048.0
    contact_low_adc: float = 1024.0
    contact_min_ms: float = 60.0
    threshold_sensitivity_fracs: tuple[float, ...] = (0.35, 0.50, 0.65)
    heel_ball_max_pair_ms: float = 1000.0
    gyro_rest_threshold_rad_s: float = 0.20
    gyro_rest_min_ms: float = 1000.0
    gyro_rest_gap_merge_ms: float = 200.0
    gyro_activity_threshold_rad_s: float = 0.50
    gyro_contact_window_ms: float = 200.0
    max_saturation_ratio_valid: float = 0.10
    max_saturation_ratio_limited: float = 0.30
    min_contact_events_for_timing: int = 3
    max_time_gap_ms: float = 1000.0
    gap_tolerance_ratio: float = 0.50
    gap_min_extra_ms: float = 5.0
    pressure_calibration_confirmed: bool = False
    pressure_thresholds_validated: bool = False
    gyro_calibration_confirmed: bool = False
    gyro_axis_calibration_confirmed: bool = False
    gyro_rest_threshold_validated: bool = False
    gyro_activity_threshold_validated: bool = False


DEFAULT_CONFIG = BalanceConfig()


def _finite_array(values: Any) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64)
    if arr.ndim != 1:
        raise ValueError("1차원 배열이 필요합니다.")
    return arr


def _stats(values: Any) -> dict[str, Any]:
    arr = np.asarray(list(values), dtype=np.float64)
    if arr.size == 0:
        return {"count": 0, "mean": None, "median": None, "std": None, "cv": None, "min": None, "max": None}
    mean = float(np.mean(arr))
    std = float(np.std(arr))
    return {
        "count": int(arr.size), "mean": mean, "median": float(np.median(arr)), "std": std,
        "cv": float(std / mean) if mean > 0 else None,
        "min": float(np.min(arr)), "max": float(np.max(arr)),
    }


def _percentile_stats(values: Any) -> dict[str, Any]:
    arr = np.asarray(values, dtype=np.float64)
    out = _stats(arr)
    if arr.size:
        out.update({"p05": float(np.percentile(arr, 5)), "p95": float(np.percentile(arr, 95))})
    else:
        out.update({"p05": None, "p95": None})
    return out


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _contact_state(values: np.ndarray, high: float, low: float) -> np.ndarray:
    state = False
    out = np.zeros(len(values), dtype=bool)
    for i, v in enumerate(values):
        if not np.isfinite(v):
            out[i] = state
            continue
        if not state and v >= high:
            state = True
        elif state and v <= low:
            state = False
        out[i] = state
    return out


def _gap_threshold_ms(t_ms: np.ndarray, cfg: BalanceConfig = DEFAULT_CONFIG) -> float:
    if len(t_ms) < 2:
        return float(max(cfg.gap_min_extra_ms, cfg.gap_min_extra_ms))
    dt_ms = float(np.median(np.diff(t_ms)))
    return float(dt_ms + max(cfg.gap_min_extra_ms, dt_ms * cfg.gap_tolerance_ratio))


def _detect_time_gaps(t_ms: np.ndarray, cfg: BalanceConfig) -> tuple[list[dict[str, Any]], float]:
    threshold = _gap_threshold_ms(t_ms, cfg)
    if len(t_ms) < 2:
        return [], threshold
    dt_ms = float(np.median(np.diff(t_ms)))
    gaps: list[dict[str, Any]] = []
    for i in range(1, len(t_ms)):
        d = float(t_ms[i] - t_ms[i - 1])
        if d > threshold + 1e-9:
            gaps.append({
                "from_ms": float(t_ms[i - 1]), "to_ms": float(t_ms[i]), "gap_ms": d,
                "missing_ms": float(max(0.0, d - dt_ms)), "from_index": int(i - 1), "to_index": int(i),
                "major": bool(d > cfg.max_time_gap_ms),
            })
    return gaps, threshold


def _interval_spans_gap(start_ms: float, end_ms: float, gaps: list[dict[str, Any]]) -> bool:
    return any(start_ms <= g["from_ms"] + 1e-9 and g["to_ms"] <= end_ms + 1e-9 for g in gaps)


def _nonfinite_intervals(t_ms: np.ndarray, finite: np.ndarray) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    i = 0
    n = len(finite)
    while i < n:
        if finite[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and not finite[j + 1]:
            j += 1
        out.append({"from_ms": float(t_ms[i]), "to_ms": float(t_ms[j]), "from_index": int(i), "to_index": int(j)})
        i = j + 1
    return out


def _timed_interval_data(times: list[float], gaps: list[dict[str, Any]]) -> tuple[list[float], dict[str, Any], int]:
    intervals: list[float] = []
    excluded = 0
    for a, b in zip(times, times[1:]):
        if b <= a:
            continue
        if _interval_spans_gap(float(a), float(b), gaps):
            excluded += 1
            continue
        intervals.append(float(b - a))
    return intervals, _stats(intervals), excluded


def _onset_interval_data(events: list[dict[str, Any]], gaps: list[dict[str, Any]]) -> tuple[list[float], dict[str, Any], int]:
    return _timed_interval_data([float(e["start_ms"]) for e in events], gaps)


def detect_contact_events(
    t_ms: np.ndarray,
    values: np.ndarray,
    high: float,
    low: float,
    min_ms: float,
    gap_threshold_ms: float | None = None,
) -> dict[str, Any]:
    """ADC에서 접촉(high 상승)/해제(low 하강) 이벤트를 검출한다.

    시간 gap 또는 비유한 값과 맞닿은 접촉 구간은 시작/해제 시점이 불확실하므로
    이벤트/지속시간 계산에서 제외한다. 초기 접촉은 상태/전체 이벤트 수에는
    포함하지만 보행 이벤트 통계에서는 제외한다.
    """
    t = _finite_array(t_ms)
    v = _finite_array(values)
    if len(t) != len(v):
        raise ValueError("t_ms와 pressure 길이가 다릅니다.")
    if len(t) > 1 and (not np.isfinite(t).all() or np.any(np.diff(t) <= 0)):
        raise ValueError("t_ms는 유한값이고 엄격히 증가해야 합니다.")
    if gap_threshold_ms is None:
        gap_threshold_ms = _gap_threshold_ms(t, DEFAULT_CONFIG)
    state = False
    start_t: float | None = None
    start_i: int | None = None
    taint_reason: str | None = None
    missing_before_next = False
    events: list[dict[str, Any]] = []
    nonfinite = 0
    gap_affected = 0
    nonfinite_affected = 0

    def close_tainted(reason: str | None) -> None:
        nonlocal gap_affected, nonfinite_affected
        if reason == "gap":
            gap_affected += 1
        elif reason == "nonfinite":
            nonfinite_affected += 1

    for i, (ti, x) in enumerate(zip(t, v)):
        boundary_gap = i > 0 and (float(ti - t[i - 1]) > gap_threshold_ms + 1e-9)
        if boundary_gap or missing_before_next:
            boundary_reason = "gap" if boundary_gap else "nonfinite"
            if state:
                if taint_reason is None:
                    taint_reason = boundary_reason
            elif np.isfinite(x) and x >= high:
                state = True
                start_t = None
                start_i = None
                taint_reason = boundary_reason
            missing_before_next = False

        if not np.isfinite(x):
            nonfinite += 1
            if state:
                if taint_reason is None:
                    taint_reason = "nonfinite"
            else:
                missing_before_next = True
            continue

        if not state:
            if x >= high:
                state = True
                start_t = float(ti)
                start_i = i
                taint_reason = None
            continue

        if x <= low:
            if taint_reason is None and start_t is not None and start_i is not None:
                duration = float(ti) - start_t
                if duration >= min_ms:
                    events.append({
                        "start_ms": float(start_t), "end_ms": float(ti), "duration_ms": float(duration),
                        "start_index": int(start_i), "end_index": int(i),
                        "started_at_recording_start": bool(start_i == 0),
                        "start_initial_state": bool(start_i == 0),
                    })
            else:
                close_tainted(taint_reason)
            state = False
            start_t = None
            start_i = None
            taint_reason = None

    tainted_open_at_end = bool(state and taint_reason is not None)
    if tainted_open_at_end:
        close_tainted(taint_reason)
    state_arr = _contact_state(v, high, low)
    return {
        "events": events, "open_contact_at_end": bool(state), "tainted_open_at_end": tainted_open_at_end,
        "state": state_arr, "nonfinite_count": int(nonfinite),
        "gap_affected_contact_event_count": int(gap_affected),
        "nonfinite_affected_contact_event_count": int(nonfinite_affected),
        "high_adc": float(high), "low_adc": float(low), "min_ms": float(min_ms),
        "gap_threshold_ms": float(gap_threshold_ms),
    }


def _gait_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in events if not e.get("started_at_recording_start")]


def _autocorr_peak(state: np.ndarray, dt_ms: float, min_lag_ms: float = 400.0, max_lag_ms: float = 3000.0) -> dict[str, Any]:
    x = np.asarray(state, dtype=np.float64)
    n = len(x)
    if n < 5:
        return {"peak_lag_ms": None, "peak_corr": None, "reason": "too_few_samples"}
    x = x - np.mean(x)
    denom = float(np.dot(x, x))
    if denom <= 1e-12:
        return {"peak_lag_ms": None, "peak_corr": None, "reason": "constant_contact_state"}
    lo = max(1, int(round(min_lag_ms / dt_ms)))
    hi = min(n - 1, int(round(max_lag_ms / dt_ms)))
    if hi < lo:
        return {"peak_lag_ms": None, "peak_corr": None, "reason": "recording_too_short"}
    best_lag = None
    best_corr = -1.0
    for lag in range(lo, hi + 1):
        c = float(np.dot(x[:-lag], x[lag:]) / denom)
        if c > best_corr:
            best_corr = c
            best_lag = lag
    return {"peak_lag_ms": float(best_lag * dt_ms), "peak_corr": float(best_corr), "method": "binary_contact_autocorrelation"}


def _pressure_contact_quality(saturation_ratio: float, gait_contact_count: int, threshold_stability: str, cfg: BalanceConfig) -> tuple[str, list[str], bool]:
    reasons: list[str] = []
    if gait_contact_count < cfg.min_contact_events_for_timing:
        reasons.append("too_few_contact_events")
    if not cfg.pressure_calibration_confirmed:
        reasons.append("pressure_calibration_unconfirmed")
    if not cfg.pressure_thresholds_validated:
        reasons.append("pressure_thresholds_unvalidated")
    if saturation_ratio > cfg.max_saturation_ratio_valid:
        reasons.append(f"pressure_saturation_ratio_{saturation_ratio:.3f}_above_{cfg.max_saturation_ratio_valid:.2f}")
    if threshold_stability != "low":
        reasons.append(f"threshold_sensitivity_{threshold_stability}")
    if gait_contact_count < cfg.min_contact_events_for_timing:
        return "unavailable", reasons, False
    if not reasons:
        return "valid", reasons, True
    return "limited", reasons, False


def _downgrade_quality(quality: str, rag_eligible: bool, reasons: list[str], extra_reasons: list[str]) -> tuple[str, bool, list[str]]:
    if extra_reasons:
        reasons.extend(extra_reasons)
        if quality == "valid":
            quality = "limited"
    reasons = _dedupe(reasons)
    if quality != "valid":
        rag_eligible = False
    return quality, bool(rag_eligible), reasons


def _analyze_pressure_channel(
    t_ms: np.ndarray,
    values: np.ndarray,
    cfg: BalanceConfig,
    label: str,
    gaps: list[dict[str, Any]] | None = None,
    extra_quality_reasons: list[str] | None = None,
    gap_threshold_ms: float | None = None,
) -> dict[str, Any]:
    gaps = gaps or []
    extra_quality_reasons = extra_quality_reasons or []
    v = _finite_array(values)
    if len(v) != len(t_ms):
        raise ValueError(f"{label} 길이가 t_ms와 다릅니다.")
    if gap_threshold_ms is None:
        gap_threshold_ms = _gap_threshold_ms(t_ms, cfg)
    finite = np.isfinite(v)
    nonfinite = int((~finite).sum())
    sat_ratio = float(np.mean(v[finite] >= cfg.saturation_adc)) if finite.any() else None
    near_sat_ratio = float(np.mean(v[finite] >= 0.98 * cfg.adc_max)) if finite.any() else None
    if not finite.any():
        no_finite_reasons = ["no_finite_pressure_values"]
        if gaps:
            no_finite_reasons.append(f"sample_time_gaps_{len(gaps)}")
        no_finite_reasons.extend(extra_quality_reasons)
        return {
            "sensor": label, "available": False, "quality": "unavailable",
            "quality_reasons": _dedupe(no_finite_reasons),
            "rag_eligible": False, "saturation_ratio": None, "gait_contact_count": 0,
            "gap_affected_contact_event_count": 0, "nonfinite_affected_contact_event_count": 0,
            "discontinuity_excluded_interval_count": 0,
            "_missing_intervals": _nonfinite_intervals(t_ms, finite),
        }
    missing_intervals = _nonfinite_intervals(t_ms, finite)
    discontinuities = [*gaps, *missing_intervals]
    primary = detect_contact_events(t_ms, v, cfg.contact_high_adc, cfg.contact_low_adc, cfg.contact_min_ms, gap_threshold_ms)
    gait_events = _gait_events(primary["events"])
    intervals, interval_stats, excluded_intervals = _onset_interval_data(gait_events, discontinuities)
    durations = [e["duration_ms"] for e in gait_events]
    sensitivity = []
    for frac in cfg.threshold_sensitivity_fracs:
        hi = float(frac * cfg.adc_max)
        lo = float(frac * 0.5 * cfg.adc_max)
        ev_result = detect_contact_events(t_ms, v, hi, lo, cfg.contact_min_ms, gap_threshold_ms)
        ev = _gait_events(ev_result["events"])
        ds = [e["duration_ms"] for e in ev]
        sensitivity.append({
            "high_frac": float(frac), "low_frac": float(frac * 0.5), "high_adc": hi, "low_adc": lo,
            "gait_contact_count": len(ev), "median_contact_duration_ms": float(np.median(ds)) if ds else None,
        })
    counts = [s["gait_contact_count"] for s in sensitivity]
    if counts and min(counts) > 0 and max(counts) / min(counts) <= 1.25:
        stability = "low"
    elif counts and min(counts) > 0 and max(counts) / min(counts) <= 2.0:
        stability = "moderate"
    else:
        stability = "high"
    quality, reasons, rag_eligible = _pressure_contact_quality(sat_ratio, len(gait_events), stability, cfg)
    extra_reasons: list[str] = []
    if nonfinite:
        extra_reasons.append(f"nonfinite_values_{nonfinite}")
    if gaps:
        extra_reasons.append(f"sample_time_gaps_{len(gaps)}")
    extra_reasons.extend(extra_quality_reasons)
    quality, rag_eligible, reasons = _downgrade_quality(quality, rag_eligible, reasons, extra_reasons)
    if gaps:
        autocorr = {"peak_lag_ms": None, "peak_corr": None, "reason": "sample_time_gaps_present"}
    elif missing_intervals:
        autocorr = {"peak_lag_ms": None, "peak_corr": None, "reason": "missing_values_present"}
    else:
        dt_ms = float(np.median(np.diff(t_ms))) if len(t_ms) > 1 else 20.0
        autocorr = _autocorr_peak(primary["state"], dt_ms)
    return {
        "sensor": label,
        "available": True,
        "quality": quality,
        "quality_reasons": reasons,
        "rag_eligible": bool(rag_eligible),
        "saturation_ratio": sat_ratio,
        "near_saturation_ratio": near_sat_ratio,
        "contact_high_adc": float(cfg.contact_high_adc),
        "contact_low_adc": float(cfg.contact_low_adc),
        "threshold_basis": "adc_hysteresis_default_uncalibrated",
        "nonfinite_sample_count": nonfinite,
        "gap_affected_contact_event_count": int(primary["gap_affected_contact_event_count"]),
        "nonfinite_affected_contact_event_count": int(primary["nonfinite_affected_contact_event_count"]),
        "discontinuity_excluded_interval_count": int(excluded_intervals),
        "contact_ratio": float(np.mean(primary["state"])),
        "contact_count_all": int(len(primary["events"])),
        "initial_contact_at_start": bool(primary["state"][0]) if len(primary["state"]) else False,
        "open_contact_at_end": bool(primary["open_contact_at_end"]),
        "tainted_open_at_end": bool(primary["tainted_open_at_end"]),
        "gait_contact_count": int(len(gait_events)),
        "contact_duration_ms": _stats(durations),
        "contact_interval_ms": interval_stats,
        "threshold_sensitivity": {"thresholds": sensitivity, "gait_contact_count_range": [int(min(counts)), int(max(counts))] if counts else None, "stability": stability},
        "periodicity_autocorr": autocorr,
        "_events": primary["events"],
        "_gait_events": gait_events,
        "_state": primary["state"],
        "_missing_intervals": missing_intervals,
    }


def _pair_heel_ball(
    heel_events: list[dict[str, Any]],
    ball_events: list[dict[str, Any]],
    max_pair_ms: float,
    heel_quality: str = "unavailable",
    ball_quality: str = "unavailable",
    gaps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    gaps = gaps or []
    heels = sorted(heel_events, key=lambda e: e["start_ms"])
    balls = sorted(ball_events, key=lambda e: e["start_ms"])
    legacy_pairs: list[tuple[dict[str, Any], dict[str, Any], float | None]] = []
    legacy_used: set[int] = set()
    for i, h in enumerate(heels):
        next_heel = heels[i + 1]["start_ms"] if i + 1 < len(heels) else None
        candidates = [
            (bi, b) for bi, b in enumerate(balls)
            if bi not in legacy_used and 0.0 <= (b["start_ms"] - h["start_ms"]) <= max_pair_ms
        ]
        if candidates:
            bi, b = min(candidates, key=lambda item: item[1]["start_ms"])
            legacy_used.add(bi)
            legacy_pairs.append((h, b, float(next_heel) if next_heel is not None else None))
    legacy_cross: list[dict[str, Any]] = []
    legacy_valid_signatures: set[tuple[float, float]] = set()
    for h, b, next_heel in legacy_pairs:
        if next_heel is not None and b["start_ms"] >= next_heel:
            legacy_cross.append({
                "reason": "ball_onset_not_before_next_heel_onset", "heel_start_ms": float(h["start_ms"]),
                "next_heel_start_ms": float(next_heel), "candidate_ball_start_ms": float(b["start_ms"]),
                "candidate_delay_ms": float(b["start_ms"] - h["start_ms"]),
            })
        else:
            legacy_valid_signatures.add((float(h["start_ms"]), float(b["start_ms"])))

    pairs: list[dict[str, Any]] = []
    gap_rejected: list[dict[str, Any]] = []
    used_ball: set[int] = set()
    for i, h in enumerate(heels):
        next_heel = heels[i + 1]["start_ms"] if i + 1 < len(heels) else None
        same_cycle_candidates = [
            (bi, b) for bi, b in enumerate(balls)
            if bi not in used_ball and 0.0 <= (b["start_ms"] - h["start_ms"]) <= max_pair_ms
            and (next_heel is None or b["start_ms"] < next_heel)
        ]
        eligible = []
        for bi, b in same_cycle_candidates:
            if _interval_spans_gap(float(h["start_ms"]), float(b["start_ms"]), gaps):
                continue
            eligible.append((bi, b))
        if eligible:
            bi, b = min(eligible, key=lambda item: item[1]["start_ms"])
            used_ball.add(bi)
            pairs.append({
                "heel_start_ms": float(h["start_ms"]), "heel_end_ms": float(h["end_ms"]),
                "ball_start_ms": float(b["start_ms"]), "delay_ms": float(b["start_ms"] - h["start_ms"]),
                "next_heel_start_ms": float(next_heel) if next_heel is not None else None,
            })
        elif same_cycle_candidates:
            bi, b = min(same_cycle_candidates, key=lambda item: item[1]["start_ms"])
            if _interval_spans_gap(float(h["start_ms"]), float(b["start_ms"]), gaps):
                gap_rejected.append({
                    "reason": "pair_interval_contains_time_gap", "heel_start_ms": float(h["start_ms"]),
                    "next_heel_start_ms": float(next_heel) if next_heel is not None else None,
                    "candidate_ball_start_ms": float(b["start_ms"]),
                    "candidate_delay_ms": float(b["start_ms"] - h["start_ms"]),
                })

    rejected = legacy_cross + gap_rejected
    delays = [p["delay_ms"] for p in pairs]
    new_signatures = {(p["heel_start_ms"], p["ball_start_ms"]) for p in pairs}
    reassigned_count = len(new_signatures - legacy_valid_signatures)
    rejected_reasons: dict[str, int] = {}
    for item in rejected:
        rejected_reasons[item["reason"]] = rejected_reasons.get(item["reason"], 0) + 1
    reasons: list[str] = []
    if not pairs:
        reasons.append("no_heel_ball_onset_pairs")
    if heel_quality != "valid":
        reasons.append("heel_contact_quality_not_valid")
    if ball_quality != "valid":
        reasons.append("ball_contact_quality_not_valid")
    quality = "valid" if not reasons else ("unavailable" if not pairs else "limited")
    return {
        "available": bool(pairs),
        "pair_count": len(pairs),
        "candidate_pair_count_before_cycle_gate": len(legacy_pairs),
        "legacy_pairing_comparison": {
            "legacy_pair_count": len(legacy_pairs),
            "legacy_cross_cycle_pair_count": len(legacy_cross),
            "legacy_cross_cycle_pairs": legacy_cross,
            "legacy_valid_pair_count": len(legacy_valid_signatures),
            "new_valid_pair_count": len(pairs),
            "reassigned_valid_pair_count": int(reassigned_count),
        },
        "rejected_pair_count": len(rejected),
        "rejected_reason_counts": rejected_reasons,
        "rejected_pairs": rejected,
        "unpaired_heel_count": max(0, len(heels) - len(pairs)),
        "pairs": pairs,
        "cycle_gate": {
            "require_ball_onset_before_next_heel_onset": True,
            "reject_pair_spanning_sample_gap": True,
            "max_pair_ms": float(max_pair_ms),
        },
        "quality": quality,
        "quality_reasons": reasons,
        "rag_eligible": bool(quality == "valid"),
        "delay_ms": _stats(delays),
        "not_clinically_validated": True,
        "note": "heel 접촉 시작 후 최대 1초 이내이면서 다음 heel 접촉 시작 전에 시작하는 첫 ball 접촉만 1:1로 쌍으로 본다. 기존 방식에서 다음 heel이 먼저 시작한 쌍은 제거하고, 해당 ball이 같은 주기의 다음 heel에 속하면 그 heel과 다시 연결한다. 쌍 간격에 시간 gap이 있으면 제외한다.",
    }


def _detect_rest_periods(
    t_ms: np.ndarray,
    magnitude: np.ndarray,
    threshold: float,
    min_ms: float,
    merge_gap_ms: float,
    gap_threshold_ms: float | None = None,
    gaps: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    gaps = gaps or []
    low = magnitude < threshold
    n = len(low)
    runs: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if not low[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and low[j + 1]:
            if gap_threshold_ms is not None and (t_ms[j + 1] - t_ms[j]) > gap_threshold_ms + 1e-9:
                break
            j += 1
        runs.append((i, j))
        i = j + 1
    merged: list[list[int]] = []
    for s, e in runs:
        if merged and (t_ms[s] - t_ms[merged[-1][1]]) <= merge_gap_ms and not _interval_spans_gap(float(t_ms[merged[-1][1]]), float(t_ms[s]), gaps):
            merged[-1][1] = e
        else:
            merged.append([s, e])
    out = []
    for s, e in merged:
        duration = float(t_ms[e] - t_ms[s])
        if duration >= min_ms:
            out.append({
                "start_ms": float(t_ms[s]), "end_ms": float(t_ms[e]), "duration_ms": duration,
                "started_at_recording_start": bool(s == 0), "open_at_end": bool(e == n - 1),
            })
    return out


def _analyze_gyro(
    t_ms: np.ndarray,
    gyro: np.ndarray,
    cfg: BalanceConfig,
    heel_events: list[dict[str, Any]] | None = None,
    *,
    heel_quality: str = "unavailable",
    gaps: list[dict[str, Any]] | None = None,
    gap_threshold_ms: float | None = None,
    input_source: str = "gyro",
    extra_quality_reasons: list[str] | None = None,
) -> dict[str, Any]:
    gaps = gaps or []
    extra_quality_reasons = extra_quality_reasons or []
    g = np.asarray(gyro, dtype=np.float64)
    if g.ndim != 2 or g.shape[1] != 3 or len(g) != len(t_ms):
        raise ValueError("gyro는 (N,3)이고 t_ms와 길이가 같아야 합니다.")
    if gap_threshold_ms is None:
        gap_threshold_ms = _gap_threshold_ms(t_ms, cfg)
    unavailable_alignment = {"available": False, "quality": "unavailable", "quality_reasons": ["gyro_unavailable"], "rag_eligible": False}
    if not np.isfinite(g).all():
        reasons = ["nonfinite_gyro_values"]
        if gaps:
            reasons.append(f"sample_time_gaps_{len(gaps)}")
        reasons.extend(extra_quality_reasons)
        return {
            "available": False, "quality": "unavailable", "quality_reasons": _dedupe(reasons),
            "rag_eligible": False, "input_source": input_source, "gyro_contact_alignment": unavailable_alignment,
        }
    magnitude = np.linalg.norm(g, axis=1)
    stops = _detect_rest_periods(
        t_ms, magnitude, cfg.gyro_rest_threshold_rad_s, cfg.gyro_rest_min_ms, cfg.gyro_rest_gap_merge_ms,
        gap_threshold_ms=gap_threshold_ms, gaps=gaps,
    )
    reasons: list[str] = []
    if not cfg.gyro_calibration_confirmed:
        reasons.append("gyro_calibration_unconfirmed")
    if not cfg.gyro_axis_calibration_confirmed:
        reasons.append("gyro_axis_calibration_unconfirmed")
    if not cfg.gyro_rest_threshold_validated:
        reasons.append("gyro_rest_threshold_unvalidated")
    if not cfg.gyro_activity_threshold_validated:
        reasons.append("gyro_activity_threshold_unvalidated")
    if gaps:
        reasons.append(f"sample_time_gaps_{len(gaps)}")
    reasons.extend(extra_quality_reasons)
    reasons = _dedupe(reasons)
    quality = "valid" if not reasons else "limited"
    rag_eligible = bool(quality == "valid")
    alignment: dict[str, Any]
    if heel_events:
        aligned = 0
        lags: list[float] = []
        peaks: list[float] = []
        for ev in heel_events:
            center_t = float(ev["start_ms"])
            mask = (t_ms >= center_t - cfg.gyro_contact_window_ms) & (t_ms <= center_t + cfg.gyro_contact_window_ms)
            idxs = np.where(mask)[0]
            if len(idxs) == 0:
                continue
            k = int(idxs[int(np.argmax(magnitude[idxs]))])
            peak = float(magnitude[k])
            peaks.append(peak)
            lags.append(float(t_ms[k] - center_t))
            if peak >= cfg.gyro_activity_threshold_rad_s:
                aligned += 1
        alignment_reasons: list[str] = []
        if heel_quality != "valid":
            alignment_reasons.append("heel_contact_quality_not_valid")
        if quality != "valid":
            alignment_reasons.append("gyro_quality_not_valid")
        alignment_quality = "valid" if not alignment_reasons else "limited"
        alignment = {
            "available": True,
            "quality": alignment_quality,
            "quality_reasons": alignment_reasons,
            "rag_eligible": bool(alignment_quality == "valid"),
            "contact_events_checked": len(heel_events),
            "aligned_event_count": int(aligned),
            "aligned_event_rate": (aligned / len(heel_events)) if heel_events else None,
            "gyro_peak_magnitude_rad_s": _stats(peaks),
            "gyro_peak_lag_ms": _stats(lags),
            "definition": "heel 접촉 시작 ±{}ms 구간의 최대 자이로 크기가 {} rad/s 이상이면 정렬로 셈(탐색적, 정확도 라벨 아님)".format(cfg.gyro_contact_window_ms, cfg.gyro_activity_threshold_rad_s),
        }
    else:
        alignment = {
            "available": False, "quality": "unavailable",
            "quality_reasons": ["no_heel_gait_events_or_pressure_unavailable"], "rag_eligible": False,
        }
    return {
        "available": True,
        "quality": quality,
        "quality_reasons": reasons,
        "rag_eligible": rag_eligible,
        "input_source": input_source,
        "gyro_bias_correction": "not_applied_by_this_module_use_bias_corrected_input_if_available",
        "magnitude_rad_s": _percentile_stats(magnitude),
        "high_activity_threshold_rad_s": float(cfg.gyro_activity_threshold_rad_s),
        "high_activity_ratio": float(np.mean(magnitude >= cfg.gyro_activity_threshold_rad_s)),
        "rest_threshold_rad_s": float(cfg.gyro_rest_threshold_rad_s),
        "rest_min_ms": float(cfg.gyro_rest_min_ms),
        "stop_periods": stops,
        "stop_period_count": len(stops),
        "rest_ratio": float(np.mean(magnitude < cfg.gyro_rest_threshold_rad_s)),
        "stop_duration_ms": _stats([s["duration_ms"] for s in stops]),
        "stop_period_note": "저회전 구간은 자이로 크기 기준 휴지 후보이며, 독립 관찰로 '정지'가 검증된 것은 아니다.",
        "gyro_contact_alignment": alignment,
    }


def _analyze_foot(
    t_ms: np.ndarray,
    foot: dict[str, Any] | None,
    side: str,
    cfg: BalanceConfig,
    gaps: list[dict[str, Any]] | None = None,
    gap_threshold_ms: float | None = None,
    extra_quality_reasons: list[str] | None = None,
) -> dict[str, Any]:
    gaps = gaps or []
    extra_quality_reasons = extra_quality_reasons or []
    if foot is None:
        return {"side": side, "available": False, "reason": f"{side}_foot_data_missing"}
    if not isinstance(foot, dict):
        raise TypeError("foot 데이터는 dict여야 합니다.")
    has_heel = foot.get("heel") is not None
    has_ball = foot.get("ball") is not None
    has_gyro = foot.get("gyro_bias_corrected") is not None or foot.get("gyro") is not None
    if not (has_heel or has_ball or has_gyro):
        return {"side": side, "available": False, "reason": f"{side}_foot_data_empty"}
    if gap_threshold_ms is None:
        gap_threshold_ms = _gap_threshold_ms(t_ms, cfg)
    heel_missing_reasons = ["heel_pressure_missing"]
    ball_missing_reasons = ["ball_pressure_missing"]
    if gaps:
        heel_missing_reasons.append(f"sample_time_gaps_{len(gaps)}")
        ball_missing_reasons.append(f"sample_time_gaps_{len(gaps)}")
    heel_missing_reasons.extend(extra_quality_reasons)
    ball_missing_reasons.extend(extra_quality_reasons)
    heel = _analyze_pressure_channel(
        t_ms, foot.get("heel"), cfg, f"{side}_heel", gaps, extra_quality_reasons, gap_threshold_ms,
    ) if has_heel else {
        "sensor": f"{side}_heel", "available": False, "quality": "unavailable",
        "quality_reasons": _dedupe(heel_missing_reasons),
        "rag_eligible": False,
    }
    ball = _analyze_pressure_channel(
        t_ms, foot.get("ball"), cfg, f"{side}_ball", gaps, extra_quality_reasons, gap_threshold_ms,
    ) if has_ball else {
        "sensor": f"{side}_ball", "available": False, "quality": "unavailable",
        "quality_reasons": _dedupe(ball_missing_reasons),
        "rag_eligible": False,
    }
    if foot.get("gyro_bias_corrected") is not None:
        gyro_input = foot.get("gyro_bias_corrected")
        gyro_source = "gyro_bias_corrected"
    else:
        gyro_input = foot.get("gyro")
        gyro_source = "gyro_raw"
    if gyro_input is not None:
        gyro = _analyze_gyro(
            t_ms, gyro_input, cfg, heel.get("_gait_events", []) if heel.get("available") else [],
            heel_quality=heel.get("quality", "unavailable"), gaps=gaps, gap_threshold_ms=gap_threshold_ms,
            input_source=gyro_source, extra_quality_reasons=extra_quality_reasons,
        )
    else:
        gyro = {
            "available": False, "quality": "unavailable", "quality_reasons": ["gyro_missing"],
            "rag_eligible": False, "input_source": None,
            "gyro_contact_alignment": {"available": False, "quality": "unavailable", "quality_reasons": ["gyro_unavailable"], "rag_eligible": False},
        }
    heel_events = heel.get("_gait_events", []) if heel.get("available") else []
    ball_events = ball.get("_gait_events", []) if ball.get("available") else []
    heel_missing_intervals = heel.get("_missing_intervals", [])
    ball_missing_intervals = ball.get("_missing_intervals", [])
    pair_interruptions = [*gaps, *heel_missing_intervals, *ball_missing_intervals]
    heel_ball = _pair_heel_ball(
        heel_events, ball_events, cfg.heel_ball_max_pair_ms,
        heel_quality=heel.get("quality", "unavailable"), ball_quality=ball.get("quality", "unavailable"),
        gaps=pair_interruptions,
    )
    heel_all_events = heel.pop("_events", [])
    heel_events = heel.pop("_gait_events", [])
    heel_state = heel.pop("_state", None)
    heel_missing_intervals = heel.pop("_missing_intervals", [])
    ball.pop("_gait_events", None)
    ball.pop("_events", None)
    ball_state = ball.pop("_state", None)
    ball_missing_intervals = ball.pop("_missing_intervals", [])
    return {
        "side": side,
        "available": True,
        "heel": heel,
        "ball": ball,
        "heel_ball_pattern": heel_ball,
        "gyro": gyro,
        "_heel_events": heel_events if heel.get("available") else None,
        "_heel_all_events": heel_all_events,
        "_heel_state": heel_state,
        "_ball_state": ball_state,
        "_heel_missing_intervals": heel_missing_intervals,
        "_ball_missing_intervals": ball_missing_intervals,
    }


def _pressure_sensor_design_validation(
    t_ms: np.ndarray,
    foot: dict[str, Any] | None,
    side: str,
    cfg: BalanceConfig,
    gaps: list[dict[str, Any]],
    gap_threshold_ms: float,
    side_internal: dict[str, Any],
    extra_quality_reasons: list[str],
) -> dict[str, Any]:
    if foot is None or (foot.get("heel") is None and foot.get("ball") is None):
        return {"side": side, "available": False, "reason": f"{side}_pressure_data_missing"}
    heel_state = side_internal.get("_heel_state")
    ball_state = side_internal.get("_ball_state")
    site_effect: dict[str, Any] = {
        "available": bool(heel_state is not None and ball_state is not None and len(heel_state) == len(ball_state)),
        "full_plantar_contact_available": False,
        "full_plantar_contact_reason": "heel_and_ball_two_point_sensors_do_not_observe_the_whole_plantar_surface",
    }
    if site_effect["available"]:
        h_any = heel_state
        b_any = ball_state
        site_effect.update({
            "heel_contact_ratio": float(np.mean(h_any)),
            "ball_contact_ratio": float(np.mean(b_any)),
            "heel_vs_ball_contact_ratio_delta_pp": float((np.mean(h_any) - np.mean(b_any)) * 100.0),
            "both_heel_and_ball_contact_ratio": float(np.mean(h_any & b_any)),
            "either_heel_or_ball_contact_ratio": float(np.mean(h_any | b_any)),
            "heel_only_contact_ratio": float(np.mean(h_any & ~b_any)),
            "ball_only_contact_ratio": float(np.mean(b_any & ~h_any)),
            "neither_contact_ratio": float(np.mean(~h_any & ~b_any)),
            "basis": "two_measured_sites_only_heel_ball",
        })
    else:
        site_effect["reason"] = "heel_or_ball_contact_state_missing"
    ablation: dict[str, Any] = {}
    for part in ("heel", "ball"):
        raw = foot.get(part)
        channel = side_internal.get(part) or {}
        if raw is None or not channel.get("available"):
            ablation[part] = {"available": False, "reason": f"{side}_{part}_pressure_missing"}
            continue
        raw_arr = np.asarray(raw, dtype=np.float64)
        masked = raw_arr.copy()
        finite = np.isfinite(masked)
        masked[finite & (masked >= cfg.saturation_adc)] = np.nan
        masked_result = _analyze_pressure_channel(
            t_ms, masked, cfg, f"{side}_{part}_saturation_masked", gaps, extra_quality_reasons, gap_threshold_ms,
        )
        ablation[part] = {
            "available": bool(masked_result.get("available")),
            "method": "samples_at_or_above_saturation_adc_set_missing_and_reanalyzed_without_filling",
            "raw_quality": channel.get("quality"),
            "raw_saturation_ratio": channel.get("saturation_ratio"),
            "masked_missing_ratio": float(np.mean(~np.isfinite(masked))) if len(masked) else None,
            "masked_quality": masked_result.get("quality"),
            "masked_quality_reasons": masked_result.get("quality_reasons", []),
            "raw_gait_contact_count": channel.get("gait_contact_count"),
            "masked_gait_contact_count": masked_result.get("gait_contact_count"),
            "raw_contact_duration_ms": channel.get("contact_duration_ms"),
            "masked_contact_duration_ms": masked_result.get("contact_duration_ms"),
            "gap_affected_contact_event_count": masked_result.get("gap_affected_contact_event_count"),
            "nonfinite_affected_contact_event_count": masked_result.get("nonfinite_affected_contact_event_count"),
        }
    return {
        "side": side,
        "available": True,
        "not_for_rag_evidence": True,
        "site_effect": site_effect,
        "saturation_ablation": ablation,
        "note": "측정 위치 영향은 두 관측 지점의 접촉 상태 비율 차이로, 포화 영향은 포화 샘플을 결측 처리해 재분석한 민감도 분석으로 확인한다. 이는 보정/정답이 아니며, 발 전체 접지면은 두 센서로 관측되지 않는다.",
    }


def _null_support_block(basis: str, reason: str, metric_names: list[str]) -> dict[str, Any]:
    block: dict[str, Any] = {
        "available": False, "reason": reason, "quality": "unavailable", "quality_reasons": [reason],
        "rag_eligible": False, "basis": basis,
    }
    for name in metric_names:
        block[name] = None
    return block


HEEL_SUPPORT_METRICS = [
    "heel_double_support_ratio", "heel_left_single_support_ratio", "heel_right_single_support_ratio",
    "heel_neither_contact_ratio", "left_heel_contact_ratio", "right_heel_contact_ratio",
]
OBSERVED_SITE_SUPPORT_METRICS = [
    "observed_sites_double_support_ratio", "observed_sites_left_single_support_ratio",
    "observed_sites_right_single_support_ratio", "observed_sites_neither_contact_ratio",
    "left_observed_site_contact_ratio", "right_observed_site_contact_ratio",
]


def _support_block(
    left_state: np.ndarray | None,
    right_state: np.ndarray | None,
    basis: str,
    metric_names: list[str],
    prefix: str,
    reasons: list[str],
    unavailable_reason: str,
) -> dict[str, Any]:
    if left_state is None or right_state is None or len(left_state) != len(right_state) or len(left_state) == 0:
        block = _null_support_block(basis, unavailable_reason, metric_names)
        block["quality_reasons"] = _dedupe([unavailable_reason, *reasons])
        return block
    double_support = float(np.mean(left_state & right_state))
    left_single = float(np.mean(left_state & ~right_state))
    right_single = float(np.mean(~left_state & right_state))
    neither = float(np.mean(~left_state & ~right_state))
    left_any = float(np.mean(left_state))
    right_any = float(np.mean(right_state))
    quality = "valid" if not reasons else "limited"
    return {
        "available": True, "reason": None, "quality": quality, "quality_reasons": _dedupe(reasons),
        "rag_eligible": bool(quality == "valid"), "basis": basis,
        f"{prefix}_double_support_ratio": double_support,
        f"{prefix}_left_single_support_ratio": left_single,
        f"{prefix}_right_single_support_ratio": right_single,
        f"{prefix}_neither_contact_ratio": neither,
        f"left_{prefix.replace('_support', '')}_contact_ratio" if False else metric_names[4]: left_any,
        metric_names[5]: right_any,
    }


def _null_bilateral(reason: str) -> dict[str, Any]:
    return {
        "schema_version": "bilateral_analysis_v3",
        "available": False, "reason": reason, "quality": "unavailable", "quality_reasons": [reason],
        "rag_eligible": False, "rag_eligible_groups": [],
        "gait_timing": {
            "available": False, "reason": reason, "quality": "unavailable", "quality_reasons": [reason], "rag_eligible": False,
            "left_right_heel_contact_duration_asymmetry_ms": None,
            "left_right_heel_contact_duration_asymmetry_pct": None,
            "left_right_mean_heel_contact_duration_ms": {"left": None, "right": None},
            "left_right_alternating_step_interval_ms": _stats([]),
            "left_right_alternating_step_interval_cv": None,
            "left_step_interval_ms": _stats([]), "right_step_interval_ms": _stats([]),
            "gap_excluded_alternating_interval_count": 0,
            "gap_excluded_left_interval_count": 0, "gap_excluded_right_interval_count": 0,
        },
        "heel_only_support": _null_support_block("heel_contact_only_not_whole_foot", reason, HEEL_SUPPORT_METRICS),
        "observed_sites_support": _null_support_block("heel_or_ball_contact_at_two_measured_sites_not_whole_plantar_foot", reason, OBSERVED_SITE_SUPPORT_METRICS),
        "gyro_activity_ratio": {
            "available": False, "reason": reason, "quality": "unavailable", "quality_reasons": [reason],
            "rag_eligible": False, "left_right_gyro_activity_ratio": None,
        },
        "support_basis_note": "heel_only_support는 뒤꿈치 센서 접촉 상태만의 비율이고, observed_sites_support는 heel 또는 ball 두 관측 지점 중 하나 이상 접촉한 비율이다. 어느 것도 발 전체 접지면(중족/외측 등)을 직접 관측한 값이 아니다.",
    }


def _bilateral_analysis(
    t_ms: np.ndarray,
    left: dict[str, Any] | None,
    right: dict[str, Any] | None,
    cfg: BalanceConfig,
    gaps: list[dict[str, Any]] | None = None,
    pressure_missing: bool = False,
    heel_missing_intervals: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    gaps = gaps or []
    interruptions = [*gaps, *(heel_missing_intervals or [])]
    if left is None or right is None:
        return _null_bilateral("both_left_and_right_feet_required")
    if not left.get("available"):
        return _null_bilateral(left.get("reason") or "left_foot_data_unavailable")
    if not right.get("available"):
        return _null_bilateral(right.get("reason") or "right_foot_data_unavailable")
    l_int = left.get("_bilateral_internal") or {}
    r_int = right.get("_bilateral_internal") or {}
    l_events = l_int.get("heel_events")
    r_events = r_int.get("heel_events")
    base_pressure_reasons: list[str] = []
    if not (cfg.pressure_calibration_confirmed and cfg.pressure_thresholds_validated):
        base_pressure_reasons.append("pressure_calibration_or_thresholds_unconfirmed")
    left_heel_quality = (left.get("heel") or {}).get("quality")
    right_heel_quality = (right.get("heel") or {}).get("quality")

    gait_reasons = list(base_pressure_reasons)
    if left_heel_quality != "valid":
        gait_reasons.append("left_heel_contact_quality_not_valid")
    if right_heel_quality != "valid":
        gait_reasons.append("right_heel_contact_quality_not_valid")
    if l_events is None or r_events is None or not l_events or not r_events:
        gait = {
            "available": False, "reason": "heel_contact_events_missing_both_sides_required",
            "quality": "unavailable", "quality_reasons": _dedupe(["heel_contact_events_missing_both_sides_required", *gait_reasons]),
            "rag_eligible": False,
            "left_right_heel_contact_duration_asymmetry_ms": None,
            "left_right_heel_contact_duration_asymmetry_pct": None,
            "left_right_mean_heel_contact_duration_ms": {"left": None, "right": None},
            "left_right_alternating_step_interval_ms": _stats([]),
            "left_right_alternating_step_interval_cv": None,
            "left_step_interval_ms": _stats([]), "right_step_interval_ms": _stats([]),
            "gap_excluded_alternating_interval_count": 0,
            "gap_excluded_left_interval_count": 0, "gap_excluded_right_interval_count": 0,
        }
    else:
        ldur = [e["duration_ms"] for e in l_events]
        rdur = [e["duration_ms"] for e in r_events]
        mean_l = float(np.mean(ldur)); mean_r = float(np.mean(rdur))
        asym_ms = abs(mean_l - mean_r)
        asym_pct = float(asym_ms / max(mean_l, mean_r) * 100.0) if max(mean_l, mean_r) > 0 else None
        merged = sorted(
            [(float(e["start_ms"]), "left", float(e["duration_ms"])) for e in l_events]
            + [(float(e["start_ms"]), "right", float(e["duration_ms"])) for e in r_events],
            key=lambda item: (item[0], item[1]),
        )
        alternating_times: list[float] = []
        for i in range(1, len(merged)):
            if merged[i][1] != merged[i - 1][1]:
                alternating_times.extend([merged[i - 1][0], merged[i][0]])
        alternating_pairs = []
        for i in range(1, 2 * (len(alternating_times) // 2), 2):
            alternating_pairs.append((alternating_times[i - 1], alternating_times[i]))
        alt_values: list[float] = []
        alt_gap_excluded = 0
        for a, b in alternating_pairs:
            if _interval_spans_gap(a, b, interruptions):
                alt_gap_excluded += 1
            elif b > a:
                alt_values.append(float(b - a))
        alt_stats = _stats(alt_values)
        l_step_gaps, l_step_stats, l_gap_excluded = _onset_interval_data(l_events, interruptions)
        r_step_gaps, r_step_stats, r_gap_excluded = _onset_interval_data(r_events, interruptions)
        if len(l_events) < cfg.min_contact_events_for_timing:
            gait_reasons.append("too_few_left_heel_contact_events")
        if len(r_events) < cfg.min_contact_events_for_timing:
            gait_reasons.append("too_few_right_heel_contact_events")
        gait_quality = "valid" if not gait_reasons else "limited"
        gait = {
            "available": True, "reason": None, "quality": gait_quality, "quality_reasons": _dedupe(gait_reasons),
            "rag_eligible": bool(gait_quality == "valid"),
            "left_right_heel_contact_duration_asymmetry_ms": asym_ms,
            "left_right_heel_contact_duration_asymmetry_pct": asym_pct,
            "left_right_mean_heel_contact_duration_ms": {"left": mean_l, "right": mean_r},
            "left_right_alternating_step_interval_ms": alt_stats,
            "left_right_alternating_step_interval_cv": alt_stats["cv"],
            "left_step_interval_ms": l_step_stats, "right_step_interval_ms": r_step_stats,
            "gap_excluded_alternating_interval_count": int(alt_gap_excluded),
            "gap_excluded_left_interval_count": int(l_gap_excluded),
            "gap_excluded_right_interval_count": int(r_gap_excluded),
        }

    support_gap_reason = None
    if gaps:
        support_gap_reason = "sample_time_gaps_present_support_ratio_withheld"
    elif pressure_missing:
        support_gap_reason = "pressure_missing_present_support_ratio_withheld"
    heel_support_reasons = list(base_pressure_reasons)
    if left_heel_quality != "valid":
        heel_support_reasons.append("left_heel_contact_quality_not_valid")
    if right_heel_quality != "valid":
        heel_support_reasons.append("right_heel_contact_quality_not_valid")
    if support_gap_reason:
        heel_support_reasons.append(support_gap_reason)
        heel_support = _null_support_block("heel_contact_only_not_whole_foot", support_gap_reason, HEEL_SUPPORT_METRICS)
        heel_support["quality_reasons"] = _dedupe([support_gap_reason, *heel_support_reasons])
    else:
        heel_support = _support_block(
            l_int.get("heel_state"), r_int.get("heel_state"), "heel_contact_only_not_whole_foot",
            HEEL_SUPPORT_METRICS, "heel", heel_support_reasons, "heel_contact_state_missing",
        )
        if heel_support.get("available"):
            heel_support["left_heel_contact_ratio"] = float(np.mean(l_int["heel_state"]))
            heel_support["right_heel_contact_ratio"] = float(np.mean(r_int["heel_state"]))
        heel_support.pop("heel_left_heel_contact_ratio", None)
        heel_support.pop("heel_right_heel_contact_ratio", None)

    observed_reasons = list(base_pressure_reasons)
    for side_name, side_obj in (("left", left), ("right", right)):
        for part in ("heel", "ball"):
            if (side_obj.get(part) or {}).get("quality") != "valid":
                observed_reasons.append(f"{side_name}_{part}_contact_quality_not_valid")
    if support_gap_reason:
        observed_reasons.append(support_gap_reason)
        observed_support = _null_support_block(
            "heel_or_ball_contact_at_two_measured_sites_not_whole_plantar_foot",
            support_gap_reason, OBSERVED_SITE_SUPPORT_METRICS,
        )
        observed_support["quality_reasons"] = _dedupe([support_gap_reason, *observed_reasons])
    else:
        l_heel_state = l_int.get("heel_state"); r_heel_state = r_int.get("heel_state")
        l_ball_state = l_int.get("ball_state"); r_ball_state = r_int.get("ball_state")
        if any(state is None for state in (l_heel_state, r_heel_state, l_ball_state, r_ball_state)):
            observed_support = _null_support_block(
                "heel_or_ball_contact_at_two_measured_sites_not_whole_plantar_foot",
                "heel_or_ball_contact_state_missing_both_sides_required", OBSERVED_SITE_SUPPORT_METRICS,
            )
            observed_support["quality_reasons"] = _dedupe([observed_support["reason"], *observed_reasons])
        else:
            l_any = l_heel_state | l_ball_state
            r_any = r_heel_state | r_ball_state
            observed_support = _support_block(
                l_any, r_any, "heel_or_ball_contact_at_two_measured_sites_not_whole_plantar_foot",
                OBSERVED_SITE_SUPPORT_METRICS, "observed_sites", observed_reasons,
                "heel_or_ball_contact_state_missing_both_sides_required",
            )
            if observed_support.get("available"):
                observed_support["left_observed_site_contact_ratio"] = float(np.mean(l_any))
                observed_support["right_observed_site_contact_ratio"] = float(np.mean(r_any))
            observed_support.pop("observed_sites_left_observed_sites_contact_ratio", None)
            observed_support.pop("observed_sites_right_observed_sites_contact_ratio", None)

    gyro_reasons: list[str] = []
    if left.get("gyro", {}).get("quality") != "valid":
        gyro_reasons.append("left_gyro_quality_not_valid")
    if right.get("gyro", {}).get("quality") != "valid":
        gyro_reasons.append("right_gyro_quality_not_valid")
    lmag = l_int.get("gyro_mag"); rmag = r_int.get("gyro_mag")
    gyro_ratio = None
    if lmag is not None and rmag is not None and len(lmag) == len(t_ms) and len(rmag) == len(t_ms) and float(np.mean(rmag)) > 0:
        gyro_ratio = float(np.mean(lmag) / np.mean(rmag))
    if gyro_ratio is None:
        gyro_ratio_block = {
            "available": False, "reason": "bilateral_gyro_activity_unavailable",
            "quality": "unavailable", "quality_reasons": _dedupe(["bilateral_gyro_activity_unavailable", *gyro_reasons]),
            "rag_eligible": False, "left_right_gyro_activity_ratio": None,
        }
    else:
        gyro_quality = "valid" if not gyro_reasons else "limited"
        gyro_ratio_block = {
            "available": True, "reason": None, "quality": gyro_quality, "quality_reasons": _dedupe(gyro_reasons),
            "rag_eligible": bool(gyro_quality == "valid"), "left_right_gyro_activity_ratio": gyro_ratio,
        }

    blocks = {"gait_timing": gait, "heel_only_support": heel_support, "observed_sites_support": observed_support, "gyro_activity_ratio": gyro_ratio_block}
    overall_reasons = _dedupe([reason for block in blocks.values() for reason in block.get("quality_reasons", [])])
    if all(block.get("quality") == "valid" for block in blocks.values()):
        overall_quality = "valid"
        overall_rag = True
    elif any(block.get("available") for block in blocks.values()):
        overall_quality = "limited"
        overall_rag = False
    else:
        overall_quality = "unavailable"
        overall_rag = False
    rag_groups = [
        "bilateral_heel_gait_timing", "bilateral_heel_only_support",
        "bilateral_observed_sites_support", "bilateral_gyro_activity_ratio",
    ]
    return {
        "schema_version": "bilateral_analysis_v3",
        "available": True, "reason": None, "quality": overall_quality,
        "quality_reasons": overall_reasons, "rag_eligible": overall_rag,
        "rag_eligible_groups": [name for name, block in zip(rag_groups, (gait, heel_support, observed_support, gyro_ratio_block)) if block.get("rag_eligible")],
        **blocks,
        "support_basis_note": "heel_only_support는 뒤꿈치 센서 접촉 상태만의 비율이고, observed_sites_support는 heel 또는 ball 두 관측 지점 중 하나 이상 접촉한 비율이다. 어느 것도 발 전체 접지면(중족/외측 등)을 직접 관측한 값이 아니다.",
        "note": "좌우 접지 시간 차이는 heel 접촉 이벤트 평균 지속시간 차이 기준이다. 교대 보행 간격은 좌우 heel 접촉 시작을 시간순으로 합쳤을 때 서로 다른 발이 연속된 간격이며 시간 gap을 포함한 간격은 제외한다. 임상 기준으로 검증되지 않았다.",
    }


def _pressure_load_block(sides: dict[str, Any], cfg: BalanceConfig) -> dict[str, Any]:
    reasons: list[str] = ["load_force_calibration_and_load_mapping_not_available"]
    if not cfg.pressure_calibration_confirmed:
        reasons.append("pressure_calibration_unconfirmed")
    if not cfg.pressure_thresholds_validated:
        reasons.append("pressure_thresholds_unvalidated")
    for side in ("left", "right"):
        foot = sides.get(side) or {}
        for part in ("heel", "ball"):
            sat = (foot.get(part) or {}).get("saturation_ratio")
            if sat is None:
                reasons.append(f"{side}_{part}_saturation_unknown")
            elif sat > cfg.max_saturation_ratio_valid:
                reasons.append(f"{side}_{part}_saturation_{sat:.3f}_above_{cfg.max_saturation_ratio_valid:.2f}")
    return {
        "available": False,
        "quality": "blocked",
        "quality_reasons": reasons,
        "rag_eligible": False,
        "reasons": reasons,
        "left_load_ratio": None, "right_load_ratio": None,
        "left_right_load_asymmetry_index": None,
        "note": "ADC 값을 kgf/하중으로 바꾸는 힘 보정이 없으므로 절대/상대 하중 비율을 산출하지 않는다. 힘 보정·비포화·검증 후 별도 구현이 필요하다.",
    }


def _rag_evidence(analysis: dict[str, Any]) -> dict[str, Any]:
    eligible: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []

    def add_item(metric_group: str, item: dict[str, Any], *, quality: str | None = None, reasons: Any = None, extra: dict[str, Any] | None = None) -> None:
        rag_ok = bool(item.get("rag_eligible"))
        status = quality if quality is not None else item.get("quality", "unavailable")
        entry: dict[str, Any] = {
            "metric_group": metric_group,
            "quality": status,
            "rag_eligible": rag_ok,
            "reasons": list(item.get("quality_reasons", [])) if reasons is None else reasons,
        }
        if extra:
            entry.update(extra)
        (eligible if rag_ok else excluded).append(entry)

    for side_name in ("left", "right"):
        side = analysis["sides"].get(side_name) or {}
        if not side.get("available"):
            excluded.append({
                "metric_group": f"{side_name}_foot", "quality": "unavailable", "rag_eligible": False,
                "reasons": [side.get("reason", "side_missing")],
            })
            continue
        for sensor in ("heel", "ball"):
            s = side.get(sensor) or {}
            add_item(f"{side_name}_{sensor}_contact_timing", s, extra={"saturation_ratio": s.get("saturation_ratio")})
        gy = side.get("gyro") or {}
        add_item(f"{side_name}_gyro_activity_rest", gy)
        alignment = gy.get("gyro_contact_alignment") or {
            "quality": "unavailable", "rag_eligible": False, "quality_reasons": ["gyro_contact_alignment_unavailable"],
        }
        add_item(f"{side_name}_gyro_pressure_alignment", alignment)
        add_item(f"{side_name}_heel_ball_onset_timing", side.get("heel_ball_pattern") or {})
    bi = analysis["bilateral"]
    bilateral_groups = (
        ("bilateral_heel_gait_timing", bi.get("gait_timing") or {}),
        ("bilateral_heel_only_support", bi.get("heel_only_support") or {}),
        ("bilateral_observed_sites_support", bi.get("observed_sites_support") or {}),
        ("bilateral_gyro_activity_ratio", bi.get("gyro_activity_ratio") or {}),
    )
    for group, block in bilateral_groups:
        if not block:
            block = {"quality": "unavailable", "rag_eligible": False, "quality_reasons": [bi.get("reason", "bilateral_unavailable")]}
        add_item(group, block)
    load = analysis["pressure_load"]
    add_item("pressure_load_distribution", load, quality="blocked", reasons=load.get("reasons", []))
    excluded.append({
        "metric_group": "sensor_site_saturation_diagnostics",
        "quality": "diagnostic_only",
        "rag_eligible": False,
        "reasons": ["diagnostic_sensitivity_analysis_not_a_validated_metric_group"],
    })
    return {
        "schema_version": "balance_rag_evidence_v3",
        "source": analysis["source"],
        "generated_at_unix_sec": analysis["generated_at_unix_sec"],
        "rag_eligible_metric_groups": [x["metric_group"] for x in eligible],
        "eligible_count": len(eligible),
        "excluded_count": len(excluded),
        "excluding_unreliable": True,
        "note": "quality가 valid이고 보정·검증·양발 요구조건을 모두 만족한 지표만 RAG 근거로 사용한다. limited/blocked/unavailable/진단용 지표는 절대 위기 판단·복지 추천의 근거로 쓰지 않는다.",
        "not_for_diagnosis": True,
        "excluded": excluded,
        "included": eligible,
    }


def analyze_balance(
    t_ms: Any,
    right: dict[str, Any] | None = None,
    left: dict[str, Any] | None = None,
    *,
    source: str = "unknown",
    config: BalanceConfig | None = None,
    participant_id: str | None = None,
    side_quality_issues: dict[str, list[str]] | None = None,
    session_quality_issues: list[str] | None = None,
) -> dict[str, Any]:
    """압력 접촉 이벤트 + 자이로를 이용한 독립 균형/안정성 분석.

    `right`/`left`는 {"heel": 1D ADC, "ball": 1D ADC, "gyro": (N,3), 선택 "gyro_bias_corrected": (N,3)}.
    `side_quality_issues`는 CSV 적재 단계에서 발견한 측면별 품질 사유, `session_quality_issues`는
    세션 전체(동기화·중복 수신 등)의 품질 사유다. 해당 사유가 있으면 지표를 `valid`/RAG에서 제외한다.
    """
    cfg = config or DEFAULT_CONFIG
    t = _finite_array(t_ms)
    if len(t) < 2 or not np.isfinite(t).all() or np.any(np.diff(t) <= 0):
        raise ValueError("t_ms는 길이 2 이상, 유한값, 엄격한 증가여야 합니다.")
    side_issues = side_quality_issues or {}
    session_issues = _dedupe([str(x) for x in (session_quality_issues or [])])
    side_issues = {
        side: _dedupe([*[str(x) for x in (side_issues.get(side) or [])], *session_issues])
        for side in ("left", "right")
    }
    dt_ms = float(np.median(np.diff(t)))
    gaps, gap_threshold_ms = _detect_time_gaps(t, cfg)
    gaps_over_max = [g for g in gaps if g["gap_ms"] > cfg.max_time_gap_ms]

    sides_internal: dict[str, Any] = {}
    for side_name, foot in (("left", left), ("right", right)):
        sides_internal[side_name] = _analyze_foot(
            t, foot, side_name, cfg, gaps, gap_threshold_ms, side_issues.get(side_name, []),
        )
    for side_name in ("left", "right"):
        si = sides_internal.get(side_name) or {}
        if si.get("available"):
            foot = left if side_name == "left" else right
            if foot.get("gyro_bias_corrected") is not None:
                g = foot.get("gyro_bias_corrected")
            else:
                g = foot.get("gyro")
            mag = None
            if g is not None:
                g_arr = np.asarray(g, dtype=np.float64)
                if g_arr.shape == (len(t), 3) and np.isfinite(g_arr).all():
                    mag = np.linalg.norm(g_arr, axis=1)
            si["_bilateral_internal"] = {
                "heel_events": si.get("_heel_events") if si.get("heel", {}).get("available") else None,
                "heel_state": si.get("_heel_state"),
                "ball_state": si.get("_ball_state"),
                "gyro_mag": mag,
            }
    heel_missing_intervals = [
        item for side_name in ("left", "right")
        for item in ((sides_internal.get(side_name) or {}).get("_heel_missing_intervals") or [])
    ]
    pressure_missing = any(
        bool((si.get(part) or {}).get("nonfinite_sample_count", 0) > 0)
        for si in sides_internal.values() if si.get("available")
        for part in ("heel", "ball")
    )
    bilateral = _bilateral_analysis(
        t, sides_internal.get("left"), sides_internal.get("right"), cfg, gaps, pressure_missing, heel_missing_intervals,
    )
    design_sides: dict[str, Any] = {}
    for side_name, foot in (("left", left), ("right", right)):
        design_sides[side_name] = _pressure_sensor_design_validation(
            t, foot, side_name, cfg, gaps, gap_threshold_ms, sides_internal.get(side_name) or {}, side_issues.get(side_name, []),
        )
    public_sides: dict[str, Any] = {}
    for side_name in ("left", "right"):
        s = dict(sides_internal.get(side_name) or {})
        for k in list(s.keys()):
            if k.startswith("_"):
                s.pop(k, None)
        public_sides[side_name] = s
    sides_for_load = {name: {part: public_sides[name].get(part) for part in ("heel", "ball")} for name in ("left", "right")}
    analysis = {
        "schema_version": "balance_stability_analysis_v3",
        "not_for_diagnosis": True,
        "source": source,
        "participant_id": participant_id,
        "generated_at_unix_sec": float(time.time()),
        "config": asdict(cfg),
        "input_quality_issues": side_issues,
        "session_quality_issues": session_issues,
        "time": {
            "n_samples": int(len(t)), "t_ms_first": float(t[0]), "t_ms_last": float(t[-1]),
            "duration_ms": float(t[-1] - t[0]), "median_dt_ms": dt_ms,
            "gap_threshold_ms": float(gap_threshold_ms), "gap_count": len(gaps),
            "gaps": gaps, "gaps_over_max_ms": gaps_over_max,
            "total_gap_missing_ms": float(sum(g["missing_ms"] for g in gaps)),
        },
        "sides": public_sides,
        "pressure_load": _pressure_load_block(sides_for_load, cfg),
        "bilateral": bilateral,
        "sensor_design_validation": {
            "schema_version": "pressure_sensor_design_validation_v1",
            "not_for_rag_evidence": True,
            "sides": design_sides,
            "note": "센서 측정 위치와 포화가 접촉/지지 비율에 미치는 영향을 확인하는 진단용 민감도 분석이다. 보정값이나 정답이 아니고, 두 지점 센서로 발 전체 접지면을 관측했다고 해석하지 않는다.",
        },
        "interpretation_rules": {
            "not_for_diagnosis": True,
            "clinical_validation": "없음. 규칙·임계값은 시연/연구용이며 현장 검증 전이다.",
            "single_foot_bilateral_null": "left 또는 right 데이터가 없으면 좌우 균형/비대칭/지지는 계산하지 않는다.",
            "saturation": "포화 비율이 높으면 절대 하중·하중 비율 지표는 차단한다. 접촉 시점 지표도 calibration/threshold 검증과 포화 기준을 통과하지 못하면 limited로 두고 RAG에서 제외한다.",
            "missing_data": "예상 샘플 간격을 넘는 시간 gap 또는 비유한 값과 맞닿은 접촉 구간은 지속시간에서 제외한다. 시간 gap이 있는 세션은 접촉/자이로/양발 지표를 valid로 승격하지 않으며, gap을 포함한 접촉 간격·보행 간격은 계산하지 않는다.",
            "heel_ball_pairing": "heel 접촉 후 ball 접촉이 다음 heel 접촉 시작 전에 시작한 경우에만 같은 보행 주기 쌍으로 사용한다.",
            "support_basis": "heel_only_support는 뒤꿈치 접촉 상태만의 비율이다. observed_sites_support는 heel 또는 ball 두 관측 지점 중 하나 이상 접촉한 비율이며, 어느 것도 발 전체 접지면을 직접 측정한 값이 아니다.",
            "gyro": "자이로 축/보정이 확인되지 않으면 절대 회전각·턴·좌우 비대칭을 만들지 않는다. 저회전 구간은 독립 관찰로 검증된 '정지'가 아니다.",
            "rag": "rag_eligible은 quality==valid를 포함한 모든 검증 조건을 만족한 경우에만 true다. limited/blocked/unavailable/진단용 지표는 RAG·위기 판단 근거에서 제외한다.",
        },
    }
    analysis["rag_evidence"] = _rag_evidence(analysis)
    return analysis
