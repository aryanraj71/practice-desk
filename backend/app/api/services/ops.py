"""Backlog / health signals for one firm and for the whole service."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.db.session import row


def _num(v: Any) -> float | None:
    return round(float(v), 1) if v is not None else None


def firm_ops(conn: Connection, firm_id: uuid.UUID) -> dict[str, Any]:
    # ``jobs`` is not under RLS (the worker claims across firms): filter by firm explicitly.
    jobs = row(conn.execute(
        text(
            """
            SELECT count(*) FILTER (WHERE state = 'queued')  AS queued,
                   count(*) FILTER (WHERE state = 'running') AS running,
                   count(*) FILTER (WHERE state = 'failed')  AS failed,
                   count(*) FILTER (WHERE state = 'dead')    AS dead,
                   extract(epoch FROM now() - min(created_at) FILTER (WHERE state = 'queued'))
                       AS oldest_queued_age_seconds
            FROM jobs WHERE firm_id = :f
            """
        ),
        {"f": firm_id},
    )) or {}
    docs = row(conn.execute(
        text(
            """
            SELECT count(*) FILTER (WHERE status = 'ready') AS documents_ready,
                   count(*) FILTER (WHERE status = 'failed') AS documents_failed,
                   avg(extract(epoch FROM ready_at - created_at))
                       FILTER (WHERE ready_at > now() - interval '24 hours') AS avg_processing_seconds_24h
            FROM documents
            """
        )
    )) or {}
    return {
        "queued": jobs.get("queued", 0),
        "running": jobs.get("running", 0),
        "failed": jobs.get("failed", 0),
        "dead": jobs.get("dead", 0),
        "oldest_queued_age_seconds": _num(jobs.get("oldest_queued_age_seconds")),
        "avg_processing_seconds_24h": _num(docs.get("avg_processing_seconds_24h")),
        "documents_ready": docs.get("documents_ready", 0),
        "documents_failed": docs.get("documents_failed", 0),
    }


def worker_heartbeat_age(conn: Connection) -> float | None:
    """Age of the newest worker heartbeat, or None if the worker never ran / table absent."""
    exists = conn.execute(text("SELECT to_regclass('worker_heartbeats') IS NOT NULL")).scalar_one()
    if not exists:
        return None
    age = conn.execute(
        text("SELECT extract(epoch FROM now() - max(last_beat_at)) FROM worker_heartbeats")
    ).scalar_one_or_none()
    return round(float(age), 1) if age is not None else None
