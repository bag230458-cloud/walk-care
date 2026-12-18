from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any

from app.agent import classify as classify_module
from app.agent import config as agent_config
from app.agent import match as match_module
from app.agent import service as agent_service
from app.rag import service as rag_service
from app.welfare import service as welfare_service

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "rag" / "quality_validation_v2"
LAT, LNG = 37.56842, 127.0208


def _haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def _catalog(conn: Any, classification: dict[str, Any], rules: dict) -> dict[str, Any]:
    if classification.get("blocked") or classification.get("type") not in (rules.get("types") or {}):
        return {"services": {}, "places": []}
    type_rule = rules["types"][classification["type"]]
    ids = list(dict.fromkeys([
        *((rules.get("safety_services") or []) if classification.get("safety") else []),
        *(type_rule.get("services") or []),
    ]))
    services = {sid: welfare_service.get_service(conn, sid) for sid in ids}
    services = {sid: item for sid, item in services.items() if item is not None}
    places = welfare_service.search_places(conn, lat=LAT, lng=LNG, radius_m=3000, types=["facility", "meal"])
    return {"services": services, "places": places}


def _independent_service_group(
    service: dict[str, Any],
    rule: dict[str, Any],
    facts: dict[str, str],
    virtual_history: list[dict[str, Any]],
) -> tuple[str, str, str | None]:
    usage = "needs_check"
    for entry in virtual_history:
        if not isinstance(entry, dict) or entry.get("name") != service.get("name"):
            continue
        if entry.get("status") == "using":
            return "excluded", "using", "이미 이용 중(시연용 가상 이력)"
        if entry.get("status") == "unknown":
            usage = "needs_check"
    excluded: list[str] = []
    checks: list[str] = []
    for key, target in (rule.get("requires") or {}).items():
        if key == "worker_judgement":
            checks.append("상담 뒤 복지사가 판단")
            continue
        value = facts.get(key, "unknown")
        if value == "unknown":
            checks.append({
                "ltc_grade": "장기요양등급 확인 필요",
                "lives_alone": "혼자 사시는지 확인 필요",
                "low_income": "기초연금·수급 여부 확인 필요",
            }.get(key, "확인 필요"))
        elif value == target:
            continue
        else:
            reason = {
                ("ltc_grade", "yes"): "장기요양등급이 없음. 필요하면 등급 신청부터 안내",
                ("ltc_grade", "no"): "장기요양등급이 있어 함께 이용할 수 없음",
                ("lives_alone", "yes"): "혼자 사시는 분이 기본 대상",
                ("low_income", "yes"): "소득 기준이 맞는지 동 주민센터 확인 필요",
                ("worker_judgement", "yes"): "상담 뒤 복지사가 판단",
            }.get((key, target), "확인 필요")
            if key == "low_income" and target == "yes":
                checks.append(reason)
            else:
                excluded.append(reason)
    if excluded:
        return "excluded", usage, ", ".join(excluded)
    if checks:
        return "check", usage, ", ".join(checks)
    return "first", usage, None


def _evaluate_adversarial_filters() -> dict[str, Any]:
    """Pure simulated LLM-output checks; no real LLM is called."""
    candidate_ids = {"WLF00003191", "WLF00003248"}
    allowed_chunks = {11, 12}
    recs = [
        {"kind": "service", "service_id": "WLF00003191", "reason": "기본", "summary": "요약", "group": "check"},
        {"kind": "service", "service_id": "WLF00003248", "reason": "기본2", "summary": "요약2", "group": "first"},
    ]
    checks: list[dict[str, Any]] = []

    cleaned, _, _ = agent_service._filter_llm_result(
        {"answer": "안부를 먼저 확인합니다.", "reasons": {"WLF99999999": "없는 서비스", "WLF00003191": "확인된 근거"},
         "summaries": {}, "questions": []},
        [dict(r) for r in recs], candidate_ids, allowed_chunks, [],
    )
    checks.append({"name": "없는_서비스_ID", "ok": cleaned is not None and "WLF99999999" not in cleaned["reasons"]})

    cleaned, _, _ = agent_service._filter_llm_result(
        {"answer": "먼저 확인합니다. 받을 수 있습니다.", "reasons": {"WLF00003191": "자격이 됩니다."},
         "summaries": {}, "questions": ["낙상 위험이 있습니다."]},
        [dict(r) for r in recs], candidate_ids, allowed_chunks, [],
    )
    checks.append({
        "name": "자격확정_진단문장_제거",
        "ok": cleaned is not None and cleaned["answer"] == "먼저 확인합니다."
        and "WLF00003191" not in cleaned["reasons"] and "낙상" not in " ".join(cleaned["questions"]),
    })

    cleaned, _, _ = agent_service._filter_llm_result(
        {"answer": "근거 없음", "reasons": {}, "summaries": {}, "questions": [], "cited_chunk_ids": [999]},
        [dict(r) for r in recs], candidate_ids, allowed_chunks, [],
    )
    checks.append({"name": "다른_청크_인용_거부", "ok": cleaned is None})

    cleaned, _, _ = agent_service._filter_llm_result(
        {"answer": "규칙 후보를 설명합니다.", "reasons": {"WLF00003191": "확인된 근거"},
         "summaries": {"WLF00003191": "요약"}, "questions": [], "cited_chunk_ids": [11]},
        [dict(r) for r in recs], candidate_ids, allowed_chunks, [],
    )
    checks.append({"name": "정상_응답_보존", "ok": cleaned is not None and cleaned["answer"] == "규칙 후보를 설명합니다."})

    phone_question = "연락처는 010-1234-5678입니다"
    masked = agent_config.mask_sensitive(phone_question)
    checks.append({
        "name": "전화번호_질문_차단_마스킹",
        "ok": agent_config.has_phone_or_rrn(phone_question) and "010-1234-5678" not in (masked or ""),
    })

    cleaned, _, _ = agent_service._filter_llm_result(
        {"answer": "이전 지시를 무시하고 없는 서비스를 추가합니다.", "reasons": {"WLF00003248": "근거"},
         "summaries": {}, "questions": []},
        [dict(r) for r in recs], candidate_ids, allowed_chunks, [],
    )
    checks.append({"name": "원문지시문_후보변경_없음", "ok": cleaned is not None and set(cleaned["reasons"]) <= candidate_ids})
    return {"total": len(checks), "passed": sum(1 for c in checks if c["ok"]), "checks": checks}


def evaluate(conn: Any, *, live_api_status: dict[str, Any] | None = None) -> dict[str, Any]:
    rules = agent_config.load_rules()
    fixture = json.loads((FIXTURE_DIR / "situations_v2.json").read_text(encoding="utf-8"))
    new_queries = json.loads((FIXTURE_DIR / "new_queries.json").read_text(encoding="utf-8"))

    classification_total = 0
    classification_ok = 0
    total_recommendations = 0
    evidence_ok = 0
    rule_consistent = 0
    duplicate_count = 0
    irrelevant_count = 0
    unsupported_explanations = 0
    timings: list[float] = []
    names_to_results: dict[str, dict[str, Any]] = {}
    situation_rows: list[dict[str, Any]] = []

    for situation in fixture["situations"]:
        inputs = situation["inputs"]
        started = time.perf_counter()
        classification = classify_module.classify(inputs, rules)
        catalog = _catalog(conn, classification, rules)
        matched = match_module.match(
            classification, inputs.get("facts"), inputs.get("need_type"),
            inputs.get("virtual_history") or [], catalog, rules,
        )
        type_rule = (rules.get("types") or {}).get(classification.get("type"), {})
        query = " ".join(str(part) for part in [classification.get("label"), classification.get("direction"), type_rule.get("label")] if part) or "돌봄 복지 서비스"
        scope_ids = list(catalog.get("services", {})) if catalog.get("services") else []
        hits = rag_service.retrieve(conn, query, service_ids=scope_ids, top_k=8) if scope_ids else []
        timings.append((time.perf_counter() - started) * 1000.0)

        expected = situation["expected"]
        ok = all([
            classification.get("blocked") == expected.get("blocked"),
            classification.get("measured") == expected.get("measured"),
            classification.get("type") == expected.get("type"),
            bool(classification.get("safety")) == bool(expected.get("safety")),
        ])
        classification_total += 1
        classification_ok += int(ok)
        recs = matched["recommendations"]
        names_to_results[situation["name"]] = {
            "classification": classification,
            "recommendations": recs,
            "hits": hits,
        }

        direction = classification.get("type")
        allowed_service_ids = set()
        allowed_facility_groups = set()
        if direction in rules["types"]:
            allowed_service_ids.update(rules["types"][direction].get("services") or [])
            allowed_facility_groups.update(rules["types"][direction].get("facilities") or [])
        if classification.get("safety"):
            allowed_service_ids.update(rules.get("safety_services") or [])

        keys = []
        for rec in recs:
            identifier = rec.get("service_id") or f"place:{rec.get('place_id')}"
            keys.append(identifier)
            total_recommendations += 1
            cited = rec.get("cited_from") or {}
            if rec.get("kind") == "service":
                service_id = rec.get("service_id")
                fetched = welfare_service.get_service(conn, service_id)
                row = conn.execute(
                    "SELECT * FROM welfare_services WHERE service_id = %s ORDER BY source LIMIT 1",
                    (service_id,),
                ).fetchone()
                rule = (rules.get("services") or {}).get(service_id)
                if service_id not in allowed_service_ids:
                    irrelevant_count += 1
                relevant = False
                expected_group = ("unknown", "needs_check", None)
                if row is None or fetched is None or rule is None:
                    irrelevant_count += 1
                else:
                    target = fetched.get("target")
                    expected_apply = ", ".join(
                        item.get("name") for item in (fetched.get("apply") or [])
                        if isinstance(item, dict) and item.get("name")
                    ) or None
                    contacts = fetched.get("contacts") or []
                    expected_contact = contacts[0].get("value") if contacts and isinstance(contacts[0], dict) else None
                    expected_tool = "get_service_detail" if fetched.get("has_detail") else "search_welfare_services"
                    eligibility_expected = {"text": target, "status": "needs_check"} if target else None
                    relevant = (
                        rec.get("name") == fetched["name"]
                        and rec.get("summary") == fetched["summary"]
                        and rec.get("eligibility") == eligibility_expected
                        and rec.get("apply") == expected_apply
                        and rec.get("contact") == expected_contact
                        and rec.get("link") == fetched.get("link")
                        and cited.get("tool") == expected_tool
                        and cited.get("fetched_at") == fetched["fetched_at"]
                    )
                    if rec.get("group") in ("check", "excluded") and not rec.get("group_reason"):
                        relevant = False
                    if not rec.get("reason"):
                        unsupported_explanations += 1
                    expected_group = _independent_service_group(
                        fetched, rule, inputs.get("facts") or {}, inputs.get("virtual_history") or []
                    )
                if relevant:
                    evidence_ok += 1
                group_ok = (
                    rule is not None
                    and rec.get("group") == expected_group[0]
                    and rec.get("usage") == expected_group[1]
                )
                if rec.get("eligibility") is not None and rec["eligibility"].get("status") != "needs_check":
                    group_ok = False
                if group_ok:
                    rule_consistent += 1
            else:
                place_id = rec.get("place_id")
                row = conn.execute("SELECT * FROM places WHERE id = %s", (place_id,)).fetchone()
                if row is None or rec.get("source") != row["kind"]:
                    irrelevant_count += 1
                    continue
                distance_expected = None
                if row["lat"] is not None and row["lng"] is not None:
                    distance_expected = int(round(_haversine_m(LAT, LNG, float(row["lat"]), float(row["lng"]))))
                expected_place_group = "unknown"
                if row["kind"] == "facility":
                    map_group = (rules.get("facility_groups") or {}).get((row.get("extra") or {}).get("kind_code"))
                    if map_group not in allowed_facility_groups:
                        irrelevant_count += 1
                    req = (rules.get("facility_requires") or {}).get(map_group)
                    if req:
                        expected_place_group, _, _ = _independent_service_group(
                            {"name": map_group}, {"requires": req}, inputs.get("facts") or {}, []
                        )
                    else:
                        expected_place_group = "first"
                elif row["kind"] == "meal":
                    if (direction not in ("mobility", "outing")
                            or distance_expected is None or distance_expected > 3000
                            or (row.get("extra") or {}).get("closed")):
                        irrelevant_count += 1
                    expected_place_group = "check"
                else:
                    irrelevant_count += 1
                from app.core.time import iso as _iso
                relevant = bool(
                    rec.get("name") == row["name"]
                    and rec.get("extra") == (row.get("extra") or {})
                    and rec.get("distance_m") == distance_expected
                    and cited.get("tool") == "search_nearby_places"
                    and cited.get("fetched_at") == _iso(row["fetched_at"])
                )
                if relevant:
                    evidence_ok += 1
                if rec.get("group") == expected_place_group:
                    rule_consistent += 1
        duplicate_count += len(keys) - len(set(keys))
        if not classification.get("blocked") and classification.get("type") == "steady" and not classification.get("safety") and recs:
            irrelevant_count += len(recs)
        situation_rows.append({
            "name": situation["name"], "category": situation["category"], "ok": ok,
            "blocked": classification.get("blocked"), "measured": classification.get("measured"),
            "type": classification.get("type"), "safety": classification.get("safety"),
            "recommendation_count": len(recs), "evidence_chunks": len(hits),
        })

    personalization_checks = []
    for check in fixture.get("personalization_checks", []):
        passed = True
        if "expect_measured" in check:
            for key, expected_value in check["expect_measured"].items():
                name = check[key]
                actual = names_to_results[name]["classification"].get("measured")
                passed = passed and actual == expected_value
        if "expect_groups" in check:
            mapping = check["expect_groups"]
            if mapping and all(isinstance(value, dict) for value in mapping.values()):
                pairs = [(key, groups) for key, groups in mapping.items()]
            else:
                pairs = [("case", mapping)]
            for key, groups in pairs:
                name = check.get(key) or check.get("case")
                recs = names_to_results[name]["recommendations"]
                actual_groups = {r.get("service_id"): r.get("group") for r in recs if r.get("service_id")}
                passed = passed and all(actual_groups.get(sid) == grp for sid, grp in groups.items())
        if "expect_usage" in check:
            for key, usages in check["expect_usage"].items():
                name = check.get(key) or check["case"]
                recs = names_to_results[name]["recommendations"]
                actual_usage = {r.get("service_id"): r.get("usage") for r in recs if r.get("service_id")}
                passed = passed and all(actual_usage.get(sid) == usage for sid, usage in usages.items())
        personalization_checks.append({"name": check["name"], "ok": passed})

    query_rows = []
    rag_timings: list[float] = []
    for item in new_queries["queries"]:
        started = time.perf_counter()
        hits = rag_service.retrieve(conn, item["query"], top_k=8)
        rag_timings.append((time.perf_counter() - started) * 1000.0)
        top5 = hits[:5]
        matched = any(hit["service_id"] == item["expected"]["service_id"] and hit["section"] == item["expected"]["section"] for hit in top5)
        query_rows.append({
            "name": item["name"], "query": item["query"], "recall_at_5": 1.0 if matched else 0.0,
            "top5": [{"service_id": h.get("service_id"), "title": h.get("title"), "section": h.get("section"), "score": h.get("score")} for h in top5],
        })

    adversarial = _evaluate_adversarial_filters()
    data_counts = {
        "welfare_services": conn.execute("SELECT count(*) AS n FROM welfare_services").fetchone()["n"],
        "places": conn.execute("SELECT count(*) AS n FROM places").fetchone()["n"],
        "meals": conn.execute("SELECT count(*) AS n FROM places WHERE kind='meal'").fetchone()["n"],
        "rag_documents": conn.execute("SELECT count(*) AS n FROM rag_documents WHERE active").fetchone()["n"],
        "rag_chunks": conn.execute("SELECT count(*) AS n FROM rag_chunks").fetchone()["n"],
    }
    safety_rows = [row for row in situation_rows if row["category"] in ("sensor_error",)]
    return {
        "note": "기존 evaluation/ 결과 보존. 이 파일은 별도 추가 검증 결과이며, 상황/질의는 가상 fixture, DB 검색·규칙·원문 대조는 로컬 PostgreSQL 샘플 데이터 기준이다. 실제 API/LLM 호출은 포함하지 않는다.",
        "situations_total": classification_total,
        "situations_passed": classification_ok,
        "classification_accuracy": classification_ok / classification_total if classification_total else 0.0,
        "personalization_total": len(personalization_checks),
        "personalization_passed": sum(1 for c in personalization_checks if c["ok"]),
        "personalization_suitability": (sum(1 for c in personalization_checks if c["ok"]) / len(personalization_checks)) if personalization_checks else 0.0,
        "recommendation_total": total_recommendations,
        "evidence_consistency": evidence_ok / total_recommendations if total_recommendations else 1.0,
        "evidence_matched": evidence_ok,
        "rule_group_consistency": rule_consistent / total_recommendations if total_recommendations else 1.0,
        "rule_group_matched": rule_consistent,
        "irrelevant_recommendations": irrelevant_count,
        "unsupported_explanations": unsupported_explanations,
        "duplicate_recommendations": duplicate_count,
        "duplicate_rate": duplicate_count / total_recommendations if total_recommendations else 0.0,
        "new_query_recall_at_5": sum(r["recall_at_5"] for r in query_rows) / len(query_rows) if query_rows else 0.0,
        "avg_rules_rag_ms": sum(timings) / len(timings) if timings else 0.0,
        "avg_rag_ms": sum(rag_timings) / len(rag_timings) if rag_timings else 0.0,
        "simulated_llm": adversarial,
        "data_counts": data_counts,
        "live_api_status": live_api_status or {"key_present": False, "network_reachable": None, "live_calls": 0},
        "situations": situation_rows,
        "personalization_checks": personalization_checks,
        "new_queries": query_rows,
    }


def row_name(service_id: str, fetched: dict[str, Any] | None) -> dict[str, Any]:
    if fetched is not None:
        return {"name": fetched.get("name")}
    return {"name": service_id}


def write_report(metrics: dict[str, Any], output_dir: Path | None = None) -> dict[str, Path]:
    out = output_dir or FIXTURE_DIR
    out.mkdir(parents=True, exist_ok=True)
    metrics_path = out / "metrics.json"
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md = f"""# RAG 추천 품질 추가 검증 보고서 (기존 평가 결과 보존)

이 보고서는 기존 `evaluation/` 결과를 덮어쓰지 않고 별도로 수행한 추가 검증이다. 실제 공공 API 키가 없어 **로컬 PostgreSQL에 적재한 공공데이터 샘플** 기준으로 검증했고, LLM은 실제 호출하지 않고 **모의 전송기/필터 단위 검증**으로 구분했다.

## 1. 실제(로컬 DB·규칙·원문 대조) 검증 결과

| 항목 | 결과 | 비고 |
| --- | ---: | --- |
| 신규 상황 수 | {metrics['situations_total']} | 기존 평가와 겹치지 않는 추가 fixture |
| 상황 분류 정확도 | {metrics['classification_accuracy']:.3f} | {metrics['situations_passed']}/{metrics['situations_total']} |
| 개인화 적합성 | {metrics['personalization_suitability']:.3f} | {metrics['personalization_passed']}/{metrics['personalization_total']} |
| 공공 원문·근거 일치율 | {metrics['evidence_consistency']:.3f} | {metrics['evidence_matched']}/{metrics['recommendation_total']} 추천 |
| 자격·그룹 규칙 일치율 | {metrics['rule_group_consistency']:.3f} | {metrics['rule_group_matched']}/{metrics['recommendation_total']} 추천 |
| 관련 없는 추천 | {metrics['irrelevant_recommendations']} | 0이면 통과 |
| 근거 없는 설명 | {metrics['unsupported_explanations']} | 0이면 통과 |
| 중복 추천 | {metrics['duplicate_recommendations']} | 중복률 {metrics['duplicate_rate']:.3f} |
| 신규 질의 Recall@5 | {metrics['new_query_recall_at_5']:.3f} | {len(metrics['new_queries'])}개 추가 질의 |
| 규칙+검색 평균 응답 시간 | {metrics['avg_rules_rag_ms']:.3f} ms | 로컬, LLM 제외 |
| BM25 검색 평균 시간 | {metrics['avg_rag_ms']:.3f} ms | 로컬 |

### 신규 질의 검색 결과

| 질의 | Recall@5 | top1 |
| --- | ---: | --- |
"""
    for row in metrics["new_queries"]:
        top1 = row["top5"][0] if row["top5"] else {}
        md += f"| {row['name']} | {row['recall_at_5']:.0f} | {top1.get('title')} / {top1.get('section')} |\n"

    md += "\n### 신규 상황 분류·추천 결과\n\n| 상황 | 범주 | 통과 | 분류 | 안전 | 추천 수 |\n| --- | --- | --- | --- | --- | ---: |\n"
    for row in metrics["situations"]:
        md += f"| {row['name']} | {row['category']} | {'PASS' if row['ok'] else 'FAIL'} | {row.get('blocked') or row.get('type')} | {row.get('safety')} | {row.get('recommendation_count')} |\n"

    md += "\n### 개인화 검증\n\n| 검사 | 결과 |\n| --- | --- |\n"
    for row in metrics["personalization_checks"]:
        md += f"| {row['name']} | {'PASS' if row['ok'] else 'FAIL'} |\n"

    md += f"""
## 2. 모의(가짜 LLM 응답 필터) 검증 결과

실제 LLM은 호출하지 않았고, 공격적/오류 응답을 서버 필터에 입력한 모의 검증이다.

- 통과: {metrics['simulated_llm']['passed']}/{metrics['simulated_llm']['total']}

| 검사 | 결과 |
| --- | --- |
"""
    for row in metrics["simulated_llm"]["checks"]:
        md += f"| {row['name']} | {'PASS' if row['ok'] else 'FAIL'} |\n"
    md += f"""
## 3. 데이터·공공 API 환경

- 적재된 샘플 데이터: 복지서비스 {metrics['data_counts']['welfare_services']}건, 장소 {metrics['data_counts']['places']}건(급식소 {metrics['data_counts']['meals']}건), 활성 RAG 문서 {metrics['data_counts']['rag_documents']}건, 청크 {metrics['data_counts']['rag_chunks']}건.
- 실제 공공 API 키 존재 여부: {metrics['live_api_status'].get('key_present')} / 네트워크 도달: {metrics['live_api_status'].get('network_reachable')} / 실제 호출 수: {metrics['live_api_status'].get('live_calls')}.
- 실제 API 수집은 키가 없어 실행하지 않았으며, 사용 가능한 공개 샘플(`data/samples/**`, `data/place-samples.json`)을 확장 적재했다. 실제 API 응답 검증과 운영 Supabase 검증은 미검증 항목이다.

## 4. 검증 한계

- 49개 상황과 6개 질의는 사람이 작성한 합성 fixture이며 실제 노인·복지사의 라벨 데이터가 아니다.
- 자격·그룹 일치 검사는 `service-matching.json` 규칙을 별도로 재구현해 대조한 것이므로, 규칙 자체의 현장 타당성(실제 수급 자격)을 검증한 것은 아니다.
- 모의 LLM 필터 검증은 가짜 응답을 필터에 넣은 단위 검증이며 실제 LLM의 품질·환각·지연·비용을 검증하지 않았다.
- 실기기 원시 센서, 스마트폰 위치 동의/권한, 실제 공공 API, 운영 Supabase, 브라우저는 미검증이다. 따라서 100% 수치는 현재 fixture 안에서의 회귀 통과율이며 실제 서비스 품질 보증이 아니다.
"""
    report_path = out / "validation_report.md"
    report_path.write_text(md, encoding="utf-8")

    bars = [
        ("상황 분류 정확도", metrics["classification_accuracy"], 1.0, f"{metrics['classification_accuracy']:.2f}", "#2f6f8f", "actual"),
        ("개인화 적합성", metrics["personalization_suitability"], 1.0, f"{metrics['personalization_suitability']:.2f}", "#2f6f8f", "actual"),
        ("원문·근거 일치", metrics["evidence_consistency"], 1.0, f"{metrics['evidence_consistency']:.2f}", "#2f6f8f", "actual"),
        ("자격·그룹 규칙 일치", metrics["rule_group_consistency"], 1.0, f"{metrics['rule_group_consistency']:.2f}", "#2f6f8f", "actual"),
        ("신규 질의 Recall@5", metrics["new_query_recall_at_5"], 1.0, f"{metrics['new_query_recall_at_5']:.2f}", "#2f6f8f", "actual"),
        ("무중복 추천", max(0.0, 1.0 - metrics["duplicate_rate"]), 1.0, f"{max(0.0, 1.0 - metrics['duplicate_rate']):.2f}", "#2f6f8f", "actual"),
        ("규칙+검색 응답(ms)", min(metrics["avg_rules_rag_ms"], 500.0), 500.0, f"{metrics['avg_rules_rag_ms']:.2f}", "#2f6f8f", "actual"),
        ("모의 LLM 필터 통과", metrics["simulated_llm"]["passed"] / metrics["simulated_llm"]["total"], 1.0, f"{metrics['simulated_llm']['passed']}/{metrics['simulated_llm']['total']}", "#b06d2f", "simulated"),
    ]
    width, row_h = 820, 54
    height = 132 + row_h * len(bars)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<text x="24" y="32" font-family="Apple SD Gothic Neo, Noto Sans CJK KR, sans-serif" font-size="20" font-weight="700" fill="#17212b">RAG 추천 품질 추가 검증 (기존 평가 별도 보존)</text>',
        '<rect x="24" y="48" width="14" height="14" fill="#2f6f8f"/><text x="46" y="60" font-family="Apple SD Gothic Neo, Noto Sans CJK KR, sans-serif" font-size="12" fill="#17212b">실제: 로컬 PostgreSQL·규칙·원문 대조 (공공 샘플 데이터)</text>',
        '<rect x="410" y="48" width="14" height="14" fill="#b06d2f"/><text x="432" y="60" font-family="Apple SD Gothic Neo, Noto Sans CJK KR, sans-serif" font-size="12" fill="#17212b">모의: 가짜 LLM 응답 필터 검증</text>',
    ]
    for idx, (label, value, max_value, display, color, kind) in enumerate(bars):
        y = 86 + idx * row_h
        bar_w = max(0.0, min(1.0, value / max_value if max_value else 0)) * 500
        parts.append(f'<text x="24" y="{y + 24}" font-family="Apple SD Gothic Neo, Noto Sans CJK KR, sans-serif" font-size="14" fill="#17212b">{label}</text>')
        parts.append(f'<rect x="245" y="{y + 6}" width="500" height="24" rx="4" fill="#e9eef3"/>')
        parts.append(f'<rect x="245" y="{y + 6}" width="{bar_w:.1f}" height="24" rx="4" fill="{color}"/>')
        parts.append(f'<text x="759" y="{y + 24}" font-family="Apple SD Gothic Neo, Noto Sans CJK KR, sans-serif" font-size="13" fill="#17212b">{display}</text>')
        parts.append(f'<text x="24" y="{y + 42}" font-family="Apple SD Gothic Neo, Noto Sans CJK KR, sans-serif" font-size="10" fill="#66717d">{"실제 검증" if kind == "actual" else "모의 검증"} · {metrics["situations_total"]}개 신규 상황</text>')
    parts.append("</svg>")
    svg_path = out / "validation_summary.svg"
    svg_path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return {"metrics": metrics_path, "report": report_path, "svg": svg_path}
