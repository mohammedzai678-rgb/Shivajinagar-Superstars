"""Consistent API error handling conforming to protocol/API_CONTRACT.md.

All errors return ``{"detail": "<message>", "code": "<machine_code>"}`` with
an appropriate HTTP status code.
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


STATUS_TO_DEFAULT_CODE: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


class AppError(Exception):
    """Domain/HTTP error carrying an explicit machine code."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        code: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code or STATUS_TO_DEFAULT_CODE.get(status_code, "error")
        self.headers = headers


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail, "code": exc.code},
            headers=exc.headers,
        )

    @app.exception_handler(HTTPException)
    async def handle_http_exception(_request: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "detail" in exc.detail:
            payload: dict[str, Any] = {
                "detail": str(exc.detail["detail"]),
                "code": str(exc.detail.get("code", STATUS_TO_DEFAULT_CODE.get(exc.status_code, "error"))),
            }
        else:
            payload = {
                "detail": str(exc.detail),
                "code": STATUS_TO_DEFAULT_CODE.get(exc.status_code, "error"),
            }
        return JSONResponse(status_code=exc.status_code, content=payload, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        first = errors[0] if errors else {}
        loc = ".".join(str(p) for p in first.get("loc", []))
        msg = first.get("msg", "Invalid request payload")
        detail = f"{loc}: {msg}" if loc else msg
        return JSONResponse(
            status_code=422,
            content={"detail": detail, "code": "validation_error", "errors": jsonable_encoder(errors)},
        )
