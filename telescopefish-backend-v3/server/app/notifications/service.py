from __future__ import annotations

from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb

from app.core.errors import ApiError
from app.core.time import iso, now_kst

KINDS = {"checkin_request", "checkin_answer", "checkin_no_answer", "checkin_late", "case_escalated"}


def notify(
    conn: Any,
    user_id: int,
    kind: str,
    title: str,
    body: str,
    case_id: int | None = None,
    *,
    dedup_key: str | None = None,
) -> int | None:
    """Create an in-app notification; explicit dedup_key makes repeated calls idempotent."""
    if kind not in KINDS:
        raise ApiError("VALIDATION", "알림 종류가 올바르지 않습니다", {"field": "kind"})
    if not isinstance(title, str) or not title.strip() or not isinstance(body, str) or not body.strip():
        raise ApiError("VALIDATION", "알림 제목과 내용이 필요합니다", {"field": "title"})
    key = dedup_key or f"{kind}:{case_id or 0}:{user_id}:{uuid4().hex}"
    row = conn.execute(
        """
        INSERT INTO notifications(user_id, kind, title, body, case_id, created_at, dedup_key)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (user_id, dedup_key) DO NOTHING
        RETURNING id
        """,
        (user_id, kind, title.strip()[:200], body.strip()[:1000], case_id, now_kst(), key),
    ).fetchone()
    if row is not None:
        return int(row["id"])
    existing = conn.execute(
        "SELECT id FROM notifications WHERE user_id = %s AND dedup_key = %s", (user_id, key)
    ).fetchone()
    return int(existing["id"]) if existing is not None else None


def list_notifications(conn: Any, user: dict[str, Any]) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT id, kind, title, body, case_id, created_at, read_at FROM notifications "
        "WHERE user_id = %s ORDER BY created_at DESC, id DESC LIMIT 200",
        (user["id"],),
    ).fetchall()
    items = [
        {
            "id": int(row["id"]), "kind": row["kind"], "title": row["title"], "body": row["body"],
            "case_id": row["case_id"], "created_at": iso(row["created_at"]), "read_at": iso(row["read_at"]),
        }
        for row in rows
    ]
    return {"items": items, "unread": sum(1 for item in items if item["read_at"] is None)}


def mark_read(conn: Any, user: dict[str, Any], ids: Any) -> dict[str, Any]:
    if not isinstance(ids, list) or any(not isinstance(value, int) or isinstance(value, bool) for value in ids):
        raise ApiError("VALIDATION", "ids는 정수 배열이어야 합니다", {"field": "ids"})
    if not ids:
        return {"updated": 0}
    result = conn.execute(
        "UPDATE notifications SET read_at = now() WHERE user_id = %s AND id = ANY(%s) AND read_at IS NULL",
        (user["id"], ids),
    )
    return {"updated": int(result.rowcount)}
