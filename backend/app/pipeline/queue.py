"""Postgres-backed job queue.

* One live job per (document, stage) is guaranteed by a partial unique index, so ``enqueue``
  is idempotent and retries reuse the same row (attempt counter on the row).
* ``claim`` uses ``FOR UPDATE SKIP LOCKED`` and enforces ``per_firm_max_running``: a firm that
  already has its quota of running jobs is skipped, and among eligible firms the one with the
  fewest running jobs goes first (then the oldest job). Claims are serialised with a
  transaction-scoped advisory lock - they take milliseconds - so the per-firm count read
  inside the claim cannot race with another worker's claim.
* Running jobs heartbeat; a job whose heartbeat is older than the lease is re-queued (or
  declared dead if out of attempts) by ``recover_expired``.
* ``jobs`` is a global table (the worker claims across firms) and is accessed with
  ``system_tx``; every document / event write goes through ``tenant_tx(firm_id)`` (RLS).
"""
from __future__ import annotations

import logging
import random
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import get_settings
from app.db.session import row, rows, system_tx, tenant_tx
from app.pipeline.errors import JobError, NotRetryable

log = logging.getLogger("pd.pipeline.queue")

_CLAIM_LOCK_KEY = 72_310_551
STAGE_TO_DOC_STAGE = {"extract": "extraction", "index": "indexing"}
DOC_STAGE_TO_STAGE = {v: k for k, v in STAGE_TO_DOC_STAGE.items()}


@dataclass(frozen=True)
class Job:
    id: uuid.UUID
    firm_id: uuid.UUID
    workspace_id: uuid.UUID
    document_id: uuid.UUID
    stage: str
    attempts: int
    max_attempts: int


def _event(conn: Connection, firm_id, workspace_id, document_id, job_id, stage: str | None,
           event: str, message: str | None = None, attempt: int | None = None) -> None:
    conn.execute(text(
        "INSERT INTO job_events (firm_id, workspace_id, document_id, job_id, stage, event, message, attempt) "
        "VALUES (:f, :w, :d, :j, :s, :e, :m, :a)"),
        {"f": str(firm_id), "w": str(workspace_id), "d": str(document_id),
         "j": str(job_id) if job_id else None, "s": stage, "e": event, "m": message, "a": attempt})


# ----------------------------------------------------------------------------- producer side
def enqueue(conn: Connection, firm_id, workspace_id, document_id, stage: str) -> uuid.UUID:
    """Queue ``stage`` for a document; returns the existing live job id if there is one.

    ``conn`` must be a ``tenant_tx(firm_id)`` connection so the insert commits atomically
    with the caller's document write (and the ``queued`` event passes RLS).
    """
    if stage not in STAGE_TO_DOC_STAGE:
        raise ValueError(f"unknown stage {stage!r}")
    params = {"f": str(firm_id), "w": str(workspace_id), "d": str(document_id), "s": stage,
              "m": get_settings().job_max_attempts}
    created = row(conn.execute(text(
        "INSERT INTO jobs (firm_id, workspace_id, document_id, stage, max_attempts) "
        "VALUES (:f, :w, :d, :s, :m) "
        "ON CONFLICT (document_id, stage) WHERE state IN ('queued','running') DO NOTHING "
        "RETURNING id"), params))
    if created:
        _event(conn, firm_id, workspace_id, document_id, created["id"], stage, "queued")
        return created["id"]
    existing = row(conn.execute(text(
        "SELECT id FROM jobs WHERE document_id = :d AND stage = :s AND state IN ('queued','running')"),
        params))
    if existing is None:  # pragma: no cover - only if the live job finished between the two statements
        return enqueue(conn, firm_id, workspace_id, document_id, stage)
    return existing["id"]


def retry_failed(conn: Connection, firm_id, workspace_id, document_id) -> uuid.UUID:
    """Re-queue only the stage that failed. Raises ``NotRetryable`` unless status is failed."""
    doc = row(conn.execute(text(
        "SELECT status, failed_stage FROM documents "
        "WHERE id = :d AND workspace_id = :w FOR UPDATE"), {"d": str(document_id), "w": str(workspace_id)}))
    if doc is None or doc["status"] != "failed":
        raise NotRetryable("document is not in a failed state")
    stage = DOC_STAGE_TO_STAGE.get(doc["failed_stage"] or "extraction", "extract")
    if stage == "index":
        has_extraction = conn.execute(text(
            "SELECT 1 FROM extraction_results WHERE document_id = :d"), {"d": str(document_id)}).first()
        if not has_extraction:
            stage = "extract"
    conn.execute(text(
        "UPDATE documents SET status = 'queued', stage = :st, failed_stage = NULL, error_code = NULL, "
        "error_message = NULL, updated_at = now() WHERE id = :d"),
        {"st": STAGE_TO_DOC_STAGE[stage], "d": str(document_id)})
    _event(conn, firm_id, workspace_id, document_id, None, stage, "retry_requested")
    return enqueue(conn, firm_id, workspace_id, document_id, stage)


# ----------------------------------------------------------------------------- worker side
def claim(worker_id: str) -> Job | None:
    s = get_settings()
    with system_tx() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CLAIM_LOCK_KEY})
        picked = row(conn.execute(text(
            "WITH running AS ("
            "  SELECT firm_id, count(*) AS n FROM jobs WHERE state = 'running' GROUP BY firm_id) "
            "SELECT j.id FROM jobs j LEFT JOIN running r ON r.firm_id = j.firm_id "
            "WHERE j.state = 'queued' AND j.run_after <= now() AND coalesce(r.n, 0) < :cap "
            "ORDER BY coalesce(r.n, 0), j.run_after, j.created_at "
            "LIMIT 1 FOR UPDATE OF j SKIP LOCKED"), {"cap": s.per_firm_max_running}))
        if picked is None:
            return None
        j = row(conn.execute(text(
            "UPDATE jobs SET state = 'running', attempts = attempts + 1, locked_by = :w, locked_at = now(), "
            "heartbeat_at = now(), updated_at = now() WHERE id = :id "
            "RETURNING id, firm_id, workspace_id, document_id, stage, attempts, max_attempts"),
            {"w": worker_id, "id": picked["id"]}))
    job = Job(**j)
    with tenant_tx(job.firm_id) as conn:
        conn.execute(text(
            "UPDATE documents SET status = 'processing', stage = :st, failed_stage = NULL, "
            "error_code = NULL, error_message = NULL, updated_at = now() WHERE id = :d"),
            {"st": STAGE_TO_DOC_STAGE[job.stage], "d": str(job.document_id)})
        _event(conn, job.firm_id, job.workspace_id, job.document_id, job.id, job.stage, "started",
               attempt=job.attempts)
    return job


def heartbeat(job: Job, worker_id: str) -> bool:
    """Extend the lease. False means the lease was lost (job recovered elsewhere)."""
    with system_tx() as conn:
        res = conn.execute(text(
            "UPDATE jobs SET heartbeat_at = now() WHERE id = :id AND locked_by = :w AND state = 'running'"),
            {"id": str(job.id), "w": worker_id})
        return res.rowcount == 1


def complete(job: Job, worker_id: str) -> bool:
    with system_tx() as conn:
        res = conn.execute(text(
            "UPDATE jobs SET state = 'succeeded', finished_at = now(), updated_at = now(), last_error = NULL "
            "WHERE id = :id AND locked_by = :w AND state = 'running'"), {"id": str(job.id), "w": worker_id})
    if res.rowcount != 1:
        log.warning("job %s completed after losing its lease; result kept (stages are idempotent)", job.id)
        return False
    with tenant_tx(job.firm_id) as conn:
        _event(conn, job.firm_id, job.workspace_id, job.document_id, job.id, job.stage, "succeeded",
               attempt=job.attempts)
    return True


def backoff_seconds(attempts: int) -> float:
    base = get_settings().job_backoff_base_seconds
    return base * (2 ** max(0, attempts - 1)) * (1 + random.uniform(0, 0.25))  # noqa: S311 - jitter, not security


def fail(job: Job, worker_id: str, error: JobError) -> str:
    """Record a failed attempt. Returns the job's new state: queued | failed | dead."""
    message = error.message[:500]
    if error.permanent:
        new_state = "failed"
    elif job.attempts >= job.max_attempts:
        new_state = "dead"
    else:
        new_state = "queued"
    with system_tx() as conn:
        if new_state == "queued":
            res = conn.execute(text(
                "UPDATE jobs SET state = 'queued', locked_by = NULL, locked_at = NULL, heartbeat_at = NULL, "
                "run_after = now() + make_interval(secs => :delay), last_error = :e, error_kind = 'transient', "
                "updated_at = now() WHERE id = :id AND locked_by = :w AND state = 'running'"),
                {"delay": backoff_seconds(job.attempts), "e": f"{error.code}: {message}",
                 "id": str(job.id), "w": worker_id})
        else:
            res = conn.execute(text(
                "UPDATE jobs SET state = :st, finished_at = now(), last_error = :e, error_kind = :k, "
                "updated_at = now() WHERE id = :id AND locked_by = :w AND state = 'running'"),
                {"st": new_state, "e": f"{error.code}: {message}",
                 "k": "permanent" if error.permanent else "transient", "id": str(job.id), "w": worker_id})
    if res.rowcount != 1:
        return "lost"
    with tenant_tx(job.firm_id) as conn:
        if new_state == "queued":
            conn.execute(text("UPDATE documents SET status = 'queued', updated_at = now() WHERE id = :d"),
                         {"d": str(job.document_id)})
            _event(conn, job.firm_id, job.workspace_id, job.document_id, job.id, job.stage, "retry_scheduled",
                   f"{error.code}: {message}", job.attempts)
        else:
            _mark_document_failed(conn, job, error.code, message)
            _event(conn, job.firm_id, job.workspace_id, job.document_id, job.id, job.stage, new_state,
                   f"{error.code}: {message}", job.attempts)
    return new_state


def _mark_document_failed(conn: Connection, job: Job, code: str, message: str) -> None:
    conn.execute(text(
        "UPDATE documents SET status = 'failed', stage = NULL, failed_stage = :fs, error_code = :c, "
        "error_message = :m, updated_at = now() WHERE id = :d"),
        {"fs": STAGE_TO_DOC_STAGE[job.stage], "c": code, "m": message, "d": str(job.document_id)})


def recover_expired(lease_seconds: int | None = None) -> int:
    """Re-queue running jobs whose worker stopped heartbeating (crash, kill -9, network loss)."""
    lease = lease_seconds if lease_seconds is not None else get_settings().job_lease_seconds
    with system_tx() as conn:
        stale = rows(conn.execute(text(
            "UPDATE jobs SET state = CASE WHEN attempts >= max_attempts THEN 'dead' ELSE 'queued' END, "
            "locked_by = NULL, locked_at = NULL, heartbeat_at = NULL, run_after = now(), "
            "finished_at = CASE WHEN attempts >= max_attempts THEN now() ELSE NULL END, "
            "last_error = 'lease_expired: worker stopped heartbeating', error_kind = 'transient', "
            "updated_at = now() "
            "WHERE id IN (SELECT id FROM jobs WHERE state = 'running' "
            "             AND heartbeat_at < now() - make_interval(secs => :lease) FOR UPDATE SKIP LOCKED) "
            "RETURNING id, firm_id, workspace_id, document_id, stage, attempts, max_attempts, state"),
            {"lease": lease}))
    for j in rows_to_jobs(stale):
        job, state = j
        with tenant_tx(job.firm_id) as conn:
            if state == "dead":
                _mark_document_failed(conn, job, "lease_expired", "Processing stopped repeatedly; gave up.")
                _event(conn, job.firm_id, job.workspace_id, job.document_id, job.id, job.stage, "dead",
                       "lease expired", job.attempts)
            else:
                conn.execute(text("UPDATE documents SET status = 'queued', updated_at = now() WHERE id = :d"),
                             {"d": str(job.document_id)})
                _event(conn, job.firm_id, job.workspace_id, job.document_id, job.id, job.stage,
                       "retry_scheduled", "lease expired; job re-queued", job.attempts)
    if stale:
        log.warning("recovered %d job(s) with expired leases", len(stale))
    return len(stale)


def rows_to_jobs(items: list[dict]) -> list[tuple[Job, str]]:
    out = []
    for r in items:
        state = r.pop("state")
        out.append((Job(**r), state))
    return out
