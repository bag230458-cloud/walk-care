from __future__ import annotations

from typing import Any

from app.core.errors import ApiError


def check_elder(conn: Any, user: dict[str, Any], elder_id: int, log: bool = True) -> dict[str, Any]:
    elder = conn.execute("SELECT * FROM elders WHERE id = %s", (elder_id,)).fetchone()
    if elder is None:
        raise ApiError("NOT_FOUND", "대상자를 찾을 수 없습니다")

    role = user.get("role")
    user_id = user.get("id")
    allowed = False
    if role == "admin":
        allowed = True
    elif role == "worker":
        allowed = elder["worker_id"] == user_id
    elif role == "guardian":
        allowed = (
            conn.execute(
                "SELECT 1 FROM guardians WHERE elder_id = %s AND user_id = %s",
                (elder_id, user_id),
            ).fetchone()
            is not None
        )
    elif role == "elder":
        allowed = elder["user_id"] == user_id

    if not allowed:
        raise ApiError("FORBIDDEN", "이 대상자에 접근할 권한이 없습니다")

    if log:
        conn.execute(
            "INSERT INTO access_logs(user_id, action, target_type, target_id, at) "
            "VALUES (%s, %s, %s, %s, now())",
            (user_id, "view_elder", "elder", elder_id),
        )
    return elder
