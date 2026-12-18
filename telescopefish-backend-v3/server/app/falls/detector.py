"""Pure fall-suspicion detector from bilateral FSR + gyro samples.

This is a heuristic, unvalidated screening rule. It never diagnoses a fall and
never uses the CNN-LSTM as a fall classifier. Thresholds are configurable and
defaults are demonstration values only.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import os
from typing import Any

import numpy as np


@dataclass(frozen=True)
class FallConfig:
    sample_hz: float = 50.0
    window_s: float = 6.0
    min_span_s: float = 4.5
    min_samples_per_side: int = 120
    fresh_max_ms: float = 2500.0
    max_sample_gap_ms: float = 80.0
    sync_tolerance_ms: float = 1000.0
    impact_gyro_rad_s: float = 4.0
    impact_angular_accel_rad_s2: float = 80.0
    pressure_pre_window_s: float = 0.8
    pressure_post_window_s: float = 1.2
    pressure_drop_ratio: float = 0.55
    pressure_active_adc: float = 150.0
    max_saturation_ratio: float = 0.20
    quiet_delay_s: float = 0.3
    post_quiet_s: float = 1.5
    quiet_gyro_mean_rad_s: float = 0.25
    quiet_gyro_p95_rad_s: float = 0.35
    require_both_feet: bool = True
    dedup_cooldown_s: int = 120
    dedup_window_s: int = 120

    @classmethod
    def from_env(cls) -> "FallConfig":
        defaults = cls()
        env_specs: dict[str, tuple[str, type]] = {
            "sample_hz": ("FALL_SAMPLE_HZ", float),
            "window_s": ("FALL_WINDOW_S", float),
            "min_span_s": ("FALL_MIN_SPAN_S", float),
            "min_samples_per_side": ("FALL_MIN_SAMPLES_PER_SIDE", int),
            "fresh_max_ms": ("FALL_FRESH_MAX_MS", float),
            "max_sample_gap_ms": ("FALL_MAX_SAMPLE_GAP_MS", float),
            "sync_tolerance_ms": ("FALL_SYNC_TOLERANCE_MS", float),
            "impact_gyro_rad_s": ("FALL_IMPACT_GYRO_RAD_S", float),
            "impact_angular_accel_rad_s2": ("FALL_IMPACT_ANGULAR_ACCEL_RAD_S2", float),
            "pressure_pre_window_s": ("FALL_PRESSURE_PRE_WINDOW_S", float),
            "pressure_post_window_s": ("FALL_PRESSURE_POST_WINDOW_S", float),
            "pressure_drop_ratio": ("FALL_PRESSURE_DROP_RATIO", float),
            "pressure_active_adc": ("FALL_PRESSURE_ACTIVE_ADC", float),
            "max_saturation_ratio": ("FALL_MAX_SATURATION_RATIO", float),
            "quiet_delay_s": ("FALL_QUIET_DELAY_S", float),
            "post_quiet_s": ("FALL_POST_QUIET_S", float),
            "quiet_gyro_mean_rad_s": ("FALL_QUIET_GYRO_MEAN_RAD_S", float),
            "quiet_gyro_p95_rad_s": ("FALL_QUIET_GYRO_P95_RAD_S", float),
            "dedup_cooldown_s": ("FALL_DEDUP_SECONDS", int),
            "dedup_window_s": ("FALL_DEDUP_WINDOW_SECONDS", int),
        }
        values: dict[str, Any] = {}
        for field, (name, cast) in env_specs.items():
            raw = os.environ.get(name)
            if raw is None or not str(raw).strip():
                continue
            try:
                values[field] = cast(raw)
            except (TypeError, ValueError):
                continue
        if values.get("dedup_cooldown_s", 1) < 0 or values.get("dedup_window_s", 1) < 0:
            raise ValueError("fall dedup seconds must be non-negative")
        return cls(**{**asdict(defaults), **values})


DEFAULT_CONFIG = FallConfig()
GYRO_LSB_PER_DPS = 65.5
DEG_TO_RAD = math.pi / 180.0


def raw_gyro_to_rad_s(values: np.ndarray) -> np.ndarray:
    """Convert MPU-6050 raw register values (±500 dps, 65.5 LSB/dps) to rad/s."""
    return np.asarray(values, dtype=np.float64) / GYRO_LSB_PER_DPS * DEG_TO_RAD


def _to_ms(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _rows_window(rows: list[dict[str, Any]], start_ms: int, end_ms: int) -> list[dict[str, Any]]:
    selected = []
    for row in rows:
        t = _to_ms(row.get("t_ms"))
        if t is not None and start_ms <= t <= end_ms:
            selected.append(row)
    return selected


def _check_side(rows: list[dict[str, Any]], side: str, now_ms: int, cfg: FallConfig, window_s: float) -> dict[str, Any]:
    reasons: list[str] = []
    if not isinstance(rows, list) or not rows:
        return {"ok": False, "reasons": ["no_data"], "count": 0, "last_sample_ms": None}
    timestamps = np.asarray([_to_ms(row.get("t_ms")) for row in rows], dtype=np.float64)
    if not np.isfinite(timestamps).all():
        return {"ok": False, "reasons": ["invalid_timestamp"], "count": len(rows), "last_sample_ms": None}
    last_ms = int(timestamps[-1])
    end_ms = last_ms
    start_ms = int(end_ms - window_s * 1000)
    window = _rows_window(rows, start_ms, end_ms)
    if len(window) < cfg.min_samples_per_side:
        reasons.append(f"too_few_samples_{len(window)}")
    if last_ms > now_ms + 1000 or now_ms - last_ms > cfg.fresh_max_ms:
        reasons.append("stale_or_clock_mismatch")
    if len(window) >= 2:
        span = timestamps[-1] - timestamps[0]
        if span < cfg.min_span_s * 1000:
            reasons.append("window_too_short")
        gaps = np.diff(timestamps)
        if len(gaps) and float(np.max(gaps)) > cfg.max_sample_gap_ms:
            reasons.append("sample_gap")
    else:
        reasons.append("window_too_short")
    imu_missing = 0
    pressure_saturated = [0, 0]
    pressure_missing = 0
    for row in window:
        values = [row.get(name) for name in ("ax", "ay", "az", "gx", "gy", "gz")]
        if any(v is None for v in values):
            imu_missing += 1
        pressure = [row.get("heel"), row.get("ball")]
        for idx, value in enumerate(pressure):
            if value is None:
                pressure_missing += 1
                continue
            try:
                number = float(value)
            except (TypeError, ValueError):
                pressure_missing += 1
                continue
            if not math.isfinite(number) or number < 0 or number > 4095:
                pressure_missing += 1
            elif number >= 4095:
                pressure_saturated[idx] += 1
    if imu_missing:
        reasons.append("imu_missing")
    if pressure_missing:
        reasons.append("pressure_missing")
    total = len(window)
    saturation_ratio = max(pressure_saturated) / total if total else 0.0
    if total and saturation_ratio > cfg.max_saturation_ratio:
        reasons.append("pressure_saturation")
    return {
        "ok": not reasons,
        "reasons": reasons,
        "count": len(window),
        "last_sample_ms": last_ms,
        "first_sample_ms": int(timestamps[0]),
        "span_ms": float(timestamps[-1] - timestamps[0]) if len(timestamps) > 1 else 0.0,
        "imu_missing_rows": imu_missing,
        "pressure_missing_rows": pressure_missing,
        "saturation_ratio": float(saturation_ratio),
    }


def _side_arrays(window: list[dict[str, Any]]) -> dict[str, np.ndarray]:
    t = np.asarray([float(row["t_ms"]) for row in window], dtype=np.float64)
    raw = np.asarray([[float(row["gx"]), float(row["gy"]), float(row["gz"])] for row in window], dtype=np.float64)
    gyro = raw_gyro_to_rad_s(raw)
    total_pressure = np.asarray([float(row["heel"]) + float(row["ball"]) for row in window], dtype=np.float64)
    return {"t_ms": t, "gyro": gyro, "pressure": total_pressure}


def _side_candidate(
    side: str,
    window: list[dict[str, Any]],
    candidate_indices: np.ndarray,
    cfg: FallConfig,
) -> dict[str, Any]:
    data = _side_arrays(window)
    t = data["t_ms"]
    gyro = data["gyro"]
    magnitude = np.linalg.norm(gyro, axis=1)
    ang_accel = np.zeros(len(window), dtype=np.float64)
    if len(window) > 1:
        dt_s = np.diff(t) / 1000.0
        diff = np.diff(gyro, axis=0)
        # Physically meaningful derivative: magnitude of d(gyro_vector)/dt.
        vec_accel = np.linalg.norm(diff, axis=1) / np.maximum(dt_s, 1e-6)
        ang_accel[1:] = vec_accel
    gyro_norm_score = magnitude / max(cfg.impact_gyro_rad_s, 1e-9)
    accel_norm_score = ang_accel / max(cfg.impact_angular_accel_rad_s2, 1e-9)
    combined = np.maximum(gyro_norm_score, accel_norm_score)
    valid_candidates = candidate_indices[(candidate_indices >= 0) & (candidate_indices < len(window))]
    if len(valid_candidates) == 0:
        return {
            "side": side, "found": False, "reason": "no_candidate_window",
            "impact_time_ms": None, "gyro_peak_rad_s": float(np.max(magnitude)), "angular_accel_peak_rad_s2": float(np.max(ang_accel)),
            "pressure_drop": None, "pressure_pre": None, "pressure_post_min": None,
        }
    best = int(valid_candidates[int(np.argmax(combined[valid_candidates]))])
    if combined[best] < 1.0:
        return {
            "side": side, "found": False, "reason": "no_impact_threshold_exceeded",
            "impact_time_ms": int(t[best]), "gyro_peak_rad_s": float(np.max(magnitude)), "angular_accel_peak_rad_s2": float(np.max(ang_accel)),
            "pressure_drop": None, "pressure_pre": None, "pressure_post_min": None,
        }
    impact_ms = int(t[best])
    pre = data["pressure"][(t >= impact_ms - cfg.pressure_pre_window_s * 1000) & (t <= impact_ms)]
    post = data["pressure"][(t >= impact_ms) & (t <= impact_ms + cfg.pressure_post_window_s * 1000)]
    pre_mean = float(np.mean(pre)) if len(pre) else None
    post_min = float(np.min(post)) if len(post) else None
    drop = ((pre_mean - post_min) / pre_mean) if pre_mean and pre_mean > 0 and post_min is not None else None
    quiet_start = impact_ms + cfg.quiet_delay_s * 1000
    tail_mask = t >= quiet_start
    tail = magnitude[tail_mask]
    tail_duration = float(t[-1] - quiet_start) if len(t) and t[-1] >= quiet_start else 0.0
    quiet_ok = False
    if len(tail) >= max(5, int(cfg.post_quiet_s * cfg.sample_hz * 0.5)):
        mean_tail = float(np.mean(tail))
        p95_tail = float(np.percentile(tail, 95))
        quiet_ok = (
            tail_duration >= cfg.post_quiet_s * 1000
            and mean_tail <= cfg.quiet_gyro_mean_rad_s
            and p95_tail <= cfg.quiet_gyro_p95_rad_s
        )
    else:
        mean_tail = float(np.mean(tail)) if len(tail) else None
        p95_tail = float(np.percentile(tail, 95)) if len(tail) else None
    pressure_ok = drop is not None and drop >= cfg.pressure_drop_ratio and pre_mean is not None and pre_mean >= cfg.pressure_active_adc
    return {
        "side": side, "found": bool(combined[best] >= 1.0 and quiet_ok and pressure_ok),
        "reason": None if (combined[best] >= 1.0 and quiet_ok and pressure_ok) else (
            "pressure_drop_insufficient" if not pressure_ok else ("quiet_period_insufficient" if not quiet_ok else "impact_below_threshold")
        ),
        "impact_time_ms": impact_ms,
        "gyro_peak_rad_s": float(magnitude[best]),
        "angular_accel_peak_rad_s2": float(ang_accel[best]),
        "impact_score": float(combined[best]),
        "pressure_pre_mean": pre_mean,
        "pressure_post_min": post_min,
        "pressure_drop_ratio": drop,
        "quiet_duration_ms": tail_duration,
        "quiet_gyro_mean_rad_s": mean_tail,
        "quiet_gyro_p95_rad_s": p95_tail,
        "quiet_ok": quiet_ok,
    }


def detect_fall(
    left_rows: list[dict[str, Any]] | None,
    right_rows: list[dict[str, Any]] | None,
    *,
    now_ms: int,
    config: FallConfig | None = None,
) -> dict[str, Any]:
    """Analyze recent bilateral raw rows and return suspected/normal/hold."""
    cfg = config or DEFAULT_CONFIG
    left_rows = list(left_rows or [])
    right_rows = list(right_rows or [])
    quality_left = _check_side(left_rows, "L", now_ms, cfg, cfg.window_s)
    quality_right = _check_side(right_rows, "R", now_ms, cfg, cfg.window_s)
    quality = {"ok": bool(quality_left["ok"] and quality_right["ok"]), "L": quality_left, "R": quality_right, "window_s": cfg.window_s}
    base = {
        "status": "hold", "fall_suspected": False, "event_key": None, "impact_time_ms": None,
        "evidence": {}, "quality": quality, "thresholds": asdict(cfg),
        "thresholds_validated": False, "not_diagnosis": True,
        "message": "센서 데이터 품질이 부족해 낙상 의심 판정을 보류합니다.",
    }
    if not quality_left["ok"] or not quality_right["ok"]:
        return base
    last_left = quality_left["last_sample_ms"]
    last_right = quality_right["last_sample_ms"]
    if last_left is None or last_right is None or abs(int(last_left) - int(last_right)) > cfg.sync_tolerance_ms:
        base["quality"]["sync_ok"] = False
        base["quality"]["sync_offset_ms"] = abs(int(last_left) - int(last_right)) if last_left is not None and last_right is not None else None
        return base
    end_ms = max(int(last_left), int(last_right))
    start_ms = int(end_ms - cfg.window_s * 1000)
    left_window = _rows_window(left_rows, start_ms, end_ms)
    right_window = _rows_window(right_rows, start_ms, end_ms)
    # Require enough trailing quiet time after a candidate impact.
    trailing_ms = (cfg.quiet_delay_s + cfg.post_quiet_s) * 1000
    latest_candidate_ms = end_ms - trailing_ms
    left_candidates = np.asarray([
        i for i, row in enumerate(left_window)
        if _to_ms(row.get("t_ms")) is not None and _to_ms(row.get("t_ms")) <= latest_candidate_ms
        and (_to_ms(row.get("t_ms")) or 0) >= start_ms + 500
    ], dtype=int)
    right_candidates = np.asarray([
        i for i, row in enumerate(right_window)
        if _to_ms(row.get("t_ms")) is not None and _to_ms(row.get("t_ms")) <= latest_candidate_ms
        and (_to_ms(row.get("t_ms")) or 0) >= start_ms + 500
    ], dtype=int)
    left_result = _side_candidate("L", left_window, left_candidates, cfg)
    right_result = _side_candidate("R", right_window, right_candidates, cfg)
    same_or_near = (
        left_result.get("impact_time_ms") is not None
        and right_result.get("impact_time_ms") is not None
        and abs(int(left_result["impact_time_ms"]) - int(right_result["impact_time_ms"])) <= 1500
    )
    both = bool(left_result["found"] and right_result["found"] and same_or_near)
    suspected = both if cfg.require_both_feet else bool(left_result["found"] or right_result["found"])
    base["evidence"] = {
        "left": left_result, "right": right_result,
        "impact_time_offset_ms": (
            int(left_result["impact_time_ms"]) if left_result.get("impact_time_ms") is not None else None
        ),
        "sequence": ["rapid_angular_change", "bilateral_pressure_change", "post_impact_motion_reduction"],
        "pressure_definition": "heel+ball raw ADC; no kgf conversion",
        "not_clinically_validated": True,
    }
    if suspected:
        impact_ms = int(min(
            x for x in (left_result["impact_time_ms"], right_result["impact_time_ms"]) if x is not None
        ))
        base.update({
            "status": "suspected",
            "fall_suspected": True,
            "impact_time_ms": impact_ms,
            "event_key": f"fall_suspected:slipper:{impact_ms}",
            "message": "낙상 의심 신호가 감지되었습니다. 본인과 보호자의 확인이 필요합니다. 낙상 확정이나 의료 진단이 아닙니다.",
        })
        return base
    base.update({
        "status": "normal",
        "message": "낙상 의심 순서가 확인되지 않았습니다.",
        "evidence": {
            **base["evidence"],
            "reasons": {
                "left": left_result.get("reason"), "right": right_result.get("reason"),
                "sync_ok": same_or_near,
            },
        },
    })
    return base
