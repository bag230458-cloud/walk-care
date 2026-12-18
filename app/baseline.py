"""3단계 확장: 개인별 다지표 기준선, 활동 추세, 보행 안정성 준비.

- 일별 걸음 수 이상 탐지 자체는 기존 app/activity.py의 MAD·CUSUM 규칙을 그대로 사용한다.
- 나머지 지표는 직전 최대 28개 유효 관측일의 중앙값·MAD·표본표준편차로 개인 기준선을
  만들고, 값이 없는 지표는 0으로 채우지 않고 미확인으로 유지한다.
"""
from __future__ import annotations

import math
from statistics import median
from typing import Any

from . import activity

MIN_METRIC_OBSERVATIONS = 5
MAX_BASELINE_DAYS = 28

METRIC_SPECS: dict[str, dict[str, str]] = {
    "steps": {"label": "일일 걸음 수", "unit": "걸음/일", "kind": "activity", "direction": "higher_is_better"},
    "activity_time_sec": {"label": "일일 활동 시간", "unit": "초/일", "kind": "activity", "direction": "higher_is_better"},
    "stationary_time_sec": {"label": "일일 정지 시간", "unit": "초/일", "kind": "activity", "direction": "neutral"},
    "step_interval_mean_ms": {"label": "평균 걸음 간격(양발 번갈아)", "unit": "ms", "kind": "gait", "direction": "neutral"},
    "step_interval_cv": {"label": "걸음 간격 변동계수(양발 번갈아)", "unit": "ratio", "kind": "stability", "direction": "higher_is_worse"},
    "same_foot_step_interval_mean_ms": {"label": "같은 발 연속 접촉 간격 평균", "unit": "ms", "kind": "gait", "direction": "neutral"},
    "same_foot_step_interval_cv": {"label": "같은 발 연속 접촉 간격 변동계수", "unit": "ratio", "kind": "stability", "direction": "higher_is_worse"},
    "contact_time_left_mean_ms": {"label": "왼발 평균 접지 시간", "unit": "ms", "kind": "gait", "direction": "neutral"},
    "contact_time_right_mean_ms": {"label": "오른발 평균 접지 시간", "unit": "ms", "kind": "gait", "direction": "neutral"},
    "contact_time_asymmetry_pct": {"label": "좌우 접지 시간 비대칭", "unit": "%", "kind": "stability", "direction": "higher_is_worse"},
    "heel_to_ball_mean_ms": {"label": "뒤꿈치→발볼 하중 이동 시간", "unit": "ms", "kind": "stability", "direction": "higher_is_worse"},
}
HOUR_METRIC = "activity_by_hour"
HOUR_LABEL = "시간대별 활동량"
HOUR_UNIT = "걸음/시간"

# 시연용 기준과 실측 기준을 분리한다. 실측 임계값은 실제 데이터 검증 전에는 확정하지 않는다.
STABILITY_DEMO_THRESHOLDS = {"modified_z_abs": 2.0, "change_pct_abs": 25.0}
STABILITY_REAL_THRESHOLDS = {"modified_z_abs": None, "change_pct_abs": None}


def _metric_stats(values: list[float], current: float | None) -> dict[str, Any]:
    values = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))][-MAX_BASELINE_DAYS:]
    count = len(values)
    out: dict[str, Any] = {
        "valid_observation_count": count,
        "median": None,
        "mad": None,
        "sigma": None,
        "latest": current,
        "change_pct": None,
        "decrease_rate_pct": None,
        "modified_z": None,
        "status": "unconfirmed",
    }
    if current is not None:
        out["latest"] = float(current)
    if count == 0:
        out["status"] = "unconfirmed" if current is None else "forming"
        return out
    m = float(median(values))
    mad = float(median([abs(v - m) for v in values]))
    sigma = math.sqrt(sum((v - m) ** 2 for v in values) / (count - 1)) if count >= 2 else 0.0
    out.update({"median": m, "mad": mad, "sigma": sigma})
    if current is not None:
        current_value = float(current)
        if m != 0:
            out["change_pct"] = 100.0 * (current_value - m) / m
            out["decrease_rate_pct"] = 100.0 * (m - current_value) / m
        if mad > 0:
            out["modified_z"] = 0.6745 * (current_value - m) / mad
    if count < MIN_METRIC_OBSERVATIONS:
        out["status"] = "forming"
    elif current is None:
        out["status"] = "no_current"
    elif mad == 0.0 or sigma == 0.0:
        out["status"] = "zero_spread"
    else:
        out["status"] = "ready"
    return out


def result_status(item: dict[str, Any]) -> tuple[str, str | None]:
    """기존 activity.py 상태를 요청된 2F 결과 상태 라벨과 하락 패턴으로 변환한다."""
    if not item.get("scheduled", True) or item.get("observation_quality") == "관측 예정 아님":
        return "데이터 부족", None
    if item.get("observation_quality") in ("데이터 없음", "관측 불충분"):
        return ("기기 확인 필요" if item.get("device_check") else "데이터 부족"), None
    old = item.get("activity_status")
    if old == "형성 중":
        return "기준선 형성 중", None
    if old == "평소 범위":
        return "평소 범위", None
    if old == "하락 관찰":
        return "활동량 하락 관찰", None
    if old == "판정 보류":
        return "데이터 부족", None
    if old == "안부 확인":
        rules = set(item.get("signal_rules") or [])
        if "rapid_drop" in rules and "cumulative_decline" in rules:
            return "안부 확인 필요", "mixed"
        if "rapid_drop" in rules:
            return "급격한 활동량 감소", "rapid_drop"
        if "cumulative_decline" in rules:
            return "점진적인 활동량 감소", "cumulative_decline"
        return "안부 확인 필요", None
    return str(old or "데이터 부족"), None


def _trend(items: list[dict[str, Any]], days: int) -> dict[str, Any]:
    subset = items[-days:] if days > 0 else []
    if not subset:
        return {"days": days, "start_date": None, "end_date": None, "calendar_days": 0, "valid_days": 0, "missing_days": 0, "insufficient_days": 0, "total_steps": None, "mean_steps_per_valid_day": None, "median_steps": None, "baseline_m": None, "change_rate_pct": None, "activity_signal_days": 0, "device_check_days": 0}
    valid_steps = [it["steps"] for it in subset if it.get("observation_quality") == "유효" and it.get("steps") is not None]
    latest = items[-1]
    baseline_m = latest.get("m")
    mean_steps = (sum(valid_steps) / len(valid_steps)) if valid_steps else None
    change_rate = 100.0 * (baseline_m - mean_steps) / baseline_m if (baseline_m not in (None, 0) and mean_steps is not None) else None
    return {
        "days": days,
        "start_date": subset[0].get("date"),
        "end_date": subset[-1].get("date"),
        "calendar_days": len(subset),
        "valid_days": len(valid_steps),
        "missing_days": sum(1 for it in subset if it.get("observation_quality") == "데이터 없음"),
        "insufficient_days": sum(1 for it in subset if it.get("observation_quality") == "관측 불충분"),
        "total_steps": sum(valid_steps) if valid_steps else None,
        "mean_steps_per_valid_day": mean_steps,
        "median_steps": float(median(valid_steps)) if valid_steps else None,
        "baseline_m": baseline_m,
        "change_rate_pct": change_rate,
        "activity_signal_days": sum(1 for it in subset if it.get("activity_signal")),
        "device_check_days": sum(1 for it in subset if it.get("device_check")),
    }


def trends_from_items(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"7d": _trend(items, 7), "28d": _trend(items, 28)}


def stability_analysis(items: list[dict[str, Any]], *, source_kind: str) -> dict[str, Any]:
    if source_kind in ("virtual_demo_30d", "sensor_simulator", "virtual_demo"):
        basis = "demo_thresholds_unvalidated"
        thresholds = STABILITY_DEMO_THRESHOLDS
        basis_note = "시연용 기준(Modified Z 절댓값 2.0 또는 변화율 25%)이며 실제 데이터 검증 전 잠정 기준이다."
    elif source_kind == "arduino_realtime":
        basis = "real_thresholds_unconfirmed"
        thresholds = STABILITY_REAL_THRESHOLDS
        basis_note = "실측 임계값 미확정 — 값과 변화량만 제공하며 변화 판정을 확정하지 않는다."
    else:
        basis = "source_excluded"
        thresholds = {"modified_z_abs": None, "change_pct_abs": None}
        basis_note = "압력·보행 특징이 없는 출처는 보행 안정성 분석에서 제외한다."
    latest = items[-1] if items else {}
    mb = latest.get("metric_baselines") or {}
    mapping = {
        "step_interval_variability": "step_interval_cv",
        "same_foot_interval_variability": "same_foot_step_interval_cv",
        "contact_time_asymmetry": "contact_time_asymmetry_pct",
        "heel_to_ball_transfer_time": "heel_to_ball_mean_ms",
        "left_contact_time": "contact_time_left_mean_ms",
        "right_contact_time": "contact_time_right_mean_ms",
    }
    metrics: dict[str, Any] = {}
    for name, metric_key in mapping.items():
        spec = METRIC_SPECS[metric_key]
        stat = mb.get(metric_key) or _metric_stats([], None)
        current = stat.get("latest")
        median_v = stat.get("median")
        mad = stat.get("mad")
        sigma = stat.get("sigma")
        change_pct = stat.get("change_pct")
        modified_z = stat.get("modified_z")
        observation_count = int(stat.get("valid_observation_count") or 0)
        if source_kind not in ("virtual_demo_30d", "virtual_demo", "sensor_simulator", "arduino_realtime"):
            status = "unconfirmed"
        elif current is None or observation_count == 0:
            status = "unconfirmed" if observation_count == 0 else "no_current"
        elif observation_count < MIN_METRIC_OBSERVATIONS:
            status = "forming"
        elif mad == 0.0 or sigma == 0.0:
            status = "hold_zero_spread"
        elif basis == "real_thresholds_unconfirmed":
            status = "value_only_threshold_unconfirmed"
        else:
            z_flag = modified_z is not None and abs(modified_z) >= thresholds["modified_z_abs"]
            pct_flag = change_pct is not None and abs(change_pct) >= thresholds["change_pct_abs"]
            status = "change_watch_demo" if (z_flag or pct_flag) else "within_usual_range_demo"
        metrics[name] = {
            "metric": metric_key,
            "label": spec["label"],
            "unit": spec["unit"],
            "status": status,
            "current": current,
            "median": median_v,
            "mad": mad,
            "sigma": sigma,
            "change_pct": change_pct,
            "modified_z": modified_z,
            "valid_observation_count": observation_count,
            "usual_range": {
                "lower_median_minus_2mad": (median_v - 2 * mad) if (median_v is not None and mad is not None) else None,
                "upper_median_plus_2mad": (median_v + 2 * mad) if (median_v is not None and mad is not None) else None,
            },
            "threshold_applied": thresholds if status in ("within_usual_range_demo", "change_watch_demo") else None,
        }
    return {
        "source_kind": source_kind,
        "threshold_basis": basis,
        "demo_thresholds": STABILITY_DEMO_THRESHOLDS,
        "real_thresholds": STABILITY_REAL_THRESHOLDS,
        "thresholds_applied": thresholds if basis == "demo_thresholds_unvalidated" else None,
        "note": basis_note + " 보행 지표만으로 질환·낙상 위험을 확정하지 않는다.",
        "metrics": metrics,
    }


def evaluate_personal_baseline(
    records: list[dict[str, Any]],
    *,
    start_date: Any | None = None,
    end_date: Any | None = None,
    final_through: Any | None = None,
    source_kind: str = "virtual_demo_30d",
) -> dict[str, Any]:
    """기존 activity.evaluate_activity 결과에 다지표 기준선·추세·안정성 분석을 붙인다."""
    activity_result = activity.evaluate_activity(
        records, start_date=start_date, end_date=end_date, final_through=final_through
    )
    # activity.py와 동일하게 날짜 중복은 첫 입력만 사용한다.
    raw_by_date: dict[str, dict[str, Any]] = {}
    for raw in records:
        if not isinstance(raw, dict) or not isinstance(raw.get("date"), str):
            continue
        raw_by_date.setdefault(raw["date"], raw)

    items = activity_result["items"]
    prior_values: dict[str, list[float]] = {key: [] for key in METRIC_SPECS}
    prior_hours: dict[int, list[float]] = {h: [] for h in range(24)}
    # 마지막 유효 관측 날짜(지표별)
    last_valid_date: dict[str, str | None] = {key: None for key in METRIC_SPECS}

    for item in items:
        raw = raw_by_date.get(item["date"], {})
        daily_valid = item.get("observation_quality") == "유효" and item.get("steps") is not None
        metrics_current: dict[str, float | None] = {key: None for key in METRIC_SPECS}
        if daily_valid:
            metrics_current["steps"] = float(item["steps"])
            raw_metrics = raw.get("metrics") if isinstance(raw.get("metrics"), dict) else {}
            for key in METRIC_SPECS:
                if key == "steps":
                    continue
                value = raw_metrics.get(key)
                if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
                    metrics_current[key] = float(value)
        baseline_map: dict[str, Any] = {}
        for key in METRIC_SPECS:
            stat = _metric_stats(prior_values[key], metrics_current[key])
            stat.update({"metric": key, "label": METRIC_SPECS[key]["label"], "unit": METRIC_SPECS[key]["unit"], "kind": METRIC_SPECS[key]["kind"], "direction": METRIC_SPECS[key]["direction"], "measurement_quality": "valid" if metrics_current[key] is not None else "unconfirmed", "last_valid_date": last_valid_date[key]})
            if key == "steps" and item.get("m") is not None:
                # 걸음 수의 1차 판정 기준선은 기존 activity.py의 동결 기준선 m을 함께 노출한다.
                stat["activity_baseline_m"] = item.get("m")
            baseline_map[key] = stat
        # 시간대별 활동량(24시간) 기준선
        raw_hourly = raw.get("metrics", {}).get(HOUR_METRIC) if isinstance(raw.get("metrics"), dict) else None
        hourly_current: dict[int, float | None] = {h: None for h in range(24)}
        if daily_valid and isinstance(raw_hourly, dict):
            for hour_key, value in raw_hourly.items():
                try:
                    h = int(hour_key)
                except (TypeError, ValueError):
                    continue
                if 0 <= h <= 23 and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value)):
                    hourly_current[h] = float(value)
        hourly_baseline = []
        for h in range(24):
            stat = _metric_stats(prior_hours[h], hourly_current[h])
            hourly_baseline.append({"hour": h, "label": f"{h:02d}시", "unit": HOUR_UNIT, **stat})
        item["metrics"] = {key: metrics_current[key] for key in METRIC_SPECS}
        item["hourly_metrics"] = {str(h): hourly_current[h] for h in range(24)}
        item["metric_baselines"] = baseline_map
        item["activity_by_hour_baseline"] = hourly_baseline
        new_status, pattern = result_status(item)
        item["result_status"] = new_status
        item["decline_pattern"] = pattern
        # 현재 값을 다음 날 기준선 후보로 반영(유효 관측 & 값이 있는 지표만)
        if daily_valid:
            for key in METRIC_SPECS:
                value = metrics_current[key]
                if value is not None:
                    prior_values[key].append(float(value))
                    prior_values[key] = prior_values[key][-MAX_BASELINE_DAYS:]
                    last_valid_date[key] = item["date"]
            for h in range(24):
                value = hourly_current[h]
                if value is not None:
                    prior_hours[h].append(float(value))
                    prior_hours[h] = prior_hours[h][-MAX_BASELINE_DAYS:]

    latest = items[-1] if items else None
    latest_baselines = dict(latest.get("metric_baselines") or {}) if latest else {}
    latest_hourly = list(latest.get("activity_by_hour_baseline") or []) if latest else []
    # 최신 관측일 기준으로 각 지표의 최근 기준 표본(최대 28개)을 함께 제공한다.
    metric_values = {
        key: {
            "unit": METRIC_SPECS[key]["unit"],
            "label": METRIC_SPECS[key]["label"],
            "values": [float(v) for v in prior_values[key][-MAX_BASELINE_DAYS:]],
        }
        for key in METRIC_SPECS
    }
    activity_result["items"] = items
    activity_result["trends"] = trends_from_items(items)
    activity_result["baseline_metrics"] = latest_baselines
    activity_result["activity_by_hour_baseline"] = latest_hourly
    activity_result["metric_values"] = metric_values
    activity_result["stability"] = stability_analysis(items, source_kind=source_kind)
    activity_result["source_kind"] = source_kind
    return activity_result
