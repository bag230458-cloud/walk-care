from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header

from app.core.auth import require
from app.core.db import get_conn
from app.ingest import service

router = APIRouter(tags=["ingest"])


@router.post("/ingest/batch")
def ingest_batch(
    body: dict[str, Any],
    x_device_key: str | None = Header(default=None, alias="X-Device-Key"),
    conn=Depends(get_conn),
):
    return service.receive_batch(conn, body, x_device_key)


@router.get("/elders/{id}/live")
def elder_live(
    id: int,
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    return service.live_view(conn, user, id)
