"""Pure-ASGI middleware: request ids + access log, security headers, body size limits.

Written as raw ASGI (not ``BaseHTTPMiddleware``) so streaming bodies are never buffered.
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import error_body
from app.config import get_settings
from app.security.settings import get_security_settings

access_log = logging.getLogger("pd.access")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_UPLOAD_PATH_RE = re.compile(r"^/api/workspaces/[^/]+/documents/?$")
_DOCS_PATHS = ("/api/docs", "/api/redoc", "/api/openapi.json")

API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
DOCS_CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
            "img-src 'self' data: https://fastapi.tiangolo.com; "
            "connect-src 'self'; frame-ancestors 'none'")


class RequestContextMiddleware:
    """Assigns ``X-Request-ID``, writes one structured access-log line per request and turns any
    unhandled exception into a generic 500 ``internal_error`` (no stack trace to the client).

    Logged: method, route path, status, duration, user id. Never bodies, query strings or headers.
    """

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        incoming = dict(scope.get("headers") or []).get(b"x-request-id", b"").decode("latin-1")
        request_id = incoming if _REQUEST_ID_RE.match(incoming) else uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.perf_counter()
        status = 500
        started_response = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status, started_response
            if message["type"] == "http.response.start":
                status, started_response = message["status"], True
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            access_log.exception("unhandled error", extra={"request_id": request_id})
            if started_response:
                raise
            body = error_body("internal_error", "Something went wrong. Please try again.",
                              {"request_id": request_id})
            await _send_json(send_wrapper, 500, body)
        finally:
            state: dict[str, Any] = scope.get("state", {})
            route = scope.get("route")
            access_log.info("request", extra={
                "request_id": request_id,
                "method": scope.get("method"),
                "path": getattr(route, "path", None) or scope.get("path"),
                "status": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "user_id": state.get("user_id"),
            })


class SecurityHeadersMiddleware:
    """Defence-in-depth headers on every response; handlers may set a stricter CSP themselves
    (e.g. ``sandbox`` on original-file downloads), which is never overwritten."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        production = get_settings().is_production

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                if "content-security-policy" not in h:
                    h["Content-Security-Policy"] = DOCS_CSP if path.startswith(_DOCS_PATHS) else API_CSP
                h["X-Content-Type-Options"] = "nosniff"
                h["X-Frame-Options"] = "DENY"
                h["Referrer-Policy"] = "no-referrer"
                h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
                h["Cross-Origin-Opener-Policy"] = "same-origin"
                h["Cross-Origin-Resource-Policy"] = "same-origin"
                if "cache-control" not in h:
                    h["Cache-Control"] = "no-store"
                if production:
                    h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
            await send(message)

        await self.app(scope, receive, send_wrapper)


class BodyLimitMiddleware:
    """Rejects oversized request bodies with 413 - from Content-Length up front, and by counting
    streamed bytes for chunked requests. Upload requests get room for one full batch."""

    def __init__(self, app: ASGIApp):
        self.app = app

    @staticmethod
    def limit_for(scope: Scope) -> int:
        if scope.get("method") == "POST" and _UPLOAD_PATH_RE.match(scope.get("path", "")):
            s = get_settings()
            return s.max_upload_bytes * s.max_files_per_batch + 1024 * 1024  # + multipart overhead
        return get_security_settings().max_json_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") in ("GET", "HEAD", "OPTIONS"):
            await self.app(scope, receive, send)
            return
        limit = self.limit_for(scope)
        declared = dict(scope.get("headers") or []).get(b"content-length")
        if declared is not None:
            try:
                too_big = int(declared) > limit
            except ValueError:
                too_big = True
            if too_big:
                await _send_413(send)
                return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # HTTPException passes through FastAPI's body parsing untouched → 413 handler.
                    raise HTTPException(status_code=413)
            return message

        await self.app(scope, limited_receive, send)


async def _send_json(send: Send, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


async def _send_413(send: Send) -> None:
    await _send_json(send, 413, error_body("payload_too_large", "The request body is too large."))


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line. Only whitelisted ``extra`` keys are emitted."""

    EXTRA_KEYS = ("request_id", "method", "path", "status", "duration_ms", "user_id", "batch_id", "files",
                  "accepted")

    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for key in self.EXTRA_KEYS:
            if hasattr(record, key):
                out[key] = getattr(record, key)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)  # server-side logs only
        return json.dumps(out, default=str)
