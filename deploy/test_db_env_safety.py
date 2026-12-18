#!/usr/bin/env python3
"""Regression tests: invalid DB URLs and connection errors must never leak secrets/tracebacks.

Uses only fake values and a controlled environment; does not read .env files or real keys.
Run with the v3 server venv (needs psycopg for migrate/seed subprocesses):
  telescopefish-backend-v3/server/.venv/bin/python -m unittest deploy/test_db_env_safety.py -v
"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER_DIR = ROOT / "telescopefish-backend-v3" / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from app.core.db_url import DbUrlError, validate_postgres_url, validate_startup_db_env  # noqa: E402

FAKE_SECRET = "FAKE_DB_PW_7c1e9a"
FAKE_PASSWORD_ONLY = FAKE_SECRET
FAKE_PLACEHOLDER_URL = (
    "postgresql://postgres:[YOUR-DATABASE-PASSWORD]@aws-0-region.pooler.supabase.com:6543/postgres?sslmode=require"
)
FAKE_PLACEHOLDER_URL_2 = "postgresql://USER:PASSWORD@HOST:5432/postgres"
FAKE_VALID_UNREACHABLE_URL = f"postgresql://fakeuser:{FAKE_SECRET}@127.0.0.1:1/fakedb"
FAKE_DEMO_PASSWORD = "FAKE_DEMO_PW_123456"
FAKE_SECRET_KEY = "fake-secret-key-for-test-only"
FAKE_DEVICE_KEYS = "SL01-L:fake-left-key,SL01-R:fake-right-key"


def _env(**extra: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", "/tmp"),
        "PYTHONIOENCODING": "utf-8",
    }
    env.update(extra)
    return env


def _run(args: list[str], *, cwd: Path, env: dict[str, str], timeout: int = 25) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd),
        env=env,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def _assert_safe(test: unittest.TestCase, proc: subprocess.CompletedProcess[str], *, allow_connection_failed: bool = False) -> str:
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    test.assertNotIn(FAKE_SECRET, out)
    test.assertNotIn("Traceback (most recent call last)", out)
    test.assertNotIn("postgresql://fakeuser", out)
    if not allow_connection_failed:
        test.assertNotIn("connection failed", out.lower())
    test.assertNotIn("[YOUR-DATABASE-PASSWORD]", out)
    return out


class DbUrlValidationTests(unittest.TestCase):
    def test_password_only_is_rejected_without_echo(self) -> None:
        with self.assertRaises(DbUrlError) as ctx:
            validate_postgres_url(FAKE_PASSWORD_ONLY, "DATABASE_URL")
        msg = str(ctx.exception)
        self.assertIn("DATABASE_URL", msg)
        self.assertNotIn(FAKE_SECRET, msg)
        self.assertNotIn("Traceback", msg)

    def test_placeholders_are_rejected_without_echo(self) -> None:
        for url in (FAKE_PLACEHOLDER_URL, FAKE_PLACEHOLDER_URL_2):
            with self.assertRaises(DbUrlError) as ctx:
                validate_postgres_url(url, "MIGRATION_DATABASE_URL")
            msg = str(ctx.exception)
            self.assertIn("MIGRATION_DATABASE_URL", msg)
            self.assertNotIn("[YOUR-DATABASE-PASSWORD]", msg)
            self.assertNotIn("USER:PASSWORD", msg)
            self.assertNotIn(FAKE_SECRET, msg)

    def test_missing_scheme_host_user_database_port_are_rejected(self) -> None:
        bad_urls = [
            "postgres:only-password",
            "postgresql://user:pass@/db",
            "postgresql://:pass@host:5432/db",
            "postgresql://user:pass@host:5432/",
            "postgresql://user:pass@host:notaport/db",
            "mysql://user:pass@host:3306/db",
            "postgresql://user:pass@host:5432/db\nINJECTED",
        ]
        for url in bad_urls:
            with self.assertRaises(DbUrlError, msg=url.split(":", 1)[0]):
                validate_postgres_url(url, "DATABASE_URL")

    def test_valid_fake_urls_are_accepted(self) -> None:
        self.assertEqual(validate_postgres_url(FAKE_VALID_UNREACHABLE_URL, "DATABASE_URL"), FAKE_VALID_UNREACHABLE_URL)
        self.assertEqual(
            validate_postgres_url("postgresql://postgres@127.0.0.1:55440/hyojasin_v3", "DATABASE_URL"),
            "postgresql://postgres@127.0.0.1:55440/hyojasin_v3",
        )

    def test_startup_checks_both_runtime_and_migration(self) -> None:
        with self.assertRaises(DbUrlError) as ctx:
            validate_startup_db_env({"DATABASE_URL": FAKE_VALID_UNREACHABLE_URL, "MIGRATION_DATABASE_URL": FAKE_PASSWORD_ONLY})
        self.assertIn("MIGRATION_DATABASE_URL", str(ctx.exception))
        with self.assertRaises(DbUrlError) as ctx:
            validate_startup_db_env({"DATABASE_URL": FAKE_PASSWORD_ONLY, "MIGRATION_DATABASE_URL": FAKE_VALID_UNREACHABLE_URL})
        self.assertIn("DATABASE_URL", str(ctx.exception))
        runtime, migration = validate_startup_db_env({"DATABASE_URL": FAKE_VALID_UNREACHABLE_URL})
        self.assertEqual(runtime, migration)


class CliSafetyTests(unittest.TestCase):
    def test_check_db_env_password_only_safe(self) -> None:
        proc = _run(
            [sys.executable, str(ROOT / "deploy" / "check_db_env.py")],
            cwd=ROOT,
            env=_env(DATABASE_URL=FAKE_PASSWORD_ONLY, MIGRATION_DATABASE_URL=FAKE_PASSWORD_ONLY),
        )
        self.assertEqual(proc.returncode, 2)
        out = _assert_safe(self, proc)
        self.assertIn("DATABASE_URL", out)
        self.assertIn("database configuration error", out)

    def test_check_db_env_placeholder_safe(self) -> None:
        proc = _run(
            [sys.executable, str(ROOT / "deploy" / "check_db_env.py")],
            cwd=ROOT,
            env=_env(DATABASE_URL=FAKE_VALID_UNREACHABLE_URL, MIGRATION_DATABASE_URL=FAKE_PLACEHOLDER_URL),
        )
        self.assertEqual(proc.returncode, 2)
        out = _assert_safe(self, proc)
        self.assertIn("MIGRATION_DATABASE_URL", out)
        self.assertIn("placeholder", out)

    def test_check_db_env_valid_fake_url_ok(self) -> None:
        proc = _run(
            [sys.executable, str(ROOT / "deploy" / "check_db_env.py")],
            cwd=ROOT,
            env=_env(DATABASE_URL=FAKE_VALID_UNREACHABLE_URL, MIGRATION_DATABASE_URL=FAKE_VALID_UNREACHABLE_URL),
        )
        self.assertEqual(proc.returncode, 0)
        out = _assert_safe(self, proc)
        self.assertIn("database environment OK", out)

    def test_start_render_stops_before_migrate_on_bad_url(self) -> None:
        proc = _run(
            ["bash", str(ROOT / "deploy" / "start_render.sh")],
            cwd=ROOT,
            env=_env(
                PYTHON_BIN=sys.executable,
                DATABASE_URL=FAKE_PASSWORD_ONLY,
                MIGRATION_DATABASE_URL=FAKE_PASSWORD_ONLY,
            ),
        )
        self.assertEqual(proc.returncode, 2)
        out = _assert_safe(self, proc)
        self.assertIn("validate database environment", out)
        self.assertIn("database configuration error", out)
        self.assertNotIn("migrate schema=", out)

    def test_migrate_cli_password_only_safe(self) -> None:
        proc = _run(
            [sys.executable, "-m", "app.core.migrate", "--schema", "care_app"],
            cwd=SERVER_DIR,
            env=_env(DATABASE_URL=FAKE_PASSWORD_ONLY, MIGRATION_DATABASE_URL=FAKE_PASSWORD_ONLY),
        )
        self.assertEqual(proc.returncode, 2)
        out = _assert_safe(self, proc)
        self.assertIn("MIGRATION_DATABASE_URL", out)
        self.assertIn("migration configuration error", out)

    def test_migrate_cli_placeholder_safe(self) -> None:
        proc = _run(
            [sys.executable, "-m", "app.core.migrate", "--schema", "care_app"],
            cwd=SERVER_DIR,
            env=_env(DATABASE_URL=FAKE_PLACEHOLDER_URL, MIGRATION_DATABASE_URL=FAKE_PLACEHOLDER_URL),
        )
        self.assertEqual(proc.returncode, 2)
        out = _assert_safe(self, proc)
        self.assertIn("MIGRATION_DATABASE_URL", out)
        self.assertIn("placeholder", out)

    def test_migrate_cli_connection_error_safe(self) -> None:
        proc = _run(
            [sys.executable, "-m", "app.core.migrate", "--schema", "care_app"],
            cwd=SERVER_DIR,
            env=_env(DATABASE_URL=FAKE_VALID_UNREACHABLE_URL, MIGRATION_DATABASE_URL=FAKE_VALID_UNREACHABLE_URL),
        )
        self.assertEqual(proc.returncode, 1)
        out = _assert_safe(self, proc)
        self.assertIn("migration failed", out)
        self.assertNotIn("OperationalError:", out)

    def test_seed_cli_password_only_safe(self) -> None:
        proc = _run(
            [sys.executable, "-m", "app.seed"],
            cwd=SERVER_DIR,
            env=_env(
                DATABASE_URL=FAKE_PASSWORD_ONLY,
                DEMO_PASSWORD=FAKE_DEMO_PASSWORD,
                SECRET_KEY=FAKE_SECRET_KEY,
                DEVICE_KEYS=FAKE_DEVICE_KEYS,
            ),
        )
        self.assertEqual(proc.returncode, 2)
        out = _assert_safe(self, proc)
        self.assertIn("DATABASE_URL", out)
        self.assertIn("seed configuration error", out)

    def test_seed_cli_connection_error_safe(self) -> None:
        proc = _run(
            [sys.executable, "-m", "app.seed"],
            cwd=SERVER_DIR,
            env=_env(
                DATABASE_URL=FAKE_VALID_UNREACHABLE_URL,
                DEMO_PASSWORD=FAKE_DEMO_PASSWORD,
                SECRET_KEY=FAKE_SECRET_KEY,
                DEVICE_KEYS=FAKE_DEVICE_KEYS,
            ),
        )
        self.assertEqual(proc.returncode, 1)
        out = _assert_safe(self, proc)
        self.assertIn("seed failed", out)
        self.assertNotIn("OperationalError:", out)

    def test_seed_render_cli_safe(self) -> None:
        base = dict(DEMO_PASSWORD=FAKE_DEMO_PASSWORD, SECRET_KEY=FAKE_SECRET_KEY, DEVICE_KEYS=FAKE_DEVICE_KEYS)
        for url, expected in ((FAKE_PASSWORD_ONLY, 2), (FAKE_PLACEHOLDER_URL, 2), (FAKE_VALID_UNREACHABLE_URL, 1)):
            proc = _run(
                [sys.executable, str(ROOT / "deploy" / "seed_render.py")],
                cwd=ROOT,
                env=_env(DATABASE_URL=url, MIGRATION_DATABASE_URL=url, **base),
            )
            self.assertEqual(proc.returncode, expected, msg=url.split(":", 1)[0])
            out = _assert_safe(self, proc)
            self.assertIn("[seed]", out)

    def test_seed_virtual_demo_cli_safe(self) -> None:
        for url, expected in ((FAKE_PASSWORD_ONLY, 2), (FAKE_VALID_UNREACHABLE_URL, 1)):
            proc = _run(
                [sys.executable, "tools/seed_virtual_demo.py"],
                cwd=SERVER_DIR,
                env=_env(DATABASE_URL=url),
            )
            self.assertEqual(proc.returncode, expected)
            out = _assert_safe(self, proc)
            self.assertIn("seed", out)


if __name__ == "__main__":
    unittest.main()
