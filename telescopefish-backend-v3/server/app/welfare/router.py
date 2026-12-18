from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict

from app.core.access import check_elder
from app.core.auth import require
from app.core.db import get_conn
from app.core.errors import ApiError
from app.welfare import service

router = APIRouter(tags=["welfare"])


class RefreshBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source: str


@router.get("/welfare/services")
def list_services(
    region: str | None = None,
    target: str | None = None,
    keyword: str | None = None,
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    items = service.search_services(conn, region_code=region, target=target, keywords=[keyword] if keyword else None, limit=50)
    meta = service.cache_meta(conn, ["central", "local"])
    return {"items": items, "next_cursor": None, **meta}


@router.get("/welfare/services/{service_id}")
def service_detail(
    service_id: str,
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    item = service.get_service(conn, service_id)
    if item is None:
        raise ApiError("NOT_FOUND", "복지서비스를 찾을 수 없습니다")
    return item


@router.get("/places/nearby")
def places_nearby(
    lat: float | None = None,
    lng: float | None = None,
    radius_m: int = Query(default=1500, ge=100, le=10000),
    types: str | None = None,
    elder_id: int | None = None,
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    type_list = [part.strip() for part in types.split(",") if part.strip()] if types else None
    if elder_id is not None:
        elder = check_elder(conn, user, elder_id, log=False)
        if lat is None and lng is None:
            from app.locations import service as location_service

            effective = location_service.effective_coordinates(conn, elder_id)
            if effective is not None:
                lat, lng = effective
            else:
                lat = float(elder["lat"]) if elder["lat"] is not None else None
                lng = float(elder["lng"]) if elder["lng"] is not None else None
    items = service.search_places(conn, lat=lat, lng=lng, radius_m=radius_m, types=type_list)
    sources = type_list if type_list else ["provider", "facility", "meal"]
    meta = service.cache_meta(conn, sources)
    return {"items": items, "next_cursor": None, **meta}


@router.get("/weather/alerts")
def weather_alerts(
    region: str = "11140",
    conn=Depends(get_conn),
    user=Depends(require("worker", "admin")),
):
    items = service.active_alerts(conn, region)
    meta = service.cache_meta(conn, ["weather"])
    return {"items": items, **meta}


@router.post("/admin/cache/refresh")
def refresh_cache(body: RefreshBody, conn=Depends(get_conn), user=Depends(require("admin"))):
    return service.refresh_cache(conn, body.source)
