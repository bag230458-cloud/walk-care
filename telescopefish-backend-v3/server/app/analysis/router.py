from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Body, Depends, Query

from app.analysis import service
from app.core.auth import require
from app.core.db import get_conn

router = APIRouter(tags=["analysis"])


@router.get("/elders/{id}/metrics/daily")
def elder_daily_metrics(
    id: int,
    from_date: date | None = Query(default=None, alias="from"),
    to_date: date | None = Query(default=None, alias="to"),
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    return service.get_daily_metrics(conn, user, id, from_date, to_date)


@router.get("/elders/{id}/metrics/hourly")
def elder_hourly_metrics(
    id: int,
    target_date: date | None = Query(default=None, alias="date"),
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    return service.get_hourly_metrics(conn, user, id, target_date)


@router.get("/elders/{id}/score")
def elder_score(
    id: int,
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    return service.get_score(conn, user, id)


@router.get("/elders/{id}/gait-profile")
def elder_gait_profile(
    id: int,
    window_s: int = Query(default=30, ge=1),
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    return service.get_profile(conn, user, id, window_s)


@router.put("/elders/{id}/gait-profile")
def put_elder_gait_profile(
    id: int,
    body: dict[str, Any] = Body(...),
    conn=Depends(get_conn),
    user=Depends(require("admin")),
):
    return service.save_profile(conn, user, id, body)
