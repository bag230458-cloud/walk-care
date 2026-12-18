from __future__ import annotations

import json
import time
from datetime import date, timedelta

import httpx
import pytest
from psycopg.types.json import Jsonb

from app.agent import classify as classify_module
from app.agent import config as agent_config
from app.agent import llm, match as match_module, service as agent_service
from app.core.errors import ApiError
from app.welfare import service as welfare_service


def _worker(conn):
    return conn.execute("SELECT id, role, username, display_name FROM users WHERE username='worker1'").fetchone()


def _make_case(conn, elder_id, facts=None, need_type=None, status="escalated", closed=False):
    worker = _worker(conn)
    facts_json = facts or {"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "unknown"}
    closed_at = "now()" if closed else "NULL"
    row = conn.execute(
        f"INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, closed_at, outcome, facts, need_type) "
        f"VALUES (%s, 'sudden_drop', %s, %s, now(), {closed_at}, %s, %s, %s) RETURNING id",
        (elder_id, status, worker["id"], "stable" if closed else None, Jsonb(facts_json), need_type),
    ).fetchone()
    return row["id"]


def _seed_profile(conn, elder_id, days, *, trend="stable", change_date=None, baseline=4000, source="virtual"):
    conn.execute(
        "INSERT INTO care_scores(elder_id, source, computed_at, score, level, trend, change_date, weights_version) "
        "VALUES (%s, %s, now(), 70, 'watch', %s, %s, 'demo-1')",
        (elder_id, source, trend, change_date),
    )
    conn.execute(
        "INSERT INTO baselines(elder_id, source, metric, as_of, median, mad, n_valid_days, status) "
        "VALUES (%s, %s, 'steps', %s, %s, 300, %s, 'ready')",
        (elder_id, source, date.today(), baseline, max(5, len(days))),
    )
    start = date.today() - timedelta(days=len(days) - 1)
    for offset, day in enumerate(days):
        conn.execute(
            """
            INSERT INTO daily_metrics(
                elder_id, date, source, valid, steps, gait_changed, still_max_min,
                stance_diff_pct, stride_cv_pct, heel_to_ball_ms
            ) VALUES (%s, %s, %s, true, %s, %s, %s, %s, %s, %s)
            """,
            (
                elder_id, start + timedelta(days=offset), source,
                day.get("steps"), day.get("gait_changed"), day.get("still_max_min"),
                day.get("stance_diff_pct"), day.get("stride_cv_pct"), day.get("heel_to_ball_ms"),
            ),
        )


def _normal_days(count=28, *, steps=4000, gait_changed=False, still=95, stance=3.2, stride_cv=3.1, heel=118):
    return [
        {
            "steps": steps, "gait_changed": gait_changed, "still_max_min": still,
            "stance_diff_pct": stance, "stride_cv_pct": stride_cv, "heel_to_ball_ms": heel,
        }
        for _ in range(count)
    ]


def _loaded(conn):
    welfare_service.load_samples(conn)
    conn.commit()


def test_classify_rules_pure():
    rules = agent_config.load_rules()
    week = [3400, 3600, 3800, 4000, 4200, 4400, 4600]
    normal = [{"date": f"2026-11-{i+1:02d}", "steps": steps, "gait_changed": False,
               "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118}
              for i, steps in enumerate(week * 4)]
    b_days = normal + [
        {"date": "2026-12-03", "steps": 1900, "gait_changed": False, "still_max_min": 210,
         "stance_diff_pct": 4.8, "stride_cv_pct": 3.9, "heel_to_ball_ms": 130},
        {"date": "2026-12-04", "steps": 1850, "gait_changed": False, "still_max_min": 210,
         "stance_diff_pct": 4.8, "stride_cv_pct": 3.9, "heel_to_ball_ms": 130},
    ]
    result = classify_module.classify(
        {"collection_status": "virtual", "trend": "sudden_drop", "change_date": "2026-12-03",
         "baseline_steps": 4000, "days": b_days},
        rules,
    )
    assert result["measured"] == "outing"
    assert result["blocked"] is None
    assert next(s for s in result["signals"] if s["key"] == "steps")["period_label"] == "최근 2일"
    assert next(s for s in result["signals"] if s["key"] == "steps")["before"] == 4000
    assert next(s for s in result["signals"] if s["key"] == "steps")["after"] == 1875

    a_days = normal[:25] + [
        {"date": "2026-12-01", "steps": 1680, "gait_changed": True, "still_max_min": 210,
         "stance_diff_pct": 7.4, "stride_cv_pct": 4.8, "heel_to_ball_ms": 142}
    ]
    mobility = classify_module.classify(
        {"collection_status": "virtual", "trend": "sudden_drop", "change_date": "2026-11-29",
         "baseline_steps": 4000, "days": a_days}, rules)
    assert mobility["measured"] == "mobility"

    few = classify_module.classify({"collection_status": "virtual", "trend": "stable", "days": a_days[:4]}, rules)
    assert few["blocked"] == "few_days" and few["type"] is None
    no_signal = classify_module.classify({"collection_status": "stale", "trend": "stable", "days": b_days}, rules)
    assert no_signal["blocked"] == "no_signal" and no_signal["type"] is None
    unknown = classify_module.classify(
        {"collection_status": "virtual", "trend": "stable", "days": _normal_days(6, gait_changed=None)}, rules)
    assert unknown["measured"] is None and unknown["type"] is None


def test_agent_mobility_vs_outing_llm_context_and_storage(conn, monkeypatch):
    _loaded(conn)
    worker = _worker(conn)
    conn.execute("UPDATE elders SET lat = 37.561234, lng = 126.981234 WHERE id = 1")
    days_a = _normal_days(25) + [
        {"steps": 1680, "gait_changed": True, "still_max_min": 210, "stance_diff_pct": 7.4, "stride_cv_pct": 4.8, "heel_to_ball_ms": 142}
    ]
    days_d = _normal_days(28, gait_changed=False)
    _seed_profile(conn, 1, days_a, trend="sudden_drop", change_date=date.today().isoformat())
    _seed_profile(conn, 4, days_d, trend="gradual_decline")
    case_a = _make_case(conn, 1)
    case_d = _make_case(conn, 4)
    conn.execute(
        "INSERT INTO checkins(case_id, elder_id, target_user_id, sent_at, deadline_at, answered_at, result, note, requested_by) "
        "SELECT %s, 1, u.id, now(), now() + interval '30 seconds', now(), 'ok', %s, 'worker' FROM users u WHERE u.username='guardian2'",
        (case_a, "연락처 010-1234-5678 메모"),
    )
    conn.commit()

    captured = []

    def fake_transport(payload):
        captured.append(payload)
        user_text = payload["messages"][1]["content"]
        service_ids = [c["id"] for c in json.loads(user_text)["candidates"]]
        content = {
            "answer": "평소와 다른 걸음이 확인되어 먼저 안부를 묻고 집으로 찾아가는 지원을 확인합니다.",
            "reasons": {service_ids[0]: "확인된 근거를 바탕으로 설명합니다."},
            "summaries": {service_ids[0]: "요약 설명입니다."},
            "questions": ["식사는 어떻게 하시나요?"],
        }
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content, ensure_ascii=False)}}]}

    monkeypatch.setattr(llm, "TRANSPORT", fake_transport)

    result_a = agent_service.agent_ask(conn, worker, case_a)
    conn.commit()
    assert result_a["classification"]["type"] == "mobility"
    assert result_a["llm"] == "ok" and result_a["answer"]
    assert any(rec.get("service_id") == "WLF00003191" and rec["group"] == "excluded" for rec in result_a["recommendations"])
    assert all(rec.get("cited_from") for rec in result_a["recommendations"])
    assert "empty_sources" in result_a

    request_text = captured[-1]["messages"][1]["content"]
    request_json = json.loads(request_text)
    assert request_json["evidence_chunks"], "retrieved chunks must be in the LLM request"
    assert any(chunk["chunk_id"] for chunk in request_json["evidence_chunks"])
    assert request_json["candidates"]
    assert "37.561234" not in request_text and "126.981234" not in request_text
    assert "010-1234-5678" not in request_text
    assert "[가림]" in (request_json.get("caregiver_note") or "")
    assert "근거" in request_text or request_json["evidence_chunks"][0]["content"]

    result_d = agent_service.agent_ask(conn, worker, case_d)
    conn.commit()
    assert result_d["classification"]["type"] == "outing"
    first_ids_a = {r.get("service_id") for r in result_a["recommendations"] if r.get("service_id")}
    first_ids_d = {r.get("service_id") for r in result_d["recommendations"] if r.get("service_id")}
    assert first_ids_a != first_ids_d
    assert conn.execute("SELECT count(*) AS n FROM agent_runs WHERE case_id IN (%s, %s)", (case_a, case_d)).fetchone()["n"] == 2
    retrievals = conn.execute("SELECT hits FROM rag_retrievals ORDER BY id DESC LIMIT 1").fetchone()["hits"]
    assert retrievals and "chunk_id" in retrievals[0]


def test_agent_two_day_drop_signals_and_candidates(conn, monkeypatch):
    _loaded(conn)
    worker = _worker(conn)
    week = [3400, 3600, 3800, 4000, 4200, 4400, 4600]
    days = [
        {"steps": value, "gait_changed": False, "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118}
        for value in week * 4
    ]
    first_drop = date.today() - timedelta(days=1)
    days += [
        {"steps": 1900, "gait_changed": False, "still_max_min": 210, "stance_diff_pct": 4.8, "stride_cv_pct": 3.9, "heel_to_ball_ms": 130},
        {"steps": 1850, "gait_changed": False, "still_max_min": 210, "stance_diff_pct": 4.8, "stride_cv_pct": 3.9, "heel_to_ball_ms": 130},
    ]
    _seed_profile(conn, 2, days, trend="sudden_drop", change_date=first_drop.isoformat())
    case_id = _make_case(conn, 2)
    conn.commit()
    monkeypatch.setattr(llm, "TRANSPORT", None)
    result = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert result["classification"]["measured"] == "outing"
    assert result["classification"]["blocked"] is None
    steps_signal = next(s for s in result["classification"]["signals"] if s["key"] == "steps")
    assert steps_signal["period_label"] == "최근 2일"
    assert result["recommendations"]
    assert result["llm"] in ("skipped", "ok")


def test_match_facts_low_income_virtual_history_and_facilities(conn):
    _loaded(conn)
    rules = agent_config.load_rules()
    services = {sid: welfare_service.get_service(conn, sid) for sid in
                ["WLF00001093", "WLF00003191", "WLF00003248", "WLF00000103", "WLF00002518", "WLF00001155"]}
    services = {k: v for k, v in services.items() if v is not None}
    places = [
        {"kind": "facility", "place_id": 1, "name": "재가시설", "distance_m": 500.0, "fetched_at": "x",
         "extra": {"kind_code": "010401", "kind_name": "재가노인복지시설"}},
        {"kind": "facility", "place_id": 2, "name": "요양원", "distance_m": 500.0, "fetched_at": "x",
         "extra": {"kind_code": "010201", "kind_name": "노인의료복지시설"}},
        {"kind": "meal", "place_id": 3, "name": "급식소", "distance_m": 1200.0, "fetched_at": "x", "extra": {}},
    ]
    classification = {"type": "mobility", "measured": "mobility", "label": "x", "direction": "x",
                      "safety": True, "agrees": True, "rules_version": "demo-1", "blocked": None, "signals": [], "questions": []}
    catalog = {"services": services, "places": places}
    yes = match_module.match(classification, {"ltc_grade": "yes", "lives_alone": "yes", "low_income": "yes"},
                             None, [], catalog, rules)
    by_id = {r.get("service_id"): r for r in yes["recommendations"] if r.get("service_id")}
    assert by_id["WLF00003191"]["group"] == "excluded"
    assert by_id["WLF00003248"]["group"] == "first"
    no = match_module.match(classification, {"ltc_grade": "no", "lives_alone": "unknown", "low_income": "no"},
                            None, [], catalog, rules)
    no_by_id = {r.get("service_id"): r for r in no["recommendations"] if r.get("service_id")}
    assert no_by_id["WLF00003191"]["group"] == "check"
    assert "소득 기준" in (no_by_id["WLF00003191"]["group_reason"] or "")
    assert no_by_id["WLF00003248"]["group"] == "excluded"
    assert not any(r.get("name") == "요양원" for r in no["recommendations"])
    assert any(r.get("facility_group") == "무료급식소" for r in no["recommendations"])
    using = match_module.match(classification, {"ltc_grade": "no", "lives_alone": "yes", "low_income": "yes"},
                               None, [{"name": "노인맞춤돌봄서비스", "status": "using"}], catalog, rules)
    using_rec = next(r for r in using["recommendations"] if r.get("service_id") == "WLF00003191")
    assert using_rec["group"] == "excluded" and "이미 이용 중" in using_rec["group_reason"]
    unknown_hist = match_module.match(classification, {"ltc_grade": "no", "lives_alone": "yes", "low_income": "yes"},
                                      None, [{"name": "노인맞춤돌봄서비스", "status": "unknown"}], catalog, rules)
    unknown_rec = next(r for r in unknown_hist["recommendations"] if r.get("service_id") == "WLF00003191")
    assert unknown_rec["usage"] == "needs_check"


def test_llm_validation_filters_ids_banned_sentences_and_bad_citation(conn, monkeypatch):
    _loaded(conn)
    worker = _worker(conn)
    _seed_profile(conn, 1, _normal_days(25) + [
        {"steps": 1680, "gait_changed": True, "still_max_min": 210, "stance_diff_pct": 7.4, "stride_cv_pct": 4.8, "heel_to_ball_ms": 142}
    ], trend="sudden_drop", change_date=(date.today() - timedelta(days=1)).isoformat())
    case_id = _make_case(conn, 1)
    conn.commit()

    captured = []

    def banned_transport(payload):
        captured.append(payload)
        user_data = json.loads(payload["messages"][1]["content"])
        candidate = user_data["candidates"][0]["id"]
        content = {
            "answer": "먼저 안부를 확인합니다. 받을 수 있습니다.",
            "reasons": {candidate: "근거가 있습니다. 자격이 됩니다.", "WLF99999999": "없는 서비스"},
            "summaries": {candidate: "지원 요약입니다."},
            "questions": ["질문입니다."],
        }
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content, ensure_ascii=False)}}]}

    monkeypatch.setattr(llm, "TRANSPORT", banned_transport)
    result = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert result["llm"] == "ok"
    assert "받을 수 있습니다" not in (result["answer"] or "")
    assert "자격이 됩니다" not in (result["answer"] or "")
    assert all(r.get("service_id") != "WLF99999999" for r in result["recommendations"])
    served = next(r for r in result["recommendations"] if r.get("service_id") == json.loads(captured[0]["messages"][1]["content"])["candidates"][0]["id"])
    assert "자격이 됩니다" not in (served.get("reason") or "")
    assert len(result["classification"]["questions"]) <= 4

    def bad_citation(payload):
        content = {"answer": "근거 있습니다.", "reasons": {}, "summaries": {}, "questions": [], "cited_chunk_ids": [999999]}
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content, ensure_ascii=False)}}]}

    monkeypatch.setattr(llm, "TRANSPORT", bad_citation)
    result2 = agent_service.agent_ask(conn, worker, case_id, question="다른 설명 부탁")
    conn.commit()
    assert result2["llm"] == "invalid"
    assert result2["answer"] is None
    assert result2["note"] == agent_service.NOTE_FALLBACK


def test_timeout_reuse_question_and_corpus_invalidation(conn, monkeypatch):
    _loaded(conn)
    worker = _worker(conn)
    _seed_profile(conn, 1, _normal_days(25) + [
        {"steps": 1680, "gait_changed": True, "still_max_min": 210, "stance_diff_pct": 7.4, "stride_cv_pct": 4.8, "heel_to_ball_ms": 142}
    ], trend="sudden_drop", change_date=(date.today() - timedelta(days=1)).isoformat())
    case_id = _make_case(conn, 1)
    conn.commit()

    calls = []

    def slow(payload):
        calls.append(payload)
        time.sleep(0.2)
        return {"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}

    monkeypatch.setenv("LLM_DEADLINE_S", "0.05")
    monkeypatch.setattr(llm, "TRANSPORT", slow)
    first = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert first["llm"] == "timeout" and first["answer"] is None
    assert len(calls) == 1
    assert first["recommendations"]

    second = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert len(calls) == 2  # timeout runs are retried

    def ok_transport(payload):
        calls.append(payload)
        data = json.loads(payload["messages"][1]["content"])
        cid = data["candidates"][0]["id"]
        content = {"answer": "규칙 후보를 바탕으로 안내합니다.", "reasons": {cid: "근거 설명"}, "summaries": {}, "questions": []}
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content, ensure_ascii=False)}}]}

    monkeypatch.setenv("LLM_DEADLINE_S", "18")
    monkeypatch.setattr(llm, "TRANSPORT", ok_transport)
    third = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert third["llm"] == "ok" and len(calls) == 3
    ids_before = [r.get("service_id") for r in third["recommendations"] if r.get("service_id")]
    fourth = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert len(calls) == 3  # cached identical question-free input
    assert [r.get("service_id") for r in fourth["recommendations"] if r.get("service_id")] == ids_before
    asked = agent_service.agent_ask(conn, worker, case_id, question="집에서 먹을 수 있는 지원은?")
    conn.commit()
    assert len(calls) == 4  # question re-runs explanation only
    assert [r.get("service_id") for r in asked["recommendations"] if r.get("service_id")] == ids_before

    conn.execute("UPDATE welfare_services SET summary = summary || ' 변경' WHERE source='central' AND service_id='WLF00003191'")
    from app.rag import service as rag_service
    rag_service.sync_all(conn)
    conn.commit()
    fifth = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert len(calls) == 5  # corpus change invalidates reuse

    before_reclass = len(calls)
    recon = agent_service.reclassify(conn, case_id, {"ltc_grade": "yes", "lives_alone": "yes", "low_income": "yes"}, None)
    conn.commit()
    assert recon is not None
    assert len(calls) == before_reclass  # reclassify never calls LLM
    new_groups = {r.get("service_id"): r["group"] for r in recon["recommendations"] if r.get("service_id")}
    assert new_groups["WLF00003248"] == "first" and new_groups["WLF00003191"] == "excluded"
    agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert len(calls) == before_reclass + 1  # facts change triggers fresh explanation


def test_question_validation_few_days_no_signal_and_gait_unknown(conn, monkeypatch):
    _loaded(conn)
    worker = _worker(conn)
    calls = []
    monkeypatch.setattr(llm, "TRANSPORT", lambda payload: calls.append(payload) or {})
    case_id = _make_case(conn, 1)
    conn.commit()
    with pytest.raises(ApiError) as phone:
        agent_service.agent_ask(conn, worker, case_id, question="전화 010-1234-5678 입니다")
    assert phone.value.code == "VALIDATION"
    assert calls == []

    _seed_profile(conn, 1, _normal_days(4, gait_changed=False), trend="stable")
    conn.commit()
    few = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert few["classification"]["blocked"] == "few_days"
    assert few["recommendations"] == [] and few["llm"] == "skipped"
    assert calls == []

    # gait_changed all null -> measured/type null, no recommendations until need_type chosen
    _seed_profile(conn, 4, _normal_days(6, gait_changed=None), trend="stable")
    case_d = _make_case(conn, 4)
    conn.commit()
    unknown = agent_service.agent_ask(conn, worker, case_d)
    conn.commit()
    assert unknown["classification"]["measured"] is None and unknown["classification"]["type"] is None
    assert unknown["recommendations"] == [] and unknown["llm"] == "skipped"
    reclassified = agent_service.reclassify(conn, case_d, {"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "unknown"}, "mobility")
    conn.commit()
    assert reclassified["classification"]["measured"] is None
    assert reclassified["classification"]["type"] == "mobility"
    assert reclassified["recommendations"]
    assert calls == []

    # seeded demonstrator (elder 9) has registered devices but no receipt -> stale/no_signal
    case9 = _make_case(conn, 9)
    conn.commit()
    stale = agent_service.agent_ask(conn, worker, case9)
    conn.commit()
    assert stale["classification"]["blocked"] == "no_signal"
    assert stale["recommendations"] == []


def test_evaluation_metrics_and_scenarios(conn):
    _loaded(conn)
    from app.rag import evaluation

    metrics = evaluation.evaluate(conn)
    assert metrics["search_accuracy_recall_at_5"] >= 0.75
    assert metrics["recommendation_suitability"] == 1.0
    assert metrics["suitability_passed"] == metrics["suitability_total"]
    assert metrics["evidence_consistency"] == 1.0
    assert metrics["duplicate_recommendation_rate"] == 0.0
    assert metrics["rules_and_rag_avg_ms"] < 500.0
    names = {row["name"] for row in metrics["scenarios"]}
    assert {"normal_walking", "sudden_drop", "gradual_decline", "unstable_gait",
            "fall_suspect", "long_still", "sensor_down"} <= names


def test_cross_service_evidence_citation_and_missing_evidence_fallback(conn, monkeypatch):
    _loaded(conn)
    worker = _worker(conn)
    _seed_profile(conn, 1, _normal_days(25) + [
        {"steps": 1680, "gait_changed": True, "still_max_min": 210, "stance_diff_pct": 7.4, "stride_cv_pct": 4.8, "heel_to_ball_ms": 142}
    ], trend="sudden_drop", change_date=(date.today() - timedelta(days=1)).isoformat())
    case_id = _make_case(conn, 1)
    conn.commit()

    captured = []

    def cross_service_transport(payload):
        captured.append(payload)
        user_data = json.loads(payload["messages"][1]["content"])
        by_service = {}
        for chunk in user_data.get("evidence_chunks") or []:
            if chunk.get("service_id"):
                by_service.setdefault(chunk["service_id"], []).append(chunk["chunk_id"])
        service_ids = [cid for cid in by_service if cid in {c["id"] for c in user_data["candidates"]}]
        if len(service_ids) < 2:
            return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
                "answer": "근거 확인", "reasons": {}, "summaries": {}, "questions": []
            }, ensure_ascii=False)}}]}
        wrong_chunk = by_service[service_ids[1]][0]
        content = {
            "answer": "다른 서비스의 근거를 잘못 연결했습니다.",
            "reasons": {service_ids[0]: "근거"},
            "summaries": {},
            "questions": [],
            "citations": {service_ids[0]: [wrong_chunk]},
        }
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(content, ensure_ascii=False)}}]}

    monkeypatch.setattr(llm, "TRANSPORT", cross_service_transport)
    result = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    if captured:
        user_data = json.loads(captured[0]["messages"][1]["content"])
        chunk_services = {c.get("service_id") for c in user_data.get("evidence_chunks", []) if c.get("service_id")}
        candidate_ids = {c["id"] for c in user_data.get("candidates", [])}
        if len(chunk_services & candidate_ids) >= 2:
            assert result["llm"] == "invalid"
            assert result["answer"] is None
            assert result["note"] == agent_service.NOTE_FALLBACK

    # Persisted evidence never crosses service boundaries.
    items = conn.execute(
        "SELECT service_id, evidence FROM recommendation_items WHERE agent_run_id = %s AND kind='service'",
        (result["run_id"],),
    ).fetchall()
    conn.commit()
    for item in items:
        for hit in item["evidence"] or []:
            if isinstance(hit, dict) and hit.get("service_id") is not None:
                assert hit["service_id"] == item["service_id"]

    # No retrieved evidence -> do not call LLM, keep rule candidates and fallback note.
    calls = []

    def should_not_call(payload):
        calls.append(payload)
        return {"choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}

    monkeypatch.setattr(llm, "TRANSPORT", should_not_call)
    monkeypatch.setattr(agent_service.rag_service, "retrieve", lambda *args, **kwargs: [])
    empty = agent_service.agent_ask(conn, worker, case_id, question="근거가 없는 질문")
    conn.commit()
    assert calls == []
    assert empty["llm"] == "skipped"
    assert empty["answer"] is None
    assert empty["note"] == agent_service.NOTE_FALLBACK
    assert empty["recommendations"]


def test_quality_validation_v2_separate_from_old_evaluation(conn):
    _loaded(conn)
    from app.rag import quality_validation

    metrics = quality_validation.evaluate(
        conn,
        live_api_status={"key_present": False, "network_reachable": True, "live_calls": 0},
    )
    assert metrics["situations_total"] >= 30
    assert metrics["classification_accuracy"] >= 0.9
    assert metrics["personalization_suitability"] == 1.0
    assert metrics["evidence_consistency"] == 1.0
    assert metrics["rule_group_consistency"] == 1.0
    assert metrics["irrelevant_recommendations"] == 0
    assert metrics["unsupported_explanations"] == 0
    assert metrics["duplicate_recommendations"] == 0
    assert metrics["new_query_recall_at_5"] >= 0.8
    assert metrics["simulated_llm"]["passed"] == metrics["simulated_llm"]["total"]
    categories = {row["category"] for row in metrics["situations"]}
    assert {"normal_walking", "sudden_drop", "gradual_decline", "left_right_balance",
            "long_still", "fall_suspect", "sensor_error", "complex"} <= categories


def test_http_agent_ask_auth_closed_and_missing(client, conn, login):
    _loaded(conn)
    open_case = _make_case(conn, 1)
    conn.commit()
    worker_headers = login("worker1")
    response = client.post("/api/v1/agent/ask", json={"case_id": open_case}, headers=worker_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert {"run_id", "answer", "llm", "note", "classification", "facts", "recommendations", "unconfirmed", "tool_calls"} <= set(body)
    _assert = lambda r, s, c: (r.status_code == s and r.json()["error"]["code"] == c) or (_ for _ in ()).throw(AssertionError(r.text))
    _assert(client.post("/api/v1/agent/ask", json={"case_id": open_case}, headers=login("guardian1")), 403, "FORBIDDEN")
    _assert(client.post("/api/v1/agent/ask", json={"case_id": 999999}, headers=worker_headers), 404, "NOT_FOUND")

    _seed_profile(conn, 4, _normal_days(5), trend="stable")
    closed_case = _make_case(conn, 4, status="closed", closed=True)
    conn.commit()
    _assert(client.post("/api/v1/agent/ask", json={"case_id": closed_case}, headers=worker_headers), 409, "CONFLICT")
