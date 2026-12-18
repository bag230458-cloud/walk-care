"""FSR402 ADC 원시값·포화 감시·센서별 품질 추적.

ADC 0~4095 레일은 감지할 수 있지만, 센서 자체의 물리적 포화나 실제 kgf 값은
ADC/보정만으로 확정하지 않는다. 방향은 실제 무부하·착용 보정값으로 판단한다.
세션 전체 이력과 현재 신뢰도(최근 구간·복구 여부)를 분리한다.
"""
from __future__ import annotations

import math
import os
from typing import Any

SIDES = ("left", "right")
CHANNELS = ("heel", "ball")
CONTEXTS = ("overall", "unloaded", "light", "loaded", "walking")
HIST_BINS = 64
ADC_MIN = 0.0
ADC_MAX = 4095.0
ADC_UNLOADED_INTENSITY_MAX = 0.05
ADC_LIGHT_INTENSITY_MAX = 0.30
SAMPLE_INTERVAL_MS = 20.0

# 실측 전 시연용 잠정 기준. 환경변수로 조정 가능하며 실측 임계값으로 확정하지 않는다.
DEFAULT_PRESSURE_CONFIG: dict[str, Any] = {
    "saturation_long_ms": 1000.0,
    "recent_window_ms": 10000.0,
    "saturation_ratio_watch": 0.10,
    "saturation_ratio_min_samples": 50,
    "recovery_normal_ms": 3000.0,
    "recovery_release_intensity": 0.30,
    "basis": "demo_unvalidated",
}


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def get_pressure_config() -> dict[str, Any]:
    return {
        "saturation_long_ms": _env_float("WALKCARE_PRESSURE_SATURATION_LONG_MS", DEFAULT_PRESSURE_CONFIG["saturation_long_ms"]),
        "recent_window_ms": _env_float("WALKCARE_PRESSURE_RECENT_WINDOW_MS", DEFAULT_PRESSURE_CONFIG["recent_window_ms"]),
        "saturation_ratio_watch": _env_float("WALKCARE_PRESSURE_SATURATION_RATIO_WATCH", DEFAULT_PRESSURE_CONFIG["saturation_ratio_watch"]),
        "saturation_ratio_min_samples": int(_env_float("WALKCARE_PRESSURE_SATURATION_RATIO_MIN_SAMPLES", DEFAULT_PRESSURE_CONFIG["saturation_ratio_min_samples"])),
        "recovery_normal_ms": _env_float("WALKCARE_PRESSURE_RECOVERY_NORMAL_MS", DEFAULT_PRESSURE_CONFIG["recovery_normal_ms"]),
        "recovery_release_intensity": _env_float("WALKCARE_PRESSURE_RECOVERY_RELEASE_INTENSITY", DEFAULT_PRESSURE_CONFIG["recovery_release_intensity"]),
        "basis": "demo_unvalidated",
        "note": "실측 전 시연·검증용 잠정 기준이다. 실제 FSR402 현장 데이터로 확정하지 않는다.",
    }


def _sensor_state() -> dict[str, Any]:
    return {
        "raw_min": None,
        "raw_max": None,
        "raw_count": 0,
        "last_raw_adc": None,
        "last_intensity": None,
        "upper_limit_count": 0,
        "lower_limit_count": 0,
        "saturation_count": 0,
        "saturation_start_ms": None,
        "last_sample_ms": None,
        "current_saturation_duration_ms": 0.0,
        "max_saturation_duration_ms": 0.0,
        "calibration_direction": "unknown",
        "currently_saturated": False,
        "recent_flags": [],
        "needs_recovery": False,
        "recovered_after_saturation": False,
        "recovered_at_ms": None,
        "normal_recovery_ms": 0.0,
        "release_after_saturation": False,
        "contexts": {
            context: {"count": 0, "min": None, "max": None, "sum": 0.0, "sum_sq": 0.0, "hist": [0] * HIST_BINS}
            for context in CONTEXTS
        },
    }


def new_pressure_state() -> dict[str, Any]:
    return {
        "mode": None,
        "total_samples": 0,
        "adc_samples": 0,
        "sensors": {side: {channel: _sensor_state() for channel in CHANNELS} for side in SIDES},
    }


def _hist_bin(raw: float) -> int:
    return max(0, min(HIST_BINS - 1, int(raw / (ADC_MAX / HIST_BINS))))


def _hist_quantile(hist: list[int], q: float) -> float | None:
    total = sum(hist)
    if total <= 0:
        return None
    target = q * (total - 1)
    acc = 0
    for idx, count in enumerate(hist):
        if count <= 0:
            continue
        if acc + count > target:
            return (idx + 0.5) * (ADC_MAX / HIST_BINS)
        acc += count
    return ADC_MAX


def _context_stats(context_state: dict[str, Any]) -> dict[str, Any]:
    count = int(context_state.get("count", 0))
    if count <= 0:
        return {"count": 0, "min": None, "max": None, "mean": None, "std": None, "p01": None, "p05": None, "p25": None, "p50": None, "p75": None, "p95": None, "p99": None}
    mean = float(context_state.get("sum", 0.0)) / count
    variance = max(0.0, float(context_state.get("sum_sq", 0.0)) / count - mean * mean)
    hist = context_state.get("hist") or []
    return {
        "count": count,
        "min": context_state.get("min"),
        "max": context_state.get("max"),
        "mean": mean,
        "std": math.sqrt(variance),
        "p01": _hist_quantile(hist, 0.01),
        "p05": _hist_quantile(hist, 0.05),
        "p25": _hist_quantile(hist, 0.25),
        "p50": _hist_quantile(hist, 0.50),
        "p75": _hist_quantile(hist, 0.75),
        "p95": _hist_quantile(hist, 0.95),
        "p99": _hist_quantile(hist, 0.99),
    }


def _update_context(sensor: dict[str, Any], context: str, raw: float) -> None:
    ctx = sensor["contexts"][context]
    ctx["count"] = int(ctx["count"]) + 1
    ctx["min"] = raw if ctx["min"] is None else min(float(ctx["min"]), raw)
    ctx["max"] = raw if ctx["max"] is None else max(float(ctx["max"]), raw)
    ctx["sum"] = float(ctx["sum"]) + raw
    ctx["sum_sq"] = float(ctx["sum_sq"]) + raw * raw
    ctx["hist"][_hist_bin(raw)] += 1


def _recent_count(config: dict[str, Any]) -> int:
    return max(1, int(round(float(config["recent_window_ms"]) / SAMPLE_INTERVAL_MS)))


def _recent_ratio(sensor: dict[str, Any]) -> tuple[float | None, int]:
    flags = sensor.get("recent_flags") or []
    if not flags:
        return None, 0
    return sum(int(v) for v in flags) / len(flags), len(flags)


def _sensor_quality(sensor: dict[str, Any], mode: str, *, pressure_available: bool, config: dict[str, Any]) -> str:
    if not pressure_available:
        return "unavailable"
    raw_count = int(sensor.get("raw_count", 0))
    if mode not in ("adc", "mixed") or raw_count == 0:
        return "normalized_input" if mode == "normalized" else "unconfirmed"
    if (sensor.get("calibration_direction") or "unknown") == "unknown":
        return "direction_unknown"
    ratio, recent_n = _recent_ratio(sensor)
    min_samples = max(1, min(int(config.get("saturation_ratio_min_samples", 50)), _recent_count(config)))
    ratio_effective = bool(ratio is not None and recent_n >= min_samples and ratio >= float(config["saturation_ratio_watch"]))
    currently_saturated = bool(sensor.get("currently_saturated", False))
    lower_than_long = float(sensor.get("current_saturation_duration_ms", 0.0)) < float(config["saturation_long_ms"])
    if currently_saturated and (not lower_than_long or ratio_effective):
        return "saturation_suspected"
    if sensor.get("needs_recovery"):
        return "saturation_suspected"
    if sensor.get("recovered_after_saturation"):
        return "recovered"
    if currently_saturated:
        return "brief_saturation"
    return "normal"


def update_window(
    pressure_state: dict[str, Any] | None,
    samples_by_side: dict[str, list[dict[str, Any]]],
    *,
    valid: bool = False,
    steps_total: int = 0,
) -> dict[str, Any]:
    """창의 압력 샘플로 포화·복구·원시 통계를 갱신한다. walking 통계는 별도 함수 사용."""
    state = pressure_state if isinstance(pressure_state, dict) and "sensors" in pressure_state else new_pressure_state()
    config = get_pressure_config()
    n_recent = _recent_count(config)
    mode_seen = False
    for side in SIDES:
        samples = sorted(samples_by_side.get(side) or [], key=lambda s: float(s["abs_ms"]))
        for sample in samples:
            raw_heel = sample.get("raw_heel")
            raw_ball = sample.get("raw_ball")
            if raw_heel is None and raw_ball is None:
                mode_seen = True
            state["total_samples"] = int(state.get("total_samples", 0)) + 1
            if raw_heel is not None or raw_ball is not None:
                state["adc_samples"] = int(state.get("adc_samples", 0)) + 1
            for channel, raw_value, intensity_key, direction_key in (
                ("heel", raw_heel, "heel", "adc_direction_heel"),
                ("ball", raw_ball, "ball", "adc_direction_ball"),
            ):
                sensor = state["sensors"][side][channel]
                intensity = max(0.0, min(1.0, float(sample.get(intensity_key, 0.0) or 0.0)))
                sensor["last_intensity"] = intensity
                if raw_value is None:
                    continue
                raw = float(raw_value)
                if not math.isfinite(raw):
                    continue
                raw = max(ADC_MIN, min(ADC_MAX, raw))
                sensor["raw_count"] = int(sensor.get("raw_count", 0)) + 1
                sensor["raw_min"] = raw if sensor["raw_min"] is None else min(float(sensor["raw_min"]), raw)
                sensor["raw_max"] = raw if sensor["raw_max"] is None else max(float(sensor["raw_max"]), raw)
                sensor["last_raw_adc"] = raw
                context = "unloaded" if intensity <= ADC_UNLOADED_INTENSITY_MAX else ("light" if intensity <= ADC_LIGHT_INTENSITY_MAX else "loaded")
                _update_context(sensor, "overall", raw)
                _update_context(sensor, context, raw)
                direction = str(sample.get(direction_key) or "unknown")
                if direction in ("increasing", "decreasing"):
                    sensor["calibration_direction"] = direction
                upper = raw >= ADC_MAX
                lower = raw <= ADC_MIN
                if upper:
                    sensor["upper_limit_count"] = int(sensor.get("upper_limit_count", 0)) + 1
                if lower:
                    sensor["lower_limit_count"] = int(sensor.get("lower_limit_count", 0)) + 1
                sensor["upper_limit_reached"] = bool(sensor.get("upper_limit_count", 0) > 0)
                sensor["lower_limit_reached"] = bool(sensor.get("lower_limit_count", 0) > 0)
                if direction == "increasing":
                    saturated = upper
                elif direction == "decreasing":
                    saturated = lower
                else:
                    saturated = False
                abs_ms = float(sample["abs_ms"])
                last_ms = sensor.get("last_sample_ms")
                gap = (abs_ms - float(last_ms)) if last_ms is not None else None
                contiguous_gap = gap is not None and 0 <= gap <= 200.0
                flags = sensor.setdefault("recent_flags", [])
                flags.append(1 if saturated else 0)
                if len(flags) > n_recent:
                    del flags[:-n_recent]
                ratio, recent_n = _recent_ratio(sensor)
                min_samples = max(1, min(int(config.get("saturation_ratio_min_samples", 50)), n_recent))
                ratio_effective = bool(ratio is not None and recent_n >= min_samples and ratio >= float(config["saturation_ratio_watch"]))
                if saturated:
                    sensor["saturation_count"] = int(sensor.get("saturation_count", 0)) + 1
                    if sensor.get("saturation_start_ms") is None or not contiguous_gap:
                        sensor["saturation_start_ms"] = abs_ms
                        duration = 20.0
                    else:
                        duration = abs_ms - float(sensor["saturation_start_ms"]) + 20.0
                    sensor["current_saturation_duration_ms"] = duration
                    sensor["max_saturation_duration_ms"] = max(float(sensor.get("max_saturation_duration_ms", 0.0)), duration)
                    sensor["currently_saturated"] = True
                    if duration >= float(config["saturation_long_ms"]) or ratio_effective:
                        sensor["needs_recovery"] = True
                        sensor["recovered_after_saturation"] = False
                        sensor["recovered_at_ms"] = None
                        sensor["normal_recovery_ms"] = 0.0
                        sensor["release_after_saturation"] = False
                else:
                    sensor["saturation_start_ms"] = None
                    sensor["current_saturation_duration_ms"] = 0.0
                    sensor["currently_saturated"] = False
                    if sensor.get("needs_recovery"):
                        if contiguous_gap:
                            sensor["normal_recovery_ms"] = float(sensor.get("normal_recovery_ms", 0.0)) + gap
                        else:
                            sensor["normal_recovery_ms"] = 20.0
                        if intensity <= float(config["recovery_release_intensity"]):
                            sensor["release_after_saturation"] = True
                        if float(sensor.get("normal_recovery_ms", 0.0)) >= float(config["recovery_normal_ms"]) and sensor.get("release_after_saturation"):
                            sensor["needs_recovery"] = False
                            sensor["recovered_after_saturation"] = True
                            sensor["recovered_at_ms"] = abs_ms
                sensor["last_sample_ms"] = abs_ms
    if any((state["sensors"][side][ch].get("raw_count", 0) > 0) for side in SIDES for ch in CHANNELS):
        state["mode"] = "adc" if state.get("adc_samples", 0) >= state.get("total_samples", 0) else "mixed"
    elif mode_seen or state.get("total_samples", 0) > 0:
        state["mode"] = "normalized"
    return state


def add_walking_stats(pressure_state: dict[str, Any] | None, samples_by_side: dict[str, list[dict[str, Any]]]) -> None:
    state = pressure_state if isinstance(pressure_state, dict) and "sensors" in pressure_state else None
    if state is None:
        return
    for side in SIDES:
        samples = sorted(samples_by_side.get(side) or [], key=lambda s: float(s["abs_ms"]))
        for sample in samples:
            for channel in CHANNELS:
                raw_value = sample.get("raw_heel" if channel == "heel" else "raw_ball")
                if raw_value is None:
                    continue
                raw = float(raw_value)
                if not math.isfinite(raw):
                    continue
                raw = max(ADC_MIN, min(ADC_MAX, raw))
                _update_context(state["sensors"][side][channel], "walking", raw)


def current_foot_reliability(pressure_state: dict[str, Any] | None, *, pressure_available: bool = True) -> dict[str, bool]:
    state = pressure_state if isinstance(pressure_state, dict) and "sensors" in pressure_state else new_pressure_state()
    config = get_pressure_config()
    mode = state.get("mode") if pressure_available else "unavailable"
    result: dict[str, bool] = {}
    for side in SIDES:
        reliable = True
        for channel in CHANNELS:
            sensor = (state.get("sensors") or {}).get(side, {}).get(channel) or _sensor_state()
            quality = _sensor_quality(sensor, mode, pressure_available=pressure_available, config=config)
            if quality == "saturation_suspected":
                reliable = False
        result[side] = reliable
    return result


def summarize(pressure_state: dict[str, Any] | None, *, pressure_available: bool) -> dict[str, Any]:
    state = pressure_state if isinstance(pressure_state, dict) and "sensors" in pressure_state else new_pressure_state()
    config = get_pressure_config()
    mode = state.get("mode") if pressure_available else "unavailable"
    sensors_out: dict[str, Any] = {}
    foot_reliable: dict[str, bool] = {}
    for side in SIDES:
        sensors_out[side] = {}
        reliable = True
        for channel in CHANNELS:
            sensor = (state.get("sensors") or {}).get(side, {}).get(channel) or _sensor_state()
            raw_count = int(sensor.get("raw_count", 0))
            cumulative_saturation_count = int(sensor.get("saturation_count", 0))
            direction = sensor.get("calibration_direction") or "unknown"
            recent_ratio, recent_n = _recent_ratio(sensor)
            cumulative_ratio = (cumulative_saturation_count / raw_count) if raw_count > 0 else None
            quality = _sensor_quality(sensor, mode, pressure_available=pressure_available, config=config)
            timing_reliable = quality != "saturation_suspected"
            reliable = reliable and timing_reliable
            contexts = {ctx: _context_stats(sensor["contexts"][ctx]) for ctx in CONTEXTS}
            recovered = bool(sensor.get("recovered_after_saturation", False) and not sensor.get("needs_recovery"))
            if not pressure_available:
                recovery_state = "unavailable"
            elif sensor.get("needs_recovery"):
                recovery_state = "recovering"
            elif recovered:
                recovery_state = "recovered"
            elif sensor.get("currently_saturated") or cumulative_saturation_count > 0:
                recovery_state = "not_required" if not sensor.get("needs_recovery") else "recovering"
            else:
                recovery_state = "not_required"
            sensors_out[side][channel] = {
                "raw_adc": sensor.get("last_raw_adc"),
                "relative_contact_intensity": sensor.get("last_intensity"),
                "adc_min": sensor.get("raw_min"),
                "adc_max": sensor.get("raw_max"),
                "upper_limit_reached": bool(sensor.get("upper_limit_reached", False)),
                "lower_limit_reached": bool(sensor.get("lower_limit_reached", False)),
                "upper_limit_count": int(sensor.get("upper_limit_count", 0)),
                "lower_limit_count": int(sensor.get("lower_limit_count", 0)),
                "saturation_direction": direction,
                "saturation_count": cumulative_saturation_count,
                "cumulative_saturation_count": cumulative_saturation_count,
                "cumulative_saturation_ratio": cumulative_ratio,
                "current_saturation_duration_ms": float(sensor.get("current_saturation_duration_ms", 0.0)),
                "recent_window_ms": float(config["recent_window_ms"]),
                "recent_sample_count": recent_n,
                "recent_saturation_ratio": recent_ratio,
                "saturation_ratio": recent_ratio,
                "max_saturation_duration_ms": float(sensor.get("max_saturation_duration_ms", 0.0)),
                "session_max_saturation_duration_ms": float(sensor.get("max_saturation_duration_ms", 0.0)),
                "normal_recovery_ms": float(sensor.get("normal_recovery_ms", 0.0)),
                "release_after_saturation": bool(sensor.get("release_after_saturation", False)),
                "recovered_after_saturation": recovered,
                "recovery_state": recovery_state,
                "recovered_at_ms": sensor.get("recovered_at_ms"),
                "saturation_quality": quality,
                "contact_timing_reliable": timing_reliable,
                "raw_sample_count": raw_count,
                "raw_stats": contexts,
            }
        foot_reliable[side] = reliable
    overall = "not_applicable" if not pressure_available else ("reliable" if all(foot_reliable.values()) else "partial_saturation_uncertain")
    return {
        "mode": mode,
        "pressure_available": bool(pressure_available),
        "total_samples": int(state.get("total_samples", 0)),
        "adc_samples": int(state.get("adc_samples", 0)),
        "sensors": sensors_out,
        "foot_timing_reliable": foot_reliable,
        "overall_reliability": overall,
        "demo_thresholds": {k: config[k] for k in ("saturation_long_ms", "recent_window_ms", "saturation_ratio_watch", "saturation_ratio_min_samples", "recovery_normal_ms", "recovery_release_intensity")},
        "config": config,
        "note": "ADC 0~4095 레일 도달을 원시값으로 감지한다. ADC 상한 도달이 센서 자체의 물리적 포화나 kgf 값을 의미하지는 않으며, 방향은 실제 무부하·착용 보정값으로 판단한다. 과거 포화 이력은 유지하되 최근 구간과 복구 기준을 충족하면 현재 신뢰도를 정상 복구한다. 복구 기준은 실측 전 시연용 잠정값이다.",
    }
