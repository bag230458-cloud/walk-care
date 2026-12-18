from __future__ import annotations

import threading
import time
from datetime import date, timedelta

import psycopg
import pytest
from psycopg.types.json import Jsonb

from app.agent import service as agent_service
from app.agent import llm
from app.core.errors import ApiError
from app.locations import service as location_service
from app.recommendations import service as recommendation_service
from app.welfare import service as welfare_service


def _worker(conn):
    return conn.execute("SELECT id, role, username, display_name FROM users WHERE username='worker1'").fetchone()


def _guardian(conn):
    return conn.execute("SELECT id, role, username, display_name FROM users WHERE username='guardian1'").fetchone()


def _make_case(conn, elder_id, facts=None):
    worker = _worker(conn)
    facts_json = facts or {"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "unknown"}
    return conn.execute(
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, facts) "
        "VALUES (%s, 'sudden_drop', 'escalated', %s, now(), %s) RETURNING id",
        (elder_id, worker["id"], Jsonb(facts_json)),
    ).fetchone()["id"]


def _seed_mobility_profile(conn, elder_id=2):
    start = date.today() - timedelta(days=29)
    days = []
    for i in range(28):
        days.append({"steps": 4000, "gait_changed": False, "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118})
    days += [
        {"steps": 1500, "gait_changed": True, "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118},
        {"steps": 1400, "gait_changed": True, "still_max_min": 95, "stance_diff_pct": 3.2, "stride_cv_pct": 3.1, "heel_to_ball_ms": 118},
    ]
    conn.execute(
        "INSERT INTO care_scores(elder_id, source, computed_at, score, level, trend, change_date, weights_version) "
        "VALUES (%s, 'virtual', now(), 70, 'watch', 'sudden_drop', %s, 'demo-1')",
        (elder_id, start + timedelta(days=28)),
    )
    conn.execute(
        "INSERT INTO baselines(elder_id, source, metric, as_of, median, mad, n_valid_days, status) "
        "VALUES (%s, 'virtual', 'steps', %s, 4000, 300, 28, 'ready')",
        (elder_id, date.today()),
    )
    for offset, day in enumerate(days):
        conn.execute(
            "INSERT INTO daily_metrics(elder_id, date, source, valid, steps, gait_changed, still_max_min, "
            "stance_diff_pct, stride_cv_pct, heel_to_ball_ms) VALUES (%s, %s, 'virtual', true, %s, %s, %s, %s, %s, %s)",
            (elder_id, start + timedelta(days=offset), day["steps"], day["gait_changed"], day["still_max_min"],
             day["stance_diff_pct"], day["stride_cv_pct"], day["heel_to_ball_ms"]),
        )


def _prepare_case_with_recommendations(client, conn, login):
    welfare_service.load_samples(conn)
    conn.commit()
    _seed_mobility_profile(conn, 2)
    case_id = _make_case(conn, 2)
    conn.commit()
    response = client.post("/api/v1/agent/ask", json={"case_id": case_id}, headers=login("worker1"))
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    items = conn.execute(
        "SELECT * FROM recommendation_items WHERE agent_run_id = %s ORDER BY id", (run_id,)
    ).fetchall()
    conn.commit()
    assert items
    return case_id, run_id, items


def test_recommendation_metadata_and_three_review_actions(client, conn, login):
    case_id, run_id, items = _prepare_case_with_recommendations(client, conn, login)
    assert all(row["elder_id"] == 2 and row["case_id"] == case_id for row in items)
    assert all(row["generated_at"] is not None for row in items)
    assert all(row["recommendation_version"] and row["data_confidence"] and row["necessity"] for row in items)
    assert all(isinstance(row["activity_changes"], dict) for row in items)
    # Evidence must never be attached to a different service id.
    for row in items:
        if row["kind"] == "service" and row["evidence"]:
            assert all(hit.get("service_id") == row["service_id"] for hit in row["evidence"])
        assert row["review_status"] == "pending"

    service_items = [row for row in items if row["kind"] == "service"]
    assert len(service_items) >= 3
    approved_item, held_item, rejected_item = service_items[0]["id"], service_items[1]["id"], service_items[2]["id"]
    worker_headers = login("worker1")
    guardian_headers = login("guardian1")

    for item_id, action, reason, message in [
        (approved_item, "approved", "근거와 원문을 확인했습니다.", "담당 복지사가 확인한 지원입니다."),
        (held_item, "held", "추가 확인이 필요합니다.", None),
        (rejected_item, "rejected", "현재 상황과 맞지 않습니다.", None),
    ]:
        response = client.post(
            f"/api/v1/recommendations/{item_id}/review",
            json={"action": action, "reason": reason, "guardian_message": message},
            headers=worker_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["review_status"] == action
        assert data["review"]["action"] == action
        assert data["review"]["reason"] == reason
        assert data["review"]["reviewer_id"] == _worker(conn)["id"]

    # Guardian sees only the explicitly approved service.
    listed = client.get("/api/v1/me/recommendations", headers=guardian_headers)
    assert listed.status_code == 200, listed.text
    listed_items = listed.json()["items"]
    assert [item["id"] for item in listed_items] == [approved_item]
    assert listed_items[0]["guardian_message"] == "담당 복지사가 확인한 지원입니다."
    assert "evidence" not in listed_items[0] and "necessity" not in listed_items[0]
    assert client.get(f"/api/v1/me/recommendations/{approved_item}", headers=guardian_headers).status_code == 200
    assert client.get(f"/api/v1/me/recommendations/{held_item}", headers=guardian_headers).status_code == 403
    assert client.get(f"/api/v1/me/recommendations/{rejected_item}", headers=guardian_headers).status_code == 403

    # Other guardian (guardian2 is linked to elder 1 only) cannot access elder 2 recommendation.
    assert client.get(f"/api/v1/me/recommendations/{approved_item}", headers=login("guardian2")).status_code == 403
    # Worker/admin/other roles cannot access guardian-only path; guardian cannot call worker path.
    assert client.get("/api/v1/me/recommendations", headers=worker_headers).status_code == 403
    assert client.post(
        f"/api/v1/recommendations/{approved_item}/review",
        json={"action": "approved", "reason": "x", "guardian_message": "y"},
        headers=guardian_headers,
    ).status_code == 403

    # Unapproved requests rejected at server and database levels.
    assert client.post(f"/api/v1/me/recommendations/{held_item}/request", headers=guardian_headers).status_code == 403
    assert client.post(f"/api/v1/me/recommendations/{rejected_item}/request", headers=guardian_headers).status_code == 403
    guardian_user = _guardian(conn)
    held_row = conn.execute("SELECT * FROM recommendation_items WHERE id = %s", (held_item,)).fetchone()
    conn.rollback()
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO guardian_service_requests(recommendation_item_id, case_id, elder_id, guardian_user_id) "
            "VALUES (%s, %s, %s, %s)",
            (held_item, held_row["case_id"], held_row["elder_id"], guardian_user["id"]),
        )
        conn.commit()
    conn.rollback()

    # Review history is append-only.
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE recommendation_review_events SET reason = 'mutated' WHERE recommendation_item_id = %s", (approved_item,))
        conn.commit()
    conn.rollback()

    # Approval requires guardian message.
    missing_message = client.post(
        f"/api/v1/recommendations/{held_item}/review",
        json={"action": "approved", "reason": "확인", "guardian_message": None},
        headers=worker_headers,
    )
    assert missing_message.status_code == 400 and missing_message.json()["error"]["code"] == "VALIDATION"

    # Re-review same item keeps full history.
    for action, reason in [("held", "다시 확인 필요"), ("rejected", "최종 반려")]:
        response = client.post(
            f"/api/v1/recommendations/{held_item}/review",
            json={"action": action, "reason": reason},
            headers=worker_headers,
        )
        assert response.status_code == 200
    events = conn.execute(
        "SELECT action, reason FROM recommendation_review_events WHERE recommendation_item_id = %s ORDER BY id",
        (held_item,),
    ).fetchall()
    conn.commit()
    assert [row["action"] for row in events] == ["held", "held", "rejected"]
    assert len(events) == 3


def test_guardian_request_lifecycle_roles_and_duplicates(client, conn, login):
    case_id, run_id, items = _prepare_case_with_recommendations(client, conn, login)
    approved = [row for row in items if row["kind"] == "service"][0]["id"]
    worker_headers = login("worker1")
    guardian_headers = login("guardian1")
    review = client.post(
        f"/api/v1/recommendations/{approved}/review",
        json={"action": "approved", "reason": "확인", "guardian_message": "신청을 도와드릴게요."},
        headers=worker_headers,
    )
    assert review.status_code == 200

    request_resp = client.post(f"/api/v1/me/recommendations/{approved}/request", headers=guardian_headers)
    assert request_resp.status_code == 200, request_resp.text
    request_data = request_resp.json()
    request_id = request_data["id"]
    assert request_data["status"] == "help_requested"
    assert request_data["help_requested_at"] is not None
    duplicate = client.post(f"/api/v1/me/recommendations/{approved}/request", headers=guardian_headers)
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "CONFLICT"
    assert client.patch(f"/api/v1/service-requests/{request_id}", json={"status": "application_in_progress"}, headers=guardian_headers).status_code == 403

    for status in ("application_in_progress", "institution_confirmed", "service_started"):
        response = client.patch(
            f"/api/v1/service-requests/{request_id}",
            json={"status": status, "note": f"{status} 처리"},
            headers=worker_headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["status"] == status
        timestamp_key = {
            "application_in_progress": "application_started_at",
            "institution_confirmed": "institution_confirmed_at",
            "service_started": "service_started_at",
        }[status]
        assert data[timestamp_key] is not None
        assert len(data["history"]) >= 1

    final = client.get(f"/api/v1/service-requests/{request_id}", headers=worker_headers)
    assert final.status_code == 200
    final_data = final.json()
    assert final_data["status"] == "service_started"
    assert [event["status"] for event in final_data["history"]] == [
        "help_requested", "application_in_progress", "institution_confirmed", "service_started"
    ]
    assert final_data["history"][0]["actor_user_id"] == _guardian(conn)["id"]
    assert final_data["history"][1]["actor_user_id"] == _worker(conn)["id"]

    # Invalid transition and reverse transition are rejected.
    bad = client.patch(
        f"/api/v1/service-requests/{request_id}",
        json={"status": "application_in_progress"},
        headers=worker_headers,
    )
    assert bad.status_code == 409 and bad.json()["error"]["code"] == "CONFLICT"
    # Append-only request history.
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("UPDATE guardian_service_request_events SET status = 'help_requested' WHERE request_id = %s", (request_id,))
        conn.commit()
    conn.rollback()

    # Another worker cannot access this request.
    other_worker = conn.execute(
        "INSERT INTO users(role, username, password_hash, display_name) "
        "VALUES ('worker', 'worker_other', 'test_hash', '다른 복지사') RETURNING id"
    ).fetchone()["id"]
    conn.commit()
    with pytest.raises(ApiError) as denied:
        recommendation_service.get_service_request(conn, {"id": other_worker, "role": "worker"}, request_id)
    assert denied.value.code == "FORBIDDEN"
    conn.rollback()


def test_new_recommendation_preserves_old_reviews_and_does_not_copy_approval(client, conn, login):
    case_id, run_id, items = _prepare_case_with_recommendations(client, conn, login)
    worker_headers = login("worker1")
    guardian_headers = login("guardian1")
    approved_item = next(row for row in items if row["kind"] == "service")["id"]
    response = client.post(
        f"/api/v1/recommendations/{approved_item}/review",
        json={"action": "approved", "reason": "승인 근거", "guardian_message": "승인 안내"},
        headers=worker_headers,
    )
    assert response.status_code == 200
    assert client.get(f"/api/v1/me/recommendations/{approved_item}", headers=guardian_headers).status_code == 200

    # New recommendation run (question forces a fresh agent run).
    new_run = client.post(
        "/api/v1/agent/ask",
        json={"case_id": case_id, "question": "새로운 추천을 다시 확인해 주세요."},
        headers=worker_headers,
    )
    assert new_run.status_code == 200, new_run.text
    new_run_id = new_run.json()["run_id"]
    assert new_run_id != run_id
    new_items = conn.execute("SELECT * FROM recommendation_items WHERE agent_run_id = %s", (new_run_id,)).fetchall()
    conn.commit()
    assert new_items
    assert all(row["review_status"] == "pending" for row in new_items)
    old_item = conn.execute("SELECT review_status FROM recommendation_items WHERE id = %s", (approved_item,)).fetchone()
    old_events = conn.execute(
        "SELECT count(*) AS n FROM recommendation_review_events WHERE recommendation_item_id = %s", (approved_item,)
    ).fetchone()
    conn.commit()
    assert old_item["review_status"] == "approved"
    assert old_events["n"] == 1

    # Old approval is preserved in history but not shown for the new pending recommendation set.
    assert client.get("/api/v1/me/recommendations", headers=guardian_headers).json()["items"] == []
    assert client.get(f"/api/v1/me/recommendations/{approved_item}", headers=guardian_headers).status_code == 403

    # Reclassify creates a new revision of the same run with pending items; old items stay.
    recon = agent_service.reclassify(
        conn, case_id, {"ltc_grade": "yes", "lives_alone": "yes", "low_income": "yes"}, None
    )
    conn.commit()
    assert recon is not None
    revisions = conn.execute(
        "SELECT recommendation_revision, count(*) AS n FROM recommendation_items WHERE agent_run_id = %s "
        "GROUP BY recommendation_revision ORDER BY recommendation_revision",
        (new_run_id,),
    ).fetchall()
    conn.commit()
    assert len(revisions) == 2
    latest_items = conn.execute(
        "SELECT review_status FROM recommendation_items WHERE agent_run_id = %s AND recommendation_revision = %s",
        (new_run_id, max(row["recommendation_revision"] for row in revisions)),
    ).fetchall()
    conn.commit()
    assert all(row["review_status"] == "pending" for row in latest_items)
    assert conn.execute("SELECT review_status FROM recommendation_items WHERE id = %s", (approved_item,)).fetchone()["review_status"] == "approved"
    conn.commit()


def test_concurrent_guardian_requests_single_row(seeded, connect_dict, client, conn, login):
    case_id, run_id, items = _prepare_case_with_recommendations(client, conn, login)
    approved = next(row for row in items if row["kind"] == "service")["id"]
    response = client.post(
        f"/api/v1/recommendations/{approved}/review",
        json={"action": "approved", "reason": "승인", "guardian_message": "안내"},
        headers=login("worker1"),
    )
    assert response.status_code == 200
    guardian = _guardian(conn)
    barrier = threading.Barrier(2)
    outcome: list[str] = []

    def request_from_connection():
        connection = connect_dict()
        barrier.wait(timeout=5)
        try:
            recommendation_service.request_service_help(connection, guardian, approved)
            connection.commit()
            outcome.append("ok")
        except ApiError as exc:
            connection.rollback()
            outcome.append(exc.code)
        except Exception as exc:  # pragma: no cover
            connection.rollback()
            outcome.append(type(exc).__name__)

    threads = [threading.Thread(target=request_from_connection) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert sorted(outcome) == ["CONFLICT", "ok"]
    assert conn.execute(
        "SELECT count(*) AS n FROM guardian_service_requests WHERE recommendation_item_id = %s", (approved,)
    ).fetchone()["n"] == 1
    conn.commit()


def test_excluded_and_low_confidence_recommendations_cannot_be_approved(client, conn, login):
    welfare_service.load_samples(conn)
    conn.commit()
    _seed_mobility_profile(conn, 1)
    case_id = _make_case(conn, 1)  # elder1 has virtual_history using 노인맞춤돌봄
    conn.commit()
    response = client.post("/api/v1/agent/ask", json={"case_id": case_id}, headers=login("worker1"))
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    items = conn.execute("SELECT * FROM recommendation_items WHERE agent_run_id = %s", (run_id,)).fetchall()
    conn.commit()
    excluded = next(row for row in items if row["service_id"] == "WLF00003191")
    assert excluded["group_name"] == "excluded"
    worker_headers = login("worker1")
    denied = client.post(
        f"/api/v1/recommendations/{excluded['id']}/review",
        json={"action": "approved", "reason": "확인", "guardian_message": "안내"},
        headers=worker_headers,
    )
    assert denied.status_code == 409 and denied.json()["error"]["code"] == "CONFLICT"
    worker_id = _worker(conn)["id"]
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO recommendation_review_events(recommendation_item_id, action, reviewer_id, reason, guardian_message) "
            "VALUES (%s, 'approved', %s, '확인', '안내')",
            (excluded["id"], worker_id),
        )
        conn.commit()
    conn.rollback()

    normal_item = next(row for row in items if row["group_name"] != "excluded")
    conn.execute(
        "UPDATE recommendation_items SET data_confidence = %s WHERE id = %s",
        (Jsonb({"level": "medium", "format_version": "confidence-v1", "missing_signals": ["steps"]}), normal_item["id"]),
    )
    conn.commit()
    low_conf = client.post(
        f"/api/v1/recommendations/{normal_item['id']}/review",
        json={"action": "approved", "reason": "확인", "guardian_message": "안내"},
        headers=worker_headers,
    )
    assert low_conf.status_code == 409 and low_conf.json()["error"]["code"] == "CONFLICT"
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO recommendation_review_events(recommendation_item_id, action, reviewer_id, reason, guardian_message) "
            "VALUES (%s, 'approved', %s, '확인', '안내')",
            (normal_item["id"], worker_id),
        )
        conn.commit()
    conn.rollback()
    # held/rejected decisions are still allowed for low-confidence or excluded items.
    held = client.post(
        f"/api/v1/recommendations/{normal_item['id']}/review",
        json={"action": "held", "reason": "자료가 부족해 보류합니다."},
        headers=worker_headers,
    )
    assert held.status_code == 200 and held.json()["review_status"] == "held"


def test_previous_approval_hidden_when_new_analysis_has_no_candidates_or_bad_quality(client, conn, login):
    case_id, run_id, items = _prepare_case_with_recommendations(client, conn, login)
    worker_headers = login("worker1")
    guardian_headers = login("guardian1")
    approved_item = next(row for row in items if row["kind"] == "service")["id"]
    assert client.post(
        f"/api/v1/recommendations/{approved_item}/review",
        json={"action": "approved", "reason": "승인", "guardian_message": "안내"},
        headers=worker_headers,
    ).status_code == 200
    request_resp = client.post(f"/api/v1/me/recommendations/{approved_item}/request", headers=guardian_headers)
    assert request_resp.status_code == 200
    request_id = request_resp.json()["id"]

    # 1) New analysis has no candidates (steady, no safety, no recommendations).
    conn.execute("DELETE FROM daily_metrics WHERE elder_id = 2")
    start = date.today() - timedelta(days=27)
    for offset in range(28):
        conn.execute(
            "INSERT INTO daily_metrics(elder_id, date, source, valid, steps, gait_changed, still_max_min, "
            "stance_diff_pct, stride_cv_pct, heel_to_ball_ms) VALUES (2, %s, 'virtual', true, 4000, false, 95, 3.2, 3.1, 118)",
            (start + timedelta(days=offset),),
        )
    conn.execute(
        "UPDATE care_scores SET trend = 'stable', change_date = NULL WHERE elder_id = 2"
    )
    conn.commit()
    new_run = client.post("/api/v1/agent/ask", json={"case_id": case_id}, headers=worker_headers)
    assert new_run.status_code == 200, new_run.text
    new_run_id = new_run.json()["run_id"]
    assert new_run_id != run_id
    assert conn.execute(
        "SELECT count(*) AS n FROM recommendation_items WHERE agent_run_id = %s", (new_run_id,)
    ).fetchone()["n"] == 0
    assert conn.execute(
        "SELECT recommendation_current_revision FROM agent_runs WHERE id = %s", (new_run_id,)
    ).fetchone()["recommendation_current_revision"] == 1
    conn.commit()
    assert client.get("/api/v1/me/recommendations", headers=guardian_headers).json()["items"] == []
    assert client.get(f"/api/v1/me/recommendations/{approved_item}", headers=guardian_headers).status_code == 403
    assert client.post(f"/api/v1/me/recommendations/{approved_item}/request", headers=guardian_headers).status_code == 403
    assert client.patch(
        f"/api/v1/service-requests/{request_id}",
        json={"status": "application_in_progress"},
        headers=worker_headers,
    ).status_code == 409
    # Old approval history still stored for audit.
    assert conn.execute("SELECT review_status FROM recommendation_items WHERE id = %s", (approved_item,)).fetchone()["review_status"] == "approved"
    conn.commit()

    # 2) New analysis has insufficient data quality (gait consent withdrawn -> blocked no_signal).
    worker_id = _worker(conn)["id"]
    conn.execute(
        "INSERT INTO consents(elder_id, scope, granted, changed_by, changed_at) VALUES (2, 'gait', false, %s, now())",
        (worker_id,),
    )
    conn.commit()
    bad_run = client.post("/api/v1/agent/ask", json={"case_id": case_id}, headers=worker_headers)
    assert bad_run.status_code == 200, bad_run.text
    bad_run_id = bad_run.json()["run_id"]
    assert bad_run.json()["classification"]["blocked"] == "no_signal"
    assert conn.execute(
        "SELECT count(*) AS n FROM recommendation_items WHERE agent_run_id = %s", (bad_run_id,)
    ).fetchone()["n"] == 0
    conn.commit()
    assert client.get("/api/v1/me/recommendations", headers=guardian_headers).json()["items"] == []
    assert client.get(f"/api/v1/me/recommendations/{approved_item}", headers=guardian_headers).status_code == 403
    assert client.post(f"/api/v1/me/recommendations/{approved_item}/request", headers=guardian_headers).status_code == 403
    assert client.patch(
        f"/api/v1/service-requests/{request_id}",
        json={"status": "application_in_progress"},
        headers=worker_headers,
    ).status_code == 409


def test_consultation_service_links_and_recommendation_requests_cannot_duplicate(client, conn, login):
    case_id, run_id, items = _prepare_case_with_recommendations(client, conn, login)
    worker_headers = login("worker1")
    guardian_headers = login("guardian1")
    service_items = [row for row in items if row["kind"] == "service"]
    first, second = service_items[0], service_items[1]
    for row in (first, second):
        assert client.post(
            f"/api/v1/recommendations/{row['id']}/review",
            json={"action": "approved", "reason": "승인", "guardian_message": "안내"},
            headers=worker_headers,
        ).status_code == 200

    # Existing consultation link already requested for the same service blocks new guardian request.
    worker_id = _worker(conn)["id"]
    consult_id = conn.execute(
        "INSERT INTO consults(case_id, worker_id, held_at, summary, decision) "
        "VALUES (%s, %s, now(), '상담 기록', 'link') RETURNING id",
        (case_id, worker_id),
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO service_links(case_id, consult_id, source, service_id, place_id, name, status, requested_at) "
        "VALUES (%s, %s, %s, %s, NULL, %s, 'proposed', now())",
        (case_id, consult_id, first["source"], first["service_id"], first["name"]),
    )
    conn.commit()
    duplicate = client.post(f"/api/v1/me/recommendations/{first['id']}/request", headers=guardian_headers)
    assert duplicate.status_code == 409 and duplicate.json()["error"]["code"] == "CONFLICT"
    guardian_user = _guardian(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO guardian_service_requests(recommendation_item_id, case_id, elder_id, guardian_user_id) "
            "VALUES (%s, %s, %s, %s)",
            (first["id"], first["case_id"], first["elder_id"], guardian_user["id"]),
        )
        conn.commit()
    conn.rollback()

    # Existing recommendation request blocks a new consultation link application request for same service.
    request_resp = client.post(f"/api/v1/me/recommendations/{second['id']}/request", headers=guardian_headers)
    assert request_resp.status_code == 200, request_resp.text
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO service_links(case_id, consult_id, source, service_id, place_id, name, status, requested_at) "
            "VALUES (%s, %s, %s, %s, NULL, %s, 'applied', now())",
            (case_id, consult_id, second["source"], second["service_id"], second["name"]),
        )
        conn.commit()
    conn.rollback()
    # Unrequested proposed consultation link is still allowed without duplicate request.
    proposed = conn.execute(
        "INSERT INTO service_links(case_id, consult_id, source, service_id, place_id, name, status) "
        "VALUES (%s, %s, %s, %s, NULL, %s, 'proposed') RETURNING id",
        (case_id, consult_id, second["source"], second["service_id"], second["name"]),
    ).fetchone()
    conn.commit()
    assert proposed["id"]


def test_location_consent_ttl_accuracy_revoke_delete_and_nearby(client, conn, login):
    welfare_service.load_samples(conn)
    conn.commit()
    elder_headers = login("elder2")  # linked to elder 2
    worker_headers = login("worker1")
    admin_headers = login("admin1")
    assert client.put("/api/v1/elders/2/location-consent", json={"granted": True}, headers=elder_headers).status_code == 200

    # Location endpoint requires consent from a linked user/admin; guardian/worker cannot manage.
    assert client.post(
        "/api/v1/elders/2/location",
        json={"lat": 37.5626727, "lng": 126.9462699, "accuracy_m": 20},
        headers=elder_headers,
    ).status_code == 200
    assert client.put("/api/v1/elders/2/location-consent", json={"granted": True}, headers=login("guardian1")).status_code == 403
    assert client.put("/api/v1/elders/1/location-consent", json={"granted": True}, headers=elder_headers).status_code == 403

    meta = client.get("/api/v1/elders/2/location", headers=elder_headers)
    assert meta.status_code == 200
    meta_json = meta.json()
    assert meta_json["consent"] is True and meta_json["has_location"] is True
    assert "lat" not in meta_json and "lng" not in meta_json
    assert meta_json["expires_at"] is not None and meta_json["captured_at"] is not None
    assert meta_json["accuracy_m"] == 20

    # Nearby search uses the consented fresh location on the server and returns no personal coordinates.
    nearby = client.get("/api/v1/places/nearby?elder_id=2&types=meal&radius_m=500", headers=worker_headers)
    assert nearby.status_code == 200, nearby.text
    nearby_items = nearby.json()["items"]
    assert nearby_items
    assert any(item["name"] == "이대종합사회복지관" and item["distance_m"] is not None and item["distance_m"] < 100 for item in nearby_items)
    assert "lat" not in nearby.json() and "lng" not in nearby.json()

    # Coarse accuracy is stored but not used as a valid location.
    assert client.delete("/api/v1/elders/2/location", headers=elder_headers).status_code == 200
    assert client.post(
        "/api/v1/elders/2/location",
        json={"lat": 37.5626727, "lng": 126.9462699, "accuracy_m": 500},
        headers=elder_headers,
    ).status_code == 200
    meta_coarse = client.get("/api/v1/elders/2/location", headers=elder_headers).json()
    assert meta_coarse["has_location"] is False
    coarse_nearby = client.get("/api/v1/places/nearby?elder_id=2&types=meal&radius_m=500", headers=worker_headers)
    assert all(item["distance_m"] is None for item in coarse_nearby.json()["items"])  # falls back to dong center (unknown/null)

    # Fresh accurate location again, then verify expired row is ignored/purged.
    assert client.post(
        "/api/v1/elders/2/location",
        json={"lat": 37.5626727, "lng": 126.9462699, "accuracy_m": 10},
        headers=elder_headers,
    ).status_code == 200
    consent_id = conn.execute(
        "SELECT id FROM consents WHERE elder_id=2 AND scope='location' AND granted=true ORDER BY changed_at DESC, id DESC LIMIT 1"
    ).fetchone()["id"]
    conn.execute("DELETE FROM elder_locations WHERE elder_id=2")
    conn.execute(
        "INSERT INTO elder_locations(elder_id, lat, lng, accuracy_m, source, consent_id, captured_at, expires_at) "
        "VALUES (2, 37.5626727, 126.9462699, 5, 'phone', %s, now() - interval '2 hours', now() - interval '1 hour')",
        (consent_id,),
    )
    conn.commit()
    assert location_service.latest_valid_location(conn, 2) is None
    assert conn.execute("SELECT count(*) AS n FROM elder_locations WHERE elder_id=2").fetchone()["n"] == 0
    conn.commit()
    assert client.get("/api/v1/elders/2/location", headers=elder_headers).json()["has_location"] is False

    # Old/expired captured_at is rejected; direct DB insert without location consent also fails.
    old_captured = client.post(
        "/api/v1/elders/2/location",
        json={"lat": 37.5626727, "lng": 126.9462699, "accuracy_m": 10,
              "captured_at": "2020-01-01T00:00:00+09:00"},
        headers=elder_headers,
    )
    assert old_captured.status_code == 400
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "INSERT INTO elder_locations(elder_id, lat, lng, accuracy_m, source, consent_id, captured_at, expires_at) "
            "VALUES (2, 37.5, 127.0, 10, 'phone', %s, now(), now() + interval '10 minutes')",
            (consent_id + 99999,),
        )
        conn.commit()
    conn.rollback()

    # Revocation deletes stored locations and blocks future recording.
    assert client.put("/api/v1/elders/2/location-consent", json={"granted": False}, headers=elder_headers).status_code == 200
    assert conn.execute("SELECT count(*) AS n FROM elder_locations WHERE elder_id=2").fetchone()["n"] == 0
    conn.commit()
    denied = client.post(
        "/api/v1/elders/2/location",
        json={"lat": 37.5626727, "lng": 126.9462699, "accuracy_m": 10},
        headers=elder_headers,
    )
    assert denied.status_code == 403

    # Re-consent, record, then explicit delete keeps consent but removes snapshots.
    assert client.put("/api/v1/elders/2/location-consent", json={"granted": True}, headers=admin_headers).status_code == 200
    assert client.post(
        "/api/v1/elders/2/location",
        json={"lat": 37.5626727, "lng": 126.9462699, "accuracy_m": 10},
        headers=admin_headers,
    ).status_code == 200
    assert client.delete("/api/v1/elders/2/location", headers=admin_headers).json()["deleted"] >= 1
    assert client.get("/api/v1/elders/2/location", headers=elder_headers).json()["has_location"] is False
    assert client.get("/api/v1/elders/2/location", headers=elder_headers).json()["consent"] is True
