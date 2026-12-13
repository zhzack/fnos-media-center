"""LAN-scoped CORS and cross-origin write protection for spatial_album.

Replaces the wide-open ``allow_origins=["*"]`` setup with:
1. Default allowlist covering loopback, RFC1918 private LANs, CGNAT/Tailscale
   (``100.64.0.0/10``), ``*.local`` mDNS hosts, and ``grey``;
2. Optional comma-separated extra origins via ``SPATIAL_ALBUM_CORS_ORIGINS``;
3. Cross-origin guard blocking mutating ``/api/*`` requests whose ``Origin``
   header points to an untrusted public website (e.g. drive-by CSRF/CORS);
4. Optional bearer/header API token via ``SPATIAL_ALBUM_API_TOKEN`` when the
   service is exposed beyond a trusted LAN (e.g. over FRP/reverse proxy).
"""

from __future__ import annotations

import hmac
import os
import re
from typing import Any

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

LAN_ORIGIN_REGEX = (
    r"^https?://("
    r"localhost|127\.0\.0\.1|\[::1\]|testserver|grey|"
    r"[A-Za-z0-9-]+\.local|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|"
    r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"
    r")(?::\d+)?$"
)
_LAN_ORIGIN_RE = re.compile(LAN_ORIGIN_REGEX, re.IGNORECASE)
_MUTATING_METHODS = frozenset({"POST", "PUT", "DELETE", "PATCH"})


def extra_allowed_origins() -> list[str]:
    raw = os.environ.get("SPATIAL_ALBUM_CORS_ORIGINS", "")
    return [item.strip().rstrip("/") for item in raw.split(",") if item.strip()]


def is_origin_allowed(origin: str) -> bool:
    clean = str(origin or "").strip().rstrip("/")
    if not clean:
        return True
    extras = extra_allowed_origins()
    if "*" in extras or clean in extras:
        return True
    return bool(_LAN_ORIGIN_RE.match(clean))


def _token_matches(request: Request, expected: str) -> bool:
    header_tok = (request.headers.get("x-api-token") or "").strip()
    if header_tok and hmac.compare_digest(header_tok, expected):
        return True
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        bearer = auth[7:].strip()
        if bearer and hmac.compare_digest(bearer, expected):
            return True
    return False


def install_security(app: FastAPI) -> None:
    """Attach LAN-scoped CORS middleware and cross-origin write guard."""
    extras = extra_allowed_origins()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=extras,
        allow_origin_regex=LAN_ORIGIN_REGEX,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def security_guard(request: Request, call_next: Any):
        if request.method in _MUTATING_METHODS and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin") or ""
            if origin and not is_origin_allowed(origin):
                return JSONResponse(
                    status_code=403,
                    content={
                        "detail": f"已拦截非信任来源的跨站写请求：{origin}",
                        "error": {"code": "forbidden_origin", "message": "Untrusted Origin for mutating API request"},
                    },
                )
            required_token = (os.environ.get("SPATIAL_ALBUM_API_TOKEN") or "").strip()
            if required_token and not _token_matches(request, required_token):
                return JSONResponse(
                    status_code=401,
                    content={
                        "detail": "缺少或无效的 API 访问令牌",
                        "error": {"code": "unauthorized", "message": "Invalid or missing API token"},
                    },
                )
        return await call_next(request)
