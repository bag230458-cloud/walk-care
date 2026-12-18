"""MAD/CUSUM activity-decline rules (pure functions, no DB access)."""
from __future__ import annotations

from datetime import date, datetime
from statistics import median
from typing import Any, Iterable

from app.analysis import config


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _as_number(value: Any) -> float | int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize_days(days: Iterable[Any]) -> list[tuple[date, float]]:
    out: list[tuple[date, float]] = []
    for item in days or []:
        if isinstance(item, dict):
            day = _as_date(item.get("date"))
            steps = _as_number(item.get("steps"))
        elif isinstance(item, (tuple, list)) and len(item) >= 2:
            day = _as_date(item[0])
            steps = _as_number(item[1])
        else:
            continue
        if day is None or steps is None:
            continue
        out.append((day, float(steps)))
    out.sort(key=lambda pair: pair[0])
    return out


def _median_mad(days: list[tuple[date, float]]) -> tuple[float | None, float | None, int]:
    if not days:
        return None, None, 0
    values = [steps for _, steps in days]
    med = float(median(values))
    raw_mad = float(median([abs(v - med) for v in values]))
    floor = abs(med) * config.MAD_FLOOR_RATIO if med != 0 else 0.0
    mad = max(raw_mad, floor)
    if mad <= 0:
        mad = 1.0
    return med, mad, len(values)


def _z(steps: float, med: float, mad: float) -> float:
    if mad <= 0:
        return 0.0
    return 0.6745 * (steps - med) / mad


def _result(
    trend: str,
    *,
    change_date: date | None,
    baseline: float | None,
    mad: float | None,
    n_valid: int,
    cusum: float | None,
) -> dict[str, Any]:
    return {
        "trend": trend,
        "change_date": change_date,
        "baseline": baseline,
        "mad": mad,
        "n_valid": int(n_valid),
        "cusum": cusum,
    }


def _gradual(material: list[tuple[date, float]]) -> dict[str, Any]:
    recent = material[-config.GRADUAL_RECENT_DAYS:]
    prior = material[:-config.GRADUAL_RECENT_DAYS][-config.BASELINE_MAX_DAYS:]
    if len(prior) < config.GRADUAL_MIN_PRIOR_DAYS:
        med, mad, n = _median_mad(material[-config.BASELINE_MAX_DAYS:])
        return _result("stable", change_date=None, baseline=med, mad=mad, n_valid=n, cusum=0.0)
    med, mad, n_prior = _median_mad(prior)
    assert med is not None and mad is not None
    sigma = mad / 0.6745
    cusum = 0.0
    positive_run = 0
    positive_start: date | None = None
    current_start: date | None = None
    for day, steps in recent:
        cusum = max(0.0, cusum + (med - steps) / sigma - config.GRADUAL_CUSUM_DRIFT)
        if cusum > 0:
            if current_start is None:
                current_start = day
            positive_run += 1
        else:
            positive_run = 0
            current_start = None
        positive_start = current_start
    recent_median = float(median([steps for _, steps in recent[-7:]])) if recent else None
    if (
        cusum > config.GRADUAL_CUSUM_LIMIT
        and positive_run >= config.GRADUAL_MIN_RUN
        and recent_median is not None
        and recent_median <= config.GRADUAL_RECENT_MEDIAN_RATIO * med
    ):
        return _result(
            "gradual_decline", change_date=positive_start, baseline=med, mad=mad,
            n_valid=n_prior, cusum=round(cusum, 6),
        )
    latest_med, latest_mad, n_latest = _median_mad(material[-config.BASELINE_MAX_DAYS:])
    return _result("stable", change_date=None, baseline=latest_med, mad=latest_mad, n_valid=n_latest, cusum=0.0)


def judge(days: Iterable[Any]) -> dict[str, Any]:
    """Judge activity decline on date-sorted valid days.

    Returns {'trend','change_date','baseline','mad','n_valid','cusum'}.
    Implements the ordered MAD sudden-drop and CUSUM gradual-decline rules.
    """
    valid = normalize_days(days)
    if len(valid) < config.BASELINE_MIN_DAYS:
        return _result("forming", change_date=None, baseline=None, mad=None, n_valid=len(valid), cusum=0.0)

    material: list[tuple[date, float]] = list(valid[:config.BASELINE_MIN_DAYS])
    low_streak: list[tuple[date, float]] = []
    active_drop: dict[str, Any] | None = None

    for index in range(config.BASELINE_MIN_DAYS, len(valid)):
        day, steps = valid[index]
        recent_material = material[-config.BASELINE_MAX_DAYS:]
        med, mad, n_base = _median_mad(recent_material)
        assert med is not None and mad is not None
        z = _z(steps, med, mad)
        previous_three = [value for _, value in valid[max(0, index - 3):index][-3:]]
        first_low_ok = True
        if not low_streak and not active_drop:
            prev_med = float(median(previous_three)) if previous_three else None
            first_low_ok = prev_med is not None and steps <= config.SUDDEN_FIRST_DAY_RATIO * prev_med

        if active_drop is not None:
            if z <= config.SUDDEN_Z:
                active_drop["recovery"] = []
                continue
            active_drop["recovery"].append((day, steps))
            if len(active_drop["recovery"]) >= config.SUDDEN_RECOVERY_DAYS:
                material.extend(active_drop["recovery"])
                material = material[-config.BASELINE_MAX_DAYS * 4:]
                active_drop = None
                low_streak = []
            continue

        is_low = z <= config.SUDDEN_Z and (bool(low_streak) or first_low_ok)
        if is_low:
            low_streak.append((day, steps))
            if len(low_streak) >= 2:
                active_drop = {
                    "change_date": low_streak[0][0],
                    "low_days": list(low_streak),
                    "recovery": [],
                }
                low_streak = []
            continue

        if low_streak:
            # A single low day ends here and becomes baseline material.
            material.extend(low_streak)
            low_streak = []
        material.append((day, steps))
        material = material[-config.BASELINE_MAX_DAYS * 4:]

    if active_drop is not None:
        med, mad, n_base = _median_mad(material[-config.BASELINE_MAX_DAYS:])
        return _result(
            "sudden_drop", change_date=active_drop["change_date"], baseline=med, mad=mad,
            n_valid=n_base, cusum=0.0,
        )

    if low_streak:
        material.extend(low_streak)
    if active_drop is None:
        # Recompute active drop status only; if recovery completed above, material already updated.
        pass
    return _gradual(material)
