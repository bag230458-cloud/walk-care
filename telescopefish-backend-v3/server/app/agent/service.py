from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from typing import Any

from psycopg.types.json import Jsonb

from app.agent import classify as classify_module
from app.agent import config as agent_config
from app.agent import llm, match as match_module
from app.core.access import check_elder
from app.core.errors import ApiError
from app.core.time import iso
from app.elders import service as elders_service
from app.rag import service as rag_service
from app.welfare import service as welfare_service

NOTE_FALLBACK = "설명 없이 규칙으로 고른 결과입니다"


def quote_from_hit(hit: dict[str, Any]) -> dict[str, Any] | None:
    content = hit.get("content")
    if not isinstance(content, str) or not content.strip():
        return None
    quote = content[:200]
    if not quote.strip():
        return None
    return {
        "quote": quote,
        "chunk_id": hit.get("chunk_id"),
        "document_id": hit.get("document_id"),
        "section": hit.get("section"),
        "source": hit.get("source"),
        "service_id": hit.get("service_id"),
        "place_id": hit.get("place_id"),
        "fetched_at": hit.get("fetched_at"),
    }


def _quotes_for_hits(
    hits: list[dict[str, Any]], *, service_id: str | None = None, place_id: int | None = None
) -> list[dict[str, Any]]:
    quotes: list[dict[str, Any]] = []
    seen_quotes: set[str] = set()
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        if service_id is not None and hit.get("service_id") != service_id:
            continue
        if place_id is not None and hit.get("place_id") != place_id:
            continue
        quote = quote_from_hit(hit)
        if quote is None or quote["quote"] in seen_quotes:
            continue
        seen_quotes.add(quote["quote"])
        quotes.append(quote)
        if len(quotes) >= 3:
            break
    return quotes


def _direct_evidence_hits(conn: Any, *, service_id: str | None = None, place_id: int | None = None) -> list[dict[str, Any]]:
    if service_id is not None:
        where, params = "d.service_id = %s", [service_id]
    elif place_id is not None:
        where, params = "d.place_id = %s", [place_id]
    else:
        return []
    rows = conn.execute(
        f"""
        SELECT c.id AS chunk_id, c.document_id, c.ordinal, c.content,
               d.source, d.service_id, d.place_id, d.section, d.title,
               d.content_hash, d.document_version, d.cache, d.fetched_at
        FROM rag_chunks c JOIN rag_documents d ON d.id = c.document_id
        WHERE d.active AND {where}
        ORDER BY d.id, c.ordinal
        LIMIT 3
        """,
        tuple(params),
    ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["fetched_at"] = iso(item.get("fetched_at")) if item.get("fetched_at") else None
        out.append(item)
    return out


def _attach_quotes_to_recommendations(
    conn: Any, query: str, hits: list[dict[str, Any]], recommendations: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    enriched = [dict(hit) for hit in hits if isinstance(hit, dict)]
    if not enriched:
        for rec in recommendations:
            if isinstance(rec, dict):
                rec["quotes"] = []
        return []
    seen_chunks = {hit.get("chunk_id") for hit in enriched}
    for rec in recommendations:
        if not isinstance(rec, dict):
            continue
        service_id = rec.get("service_id")
        place_id = rec.get("place_id")
        matching = [
            hit for hit in enriched
            if (service_id is not None and hit.get("service_id") == service_id)
            or (place_id is not None and hit.get("place_id") == place_id)
        ]
        if not _quotes_for_hits(matching, service_id=service_id, place_id=place_id):
            extra: list[dict[str, Any]] = []
            if query:
                try:
                    extra = rag_service.retrieve(
                        conn, query, service_ids=[service_id] if service_id is not None else None,
                        place_ids=[place_id] if place_id is not None else None, top_k=3,
                    )
                except Exception:
                    extra = []
            if not extra:
                extra = _direct_evidence_hits(conn, service_id=service_id, place_id=place_id)
            for hit in extra:
                if hit.get("chunk_id") not in seen_chunks:
                    seen_chunks.add(hit.get("chunk_id"))
                    enriched.append(hit)
        rec["quotes"] = _quotes_for_hits(enriched, service_id=service_id, place_id=place_id)
    return enriched


def _num(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _fetch_case_elder(conn: Any, case_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, e.alias, e.birth_year, e.dong, e.lat, e.lng, e.region_code,
               e.virtual_history, e.is_demo, e.worker_id, e.user_id
        FROM cases c
        JOIN elders e ON e.id = c.elder_id
        WHERE c.id = %s
        """,
        (case_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "케이스를 찾을 수 없습니다")
    return row


def _load_inputs(conn: Any, case: dict[str, Any]) -> dict[str, Any]:
    elder_id = case["elder_id"]
    source = elders_service.selected_source(conn, elder_id)
    collection = elders_service.collection_status(conn, elder_id)
    score = None
    if source is not None:
        score = conn.execute(
            "SELECT trend, change_date FROM care_scores "
            "WHERE elder_id = %s AND source = %s ORDER BY computed_at DESC, id DESC LIMIT 1",
            (elder_id, source),
        ).fetchone()
    baseline = None
    if source is not None:
        baseline = conn.execute(
            "SELECT median FROM baselines "
            "WHERE elder_id = %s AND source = %s AND metric = 'steps' "
            "ORDER BY as_of DESC, updated_at DESC LIMIT 1",
            (elder_id, source),
        ).fetchone()
    days: list[dict[str, Any]] = []
    if source is not None:
        rows = conn.execute(
            """
            SELECT date, steps, gait_changed, still_max_min, stance_diff_pct,
                   stride_cv_pct, heel_to_ball_ms
            FROM daily_metrics
            WHERE elder_id = %s AND source = %s AND valid = true
            ORDER BY date DESC
            LIMIT 42
            """,
            (elder_id, source),
        ).fetchall()
        days = [
            {
                "date": row["date"].isoformat() if hasattr(row["date"], "isoformat") else str(row["date"]),
                "steps": _num(row["steps"]),
                "gait_changed": row["gait_changed"],
                "still_max_min": _num(row["still_max_min"]),
                "stance_diff_pct": _num(row["stance_diff_pct"]),
                "stride_cv_pct": _num(row["stride_cv_pct"]),
                "heel_to_ball_ms": _num(row["heel_to_ball_ms"]),
            }
            for row in reversed(rows)
        ]
    facts = dict(agent_config.DEFAULT_FACTS)
    confirmed_context = {key: "unknown" for key in agent_config.EXTENDED_FACTS}
    if isinstance(case.get("facts"), dict):
        for key in facts:
            value = case["facts"].get(key, "unknown")
            facts[key] = value if value in ("yes", "no", "unknown") else "unknown"
        for key in confirmed_context:
            value = case["facts"].get(key, "unknown")
            confirmed_context[key] = value if value in ("yes", "no", "unknown") else "unknown"
    # Elder/guardian/worker-confirmed reports feed the recommendation context.
    reports = conn.execute(
        "SELECT DISTINCT ON (kind) kind FROM elder_reports "
        "WHERE elder_id = %s AND created_at >= now() - interval '28 days' "
        "ORDER BY kind, created_at DESC, id DESC",
        (elder_id,),
    ).fetchall()
    report_kinds = {row["kind"] for row in reports}
    if "no_meal" in report_kinds and confirmed_context["meal_difficulty"] == "unknown":
        confirmed_context["meal_difficulty"] = "yes"
    if "lonely" in report_kinds and confirmed_context["loneliness"] == "unknown":
        confirmed_context["loneliness"] = "yes"
    virtual_history = list(case.get("virtual_history")) if isinstance(case.get("virtual_history"), list) else []
    links = conn.execute(
        "SELECT sl.service_id, sl.place_id, sl.status, sl.requested_at, "
        "       ws.name AS service_name, p.name AS place_name "
        "FROM service_links sl JOIN cases c ON c.id = sl.case_id "
        "LEFT JOIN welfare_services ws ON ws.service_id = sl.service_id "
        "LEFT JOIN places p ON p.id = sl.place_id "
        "WHERE c.elder_id = %s AND (sl.status IN ('linked', 'applied') OR sl.requested_at IS NOT NULL)",
        (elder_id,),
    ).fetchall()
    existing_names = {
        str(item.get("name")) for item in virtual_history if isinstance(item, dict) and item.get("name")
    }
    for row in links:
        name = row.get("service_name") or row.get("place_name")
        if name and name not in existing_names:
            virtual_history.append({"name": name, "status": "using", "service_id": row.get("service_id")})
            existing_names.add(name)
    return {
        "collection_status": collection,
        "trend": score["trend"] if score else None,
        "change_date": score["change_date"].isoformat() if score and score.get("change_date") else None,
        "baseline_steps": _num(baseline["median"]) if baseline else None,
        "days": days,
        "virtual_history": virtual_history,
        "facts": facts,
        "confirmed_context": confirmed_context,
        "need_type": case.get("need_type"),
        "source": source,
    }


def _candidate_rule_ids(classification: dict[str, Any], rules: dict) -> list[str]:
    if classification.get("blocked") or classification.get("type") not in (rules.get("types") or {}):
        return []
    type_rule = rules["types"][classification["type"]]
    ids = []
    if classification.get("safety"):
        ids.extend(rules.get("safety_services") or [])
    ids.extend(type_rule.get("services") or [])
    return list(dict.fromkeys(ids))


def _run_tools(conn: Any, elder: dict[str, Any], classification: dict[str, Any], rules: dict) -> dict[str, Any]:
    rule_ids = _candidate_rule_ids(classification, rules)
    if not rule_ids:
        return {"catalog": {"services": {}, "places": []}, "tool_calls": [], "rule_ids": [], "fetched": {}}
    services_list = welfare_service.search_services(
        conn, region_code=elder.get("region_code"), target="노인", limit=200
    )
    service_map = {item["service_id"]: item for item in services_list}
    details: dict[str, dict[str, Any]] = {}
    fetched: dict[str, str | None] = {}
    for service_id in rule_ids:
        if service_id not in service_map:
            continue
        detail = welfare_service.get_service(conn, service_id)
        if detail is not None:
            details[service_id] = detail
            fetched[service_id] = detail.get("fetched_at")
    places = welfare_service.search_places(
        conn,
        lat=float(elder["lat"]) if elder.get("lat") is not None else None,
        lng=float(elder["lng"]) if elder.get("lng") is not None else None,
        radius_m=3000,
        types=["facility", "meal"],
    )
    service_meta = welfare_service.cache_meta(conn, ["central", "local"])
    place_meta = welfare_service.cache_meta(conn, ["facility", "meal"])
    tool_calls = [
        {"tool": "search_welfare_services", "result_count": len(services_list), "fetched_at": service_meta.get("fetched_at")},
        {"tool": "get_service_detail", "result_count": len(details)},
        {"tool": "search_nearby_places", "result_count": len(places), "fetched_at": place_meta.get("fetched_at")},
    ]
    return {
        "catalog": {"services": details, "places": places},
        "tool_calls": tool_calls,
        "rule_ids": rule_ids,
        "fetched": fetched,
    }


def _rag_query(classification: dict[str, Any], rules: dict, question: str | None) -> str:
    type_rule = (rules.get("types") or {}).get(classification.get("type"), {})
    parts = [
        classification.get("label"),
        classification.get("direction"),
        type_rule.get("label"),
        type_rule.get("direction"),
        question,
    ]
    text = " ".join(str(part) for part in parts if part)
    return text.strip() or "돌봄 복지 서비스"


def _input_hash(
    inputs: dict[str, Any],
    classification: dict[str, Any],
    match_result: dict[str, Any],
    rules: dict,
    corpus_hash: str,
    fetched: dict[str, str | None],
) -> str:
    payload = {
        "inputs": inputs,
        "classification": classification,
        "facts": inputs.get("facts"),
        "need_type": inputs.get("need_type"),
        "rules_version": rules.get("version"),
        "corpus_hash": corpus_hash,
        "fetched": fetched,
        "recommendations": [
            {k: rec.get(k) for k in ("kind", "service_id", "place_id", "group", "cited_from")}
            for rec in match_result.get("recommendations", [])
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _empty_sources(conn: Any) -> list[dict[str, Any]]:
    meta = welfare_service.cache_meta(conn, ["central", "local", "facility", "meal", "weather"])
    return [
        {
            "name": "민간 자원",
            "text": "중구 어르신 대상 0건(자원정보서비스)",
            "fetched_at": meta.get("fetched_at"),
        }
    ]


def _format_run(row: dict[str, Any], *, empty_sources: list[dict[str, Any]], note: str | None = None) -> dict[str, Any]:
    classification = row["classification"] or {}
    return {
        "run_id": row["id"],
        "answer": row["answer"],
        "llm": row["llm"],
        "note": note if row["llm"] != "ok" else None,
        "classification": classification,
        "confirmed_context": classification.get("confirmed_context") or {},
        "existing_service_guidance": classification.get("existing_service_guidance") or [],
        "facts": row["facts"],
        "recommendations": row["recommendations"] or [],
        "unconfirmed": row["unconfirmed"] or [],
        "tool_calls": row["tool_calls"] or [],
        "empty_sources": empty_sources,
    }


def _caregiver_note(conn: Any, case_id: int) -> str | None:
    row = conn.execute(
        "SELECT note FROM checkins WHERE case_id = %s AND note IS NOT NULL "
        "ORDER BY COALESCE(answered_at, sent_at) DESC, id DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    return row["note"] if row else None


def _filter_llm_result(
    data: dict[str, Any],
    recommendations: list[dict[str, Any]],
    candidate_ids: set[str],
    allowed_chunk_ids: set[Any],
    base_questions: list[str],
    allowed_chunks_by_service: dict[str, set[Any]] | None = None,
) -> tuple[dict[str, Any] | None, list[str], dict[str, Any] | None]:
    if data.get("cited_chunk_ids") is not None:
        if any(cid not in allowed_chunk_ids for cid in data["cited_chunk_ids"]):
            return None, base_questions, None
    if data.get("citations") is not None:
        citations = data["citations"]
        if not isinstance(citations, dict):
            return None, base_questions, None
        for service_id, chunk_ids in citations.items():
            if service_id not in candidate_ids or not isinstance(chunk_ids, list):
                return None, base_questions, None
            allowed_for_service = (allowed_chunks_by_service or {}).get(service_id, set())
            if any(cid not in allowed_for_service for cid in chunk_ids):
                return None, base_questions, None
    reasons: dict[str, str] = {}
    for key, value in (data.get("reasons") or {}).items():
        if key not in candidate_ids:
            continue
        filtered = agent_config.filter_banned_sentences(value)
        if filtered:
            reasons[key] = filtered
    summaries: dict[str, str] = {}
    for key, value in (data.get("summaries") or {}).items():
        if key not in candidate_ids:
            continue
        filtered = agent_config.filter_banned_sentences(value)
        if filtered:
            summaries[key] = filtered
    answer = agent_config.filter_banned_sentences(data.get("answer"))
    questions: list[str] = list(base_questions)
    for question in data.get("questions") or []:
        filtered = agent_config.filter_banned_sentences(question)
        if filtered and filtered not in questions:
            questions.append(filtered)
    questions = questions[:4]
    cleaned = {"answer": answer, "reasons": reasons, "summaries": summaries, "questions": questions}
    for rec in recommendations:
        if rec.get("kind") == "service":
            service_id = rec.get("service_id")
            if service_id in reasons:
                rec["reason"] = reasons[service_id]
            if service_id in summaries:
                rec["summary"] = summaries[service_id]
    return cleaned, questions, {"answer": answer, "reasons": reasons, "summaries": summaries}


def agent_ask(
    conn: Any,
    user: dict[str, Any],
    case_id: int,
    question: str | None = None,
    *,
    allow_llm: bool = True,
) -> dict[str, Any]:
    if question is not None:
        question = question.strip() or None
    if question is not None and len(question) > 200:
        raise ApiError("VALIDATION", "질문은 200자까지 입력할 수 있습니다", {"field": "question"})
    if agent_config.has_phone_or_rrn(question):
        raise ApiError("VALIDATION", "이름과 연락처는 적지 마세요", {"field": "question"})

    case = _fetch_case_elder(conn, case_id)
    check_elder(conn, user, case["elder_id"], log=True)
    if case["status"] == "closed":
        raise ApiError("CONFLICT", "종결한 케이스입니다")

    rules = agent_config.load_rules()
    inputs = _load_inputs(conn, case)
    classification = classify_module.classify(inputs, rules)
    tools = _run_tools(conn, case, classification, rules) if not classification.get("blocked") and classification.get("type") else {
        "catalog": {"services": {}, "places": []}, "tool_calls": [], "rule_ids": [], "fetched": {}
    }
    match_result = match_module.match(
        classification,
        inputs["facts"],
        inputs["need_type"],
        inputs["virtual_history"],
        tools["catalog"],
        rules,
    )
    classification = match_result["classification"]
    rule_ids = tools["rule_ids"]
    scope_ids = [sid for sid in rule_ids if sid in tools["catalog"]["services"]] or rule_ids
    corpus_hash_value = rag_service.corpus_hash(conn, service_ids=scope_ids)
    input_hash = _input_hash(
        inputs,
        classification,
        match_result,
        rules,
        corpus_hash_value,
        tools.get("fetched") or {},
    )
    empty_sources = _empty_sources(conn)

    if question is None:
        last = conn.execute(
            "SELECT * FROM agent_runs WHERE case_id = %s ORDER BY created_at DESC, id DESC LIMIT 1",
            (case_id,),
        ).fetchone()
        if last is not None and last.get("question") is None and last.get("llm") == "ok" and last.get("input_hash") == input_hash:
            return _format_run(last, empty_sources=empty_sources)

    sanitized_question = agent_config.mask_sensitive(question)
    query = _rag_query(classification, rules, sanitized_question)
    hits = rag_service.retrieve(conn, query, service_ids=scope_ids, top_k=8) if scope_ids else []
    hits = _attach_quotes_to_recommendations(conn, query, hits, match_result["recommendations"])
    allowed_chunk_ids = {hit["chunk_id"] for hit in hits}
    allowed_chunks_by_service: dict[str, set[Any]] = {}
    for hit in hits:
        if hit.get("service_id") is not None:
            allowed_chunks_by_service.setdefault(hit["service_id"], set()).add(hit["chunk_id"])

    candidates_for_llm = [
        {
            "id": rec["service_id"],
            "name": rec.get("name"),
            "summary": rec.get("summary"),
            "group": rec.get("group"),
            "group_reason": rec.get("group_reason"),
        }
        for rec in match_result["recommendations"]
        if rec.get("kind") == "service" and rec.get("group") in ("first", "check")
    ]
    candidate_ids = {item["id"] for item in candidates_for_llm}
    llm_status = "skipped"
    llm_data: dict[str, Any] | None = None
    if allow_llm and hits and candidates_for_llm and not classification.get("blocked") and classification.get("type"):
        context = {
            "alias": case.get("alias"),
            "age_band": agent_config.age_band(case.get("birth_year")),
            "dong": case.get("dong"),
            "classification": classification,
            "facts": inputs["facts"],
            "confirmed_context": inputs.get("confirmed_context") or {},
            "virtual_history": inputs["virtual_history"],
            "candidates": candidates_for_llm,
            "chunks": [
                {
                    "chunk_id": hit["chunk_id"],
                    "service_id": hit["service_id"],
                    "section": hit["section"],
                    "content": hit["content"],
                }
                for hit in hits
            ],
            "question": sanitized_question,
            "caregiver_note": _caregiver_note(conn, case_id),
        }
        llm_result = llm.generate_answer(context)
        llm_status = llm_result.get("status") or "invalid"
        if llm_status == "ok":
            cleaned, questions, validated = _filter_llm_result(
                llm_result.get("data") or {},
                match_result["recommendations"],
                candidate_ids,
                allowed_chunk_ids,
                classification.get("questions") or [],
                allowed_chunks_by_service=allowed_chunks_by_service,
            )
            if cleaned is None:
                llm_status = "invalid"
                classification["questions"] = list(classification.get("questions") or [])
            else:
                classification["questions"] = questions
                llm_data = validated
        else:
            classification["questions"] = list(classification.get("questions") or [])

    answer = llm_data.get("answer") if llm_status == "ok" and llm_data else None
    note = None if llm_status == "ok" else NOTE_FALLBACK
    recommendations = [
        rec
        for rec in match_result["recommendations"]
        if (rec.get("service_id") is not None or rec.get("place_id") is not None) and rec.get("cited_from")
    ]
    row = conn.execute(
        """
        INSERT INTO agent_runs(
            case_id, requested_by, question, answer, recommendations, unconfirmed,
            tool_calls, model, classification, facts, llm, input_hash
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            case_id, user["id"], question, answer, Jsonb(recommendations),
            Jsonb(match_result["unconfirmed"]), Jsonb(tools["tool_calls"]),
            agent_config.llm_settings()["model"] or None, Jsonb(classification),
            Jsonb(inputs["facts"]), llm_status, input_hash,
        ),
    ).fetchone()
    rag_service.store_retrieval(conn, row["id"], query, hits, corpus_hash_value)
    from app.recommendations import service as recommendations_service

    recommendations_service.sync_run_items(conn, row["id"])
    return _format_run(row, empty_sources=empty_sources, note=note)


def reclassify(conn: Any, case_id: int, facts: dict[str, Any], need_type: str | None) -> dict[str, Any] | None:
    allowed_keys = {"ltc_grade", "lives_alone", "low_income", *agent_config.EXTENDED_FACTS}
    if not isinstance(facts, dict) or not {"ltc_grade", "lives_alone", "low_income"} <= set(facts):
        raise ApiError("VALIDATION", "facts 값이 올바르지 않습니다", {"field": "facts"})
    if any(key not in allowed_keys or value not in ("yes", "no", "unknown") for key, value in facts.items()):
        raise ApiError("VALIDATION", "facts 값이 올바르지 않습니다", {"field": "facts"})
    rules = agent_config.load_rules()
    if need_type is not None and need_type not in (rules.get("types") or {}):
        raise ApiError("VALIDATION", "need_type 값이 올바르지 않습니다", {"field": "need_type"})

    conn.execute(
        "UPDATE cases SET facts = %s, need_type = %s WHERE id = %s",
        (Jsonb(facts), need_type, case_id),
    )
    last = conn.execute(
        "SELECT * FROM agent_runs WHERE case_id = %s ORDER BY created_at DESC, id DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    if last is None:
        return None

    case = _fetch_case_elder(conn, case_id)
    case["facts"] = facts
    case["need_type"] = need_type
    inputs = _load_inputs(conn, case)
    inputs["need_type"] = need_type
    classification = classify_module.classify(inputs, rules)
    tools = _run_tools(conn, case, classification, rules) if not classification.get("blocked") and classification.get("type") else {
        "catalog": {"services": {}, "places": []}, "tool_calls": [], "rule_ids": [], "fetched": {}
    }
    match_result = match_module.match(classification, facts, need_type, inputs["virtual_history"], tools["catalog"], rules)
    new_classification = match_result["classification"]
    # Reuse stored retrieval hits and ensure each candidate still has 1~3 exact quotes.
    retrieval = conn.execute(
        "SELECT query, hits FROM rag_retrievals WHERE agent_run_id = %s ORDER BY retrieved_at DESC, id DESC LIMIT 1",
        (last["id"],),
    ).fetchone()
    query_text = retrieval["query"] if retrieval else _rag_query(classification, rules, None)
    base_hits = retrieval["hits"] if retrieval and isinstance(retrieval["hits"], list) else []
    hits = _attach_quotes_to_recommendations(conn, query_text or "", base_hits, match_result["recommendations"])

    previous_reasons: dict[str, str] = {}
    previous_summaries: dict[str, str] = {}
    for rec in last.get("recommendations") or []:
        if rec.get("kind") == "service":
            if rec.get("reason"):
                previous_reasons[rec["service_id"]] = rec["reason"]
            if rec.get("summary"):
                previous_summaries[rec["service_id"]] = rec["summary"]
    for rec in match_result["recommendations"]:
        if rec.get("kind") == "service":
            sid = rec.get("service_id")
            if sid in previous_reasons and last.get("llm") == "ok":
                rec["reason"] = previous_reasons[sid]
            if sid in previous_summaries and last.get("llm") == "ok":
                rec["summary"] = previous_summaries[sid]

    direction_changed = (last.get("classification") or {}).get("type") != new_classification.get("type")
    answer = None if direction_changed else last.get("answer")
    llm_status = "skipped" if direction_changed else last.get("llm")
    if llm_status != "ok":
        answer = None

    updated = conn.execute(
        """
        UPDATE agent_runs SET
            answer = %s,
            recommendations = %s,
            unconfirmed = %s,
            tool_calls = %s,
            classification = %s,
            facts = %s,
            llm = %s
        WHERE id = %s
        RETURNING *
        """,
        (
            answer, Jsonb(match_result["recommendations"]), Jsonb(match_result["unconfirmed"]),
            Jsonb(tools["tool_calls"]), Jsonb(new_classification), Jsonb(facts),
            llm_status, last["id"],
        ),
    ).fetchone()
    from app.recommendations import service as recommendations_service

    recommendations_service.sync_run_items(conn, last["id"], new_revision=True)
    return _format_run(updated, empty_sources=_empty_sources(conn))
