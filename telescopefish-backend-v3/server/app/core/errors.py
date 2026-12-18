from __future__ import annotations

import logging
from typing import Any

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

ERROR_STATUS = {
    "VALIDATION": 400,
    "UNAUTHORIZED": 401,
    "FORBIDDEN": 403,
    "NOT_FOUND": 404,
    "CONFLICT": 409,
    "UPSTREAM": 503,
}

HTTP_STATUS_CODES = {
    400: "VALIDATION",
    401: "UNAUTHORIZED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    503: "UPSTREAM",
}


class ApiError(Exception):
    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail or {}
        self.status_code = ERROR_STATUS.get(code, 500)


def error_response(status_code: int, code: str, message: str, detail: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "detail": detail or {}}},
    )


async def api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return error_response(exc.status_code, exc.code, exc.message, exc.detail)


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    field: str | None = None
    for err in exc.errors():
        loc = err.get("loc") or ()
        if loc and isinstance(loc[-1], str):
            field = loc[-1]
            break
    detail = {"field": field} if field else {}
    return error_response(400, "VALIDATION", "입력값이 올바르지 않습니다", detail)


async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    status = exc.status_code
    if status in (404, 405):
        return error_response(404, "NOT_FOUND", "없는 경로입니다")
    code = HTTP_STATUS_CODES.get(status, "UPSTREAM" if status >= 500 else "VALIDATION")
    message = exc.detail if isinstance(exc.detail, str) and exc.detail else "요청을 처리할 수 없습니다"
    return error_response(status, code, message)


async def operational_error_handler(request: Request, exc: psycopg.OperationalError) -> JSONResponse:
    logger.exception("database connection error")
    return error_response(503, "UPSTREAM", "데이터베이스에 연결할 수 없습니다")


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled server error")
    return error_response(500, "INTERNAL", "서버 오류가 발생했습니다")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(psycopg.OperationalError, operational_error_handler)
    app.add_exception_handler(Exception, unhandled_exception_handler)
