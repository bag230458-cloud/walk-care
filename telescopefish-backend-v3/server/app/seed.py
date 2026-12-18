from __future__ import annotations

import os
import sys
from typing import Any, Iterable

from psycopg.types.json import Jsonb

from app.core.auth import hash_device_key, hash_password, verify_password
from app.core.config import ConfigError
from app.core.db import tx
from app.core.db_url import DbUrlError, validate_postgres_url
from app.core.time import now_kst

# (role, username, display_name)
USERS = [
    ("worker", "worker1", "복지사"),
    ("guardian", "guardian1", "보호자 1"),
    ("guardian", "guardian2", "보호자 2"),
    ("guardian", "guardian3", "보호자 3"),
    ("elder", "elder1", "어르신 계정 1"),
    ("elder", "elder2", "어르신 계정 2"),
    ("admin", "admin1", "시연 관리자"),
]

# id, alias, birth_year, dong, virtual_history, is_demo, account_username
ELDERS = [
    (1, "어르신 A", 1948, "신당동", [{"name": "노인맞춤돌봄서비스", "status": "using"}], True, None),
    (2, "어르신 B", 1945, "황학동", [{"name": "급식·돌봄 지원", "status": "unknown"}], True, "elder2"),
    (3, "어르신 C", 1942, "약수동", [], True, None),
    (4, "어르신 D", 1951, "다산동", [{"name": "노인맞춤돌봄서비스", "status": "using"}], True, None),
    (5, "어르신 E", 1947, "중림동", [], True, None),
    (6, "어르신 F", 1954, "필동", [], True, None),
    (7, "어르신 G", 1949, "청구동", [], True, None),
    (8, "어르신 H", 1943, "회현동", [], True, None),
    (9, "시연자", None, "신당동", [], False, "elder1"),
]

# elder_id, guardian_username, relation
GUARDIANS = [
    (1, "guardian2", "자녀"),
    (2, "guardian1", "자녀"),
    (3, "guardian3", "배우자"),
    (5, "guardian3", "자녀"),
    (6, "guardian3", "형제"),
    (7, "guardian3", "자녀"),
    (9, "guardian1", "자녀"),
]

GUARDIAN_ELDER_IDS = {row[0] for row in GUARDIANS}


def _parse_device_keys(raw: str) -> dict[str, tuple[str, str]]:
    devices: dict[str, tuple[str, str]] = {}
    if not raw.strip():
        return devices
    for item in raw.split(","):
        token = item.strip()
        if not token:
            continue
        if ":" not in token:
            raise ConfigError("DEVICE_KEYS 형식이 올바르지 않습니다")
        device_id, key = token.split(":", 1)
        device_id = device_id.strip()
        key = key.strip()
        if not device_id or not key:
            raise ConfigError("DEVICE_KEYS 형식이 올바르지 않습니다")
        if not (device_id.endswith("-L") or device_id.endswith("-R")):
            raise ConfigError("DEVICE_KEYS 기기 이름은 -L 또는 -R로 끝나야 합니다")
        if device_id in devices:
            raise ConfigError("DEVICE_KEYS에 같은 기기 이름이 중복되었습니다")
        devices[device_id] = (device_id[-1], key)
    return devices


def _upsert_users(conn: Any, demo_password: str) -> dict[str, int]:
    ids: dict[str, int] = {}
    for role, username, display_name in USERS:
        row = conn.execute(
            "SELECT id, role, display_name, password_hash FROM users WHERE username = %s",
            (username,),
        ).fetchone()
        if row is None:
            user_id = conn.execute(
                "INSERT INTO users(role, username, password_hash, display_name) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (role, username, hash_password(demo_password), display_name),
            ).fetchone()["id"]
        else:
            user_id = row["id"]
            if row["role"] != role or row["display_name"] != display_name:
                conn.execute(
                    "UPDATE users SET role = %s, display_name = %s WHERE id = %s",
                    (role, display_name, user_id),
                )
            if not verify_password(demo_password, row["password_hash"]):
                conn.execute(
                    "UPDATE users SET password_hash = %s WHERE id = %s",
                    (hash_password(demo_password), user_id),
                )
        ids[username] = user_id
    return ids


def _upsert_elders(conn: Any, user_ids: dict[str, int]) -> None:
    worker_id = user_ids["worker1"]
    for elder_id, alias, birth_year, dong, virtual_history, is_demo, account_name in ELDERS:
        account_id = user_ids[account_name] if account_name else None
        conn.execute(
            """
            INSERT INTO elders(
                id, alias, birth_year, sex, region_code, dong, lat, lng,
                worker_id, user_id, virtual_history, is_demo
            ) VALUES (%s, %s, %s, NULL, '11140', %s, NULL, NULL, %s, %s, %s, %s)
            ON CONFLICT (id) DO UPDATE SET
                alias = EXCLUDED.alias,
                birth_year = EXCLUDED.birth_year,
                region_code = EXCLUDED.region_code,
                dong = EXCLUDED.dong,
                worker_id = EXCLUDED.worker_id,
                user_id = EXCLUDED.user_id,
                virtual_history = EXCLUDED.virtual_history,
                is_demo = EXCLUDED.is_demo
            """,
            (
                elder_id, alias, birth_year, dong, worker_id, account_id,
                Jsonb(virtual_history), is_demo,
            ),
        )


def _upsert_guardians(conn: Any, user_ids: dict[str, int]) -> None:
    for elder_id, username, relation in GUARDIANS:
        conn.execute(
            "INSERT INTO guardians(elder_id, user_id, relation, priority) "
            "VALUES (%s, %s, %s, 1) "
            "ON CONFLICT (elder_id, user_id) DO UPDATE SET "
            "relation = EXCLUDED.relation, priority = EXCLUDED.priority",
            (elder_id, user_ids[username], relation),
        )


def _seed_consents(conn: Any, user_ids: dict[str, int]) -> None:
    changed_by = user_ids["worker1"]
    changed_at = now_kst()
    for elder_id, *_ in ELDERS:
        scopes = [("gait", True), ("guardian_alert", elder_id in GUARDIAN_ELDER_IDS)]
        for scope, granted in scopes:
            exists = conn.execute(
                "SELECT 1 FROM consents WHERE elder_id = %s AND scope = %s LIMIT 1",
                (elder_id, scope),
            ).fetchone()
            if exists is None:
                conn.execute(
                    "INSERT INTO consents(elder_id, scope, granted, changed_by, changed_at) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (elder_id, scope, granted, changed_by, changed_at),
                )


def _seed_devices(conn: Any, raw_device_keys: str) -> None:
    devices = _parse_device_keys(raw_device_keys)
    for device_id, (side, key) in devices.items():
        key_hash = hash_device_key(key)
        conn.execute(
            "INSERT INTO devices(device_id, elder_id, side, key_hash) "
            "VALUES (%s, 9, %s, %s) "
            "ON CONFLICT (device_id) DO UPDATE SET "
            "elder_id = EXCLUDED.elder_id, side = EXCLUDED.side, key_hash = EXCLUDED.key_hash",
            (device_id, side, key_hash),
        )


def seed(conn: Any, *, demo_password: str | None = None, device_keys: str | None = None) -> dict[str, int]:
    password = demo_password if demo_password is not None else os.environ.get("DEMO_PASSWORD", "")
    if not password:
        raise ConfigError("필수 환경변수가 없습니다: DEMO_PASSWORD")
    raw_device_keys = device_keys if device_keys is not None else os.environ.get("DEVICE_KEYS", "")

    user_ids = _upsert_users(conn, password)
    _upsert_elders(conn, user_ids)
    _upsert_guardians(conn, user_ids)
    _seed_consents(conn, user_ids)
    _seed_devices(conn, raw_device_keys)

    return {
        "users": conn.execute("SELECT count(*) AS n FROM users").fetchone()["n"],
        "elders": conn.execute("SELECT count(*) AS n FROM elders").fetchone()["n"],
        "guardians": conn.execute("SELECT count(*) AS n FROM guardians").fetchone()["n"],
        "consents": conn.execute("SELECT count(*) AS n FROM consents").fetchone()["n"],
        "devices": conn.execute("SELECT count(*) AS n FROM devices").fetchone()["n"],
    }


def main(argv: Iterable[str] | None = None) -> int:
    try:
        validate_postgres_url(os.environ.get("DATABASE_URL", ""), "DATABASE_URL")
    except DbUrlError as exc:
        print(f"seed configuration error: {exc}", file=sys.stderr)
        return 2
    try:
        with tx() as conn:
            seed(conn)
    except ConfigError as exc:
        print(f"seed configuration error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI reports class only, never connection values or traceback
        print(
            f"seed failed: {type(exc).__name__} "
            "(database connection or seed error; check DATABASE_URL and database availability)",
            file=sys.stderr,
        )
        return 1
    print("seed complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
