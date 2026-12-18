from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query

from app.core.auth import require
from app.core.db import get_conn
from app.falls import service

router = APIRouter(tags=["falls"])


@router.get("/fall-events")
def list_fall_events(
    active: bool = Query(default=False),
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    return service.list_events(conn, user, active_only=active)


@router.get("/elders/{id}/fall-events")
def elder_fall_events(
    id: int,
    conn=Depends(get_conn),
    user=Depends(require()),
):
    return service.elder_events(conn, user, id)


@router.get("/fall-events/{event_id}")
def get_fall_event(
    event_id: int,
    conn=Depends(get_conn),
    user=Depends(require()),
):
    return service.get_event(conn, user, event_id)


@router.post("/fall-events/{event_id}/elder-response")
def elder_fall_response(
    event_id: int,
    body: dict[str, Any] = Body(...),
    conn=Depends(get_conn),
    user=Depends(require("elder", "admin")),
):
    return service.elder_respond(conn, user, event_id, str(body.get("response") or ""))


@router.post("/fall-events/{event_id}/guardian-response")
def guardian_fall_response(
    event_id: int,
    body: dict[str, Any] = Body(...),
    conn=Depends(get_conn),
    user=Depends(require("guardian", "admin")),
):
    return service.guardian_respond(conn, user, event_id, str(body.get("response") or ""))


@router.post("/fall-events/{event_id}/resolve")
def resolve_fall_event(
    event_id: int,
    body: dict[str, Any] | None = Body(default=None),
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    note = body.get("note") if isinstance(body, dict) else None
    return service.resolve_event(conn, user, event_id, note)


@router.post("/fall-events/{event_id}/rag-candidates")
def fall_rag_candidates(
    event_id: int,
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    return service.request_rag_candidates(conn, user, event_id)
