"""Personal gait profile features and deviation judgment (pure functions)."""
from __future__ import annotations

from datetime import datetime, timezone
from statistics import median, pstdev
from typing import Any

from app.analysis import config


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _ms(value: Any) -> int | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp() * 1000)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    return None


def _side_features(rows: list[dict[str, Any]], window_s: int) -> dict[str, float | None]:
    min_strides = config.WINDOW_MIN_STRIDES.get(window_s)
    if min_strides is None:
        return {"stride_ms": None, "stride_cv_pct": None, "stance_ms": None, "heel_to_ball_ms": None}
    strides = [v for v in (_num(row.get("stride_ms")) for row in rows) if v is not None and v >= 0]
    if len(strides) < min_strides:
        return {"stride_ms": None, "stride_cv_pct": None, "stance_ms": None, "heel_to_ball_ms": None}
    stance = [v for v in (_num(row.get("stance_ms")) for row in rows) if v is not None and v >= 0]
    transfer = [v for v in (_num(row.get("heel_to_ball_ms")) for row in rows) if v is not None and v >= 0]
    mean_stride = sum(strides) / len(strides)
    return {
        "stride_ms": float(median(strides)),
        "stride_cv_pct": (pstdev(strides) / mean_stride * 100.0) if mean_stride > 0 else None,
        "stance_ms": float(median(stance)) if stance else None,
        "heel_to_ball_ms": float(median(transfer)) if transfer else None,
    }


def extract_features(
    steps: list[dict[str, Any]],
    window_s: int,
    *,
    start_ms: int | None = None,
    end_ms: int | None = None,
) -> dict[str, float | None]:
    """Compute per-side and LR feature keys for one window's step_cycles rows."""
    rows_by_side: dict[str, list[dict[str, Any]]] = {"L": [], "R": []}
    for row in steps:
        side = row.get("side")
        if side not in rows_by_side:
            continue
        heel_ms = _ms(row.get("heel_at"))
        if start_ms is not None and heel_ms is not None and heel_ms < start_ms:
            continue
        if end_ms is not None and heel_ms is not None and heel_ms >= end_ms:
            continue
        rows_by_side[side].append(row)
    side_values = {side: _side_features(rows_by_side[side], window_s) for side in ("L", "R")}
    out: dict[str, float | None] = {}
    for side in ("L", "R"):
        for name, value in side_values[side].items():
            out[f"{side}.{name}"] = value
    left_stance = side_values["L"].get("stance_ms")
    right_stance = side_values["R"].get("stance_ms")
    if left_stance is not None and right_stance is not None and (left_stance + right_stance) > 0:
        out["LR.stance_diff_pct"] = abs(left_stance - right_stance) / ((left_stance + right_stance) / 2.0) * 100.0
    else:
        out["LR.stance_diff_pct"] = None
    return out


def _feature_floor(feature_key: str) -> float:
    suffix = feature_key.split(".", 1)[-1]
    return float(config.PROFILE_MAD_FLOORS.get(suffix, 1.0))


def fit(
    windows: list[dict[str, float | None]],
    *,
    window_s: int,
    version: str,
    stand: dict[str, Any] | None = None,
    sides: Any = None,
    recorded_at: str | None = None,
) -> dict[str, Any]:
    """Fit median/MAD/floor profile features from feature dictionaries of many windows."""
    min_windows = config.PROFILE_MIN_WINDOWS.get(window_s)
    if min_windows is None:
        raise ValueError("지원하지 않는 window_s")
    usable_windows = [w for w in windows if isinstance(w, dict)]
    if len(usable_windows) < min_windows:
        raise ValueError(f"학습 구간이 부족합니다: {len(usable_windows)}/{min_windows}")
    all_keys = sorted({key for window in usable_windows for key in window})
    features: dict[str, dict[str, float]] = {}
    for key in all_keys:
        values = [v for v in (_num(window.get(key)) for window in usable_windows) if v is not None]
        if not values:
            continue
        med = float(median(values))
        raw_mad = float(median([abs(v - med) for v in values]))
        floor = _feature_floor(key)
        features[key] = {"median": med, "mad": raw_mad, "floor": max(floor, 1e-9)}
    if not features:
        raise ValueError("학습할 수 있는 특징이 없습니다")
    derived_sides: set[str] = set()
    for key in features:
        prefix = key.split(".", 1)[0]
        if prefix in ("L", "R"):
            derived_sides.add(prefix)
    if sides is None:
        side_payload: Any = sorted(derived_sides)
    elif isinstance(sides, dict):
        side_payload = {side: bool(sides.get(side)) for side in ("L", "R") if side in sides}
    else:
        side_payload = list(sides)
    return {
        "version": version,
        "window_s": int(window_s),
        "sides": side_payload,
        "stand": stand or {},
        "features": features,
        "n_windows": int(len(usable_windows)),
        "recorded_at": recorded_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _group_values(profile_features: dict[str, Any], current: dict[str, Any], group: str) -> tuple[str, list[float], list[float], list[float]]:
    if group == "balance":
        key = "LR.stance_diff_pct"
        current_value = _num(current.get(key))
        entry = profile_features.get(key)
        if current_value is None or not isinstance(entry, dict) or _num(entry.get("median")) is None:
            return key, [], [], []
        usual = float(_num(entry.get("median")))
        floor = float(_num(entry.get("floor")) or 1.0)
        mad = float(_num(entry.get("mad")) or 0.0)
        denom = max(mad, floor, 1e-9)
        z = 0.6745 * (current_value - usual) / denom
        return key, [current_value], [usual], [z]
    suffix = config.FEATURE_GROUPS[group][0]
    values: list[float] = []
    usuals: list[float] = []
    zs: list[float] = []
    for side in ("L", "R"):
        key = f"{side}.{suffix}"
        current_value = _num(current.get(key))
        entry = profile_features.get(key)
        if current_value is None or not isinstance(entry, dict) or _num(entry.get("median")) is None:
            continue
        usual = float(_num(entry.get("median")))
        floor = float(_num(entry.get("floor")) or 1.0)
        mad = float(_num(entry.get("mad")) or 0.0)
        denom = max(mad, floor, 1e-9)
        values.append(current_value)
        usuals.append(usual)
        zs.append(0.6745 * (current_value - usual) / denom)
    return suffix, values, usuals, zs


def evaluate_window(profile: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Evaluate one window against a fitted profile. Pure function."""
    profile_features = profile.get("features") if isinstance(profile.get("features"), dict) else {}
    rows: list[dict[str, Any]] = []
    for group, (_, label, unit) in config.FEATURE_GROUPS.items():
        _, values, usuals, zs = _group_values(profile_features, current, group)
        if not values:
            continue
        value = sum(values) / len(values)
        usual = sum(usuals) / len(usuals)
        min_abs_index = min(range(len(zs)), key=lambda i: abs(zs[i]))
        z = zs[min_abs_index]
        if all(z_i >= config.DEVIATION_Z_LIMIT for z_i in zs) or all(z_i <= -config.DEVIATION_Z_LIMIT for z_i in zs):
            is_out = True
        else:
            is_out = False
        rows.append({
            "key": group,
            "label": label,
            "unit": unit,
            "value": round(value, 3),
            "usual": round(usual, 3),
            "z": round(z, 3),
            "out": bool(is_out),
        })
    return {
        "features": rows,
        "computed_groups": len(rows),
        "out_groups": sum(1 for row in rows if row["out"]),
    }


def judge_deviation(
    profile: dict[str, Any],
    current_features: dict[str, float | None],
    previous_features: dict[str, float | None] | None,
    *,
    has_signal: bool = True,
) -> dict[str, Any]:
    """Return the public live deviation shape. No probability/risk numbers."""
    current = evaluate_window(profile, current_features)
    previous = evaluate_window(profile, previous_features) if previous_features is not None else None
    reason: str | None = None
    if current["computed_groups"] < config.DEVIATION_MIN_GROUPS:
        status = "unknown"
        reason = "few_steps" if has_signal else "no_signal"
    elif (
        current["out_groups"] >= config.DEVIATION_REQUIRED_OUT_GROUPS
        and previous is not None
        and previous["out_groups"] >= config.DEVIATION_REQUIRED_OUT_GROUPS
    ):
        status = "changed"
    else:
        status = "normal"
    return {
        "status": status,
        "window_s": int(profile.get("window_s") or config.LIVE_DEVIATION_WINDOW_S),
        "features": current["features"],
        "profile_version": profile.get("version"),
        "reason": reason,
    }
