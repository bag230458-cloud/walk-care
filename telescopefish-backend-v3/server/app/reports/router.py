from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from app.core.auth import require
from app.core.db import get_conn
from app.reports import service

router = APIRouter(tags=["reports"])


class ReportBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    kind: str


@router.post("/me/reports", status_code=201)
def post_report(body: ReportBody, conn=Depends(get_conn), user=Depends(require("elder"))):
    return service.create_report(conn, user, body.kind)
