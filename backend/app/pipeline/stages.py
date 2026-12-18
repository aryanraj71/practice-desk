"""Pipeline stages. Each stage is idempotent: re-running it after a partial failure leaves
exactly one copy of its output.

* ``extract`` - reads the original from storage, runs the pure extraction layer outside any
  transaction, writes page images (same keys, overwritten), then in ONE tenant transaction
  replaces ``document_pages`` + ``extraction_results`` for the document, records
  ``doc_type``/``page_count`` and enqueues ``index``.
* ``index``   - builds chunks + facts as a NEW generation. Transaction A removes rows of any
  non-active generation (debris from an interrupted attempt) and inserts the new generation;
  transaction B atomically flips ``documents.active_generation``, marks the document ready,
  deletes the previous generation and bumps ``workspace_index_state.version`` (cache key).
  Search filters on ``index_generation = active_generation``, so it never sees a half-built
  index.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable

from sqlalchemy import text

from app.config import get_settings
from app.db.session import row, rows, tenant_tx
from app.extraction import ExtractionError, extract_document
from app.pipeline import queue
from app.pipeline.chunking import build_chunks, build_facts
from app.pipeline.errors import PermanentError, TransientError
from app.storage import get_storage, page_image_key

log = logging.getLogger("pd.pipeline.stages")

FAULT_MARKER = "__transient__"


def injected_fault(stage: str, filename: str, attempt: int) -> None:
    """Demo fault injection: ``PD_FAULT_INJECTION="index:1"`` fails the first indexing attempt
    of documents whose filename contains ``__transient__``."""
    spec = get_settings().fault_injection
    if not spec or FAULT_MARKER not in filename:
        return
    for part in spec.split(","):
        name, _, count = part.strip().partition(":")
        if name == stage and attempt <= int(count or 1):
            raise TransientError("injected_fault", f"Injected transient fault in {stage} (attempt {attempt}).")


def _load_document(job: queue.Job) -> dict:
    with tenant_tx(job.firm_id) as conn:
        doc = row(conn.execute(text(
            "SELECT id, filename, mime_type, storage_key, active_generation FROM documents WHERE id = :d"),
            {"d": str(job.document_id)}))
    if doc is None:
        raise PermanentError("document_missing", "The document no longer exists.")
    return doc


# ----------------------------------------------------------------------------- extract
def run_extract(job: queue.Job) -> None:
    doc = _load_document(job)
    injected_fault("extract", doc["filename"], job.attempts)
    storage = get_storage()
    try:
        data = storage.get(doc["storage_key"])
    except FileNotFoundError as exc:
        raise PermanentError("original_missing", "The uploaded file is missing from storage.") from exc
    except Exception as exc:  # network / object-store hiccup
        raise TransientError("storage_unavailable", "Could not read the uploaded file.") from exc

    try:
        out = extract_document(str(job.document_id), data, doc["mime_type"], doc["filename"])
    except ExtractionError as exc:
        cls = PermanentError if exc.permanent else TransientError
        raise cls(exc.code, exc.message) from exc

    image_keys = {}
    for p in out.pages:
        key = page_image_key(job.firm_id, job.workspace_id, job.document_id, p.page_no)
        storage.put(key, p.image_png, "image/png")
        image_keys[p.page_no] = key

    base = {"f": str(job.firm_id), "w": str(job.workspace_id), "d": str(job.document_id)}
    with tenant_tx(job.firm_id) as conn:
        conn.execute(text("DELETE FROM document_pages WHERE document_id = :d"), base)
        conn.execute(text(
            "INSERT INTO document_pages (firm_id, workspace_id, document_id, page_no, width, height, rotation, "
            "source, ocr_confidence, transcription, layout, image_key) VALUES "
            "(:f, :w, :d, :page_no, :width, :height, :rotation, :source, :conf, :transcription, "
            "CAST(:layout AS jsonb), :image_key)"),
            [base | {"page_no": p.page_no, "width": p.width, "height": p.height, "rotation": p.rotation,
                     "source": p.source, "conf": p.ocr_confidence, "transcription": p.transcription,
                     "layout": json.dumps(p.layout_json()), "image_key": image_keys[p.page_no]}
             for p in out.pages])
        conn.execute(text(
            "INSERT INTO extraction_results (document_id, firm_id, workspace_id, doc_type, data, warnings, "
            "schema_version, extractor_version) VALUES (:d, :f, :w, :t, CAST(:data AS jsonb), "
            "CAST(:warn AS jsonb), :sv, :ev) "
            "ON CONFLICT (document_id) DO UPDATE SET doc_type = EXCLUDED.doc_type, data = EXCLUDED.data, "
            "warnings = EXCLUDED.warnings, schema_version = EXCLUDED.schema_version, "
            "extractor_version = EXCLUDED.extractor_version, created_at = now()"),
            base | {"t": out.doc_type, "data": json.dumps(out.data), "warn": json.dumps(out.warnings),
                    "sv": out.schema_version, "ev": out.extractor_version})
        conn.execute(text(
            "UPDATE documents SET doc_type = :t, page_count = :n, stage = 'indexing', updated_at = now() "
            "WHERE id = :d"), base | {"t": out.doc_type, "n": len(out.pages)})
        queue.enqueue(conn, job.firm_id, job.workspace_id, job.document_id, "index")


# ----------------------------------------------------------------------------- index
def run_index(job: queue.Job) -> None:
    doc = _load_document(job)
    base = {"f": str(job.firm_id), "w": str(job.workspace_id), "d": str(job.document_id)}
    with tenant_tx(job.firm_id) as conn:
        result = row(conn.execute(text(
            "SELECT doc_type, data FROM extraction_results WHERE document_id = :d"), base))
        pages = rows(conn.execute(text(
            "SELECT page_no, width, height, layout, transcription FROM document_pages "
            "WHERE document_id = :d ORDER BY page_no"), base))
    if result is None:
        raise PermanentError("extraction_missing", "No extraction output to index; re-run extraction.")

    chunks = build_chunks(doc["filename"], result["doc_type"], pages, result["data"])
    facts = build_facts(result["data"])
    generation = (doc["active_generation"] or 0) + 1

    # Transaction A: clear debris of interrupted attempts, write the new generation.
    with tenant_tx(job.firm_id) as conn:
        keep = {"d": str(job.document_id), "active": doc["active_generation"] or -1}
        conn.execute(text("DELETE FROM chunks WHERE document_id = :d AND index_generation <> :active"), keep)
        conn.execute(text("DELETE FROM facts WHERE document_id = :d AND index_generation <> :active"), keep)
        if chunks:
            conn.execute(text(
                "INSERT INTO chunks (firm_id, workspace_id, document_id, index_generation, chunk_index, page_no, "
                "kind, section_path, text, context_text, bbox, anchors) VALUES (:f, :w, :d, :g, :i, :p, :k, :sp, "
                ":t, :c, CAST(:b AS jsonb), CAST(:a AS jsonb))"),
                [base | {"g": generation, "i": i, "p": c.page_no, "k": c.kind, "sp": c.section_path,
                         "t": c.text, "c": c.context_text, "b": json.dumps(c.bbox) if c.bbox else None,
                         "a": json.dumps(c.anchors)} for i, c in enumerate(chunks)])
        if facts:
            conn.execute(text(
                "INSERT INTO facts (firm_id, workspace_id, document_id, index_generation, page_no, role, name, "
                "gstin, attributes, bbox, anchor_text) VALUES (:f, :w, :d, :g, :p, :r, :n, :gst, "
                "CAST(:attr AS jsonb), CAST(:b AS jsonb), :at)"),
                [base | {"g": generation, "p": f["page_no"], "r": f["role"], "n": f["name"], "gst": f["gstin"],
                         "attr": json.dumps(f["attributes"]), "b": json.dumps(f["bbox"]) if f["bbox"] else None,
                         "at": f["anchor_text"]} for f in facts])

    injected_fault("index", doc["filename"], job.attempts)

    # Transaction B: atomic flip to the new generation.
    with tenant_tx(job.firm_id) as conn:
        conn.execute(text(
            "UPDATE documents SET active_generation = :g, status = 'ready', stage = NULL, failed_stage = NULL, "
            "error_code = NULL, error_message = NULL, ready_at = now(), updated_at = now() WHERE id = :d"),
            base | {"g": generation})
        conn.execute(text("DELETE FROM chunks WHERE document_id = :d AND index_generation <> :g"),
                     base | {"g": generation})
        conn.execute(text("DELETE FROM facts WHERE document_id = :d AND index_generation <> :g"),
                     base | {"g": generation})
        conn.execute(text(
            "INSERT INTO workspace_index_state (workspace_id, firm_id, version) VALUES (:w, :f, 1) "
            "ON CONFLICT (workspace_id) DO UPDATE SET version = workspace_index_state.version + 1, "
            "updated_at = now()"), base)
    log.info("indexed document=%s generation=%d chunks=%d facts=%d", job.document_id, generation,
             len(chunks), len(facts))


STAGES: dict[str, Callable[[queue.Job], None]] = {"extract": run_extract, "index": run_index}
