from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from app.auth import service
from app.core.auth import require
from app.core.db import get_conn

router = APIRouter(tags=["auth"])


class LoginBody(BaseModel):
    model_config = ConfigDict(extra="ignore")

    username: str
    password: str


@router.post("/auth/login")
def login(body: LoginBody, conn=Depends(get_conn)):
    return service.login(conn, body.username, body.password)


@router.get("/me")
def me(conn=Depends(get_conn), user=Depends(require())):
    return service.me(conn, user)
