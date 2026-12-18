from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends

from app.core.auth import require
from app.core.db import get_conn
from app.notifications import service

router = APIRouter(tags=["notifications"])


@router.get("/notifications")
def list_notifications(conn=Depends(get_conn), user=Depends(require())):
    return service.list_notifications(conn, user)


@router.post("/notifications/read")
def read_notifications(body: dict[str, Any] = Body(...), conn=Depends(get_conn), user=Depends(require())):
    return service.mark_read(conn, user, body.get("ids"))
