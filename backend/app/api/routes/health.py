"""Liveness / readiness. Public, cheap, reveals no tenant data."""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.services.ops import worker_heartbeat_age
from app.db.session import system_tx

router = APIRouter(tags=["health"])
log = logging.getLogger("pd.health")


@router.get("/health")
def health() -> Any:
    try:
        with system_tx() as conn:
            age = worker_heartbeat_age(conn)
    except SQLAlchemyError:
        log.warning("health check: database unavailable")
        return JSONResponse({"status": "degraded", "db": "unavailable", "worker": None}, status_code=503)
    return {"status": "ok", "db": "ok", "worker": {"last_heartbeat_age_seconds": age}}
