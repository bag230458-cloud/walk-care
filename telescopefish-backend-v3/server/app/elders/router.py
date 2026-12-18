from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.core.auth import require
from app.core.db import get_conn
from app.elders import service

router = APIRouter(tags=["elders"])


@router.get("/elders")
def list_elders(
    region: str | None = None,
    sort: str | None = None,
    cursor: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    return service.list_elders(conn, user, region=region, sort=sort, cursor=cursor, limit=limit)


@router.get("/elders/{id}")
def get_elder(
    id: int,
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    return service.get_elder_detail(conn, user, id)


@router.get("/map/risk")
def map_risk(
    region: str | None = None,
    conn=Depends(get_conn),
    user=Depends(require("worker")),
):
    return service.map_risk(conn, user, region=region)


@router.get("/me/today")
def me_today(conn=Depends(get_conn), user=Depends(require("elder"))):
    return service.me_today(conn, user)


@router.get("/me/elders")
def me_elders(conn=Depends(get_conn), user=Depends(require("guardian"))):
    return service.me_elders(conn, user)
