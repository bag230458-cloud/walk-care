from __future__ import annotations

from statistics import median
from typing import Any

from app.agent import config

SIGNAL_KEYS = [
    ("steps", "하루 걸음 수", "걸음"),
    ("stance_diff_pct", "좌우 발이 닿는 시간 차이", "%"),
    ("stride_cv_pct", "걸음 간격의 들쭉날쭉함", "%"),
    ("heel_to_ball_ms", "뒤꿈치에서 발볼까지 걸린 시간", "ms"),
    ("still_max_min", "가장 오래 움직이지 않은 시간", "분"),
]


def _number(value: Any) -> float | int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _median_value(days: list[dict[str, Any]], key: str) -> float | int | None:
    values = [n for n in (_number(day.get(key)) for day in days) if n is not None]
    if not values:
        return None
    return median(values)


def classify(inputs: dict[str, Any], rules: dict | None = None) -> dict[str, Any]:
    rules = rules or config.load_rules()
    thresholds = rules.get("thresholds") or {}
    recent_days = int(thresholds.get("recent_days", 7))
    min_change_pct = float(thresholds.get("min_change_pct", 20))
    still_min = float(thresholds.get("still_min", 180))
    still_change_pct = float(thresholds.get("still_change_pct", 50))

    raw_days = inputs.get("days") or []
    days = sorted([d for d in raw_days if isinstance(d, dict)], key=lambda d: str(d.get("date")))
    collection = inputs.get("collection_status")

    blocked: str | None = None
    if collection not in ("ok", "virtual"):
        blocked = "no_signal"
    elif len(days) < 5:
        blocked = "few_days"

    if blocked:
        return {
            "type": None,
            "measured": None,
            "gait_status": "unverified",
            "recommendation_focus": "수신 상태 확인 필요",
            "label": "수신 상태를 확인해 주세요" if blocked == "no_signal" else "기록이 더 쌓이면 확인할 수 있습니다",
            "direction": None,
            "safety": False,
            "agrees": True,
            "rules_version": rules.get("version"),
            "blocked": blocked,
            "signals": [],
            "questions": [],
            "confirmed_context": inputs.get("confirmed_context") or {},
            "existing_service_guidance": [],
        }

    trend = inputs.get("trend")
    baseline_steps = _number(inputs.get("baseline_steps"))
    recent_valid = days[-recent_days:]
    recent_median_steps = _median_value(recent_valid, "steps")
    steps_down = trend in ("sudden_drop", "gradual_decline")
    if not steps_down and trend == "stable" and baseline_steps and baseline_steps > 0 and recent_median_steps is not None:
        steps_down = recent_median_steps <= baseline_steps * (1.0 - min_change_pct / 100.0)

    change_date = inputs.get("change_date")
    change_date_str = str(change_date) if change_date is not None else None
    gait_days = [d for d in days if change_date_str is None or str(d.get("date")) >= change_date_str]
    gait_value: bool | None = None
    for day in reversed(gait_days):
        if day.get("gait_changed") is not None:
            gait_value = bool(day.get("gait_changed"))
            break

    measured: str | None = None
    gait_status = "unverified" if gait_value is None else ("changed" if gait_value else "unchanged")
    if gait_value is not None:
        if steps_down and gait_value:
            measured = "mobility"
        elif steps_down and not gait_value:
            measured = "outing"
        elif not steps_down and gait_value:
            measured = "unstable"
        else:
            measured = "steady"

    focus_labels = {
        "steady": "평소 상태 유지",
        "outing": "외출 및 사회참여 지원 검토",
        "unstable": "안전 확인 및 생활 지원 검토",
        "mobility": "방문 돌봄 및 이동 지원 검토",
    }
    confirmed_context = dict(inputs.get("confirmed_context") or {})

    requested_type = inputs.get("need_type")
    if requested_type not in (rules.get("types") or {}):
        requested_type = None
    direction_type = requested_type or measured

    if trend == "sudden_drop" and change_date_str:
        compare_days = [d for d in days if str(d.get("date")) >= change_date_str]
    else:
        compare_days = days[-recent_days:]
    if not compare_days:
        compare_days = days[-min(len(days), recent_days):]
    first_compare_date = str(compare_days[0].get("date")) if compare_days else None
    prior_days = [d for d in days if first_compare_date is not None and str(d.get("date")) < first_compare_date][-28:]
    has_prior = len(prior_days) >= 5
    period_label = f"최근 {len(compare_days)}일" if compare_days else "최근 0일"

    signals: list[dict[str, Any]] = []
    for key, label, unit in SIGNAL_KEYS:
        after = _median_value(compare_days, key)
        if not has_prior:
            before = None
        elif key == "steps":
            before = baseline_steps
        else:
            before = _median_value(prior_days, key)
        worse = False
        if has_prior and after is not None:
            if key == "steps":
                worse = bool(steps_down) and before is not None
            elif key in ("stance_diff_pct", "stride_cv_pct", "heel_to_ball_ms"):
                if before is not None:
                    if before > 0:
                        worse = after >= before * 1.2
                    else:
                        worse = after > 0
            elif key == "still_max_min":
                if before is not None:
                    if before > 0:
                        worse = after >= still_min and after > before * (1.0 + still_change_pct / 100.0)
                    else:
                        worse = after >= still_min
        signals.append(
            {
                "key": key,
                "label": label,
                "unit": unit,
                "before": before,
                "after": after,
                "worse": bool(worse),
                "period_label": period_label,
            }
        )

    still_signal = next((s for s in signals if s["key"] == "still_max_min"), None)
    safety = bool(
        still_signal
        and still_signal["after"] is not None
        and still_signal["after"] >= still_min
        and still_signal["before"] is not None
        and still_signal["after"] > still_signal["before"] * (1.0 + still_change_pct / 100.0)
        and has_prior
    )

    if direction_type is None:
        label = (
            "걸음새를 아직 알 수 없습니다 — 복지사가 추가로 판단해 주세요"
            if gait_value is None else "걸음새를 아직 알 수 없습니다"
        )
        direction = None
        questions: list[str] = []
    else:
        type_rule = (rules.get("types") or {}).get(direction_type, {})
        label = type_rule.get("label") or ""
        direction = type_rule.get("direction")
        questions = list(type_rule.get("questions") or [])

    agrees = not (measured is not None and direction_type is not None and measured != direction_type)
    if gait_value is None:
        questions.append("걸음새(걸음 간격·접지 시간) 측정값이 없는 까닭과 최근 보행 변화를 복지사가 확인해 주세요")
    for key, question in config.CONTEXT_QUESTIONS.items():
        if confirmed_context.get(key) == "unknown" and question not in questions:
            questions.append(question)

    existing_guidance: list[str] = []
    for entry in inputs.get("virtual_history") or []:
        if isinstance(entry, dict) and entry.get("status") == "using" and entry.get("name"):
            existing_guidance.append(
                f"{entry['name']}: 이미 이용 중인 서비스는 중복 신청하지 않고 기존 서비스 점검·지원 내용 조정·재상담을 안내합니다."
            )

    return {
        "type": direction_type,
        "measured": measured,
        "gait_status": gait_status,
        "recommendation_focus": focus_labels.get(direction_type, "걸음새 미확인 — 복지사 추가 판단"),
        "label": label,
        "direction": direction,
        "safety": safety,
        "agrees": agrees,
        "rules_version": rules.get("version"),
        "blocked": None,
        "signals": signals,
        "questions": questions[:4],
        "confirmed_context": confirmed_context,
        "existing_service_guidance": existing_guidance,
    }
