"""Background worker: ``python -m app.worker``.

Runs ``worker_concurrency`` threads that claim jobs from the Postgres queue, heartbeat while a
stage runs, and record success/failure. SIGTERM/SIGINT trigger a graceful stop: no new jobs are
claimed and in-flight jobs finish (a hard kill is also safe - leases expire and the jobs are
re-queued by ``recover_expired``). Logs are structured JSON and never contain document text.
"""
from __future__ import annotations

import json
import logging
import os
import signal
import socket
import sys
import threading
import time
import uuid

from sqlalchemy import text

from app.config import get_settings
from app.db.session import system_tx
from app.pipeline import queue
from app.pipeline.errors import JobError, TransientError
from app.pipeline.stages import STAGES

log = logging.getLogger("pd.worker")


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"), "level": record.levelname,
                   "logger": record.name, "msg": record.getMessage()}
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(payload)


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


class _Heartbeat:
    """Extends the job lease in the background while a stage runs."""

    def __init__(self, job: queue.Job, worker_id: str, interval: float):
        self.job, self.worker_id, self.interval = job, worker_id, interval
        self._stop = threading.Event()
        self.lost = False
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"hb-{job.id}")

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                if not queue.heartbeat(self.job, self.worker_id):
                    self.lost = True
                    return
            except Exception:  # noqa: BLE001 - a transient DB error must not kill the job; next beat retries
                log.warning("heartbeat failed for job %s", self.job.id)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=5)


def execute(job: queue.Job, worker_id: str) -> str:
    """Run one claimed job to completion. Returns the resulting job state."""
    started = time.monotonic()
    interval = max(1.0, get_settings().job_lease_seconds / 4)
    try:
        with _Heartbeat(job, worker_id, interval):
            STAGES[job.stage](job)
    except JobError as exc:
        state = queue.fail(job, worker_id, exc)
        log.warning("job=%s stage=%s attempt=%d error=%s -> %s", job.id, job.stage, job.attempts, exc.code, state)
        return state
    except Exception as exc:  # unexpected bug or infrastructure error: retry, never leak details
        log.exception("job=%s stage=%s attempt=%d unexpected %s", job.id, job.stage, job.attempts,
                      type(exc).__name__)
        return queue.fail(job, worker_id, TransientError("internal_error",
                                                         f"Unexpected processing error ({type(exc).__name__})."))
    queue.complete(job, worker_id)
    log.info("job=%s stage=%s attempt=%d succeeded in %.1fs", job.id, job.stage, job.attempts,
             time.monotonic() - started)
    return "succeeded"


def run_once(worker_id: str = "test-worker") -> tuple[queue.Job, str] | None:
    """Recover stale leases, claim one job and run it (synchronous; used by tests and scripts)."""
    queue.recover_expired()
    job = queue.claim(worker_id)
    if job is None:
        return None
    return job, execute(job, worker_id)


def drain(worker_id: str = "test-worker", max_jobs: int = 100, wait_backoff: bool = True) -> list[tuple]:
    """Run jobs until the queue is empty (optionally waiting out retry backoff)."""
    done = []
    for _ in range(max_jobs):
        res = run_once(worker_id)
        if res is None:
            with system_tx() as conn:
                pending = conn.execute(text(
                    "SELECT min(run_after) FROM jobs WHERE state = 'queued'")).scalar()
            if pending is None or not wait_backoff:
                break
            time.sleep(0.2)
            continue
        done.append((res[0].stage, res[1]))
    return done


class Worker:
    def __init__(self, concurrency: int | None = None):
        s = get_settings()
        self.concurrency = concurrency or s.worker_concurrency
        self.poll = s.worker_poll_seconds
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.stopping = threading.Event()
        self.jobs_done = 0
        self._lock = threading.Lock()

    def _beat(self, stopped: bool = False) -> None:
        with system_tx() as conn:
            conn.execute(text(
                "INSERT INTO worker_heartbeats (worker_id, hostname, pid, jobs_done) VALUES (:w, :h, :p, :n) "
                "ON CONFLICT (worker_id) DO UPDATE SET last_beat_at = now(), jobs_done = EXCLUDED.jobs_done, "
                "stopped_at = CASE WHEN :stopped THEN now() ELSE NULL END"),
                {"w": self.worker_id, "h": socket.gethostname(), "p": os.getpid(), "n": self.jobs_done,
                 "stopped": stopped})

    def _loop(self, slot: int) -> None:
        tid = f"{self.worker_id}/{slot}"
        while not self.stopping.is_set():
            try:
                job = queue.claim(tid)
            except Exception:
                log.exception("claim failed")
                self.stopping.wait(self.poll * 5)
                continue
            if job is None:
                self.stopping.wait(self.poll)
                continue
            execute(job, tid)
            with self._lock:
                self.jobs_done += 1

    def _housekeeping(self) -> None:
        while not self.stopping.wait(5):
            try:
                self._beat()
                queue.recover_expired()
            except Exception:
                log.exception("housekeeping failed")

    def run(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self.stop())
        signal.signal(signal.SIGINT, lambda *_: self.stop())
        self._beat()
        queue.recover_expired()
        log.info("worker %s starting with %d slot(s)", self.worker_id, self.concurrency)
        threads = [threading.Thread(target=self._loop, args=(i,), name=f"slot-{i}") for i in range(self.concurrency)]
        threads.append(threading.Thread(target=self._housekeeping, name="housekeeping", daemon=True))
        for t in threads:
            t.start()
        for t in threads[:-1]:
            t.join()
        self._beat(stopped=True)
        log.info("worker %s stopped after %d job(s)", self.worker_id, self.jobs_done)

    def stop(self) -> None:
        if not self.stopping.is_set():
            log.info("shutdown requested; finishing in-flight jobs")
            self.stopping.set()


def main() -> None:
    configure_logging()
    Worker().run()


if __name__ == "__main__":
    main()
