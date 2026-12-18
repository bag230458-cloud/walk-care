from __future__ import annotations

from typing import Any

from app.agent import config

UNKNOWN_FACT_REASONS = {
    "ltc_grade": "장기요양등급 확인 필요",
    "lives_alone": "혼자 사시는지 확인 필요",
    "low_income": "기초연금·수급 여부 확인 필요",
    "worker_judgement": "상담 뒤 복지사가 판단",
}
UNKNOWN_QUESTIONS = ["장기요양등급이 있는지", "혼자 사시는지", "기초연금·수급 여부"]
UNKNOWN_FACTS = {
    "ltc_grade": "장기요양등급이 있는지",
    "lives_alone": "혼자 사시는지",
    "low_income": "기초연금·수급 여부",
}
MISMATCH_REASONS = {
    ("ltc_grade", "yes"): "장기요양등급이 없음. 필요하면 등급 신청부터 안내",
    ("ltc_grade", "no"): "장기요양등급이 있어 함께 이용할 수 없음",
    ("lives_alone", "yes"): "혼자 사시는 분이 기본 대상",
    ("low_income", "yes"): "소득 기준이 맞는지 동 주민센터 확인 필요",
    ("worker_judgement", "yes"): "상담 뒤 복지사가 판단",
}


def _particle(name: str) -> str:
    if not name:
        return "를"
    last = name[-1]
    if "가" <= last <= "힣":
        return "을" if (ord(last) - ord("가")) % 28 != 0 else "를"
    return "를"


def _group_for_requires(requires: dict[str, str] | None, facts: dict[str, str]) -> tuple[str, str | None]:
    if not requires:
        return "first", None
    excluded: list[str] = []
    checks: list[str] = []
    for key, target in requires.items():
        if key == "worker_judgement":
            checks.append("상담 뒤 복지사가 판단")
            continue
        value = facts.get(key, "unknown")
        if value == "unknown":
            checks.append(UNKNOWN_FACT_REASONS.get(key, "정보 확인 필요"))
        elif value == target:
            continue
        else:
            reason = MISMATCH_REASONS.get((key, target), "확인 필요")
            if key == "low_income" and target == "yes":
                checks.append(reason)
            else:
                excluded.append(reason)
    if excluded:
        return "excluded", ", ".join(excluded)
    if checks:
        return "check", ", ".join(checks)
    return "first", None


def _usage(virtual_history: list[dict[str, Any]] | None, name: str) -> tuple[str, str]:
    for entry in virtual_history or []:
        if isinstance(entry, dict) and entry.get("name") == name:
            if entry.get("status") == "using":
                return "using", "이미 이용 중(시연용 가상 이력)"
            if entry.get("status") == "unknown":
                return "needs_check", "이용 여부 확인 필요"
    return "needs_check", "이용 여부 확인 필요"


def _subtype(group: str, name: str) -> str | None:
    if group != "재가노인복지시설":
        return None
    import re

    if re.search(r"데이케어|주야간", name):
        return "주야간보호"
    if re.search(r"방문|비지팅", name):
        return "방문요양"
    return None


def match(
    classification: dict[str, Any],
    facts: dict[str, Any] | None,
    need_type: str | None,
    virtual_history: list[dict[str, Any]] | None,
    catalog: dict[str, Any],
    rules: dict | None = None,
) -> dict[str, Any]:
    rules = rules or config.load_rules()
    types_rules = rules.get("types") or {}
    facts = {
        key: (facts or {}).get(key, "unknown") if (facts or {}).get(key, "unknown") in ("yes", "no", "unknown") else "unknown"
        for key in ("ltc_grade", "lives_alone", "low_income")
    }
    updated_classification = dict(classification)
    blocked_context = classification.get("confirmed_context") if isinstance(classification.get("confirmed_context"), dict) else {}
    if classification.get("blocked"):
        return {
            "recommendations": [],
            "unconfirmed": _base_unconfirmed(facts, virtual_history, blocked_context),
            "questions": [],
            "classification": updated_classification,
        }

    measured = classification.get("measured")
    direction = need_type if need_type in types_rules else measured
    confirmed_context = blocked_context
    if direction is None:
        updated_classification.update(
            type=None,
            direction=None,
            questions=list(classification.get("questions") or []),
            agrees=not (measured is not None),
            recommendation_focus=classification.get("recommendation_focus") or "걸음새 미확인 — 복지사 추가 판단",
            confirmed_context=confirmed_context,
        )
        if not updated_classification.get("label") or updated_classification.get("label") == "걸음새를 아직 알 수 없습니다":
            updated_classification["label"] = "걸음새를 아직 알 수 없습니다 — 복지사가 추가로 판단해 주세요"
        return {
            "recommendations": [],
            "unconfirmed": _base_unconfirmed(facts, virtual_history, confirmed_context),
            "questions": list(updated_classification.get("questions") or []),
            "classification": updated_classification,
        }
    type_rule = types_rules.get(direction, {})
    updated_classification.update(
        type=direction,
        label=type_rule.get("label", ""),
        direction=type_rule.get("direction"),
        questions=list(type_rule.get("questions") or []),
        agrees=not (measured is not None and measured != direction),
    )

    catalog_services = (catalog or {}).get("services") or {}
    catalog_places = (catalog or {}).get("places") or []
    service_rules = rules.get("services") or {}
    service_ids: list[str] = []
    if classification.get("safety"):
        service_ids.extend(rules.get("safety_services") or [])
    service_ids.extend(type_rule.get("services") or [])
    context_needs_outing = (
        confirmed_context.get("outing_difficulty") == "yes"
        or confirmed_context.get("loneliness") == "yes"
        or confirmed_context.get("meal_difficulty") == "yes"
    )
    if context_needs_outing:
        service_ids.extend((types_rules.get("outing") or {}).get("services") or [])
        if not type_rule.get("facilities"):
            type_rule = dict(type_rule)
            type_rule["facilities"] = list((types_rules.get("outing") or {}).get("facilities") or [])
    service_ids = list(dict.fromkeys(service_ids))

    recommendations: list[dict[str, Any]] = []
    unconfirmed: list[str] = _base_unconfirmed(facts, virtual_history, confirmed_context)
    existing_guidance = list(classification.get("existing_service_guidance") or [])
    for service_id in service_ids:
        if service_id not in catalog_services:
            unconfirmed.append(f"{service_id} 자료를 찾지 못함")
            continue
        service = catalog_services[service_id]
        rule = service_rules.get(service_id) or {}
        group, group_reason = _group_for_requires(rule.get("requires"), facts)
        usage, usage_reason = _usage(virtual_history, service.get("name") or "")
        base_reason = rule.get("why") or group_reason or "규칙 기준 후보"
        context_reason = None
        if usage == "using":
            group = "excluded"
            guidance = (
                "이미 이용 중인 서비스입니다. 중복 신청 대신 기존 서비스 점검·지원 내용 조정·재상담을 안내하세요."
            )
            group_reason = guidance
            base_reason = guidance
            if service.get("name"):
                existing_guidance.append(f"{service.get('name')}: {guidance}")
        elif confirmed_context.get("meal_difficulty") == "yes":
            context_reason = "식사 어려움이 확인되어 식사 지원 후보를 함께 검토합니다."
        elif confirmed_context.get("outing_difficulty") == "yes" or confirmed_context.get("loneliness") == "yes":
            if service_id in ((types_rules.get("outing") or {}).get("services") or []):
                context_reason = "외출 어려움·외로움 확인 정보를 반영해 사회참여 지원 후보를 함께 검토합니다."
        if context_reason and group != "excluded":
            base_reason = f"{base_reason} · {context_reason}"
            group_reason = context_reason if not group_reason else f"{group_reason} · {context_reason}"
        target = service.get("target")
        eligibility = {"text": target, "status": "needs_check"} if target else None
        if eligibility is None:
            unconfirmed.append(f"{service.get('name')}의 지원 대상 원문을 받지 못함")
        apply_items = service.get("apply") or []
        apply_names = [item.get("name") for item in apply_items if isinstance(item, dict) and item.get("name")]
        contacts = service.get("contacts") or []
        contact = contacts[0].get("value") if contacts and isinstance(contacts[0], dict) else None
        recommendations.append(
            {
                "kind": "service",
                "source": service.get("source"),
                "service_id": service_id,
                "name": service.get("name"),
                "reason": base_reason,
                "summary": service.get("summary"),
                "basis": rule.get("basis"),
                "group": group,
                "group_reason": group_reason,
                "eligibility": eligibility,
                "apply": ", ".join(apply_names) if apply_names else None,
                "contact": contact,
                "link": service.get("link"),
                "usage": usage,
                "context_reason": context_reason,
                "cited_from": {
                    "tool": "get_service_detail" if service.get("has_detail") else "search_welfare_services",
                    "fetched_at": service.get("fetched_at"),
                },
            }
        )

    allowed_groups = set(type_rule.get("facilities") or [])
    facility_requires = rules.get("facility_requires") or {}
    facility_groups = rules.get("facility_groups") or {}
    for place in catalog_places:
        if not isinstance(place, dict) or place.get("kind") != "facility":
            continue
        extra = place.get("extra") or {}
        group_name = facility_groups.get(extra.get("kind_code"))
        if not group_name or group_name not in allowed_groups:
            continue
        distance = place.get("distance_m")
        if distance is not None and float(distance) > 1500:
            continue
        group, group_reason = _group_for_requires(facility_requires.get(group_name), facts)
        recommendations.append(
            {
                "kind": "place",
                "source": "facility",
                "place_id": place.get("place_id"),
                "name": place.get("name"),
                "reason": group_reason,
                "summary": None,
                "basis": None,
                "group": group,
                "group_reason": group_reason,
                "facility_group": group_name,
                "subtype": _subtype(group_name, place.get("name") or ""),
                "distance_m": distance,
                "extra": extra,
                "cited_from": {"tool": "search_nearby_places", "fetched_at": place.get("fetched_at")},
            }
        )

    if direction in ("mobility", "outing") or confirmed_context.get("meal_difficulty") == "yes":
        meals = [
            place
            for place in catalog_places
            if isinstance(place, dict)
            and place.get("kind") == "meal"
            and not (place.get("extra") or {}).get("closed")
        ]
        meals.sort(key=lambda p: (p.get("distance_m") is None, float(p.get("distance_m") or 0), p.get("place_id") or 0))
        for place in meals[:3]:
            context_note = (
                "식사 어려움이 확인되어 무료급식소 이용 조건을 확인합니다"
                if confirmed_context.get("meal_difficulty") == "yes"
                else "다른 구 주민도 이용할 수 있는지 확인 필요"
            )
            recommendations.append(
                {
                    "kind": "place",
                    "source": "meal",
                    "place_id": place.get("place_id"),
                    "name": place.get("name"),
                    "reason": context_note,
                    "summary": None,
                    "basis": None,
                    "group": "check",
                    "group_reason": context_note,
                    "facility_group": "무료급식소",
                    "subtype": None,
                    "distance_m": place.get("distance_m"),
                    "extra": place.get("extra") or {},
                    "cited_from": {"tool": "search_nearby_places", "fetched_at": place.get("fetched_at")},
                }
            )

    updated_classification["existing_service_guidance"] = list(dict.fromkeys(existing_guidance))
    updated_classification["confirmed_context"] = confirmed_context
    return {
        "recommendations": recommendations,
        "unconfirmed": list(dict.fromkeys(unconfirmed)),
        "questions": list(updated_classification.get("questions") or []),
        "classification": updated_classification,
        "existing_service_guidance": list(dict.fromkeys(existing_guidance)),
    }


def _base_unconfirmed(
    facts: dict[str, str],
    virtual_history: list[dict[str, Any]] | None,
    confirmed_context: dict[str, Any] | None = None,
) -> list[str]:
    items: list[str] = []
    for key in ("ltc_grade", "lives_alone", "low_income"):
        if facts.get(key, "unknown") == "unknown":
            items.append(UNKNOWN_FACTS[key])
    for entry in virtual_history or []:
        if isinstance(entry, dict) and entry.get("status") == "unknown" and entry.get("name"):
            name = entry["name"]
            items.append(f"{name}{_particle(name)} 이용 중인지")
    context = confirmed_context or {}
    for key, label in (
        ("meal_difficulty", "식사 어려움 여부"),
        ("outing_difficulty", "외출 어려움 여부"),
        ("loneliness", "외로움 여부"),
    ):
        if context.get(key, "unknown") == "unknown":
            items.append(f"{label} 미확인 — 본인·보호자·복지사 확인 필요")
    return list(dict.fromkeys(items))
