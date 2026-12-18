"""Queue, worker and stage behaviour against a real Postgres (RLS enforced)."""
# ruff: noqa: F811  (pytest fixtures imported from tests.conftest_pipeline are re-bound as test params)
from __future__ import annotations

from sqlalchemy import text

from tests.conftest_pipeline import (  # noqa: F401
    FIXTURES,
    add_document,
    chunk_generations,
    clean_queue,
    document,
    events,
    jobs,
    make_firm_workspace,
)

TEXT_INVOICE = (FIXTURES / "04_OCR_And_Recovery" / "01_text_invoice.pdf").read_bytes()
CORRUPT = (FIXTURES / "04_OCR_And_Recovery" / "corrupted_invoice_expected_failure.pdf").read_bytes()


def _variant(data: bytes, tag: str) -> bytes:
    """Distinct bytes (new sha256) that still parse: PDF readers ignore trailing comments."""
    return data + f"\n%{tag}\n".encode()


def test_happy_path_state_transitions(clean_queue):
    from app.db.session import tenant_tx
    from app.worker import drain

    firm, ws = make_firm_workspace()
    doc_id = add_document(firm, ws, TEXT_INVOICE, "01_text_invoice.pdf")
    assert document(firm, doc_id)["status"] == "queued"

    ran = drain()
    assert ran == [("extract", "succeeded"), ("index", "succeeded")]
    doc = document(firm, doc_id)
    assert doc["status"] == "ready" and doc["stage"] is None and doc["failed_stage"] is None
    assert doc["doc_type"] == "invoice" and doc["page_count"] == 1 and doc["active_generation"] == 1
    assert doc["ready_at"] is not None
    assert events(firm, doc_id) == [("queued", "extract"), ("started", "extract"), ("queued", "index"),
                                    ("succeeded", "extract"), ("started", "index"), ("succeeded", "index")]
    with tenant_tx(firm) as conn:
        pages = conn.execute(text("SELECT page_no, source, image_key FROM document_pages WHERE document_id = :d"),
                             {"d": doc_id}).all()
        kinds = {r.kind for r in conn.execute(text("SELECT kind FROM chunks WHERE document_id = :d"), {"d": doc_id})}
        facts = {(r.role, r.name) for r in conn.execute(text("SELECT role, name FROM facts WHERE document_id = :d"),
                                                         {"d": doc_id})}
        version = conn.execute(text("SELECT version FROM workspace_index_state WHERE workspace_id = :w"),
                               {"w": ws}).scalar_one()
    assert [(p.page_no, p.source) for p in pages] == [(1, "text_layer")]
    from app.storage import get_storage
    assert get_storage().get(pages[0].image_key)[:8] == b"\x89PNG\r\n\x1a\n"
    assert {"table_row", "invoice_summary", "reconciliation"} <= kinds
    assert ("seller", "Northbay Supplies") in facts and ("buyer", "Juniper Transit") in facts
    assert version == 1


def test_enqueue_is_idempotent(clean_queue):
    from app.db.session import tenant_tx
    from app.pipeline.queue import enqueue

    firm, ws = make_firm_workspace()
    doc_id = add_document(firm, ws, _variant(TEXT_INVOICE, "idem"), "a.pdf")
    with tenant_tx(firm) as conn:
        again = enqueue(conn, firm, ws, doc_id, "extract")
    live = [j for j in jobs(doc_id) if j["state"] == "queued"]
    assert len(live) == 1 and live[0]["id"] == again
    assert events(firm, doc_id).count(("queued", "extract")) == 1


def test_corrupt_pdf_fails_permanently_without_retry(clean_queue):
    from app.worker import drain

    firm, ws = make_firm_workspace()
    doc_id = add_document(firm, ws, CORRUPT, "corrupted_invoice_expected_failure.pdf")
    assert drain() == [("extract", "failed")]
    doc = document(firm, doc_id)
    assert doc["status"] == "failed" and doc["failed_stage"] == "extraction"
    assert doc["error_code"] == "corrupt_file" and doc["error_message"]
    [job] = jobs(doc_id)
    assert job["attempts"] == 1 and job["error_kind"] == "permanent"
    assert ("failed", "extract") in events(firm, doc_id)
    assert ("retry_scheduled", "extract") not in events(firm, doc_id)


def test_transient_index_fault_recovers_with_single_generation(clean_queue):
    from app.worker import drain

    clean_queue.fault_injection = "index:1"
    firm, ws = make_firm_workspace()
    doc_id = add_document(firm, ws, _variant(TEXT_INVOICE, "transient"), "invoice__transient__.pdf")
    ran = drain()
    assert ran == [("extract", "succeeded"), ("index", "queued"), ("index", "succeeded")]
    doc = document(firm, doc_id)
    assert doc["status"] == "ready" and doc["active_generation"] == 1
    # the first attempt committed generation-1 chunks before failing; the retry replaced them
    gens = chunk_generations(firm, doc_id)
    assert list(gens) == [1]
    from app.db.session import tenant_tx
    with tenant_tx(firm) as conn:
        dupes = conn.execute(text(
            "SELECT count(*) FROM (SELECT text FROM chunks WHERE document_id = :d GROUP BY text, page_no, kind "
            "HAVING count(*) > 1) x"), {"d": doc_id}).scalar_one()
    assert dupes == 0
    assert ("retry_scheduled", "index") in events(firm, doc_id)
    index_job = [j for j in jobs(doc_id) if j["stage"] == "index"][0]
    assert index_job["attempts"] == 2 and index_job["state"] == "succeeded"


def test_exhausted_retries_mark_dead_then_manual_retry_reruns_failed_stage_only(clean_queue):
    from app.db.session import tenant_tx
    from app.pipeline.queue import retry_failed
    from app.worker import drain

    clean_queue.fault_injection = "index:99"
    firm, ws = make_firm_workspace()
    doc_id = add_document(firm, ws, _variant(TEXT_INVOICE, "dead"), "x__transient__.pdf")
    ran = drain()
    assert ran[-1] == ("index", "dead") and len([r for r in ran if r[0] == "index"]) == 3
    doc = document(firm, doc_id)
    assert doc["status"] == "failed" and doc["failed_stage"] == "indexing" and doc["error_code"] == "injected_fault"

    clean_queue.fault_injection = ""
    with tenant_tx(firm) as conn:
        retry_failed(conn, firm, ws, doc_id)
    assert document(firm, doc_id)["status"] == "queued"
    assert drain() == [("index", "succeeded")]  # extraction is NOT re-run
    assert document(firm, doc_id)["status"] == "ready"
    assert list(chunk_generations(firm, doc_id)) == [1]


def test_retry_rejected_unless_failed(clean_queue):
    import pytest

    from app.db.session import tenant_tx
    from app.pipeline.errors import NotRetryable
    from app.pipeline.queue import retry_failed

    firm, ws = make_firm_workspace()
    doc_id = add_document(firm, ws, _variant(TEXT_INVOICE, "nr"), "nr.pdf")
    with pytest.raises(NotRetryable), tenant_tx(firm) as conn:
        retry_failed(conn, firm, ws, doc_id)


def test_claim_respects_per_firm_running_cap(clean_queue):
    from app.pipeline.queue import claim

    busy_firm, busy_ws = make_firm_workspace("Busy")
    quiet_firm, quiet_ws = make_firm_workspace("Quiet")
    for i in range(3):
        add_document(busy_firm, busy_ws, _variant(TEXT_INVOICE, f"busy{i}"), f"busy{i}.pdf")
    add_document(quiet_firm, quiet_ws, _variant(TEXT_INVOICE, "quiet"), "quiet.pdf")

    first = claim("w1")
    second = claim("w2")
    third = claim("w3")
    assert first is not None and second is not None
    assert {str(first.firm_id), str(second.firm_id)} == {busy_firm, quiet_firm}  # one slot per firm
    assert third is None  # the busy firm is at its cap; its other jobs wait


def test_expired_lease_is_recovered(clean_queue):
    from app.db.session import system_tx
    from app.pipeline.queue import claim, recover_expired
    from app.worker import drain

    firm, ws = make_firm_workspace()
    doc_id = add_document(firm, ws, _variant(TEXT_INVOICE, "lease"), "lease.pdf")
    job = claim("crashed-worker")
    assert job is not None and document(firm, doc_id)["status"] == "processing"
    with system_tx() as conn:  # simulate a worker that died 10 minutes ago
        conn.execute(text("UPDATE jobs SET heartbeat_at = now() - interval '10 minutes' WHERE id = :j"),
                     {"j": str(job.id)})
    assert recover_expired(lease_seconds=60) == 1
    assert document(firm, doc_id)["status"] == "queued"
    assert drain() == [("extract", "succeeded"), ("index", "succeeded")]
    assert document(firm, doc_id)["status"] == "ready"
    extract_job = [j for j in jobs(doc_id) if j["stage"] == "extract"][0]
    assert extract_job["attempts"] == 2


def test_reindex_bumps_generation_and_removes_previous(clean_queue):
    from app.db.session import tenant_tx
    from app.pipeline.queue import enqueue
    from app.worker import drain

    firm, ws = make_firm_workspace()
    doc_id = add_document(firm, ws, _variant(TEXT_INVOICE, "reindex"), "reindex.pdf")
    drain()
    with tenant_tx(firm) as conn:
        enqueue(conn, firm, ws, doc_id, "index")
    drain()
    assert document(firm, doc_id)["active_generation"] == 2
    assert list(chunk_generations(firm, doc_id)) == [2]


def test_rls_hides_pipeline_rows_from_other_firms(clean_queue):
    from app.db.session import tenant_tx
    from app.worker import drain

    firm, ws = make_firm_workspace()
    other, _ = make_firm_workspace("Other")
    doc_id = add_document(firm, ws, _variant(TEXT_INVOICE, "rls"), "rls.pdf")
    drain()
    with tenant_tx(other) as conn:
        for table in ("documents", "chunks", "facts", "document_pages", "extraction_results", "job_events"):
            col = "id" if table == "documents" else "document_id"
            assert conn.execute(text(f"SELECT count(*) FROM {table} WHERE {col} = :d"), {"d": doc_id}).scalar() == 0
