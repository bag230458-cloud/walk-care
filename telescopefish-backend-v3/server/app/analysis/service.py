"""B05 analysis service: gait profiles, live deviation, daily metrics, trends, care scores."""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from statistics import median, pstdev
from typing import Any
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from app.analysis import config, gait, trend
from app.core.access import check_elder
from app.core.errors import ApiError
from app.core.time import KST, iso, now_kst

logger = logging.getLogger(__name__)

STABILITY_METRIC_NAMES = ("stride_cv_pct", "stance_diff_pct", "heel_to_ball_ms")


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> int | None:
    number = _num(value)
    return int(round(number)) if number is not None else None


def _median(values: list[float]) -> float | None:
    return float(median(values)) if values else None


def _mad(values: list[float]) -> float | None:
    if not values:
        return None
    med = float(median(values))
    return float(median([abs(v - med) for v in values]))


def _base_mad(values: list[float]) -> tuple[float | None, float | None]:
    med = _median(values)
    raw = _mad(values)
    if med is None or raw is None:
        return None, None
    floor = abs(med) * config.MAD_FLOOR_RATIO if med != 0 else 0.0
    mad = max(raw, floor)
    if mad <= 0:
        mad = 1.0
    return med, mad


def _day_bounds_kst(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=KST)
    return start, start + timedelta(days=1)


def _dt_kst(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=KST)
    return value.astimezone(KST)


def _ms_from_dt(value: datetime) -> int:
    return int(value.timestamp() * 1000)


def profile_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": row["version"],
        "window_s": row["window_s"],
        "sides": row["sides"],
        "stand": row["stand"],
        "features": row["features"],
        "n_windows": row["n_windows"],
        "recorded_at": iso(row["recorded_at"]) if row.get("recorded_at") else None,
    }


def _profile_row(conn: Any, elder_id: int, window_s: int) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT * FROM gait_profiles WHERE elder_id = %s AND window_s = %s "
        "ORDER BY recorded_at DESC, created_at DESC, version DESC LIMIT 1",
        (elder_id, window_s),
    ).fetchone()


def save_profile(conn: Any, user: dict[str, Any], elder_id: int, payload: dict[str, Any]) -> dict[str, Any]:
    check_elder(conn, user, elder_id, log=False)
    if not isinstance(payload, dict):
        raise ApiError("VALIDATION", "프로필 형식이 올바르지 않습니다", {"field": "body"})
    version = payload.get("version")
    window_s = payload.get("window_s")
    sides = payload.get("sides")
    stand = payload.get("stand", {})
    features = payload.get("features")
    n_windows = payload.get("n_windows")
    recorded_raw = payload.get("recorded_at")
    if not isinstance(version, str) or not version.strip() or len(version) > 128:
        raise ApiError("VALIDATION", "version 값이 올바르지 않습니다", {"field": "version"})
    if not isinstance(window_s, int) or isinstance(window_s, bool) or window_s <= 0:
        raise ApiError("VALIDATION", "window_s 값이 올바르지 않습니다", {"field": "window_s"})
    if sides is None:
        raise ApiError("VALIDATION", "sides 값이 필요합니다", {"field": "sides"})
    if not isinstance(sides, (list, dict)):
        raise ApiError("VALIDATION", "sides 형식이 올바르지 않습니다", {"field": "sides"})
    if stand is None:
        stand = {}
    if not isinstance(stand, dict):
        raise ApiError("VALIDATION", "stand 형식이 올바르지 않습니다", {"field": "stand"})
    if not isinstance(features, dict) or not features:
        raise ApiError("VALIDATION", "features 형식이 올바르지 않습니다", {"field": "features"})
    for key, item in features.items():
        if not isinstance(key, str) or not isinstance(item, dict):
            raise ApiError("VALIDATION", "features 형식이 올바르지 않습니다", {"field": "features"})
        for field_name in ("median", "mad", "floor"):
            value = item.get(field_name)
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ApiError("VALIDATION", "features 형식이 올바르지 않습니다", {"field": "features"})
            if field_name in ("mad", "floor") and value < 0:
                raise ApiError("VALIDATION", "features 형식이 올바르지 않습니다", {"field": "features"})
    if not isinstance(n_windows, int) or isinstance(n_windows, bool) or n_windows <= 0:
        raise ApiError("VALIDATION", "n_windows 값이 올바르지 않습니다", {"field": "n_windows"})
    recorded_at: datetime
    if recorded_raw is None:
        recorded_at = now_kst()
    elif isinstance(recorded_raw, str):
        try:
            recorded_at = datetime.fromisoformat(recorded_raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ApiError("VALIDATION", "recorded_at 형식이 올바르지 않습니다", {"field": "recorded_at"}) from exc
        if recorded_at.tzinfo is None:
            recorded_at = recorded_at.replace(tzinfo=timezone.utc)
    else:
        raise ApiError("VALIDATION", "recorded_at 형식이 올바르지 않습니다", {"field": "recorded_at"})
    row = conn.execute(
        """
        INSERT INTO gait_profiles(elder_id, version, window_s, sides, stand, features, n_windows, recorded_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (elder_id, version, window_s) DO NOTHING
        RETURNING *
        """,
        (
            elder_id, version.strip(), window_s, Jsonb(sides), Jsonb(stand),
            Jsonb(features), n_windows, recorded_at,
        ),
    ).fetchone()
    if row is None:
        raise ApiError("CONFLICT", "같은 버전의 보행 프로필이 이미 있습니다")
    return profile_public(row)


def get_profile(conn: Any, user: dict[str, Any], elder_id: int, window_s: int) -> dict[str, Any]:
    check_elder(conn, user, elder_id, log=False)
    row = _profile_row(conn, elder_id, window_s)
    if row is None:
        raise ApiError("NOT_FOUND", "저장된 보행 프로필이 없습니다")
    return profile_public(row)


def _profile_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": row["version"],
        "window_s": row["window_s"],
        "features": row["features"] if isinstance(row["features"], dict) else {},
        "sides": row["sides"],
    }


def train_profile(
    conn: Any,
    elder_id: int,
    *,
    source: str = "slipper",
    window_s: int = 10,
    version: str,
    start: datetime | None = None,
    end: datetime | None = None,
) -> dict[str, Any]:
    """Build a profile from persisted step_cycles (no DB write)."""
    if source not in ("slipper", "replay"):
        raise ValueError("프로필 학습은 slipper/replay 만 지원합니다")
    if window_s not in config.PROFILE_WINDOW_SECONDS:
        raise ValueError("지원하지 않는 window_s")
    params: list[Any] = [elder_id, source]
    query = (
        "SELECT side, heel_at, stance_ms, stride_ms, heel_to_ball_ms "
        "FROM step_cycles WHERE elder_id = %s AND source = %s"
    )
    if start is not None:
        query += " AND heel_at >= %s"
        params.append(start)
    if end is not None:
        query += " AND heel_at < %s"
        params.append(end)
    query += " ORDER BY heel_at"
    rows = conn.execute(query, tuple(params)).fetchall()
    if not rows:
        raise ValueError("학습할 걸음 기록이 없습니다")
    first_ms = _ms_from_dt(_dt_kst(rows[0]["heel_at"]))
    last_ms = _ms_from_dt(_dt_kst(rows[-1]["heel_at"]))
    start_ms = _ms_from_dt(start.astimezone(timezone.utc)) if start is not None else first_ms
    end_ms = _ms_from_dt(end.astimezone(timezone.utc)) if end is not None else last_ms + 1
    window_ms = window_s * 1000
    step_ms = max(1000, window_ms // 2)
    windows: list[dict[str, float | None]] = []
    cursor = start_ms
    while cursor + window_ms <= max(end_ms, start_ms + window_ms):
        feature = gait.extract_features(rows, window_s, start_ms=cursor, end_ms=cursor + window_ms)
        if any(value is not None for value in feature.values()):
            windows.append(feature)
        cursor += step_ms
    return gait.fit(windows, window_s=window_s, version=version, stand={})


def check_posture(conn: Any, elder_id: int, source: str) -> dict[str, Any] | None:
    """Run the unvalidated fall-suspicion sequence and record alerts/state.

    Kept under the legacy name for the ingest signal pipeline. Returns an event
    descriptor only when a new fall-suspicion event is created; otherwise None.
    This is a screening rule, not a fall or medical diagnosis.
    """
    from app.falls import service as falls_service

    return falls_service.posture_signal(conn, elder_id, source)


def main_source(conn: Any, elder_id: int) -> str | None:
    cutoff = now_kst() - timedelta(hours=24)
    row = conn.execute(
        "SELECT source FROM step_cycles WHERE elder_id = %s AND heel_at >= %s ORDER BY heel_at DESC LIMIT 1",
        (elder_id, cutoff),
    ).fetchone()
    if row is not None:
        return row["source"]
    row = conn.execute(
        "SELECT source FROM daily_metrics WHERE elder_id = %s ORDER BY date DESC LIMIT 1",
        (elder_id,),
    ).fetchone()
    if row is not None:
        return row["source"]
    device = conn.execute("SELECT 1 FROM devices WHERE elder_id = %s LIMIT 1", (elder_id,)).fetchone()
    return "slipper" if device is not None else None


def live_deviation(conn: Any, elder_id: int, source: str) -> dict[str, Any] | None:
    """Return live deviation from latest 10s profile; None until a verified profile exists."""
    if source not in ("slipper", "replay"):
        return None
    row = _profile_row(conn, elder_id, config.LIVE_DEVIATION_WINDOW_S)
    if row is None:
        return None
    profile = _profile_dict(row)
    now = now_kst()
    end = now
    current_start = end - timedelta(seconds=config.LIVE_DEVIATION_WINDOW_S)
    previous_end = current_start
    previous_start = previous_end - timedelta(seconds=config.LIVE_DEVIATION_WINDOW_S)
    rows = conn.execute(
        "SELECT side, heel_at, stance_ms, stride_ms, heel_to_ball_ms FROM step_cycles "
        "WHERE elder_id = %s AND source = %s AND heel_at >= %s AND heel_at <= %s ORDER BY heel_at",
        (elder_id, source, previous_start, end),
    ).fetchall()
    current_features = gait.extract_features(
        rows, profile["window_s"],
        start_ms=_ms_from_dt(current_start), end_ms=_ms_from_dt(end) + 1,
    )
    previous_features = gait.extract_features(
        rows, profile["window_s"],
        start_ms=_ms_from_dt(previous_start), end_ms=_ms_from_dt(previous_end) + 1,
    )
    return gait.judge_deviation(profile, current_features, previous_features, has_signal=bool(rows))


def _minute_metrics(
    minute_rows: list[dict[str, Any]],
    *,
    night: bool = False,
) -> dict[str, Any]:
    grouped: dict[datetime, dict[str, Any]] = {}
    for row in minute_rows:
        minute = row["minute"]
        if not isinstance(minute, datetime):
            continue
        entry = grouped.setdefault(minute, {"worn": [], "steps": [], "still": []})
        entry["worn"].append(row.get("worn"))
        entry["steps"].append(row.get("steps"))
        entry["still"].append(row.get("still_s"))
    wear_true = 0
    partial_wear = False
    active_min = 0
    steps_sum = 0.0
    any_steps = False
    partial_data = False
    for entry in grouped.values():
        worn_values = entry["worn"]
        if any(w is True for w in worn_values):
            wear_true += 1
        if any(w is None for w in worn_values):
            partial_wear = True
        steps_values = [s for s in entry["steps"] if s is not None]
        if steps_values:
            any_steps = True
            steps_sum += sum(float(s) for s in steps_values)
            if any(s >= 1 for s in steps_values):
                active_min += 1
        if any(s is None for s in entry["steps"]):
            partial_data = True
    qualifying_minutes: list[datetime] = []
    for minute, entry in grouped.items():
        if any(w is True for w in entry["worn"]) and any(s == 0 for s in entry["steps"]) and any(
            isinstance(s, (int, float)) and s >= config.STILL_MIN_S for s in entry["still"]
        ):
            qualifying_minutes.append(minute)
    qualifying_minutes.sort()
    longest = 0
    run = 0
    previous_minute: datetime | None = None
    for minute in qualifying_minutes:
        if previous_minute is not None and (minute - previous_minute).total_seconds() == 60:
            run += 1
        else:
            run = 1
        longest = max(longest, run)
        previous_minute = minute
    if night:
        return {"longest_still_min": longest}
    return {
        "grouped": grouped,
        "has_rows": bool(grouped),
        "wear_min": wear_true,
        "partial_wear": partial_wear,
        "active_min": active_min,
        "steps_sum": steps_sum if any_steps else None,
        "partial_data": partial_data,
        "still_max_min": longest,
    }


def _step_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    stance: dict[str, list[float]] = {"L": [], "R": []}
    stride: dict[str, list[float]] = {"L": [], "R": []}
    transfer: list[float] = []
    peak_heels: list[float] = []
    peak_balls: list[float] = []
    peaks_by_side: dict[str, list[float]] = {"L": [], "R": []}
    for row in rows:
        side = row.get("side")
        if row.get("stance_ms") is not None and side in stance:
            stance[side].append(float(row["stance_ms"]))
        if row.get("stride_ms") is not None and side in stride:
            stride[side].append(float(row["stride_ms"]))
        if row.get("heel_to_ball_ms") is not None:
            transfer.append(float(row["heel_to_ball_ms"]))
        if row.get("peak_heel") is not None:
            peak_heels.append(float(row["peak_heel"]))
        if row.get("peak_ball") is not None:
            peak_balls.append(float(row["peak_ball"]))
        if side in peaks_by_side and row.get("peak_heel") is not None and row.get("peak_ball") is not None:
            peaks_by_side[side].append(float(row["peak_heel"]) + float(row["peak_ball"]))
    missing: dict[str, str] = {}
    left_stance = _median(stance["L"])
    right_stance = _median(stance["R"])
    stance_diff = None
    if left_stance is not None and right_stance is not None and (left_stance + right_stance) > 0:
        stance_diff = abs(left_stance - right_stance) / ((left_stance + right_stance) / 2.0) * 100.0
    elif rows:
        missing["stance_diff_pct"] = "one_side"
    else:
        missing["stance_diff_pct"] = "no_data"
    left_stride = _median(stride["L"])
    right_stride = _median(stride["R"])
    stride_diff = None
    if left_stride is not None and right_stride is not None and (left_stride + right_stride) > 0:
        stride_diff = abs(left_stride - right_stride) / ((left_stride + right_stride) / 2.0) * 100.0
    elif rows:
        missing["stride_diff_pct"] = "one_side"
    else:
        missing["stride_diff_pct"] = "no_data"
    cv_values: list[float] = []
    for side in ("L", "R"):
        values = stride[side]
        if values:
            mean = sum(values) / len(values)
            if mean > 0:
                cv_values.append(pstdev(values) / mean * 100.0)
    stride_cv = sum(cv_values) / len(cv_values) if cv_values else None
    if stride_cv is None:
        missing["stride_cv_pct"] = "no_data"
    heel_to_ball = _median(transfer)
    if heel_to_ball is None:
        missing["heel_to_ball_ms"] = "no_data"
    total_peaks = len(peak_heels) + len(peak_balls)
    load_ratio = None
    all_peaks = peak_heels + peak_balls
    if all_peaks:
        saturated = sum(1 for value in all_peaks if value > 4000)
        if saturated / len(all_peaks) >= 0.05:
            missing["load_ratio_lr"] = "saturated"
        else:
            left_mean = _median(peaks_by_side["L"])
            right_mean = _median(peaks_by_side["R"])
            if left_mean is not None and right_mean is not None and (left_mean + right_mean) > 0:
                load_ratio = left_mean / (left_mean + right_mean)
            else:
                missing["load_ratio_lr"] = "one_side"
    else:
        missing["load_ratio_lr"] = "no_data"
    return {
        "stance_diff_pct": stance_diff,
        "stride_diff_pct": stride_diff,
        "stride_cv_pct": stride_cv,
        "heel_to_ball_ms": heel_to_ball,
        "load_ratio_lr": load_ratio,
        "missing": missing,
        "steps": rows,
    }


def _gait_daily(rows: list[dict[str, Any]], profile_row: dict[str, Any] | None) -> tuple[bool | None, int | None, int | None]:
    if profile_row is None:
        return None, None, None
    profile = _profile_dict(profile_row)
    heel_times = [_dt_kst(row["heel_at"]) for row in rows if row.get("heel_at") is not None]
    if not heel_times:
        return None, None, None
    start_ms = _ms_from_dt(min(heel_times))
    end_ms = _ms_from_dt(max(heel_times)) + 1
    window_s = int(profile_row["window_s"])
    window_ms = window_s * 1000
    step_ms = max(1000, window_ms // 2)
    valid = 0
    out = 0
    cursor = start_ms
    while cursor + window_ms <= max(end_ms, start_ms + window_ms):
        features = gait.extract_features(rows, window_s, start_ms=cursor, end_ms=cursor + window_ms)
        evaluated = gait.evaluate_window(profile, features)
        if evaluated["computed_groups"] >= config.DEVIATION_MIN_GROUPS:
            valid += 1
            if evaluated["out_groups"] >= config.DEVIATION_REQUIRED_OUT_GROUPS:
                out += 1
        cursor += step_ms
    if valid < 2:
        return None, None, None
    return bool(out >= 2), int(min(out, valid)), int(valid)


def _upsert_daily(conn: Any, elder_id: int, target_date: date, source: str, values: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO daily_metrics(
            elder_id, date, source, valid, steps, active_min, still_max_min, night_still_min,
            stance_diff_pct, stride_diff_pct, stride_cv_pct, heel_to_ball_ms,
            load_ratio_lr, gait_changed, gait_out, gait_valid, wear_min, missing_reason
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (elder_id, date, source) DO UPDATE SET
            valid = EXCLUDED.valid, steps = EXCLUDED.steps, active_min = EXCLUDED.active_min,
            still_max_min = EXCLUDED.still_max_min, night_still_min = EXCLUDED.night_still_min,
            stance_diff_pct = EXCLUDED.stance_diff_pct, stride_diff_pct = EXCLUDED.stride_diff_pct,
            stride_cv_pct = EXCLUDED.stride_cv_pct, heel_to_ball_ms = EXCLUDED.heel_to_ball_ms,
            load_ratio_lr = EXCLUDED.load_ratio_lr, gait_changed = EXCLUDED.gait_changed,
            gait_out = EXCLUDED.gait_out, gait_valid = EXCLUDED.gait_valid,
            wear_min = EXCLUDED.wear_min, missing_reason = EXCLUDED.missing_reason
        """,
        (
            elder_id, target_date, source, values["valid"], values["steps"], values["active_min"],
            values["still_max_min"], values["night_still_min"], values["stance_diff_pct"],
            values["stride_diff_pct"], values["stride_cv_pct"], values["heel_to_ball_ms"],
            values["load_ratio_lr"], values["gait_changed"], values["gait_out"], values["gait_valid"],
            values["wear_min"], Jsonb(values["missing_reason"]),
        ),
    )


def _compute_daily(conn: Any, elder_id: int, target_date: date, source: str) -> dict[str, Any]:
    start, end = _day_bounds_kst(target_date)
    minute_rows = conn.execute(
        "SELECT minute, side, steps, still_s, worn FROM minute_stats "
        "WHERE elder_id = %s AND source = %s AND minute >= %s AND minute < %s",
        (elder_id, source, start, end),
    ).fetchall()
    if not minute_rows:
        return {
            "valid": False, "steps": None, "active_min": None, "still_max_min": None,
            "night_still_min": None, "stance_diff_pct": None, "stride_diff_pct": None,
            "stride_cv_pct": None, "heel_to_ball_ms": None, "load_ratio_lr": None,
            "gait_changed": None, "gait_out": None, "gait_valid": None, "wear_min": None,
            "missing_reason": {"all": "no_data"},
        }
    basic = _minute_metrics(minute_rows)
    sides_present = {row["side"] for row in minute_rows}
    missing: dict[str, Any] = {}
    steps = basic["steps_sum"]
    if "L" not in sides_present or "R" not in sides_present:
        missing["steps"] = "one_side"
    if basic["partial_data"]:
        missing["steps"] = "partial_data"
        if steps is None:
            missing["steps"] = "partial_data"
    if steps is None:
        missing.setdefault("steps", "partial_data")
    wear_min: int | None
    if all(row.get("worn") is None for row in minute_rows):
        wear_min = None
        missing["wear_min"] = "partial_wear"
    else:
        wear_min = basic["wear_min"]
        if basic["partial_wear"]:
            missing["wear_min"] = "partial_wear"
        if wear_min < config.VALID_WEAR_MIN:
            missing["wear_min"] = "insufficient_wear"
    night_start = datetime.combine(target_date - timedelta(days=1), time(22, 0), tzinfo=KST)
    night_end = datetime.combine(target_date, time(6, 0), tzinfo=KST)
    night_rows = conn.execute(
        "SELECT minute, side, steps, still_s, worn FROM minute_stats "
        "WHERE elder_id = %s AND source = %s AND minute >= %s AND minute < %s",
        (elder_id, source, night_start, night_end),
    ).fetchall()
    night = _minute_metrics(night_rows, night=True) if night_rows else {"longest_still_min": 0}
    step_rows = conn.execute(
        "SELECT side, heel_at, stance_ms, stride_ms, heel_to_ball_ms, peak_heel, peak_ball "
        "FROM step_cycles WHERE elder_id = %s AND source = %s AND heel_at >= %s AND heel_at < %s",
        (elder_id, source, start, end),
    ).fetchall()
    step_metrics = _step_metrics(step_rows)
    if len(sides_present) < 2:
        for one_side_key in ("stance_diff_pct", "stride_diff_pct"):
            if step_metrics["missing"].get(one_side_key) in (None, "no_data"):
                step_metrics["missing"][one_side_key] = "one_side"
    missing.update(step_metrics["missing"])
    profile_row = _profile_row(conn, elder_id, 30)
    gait_changed, gait_out, gait_valid = _gait_daily(step_rows, profile_row)
    valid = bool(
        wear_min is not None
        and wear_min >= config.VALID_WEAR_MIN
        and "partial_wear" not in missing.values()
        and "partial_data" not in missing.values()
        and steps is not None
    )
    return {
        "valid": valid,
        "steps": _int_or_none(steps),
        "active_min": int(basic["active_min"]),
        "still_max_min": int(basic["still_max_min"]),
        "night_still_min": int(night["longest_still_min"]),
        "stance_diff_pct": step_metrics["stance_diff_pct"],
        "stride_diff_pct": step_metrics["stride_diff_pct"],
        "stride_cv_pct": step_metrics["stride_cv_pct"],
        "heel_to_ball_ms": _int_or_none(step_metrics["heel_to_ball_ms"]),
        "load_ratio_lr": step_metrics["load_ratio_lr"],
        "gait_changed": gait_changed,
        "gait_out": gait_out,
        "gait_valid": gait_valid,
        "wear_min": wear_min,
        "missing_reason": missing,
    }


def _trend_days(conn: Any, elder_id: int, source: str, target_date: date) -> list[dict[str, Any]]:
    today = now_kst().date()
    limit = target_date if source == "virtual" else min(target_date, today - timedelta(days=1))
    rows = conn.execute(
        "SELECT * FROM daily_metrics WHERE elder_id = %s AND source = %s AND valid = true AND date <= %s "
        "ORDER BY date",
        (elder_id, source, limit),
    ).fetchall()
    return [dict(row) for row in rows]


def _upsert_baseline(
    conn: Any, elder_id: int, source: str, metric: str, as_of: date,
    median_value: float | None, mad_value: float | None, n_valid: int, status: str, cusum: float | None,
) -> None:
    conn.execute(
        """
        INSERT INTO baselines(elder_id, source, metric, as_of, median, mad, n_valid_days, status, cusum)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (elder_id, source, metric, as_of) DO UPDATE SET
            median = EXCLUDED.median, mad = EXCLUDED.mad, n_valid_days = EXCLUDED.n_valid_days,
            status = EXCLUDED.status, cusum = EXCLUDED.cusum
        """,
        (elder_id, source, metric, as_of, median_value, mad_value, int(n_valid), status, cusum),
    )


def _level_for(score: int | None) -> str | None:
    if score is None:
        return None
    if score >= config.LEVEL_HIGH_MIN:
        return "high"
    if score >= config.LEVEL_WATCH_MIN:
        return "watch"
    return "low"


def _component(
    key: str, weight: int, *, min_points: int, max_points: int, evidence: str, confirmed: bool,
) -> dict[str, Any]:
    min_pts = max(0, min(weight, int(min_points)))
    max_pts = max(min_pts, min(weight, int(max_points)))
    is_confirmed = bool(confirmed and min_pts == max_pts)
    return {
        "key": key,
        "weight": weight,
        "points": int(min_pts) if is_confirmed else None,
        "min_points": int(min_pts),
        "max_points": int(max_pts),
        "confirmed": is_confirmed,
        "evidence": evidence,
    }


def service_areas(name: str | None, service_id: str | None = None) -> set[str]:
    """Map an existing welfare service to the four welfare-gap domains (deduplicated)."""
    areas: set[str] = set()
    if service_id and service_id in config.SERVICE_AREA_MAP:
        areas.update(config.SERVICE_AREA_MAP[service_id])
    text = name or ""
    for area, keywords in config.AREA_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            areas.add(area)
    return areas


def _score_context(conn: Any, elder_id: int) -> dict[str, Any]:
    """Confirmed needs/usage from open case facts, elder reports and service links."""
    context: dict[str, Any] = {
        "meal_difficulty": "unknown",
        "outing_difficulty": "unknown",
        "loneliness": "unknown",
        "need_type": None,
        "using_services": [],
        "unknown_services": [],
    }
    case = conn.execute(
        "SELECT facts, need_type FROM cases WHERE elder_id = %s AND status <> 'closed' "
        "ORDER BY opened_at DESC, id DESC LIMIT 1",
        (elder_id,),
    ).fetchone()
    if case is not None:
        context["need_type"] = case.get("need_type")
        facts = case.get("facts") if isinstance(case.get("facts"), dict) else {}
        for key in ("meal_difficulty", "outing_difficulty", "loneliness"):
            value = facts.get(key)
            if value in ("yes", "no", "unknown"):
                context[key] = value
    reports = conn.execute(
        "SELECT DISTINCT ON (kind) kind, created_at FROM elder_reports "
        "WHERE elder_id = %s AND created_at >= now() - interval '28 days' "
        "ORDER BY kind, created_at DESC, id DESC",
        (elder_id,),
    ).fetchall()
    kinds = {row["kind"] for row in reports}
    if "no_meal" in kinds:
        context["meal_difficulty"] = "yes"
    if "lonely" in kinds:
        context["loneliness"] = "yes"
    links = conn.execute(
        "SELECT sl.source, sl.service_id, sl.place_id, sl.status, sl.requested_at, "
        "       ws.name AS service_name, p.name AS place_name "
        "FROM service_links sl JOIN cases c ON c.id = sl.case_id "
        "LEFT JOIN welfare_services ws ON ws.service_id = sl.service_id "
        "LEFT JOIN places p ON p.id = sl.place_id "
        "WHERE c.elder_id = %s AND (sl.status IN ('applied', 'linked') OR sl.requested_at IS NOT NULL)",
        (elder_id,),
    ).fetchall()
    for row in links:
        entry = {"name": row.get("service_name") or row.get("place_name") or "", "service_id": row.get("service_id"), "status": "using"}
        if entry["name"]:
            context["using_services"].append(entry)
    return context


def _direction_for_gap(trend_name: str, days: list[dict[str, Any]], context: dict[str, Any]) -> str | None:
    need_type = context.get("need_type")
    if need_type in ("mobility", "outing", "unstable", "steady"):
        return need_type
    if trend_name not in ("sudden_drop", "gradual_decline") and not any(
        str(d.get("gait_changed")).lower() == "true" for d in days[-7:]
    ):
        latest_gait = next((d.get("gait_changed") for d in reversed(days) if d.get("gait_changed") is not None), None)
        return "unstable" if latest_gait else None
    latest_gait = next((d.get("gait_changed") for d in reversed(days) if d.get("gait_changed") is not None), None)
    if latest_gait is True:
        return "mobility"
    if latest_gait is False:
        return "outing"
    return None


def _needed_gap_areas(direction: str | None, context: dict[str, Any]) -> set[str]:
    areas: set[str] = set()
    if direction == "outing":
        areas.update(("daily_living_mobility", "social_participation"))
    elif direction == "mobility":
        areas.update(("daily_living_mobility", "safety_check"))
    elif direction == "unstable":
        areas.add("safety_check")
    elif direction is None:
        areas.update(("daily_living_mobility", "safety_check", "social_participation"))
    if context.get("meal_difficulty") == "yes":
        areas.add("meal_support")
    if context.get("outing_difficulty") == "yes":
        areas.update(("daily_living_mobility", "social_participation"))
    if context.get("loneliness") == "yes":
        areas.add("social_participation")
    return areas


def _welfare_gap(trend_name: str, days: list[dict[str, Any]], elder: dict[str, Any]) -> tuple[int, int, str, list[str]]:
    context = elder.get("_score_context") if isinstance(elder.get("_score_context"), dict) else {}
    context = {
        "meal_difficulty": context.get("meal_difficulty", "unknown"),
        "outing_difficulty": context.get("outing_difficulty", "unknown"),
        "loneliness": context.get("loneliness", "unknown"),
        "need_type": context.get("need_type"),
        "using_services": list(context.get("using_services") or []),
    }
    direction = _direction_for_gap(trend_name, days, context)
    needed = _needed_gap_areas(direction, context)
    labels = [config.WELFARE_GAP_AREA_LABELS[a] for a in config.WELFARE_GAP_AREAS if a in needed]
    if not needed:
        return 0, 0, "현재 확인된 필요 영역이 없어 복지 공백은 0점입니다(확인된 필요 없음).", labels
    virtual_history = elder.get("virtual_history") if isinstance(elder.get("virtual_history"), list) else None
    using = list(context.get("using_services") or [])
    unknown_entries: list[dict[str, Any]] = []
    if virtual_history is None:
        unknown_all = True
        if isinstance(elder.get("virtual_history"), list):
            pass
        unknown_entries = [{"name": "*"}]
    else:
        unknown_all = False
        for item in virtual_history:
            if not isinstance(item, dict):
                unknown_entries.append({"name": str(item or "")})
                continue
            status = item.get("status")
            if status == "using":
                using.append({"name": str(item.get("name") or ""), "service_id": item.get("service_id")})
            elif status not in ("ended", "no", "not_using"):
                unknown_entries.append({"name": str(item.get("name") or ""), "service_id": item.get("service_id")})
    covered_using: set[str] = set()
    for entry in using:
        covered_using |= service_areas(entry.get("name"), entry.get("service_id"))
    unknown_areas: set[str] = set()
    if "virtual_history" not in elder or elder.get("virtual_history") is None:
        unknown_areas |= needed
    else:
        for entry in unknown_entries:
            if entry.get("name") == "*":
                unknown_areas |= needed
            else:
                unknown_areas |= service_areas(entry.get("name"), entry.get("service_id"))
        # An existing service whose area cannot be mapped is treated as unknown coverage.
        for entry in unknown_entries:
            if entry.get("name") != "*" and not service_areas(entry.get("name"), entry.get("service_id")):
                unknown_areas |= needed
    n = len(needed)
    unmet = 0
    unknown_count = 0
    covered_count = 0
    for area in config.WELFARE_GAP_AREAS:
        if area not in needed:
            continue
        if area in covered_using:
            covered_count += 1
        elif area in unknown_areas:
            unknown_count += 1
        else:
            unmet += 1
    min_pts = int(round(config.WELFARE_GAP_MAX_PTS * unmet / n))
    max_pts = int(round(config.WELFARE_GAP_MAX_PTS * (unmet + unknown_count) / n))
    if unknown_count == 0:
        evidence = (
            f"필요 영역 {n}개 중 충족 {covered_count}개·미충족 {unmet}개({', '.join(labels)})로 "
            f"복지 공백 {min_pts}점입니다. 같은 영역의 여러 서비스는 한 번만 계산합니다."
        )
        return min_pts, min_pts, evidence, labels
    evidence = (
        f"필요 영역 {n}개 중 미충족 {unmet}개, 지원 여부 미확인 {unknown_count}개"
        f"({', '.join(labels)})로 복지 공백을 {min_pts}~{max_pts}점 범위로 표시합니다."
    )
    return min_pts, max_pts, evidence, labels


def _score_values(
    trend_result: dict[str, Any],
    days: list[dict[str, Any]],
    elder: dict[str, Any],
    alerts: list[dict[str, Any]],
    *,
    environment_unknown: bool = False,
) -> dict[str, Any]:
    trend_name = trend_result["trend"]
    change_date = trend_result["change_date"]
    if trend_name == "forming":
        return {
            "score": None, "level": None, "trend": trend_name, "change_date": None,
            "components": [], "missing": ["stride_length"], "activity_pts": None,
            "stability_pts": None, "gap_pts": None, "env_pts": None,
            "score_range": None, "score_confirmed": False, "level_range": None,
        }
    compare_days: list[dict[str, Any]]
    base_days: list[dict[str, Any]]
    if trend_name == "sudden_drop" and change_date is not None:
        compare_days = [d for d in days if d["date"] >= change_date]
        base_days = [d for d in days if d["date"] < change_date][-config.BASELINE_MAX_DAYS:]
    else:
        compare_days = days[-7:]
        base_days = days[:-7] if len(days) > 7 else days
        base_days = base_days[-config.BASELINE_MAX_DAYS:]
    missing: list[str] = []
    components: list[dict[str, Any]] = []

    baseline_steps = trend_result.get("baseline")
    compare_steps_values = [float(d["steps"]) for d in compare_days if d.get("steps") is not None]
    compare_steps = float(median(compare_steps_values)) if compare_steps_values else None
    if baseline_steps is not None and baseline_steps > 0 and compare_steps is not None:
        drop = max(0.0, (float(baseline_steps) - compare_steps) / float(baseline_steps))
        activity_pts = int(round(min(float(config.ACTIVITY_MAX_PTS), max(0.0, drop / config.ACTIVITY_FULL_DROP_RATIO * config.ACTIVITY_MAX_PTS))))
        if drop > 0:
            evidence = (
                f"최근 {len(compare_days)}일 걸음 수가 평소 {int(round(float(baseline_steps)))}걸음에서 "
                f"{int(round(compare_steps))}걸음으로 {round(drop * 100)}% 줄었습니다."
            )
        else:
            evidence = f"최근 {len(compare_days)}일 걸음 수가 평소 {int(round(float(baseline_steps)))}걸음과 비슷합니다."
        components.append(_component("activity", 40, min_points=activity_pts, max_points=activity_pts, evidence=evidence, confirmed=True))
    else:
        activity_pts = 0
        missing.append("activity")
        evidence = "평소 걸음 기준선을 계산할 수 없어 활동 변화를 확인하지 못했습니다."
        components.append(_component("activity", 40, min_points=0, max_points=40, evidence=evidence, confirmed=False))

    stability_pts_total = 0.0
    stability_used = 0
    stability_ratios: list[float] = []
    stability_missing_metrics: list[str] = []
    for metric in STABILITY_METRIC_NAMES:
        base_values = [float(d[metric]) for d in base_days if d.get(metric) is not None]
        compare_values = [float(d[metric]) for d in compare_days if d.get(metric) is not None]
        if not base_values or not compare_values:
            missing.append(metric)
            stability_missing_metrics.append(metric)
            continue
        base_median = float(median(base_values))
        compare_median = float(median(compare_values))
        if base_median > 0:
            ratio = max(0.0, (compare_median - base_median) / base_median)
        elif compare_median > 0:
            ratio = 1.0
        else:
            ratio = 0.0
        stability_ratios.append(ratio)
        stability_used += 1
        stability_pts_total += ratio / config.STABILITY_FULL_WORSEN_RATIO * (config.STABILITY_MAX_PTS / 3.0)
    if stability_used == 0:
        missing.append("stability")
        stability_min = 0
        stability_max = config.STABILITY_MAX_PTS
        stability_confirmed = False
        stability_evidence = "보행 안정성 지표를 계산할 수 없습니다."
    else:
        avg_pct = round((sum(stability_ratios) / len(stability_ratios)) * 100)
        stability_evidence = (
            f"보행 안정성 {stability_used}개 지표가 평소보다 평균 {avg_pct}% 커졌습니다."
            if any(r > 0 for r in stability_ratios)
            else f"보행 안정성 {stability_used}개 지표는 평소 범위와 비슷합니다."
        )
        stability_min = int(round(min(float(config.STABILITY_MAX_PTS), max(0.0, stability_pts_total))))
        missing_max = len(stability_missing_metrics) * (config.STABILITY_MAX_PTS / 3.0)
        stability_max = int(round(min(float(config.STABILITY_MAX_PTS), stability_pts_total + missing_max)))
        stability_confirmed = not stability_missing_metrics
    stability_pts = stability_min
    components.append(_component(
        "stability", 20, min_points=stability_min, max_points=stability_max,
        evidence=stability_evidence, confirmed=stability_confirmed,
    ))

    gap_min, gap_max, gap_evidence, gap_names = _welfare_gap(trend_name, days, elder)
    gap_points = (gap_min, gap_max)
    gap_confirmed = gap_min == gap_max
    if not gap_confirmed:
        missing.append("welfare_gap")
    gap_pts = gap_min if gap_confirmed else None
    components.append(_component(
        "welfare_gap", 30, min_points=gap_min, max_points=gap_max,
        evidence=gap_evidence, confirmed=gap_confirmed,
    ))

    if environment_unknown:
        env_pts = None
        env_min, env_max = config.ENVIRONMENT_UNKNOWN_RANGE
        env_evidence = "기상 특보 조회에 실패해 환경 위험을 확인하지 못했습니다(0~10점 범위)."
        missing.append("environment")
        components.append(_component(
            "environment", 10, min_points=env_min, max_points=env_max,
            evidence=env_evidence, confirmed=False,
        ))
    else:
        env_min = env_max = 0
        env_labels: list[str] = []
        for alert in alerts:
            level = str(alert.get("level") or "")
            points = config.ENVIRONMENT_WARNING_PTS if "경보" in level else (config.ENVIRONMENT_ADVISORY_PTS if "주의보" in level else 0)
            if points > (env_min or 0):
                env_min = env_max = points
            if points:
                env_labels.append(level)
        env_pts = 0 if env_min == env_max == 0 else env_max
        env_evidence = (
            f"한파·폭염 특보({', '.join(dict.fromkeys(env_labels))})가 발효 중입니다."
            if env_max > 0 else "발효 중인 한파·폭염 특보가 없습니다."
        )
        components.append(_component("environment", 10, min_points=env_min, max_points=env_max, evidence=env_evidence, confirmed=True))

    min_total = sum(int(c["min_points"]) for c in components)
    max_total = sum(int(c["max_points"]) for c in components)
    all_confirmed = all(bool(c["confirmed"]) for c in components) and min_total == max_total
    score = int(min_total) if all_confirmed else None
    level = _level_for(score) if all_confirmed else None
    level_range = {"min": _level_for(min_total), "max": _level_for(max_total)}
    missing = list(dict.fromkeys(missing + ["stride_length"]))
    return {
        "score": score, "level": level, "trend": trend_name, "change_date": change_date,
        "components": components, "missing": missing, "activity_pts": activity_pts,
        "stability_pts": stability_pts, "gap_pts": gap_pts, "env_pts": env_pts,
        "score_range": {"min": min_total, "max": max_total},
        "score_confirmed": bool(all_confirmed),
        "level_range": level_range,
    }


def _latest_score_row(conn: Any, elder_id: int, source: str) -> dict[str, Any] | None:
    return conn.execute(
        "SELECT * FROM care_scores WHERE elder_id = %s AND source = %s "
        "ORDER BY computed_at DESC, id DESC LIMIT 1",
        (elder_id, source),
    ).fetchone()


def _same_score(row: dict[str, Any], values: dict[str, Any]) -> bool:
    for key in ("score", "level", "trend"):
        if row.get(key) != values.get(key):
            return False
    if row.get("change_date") != values.get("change_date"):
        return False
    for key, value_key in (
        ("activity_pts", "activity_pts"), ("stability_pts", "stability_pts"),
        ("gap_pts", "gap_pts"), ("env_pts", "env_pts"),
    ):
        if _num(row.get(key)) != _num(values.get(value_key)):
            return False
    if (row.get("evidence") or []) != (values.get("components") or []):
        return False
    if (row.get("missing") or []) != (values.get("missing") or []):
        return False
    return row.get("weights_version") == config.WEIGHTS_VERSION


def _maybe_ensure_case(
    conn: Any, elder_id: int, source: str, score_id: int | None, values: dict[str, Any], target_date: date,
) -> None:
    from app.cases import service as cases_service
    from app.elders import service as elders_service

    trend_name = values.get("trend")
    if trend_name == "forming":
        return
    if source != "virtual":
        try:
            if elders_service.collection_status(conn, elder_id) != "ok":
                return
        except Exception:
            return
    calls: list[tuple[str, str, str]] = []
    if trend_name == "sudden_drop" and values.get("change_date") is not None:
        calls.append(("sudden_drop", f"sudden_drop:{source}:{values['change_date']}", "걸음이 이틀 연속 크게 줄었음"))
    elif trend_name == "gradual_decline" and values.get("change_date") is not None:
        first_of_month = values["change_date"].replace(day=1)
        calls.append(("gradual_decline", f"gradual_decline:{source}:{first_of_month}", "2주 동안 걸음이 조금씩 줄었음"))
    elif values.get("score") is not None and int(values["score"]) >= config.LEVEL_WATCH_MIN:
        calls.append(("threshold", f"threshold:{source}:{target_date}", "돌봄 필요도가 기준보다 높음"))
    for trigger, event_key, text in calls:
        try:
            cases_service.ensure_case(conn, elder_id, trigger, score_id, event_key=event_key, text=text)
        except NotImplementedError:
            return
        except Exception as exc:  # noqa: BLE001 - case module is owned by another session
            logger.warning("ensure_case skipped (%s): %s", type(exc).__name__, exc)
            return


def recompute(conn: Any, elder_id: int, target_date: date, source: str) -> None:
    """Compute daily_metrics -> baselines -> care_scores for one elder/date/source."""
    if isinstance(target_date, datetime):
        target_date = target_date.date()
    if source not in ("slipper", "replay", "virtual"):
        raise ValueError("unsupported source")
    if source != "virtual":
        daily = _compute_daily(conn, elder_id, target_date, source)
        _upsert_daily(conn, elder_id, target_date, source, daily)
    days = _trend_days(conn, elder_id, source, target_date)
    trend_result = trend.judge(days)
    status = "forming" if trend_result["trend"] == "forming" else "ready"
    _upsert_baseline(
        conn, elder_id, source, "steps", target_date,
        trend_result["baseline"], trend_result["mad"], trend_result["n_valid"], status, trend_result["cusum"],
    )
    base_days_idx = [d for d in days if trend_result["change_date"] is None or d["date"] < trend_result["change_date"]]
    if trend_result["trend"] != "sudden_drop":
        base_days_idx = days[-config.BASELINE_MAX_DAYS:]
    for metric in STABILITY_METRIC_NAMES:
        values = [float(d[metric]) for d in base_days_idx if d.get(metric) is not None]
        med, mad = _base_mad(values)
        _upsert_baseline(
            conn, elder_id, source, metric, target_date,
            med, mad, len(values), "ready" if len(values) >= config.BASELINE_MIN_DAYS else "forming", None,
        )
    elder = conn.execute("SELECT * FROM elders WHERE id = %s", (elder_id,)).fetchone()
    if elder is None:
        raise ApiError("NOT_FOUND", "대상자를 찾을 수 없습니다")
    now = now_kst()
    alerts = conn.execute(
        "SELECT kind, level, starts_at, ends_at FROM weather_alerts "
        "WHERE region_code = %s AND starts_at <= %s AND (ends_at IS NULL OR ends_at > %s)",
        (elder.get("region_code"), now, now),
    ).fetchall()
    weather_cache = conn.execute(
        "SELECT cache, fetched_at, error FROM cache_status WHERE source = 'weather'"
    ).fetchone()
    environment_unknown = (
        weather_cache is None
        or weather_cache.get("error") is not None
        or weather_cache.get("fetched_at") is None
    )
    elder_payload = dict(elder)
    elder_payload["_score_context"] = _score_context(conn, elder_id)
    values = _score_values(
        trend_result, days, elder_payload, [dict(a) for a in alerts],
        environment_unknown=environment_unknown,
    )
    latest = _latest_score_row(conn, elder_id, source)
    if latest is not None and _same_score(latest, values):
        score_id = int(latest["id"])
    else:
        inserted = conn.execute(
            """
            INSERT INTO care_scores(
                elder_id, source, computed_at, score, level, trend, change_date,
                activity_pts, stability_pts, gap_pts, env_pts, evidence, missing, weights_version
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
            """,
            (
                elder_id, source, now, values["score"], values["level"], values["trend"],
                values.get("change_date"), values["activity_pts"], values["stability_pts"],
                values["gap_pts"], values["env_pts"], Jsonb(values["components"]),
                Jsonb(values["missing"]), config.WEIGHTS_VERSION,
            ),
        ).fetchone()
        score_id = int(inserted["id"]) if inserted is not None else None
    _maybe_ensure_case(conn, elder_id, source, score_id, values, target_date)


def recompute_recent(conn: Any) -> int:
    """Job helper: recompute today for elders with recent minute/step ingestion."""
    cutoff = now_kst() - timedelta(minutes=10)
    rows = conn.execute(
        "SELECT DISTINCT elder_id, source FROM minute_stats WHERE updated_at >= %s AND source IN ('slipper','replay')",
        (cutoff,),
    ).fetchall()
    today = now_kst().date()
    count = 0
    for row in rows:
        recompute(conn, int(row["elder_id"]), today, row["source"])
        count += 1
    return count


def _serialize_daily_row(row: dict[str, Any] | None, day: date, source: str | None) -> dict[str, Any]:
    if row is None:
        return {
            "date": day.isoformat(), "source": source, "valid": False, "steps": None,
            "active_min": None, "still_max_min": None, "night_still_min": None,
            "stance_diff_pct": None, "stride_diff_pct": None, "stride_cv_pct": None,
            "heel_to_ball_ms": None, "load_ratio_lr": None, "stride_length": None,
            "gait_changed": None, "gait_out": None, "gait_valid": None, "wear_min": None,
            "missing_reason": {"all": "no_data", "stride_length": "unverified"},
        }
    missing = dict(row.get("missing_reason") or {})
    missing.setdefault("stride_length", "unverified")
    return {
        "date": row["date"].isoformat() if hasattr(row["date"], "isoformat") else str(row["date"]),
        "source": row["source"],
        "valid": bool(row["valid"]),
        "steps": row["steps"],
        "active_min": row["active_min"],
        "still_max_min": row["still_max_min"],
        "night_still_min": row["night_still_min"],
        "stance_diff_pct": _num(row["stance_diff_pct"]),
        "stride_diff_pct": _num(row["stride_diff_pct"]),
        "stride_cv_pct": _num(row["stride_cv_pct"]),
        "heel_to_ball_ms": row["heel_to_ball_ms"],
        "load_ratio_lr": _num(row["load_ratio_lr"]),
        "stride_length": None,
        "gait_changed": row["gait_changed"],
        "gait_out": row["gait_out"],
        "gait_valid": row["gait_valid"],
        "wear_min": row["wear_min"],
        "missing_reason": missing,
    }


def _selected_source(conn: Any, elder_id: int) -> str | None:
    from app.elders import service as elders_service

    return elders_service.selected_source(conn, elder_id)


def get_daily_metrics(
    conn: Any, user: dict[str, Any], elder_id: int, from_date: date | None = None, to_date: date | None = None,
) -> dict[str, Any]:
    check_elder(conn, user, elder_id, log=False)
    today = now_kst().date()
    end_day = to_date or today
    start_day = from_date or (end_day - timedelta(days=27))
    if start_day > end_day:
        raise ApiError("VALIDATION", "from은 to보다 늦을 수 없습니다", {"field": "from"})
    source = _selected_source(conn, elder_id)
    rows: list[dict[str, Any]] = []
    if source is not None:
        rows = conn.execute(
            "SELECT * FROM daily_metrics WHERE elder_id = %s AND source = %s AND date >= %s AND date <= %s ORDER BY date",
            (elder_id, source, start_day, end_day),
        ).fetchall()
    by_date = {row["date"]: row for row in rows}
    items: list[dict[str, Any]] = []
    cursor = start_day
    while cursor <= end_day:
        row = by_date.get(cursor)
        if cursor == today and row is None:
            cursor += timedelta(days=1)
            continue
        items.append(_serialize_daily_row(row, cursor, source))
        cursor += timedelta(days=1)
    baseline = {"steps": None, "status": "forming", "metrics": {key: None for key in STABILITY_METRIC_NAMES}}
    change_date = None
    if source is not None:
        base_rows = conn.execute(
            "SELECT * FROM baselines WHERE elder_id = %s AND source = %s AND as_of <= %s ORDER BY as_of DESC",
            (elder_id, source, end_day),
        ).fetchall()
        seen: set[str] = set()
        for row in base_rows:
            metric = row["metric"]
            if metric in seen:
                continue
            seen.add(metric)
            if metric == "steps":
                baseline["steps"] = _int_or_none(row["median"])
                baseline["status"] = row["status"]
            elif metric in STABILITY_METRIC_NAMES:
                baseline["metrics"][metric] = _int_or_none(row["median"]) if metric == "heel_to_ball_ms" else _num(row["median"])
        score_row = _latest_score_row(conn, elder_id, source)
        if score_row is not None and score_row.get("change_date") is not None:
            change_date = score_row["change_date"].isoformat()
    return {
        "items": items,
        "baseline": baseline,
        "change_date": change_date,
        "source": source,
        "data_reliability": {
            "valid_days_only_for_judgment": True,
            "today_partial": end_day == today,
            "notes": ["걸음 기반 지표는 실측 하드웨어·임상 정답으로 검증되지 않았습니다."],
        },
    }


def get_hourly_metrics(conn: Any, user: dict[str, Any], elder_id: int, target_date: date | None = None) -> dict[str, Any]:
    check_elder(conn, user, elder_id, log=False)
    source = _selected_source(conn, elder_id)
    day = target_date
    if day is None:
        latest = None
        if source is not None:
            latest = conn.execute(
                "SELECT max(date) AS d FROM daily_metrics WHERE elder_id = %s AND source = %s",
                (elder_id, source),
            ).fetchone()
        day = latest["d"] if latest and latest["d"] is not None else now_kst().date()
    hourly: dict[int, float] = {}
    has_data = False
    if source in ("slipper", "replay"):
        start, end = _day_bounds_kst(day)
        rows = conn.execute(
            "SELECT minute, steps FROM minute_stats WHERE elder_id = %s AND source = %s AND minute >= %s AND minute < %s",
            (elder_id, source, start, end),
        ).fetchall()
        grouped: dict[tuple[datetime, int], list[float]] = {}
        for row in rows:
            minute_kst = _dt_kst(row["minute"])
            if minute_kst is None:
                continue
            hour = minute_kst.hour
            key = (row["minute"], hour)
            grouped.setdefault(key, [])
            if row["steps"] is not None:
                grouped[key].append(float(row["steps"]))
        has_data = bool(rows)
        for (_, hour), values in grouped.items():
            if values:
                hourly[hour] = hourly.get(hour, 0.0) + sum(values)
    items = [{"hour": hour, "steps": int(hourly[hour]) if hour in hourly else None} for hour in range(24)]
    return {"date": day.isoformat(), "source": source, "items": items} if has_data or source is not None else {"date": day.isoformat(), "source": None, "items": items}


def _score_public(row: dict[str, Any] | None, source: str | None) -> dict[str, Any]:
    reliability = {
        "field_validated": False,
        "source": source,
        "virtual_separated_from_real": True,
        "notes": [
            "돌봄 필요도는 demo-1 가중치·규칙 기반 계산이며 임상·현장 검증 점수가 아닙니다.",
            "입력 일별 지표가 valid=false인 날과 결측 지표는 판정에서 제외됩니다.",
            "실측 센서의 CNN-LSTM 참고 추론은 점수·RAG 근거로 사용되지 않습니다.",
        ],
    }
    if row is None:
        return {
            "score": None, "level": None, "computed_at": None, "weights_version": config.WEIGHTS_VERSION,
            "components": [], "missing": ["stride_length"], "trend": "forming", "change_date": None,
            "source": source, "score_range": None, "score_confirmed": False, "level_range": None,
            "data_reliability": reliability,
        }
    components = row.get("evidence") or []
    if components:
        min_total = sum(int(c.get("min_points", c.get("points") or 0)) for c in components if isinstance(c, dict))
        max_total = sum(int(c.get("max_points", c.get("points") or 0)) for c in components if isinstance(c, dict))
    else:
        min_total = max_total = int(row["score"]) if row.get("score") is not None else 0
    confirmed = row.get("score") is not None and min_total == max_total and bool(components or row.get("score") is not None)
    score = int(row["score"]) if confirmed and row.get("score") is not None else None
    level = _level_for(score) if confirmed else None
    score_range = {"min": int(min_total), "max": int(max_total)} if (components or row.get("score") is not None) else None
    level_range = {"min": _level_for(min_total), "max": _level_for(max_total)} if score_range is not None else None
    return {
        "score": score,
        "level": level,
        "computed_at": iso(row["computed_at"]) if row.get("computed_at") else None,
        "weights_version": row["weights_version"],
        "components": components,
        "missing": row.get("missing") or [],
        "trend": row["trend"],
        "change_date": row["change_date"].isoformat() if row.get("change_date") else None,
        "source": source,
        "score_range": score_range,
        "score_confirmed": bool(confirmed),
        "level_range": level_range,
        "data_reliability": reliability,
    }


def get_score(conn: Any, user: dict[str, Any], elder_id: int) -> dict[str, Any]:
    check_elder(conn, user, elder_id, log=False)
    source = _selected_source(conn, elder_id)
    row = _latest_score_row(conn, elder_id, source) if source is not None else None
    return _score_public(row, source)
