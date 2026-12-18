from __future__ import annotations

from typing import Any

from app.core.auth import DUMMY_PASSWORD_HASH, encode_token, verify_password
from app.core.errors import ApiError

LOGIN_ERROR_MESSAGE = "아이디나 비밀번호가 맞지 않습니다"


def _primary_elder_id(conn: Any, user: dict[str, Any]) -> int | None:
    role = user["role"]
    if role == "elder":
        row = conn.execute(
            "SELECT id FROM elders WHERE user_id = %s ORDER BY id LIMIT 1",
            (user["id"],),
        ).fetchone()
    elif role == "guardian":
        row = conn.execute(
            "SELECT elder_id AS id FROM guardians WHERE user_id = %s ORDER BY elder_id LIMIT 1",
            (user["id"],),
        ).fetchone()
    else:
        return None
    return row["id"] if row is not None else None


def _linked_elders(conn: Any, user: dict[str, Any]) -> list[dict[str, Any]]:
    role = user["role"]
    if role == "admin":
        rows = conn.execute("SELECT id, alias FROM elders ORDER BY id").fetchall()
    elif role == "worker":
        rows = conn.execute(
            "SELECT id, alias FROM elders WHERE worker_id = %s ORDER BY id",
            (user["id"],),
        ).fetchall()
    elif role == "guardian":
        rows = conn.execute(
            "SELECT e.id, e.alias FROM elders e "
            "JOIN guardians g ON g.elder_id = e.id "
            "WHERE g.user_id = %s ORDER BY e.id",
            (user["id"],),
        ).fetchall()
    elif role == "elder":
        rows = conn.execute(
            "SELECT id, alias FROM elders WHERE user_id = %s ORDER BY id",
            (user["id"],),
        ).fetchall()
    else:
        rows = []
    return [{"id": row["id"], "alias": row["alias"]} for row in rows]


def login(conn: Any, username: str, password: str) -> dict[str, Any]:
    user = conn.execute(
        "SELECT id, role, username, password_hash, display_name FROM users WHERE username = %s",
        (username,),
    ).fetchone()
    if user is None:
        # Perform the same password-hash work for an unknown account.
        verify_password(password, DUMMY_PASSWORD_HASH)
        raise ApiError("UNAUTHORIZED", LOGIN_ERROR_MESSAGE)
    if not verify_password(password, user["password_hash"]):
        raise ApiError("UNAUTHORIZED", LOGIN_ERROR_MESSAGE)

    return {
        "token": encode_token(user["id"], user["role"]),
        "role": user["role"],
        "user_id": user["id"],
        "elder_id": _primary_elder_id(conn, user),
    }


def me(conn: Any, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": user["id"],
        "role": user["role"],
        "display_name": user["display_name"],
        "elders": _linked_elders(conn, user),
    }
