from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from app.core.auth import require
from app.core.db import get_conn
from app.locations import service

router = APIRouter(tags=["locations"])


class LocationConsentBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    granted: bool


class LocationBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    lat: float
    lng: float
    accuracy_m: int | None = None
    captured_at: datetime | None = None


@router.put("/elders/{id}/location-consent")
def set_location_consent(
    id: int, body: LocationConsentBody, conn=Depends(get_conn), user=Depends(require("elder", "admin"))
):
    return service.set_location_consent(conn, user, id, body.granted)


@router.post("/elders/{id}/location")
def record_location(id: int, body: LocationBody, conn=Depends(get_conn), user=Depends(require("elder", "admin"))):
    return service.record_location(
        conn, user, id, lat=body.lat, lng=body.lng, accuracy_m=body.accuracy_m, captured_at=body.captured_at
    )


@router.get("/elders/{id}/location")
def location_metadata(id: int, conn=Depends(get_conn), user=Depends(require("elder", "admin"))):
    return service.location_metadata(conn, user, id)


@router.delete("/elders/{id}/location")
def delete_location(id: int, conn=Depends(get_conn), user=Depends(require("elder", "admin"))):
    return service.delete_locations(conn, user, id)
