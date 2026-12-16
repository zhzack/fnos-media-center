"""Request ID propagation, structured HTTP access logs, and unified error envelopes."""

from __future__ import annotations

from contextvars import ContextVar
import json
import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

_request_id_var: ContextVar[str] = ContextVar("spatial_album_request_id", default="")
_http_logger = logging.getLogger("spatial_album.http")


def get_request_id() -> str:
    """Return the active request ID for the current context, or empty string outside requests."""
    return _request_id_var.get()


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        return True


def configure_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure structured logging for `spatial_album.*` once without duplicating handlers."""
    root = logging.getLogger("spatial_album")
    if not any(getattr(h, "_spatial_album_structured", False) for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(name)s] [req=%(request_id)s] %(message)s")
        )
        handler.addFilter(_RequestIdFilter())
        setattr(handler, "_spatial_album_structured", True)
        root.addHandler(handler)
    root.propagate = False
    root.setLevel(level)
    return root


def _resolve_request_id(request: Request) -> str:
    cur = _request_id_var.get()
    if cur:
        return cur
    state_id = getattr(request.state, "request_id", "")
    if state_id:
        return state_id
    hdr = request.headers.get("X-Request-Id", "").strip()
    return hdr or f"req_{uuid.uuid4().hex[:12]}"


def install_observability(app: FastAPI) -> None:
    """Attach X-Request-Id middleware, structured logging, and unified error handlers."""
    configure_logging()

    @app.middleware("http")
    async def request_context_middleware(request: Request, call_next):
        req_id = request.headers.get("X-Request-Id", "").strip() or f"req_{uuid.uuid4().hex[:12]}"
        request.state.request_id = req_id
        token = _request_id_var.set(req_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000.0
            _http_logger.error(
                "http method=%s path=%s status=500 duration_ms=%.1f request_id=%s",
                request.method,
                request.url.path,
                duration_ms,
                req_id,
            )
            raise
        finally:
            _request_id_var.reset(token)

        duration_ms = (time.perf_counter() - started) * 1000.0
        response.headers["X-Request-Id"] = req_id
        path = request.url.path
        status = response.status_code
        if path == "/" or path == "/api/v1/health" or path.startswith("/assets/"):
            level = logging.DEBUG
        elif status >= 500:
            level = logging.ERROR
        elif status >= 400:
            level = logging.WARNING
        else:
            level = logging.INFO
        _http_logger.log(
            level,
            "http method=%s path=%s status=%d duration_ms=%.1f request_id=%s",
            request.method,
            path,
            status,
            duration_ms,
            req_id,
        )
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        req_id = _resolve_request_id(request)
        detail = exc.detail
        message = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False)
        return JSONResponse(
            status_code=exc.status_code,
            headers=exc.headers,
            content={
                "detail": detail,
                "error": {
                    "code": f"http.{exc.status_code}",
                    "message": message,
                    "request_id": req_id,
                },
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        req_id = _resolve_request_id(request)
        errors = exc.errors()
        return JSONResponse(
            status_code=422,
            content={
                "detail": errors,
                "error": {
                    "code": "validation_error",
                    "message": "请求参数校验失败",
                    "details": errors,
                    "request_id": req_id,
                },
            },
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        req_id = _resolve_request_id(request)
        _http_logger.exception("Unhandled error method=%s path=%s request_id=%s", request.method, request.url.path, req_id)
        return JSONResponse(
            status_code=500,
            headers={"X-Request-Id": req_id},
            content={
                "detail": "内部服务错误",
                "error": {
                    "code": "internal_error",
                    "message": "内部服务错误",
                    "request_id": req_id,
                },
            },
        )
