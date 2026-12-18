from __future__ import annotations

import hashlib
import threading
import time
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.core.access import check_elder
from app.core.auth import encode_token, require, verify_device_key, verify_password
from app.core.config import ConfigError, get_settings
from app.core.consent import has_consent
from app.core.errors import ApiError
from app.core.jobs import JobScheduler
from app.core.time import iso, now_kst
from app.seed import seed

TEST_DEMO_PASSWORD = "b01-v3-test-demo-password"
TEST_DEVICE_KEYS = "SL01-L:b01-v3-test-left-key,SL01-R:b01-v3-test-right-key"
ACCOUNT_ROLES = ["worker1", "guardian1", "guardian2", "guardian3", "elder1", "elder2", "admin1"]


def _assert_error(response, status: int, code: str):
    assert response.status_code == status, response.text
    body = response.json()
    assert set(body) == {"error"}
    error = body["error"]
    assert set(error) == {"code", "message", "detail"}
    assert error["code"] == code
    assert isinstance(error["message"], str) and error["message"]
    assert isinstance(error["detail"], dict)


def test_health_without_login_and_db_outage(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "db": True}

    from app.core import db

    def failing_connection():
        raise psycopg.OperationalError("simulated database outage")
        yield  # pragma: no cover

    client.app.dependency_overrides[db.get_conn] = failing_connection
    response = client.get("/api/v1/health")
    _assert_error(response, 503, "UPSTREAM")


def test_all_accounts_login_and_me_only_returns_linked_elders(client):
    expectations = {
        "worker1": ("worker", None, [1, 2, 3, 4, 5, 6, 7, 8, 9]),
        "guardian1": ("guardian", 2, [2, 9]),
        "guardian2": ("guardian", 1, [1]),
        "guardian3": ("guardian", 3, [3, 5, 6, 7]),
        "elder1": ("elder", 9, [9]),
        "elder2": ("elder", 2, [2]),
        "admin1": ("admin", None, [1, 2, 3, 4, 5, 6, 7, 8, 9]),
    }
    for username in ACCOUNT_ROLES:
        response = client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": TEST_DEMO_PASSWORD},
        )
        assert response.status_code == 200, (username, response.text)
        data = response.json()
        assert set(data) == {"token", "role", "user_id", "elder_id"}
        assert isinstance(data["token"], str) and data["token"]
        assert isinstance(data["user_id"], int)
        role, elder_id, linked_ids = expectations[username]
        assert data["role"] == role
        assert data["elder_id"] == elder_id

        me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {data['token']}"})
        assert me.status_code == 200, me.text
        me_data = me.json()
        assert set(me_data) == {"user_id", "role", "display_name", "elders"}
        assert me_data["user_id"] == data["user_id"]
        assert me_data["role"] == role
        assert isinstance(me_data["display_name"], str) and me_data["display_name"]
        assert [item["id"] for item in me_data["elders"]] == linked_ids
        assert all(set(item) == {"id", "alias"} for item in me_data["elders"])
        text = me.text
        assert "password_hash" not in text
        assert "token" not in text


def test_login_failures_have_identical_response(client):
    wrong = client.post("/api/v1/auth/login", json={"username": "worker1", "password": "wrong-password"})
    missing = client.post("/api/v1/auth/login", json={"username": "no_such_user", "password": "wrong-password"})
    assert wrong.status_code == 401
    assert missing.status_code == 401
    assert wrong.json() == missing.json() == {
        "error": {
            "code": "UNAUTHORIZED",
            "message": "아이디나 비밀번호가 맞지 않습니다",
            "detail": {},
        }
    }


def test_validation_errors_become_400_and_unknown_api_path_is_json_404(client):
    response = client.post("/api/v1/auth/login", json={"username": "worker1"})
    _assert_error(response, 400, "VALIDATION")
    assert response.json()["error"]["detail"] == {"field": "password"}

    response = client.post("/api/v1/auth/login", json={"password": "x"})
    _assert_error(response, 400, "VALIDATION")
    assert response.json()["error"]["detail"] == {"field": "username"}

    response = client.get("/api/v1/no-such-path")
    _assert_error(response, 404, "NOT_FOUND")


def test_token_tamper_expiry_role_mismatch_and_missing(client):
    login = client.post("/api/v1/auth/login", json={"username": "worker1", "password": TEST_DEMO_PASSWORD})
    assert login.status_code == 200
    token = login.json()["token"]
    user_id = login.json()["user_id"]

    assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code == 200

    tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
    _assert_error(
        client.get("/api/v1/me", headers={"Authorization": f"Bearer {tampered}"}),
        401,
        "UNAUTHORIZED",
    )

    expired = encode_token(user_id, "worker", ttl_seconds=-10)
    _assert_error(
        client.get("/api/v1/me", headers={"Authorization": f"Bearer {expired}"}),
        401,
        "UNAUTHORIZED",
    )

    guardian_login = client.post(
        "/api/v1/auth/login", json={"username": "guardian1", "password": TEST_DEMO_PASSWORD}
    )
    guardian_id = guardian_login.json()["user_id"]
    forged_role = encode_token(guardian_id, "worker")
    _assert_error(
        client.get("/api/v1/me", headers={"Authorization": f"Bearer {forged_role}"}),
        401,
        "UNAUTHORIZED",
    )

    _assert_error(client.get("/api/v1/me"), 401, "UNAUTHORIZED")
    _assert_error(client.get("/api/v1/me", headers={"Authorization": token}), 401, "UNAUTHORIZED")


def test_require_rejects_other_roles(client, login):
    def worker_only(user=Depends(require("worker"))):
        return {"ok": True, "user_id": user["id"], "role": user["role"]}

    client.app.add_api_route("/api/v1/_test/worker-only", worker_only, methods=["GET"])

    assert client.get("/api/v1/_test/worker-only", headers=login("worker1")).status_code == 200
    for username in ("guardian1", "elder1", "admin1"):
        response = client.get("/api/v1/_test/worker-only", headers=login(username))
        _assert_error(response, 403, "FORBIDDEN")


def test_device_key_is_separate_from_user_bearer_auth(client, conn, login):
    # X-Device-Key alone must not authenticate a user endpoint.
    response = client.get("/api/v1/me", headers={"X-Device-Key": "b01-v3-test-left-key"})
    _assert_error(response, 401, "UNAUTHORIZED")

    device = verify_device_key(conn, "SL01-L", "b01-v3-test-left-key")
    assert device == {"device_id": "SL01-L", "elder_id": 9, "side": "L", "key_hash": hashlib.sha256(b"b01-v3-test-left-key").hexdigest()}

    with pytest.raises(ApiError) as wrong:
        verify_device_key(conn, "SL01-L", "wrong-key")
    assert wrong.value.code == "UNAUTHORIZED"
    with pytest.raises(ApiError) as missing:
        verify_device_key(conn, "NO-SUCH-DEVICE", "b01-v3-test-left-key")
    assert missing.value.code == "UNAUTHORIZED"

    # A user Bearer token does not act as a device key.
    with pytest.raises(ApiError) as user_token:
        verify_device_key(conn, "SL01-L", login("worker1")["Authorization"].split(" ", 1)[1])
    assert user_token.value.code == "UNAUTHORIZED"


def test_check_elder_roles_access_logs_and_missing_target(conn):
    def user(username: str) -> dict:
        return conn.execute(
            "SELECT id, role, username, display_name FROM users WHERE username = %s", (username,)
        ).fetchone()

    def log_count() -> int:
        return conn.execute("SELECT count(*) AS n FROM access_logs").fetchone()["n"]

    before = log_count()
    elder = check_elder(conn, user("guardian1"), 2)
    conn.commit()
    assert elder["id"] == 2
    assert log_count() == before + 1

    check_elder(conn, user("guardian1"), 9, log=False)
    check_elder(conn, user("guardian2"), 1)
    for elder_id in (3, 5, 6, 7):
        check_elder(conn, user("guardian3"), elder_id, log=False)
    check_elder(conn, user("worker1"), 1, log=False)
    check_elder(conn, user("admin1"), 5, log=False)
    check_elder(conn, user("elder1"), 9, log=False)
    check_elder(conn, user("elder2"), 2, log=False)
    conn.commit()

    with pytest.raises(ApiError) as denied:
        check_elder(conn, user("guardian1"), 1)
    assert denied.value.code == "FORBIDDEN"
    assert denied.value.status_code == 403
    with pytest.raises(ApiError) as denied:
        check_elder(conn, user("guardian3"), 2)
    assert denied.value.code == "FORBIDDEN"
    with pytest.raises(ApiError) as denied:
        check_elder(conn, user("elder1"), 2)
    assert denied.value.code == "FORBIDDEN"
    with pytest.raises(ApiError) as missing:
        check_elder(conn, user("admin1"), 99999)
    assert missing.value.code == "NOT_FOUND"
    assert missing.value.status_code == 404
    conn.rollback()


def test_has_consent_uses_latest_row_and_id_tiebreak(conn):
    assert has_consent(conn, 1, "gait") is True
    assert has_consent(conn, 1, "guardian_alert") is True
    assert has_consent(conn, 4, "gait") is True
    assert has_consent(conn, 4, "guardian_alert") is False
    assert has_consent(conn, 8, "guardian_alert") is False
    assert has_consent(conn, 9, "guardian_alert") is True
    assert has_consent(conn, 99999, "gait") is False

    worker_id = conn.execute("SELECT id FROM users WHERE username = 'worker1'").fetchone()["id"]
    same_time = datetime(2030, 1, 1, tzinfo=timezone.utc)
    conn.execute(
        "INSERT INTO consents(elder_id, scope, granted, changed_by, changed_at) "
        "VALUES (4, 'guardian_alert', true, %s, %s)",
        (worker_id, same_time),
    )
    conn.execute(
        "INSERT INTO consents(elder_id, scope, granted, changed_by, changed_at) "
        "VALUES (4, 'guardian_alert', false, %s, %s)",
        (worker_id, same_time),
    )
    conn.commit()
    assert has_consent(conn, 4, "guardian_alert") is False

    conn.execute(
        "INSERT INTO consents(elder_id, scope, granted, changed_by, changed_at) "
        "VALUES (4, 'guardian_alert', true, %s, %s)",
        (worker_id, same_time),
    )
    conn.commit()
    assert has_consent(conn, 4, "guardian_alert") is True


def test_time_helpers_use_kst():
    utc_dt = datetime(2026, 12, 18, 15, 0, tzinfo=timezone.utc)
    assert iso(utc_dt) == "2026-12-19T00:00:00+09:00"
    assert iso(None) is None
    current = now_kst()
    assert current.utcoffset() == timedelta(hours=9)


def test_seed_is_idempotent_and_leaves_demo_measurements_empty(seeded, conn):
    seed(conn)
    conn.commit()

    assert conn.execute("SELECT count(*) AS n FROM users").fetchone()["n"] == 7
    assert conn.execute("SELECT count(*) AS n FROM elders").fetchone()["n"] == 9
    assert conn.execute("SELECT count(*) AS n FROM guardians").fetchone()["n"] == 7
    assert conn.execute("SELECT count(*) AS n FROM consents").fetchone()["n"] == 18
    assert conn.execute("SELECT count(*) AS n FROM devices").fetchone()["n"] == 2

    roles = {
        row["role"]: row["n"]
        for row in conn.execute("SELECT role, count(*) AS n FROM users GROUP BY role").fetchall()
    }
    assert roles == {"worker": 1, "guardian": 3, "elder": 2, "admin": 1}

    users = {
        row["username"]: row
        for row in conn.execute("SELECT id, username, role, password_hash FROM users").fetchall()
    }
    assert set(users) == set(ACCOUNT_ROLES)
    for row in users.values():
        assert row["password_hash"] != TEST_DEMO_PASSWORD
        assert row["password_hash"].startswith("scrypt$")
        assert verify_password(TEST_DEMO_PASSWORD, row["password_hash"]) is True

    elders = {
        row["id"]: row
        for row in conn.execute(
            "SELECT id, alias, birth_year, dong, region_code, is_demo, virtual_history, "
            "worker_id, user_id FROM elders ORDER BY id"
        ).fetchall()
    }
    expected_aliases = [
        "어르신 A", "어르신 B", "어르신 C", "어르신 D", "어르신 E",
        "어르신 F", "어르신 G", "어르신 H", "시연자",
    ]
    assert [elders[i]["alias"] for i in range(1, 10)] == expected_aliases
    assert [elders[i]["birth_year"] for i in range(1, 10)] == [
        1948, 1945, 1942, 1951, 1947, 1954, 1949, 1943, None
    ]
    assert [elders[i]["dong"] for i in range(1, 10)] == [
        "신당동", "황학동", "약수동", "다산동", "중림동", "필동", "청구동", "회현동", "신당동"
    ]
    assert all(elders[i]["region_code"] == "11140" for i in range(1, 10))
    assert all(elders[i]["worker_id"] == users["worker1"]["id"] for i in range(1, 10))
    assert [elders[i]["is_demo"] for i in range(1, 10)] == [True] * 8 + [False]
    assert elders[2]["user_id"] == users["elder2"]["id"]
    assert elders[9]["user_id"] == users["elder1"]["id"]
    assert elders[1]["virtual_history"] == [{"name": "노인맞춤돌봄서비스", "status": "using"}]
    assert elders[2]["virtual_history"] == [{"name": "급식·돌봄 지원", "status": "unknown"}]
    assert elders[4]["virtual_history"] == [{"name": "노인맞춤돌봄서비스", "status": "using"}]
    assert elders[3]["virtual_history"] == []

    links = {
        (row["elder_id"], row["user_id"]): row["relation"]
        for row in conn.execute("SELECT elder_id, user_id, relation FROM guardians").fetchall()
    }
    assert links == {
        (1, users["guardian2"]["id"]): "자녀",
        (2, users["guardian1"]["id"]): "자녀",
        (3, users["guardian3"]["id"]): "배우자",
        (5, users["guardian3"]["id"]): "자녀",
        (6, users["guardian3"]["id"]): "형제",
        (7, users["guardian3"]["id"]): "자녀",
        (9, users["guardian1"]["id"]): "자녀",
    }

    for elder_id in range(1, 10):
        assert has_consent(conn, elder_id, "gait") is True
        assert has_consent(conn, elder_id, "guardian_alert") is (elder_id in {1, 2, 3, 5, 6, 7, 9})

    devices = {
        row["device_id"]: row
        for row in conn.execute("SELECT device_id, elder_id, side, key_hash FROM devices").fetchall()
    }
    assert set(devices) == {"SL01-L", "SL01-R"}
    expected_hashes = {
        "SL01-L": hashlib.sha256("b01-v3-test-left-key".encode()).hexdigest(),
        "SL01-R": hashlib.sha256("b01-v3-test-right-key".encode()).hexdigest(),
    }
    for device_id, row in devices.items():
        assert row["elder_id"] == 9
        assert row["side"] == device_id[-1]
        assert row["key_hash"] == expected_hashes[device_id]
        assert "b01-v3-test" not in row["key_hash"]
    assert TEST_DEVICE_KEYS not in str(devices)

    empty_tables = [
        "gait_batches", "ingest_receipts", "gait_profiles", "step_cycles",
        "minute_stats", "daily_metrics", "baselines", "care_scores", "cases",
        "checkins", "consults", "service_links", "elder_reports", "notifications",
        "push_subscriptions", "welfare_services", "places", "weather_alerts",
        "cache_status", "agent_runs", "case_events", "demo_runs", "notification_outbox",
        "rag_documents", "rag_chunks", "rag_retrievals",
    ]
    for table in empty_tables:
        assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0, table

    # Repeated seed keeps counts and password/device hashes stable and preserves consent history.
    hashes_before = {name: row["password_hash"] for name, row in users.items()}
    device_hashes_before = {key: row["key_hash"] for key, row in devices.items()}
    worker_id = users["worker1"]["id"]
    conn.execute(
        "INSERT INTO consents(elder_id, scope, granted, changed_by, changed_at) "
        "VALUES (9, 'gait', false, %s, now())",
        (worker_id,),
    )
    conn.commit()
    assert conn.execute("SELECT count(*) AS n FROM consents").fetchone()["n"] == 19

    seed(conn)
    conn.commit()
    assert conn.execute("SELECT count(*) AS n FROM users").fetchone()["n"] == 7
    assert conn.execute("SELECT count(*) AS n FROM elders").fetchone()["n"] == 9
    assert conn.execute("SELECT count(*) AS n FROM guardians").fetchone()["n"] == 7
    assert conn.execute("SELECT count(*) AS n FROM consents").fetchone()["n"] == 19
    assert conn.execute("SELECT count(*) AS n FROM devices").fetchone()["n"] == 2
    assert has_consent(conn, 9, "gait") is False
    hashes_after = {
        row["username"]: row["password_hash"]
        for row in conn.execute(
            "SELECT username, password_hash FROM users WHERE username = ANY(%s)",
            (ACCOUNT_ROLES,),
        ).fetchall()
    }
    assert hashes_after == hashes_before
    device_hashes_after = {
        row["device_id"]: row["key_hash"]
        for row in conn.execute("SELECT device_id, key_hash FROM devices").fetchall()
    }
    assert device_hashes_after == device_hashes_before


def test_seed_without_device_keys_does_not_register_slippers(migrated, connect_dict):
    conn = connect_dict()
    seed(conn, demo_password="test-password", device_keys="")
    conn.commit()
    assert conn.execute("SELECT count(*) AS n FROM devices").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM users").fetchone()["n"] == 7
    assert conn.execute("SELECT count(*) AS n FROM elders").fetchone()["n"] == 9
    assert conn.execute("SELECT count(*) AS n FROM consents").fetchone()["n"] == 18


def test_job_scheduler_isolates_errors_and_prevents_overlap():
    scheduler = JobScheduler()
    good_runs = []
    active = 0
    max_active = 0
    lock = threading.Lock()
    stop_when_done = threading.Event()

    def failing_job():
        raise RuntimeError("boom")

    def good_job():
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.03)
        with lock:
            active -= 1
            good_runs.append(1)
            if len(good_runs) >= 2:
                stop_when_done.set()

    scheduler.start([(0.01, failing_job), (0.01, good_job)])
    try:
        assert stop_when_done.wait(timeout=3)
        time.sleep(0.05)
        assert len(good_runs) >= 2
        assert max_active == 1
    finally:
        scheduler.stop()
    assert max_active == 1


def test_stub_services_raise_not_implemented():
    from app.analysis import service as analysis_service
    from app.cases import service as cases_service
    from app.ingest import service as ingest_service
    from app.notifications import service as notifications_service

    calls = [
        lambda: notifications_service.notify(None, 1, "case_escalated", "t", "b"),
    ]
    for call in calls:
        with pytest.raises(NotImplementedError):
            call()


def date_min():
    from datetime import date

    return date(2026, 12, 19)


def test_config_error_names_missing_variables_without_values(monkeypatch):
    monkeypatch.delenv("SECRET_KEY")
    monkeypatch.delenv("DEMO_PASSWORD")
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(ConfigError) as exc:
        get_settings()
    message = str(exc.value)
    assert "DATABASE_URL" in message
    assert "SECRET_KEY" in message
    assert "DEMO_PASSWORD" in message
    assert TEST_DEMO_PASSWORD not in message
    assert "b01-v3-test-secret-key" not in message


def test_conditional_spa_serving_and_api_404(tmp_path):
    from app.main import create_app

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html><body>SPA_INDEX</body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('spa');", encoding="utf-8")
    (dist / ".env").write_text("LEAK=should-not-serve\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "secret.md").write_text("secret", encoding="utf-8")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "service-matching.json").write_text("{}", encoding="utf-8")
    (tmp_path / "AGENTS.md").write_text("root file", encoding="utf-8")

    application = create_app(enable_jobs=False, dist_dir=dist)
    with TestClient(application) as http:
        assert http.get("/").status_code == 200
        assert "SPA_INDEX" in http.get("/worker/elders").text
        assert http.get("/assets/app.js").text == "console.log('spa');"
        assert http.get("/worker/elders").headers["content-type"].startswith("text/html")

        _assert_error(http.get("/api/v1/nope"), 404, "NOT_FOUND")
        for blocked in ("/.env", "/docs/secret.md", "/data/service-matching.json", "/AGENTS.md", "/server/migrations/001_init.sql"):
            _assert_error(http.get(blocked), 404, "NOT_FOUND")
