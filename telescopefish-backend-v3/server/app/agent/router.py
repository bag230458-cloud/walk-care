from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from app.agent import service
from app.core.auth import require
from app.core.db import get_conn

router = APIRouter(tags=["agent"])


class AskBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    case_id: int
    question: str | None = None


@router.post("/agent/ask")
def agent_ask(body: AskBody, conn=Depends(get_conn), user=Depends(require("worker"))):
    return service.agent_ask(conn, user, body.case_id, body.question)
