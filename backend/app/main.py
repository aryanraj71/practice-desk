"""FastAPI application factory.

Run: ``uvicorn app.main:app --host 0.0.0.0 --port 8000`` (behind the Next.js same-origin proxy).
"""
from __future__ import annotations

import logging
import sys

from fastapi import APIRouter, FastAPI

from app.api.errors import install_error_handlers
from app.api.middleware import (
    BodyLimitMiddleware,
    JsonLogFormatter,
    RequestContextMiddleware,
    SecurityHeadersMiddleware,
)
from app.api.routes import auth, chat, documents, firm, health, invitations, search, workspaces
from app.config import get_settings
from app.security.settings import get_security_settings


def configure_logging() -> None:
    root = logging.getLogger()
    if any(isinstance(h.formatter, JsonLogFormatter) for h in root.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    root.handlers = [handler]
    root.setLevel(logging.INFO)
    logging.getLogger("uvicorn.access").disabled = True  # replaced by pd.access (no query strings)


def create_app() -> FastAPI:
    settings = get_settings()
    docs_enabled = not settings.is_production or get_security_settings().enable_api_docs
    configure_logging()

    app = FastAPI(
        title=f"{settings.app_name} API",
        version="1.0.0",
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        swagger_ui_oauth2_redirect_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
    )
    install_error_handlers(app)

    api = APIRouter(prefix="/api")
    for module in (health, auth, invitations, firm, workspaces, documents, chat, search):
        api.include_router(module.router)
    app.include_router(api)

    # Added innermost-first: security headers wrap everything (including 500s produced by the
    # request-context layer), then request id / access log / last-resort errors, then body limits.
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    # Deliberately no CORS middleware: the browser only talks to the same-origin Next.js proxy.
    return app


app = create_app()
