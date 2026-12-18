from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Callable, Iterator

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from app.core.migrate import migrate

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"

# Test-only values. They never leave this test process and are not real credentials.
TEST_SECRET_KEY = "b01-v3-test-secret-key"
TEST_DEMO_PASSWORD = "b01-v3-test-demo-password"
TEST_DEVICE_KEYS = "SL01-L:b01-v3-test-left-key,SL01-R:b01-v3-test-right-key"

# Keep the test server away from any real DATABASE_URL; DB access in tests goes through
# TEST_DATABASE_URL and an explicit per-test schema override.
os.environ["SECRET_KEY"] = TEST_SECRET_KEY
os.environ["DEMO_PASSWORD"] = TEST_DEMO_PASSWORD
os.environ["DEVICE_KEYS"] = TEST_DEVICE_KEYS
os.environ["DATABASE_URL"] = "postgresql://invalid:invalid@127.0.0.1:1/invalid_b01_test"
os.environ["CHECKIN_DEADLINE_S"] = "30"


def _require_test_url() -> str:
    # Deliberately no DATABASE_URL fallback: integration tests run only against TEST_DATABASE_URL.
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL is not set; isolated PostgreSQL verification was not run")
    return TEST_DATABASE_URL


def _admin_connection(url: str) -> psycopg.Connection:
    try:
        return psycopg.connect(url, autocommit=True)
    except psycopg.OperationalError as exc:
        pytest.skip(f"TEST_DATABASE_URL is configured but PostgreSQL is unreachable ({type(exc).__name__})")


@pytest.fixture
def test_schema() -> Iterator[str]:
    """Create and drop one unique test schema for this test only."""
    url = _require_test_url()
    schema = "test_" + secrets.token_hex(8)
    assert schema.startswith("test_")
    admin = _admin_connection(url)
    try:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    except psycopg.OperationalError as exc:
        admin.close()
        pytest.skip(f"TEST_DATABASE_URL is configured but PostgreSQL is unreachable ({type(exc).__name__})")
    try:
        yield schema
    finally:
        try:
            if schema.startswith("test_"):
                admin.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        finally:
            admin.close()


@pytest.fixture
def pg_url(test_schema: str) -> str:
    return _require_test_url()


@pytest.fixture
def migrate_db(test_schema: str, pg_url: str) -> Callable[..., list[str]]:
    def _run(migrations_dir: Path | None = None) -> list[str]:
        return migrate(pg_url, schema=test_schema, migrations_dir=migrations_dir)

    return _run


@pytest.fixture
def migrated(test_schema: str, migrate_db: Callable[..., list[str]]) -> str:
    migrate_db(MIGRATIONS_DIR)
    return test_schema


@pytest.fixture
def connect(test_schema: str, pg_url: str) -> Iterator[Callable[[], psycopg.Connection]]:
    connections: list[psycopg.Connection] = []

    def _connect() -> psycopg.Connection:
        conn = psycopg.connect(pg_url)
        conn.execute("SELECT set_config('search_path', %s, false)", (test_schema,))
        conn.commit()
        connections.append(conn)
        return conn

    yield _connect
    for conn in connections:
        try:
            conn.close()
        except Exception:
            pass


@pytest.fixture
def connect_dict(test_schema: str, pg_url: str) -> Iterator[Callable[[], psycopg.Connection]]:
    connections: list[psycopg.Connection] = []

    def _connect() -> psycopg.Connection:
        conn = psycopg.connect(pg_url, row_factory=dict_row)
        conn.execute("SELECT set_config('search_path', %s, false)", (test_schema,))
        conn.commit()
        connections.append(conn)
        return conn

    yield _connect
    for conn in connections:
        try:
            conn.close()
        except Exception:
            pass


@pytest.fixture
def seeded(migrated, connect_dict) -> str:
    from app.seed import seed

    conn = connect_dict()
    seed(conn)
    conn.commit()
    return migrated


@pytest.fixture
def conn(seeded: str, connect_dict) -> psycopg.Connection:
    return connect_dict()


@pytest.fixture
def client(seeded: str, test_schema: str, pg_url: str):
    from fastapi.testclient import TestClient

    from app.core import db
    from app.main import create_app

    application = create_app(enable_jobs=False)

    def override_conn():
        connection = psycopg.connect(pg_url, row_factory=dict_row)
        connection.execute("SELECT set_config('search_path', %s, false)", (test_schema,))
        connection.commit()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    application.dependency_overrides[db.get_conn] = override_conn
    try:
        with TestClient(application) as test_client:
            yield test_client
    finally:
        application.dependency_overrides.clear()


@pytest.fixture
def login(client) -> Callable[..., dict[str, str]]:
    def _login(username: str, password: str | None = None) -> dict[str, str]:
        response = client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": TEST_DEMO_PASSWORD if password is None else password},
        )
        assert response.status_code == 200, response.text
        return {"Authorization": f"Bearer {response.json()['token']}"}

    return _login


@pytest.fixture
def login_headers(login):
    return login
