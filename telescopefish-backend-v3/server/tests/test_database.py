from __future__ import annotations

import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.types.json import Jsonb

from app.core.migrate import ChecksumMismatchError, migrate, migration_checksum

SERVER_DIR = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = SERVER_DIR / "migrations"

BUSINESS_TABLES = {
    "users", "elders", "guardians", "consents", "access_logs", "devices",
    "gait_batches", "ingest_receipts", "gait_profiles", "step_cycles",
    "minute_stats", "daily_metrics", "baselines", "care_scores", "cases",
    "checkins", "consults", "service_links", "elder_reports", "notifications",
    "push_subscriptions", "welfare_services", "places", "weather_alerts",
    "cache_status", "agent_runs", "case_events", "demo_runs",
    "notification_outbox", "rag_documents", "rag_chunks", "rag_retrievals",
    "recommendation_items", "recommendation_review_events",
    "guardian_service_requests", "guardian_service_request_events", "elder_locations",
    "fall_events",
}

UPDATED_AT_TABLES = {
    "users", "elders", "guardians", "devices", "minute_stats", "daily_metrics",
    "baselines", "cases", "checkins", "service_links", "notifications",
    "push_subscriptions", "demo_runs", "notification_outbox",
    "welfare_services", "places", "weather_alerts", "cache_status",
    "agent_runs", "rag_documents", "fall_events",
}

EXPECTED_INDEXES = {
    "idx_elders_worker_region",
    "idx_guardians_user_elder",
    "idx_consents_elder_scope_changed",
    "idx_access_logs_target_at",
    "idx_gait_batches_device_t0",
    "idx_gait_batches_received_at",
    "idx_gait_profiles_elder_window_created",
    "idx_step_cycles_elder_source_heel",
    "idx_minute_stats_elder_source_minute",
    "idx_daily_metrics_elder_source_date",
    "idx_care_scores_elder_source_computed",
    "idx_cases_one_open_per_elder",
    "idx_cases_assignee_status_opened",
    "idx_checkins_one_pending_case",
    "idx_checkins_pending_deadline",
    "idx_checkins_target_sent",
    "idx_consults_case_held",
    "idx_service_links_case_service",
    "idx_service_links_case_place",
    "idx_elder_reports_elder_created",
    "idx_elder_reports_sos",
    "idx_notifications_user_created",
    "idx_notifications_user_read",
    "idx_push_subscriptions_user",
    "idx_welfare_services_region_source",
    "idx_places_kind_lat_lng",
    "idx_weather_alerts_region_starts",
    "idx_agent_runs_case_created",
    "idx_agent_runs_case_input_hash",
    "idx_case_events_case_occurred",
    "idx_demo_runs_one_running",
    "idx_demo_runs_status_next_tick",
    "idx_notification_outbox_pending",
    "idx_rag_documents_service_hash",
    "idx_rag_documents_place_hash",
    "idx_rag_documents_active_service",
    "idx_rag_documents_active_place",
    "idx_rag_chunks_document",
    "idx_rag_retrievals_agent_retrieved",
}


def _copy_migrations(dest: Path, names: list[str], append: dict[str, str] | None = None) -> Path:
    dest.mkdir(parents=True, exist_ok=False)
    for name in names:
        target = dest / name
        shutil.copyfile(MIGRATIONS_DIR / name, target)
        if append and name in append:
            with target.open("a", encoding="utf-8") as fh:
                fh.write(append[name])
    return dest


def _business_table_count(conn: psycopg.Connection, schema: str) -> int:
    row = conn.execute(
        "SELECT count(*) FROM pg_tables WHERE schemaname = %s AND tablename <> 'schema_migrations'",
        (schema,),
    ).fetchone()
    conn.commit()
    return int(row[0])


def _assert_db_error(conn: psycopg.Connection, expected: type[Exception], query: str, params=()):
    try:
        conn.execute(query, params)
        conn.commit()
    except expected as exc:
        conn.rollback()
        return exc
    except Exception:
        conn.rollback()
        raise
    pytest.fail("expected PostgreSQL to reject the statement, but it succeeded")


def _pk_columns(conn: psycopg.Connection, schema: str, table: str) -> list[str]:
    rows = conn.execute(
        """
        SELECT a.attname
        FROM pg_index i
        JOIN pg_class c ON c.oid = i.indrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        CROSS JOIN LATERAL unnest(i.indkey::smallint[]) WITH ORDINALITY AS k(attnum, ord)
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum
        WHERE n.nspname = %s AND c.relname = %s AND i.indisprimary
        ORDER BY k.ord
        """,
        (schema, table),
    ).fetchall()
    conn.commit()
    return [row[0] for row in rows]


def _blocking_duplicate(
    connect,
    query: str,
    params1: tuple,
    params2: tuple,
) -> None:
    """Hold an uncommitted row on connection 1; connection 2 must hit UNIQUE after commit."""
    c1 = connect()
    c2 = connect()
    entered = threading.Event()
    outcome: dict[str, object] = {}

    def second_insert() -> None:
        entered.set()
        try:
            c2.execute(query, params2)
            c2.commit()
            outcome["result"] = "committed"
        except psycopg.errors.UniqueViolation:
            c2.rollback()
            outcome["result"] = "unique_violation"
        except Exception as exc:  # pragma: no cover - surfaced to test
            c2.rollback()
            outcome["error"] = exc

    c1.execute(query, params1)
    thread = threading.Thread(target=second_insert)
    thread.start()
    assert entered.wait(timeout=5)
    time.sleep(0.25)
    c1.commit()
    thread.join(timeout=10)
    assert not thread.is_alive()
    if "error" in outcome:
        raise outcome["error"]  # type: ignore[misc]
    assert outcome.get("result") == "unique_violation"


@pytest.fixture
def base_data(migrated, connect):
    conn = connect()
    ids: dict[str, object] = {}

    ids["worker"] = conn.execute(
        "INSERT INTO users(role, username, password_hash, display_name) "
        "VALUES ('worker', 'worker_test', 'test_hash', '복지사 테스트') RETURNING id"
    ).fetchone()[0]
    ids["guardian_user"] = conn.execute(
        "INSERT INTO users(role, username, password_hash, display_name) "
        "VALUES ('guardian', 'guardian_test', 'test_hash', '보호자 테스트') RETURNING id"
    ).fetchone()[0]
    ids["elder_user"] = conn.execute(
        "INSERT INTO users(role, username, password_hash, display_name) "
        "VALUES ('elder', 'elder_test', 'test_hash', '어르신 계정') RETURNING id"
    ).fetchone()[0]
    ids["admin"] = conn.execute(
        "INSERT INTO users(role, username, password_hash, display_name) "
        "VALUES ('admin', 'admin_test', 'test_hash', '관리자 테스트') RETURNING id"
    ).fetchone()[0]

    worker = ids["worker"]
    ids["elder"] = conn.execute(
        "INSERT INTO elders(alias, birth_year, sex, region_code, dong, lat, lng, worker_id, user_id) "
        "VALUES ('어르신 테스트', 1940, 'F', '11140', '신당동', 37.55, 126.97, %s, %s) RETURNING id",
        (worker, ids["elder_user"]),
    ).fetchone()[0]
    elder = ids["elder"]

    conn.execute(
        "INSERT INTO guardians(elder_id, user_id, relation, priority) VALUES (%s, %s, 'child', 1)",
        (elder, ids["guardian_user"]),
    )
    conn.execute(
        "INSERT INTO consents(elder_id, scope, granted, changed_by, changed_at) "
        "VALUES (%s, 'gait', true, %s, now()), (%s, 'guardian_alert', true, %s, now())",
        (elder, worker, elder, worker),
    )
    conn.execute(
        "INSERT INTO devices(device_id, elder_id, side, key_hash) VALUES ('SL01-L', %s, 'L', 'key_hash_test')",
        (elder,),
    )
    ids["device"] = "SL01-L"

    ids["score"] = conn.execute(
        "INSERT INTO care_scores(elder_id, source, computed_at, score, level, trend, weights_version) "
        "VALUES (%s, 'slipper', now(), 76, 'watch', 'stable', 'demo-1') RETURNING id",
        (elder,),
    ).fetchone()[0]
    ids["case"] = conn.execute(
        "INSERT INTO cases(elder_id, trigger, score_id, status, assignee_id, opened_at) "
        "VALUES (%s, 'sudden_drop', %s, 'checking', %s, now()) RETURNING id",
        (elder, ids["score"], worker),
    ).fetchone()[0]
    ids["consult"] = conn.execute(
        "INSERT INTO consults(case_id, worker_id, held_at, summary, decision) "
        "VALUES (%s, %s, now(), '기본 상담 기록', 'monitor') RETURNING id",
        (ids["case"], worker),
    ).fetchone()[0]

    ids["service1"] = "SVC1"
    ids["service2"] = "SVC2"
    conn.execute(
        "INSERT INTO welfare_services(source, service_id, region_code, name, cache, fetched_at) VALUES "
        "('central', 'SVC1', '11140', '서비스 1', 'sample', now()), "
        "('central', 'SVC2', '11140', '서비스 2', 'sample', now())"
    )
    ids["place_provider"] = conn.execute(
        "INSERT INTO places(kind, name, source_id, cache, fetched_at) "
        "VALUES ('provider', '제공기관 1', 'P1', 'sample', now()) RETURNING id"
    ).fetchone()[0]
    ids["place_facility"] = conn.execute(
        "INSERT INTO places(kind, name, source_id, cache, fetched_at) "
        "VALUES ('facility', '시설 2', 'P2', 'sample', now()) RETURNING id"
    ).fetchone()[0]
    ids["place_meal"] = conn.execute(
        "INSERT INTO places(kind, name, source_id, cache, fetched_at) "
        "VALUES ('meal', '급식소 3', 'P3', 'sample', now()) RETURNING id"
    ).fetchone()[0]

    conn.commit()
    return ids


def test_migration_progress_and_reapply(test_schema, migrate_db, connect, tmp_path):
    step1 = _copy_migrations(tmp_path / "m1", ["001_init.sql"])
    assert migrate_db(step1) == ["001_init.sql"]
    conn = connect()
    assert _business_table_count(conn, test_schema) == 26
    assert conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [("001_init.sql",)]
    conn.commit()

    step2 = _copy_migrations(tmp_path / "m2", ["001_init.sql", "002_workflow.sql"])
    assert migrate_db(step2) == ["002_workflow.sql"]
    assert _business_table_count(conn, test_schema) == 29
    assert [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()] == [
        "001_init.sql", "002_workflow.sql"
    ]
    conn.commit()

    step3 = _copy_migrations(tmp_path / "m3", ["001_init.sql", "002_workflow.sql", "003_rag.sql"])
    assert migrate_db(step3) == ["003_rag.sql"]
    assert _business_table_count(conn, test_schema) == 32

    step4 = _copy_migrations(tmp_path / "m4", ["001_init.sql", "002_workflow.sql", "003_rag.sql", "004_recommendation_workflow.sql"])
    assert migrate_db(step4) == ["004_recommendation_workflow.sql"]
    assert _business_table_count(conn, test_schema) == 37

    assert migrate_db(MIGRATIONS_DIR) == ["005_recommendation_guards.sql", "006_fall_events.sql"]
    assert _business_table_count(conn, test_schema) == 38
    applied_before = dict(conn.execute("SELECT version, applied_at FROM schema_migrations").fetchall())
    conn.commit()
    assert len(applied_before) == 6

    assert migrate_db(MIGRATIONS_DIR) == []
    assert _business_table_count(conn, test_schema) == 38
    applied_after = dict(conn.execute("SELECT version, applied_at FROM schema_migrations").fetchall())
    conn.commit()
    assert applied_after == applied_before

    actual_tables = {
        row[0]
        for row in conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = %s AND tablename <> 'schema_migrations'",
            (test_schema,),
        ).fetchall()
    }
    conn.commit()
    assert actual_tables == BUSINESS_TABLES

    mgmt_cols = {
        row[0]: row[1]
        for row in conn.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = %s AND table_name = 'schema_migrations'",
            (test_schema,),
        ).fetchall()
    }
    conn.commit()
    assert mgmt_cols == {"version": "text", "checksum": "text", "applied_at": "timestamp with time zone"}


def test_migration_rejects_changed_checksum_and_does_not_apply_pending(test_schema, migrate_db, connect, tmp_path):
    m1 = _copy_migrations(tmp_path / "good1", ["001_init.sql"])
    assert migrate_db(m1) == ["001_init.sql"]

    tampered = _copy_migrations(
        tmp_path / "tampered", ["001_init.sql", "002_workflow.sql"],
        append={"001_init.sql": "\n-- tampered copy for checksum test\n"},
    )
    with pytest.raises(ChecksumMismatchError):
        migrate_db(tampered)

    conn = connect()
    assert _business_table_count(conn, test_schema) == 26
    assert conn.execute("SELECT version FROM schema_migrations").fetchall() == [("001_init.sql",)]
    conn.commit()

    assert migrate_db(MIGRATIONS_DIR) == ["002_workflow.sql", "003_rag.sql", "004_recommendation_workflow.sql", "005_recommendation_guards.sql", "006_fall_events.sql"]
    assert _business_table_count(conn, test_schema) == 38


def test_migration_mid_failure_rolls_back_whole_version_and_retries(test_schema, migrate_db, connect, tmp_path):
    m1 = _copy_migrations(tmp_path / "m1", ["001_init.sql"])
    assert migrate_db(m1) == ["001_init.sql"]

    broken = _copy_migrations(
        tmp_path / "broken", ["001_init.sql", "002_workflow.sql"],
        append={"002_workflow.sql": "\nSELECT 1 / 0;\n"},
    )
    with pytest.raises(psycopg.Error):
        migrate_db(broken)

    conn = connect()
    assert _business_table_count(conn, test_schema) == 26
    assert conn.execute("SELECT version FROM schema_migrations").fetchall() == [("001_init.sql",)]
    conn.commit()

    fixed = _copy_migrations(tmp_path / "fixed", ["001_init.sql", "002_workflow.sql"])
    assert migrate_db(fixed) == ["002_workflow.sql"]
    assert _business_table_count(conn, test_schema) == 29
    assert migrate_db(MIGRATIONS_DIR) == ["003_rag.sql", "004_recommendation_workflow.sql", "005_recommendation_guards.sql", "006_fall_events.sql"]
    assert _business_table_count(conn, test_schema) == 38


def test_concurrent_migrations_are_serialized(test_schema, pg_url, connect):
    barrier = threading.Barrier(2)

    def run() -> list[str]:
        barrier.wait(timeout=5)
        return migrate(pg_url, schema=test_schema, migrations_dir=MIGRATIONS_DIR)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [f.result(timeout=30) for f in [pool.submit(run), pool.submit(run)]]

    assert sorted(len(r) for r in results) == [0, 6]
    conn = connect()
    assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == 6
    assert _business_table_count(conn, test_schema) == 38
    conn.commit()


def test_updated_at_triggers_and_columns_match_exact_tables(migrated, test_schema, connect):
    conn = connect()
    rows = conn.execute(
        """
        SELECT c.relname, p.proname
        FROM pg_trigger t
        JOIN pg_class c ON c.oid = t.tgrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_proc p ON p.oid = t.tgfoid
        WHERE n.nspname = %s AND NOT t.tgisinternal AND t.tgname = 'set_updated_at'
        """,
        (test_schema,),
    ).fetchall()
    conn.commit()
    assert {r[0] for r in rows} == UPDATED_AT_TABLES
    assert all(r[1] == "touch_updated_at" for r in rows)

    columns = conn.execute(
        """
        SELECT table_name
        FROM information_schema.columns
        WHERE table_schema = %s AND column_name = 'updated_at'
          AND data_type = 'timestamp with time zone'
          AND is_nullable = 'NO'
          AND column_default LIKE 'now()%%'
        """,
        (test_schema,),
    ).fetchall()
    conn.commit()
    assert {r[0] for r in columns} == UPDATED_AT_TABLES


def test_updated_at_changes_only_on_real_change_and_ignores_overwrite(base_data, connect):
    conn = connect()
    user_id = base_data["worker"]
    case_id = base_data["case"]
    old_ts = datetime(2000, 1, 1, tzinfo=timezone.utc)

    before = conn.execute("SELECT updated_at FROM users WHERE id = %s", (user_id,)).fetchone()[0]
    conn.commit()
    conn.execute("SELECT pg_sleep(0.02)")
    conn.commit()
    conn.execute("UPDATE users SET display_name = '변경된 이름' WHERE id = %s", (user_id,))
    conn.commit()
    after_change = conn.execute("SELECT updated_at FROM users WHERE id = %s", (user_id,)).fetchone()[0]
    conn.commit()
    assert after_change > before

    conn.execute("UPDATE users SET display_name = display_name WHERE id = %s", (user_id,))
    conn.commit()
    after_noop = conn.execute("SELECT updated_at FROM users WHERE id = %s", (user_id,)).fetchone()[0]
    conn.commit()
    assert after_noop == after_change

    conn.execute("UPDATE users SET updated_at = %s WHERE id = %s", (old_ts, user_id))
    conn.commit()
    after_overwrite = conn.execute("SELECT updated_at FROM users WHERE id = %s", (user_id,)).fetchone()[0]
    conn.commit()
    assert after_overwrite == after_change

    conn.execute("SELECT pg_sleep(0.02)")
    conn.commit()
    conn.execute(
        "UPDATE users SET display_name = '두 번째 변경', updated_at = %s WHERE id = %s",
        (old_ts, user_id),
    )
    conn.commit()
    after_real_change_with_old_value = conn.execute(
        "SELECT updated_at FROM users WHERE id = %s", (user_id,)
    ).fetchone()[0]
    conn.commit()
    assert after_real_change_with_old_value > after_overwrite
    assert after_real_change_with_old_value > old_ts + timedelta(days=365)

    case_before = conn.execute("SELECT updated_at FROM cases WHERE id = %s", (case_id,)).fetchone()[0]
    conn.commit()
    conn.execute("SELECT pg_sleep(0.02)")
    conn.commit()
    conn.execute("UPDATE cases SET need_type = 'mobility' WHERE id = %s", (case_id,))
    conn.commit()
    case_after = conn.execute("SELECT updated_at FROM cases WHERE id = %s", (case_id,)).fetchone()[0]
    conn.commit()
    assert case_after > case_before
    conn.execute("UPDATE cases SET need_type = need_type, updated_at = %s WHERE id = %s", (old_ts, case_id))
    conn.commit()
    case_after_overwrite = conn.execute("SELECT updated_at FROM cases WHERE id = %s", (case_id,)).fetchone()[0]
    conn.commit()
    assert case_after_overwrite == case_after


def test_constraint_rejections_fk_enum_blank_consult_and_closed_consistency(base_data, connect):
    conn = connect()
    worker = base_data["worker"]
    elder = base_data["elder"]
    case_id = base_data["case"]

    _assert_db_error(
        conn, psycopg.errors.ForeignKeyViolation,
        "INSERT INTO devices(device_id, elder_id, side, key_hash) VALUES ('BAD', 99999999, 'L', 'h')",
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO users(role, username, password_hash, display_name) "
        "VALUES ('superuser', 'bad_role', 'h', 'bad')",
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO devices(device_id, elder_id, side, key_hash) VALUES ('BAD2', %s, 'X', 'h')",
        (elder,),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO consults(case_id, worker_id, held_at, summary, decision) "
        "VALUES (%s, %s, now(), '   ', 'monitor')",
        (case_id, worker),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO consults(case_id, worker_id, held_at, summary, decision) "
        "VALUES (%s, %s, now(), '상담', 'unknown_decision')",
        (case_id, worker),
    )

    elder2 = conn.execute(
        "INSERT INTO elders(alias, region_code, dong, worker_id) "
        "VALUES ('두 번째 대상자', '11140', '신당동', %s) RETURNING id",
        (worker,),
    ).fetchone()[0]
    conn.commit()

    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, closed_at) "
        "VALUES (%s, 'manual', 'closed', %s, now(), NULL)",
        (elder2, worker),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, closed_at) "
        "VALUES (%s, 'manual', 'checking', %s, now(), now())",
        (elder2, worker),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, outcome) "
        "VALUES (%s, 'manual', 'checking', %s, now(), 'linked')",
        (elder2, worker),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, closed_at, outcome) "
        "VALUES (%s, 'manual', 'closed', %s, now(), now(), 'bogus')",
        (elder2, worker),
    )
    _assert_db_error(
        conn, psycopg.errors.ForeignKeyViolation,
        "INSERT INTO elder_reports(elder_id, kind, case_id) VALUES (%s, 'ok', %s)",
        (elder2, case_id),
    )

    # Closed case without outcome is valid (false_alarm / no_need path), multiple closed allowed.
    closed_id = conn.execute(
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, closed_at) "
        "VALUES (%s, 'manual', 'closed', %s, now(), now()) RETURNING id",
        (elder2, worker),
    ).fetchone()[0]
    conn.commit()
    assert closed_id


def test_duplicate_open_case_rejected_for_same_elder(base_data, connect):
    conn = connect()
    elder = base_data["elder"]
    worker = base_data["worker"]

    # base_data already has one open case for this elder.
    _assert_db_error(
        conn, psycopg.errors.UniqueViolation,
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at) "
        "VALUES (%s, 'manual', 'candidate', %s, now())",
        (elder, worker),
    )
    _assert_db_error(
        conn, psycopg.errors.UniqueViolation,
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at) "
        "VALUES (%s, 'sos', 'escalated', %s, now())",
        (elder, worker),
    )
    assert conn.execute(
        "SELECT count(*) FROM cases WHERE elder_id = %s AND status <> 'closed'", (elder,)
    ).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM cases WHERE elder_id = %s", (elder,)).fetchone()[0] == 1
    conn.commit()

    # A closed case does not count as an open duplicate.
    closed_id = conn.execute(
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, closed_at) "
        "VALUES (%s, 'manual', 'closed', %s, now(), now()) RETURNING id",
        (elder, worker),
    ).fetchone()[0]
    conn.commit()
    assert closed_id
    assert conn.execute(
        "SELECT count(*) FROM cases WHERE elder_id = %s AND status <> 'closed'", (elder,)
    ).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM cases WHERE elder_id = %s", (elder,)).fetchone()[0] == 2
    conn.commit()


def test_case_score_must_belong_to_same_elder(base_data, connect):
    conn = connect()
    worker = base_data["worker"]

    elder2 = conn.execute(
        "INSERT INTO elders(alias, region_code, dong, worker_id) "
        "VALUES ('점수 주인', '11140', '신당동', %s) RETURNING id",
        (worker,),
    ).fetchone()[0]
    elder3 = conn.execute(
        "INSERT INTO elders(alias, region_code, dong, worker_id) "
        "VALUES ('다른 대상자', '11140', '신당동', %s) RETURNING id",
        (worker,),
    ).fetchone()[0]
    score2 = conn.execute(
        "INSERT INTO care_scores(elder_id, source, computed_at, score, level, trend, weights_version) "
        "VALUES (%s, 'slipper', now(), 76, 'watch', 'stable', 'demo-1') RETURNING id",
        (elder2,),
    ).fetchone()[0]
    conn.commit()

    # elder3 has no open case, so only the composite FK can reject the cross-elder score.
    _assert_db_error(
        conn, psycopg.errors.ForeignKeyViolation,
        "INSERT INTO cases(elder_id, trigger, score_id, status, assignee_id, opened_at) "
        "VALUES (%s, 'manual', %s, 'candidate', %s, now())",
        (elder3, score2, worker),
    )
    assert conn.execute("SELECT count(*) FROM cases WHERE elder_id = %s", (elder3,)).fetchone()[0] == 0
    conn.commit()

    # The same score linked to its own elder is accepted.
    own_case = conn.execute(
        "INSERT INTO cases(elder_id, trigger, score_id, status, assignee_id, opened_at) "
        "VALUES (%s, 'manual', %s, 'candidate', %s, now()) RETURNING id",
        (elder2, score2, worker),
    ).fetchone()[0]
    conn.commit()
    assert own_case


def test_case_facts_reject_invalid_missing_and_json_null_values(base_data, connect):
    conn = connect()
    worker = base_data["worker"]
    elder2 = conn.execute(
        "INSERT INTO elders(alias, region_code, dong, worker_id) "
        "VALUES ('사실 검증 대상자', '11140', '신당동', %s) RETURNING id",
        (worker,),
    ).fetchone()[0]
    conn.commit()

    invalid_facts = [
        Jsonb({"ltc_grade": "maybe", "lives_alone": "unknown", "low_income": "unknown"}),
        Jsonb({"ltc_grade": "unknown", "lives_alone": "sometimes", "low_income": "unknown"}),
        Jsonb({"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "rich"}),
        Jsonb({"ltc_grade": None, "lives_alone": "unknown", "low_income": "unknown"}),
        Jsonb({"ltc_grade": "unknown", "lives_alone": None, "low_income": "unknown"}),
        Jsonb({"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": None}),
        Jsonb({"lives_alone": "unknown", "low_income": "unknown"}),
        Jsonb({"ltc_grade": "unknown", "low_income": "unknown"}),
        Jsonb({"ltc_grade": "unknown", "lives_alone": "unknown"}),
    ]

    insert_case = (
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, facts) "
        "VALUES (%s, 'manual', 'candidate', %s, now(), %s)"
    )
    for facts in invalid_facts:
        _assert_db_error(conn, psycopg.errors.CheckViolation, insert_case, (elder2, worker, facts))
    assert conn.execute("SELECT count(*) FROM cases WHERE elder_id = %s", (elder2,)).fetchone()[0] == 0
    conn.commit()

    valid_case = conn.execute(
        insert_case + " RETURNING facts",
        (elder2, worker, Jsonb({"ltc_grade": "yes", "lives_alone": "no", "low_income": "unknown"})),
    ).fetchone()[0]
    conn.commit()
    assert valid_case == {"ltc_grade": "yes", "lives_alone": "no", "low_income": "unknown"}

    # Default facts stay all unknown for a new case.
    elder3 = conn.execute(
        "INSERT INTO elders(alias, region_code, dong, worker_id) "
        "VALUES ('기본 사실 대상자', '11140', '신당동', %s) RETURNING id",
        (worker,),
    ).fetchone()[0]
    default_facts = conn.execute(
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at) "
        "VALUES (%s, 'manual', 'candidate', %s, now()) RETURNING facts",
        (elder3, worker),
    ).fetchone()[0]
    conn.commit()
    assert default_facts == {"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "unknown"}


def test_gait_profiles_window_coexistence_and_baselines_by_source(base_data, connect):
    conn = connect()
    elder = base_data["elder"]
    stand = Jsonb({"L": [0, 0, 1], "R": [0, 0, 1]})
    features = Jsonb({"stride": {"median": 1000, "mad": 50, "floor": 10}})

    for window in (10, 30):
        conn.execute(
            "INSERT INTO gait_profiles(elder_id, version, window_s, sides, stand, features, n_windows, recorded_at) "
            "VALUES (%s, 'v1', %s, %s, %s, %s, 5, now())",
            (elder, window, Jsonb(["L", "R"]), stand, features),
        )
    conn.commit()
    _assert_db_error(
        conn, psycopg.errors.UniqueViolation,
        "INSERT INTO gait_profiles(elder_id, version, window_s, sides, stand, features, n_windows, recorded_at) "
        "VALUES (%s, 'v1', 10, %s, %s, %s, 5, now())",
        (elder, Jsonb(["L", "R"]), stand, features),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO gait_profiles(elder_id, version, window_s, sides, stand, features, n_windows, recorded_at) "
        "VALUES (%s, 'v1', 0, %s, %s, %s, 5, now())",
        (elder, Jsonb(["L", "R"]), stand, features),
    )

    as_of = date(2026, 12, 18)
    for source in ("slipper", "replay", "virtual"):
        conn.execute(
            "INSERT INTO baselines(elder_id, source, metric, as_of, median, mad, n_valid_days, status) "
            "VALUES (%s, %s, 'steps', %s, 4000, 300, 28, 'ready')",
            (elder, source, as_of),
        )
    conn.commit()
    _assert_db_error(
        conn, psycopg.errors.UniqueViolation,
        "INSERT INTO baselines(elder_id, source, metric, as_of, median, mad, n_valid_days, status) "
        "VALUES (%s, 'slipper', 'steps', %s, 4000, 300, 28, 'ready')",
        (elder, as_of),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO baselines(elder_id, source, metric, as_of, mad, n_valid_days, status) "
        "VALUES (%s, 'slipper', 'steps', %s, -1, 28, 'ready')",
        (elder, as_of),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO baselines(elder_id, source, metric, as_of, mad, n_valid_days, status) "
        "VALUES (%s, 'slipper', 'steps', %s, 1, 28, 'unknown')",
        (elder, as_of),
    )


def test_race_open_case_unique(base_data, connect):
    conn = connect()
    worker = base_data["worker"]
    elder2 = conn.execute(
        "INSERT INTO elders(alias, region_code, dong, worker_id) "
        "VALUES ('경합 대상자', '11140', '신당동', %s) RETURNING id",
        (worker,),
    ).fetchone()[0]
    conn.commit()

    query = (
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at) "
        "VALUES (%s, 'manual', 'checking', %s, now())"
    )
    _blocking_duplicate(connect, query, (elder2, worker), (elder2, worker))

    conn2 = connect()
    assert conn2.execute(
        "SELECT count(*) FROM cases WHERE elder_id = %s AND status <> 'closed'", (elder2,)
    ).fetchone()[0] == 1
    assert conn2.execute("SELECT count(*) FROM cases WHERE elder_id = %s", (elder2,)).fetchone()[0] == 1
    conn2.commit()


def test_race_pending_checkin_unique_and_partial_index(base_data, connect):
    conn = connect()
    case_id = base_data["case"]
    elder = base_data["elder"]
    guardian_user = base_data["guardian_user"]
    query = (
        "INSERT INTO checkins(case_id, elder_id, target_user_id, sent_at, deadline_at, requested_by) "
        "VALUES (%s, %s, %s, now(), now() + interval '30 seconds', 'server')"
    )
    _blocking_duplicate(connect, query, (case_id, elder, guardian_user), (case_id, elder, guardian_user))

    conn2 = connect()
    assert conn2.execute("SELECT count(*) FROM checkins WHERE case_id = %s", (case_id,)).fetchone()[0] == 1
    conn2.commit()
    pending_id = conn2.execute(
        "SELECT id FROM checkins WHERE case_id = %s AND result IS NULL", (case_id,)
    ).fetchone()[0]
    conn2.execute(
        "UPDATE checkins SET result = 'ok', answered_at = now() WHERE id = %s", (pending_id,)
    )
    conn2.commit()
    conn2.execute(query, (case_id, elder, guardian_user))
    conn2.commit()
    assert conn2.execute(
        "SELECT count(*) FROM checkins WHERE case_id = %s AND result IS NULL", (case_id,)
    ).fetchone()[0] == 1
    assert conn2.execute("SELECT count(*) FROM checkins WHERE case_id = %s", (case_id,)).fetchone()[0] == 2
    conn2.commit()


def test_race_case_event_key_across_closed_and_open_case(base_data, connect):
    conn = connect()
    elder = base_data["elder"]
    open_case = base_data["case"]
    worker = base_data["worker"]
    closed_case = conn.execute(
        "INSERT INTO cases(elder_id, trigger, status, assignee_id, opened_at, closed_at, outcome) "
        "VALUES (%s, 'manual', 'closed', %s, now(), now(), 'stable') RETURNING id",
        (elder, worker),
    ).fetchone()[0]
    conn.commit()

    key = "slipper:sudden_drop:2026-12-18"
    query = (
        "INSERT INTO case_events(case_id, elder_id, source, event_key, trigger, \"text\", occurred_at) "
        "VALUES (%s, %s, 'slipper', %s, 'sudden_drop', '걸음이 급감함', now())"
    )
    _blocking_duplicate(connect, query, (closed_case, elder, key), (open_case, elder, key))

    conn2 = connect()
    assert conn2.execute(
        "SELECT count(*) FROM case_events WHERE elder_id = %s AND event_key = %s", (elder, key)
    ).fetchone()[0] == 1
    assert conn2.execute("SELECT count(*) FROM case_events WHERE elder_id = %s", (elder,)).fetchone()[0] == 1
    conn2.commit()


def test_race_ingest_receipt_unique_and_batch_unique(base_data, connect):
    device = base_data["device"]
    query = "INSERT INTO ingest_receipts(device_id, boot, seq) VALUES (%s, 123, 1)"
    _blocking_duplicate(connect, query, (device,), (device,))

    conn = connect()
    assert conn.execute(
        "SELECT count(*) FROM ingest_receipts WHERE device_id = %s AND boot = 123 AND seq = 1", (device,)
    ).fetchone()[0] == 1
    conn.commit()

    batch_q = (
        "INSERT INTO gait_batches(device_id, boot, seq, t0_ms, clock, hz, samples, events) "
        "VALUES (%s, 123, 2, 0, 'ntp', 50, %s, %s)"
    )
    conn.execute(batch_q, (device, Jsonb([]), Jsonb([])))
    conn.commit()
    _assert_db_error(conn, psycopg.errors.UniqueViolation, batch_q, (device, Jsonb([]), Jsonb([])))
    assert conn.execute("SELECT count(*) FROM gait_batches WHERE device_id = %s", (device,)).fetchone()[0] == 1
    conn.commit()


def test_race_service_and_place_links_partial_uniques(base_data, connect):
    conn = connect()
    case_id = base_data["case"]
    consult_id = base_data["consult"]
    service1 = base_data["service1"]
    service2 = base_data["service2"]
    place_provider = base_data["place_provider"]
    place_facility = base_data["place_facility"]

    service_query = (
        "INSERT INTO service_links(case_id, consult_id, source, service_id, place_id, name, status) "
        "VALUES (%s, %s, 'central', %s, NULL, '서비스', 'proposed')"
    )
    _blocking_duplicate(connect, service_query, (case_id, consult_id, service1), (case_id, consult_id, service1))

    place_query = (
        "INSERT INTO service_links(case_id, consult_id, source, service_id, place_id, name, status) "
        "VALUES (%s, %s, 'provider', NULL, %s, '제공기관', 'proposed')"
    )
    _blocking_duplicate(connect, place_query, (case_id, consult_id, place_provider), (case_id, consult_id, place_provider))

    conn2 = connect()
    conn2.execute(service_query, (case_id, consult_id, service2))
    conn2.execute(
        "INSERT INTO service_links(case_id, consult_id, source, service_id, place_id, name, status) "
        "VALUES (%s, %s, 'facility', NULL, %s, '시설', 'proposed')",
        (case_id, consult_id, place_facility),
    )
    conn2.commit()
    assert conn2.execute("SELECT count(*) FROM service_links WHERE case_id = %s", (case_id,)).fetchone()[0] == 4
    assert conn2.execute(
        "SELECT count(*) FROM service_links WHERE case_id = %s AND service_id IS NOT NULL", (case_id,)
    ).fetchone()[0] == 2
    assert conn2.execute(
        "SELECT count(*) FROM service_links WHERE case_id = %s AND place_id IS NOT NULL", (case_id,)
    ).fetchone()[0] == 2
    conn2.commit()

    _assert_db_error(
        conn2, psycopg.errors.CheckViolation,
        "INSERT INTO service_links(case_id, consult_id, source, service_id, place_id, name, status) "
        "VALUES (%s, %s, 'central', %s, %s, '둘 다', 'proposed')",
        (case_id, consult_id, service1, place_provider),
    )
    _assert_db_error(
        conn2, psycopg.errors.CheckViolation,
        "INSERT INTO service_links(case_id, consult_id, source, service_id, place_id, name, status) "
        "VALUES (%s, %s, 'central', NULL, NULL, '둘 다 없음', 'proposed')",
        (case_id, consult_id),
    )
    _assert_db_error(
        conn2, psycopg.errors.CheckViolation,
        "INSERT INTO service_links(case_id, consult_id, source, service_id, place_id, name, status) "
        "VALUES (%s, %s, 'provider', %s, NULL, '출처 불일치', 'proposed')",
        (case_id, consult_id, service1),
    )


def test_race_active_rag_document_and_null_split_indexes(base_data, connect):
    conn = connect()
    service = base_data["service1"]
    place = base_data["place_provider"]
    service_q = (
        "INSERT INTO rag_documents(source, service_id, place_id, section, title, content, "
        "content_hash, document_version, cache, fetched_at, active) "
        "VALUES ('central', %s, NULL, 'summary', '제목', '본문', %s, %s, 'sample', now(), true)"
    )
    _blocking_duplicate(connect, service_q, (service, "hashA", "vA"), (service, "hashB", "vB"))

    conn2 = connect()
    active = conn2.execute(
        "SELECT id, content_hash FROM rag_documents WHERE source='central' AND service_id=%s "
        "AND section='summary' AND active",
        (service,),
    ).fetchone()
    assert active is not None
    assert conn2.execute("SELECT count(*) FROM rag_documents").fetchone()[0] == 1
    conn2.commit()

    doc_id, active_hash = active
    conn2.execute("UPDATE rag_documents SET active = false WHERE id = %s", (doc_id,))
    conn2.commit()
    _assert_db_error(
        conn2, psycopg.errors.UniqueViolation, service_q,
        (service, active_hash, "v-old"),
    )
    conn2.execute(service_q, (service, "hashC", "vC"))
    conn2.commit()
    _assert_db_error(
        conn2, psycopg.errors.UniqueViolation, service_q,
        (service, "hashD", "vD"),
    )

    place_q = (
        "INSERT INTO rag_documents(source, service_id, place_id, section, title, content, "
        "content_hash, document_version, cache, fetched_at, active) "
        "VALUES ('provider', NULL, %s, 'facility', '시설', '본문', %s, %s, 'sample', now(), true)"
    )
    conn2.execute(place_q, (place, "placeHashA", "pvA"))
    conn2.commit()
    _assert_db_error(conn2, psycopg.errors.UniqueViolation, place_q, (place, "placeHashA", "pvA"))
    _assert_db_error(conn2, psycopg.errors.UniqueViolation, place_q, (place, "placeHashB", "pvB"))

    _assert_db_error(
        conn2, psycopg.errors.CheckViolation,
        "INSERT INTO rag_documents(source, service_id, place_id, section, title, content, "
        "content_hash, document_version, cache, fetched_at) "
        "VALUES ('central', %s, %s, 'summary', 't', 'c', 'h', 'v', 'sample', now())",
        (service, place),
    )
    _assert_db_error(
        conn2, psycopg.errors.CheckViolation,
        "INSERT INTO rag_documents(source, service_id, place_id, section, title, content, "
        "content_hash, document_version, cache, fetched_at) "
        "VALUES ('central', NULL, NULL, 'summary', 't', 'c', 'h', 'v', 'sample', now())",
    )
    _assert_db_error(
        conn2, psycopg.errors.CheckViolation,
        "INSERT INTO rag_documents(source, service_id, place_id, section, title, content, "
        "content_hash, document_version, cache, fetched_at) "
        "VALUES ('central', %s, NULL, 'facility', 't', 'c', 'h2', 'v2', 'sample', now())",
        (service,),
    )


def test_catalog_primary_keys_indexes_and_applied_checksums(migrated, test_schema, connect):
    conn = connect()
    expected_pks = {
        "users": ["id"],
        "guardians": ["elder_id", "user_id"],
        "devices": ["device_id"],
        "gait_batches": ["id"],
        "ingest_receipts": ["device_id", "boot", "seq"],
        "gait_profiles": ["elder_id", "version", "window_s"],
        "minute_stats": ["elder_id", "minute", "side", "source"],
        "daily_metrics": ["elder_id", "date", "source"],
        "baselines": ["elder_id", "source", "metric", "as_of"],
        "welfare_services": ["source", "service_id"],
        "places": ["id"],
        "cache_status": ["source"],
        "rag_documents": ["id"],
    }
    for table, expected in expected_pks.items():
        assert _pk_columns(conn, test_schema, table) == expected, table

    indexes = {
        row[0]
        for row in conn.execute("SELECT indexname FROM pg_indexes WHERE schemaname = %s", (test_schema,)).fetchall()
    }
    conn.commit()
    assert EXPECTED_INDEXES <= indexes

    applied = dict(conn.execute("SELECT version, checksum FROM schema_migrations").fetchall())
    conn.commit()
    expected_checksums = {
        path.name: migration_checksum(path)
        for path in sorted(MIGRATIONS_DIR.glob("*.sql"))
    }
    assert applied == expected_checksums


def test_permissions_do_not_expose_schema_to_public_or_browser_roles(migrated, test_schema, connect):
    conn = connect()

    public_schema_privs = conn.execute(
        """
        SELECT count(*)
        FROM pg_namespace n,
             LATERAL aclexplode(COALESCE(n.nspacl, acldefault('n'::"char", n.nspowner))) a
        WHERE n.nspname = %s AND a.grantee = 0
        """,
        (test_schema,),
    ).fetchone()[0]
    conn.commit()
    assert public_schema_privs == 0

    public_relation_privs = conn.execute(
        """
        SELECT count(*)
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace,
             LATERAL aclexplode(COALESCE(
                 c.relacl,
                 acldefault(CASE WHEN c.relkind = 'S' THEN 's'::"char" ELSE 'r'::"char" END, c.relowner)
             )) a
        WHERE n.nspname = %s AND c.relkind IN ('r', 'S') AND a.grantee = 0
        """,
        (test_schema,),
    ).fetchone()[0]
    conn.commit()
    assert public_relation_privs == 0

    public_function_privs = conn.execute(
        """
        SELECT count(*)
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace,
             LATERAL aclexplode(COALESCE(p.proacl, acldefault('f'::"char", p.proowner))) a
        WHERE n.nspname = %s AND a.grantee = 0
        """,
        (test_schema,),
    ).fetchone()[0]
    conn.commit()
    assert public_function_privs == 0

    for role in ("anon", "authenticated"):
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
        conn.commit()
        if not exists:
            continue
        assert conn.execute(
            "SELECT has_schema_privilege(%s, %s, 'USAGE')", (role, test_schema)
        ).fetchone()[0] is False
        assert conn.execute(
            "SELECT has_table_privilege(%s, %s, 'SELECT')", (role, f"{test_schema}.users")
        ).fetchone()[0] is False
        assert conn.execute(
            "SELECT has_function_privilege(%s, %s, 'EXECUTE')",
            (role, f"{test_schema}.touch_updated_at()"),
        ).fetchone()[0] is False
        conn.commit()


def test_additional_table_checks_and_partial_indexes(base_data, connect):
    conn = connect()
    elder = base_data["elder"]
    worker = base_data["worker"]
    case_id = base_data["case"]
    guardian_user = base_data["guardian_user"]
    device = base_data["device"]

    _assert_db_error(
        conn, psycopg.errors.UniqueViolation,
        "INSERT INTO devices(device_id, elder_id, side, key_hash) VALUES ('SL01-L2', %s, 'L', 'h')",
        (elder,),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO gait_batches(device_id, boot, seq, t0_ms, clock, hz, samples, events) "
        "VALUES (%s, 1, 1, 0, 'ntp', 49, '[]', '[]')",
        (device,),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO minute_stats(elder_id, minute, side, source, steps, still_s, worn) "
        "VALUES (%s, now(), 'L', 'slipper', 1, 61, true)",
        (elder,),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO minute_stats(elder_id, minute, side, source) VALUES (%s, now(), 'L', 'virtual')",
        (elder,),
    )
    conn.execute(
        "INSERT INTO minute_stats(elder_id, minute, side, source, worn) "
        "VALUES (%s, now(), 'L', 'slipper', NULL)",
        (elder,),
    )
    conn.commit()
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO daily_metrics(elder_id, date, source, valid, steps) "
        "VALUES (%s, %s, 'slipper', true, -1)",
        (elder, date(2026, 12, 18)),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO daily_metrics(elder_id, date, source, valid, gait_out, gait_valid) "
        "VALUES (%s, %s, 'slipper', true, 3, 2)",
        (elder, date(2026, 12, 18)),
    )
    conn.execute(
        "INSERT INTO daily_metrics(elder_id, date, source, valid, steps, wear_min) "
        "VALUES (%s, %s, 'virtual', true, 1900, NULL)",
        (elder, date(2026, 12, 18)),
    )
    conn.commit()

    base_checkin = (
        "INSERT INTO checkins(case_id, elder_id, target_user_id, sent_at, deadline_at, requested_by) "
        "VALUES (%s, %s, %s, now(), now() + interval '30 seconds', 'server')"
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO checkins(case_id, elder_id, target_user_id, sent_at, deadline_at, requested_by) "
        "VALUES (%s, %s, %s, now(), now(), 'server')",
        (case_id, elder, guardian_user),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO checkins(case_id, elder_id, target_user_id, sent_at, deadline_at, requested_by, note) "
        "VALUES (%s, %s, %s, now(), now() + interval '30 seconds', 'server', %s)",
        (case_id, elder, guardian_user, "x" * 201),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO checkins(case_id, elder_id, target_user_id, sent_at, deadline_at, requested_by, answered_at) "
        "VALUES (%s, %s, %s, now(), now() + interval '30 seconds', 'server', now())",
        (case_id, elder, guardian_user),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO checkins(case_id, elder_id, target_user_id, sent_at, deadline_at, requested_by, late_result) "
        "VALUES (%s, %s, %s, now(), now() + interval '30 seconds', 'server', 'ok')",
        (case_id, elder, guardian_user),
    )
    conn.execute(base_checkin, (case_id, elder, guardian_user))
    conn.commit()
    conn.execute(
        "UPDATE checkins SET result = 'no_answer', late_result = 'ok', late_at = now() "
        "WHERE case_id = %s AND result IS NULL",
        (case_id,),
    )
    conn.commit()
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO checkins(case_id, elder_id, target_user_id, sent_at, deadline_at, requested_by, late_note) "
        "VALUES (%s, %s, %s, now(), now() + interval '30 seconds', 'server', '메모')",
        (case_id, elder, guardian_user),
    )

    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO elder_reports(elder_id, kind) VALUES (%s, 'unknown')",
        (elder,),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO weather_alerts(region_code, kind, level, starts_at, ends_at, fetched_at, cache) "
        "VALUES ('11140', 'cold', '주의보', now(), now(), now(), 'sample')",
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO elders(alias, region_code, dong, lat, worker_id) VALUES ('좌표 하나', '11140', '신당동', 37.5, %s)",
        (worker,),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO places(kind, name, source_id, lat, cache, fetched_at) "
        "VALUES ('facility', '좌표 하나', 'PX', 37.5, 'sample', now())",
    )

    notification = conn.execute(
        "INSERT INTO notifications(user_id, kind, title, body, dedup_key) "
        "VALUES (%s, 'case_escalated', '제목', '본문', 'dedup-1') RETURNING id",
        (worker,),
    ).fetchone()[0]
    conn.commit()
    _assert_db_error(
        conn, psycopg.errors.UniqueViolation,
        "INSERT INTO notifications(user_id, kind, title, body, dedup_key) "
        "VALUES (%s, 'case_escalated', '제목', '본문', 'dedup-1')",
        (worker,),
    )
    outbox_q = (
        "INSERT INTO notification_outbox(notification_id, status, available_at, delivery_state) "
        "VALUES (%s, 'pending', now(), %s)"
    )
    conn.execute(outbox_q, (notification, Jsonb({})))
    conn.commit()
    _assert_db_error(conn, psycopg.errors.UniqueViolation, outbox_q, (notification, Jsonb({})))
    assert conn.execute("SELECT attempts FROM notification_outbox WHERE notification_id = %s", (notification,)).fetchone()[0] == 0
    conn.commit()

    _assert_db_error(
        conn, psycopg.errors.UniqueViolation,
        "INSERT INTO push_subscriptions(user_id, endpoint, p256dh, auth) "
        "VALUES (%s, 'https://push.example.test/1', 'p', 'a'), (%s, 'https://push.example.test/1', 'p', 'a')",
        (worker, worker),
    )

    run_q = (
        "INSERT INTO demo_runs(elder_id, kind, started_at, total_days, status) "
        "VALUES (%s, 'timeline', now(), 28, %s)"
    )
    conn.execute(run_q, (elder, "running"))
    conn.commit()
    _assert_db_error(conn, psycopg.errors.UniqueViolation, run_q, (elder, "running"))
    conn.execute(run_q, (elder, "stopped"))
    conn.commit()
    assert conn.execute(
        "SELECT day FROM demo_runs WHERE elder_id = %s AND status = 'stopped'", (elder,)
    ).fetchone()[0] == 0
    conn.commit()

    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO agent_runs(case_id, requested_by, classification, facts, llm, input_hash) "
        "VALUES (%s, %s, %s, %s, 'bogus', 'hash')",
        (case_id, worker, Jsonb({}), Jsonb({})),
    )

    doc_id = conn.execute(
        "INSERT INTO rag_documents(source, service_id, section, title, content, content_hash, "
        "document_version, cache, fetched_at) "
        "VALUES ('central', %s, 'summary', '제목', '원문', 'chunkhash', 'v1', 'sample', now()) RETURNING id",
        (base_data["service1"],),
    ).fetchone()[0]
    conn.commit()
    chunk_q = (
        "INSERT INTO rag_chunks(document_id, ordinal, content, start_offset, end_offset, tokens, "
        "token_count, tokenizer_version, chunker_version) "
        "VALUES (%s, 0, '원문', 0, 2, %s, 1, 'tok-1', 'chunk-1')"
    )
    conn.execute(chunk_q, (doc_id, Jsonb(["원문"])))
    conn.commit()
    _assert_db_error(conn, psycopg.errors.UniqueViolation, chunk_q, (doc_id, Jsonb(["원문"])))
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO rag_chunks(document_id, ordinal, content, start_offset, end_offset, tokens, "
        "token_count, tokenizer_version, chunker_version) "
        "VALUES (%s, 1, '   ', 0, 2, %s, 1, 'tok-1', 'chunk-1')",
        (doc_id, Jsonb(["x"])),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO rag_chunks(document_id, ordinal, content, start_offset, end_offset, tokens, "
        "token_count, tokenizer_version, chunker_version) "
        "VALUES (%s, 2, '원문', 1, 1, %s, 1, 'tok-1', 'chunk-1')",
        (doc_id, Jsonb(["x"])),
    )
    _assert_db_error(
        conn, psycopg.errors.CheckViolation,
        "INSERT INTO rag_chunks(document_id, ordinal, content, start_offset, end_offset, tokens, "
        "token_count, tokenizer_version, chunker_version) "
        "VALUES (%s, 3, '원문', 0, 2, %s, 0, 'tok-1', 'chunk-1')",
        (doc_id, Jsonb(["x"])),
    )
