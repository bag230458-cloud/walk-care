from __future__ import annotations

import os
import re
from dataclasses import dataclass

from app.core.db_url import DbUrlError, validate_postgres_url

_SCHEMA_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class ConfigError(RuntimeError):
    """Required environment configuration is missing or invalid (names only, never values)."""


@dataclass(frozen=True)
class Settings:
    database_url: str
    secret_key: str
    demo_password: str
    device_keys: str
    checkin_deadline_s: int
    schema: str = "care_app"


def get_settings() -> Settings:
    required = {
        "DATABASE_URL": os.environ.get("DATABASE_URL", ""),
        "SECRET_KEY": os.environ.get("SECRET_KEY", ""),
        "DEMO_PASSWORD": os.environ.get("DEMO_PASSWORD", ""),
    }
    missing = [name for name, value in required.items() if not value.strip()]
    if missing:
        raise ConfigError("필수 환경변수가 없습니다: " + ", ".join(missing))

    raw_deadline = os.environ.get("CHECKIN_DEADLINE_S", "30").strip() or "30"
    try:
        deadline = int(raw_deadline)
    except ValueError as exc:
        raise ConfigError("CHECKIN_DEADLINE_S 값이 올바르지 않습니다") from exc
    if deadline <= 0:
        raise ConfigError("CHECKIN_DEADLINE_S 값이 올바르지 않습니다")

    schema = os.environ.get("CARE_APP_SCHEMA", "care_app").strip() or "care_app"
    if not _SCHEMA_RE.fullmatch(schema):
        raise ConfigError("CARE_APP_SCHEMA 값이 올바르지 않습니다")

    try:
        database_url = validate_postgres_url(required["DATABASE_URL"], "DATABASE_URL")
    except DbUrlError as exc:
        raise ConfigError(str(exc)) from exc

    return Settings(
        database_url=database_url,
        secret_key=required["SECRET_KEY"],
        demo_password=required["DEMO_PASSWORD"],
        device_keys=os.environ.get("DEVICE_KEYS", ""),
        checkin_deadline_s=deadline,
        schema=schema,
    )
