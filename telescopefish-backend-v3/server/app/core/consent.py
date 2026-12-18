from __future__ import annotations

from typing import Any


def has_consent(conn: Any, elder_id: int, scope: str) -> bool:
    row = conn.execute(
        "SELECT granted FROM consents WHERE elder_id = %s AND scope = %s "
        "ORDER BY changed_at DESC, id DESC LIMIT 1",
        (elder_id, scope),
    ).fetchone()
    return bool(row["granted"]) if row is not None else False
