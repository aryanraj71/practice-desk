"""Fixtures and helpers shared by the pipeline / extraction tests.

Import with ``from tests.conftest_pipeline import *`` (pytest only auto-loads ``conftest.py``).
The root ``conftest.py`` configures the database URL, migrations and a temporary storage dir.
"""
from __future__ import annotations

import hashlib
import pathlib
import uuid

import pytest
from sqlalchemy import text

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "demo"

_extraction_cache: dict[str, object] = {}


def fixture_path(rel: str) -> pathlib.Path:
    return FIXTURES / rel


def extract_fixture(rel: str):
    """Extraction output for a demo fixture, cached for the whole session (OCR is slow)."""
    if rel not in _extraction_cache:
        from app.extraction import extract_document

        _extraction_cache[rel] = extract_document(str(uuid.uuid5(uuid.NAMESPACE_URL, rel)),
                                                  fixture_path(rel).read_bytes())
    return _extraction_cache[rel]


@pytest.fixture(scope="session")
def extracted():
    return extract_fixture


# ----------------------------------------------------------------------------- database helpers
def make_firm_workspace(name: str = "Pipeline Test") -> tuple[str, str]:
    from app.db.session import system_tx, tenant_tx

    suffix = uuid.uuid4().hex[:8]
    with system_tx() as conn:
        firm_id = conn.execute(text("INSERT INTO firms (name, slug) VALUES (:n, :s) RETURNING id"),
                               {"n": f"{name} {suffix}", "s": f"pipe-{suffix}"}).scalar_one()
    with tenant_tx(firm_id) as conn:
        ws_id = conn.execute(text(
            "INSERT INTO workspaces (firm_id, name, slug) VALUES (:f, :n, :s) RETURNING id"),
            {"f": firm_id, "n": f"WS {suffix}", "s": f"ws-{suffix}"}).scalar_one()
        conn.execute(text("INSERT INTO workspace_index_state (workspace_id, firm_id) VALUES (:w, :f)"),
                     {"w": ws_id, "f": firm_id})
    return str(firm_id), str(ws_id)


def add_document(firm_id: str, ws_id: str, data: bytes, filename: str, mime: str = "application/pdf") -> str:
    """Mimic the upload endpoint: store bytes, insert the document and enqueue extraction atomically."""
    from app.db.session import tenant_tx
    from app.pipeline.queue import enqueue
    from app.storage import get_storage, original_key

    doc_id = str(uuid.uuid4())
    key = original_key(firm_id, ws_id, doc_id)
    get_storage().put(key, data)
    with tenant_tx(firm_id) as conn:
        conn.execute(text(
            "INSERT INTO documents (id, firm_id, workspace_id, filename, content_sha256, mime_type, size_bytes, "
            "storage_key) VALUES (:id, :f, :w, :fn, :sha, :m, :sz, :k)"),
            {"id": doc_id, "f": firm_id, "w": ws_id, "fn": filename, "sha": hashlib.sha256(data).hexdigest(),
             "m": mime, "sz": len(data), "k": key})
        enqueue(conn, firm_id, ws_id, doc_id, "extract")
    return doc_id


def document(firm_id: str, doc_id: str) -> dict:
    from app.db.session import row, tenant_tx

    with tenant_tx(firm_id) as conn:
        return row(conn.execute(text("SELECT * FROM documents WHERE id = :d"), {"d": doc_id}))


def events(firm_id: str, doc_id: str) -> list[tuple[str, str | None]]:
    from app.db.session import tenant_tx

    with tenant_tx(firm_id) as conn:
        return [(r.event, r.stage) for r in conn.execute(text(
            "SELECT event, stage FROM job_events WHERE document_id = :d ORDER BY id"), {"d": doc_id})]


def jobs(doc_id: str) -> list[dict]:
    from app.db.session import rows, system_tx

    with system_tx() as conn:
        return rows(conn.execute(text(
            "SELECT id, stage, state, attempts, error_kind, last_error FROM jobs WHERE document_id = :d "
            "ORDER BY created_at"), {"d": doc_id}))


def chunk_generations(firm_id: str, doc_id: str) -> dict[int, int]:
    from app.db.session import tenant_tx

    with tenant_tx(firm_id) as conn:
        return {r.index_generation: r.n for r in conn.execute(text(
            "SELECT index_generation, count(*) AS n FROM chunks WHERE document_id = :d GROUP BY 1"),
            {"d": doc_id})}


@pytest.fixture
def clean_queue(monkeypatch):
    """Isolate queue tests: park live jobs left by other tests and make retries fast."""
    from app.config import get_settings
    from app.db.session import system_tx

    with system_tx() as conn:
        conn.execute(text("DELETE FROM jobs WHERE state IN ('queued', 'running')"))
    s = get_settings()
    monkeypatch.setattr(s, "job_backoff_base_seconds", 0.01)
    monkeypatch.setattr(s, "fault_injection", "")
    monkeypatch.setattr(s, "per_firm_max_running", 1)
    yield s
