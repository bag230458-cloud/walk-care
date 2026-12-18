"""Safe validation helpers for PostgreSQL connection URLs.

Error messages contain only the variable name and a generic reason. They never
include the supplied value, password, query string, or exception text.
"""
from __future__ import annotations

import os
from typing import Mapping
from urllib.parse import urlsplit

_PLACEHOLDER_TOKENS = (
    "YOUR-DATABASE-PASSWORD",
    "YOUR_DATABASE_PASSWORD",
    "YOUR-PASSWORD",
    "YOUR_PASSWORD",
    "YOUR-USER",
    "YOUR_USER",
    "CHANGE_ME",
    "CHANGE-ME",
    "PLACEHOLDER",
    "REPLACE-WITH",
    "REPLACE_WITH",
    "PROJECT-REF",
    "PROJECT_REF",
)
_PLACEHOLDER_USERNAMES = {"USER", "YOUR-USER", "YOUR_USER", "USERNAME"}
_PLACEHOLDER_PASSWORDS = {"PASSWORD", "YOUR-PASSWORD", "YOUR_PASSWORD", "YOUR-DATABASE-PASSWORD", "YOUR_DATABASE_PASSWORD"}
_PLACEHOLDER_HOSTS = {"HOST", "YOUR-HOST", "YOUR_HOST", "PROJECT-REF", "PROJECT_REF", "REGION"}


class DbUrlError(ValueError):
    """Invalid database URL configuration (safe message, never the value)."""


def validate_postgres_url(value: str | None, var_name: str = "DATABASE_URL") -> str:
    """Return a normalized URL or raise DbUrlError with a safe message."""
    if not isinstance(value, str) or not value.strip():
        raise DbUrlError(
            f"{var_name} is required: set a full PostgreSQL URI "
            "(postgresql://user:password@host:5432/database)"
        )
    raw = value.strip()
    if any(ch.isspace() or ord(ch) < 32 for ch in raw):
        raise DbUrlError(f"{var_name} is not a valid PostgreSQL URI (whitespace or control characters found)")
    if any(ch in raw for ch in "[]<>"):
        raise DbUrlError(f"{var_name} still contains an unreplaced placeholder or invalid bracket")
    upper = raw.upper()
    for token in _PLACEHOLDER_TOKENS:
        if token in upper:
            raise DbUrlError(f"{var_name} still contains an unreplaced placeholder")
    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise DbUrlError(f"{var_name} is not a valid PostgreSQL URI") from exc
    if parts.scheme.lower() not in ("postgresql", "postgres"):
        raise DbUrlError(f"{var_name} must be a full PostgreSQL URI starting with postgresql:// or postgres://")
    if not parts.hostname:
        raise DbUrlError(f"{var_name} must include a database host")
    if parts.hostname.upper() in _PLACEHOLDER_HOSTS:
        raise DbUrlError(f"{var_name} still contains an unreplaced host placeholder")
    if not parts.username:
        raise DbUrlError(f"{var_name} must include a database user")
    if parts.username.upper() in _PLACEHOLDER_USERNAMES:
        raise DbUrlError(f"{var_name} still contains an unreplaced user placeholder")
    if parts.password is not None and parts.password.upper() in _PLACEHOLDER_PASSWORDS:
        raise DbUrlError(f"{var_name} still contains an unreplaced password placeholder")
    if not parts.path or parts.path == "/":
        raise DbUrlError(f"{var_name} must include a database name")
    try:
        port = parts.port
    except ValueError as exc:
        raise DbUrlError(f"{var_name} has an invalid port") from exc
    if port is not None and not (1 <= port <= 65535):
        raise DbUrlError(f"{var_name} has an invalid port")
    return raw


def validate_startup_db_env(environ: Mapping[str, str] | None = None) -> tuple[str, str]:
    """Validate runtime and migration URLs before startup.

    MIGRATION_DATABASE_URL falls back to DATABASE_URL when unset, preserving the
    existing migration runner behavior. Both effective URLs are validated.
    """
    env = os.environ if environ is None else environ
    runtime = validate_postgres_url(env.get("DATABASE_URL", ""), "DATABASE_URL")
    migration_raw = env.get("MIGRATION_DATABASE_URL", "")
    if migration_raw and migration_raw.strip():
        migration = validate_postgres_url(migration_raw, "MIGRATION_DATABASE_URL")
    else:
        migration = runtime
    return runtime, migration
