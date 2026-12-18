"""End-to-end: every demo fixture through the real queue + worker (extract -> index -> ready)."""
# ruff: noqa: F811  (pytest fixtures imported from tests.conftest_pipeline are re-bound as test params)
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.conftest_pipeline import FIXTURES, add_document, clean_queue, document, make_firm_workspace  # noqa: F401


@pytest.mark.timeout(300)
def test_all_demo_documents_process(clean_queue):
    from app.db.session import tenant_tx
    from app.worker import drain

    firm, ws = make_firm_workspace("Demo")
    docs = {}
    for path in sorted(FIXTURES.glob("*/*")):
        if path.suffix.lower() in (".pdf", ".png", ".jpg"):
            mime = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg"}[path.suffix.lower()]
            docs[path.name] = add_document(firm, ws, path.read_bytes(), path.name, mime)
    drain(max_jobs=200)
    for name, doc_id in docs.items():
        doc = document(firm, doc_id)
        if name.startswith("corrupted"):
            assert doc["status"] == "failed" and doc["error_code"] == "corrupt_file", name
        else:
            assert doc["status"] == "ready", (name, doc["error_code"], doc["error_message"])
    with tenant_tx(firm) as conn:
        hit = conn.execute(text(
            "SELECT c.page_no, c.section_path FROM chunks c JOIN documents d ON d.id = c.document_id "
            "WHERE c.workspace_id = :w AND d.status = 'ready' AND c.index_generation = d.active_generation "
            "AND c.kind = 'clause' AND c.text ILIKE '%14 calendar days%'"), {"w": ws}).all()
        facts = {(r.role, r.name, r.gstin) for r in conn.execute(text(
            "SELECT role, name, gstin FROM facts WHERE workspace_id = :w"), {"w": ws})}
    assert [(h.page_no, h.section_path.split(" > ")[0]) for h in hit] == \
        [(13, "13. Schedule C: temperature-controlled shipments")]
    assert ("manufacturer", "Arcbeam Rolling Works", None) in facts
    assert ("gst_registrant", "Arcbeam Rolling Works", "05DEMOX0105A1ZX") in facts
    assert ("seller", "Rivetlane Metals Distribution", "05DEMOX0071R1ZX") in facts
