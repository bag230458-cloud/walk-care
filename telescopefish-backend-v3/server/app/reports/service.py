from __future__ import annotations

from datetime import timedelta
from typing import Any

from app.cases import service as cases_service
from app.core.errors import ApiError
from app.core.time import iso, now_kst

KINDS = {"ok", "sick", "no_meal", "no_sleep", "lonely", "hospital", "sos"}


def create_report(conn: Any, user: dict[str, Any], kind: str) -> dict[str, Any]:
    if kind not in KINDS:
        raise ApiError("VALIDATION", "보고 종류가 올바르지 않습니다", {"field": "kind"})
    elder = conn.execute("SELECT * FROM elders WHERE user_id = %s ORDER BY id LIMIT 1", (user["id"],)).fetchone()
    if elder is None:
        raise ApiError("NOT_FOUND", "대상자를 찾을 수 없습니다")
    elder_id = int(elder["id"])
    if kind == "sos":
        recent = conn.execute(
            "SELECT id, kind, created_at, case_id FROM elder_reports "
            "WHERE elder_id = %s AND kind = 'sos' AND created_at > now() - interval '60 seconds' "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (elder_id,),
        ).fetchone()
        if recent is not None:
            return {
                "id": recent["id"], "kind": recent["kind"],
                "created_at": iso(recent["created_at"]), "case_id": recent["case_id"],
            }
        case_id = cases_service.ensure_case(
            conn, elder_id, "sos", event_key=None, text="긴급 도움 요청을 눌렀음"
        )
        conn.execute(
            "UPDATE cases SET status = CASE WHEN status = 'consulting' THEN status ELSE 'escalated' END, "
            "escalate_reason = CASE WHEN status = 'consulting' THEN escalate_reason ELSE 'sos' END, "
            "escalated_at = CASE WHEN status = 'consulting' THEN escalated_at ELSE now() END WHERE id = %s",
            (case_id,),
        )
        row = conn.execute(
            "INSERT INTO elder_reports(elder_id, kind, case_id, created_at) VALUES (%s, %s, %s, %s) RETURNING *",
            (elder_id, kind, case_id, now_kst()),
        ).fetchone()
        return {"id": row["id"], "kind": row["kind"], "created_at": iso(row["created_at"]), "case_id": row["case_id"]}
    row = conn.execute(
        "INSERT INTO elder_reports(elder_id, kind, case_id, created_at) VALUES (%s, %s, NULL, %s) RETURNING *",
        (elder_id, kind, now_kst()),
    ).fetchone()
    return {"id": row["id"], "kind": row["kind"], "created_at": iso(row["created_at"]), "case_id": None}
