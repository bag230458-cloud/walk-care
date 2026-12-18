"""New demonstration criteria: recommendation matrix, area-based welfare gap,
environment range, exact short quotes, confirmed context, and sensor-outage suppression."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from psycopg.types.json import Jsonb

from app.agent import classify as classify_module
from app.agent import config as agent_config
from app.agent import llm, service as agent_service
from app.analysis import service as analysis_service
from app.analysis import trend as trend_module
from app.cases import service as cases_service
from app.welfare import service as welfare_service


def _worker(conn):
    return conn.execute("SELECT id, role, username, display_name FROM users WHERE username='worker1'").fetchone()


def _loaded(conn):
    welfare_service.load_samples(conn)
    conn.commit()


def _days(count=28, *, steps=4000, gait=False):
    return [
        {"date": (date(2026, 1, 1) + timedelta(days=i)).isoformat(), "steps": steps, "gait_changed": gait,
         "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118}
        for i in range(count)
    ]


def _case(conn, elder_id=2, facts=None, need_type=None):
    worker = _worker(conn)
    return conn.execute(
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, facts, need_type) "
        "VALUES (%s, 'sudden_drop', 'candidate', %s, now(), %s, %s) RETURNING id",
        (elder_id, worker["id"], Jsonb(facts or {"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "unknown"}), need_type),
    ).fetchone()["id"]


def _profile(conn, elder_id, days, *, trend="sudden_drop", change_date=None, source="virtual"):
    conn.execute(
        "INSERT INTO care_scores(elder_id, source, computed_at, score, level, trend, change_date, weights_version) "
        "VALUES (%s, %s, now(), 70, 'watch', %s, %s, 'demo-1')",
        (elder_id, source, trend, change_date or date(2026, 1, 28)),
    )
    conn.execute(
        "INSERT INTO baselines(elder_id, source, metric, as_of, median, mad, n_valid_days, status) "
        "VALUES (%s, %s, 'steps', %s, 4000, 300, %s, 'ready')",
        (elder_id, source, date(2026, 1, 29), max(5, len(days))),
    )
    start = date(2026, 1, 1)
    for i, d in enumerate(days):
        conn.execute(
            "INSERT INTO daily_metrics(elder_id, date, source, valid, steps, gait_changed, still_max_min, "
            "stance_diff_pct, stride_cv_pct, heel_to_ball_ms) VALUES (%s, %s, %s, true, %s, %s, %s, %s, %s, %s)",
            (elder_id, start + timedelta(days=i), source, d["steps"], d["gait_changed"], d["still_max_min"],
             d["stance_diff_pct"], d["stride_cv_pct"], d["heel_to_ball_ms"]),
        )


def _drop_days(gait=False):
    return _days(28, gait=gait) + [
        {"date": "2026-01-29", "steps": 1900, "gait_changed": gait, "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118},
        {"date": "2026-01-30", "steps": 1850, "gait_changed": gait, "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118},
    ]


def test_recommendation_criteria_matrix_and_unverified_gait():
    rules = agent_config.load_rules()
    base = _days(6, gait=False)
    down = base[:-2] + [
        {"date": "2026-01-29", "steps": 1900, "gait_changed": False, "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118},
        {"date": "2026-01-30", "steps": 1850, "gait_changed": False, "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118},
    ]
    steady = classify_module.classify({"collection_status": "virtual", "trend": "stable", "days": base}, rules)
    assert steady["measured"] == "steady" and steady["recommendation_focus"] == "평소 상태 유지"
    outing = classify_module.classify({"collection_status": "virtual", "trend": "sudden_drop", "baseline_steps": 4000, "change_date": "2026-01-29", "days": down}, rules)
    assert outing["measured"] == "outing" and outing["recommendation_focus"] == "외출 및 사회참여 지원 검토"
    unstable_days = [dict(d, gait_changed=True) for d in base]
    unstable = classify_module.classify({"collection_status": "virtual", "trend": "stable", "days": unstable_days}, rules)
    assert unstable["measured"] == "unstable" and unstable["recommendation_focus"] == "안전 확인 및 생활 지원 검토"
    mobility = classify_module.classify({"collection_status": "virtual", "trend": "sudden_drop", "baseline_steps": 4000, "change_date": "2026-01-29", "days": [dict(d, gait_changed=True) for d in down]}, rules)
    assert mobility["measured"] == "mobility" and mobility["recommendation_focus"] == "방문 돌봄 및 이동 지원 검토"
    unverified = classify_module.classify({"collection_status": "virtual", "trend": "stable", "days": _days(6, gait=None)}, rules)
    assert unverified["measured"] is None and unverified["gait_status"] == "unverified"
    assert unverified["type"] is None and "복지사" in unverified["label"]
    assert any("복지사" in q for q in unverified["questions"])


def _trend_result(days_values):
    return trend_module.judge([(date(2026, 1, 1) + timedelta(days=i), v) for i, v in enumerate(days_values)])


def _score_days(gait_changed=False):
    week = [3400, 3600, 3800, 4000, 4200, 4400, 4600]
    values = week * 4 + [1900, 1850]
    days = []
    for i, value in enumerate(values):
        days.append({"date": date(2026, 1, 1) + timedelta(days=i), "steps": value, "valid": True,
                     "gait_changed": gait_changed if i >= 28 else False,
                     "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118})
    return values, days


def test_welfare_gap_area_ratio_dedup_unknown_and_environment_ranges():
    values, days = _score_days(False)
    trend_result = _trend_result(values)
    # outing => needed: daily_living_mobility + social_participation.
    # Two using services in the same daily area count once; social is unmet => 15 points confirmed.
    elder = {
        "region_code": "11140",
        "virtual_history": [
            {"name": "방문요양", "status": "using"},
            {"name": "보행보조기", "status": "using"},
        ],
    }
    result = analysis_service._score_values(trend_result, days, elder, [])
    gap = next(c for c in result["components"] if c["key"] == "welfare_gap")
    assert (gap["min_points"], gap["max_points"]) == (15, 15)
    assert gap["confirmed"] is True and "한 번만" in gap["evidence"]
    env = next(c for c in result["components"] if c["key"] == "environment")
    assert (env["min_points"], env["max_points"]) == (0, 0)

    # Unknown existing service coverage leaves a range.
    unknown = analysis_service._score_values(trend_result, days, {"region_code": "11140", "virtual_history": [{"name": "급식·돌봄 지원", "status": "unknown"}]}, [])
    gap = next(c for c in unknown["components"] if c["key"] == "welfare_gap")
    assert (gap["min_points"], gap["max_points"]) == (15, 30)
    assert gap["confirmed"] is False and "welfare_gap" in unknown["missing"]

    # Confirmed meal difficulty adds the meal area; no services => 3 unmet of 3 => 30.
    context_elder = {"region_code": "11140", "virtual_history": [], "_score_context": {"meal_difficulty": "yes"}}
    result2 = analysis_service._score_values(trend_result, days, context_elder, [])
    gap2 = next(c for c in result2["components"] if c["key"] == "welfare_gap")
    assert (gap2["min_points"], gap2["max_points"]) == (30, 30)
    assert "식사 지원" in gap2["evidence"]

    # Environment: 주의보 6, 경보 10, 조회 실패 0~10 unknown.
    for level, points in (("주의보", 6), ("경보", 10), ("", 0)):
        alerts = [{"level": level}] if level else []
        env = next(c for c in analysis_service._score_values(trend_result, days, elder, alerts)["components"] if c["key"] == "environment")
        assert env["points"] == points and env["confirmed"] is True
    failed = analysis_service._score_values(trend_result, days, elder, [], environment_unknown=True)
    env = next(c for c in failed["components"] if c["key"] == "environment")
    assert (env["min_points"], env["max_points"]) == (0, 10) and env["confirmed"] is False
    assert "environment" in failed["missing"]


def test_quotes_exact_short_and_no_cross_service(conn, monkeypatch):
    _loaded(conn)
    worker = _worker(conn)
    _profile(conn, 2, _drop_days(False), trend="sudden_drop", change_date="2026-01-29")
    case_id = _case(conn, 2, facts={"ltc_grade": "yes", "lives_alone": "yes", "low_income": "yes"})
    conn.commit()
    monkeypatch.setattr(llm, "TRANSPORT", None)
    result = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    service_recs = [r for r in result["recommendations"] if r.get("kind") == "service"]
    assert service_recs
    content_by_chunk = {
        row["chunk_id"]: row["content"]
        for row in conn.execute("SELECT c.id AS chunk_id, c.content FROM rag_chunks c JOIN rag_documents d ON d.id=c.document_id WHERE d.active").fetchall()
    }
    conn.commit()
    for rec in service_recs:
        quotes = rec.get("quotes") or []
        assert 1 <= len(quotes) <= 3, rec["name"]
        for quote in quotes:
            assert quote["quote"] and len(quote["quote"]) <= 200
            assert quote["service_id"] == rec["service_id"]
            assert quote["quote"] in content_by_chunk[quote["chunk_id"]]
        assert rec.get("cited_from", {}).get("fetched_at")
        assert "eligibility" in rec
        if rec.get("eligibility") is not None:
            assert rec["eligibility"].get("text")
    items = conn.execute("SELECT * FROM recommendation_items WHERE agent_run_id=%s AND kind='service'", (result["run_id"],)).fetchall()
    conn.commit()
    for row in items:
        snapshot = row["snapshot"] or {}
        assert 1 <= len(snapshot.get("quotes") or []) <= 3
        assert (row["data_confidence"] or {}).get("level") == "high"


def test_existing_service_guidance_and_confirmed_context_via_patch_and_report(client, conn, login, monkeypatch):
    _loaded(conn)
    worker = _worker(conn)
    _profile(conn, 2, _drop_days(False), trend="sudden_drop", change_date="2026-01-29")
    # existing using service must be excluded with adjustment guidance
    conn.execute("UPDATE elders SET virtual_history = %s WHERE id = 2", (Jsonb([{"name": "노인맞춤돌봄서비스", "status": "using"}]),))
    case_id = _case(conn, 2, facts={"ltc_grade": "unknown", "lives_alone": "yes", "low_income": "yes"})
    conn.commit()
    monkeypatch.setattr(llm, "TRANSPORT", None)
    result = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    using = next(r for r in result["recommendations"] if r.get("service_id") == "WLF00003191")
    assert using["group"] == "excluded" and "재상담" in (using["group_reason"] or "")
    assert any("재상담" in g for g in result["existing_service_guidance"])

    # PATCH confirmed context + worker need_type when gait is unverified
    headers = login("worker1")
    other = _case(conn, 4, facts={"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "unknown"})
    conn.execute("UPDATE daily_metrics SET gait_changed = NULL WHERE elder_id = 2")
    conn.commit()
    # Use elder 4 with unverified gait and an existing run so reclassify runs.
    _profile(conn, 4, _days(28, gait=None) + [], trend="stable", change_date=None)
    conn.execute("UPDATE daily_metrics SET gait_changed = NULL WHERE elder_id = 4")
    conn.commit()
    run = agent_service.agent_ask(conn, worker, other)
    conn.commit()
    assert run["classification"]["measured"] is None and run["classification"]["type"] is None
    assert run["recommendations"] == []
    patched = client.patch(
        f"/api/v1/cases/{other}",
        json={"facts": {"meal_difficulty": "yes", "outing_difficulty": "yes", "loneliness": "yes"}, "need_type": "outing"},
        headers=headers,
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["need_type"] == "outing"
    assert body["facts"]["meal_difficulty"] == "yes"
    last = body["last_run"]
    conn.commit()
    assert last["classification"]["measured"] is None and last["classification"]["type"] == "outing"
    assert last["confirmed_context"] == {"meal_difficulty": "yes", "outing_difficulty": "yes", "loneliness": "yes"}
    assert last["recommendations"]
    assert any("식사" in (r.get("reason") or "") for r in last["recommendations"])
    # meal place candidate included when meal difficulty is confirmed
    assert any(r.get("kind") == "place" and r.get("source") == "meal" for r in last["recommendations"])

    # elder report no_meal/lonely is reflected for elder 2
    # elder2 account is linked to elder_id=2; its open case is case_id
    elder_headers = login("elder2")
    resp = client.post("/api/v1/me/reports", json={"kind": "no_meal"}, headers=elder_headers)
    assert resp.status_code == 201, resp.text
    resp2 = client.post("/api/v1/me/reports", json={"kind": "lonely"}, headers=elder_headers)
    assert resp2.status_code == 201
    result2 = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert result2["confirmed_context"]["meal_difficulty"] == "yes"
    assert result2["confirmed_context"]["loneliness"] == "yes"


def test_sensor_outage_produces_no_recommendations(client, conn, login, monkeypatch):
    _loaded(conn)
    worker = _worker(conn)
    # Simulate stale slipper collection for elder 9: devices exist but last receipt is old.
    conn.execute(
        "INSERT INTO ingest_receipts(device_id, boot, seq, accepted_at) VALUES ('SL01-L', 1, 1, now() - interval '1 hour')"
    )
    conn.execute("UPDATE devices SET last_seen_at = now() - interval '1 hour' WHERE device_id = 'SL01-L'")
    case_id = _case(conn, 9)
    conn.commit()
    monkeypatch.setattr(llm, "TRANSPORT", None)
    result = agent_service.agent_ask(conn, worker, case_id)
    conn.commit()
    assert result["classification"]["blocked"] == "no_signal"
    assert result["recommendations"] == []
    items = conn.execute("SELECT count(*) AS n FROM recommendation_items WHERE agent_run_id = %s", (result["run_id"],)).fetchone()["n"]
    conn.commit()
    assert items == 0
    guardian = login("guardian1")
    assert client.get("/api/v1/me/recommendations", headers=guardian).json()["items"] == []
