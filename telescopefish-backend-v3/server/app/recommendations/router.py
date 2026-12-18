from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from app.core.auth import require
from app.core.db import get_conn
from app.recommendations import service

router = APIRouter(tags=["recommendations"])


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action: str
    reason: str
    guardian_message: str | None = None


class AdvanceBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str
    note: str | None = None


@router.get("/cases/{case_id}/recommendations")
def case_recommendations(case_id: int, conn=Depends(get_conn), user=Depends(require("worker"))):
    return service.list_case_recommendations(conn, user, case_id)


@router.get("/recommendations/{item_id}")
def recommendation_detail(item_id: int, conn=Depends(get_conn), user=Depends(require("worker"))):
    return service.get_recommendation_item(conn, user, item_id)


@router.post("/recommendations/{item_id}/review")
def review_recommendation(item_id: int, body: ReviewBody, conn=Depends(get_conn), user=Depends(require("worker"))):
    return service.review_item(conn, user, item_id, body.action, body.reason, body.guardian_message)


@router.get("/service-requests/{request_id}")
def service_request_detail(request_id: int, conn=Depends(get_conn), user=Depends(require("worker"))):
    return service.get_service_request(conn, user, request_id)


@router.patch("/service-requests/{request_id}")
def advance_service_request(request_id: int, body: AdvanceBody, conn=Depends(get_conn), user=Depends(require("worker"))):
    return service.advance_service_request(conn, user, request_id, body.status, body.note)


@router.get("/me/recommendations")
def my_recommendations(conn=Depends(get_conn), user=Depends(require("guardian"))):
    return service.list_me_recommendations(conn, user)


@router.get("/me/recommendations/{item_id}")
def my_recommendation_detail(item_id: int, conn=Depends(get_conn), user=Depends(require("guardian"))):
    return service.get_me_recommendation(conn, user, item_id)


@router.post("/me/recommendations/{item_id}/request")
def request_my_recommendation(item_id: int, conn=Depends(get_conn), user=Depends(require("guardian"))):
    return service.request_service_help(conn, user, item_id)
