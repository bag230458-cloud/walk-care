from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from psycopg.types.json import Jsonb

from app.analysis import service as analysis_service
from app.core.access import check_elder
from app.core.auth import require
from app.core.db import get_conn
from app.core.errors import ApiError
from app.core.time import iso, now_kst
from app.elders import service as elders_service

router = APIRouter(tags=["cases"])


def _age(birth_year: Any) -> int | None:
    if birth_year is None:
        return None
    return max(0, now_kst().year - int(birth_year))


def _case_item(conn: Any, row: dict[str, Any]) -> dict[str, Any]:
    elder = row.get("alias_row") or conn.execute(
        "SELECT alias, birth_year, dong, worker_id FROM elders WHERE id = %s", (row["elder_id"],)
    ).fetchone()
    source = elders_service.selected_source(conn, row["elder_id"])
    score = None
    if source:
        score = conn.execute(
            "SELECT score, level FROM care_scores WHERE elder_id = %s AND source = %s "
            "ORDER BY computed_at DESC, id DESC LIMIT 1",
            (row["elder_id"], source),
        ).fetchone()
    checkins = conn.execute(
        "SELECT count(*) AS n FROM checkins WHERE case_id = %s AND result IS NULL", (row["id"],)
    ).fetchone()
    reasons = row.get("reasons") if isinstance(row.get("reasons"), list) else []
    return {
        "id": row["id"],
        "elder_id": row["elder_id"],
        "alias": elder["alias"],
        "age": _age(elder.get("birth_year")),
        "dong": elder.get("dong"),
        "status": row["status"],
        "trigger": row["trigger"],
        "reasons": reasons,
        "score": int(score["score"]) if score and score.get("score") is not None else None,
        "level": score["level"] if score else None,
        "opened_at": iso(row["opened_at"]),
        "skipped_guardian": row["escalate_reason"] in ("no_guardian", "no_consent"),
        "escalated_at": iso(row.get("escalated_at")),
        "escalate_reason": row.get("escalate_reason"),
        "closed_at": iso(row.get("closed_at")),
        "outcome": row.get("outcome"),
        "pending_checkins": int(checkins["n"]) if checkins else 0,
    }


@router.get("/cases")
def list_cases(
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    query = (
        "SELECT c.*, e.alias, e.birth_year, e.dong FROM cases c "
        "JOIN elders e ON e.id = c.elder_id WHERE 1=1"
    )
    params: list[Any] = []
    if user["role"] == "worker":
        query += " AND c.assignee_id = %s"
        params.append(user["id"])
    if status:
        query += " AND c.status = %s"
        params.append(status)
    query += " ORDER BY c.opened_at DESC, c.id DESC LIMIT %s"
    params.append(limit)
    rows = conn.execute(query, tuple(params)).fetchall()
    items = []
    for row in rows:
        row = dict(row)
        row["alias_row"] = {"alias": row["alias"], "birth_year": row["birth_year"], "dong": row["dong"]}
        items.append(_case_item(conn, row))
    return {"items": items}


@router.get("/cases/{case_id}")
def get_case(
    case_id: int,
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    row = conn.execute(
        "SELECT c.*, e.alias, e.birth_year, e.dong FROM cases c JOIN elders e ON e.id = c.elder_id WHERE c.id = %s",
        (case_id,),
    ).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "케이스를 찾을 수 없습니다")
    check_elder(conn, user, row["elder_id"], log=False)
    row = dict(row)
    row["alias_row"] = {"alias": row["alias"], "birth_year": row["birth_year"], "dong": row["dong"]}
    item = _case_item(conn, row)
    item["facts"] = row.get("facts") or {}
    item["need_type"] = row.get("need_type")
    try:
        item["score_detail"] = analysis_service.get_score(conn, user, row["elder_id"])
    except Exception:
        item["score_detail"] = None
    item["checkins"] = []
    item["consults"] = []
    item["last_run"] = None
    return item


@router.patch("/cases/{case_id}")
def update_case(
    case_id: int,
    body: dict[str, Any],
    conn=Depends(get_conn),
    user=Depends(require("worker")),
):
    row = conn.execute("SELECT * FROM cases WHERE id = %s FOR UPDATE", (case_id,)).fetchone()
    if row is None:
        raise ApiError("NOT_FOUND", "케이스를 찾을 수 없습니다")
    check_elder(conn, user, row["elder_id"], log=False)
    if body.get("status") == "closed":
        raise ApiError("VALIDATION", "케이스 종결은 상담 모듈에서 처리합니다", {"field": "status"})
    facts = dict(row.get("facts") or {"ltc_grade": "unknown", "lives_alone": "unknown", "low_income": "unknown"})
    if "facts" in body:
        incoming = body.get("facts")
        if not isinstance(incoming, dict):
            raise ApiError("VALIDATION", "facts 값이 올바르지 않습니다", {"field": "facts"})
        allowed = {"ltc_grade", "lives_alone", "low_income", "meal_difficulty", "outing_difficulty", "loneliness"}
        for key, value in incoming.items():
            if key not in allowed or value not in ("yes", "no", "unknown"):
                raise ApiError("VALIDATION", "facts 값이 올바르지 않습니다", {"field": "facts"})
            facts[key] = value
    need_type = row.get("need_type")
    if "need_type" in body:
        need_type = body.get("need_type")
        if need_type is not None and need_type not in ("mobility", "outing", "unstable", "steady"):
            raise ApiError("VALIDATION", "need_type 값이 올바르지 않습니다", {"field": "need_type"})
    conn.execute(
        "UPDATE cases SET facts = %s, need_type = %s WHERE id = %s",
        (Jsonb(facts), need_type, case_id),
    )
    last = conn.execute(
        "SELECT id FROM agent_runs WHERE case_id = %s ORDER BY created_at DESC, id DESC LIMIT 1",
        (case_id,),
    ).fetchone()
    reclassified = None
    if last is not None:
        from app.agent import service as agent_service

        reclassified = agent_service.reclassify(conn, case_id, facts, need_type)
    return {"case_id": case_id, "facts": facts, "need_type": need_type, "last_run": reclassified}
