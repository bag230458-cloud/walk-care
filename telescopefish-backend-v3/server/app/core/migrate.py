"""SQL migration runner for the care_app schema (PostgreSQL, psycopg3).

No ORM. Each migration file runs in its own transaction while a session-level
advisory lock serializes the whole migration run for the target schema.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
from pathlib import Path

import psycopg
from psycopg import sql

from app.core.db_url import DbUrlError, validate_postgres_url

DEFAULT_SCHEMA = "care_app"
DEFAULT_MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
ADVISORY_LOCK_NAMESPACE = 20261219
BROWSER_ROLES = ("anon", "authenticated")
_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class MigrationError(RuntimeError):
    """Base class for migration failures."""


class ChecksumMismatchError(MigrationError):
    """An already applied migration file no longer has its recorded checksum."""


class SchemaNameError(ValueError):
    """The schema name is not a safe, unqualified PostgreSQL identifier."""


def validate_schema_name(schema: str) -> str:
    if not isinstance(schema, str) or not _SCHEMA_RE.fullmatch(schema):
        raise SchemaNameError("schema must match ^[a-z_][a-z0-9_]{0,62}$")
    return schema


def migration_checksum(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def discover_migrations(migrations_dir: Path | None = None) -> list[Path]:
    directory = Path(migrations_dir) if migrations_dir is not None else DEFAULT_MIGRATIONS_DIR
    if not directory.is_dir():
        raise MigrationError(f"migrations directory not found: {directory}")
    files = sorted(p for p in directory.iterdir() if p.is_file() and p.suffix == ".sql")
    if not files:
        raise MigrationError(f"no .sql migrations found in {directory}")
    return files


def _apply_permissions(conn: psycopg.Connection, schema: str) -> None:
    """Keep the schema and its objects out of PUBLIC and browser-facing roles."""
    schema_ident = sql.Identifier(schema)

    conn.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(schema_ident))
    conn.execute(sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM PUBLIC").format(schema_ident))
    conn.execute(sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA {} FROM PUBLIC").format(schema_ident))
    conn.execute(sql.SQL("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {} FROM PUBLIC").format(schema_ident))
    conn.execute(
        sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC").format(
            schema_ident
        )
    )

    for role in BROWSER_ROLES:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
        if not exists:
            continue
        role_ident = sql.Identifier(role)
        conn.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}").format(schema_ident, role_ident))
        conn.execute(
            sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}").format(schema_ident, role_ident)
        )
        conn.execute(
            sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA {} FROM {}").format(schema_ident, role_ident)
        )
        conn.execute(
            sql.SQL("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {} FROM {}").format(schema_ident, role_ident)
        )
        conn.execute(
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} REVOKE ALL ON TABLES FROM {}").format(
                schema_ident, role_ident
            )
        )
        conn.execute(
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} REVOKE ALL ON SEQUENCES FROM {}").format(
                schema_ident, role_ident
            )
        )
        conn.execute(
            sql.SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} REVOKE ALL ON FUNCTIONS FROM {}").format(
                schema_ident, role_ident
            )
        )


def migrate(
    database_url: str,
    *,
    schema: str = DEFAULT_SCHEMA,
    migrations_dir: Path | None = None,
    apply_permissions: bool = True,
) -> list[str]:
    """Apply pending SQL migrations and return the versions applied in this run.

    An applied version is skipped only when its file checksum matches
    schema_migrations. A changed checksum aborts before any pending version runs.
    """
    validate_schema_name(schema)
    database_url = validate_postgres_url(database_url, "DATABASE_URL")
    files = discover_migrations(migrations_dir)
    checksums = {path.name: migration_checksum(path) for path in files}

    conn = psycopg.connect(database_url)
    locked = False
    try:
        conn.execute(
            "SELECT pg_advisory_lock(%s, hashtext(%s))",
            (ADVISORY_LOCK_NAMESPACE, schema),
        )
        locked = True
        conn.commit()

        schema_ident = sql.Identifier(schema)
        conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(schema_ident))
        conn.commit()
        conn.execute(sql.SQL("SET search_path TO {}").format(schema_ident))
        conn.commit()

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version text PRIMARY KEY,
                checksum text NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        conn.commit()

        applied_rows = dict(conn.execute("SELECT version, checksum FROM schema_migrations").fetchall())
        for version, checksum in applied_rows.items():
            if version not in checksums:
                raise MigrationError(f"applied migration file is missing: {version}")
            if checksums[version] != checksum:
                raise ChecksumMismatchError(f"checksum changed for applied migration: {version}")

        newly_applied: list[str] = []
        for path in files:
            version = path.name
            if version in applied_rows:
                continue
            script = path.read_text(encoding="utf-8")
            try:
                # cursor.execute without params uses the simple query protocol,
                # allowing one file to contain multiple statements.
                conn.execute(script)
                conn.execute(
                    "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                    (version, checksums[version]),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            newly_applied.append(version)

        if apply_permissions:
            try:
                _apply_permissions(conn, schema)
                conn.commit()
            except Exception:
                conn.rollback()
                raise

        return newly_applied
    finally:
        try:
            conn.rollback()
            if locked:
                conn.execute(
                    "SELECT pg_advisory_unlock(%s, hashtext(%s))",
                    (ADVISORY_LOCK_NAMESPACE, schema),
                )
                conn.commit()
        except Exception:
            pass
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply care_app PostgreSQL migrations.")
    parser.add_argument("--schema", default=DEFAULT_SCHEMA, help="target PostgreSQL schema")
    parser.add_argument("--migrations-dir", type=Path, default=DEFAULT_MIGRATIONS_DIR)
    args = parser.parse_args(argv)

    migration_raw = os.environ.get("MIGRATION_DATABASE_URL", "")
    if migration_raw and migration_raw.strip():
        var_name = "MIGRATION_DATABASE_URL"
        raw_url = migration_raw
    else:
        var_name = "DATABASE_URL"
        raw_url = os.environ.get("DATABASE_URL", "")
    if not raw_url:
        print(f"{var_name} is required: set a full PostgreSQL URI", file=sys.stderr)
        return 2
    try:
        database_url = validate_postgres_url(raw_url, var_name)
    except DbUrlError as exc:
        print(f"migration configuration error: {exc}", file=sys.stderr)
        return 2
    try:
        applied = migrate(
            database_url,
            schema=args.schema,
            migrations_dir=args.migrations_dir,
        )
    except DbUrlError as exc:
        print(f"migration configuration error: {exc}", file=sys.stderr)
        return 2
    except (MigrationError, SchemaNameError) as exc:
        print(f"migration failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - never print connection exception text or traceback
        print(
            f"migration failed: {type(exc).__name__} "
            "(database connection or SQL error; check MIGRATION_DATABASE_URL/DATABASE_URL and database availability)",
            file=sys.stderr,
        )
        return 1
    print(f"applied={len(applied)} versions={','.join(applied) if applied else 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
