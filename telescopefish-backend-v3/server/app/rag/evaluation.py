from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from app.agent import classify as classify_module
from app.agent import config as agent_config
from app.agent import match as match_module
from app.rag import chunker, service as rag_service
from app.welfare import service as welfare_service

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "rag"


def _expected_match(hit: dict[str, Any], expected: dict[str, Any]) -> bool:
    if expected.get("service_id") is not None and hit.get("service_id") != expected.get("service_id"):
        return False
    if expected.get("title") is not None and hit.get("title") != expected.get("title"):
        return False
    return hit.get("section") == expected.get("section")


def _catalog_for(conn: Any, classification: dict[str, Any], rules: dict) -> dict[str, Any]:
    if classification.get("blocked") or classification.get("type") not in (rules.get("types") or {}):
        return {"services": {}, "places": []}
    type_rule = rules["types"][classification["type"]]
    ids = list(dict.fromkeys([*(rules.get("safety_services") or [] if classification.get("safety") else []), *(type_rule.get("services") or [])]))
    services = {sid: welfare_service.get_service(conn, sid) for sid in ids}
    services = {sid: item for sid, item in services.items() if item is not None}
    places = welfare_service.search_places(conn, lat=37.56842, lng=127.0208, radius_m=3000, types=["facility", "meal"])
    return {"services": services, "places": places}


def evaluate(conn: Any) -> dict[str, Any]:
    rules = agent_config.load_rules()
    scenarios = json.loads((FIXTURE_DIR / "scenarios.json").read_text(encoding="utf-8"))
    queries = json.loads((FIXTURE_DIR / "expected_queries.json").read_text(encoding="utf-8"))

    suitability_hits = 0
    total_cases = 0
    total_recommendations = 0
    duplicate_keys = 0
    evidence_ok = 0
    timings: list[float] = []
    scenario_rows: list[dict[str, Any]] = []

    for scenario in scenarios["scenarios"]:
        inputs = scenario["inputs"]
        started = time.perf_counter()
        classification = classify_module.classify(inputs, rules)
        catalog = _catalog_for(conn, classification, rules)
        matched = match_module.match(
            classification, inputs.get("facts"), inputs.get("need_type"),
            inputs.get("virtual_history") or [], catalog, rules,
        )
        recs = matched["recommendations"]
        type_rule = (rules.get("types") or {}).get(classification.get("type"), {})
        query = " ".join(
            str(part) for part in [classification.get("label"), classification.get("direction"), type_rule.get("label")]
            if part
        ) or "돌봄 복지 서비스"
        scope_ids = [sid for sid in catalog.get("services", {})] if catalog.get("services") else []
        hits = rag_service.retrieve(conn, query, service_ids=scope_ids, top_k=8) if scope_ids else []
        timings.append((time.perf_counter() - started) * 1000.0)

        expected = scenario["expected"]
        ok = all(
            [
                classification.get("blocked") == expected.get("blocked"),
                classification.get("measured") == expected.get("measured"),
                classification.get("type") == expected.get("type"),
                bool(classification.get("safety")) == bool(expected.get("safety")),
            ]
        )
        total_cases += 1
        suitability_hits += int(ok)
        ids = [r.get("service_id") or f"place:{r.get('place_id')}" for r in recs]
        duplicate_keys += len(ids) - len(set(ids))
        total_recommendations += len(recs)
        for rec in recs:
            cited = rec.get("cited_from") or {}
            identifier_ok = rec.get("service_id") is not None or rec.get("place_id") is not None
            source_ok = cited.get("tool") in ("get_service_detail", "search_welfare_services", "search_nearby_places") and cited.get("fetched_at") is not None
            evidence_ok += int(identifier_ok and source_ok)
        scenario_rows.append(
            {
                "name": scenario["name"],
                "label": scenario["label"],
                "ok": ok,
                "blocked": classification.get("blocked"),
                "measured": classification.get("measured"),
                "type": classification.get("type"),
                "safety": classification.get("safety"),
                "recommendation_count": len(recs),
                "evidence_chunks": len(hits),
                "groups": {r.get("service_id") or r.get("name"): r.get("group") for r in recs},
                "signals": classification.get("signals"),
            }
        )

    for case in scenarios.get("recommendation_cases", []):
        classification = {
            "type": case["direction"],
            "measured": case["direction"],
            "label": rules["types"][case["direction"]]["label"],
            "direction": rules["types"][case["direction"]]["direction"],
            "safety": bool(case.get("safety")),
            "agrees": True,
            "rules_version": rules.get("version"),
            "blocked": None,
            "signals": [],
            "questions": [],
        }
        catalog = _catalog_for(conn, classification, rules)
        matched = match_module.match(
            classification, case.get("facts"), case.get("need_type"),
            case.get("virtual_history") or [], catalog, rules,
        )
        groups = {r.get("service_id"): r.get("group") for r in matched["recommendations"] if r.get("service_id")}
        ok = all(groups.get(sid) == group for sid, group in case["expect_group"].items())
        total_cases += 1
        suitability_hits += int(ok)
        ids = [r.get("service_id") or f"place:{r.get('place_id')}" for r in matched["recommendations"]]
        duplicate_keys += len(ids) - len(set(ids))
        total_recommendations += len(ids)
        for rec in matched["recommendations"]:
            cited = rec.get("cited_from") or {}
            identifier_ok = rec.get("service_id") is not None or rec.get("place_id") is not None
            source_ok = cited.get("tool") in ("get_service_detail", "search_welfare_services", "search_nearby_places") and cited.get("fetched_at") is not None
            evidence_ok += int(identifier_ok and source_ok)
        scenario_rows.append(
            {
                "name": case["name"], "ok": ok, "groups": groups,
                "recommendation_count": len(ids),
            }
        )

    recall_rows = []
    all_hits = []
    rag_timings: list[float] = []
    for item in queries["queries"]:
        started = time.perf_counter()
        hits = rag_service.retrieve(conn, item["query"], top_k=8)
        rag_timings.append((time.perf_counter() - started) * 1000.0)
        top5 = hits[:5]
        matched = any(any(_expected_match(hit, exp) for exp in item["expected"]) for hit in top5)
        recall_rows.append(
            {
                "name": item["name"],
                "query": item["query"],
                "recall_at_5": 1.0 if matched else 0.0,
                "top5": [
                    {"title": h.get("title"), "service_id": h.get("service_id"), "place_id": h.get("place_id"),
                     "section": h.get("section"), "score": h.get("score")}
                    for h in top5
                ],
            }
        )
        all_hits.append({"name": item["name"], "hits": len(hits)})

    recall = sum(row["recall_at_5"] for row in recall_rows) / len(recall_rows)
    suitability = suitability_hits / total_cases if total_cases else 0.0
    evidence_consistency = evidence_ok / total_recommendations if total_recommendations else 1.0
    duplicate_rate = duplicate_keys / total_recommendations if total_recommendations else 0.0
    avg_rules_ms = sum(timings) / len(timings) if timings else 0.0
    avg_rag_ms = sum(rag_timings) / len(rag_timings) if rag_timings else 0.0
    return {
        "note": "독립 fixture 검증 결과. 실제 외부 LLM/공공 API 호출과 실기기 응답 시간은 포함하지 않는다.",
        "retriever_version": rag_service.RETRIEVER_VERSION,
        "chunker_version": chunker.CHUNKER_VERSION,
        "tokenizer_version": chunker.TOKENIZER_VERSION,
        "search_accuracy_recall_at_5": recall,
        "recommendation_suitability": suitability,
        "suitability_passed": suitability_hits,
        "suitability_total": total_cases,
        "evidence_consistency": evidence_consistency,
        "evidence_ok": evidence_ok,
        "recommendation_total": total_recommendations,
        "duplicate_recommendation_rate": duplicate_rate,
        "duplicate_keys": duplicate_keys,
        "rules_and_rag_avg_ms": avg_rules_ms,
        "rag_retrieve_avg_ms": avg_rag_ms,
        "scenarios": scenario_rows,
        "queries": recall_rows,
    }


def write_report(metrics: dict[str, Any], output_dir: Path | None = None) -> dict[str, Path]:
    out = output_dir or (FIXTURE_DIR / "evaluation")
    out.mkdir(parents=True, exist_ok=True)
    metrics_path = out / "metrics.json"
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = f"""# RAG 검색·추천 독립 검증 결과

- 검색 정확도(Recall@5): **{metrics['search_accuracy_recall_at_5']:.2f}**
- 추천 적합성: **{metrics['recommendation_suitability']:.2f}** ({metrics['suitability_passed']}/{metrics['suitability_total']})
- 근거 일치율(cited_from 식별자): **{metrics['evidence_consistency']:.2f}** ({metrics['evidence_ok']}/{metrics['recommendation_total']})
- 중복 추천률: **{metrics['duplicate_recommendation_rate']:.2f}** (중복 {metrics['duplicate_keys']}건)
- 규칙+검색 평균 응답 시간(로컬): **{metrics['rules_and_rag_avg_ms']:.3f} ms**
- BM25 검색 평균 시간(로컬): **{metrics['rag_retrieve_avg_ms']:.3f} ms**

## 검색 질의 결과

| 질의 | Recall@5 | top1 |
| --- | ---: | --- |
"""
    for row in metrics["queries"]:
        top1 = row["top5"][0] if row["top5"] else {}
        report += f"| {row['name']} | {row['recall_at_5']:.0f} | {top1.get('title')} / {top1.get('section')} |\n"
    report += "\n## 시나리오 및 추천 규칙 검증\n\n| 이름 | 통과 | 분류 | 안전 | 추천 수 |\n| --- | --- | --- | --- | ---: |\n"
    for row in metrics["scenarios"]:
        report += f"| {row['name']} | {'PASS' if row['ok'] else 'FAIL'} | {row.get('blocked') or row.get('type')} | {row.get('safety', '-')} | {row.get('recommendation_count', 0)} |\n"
    report_path = out / "evaluation_report.md"
    report_path.write_text(report, encoding="utf-8")

    bars = [
        ("Recall@5", metrics["search_accuracy_recall_at_5"], 1.0, f"{metrics['search_accuracy_recall_at_5']:.2f}"),
        ("추천 적합성", metrics["recommendation_suitability"], 1.0, f"{metrics['recommendation_suitability']:.2f}"),
        ("근거 일치", metrics["evidence_consistency"], 1.0, f"{metrics['evidence_consistency']:.2f}"),
        ("중복 없음", 1.0 - metrics["duplicate_recommendation_rate"], 1.0, f"{1.0 - metrics['duplicate_recommendation_rate']:.2f}"),
        ("응답시간(ms)", min(metrics["rules_and_rag_avg_ms"], 500.0), 500.0, f"{metrics['rules_and_rag_avg_ms']:.2f}"),
    ]
    width, row_h = 760, 58
    height = 70 + row_h * len(bars)
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<text x="24" y="34" font-family="sans-serif" font-size="20" font-weight="700" fill="#17212b">RAG 검색·추천 독립 검증 요약</text>',
    ]
    for idx, (label, value, max_value, display) in enumerate(bars):
        y = 70 + idx * row_h
        bar_w = max(0.0, min(1.0, value / max_value if max_value else 0)) * 520
        parts.append(f'<text x="24" y="{y + 22}" font-family="sans-serif" font-size="14" fill="#17212b">{label}</text>')
        parts.append(f'<rect x="190" y="{y + 6}" width="520" height="24" rx="4" fill="#e9eef3"/>')
        parts.append(f'<rect x="190" y="{y + 6}" width="{bar_w:.1f}" height="24" rx="4" fill="#2f6f8f"/>')
        parts.append(f'<text x="724" y="{y + 23}" font-family="sans-serif" font-size="13" fill="#17212b">{display}</text>')
    parts.append("</svg>")
    svg_path = out / "evaluation_summary.svg"
    svg_path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return {"metrics": metrics_path, "report": report_path, "svg": svg_path}
