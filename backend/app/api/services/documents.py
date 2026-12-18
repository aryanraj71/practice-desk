"""Document read models, structured-extraction export, retry and delete.

Every function receives an already-authorised workspace id and the request's tenant
transaction; document ids are always matched together with the workspace id, so a document
from another workspace (or firm) is simply not found.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.api.errors import ApiError, not_found
from app.db.session import row, rows
from app.storage import original_key

SCHEMA_VERSION = "1.0"

_SUMMARY_SELECT = """
SELECT d.id, d.filename, d.mime_type, d.size_bytes, d.page_count, d.status, d.stage, d.failed_stage,
       d.error_code, d.error_message, d.doc_type, d.content_sha256, d.created_at, d.updated_at, d.ready_at,
       json_build_object(
         'extract', coalesce((SELECT sum(j.attempts) FROM jobs j
                              WHERE j.document_id = d.id AND j.stage = 'extract'), 0)::int,
         'index',   coalesce((SELECT sum(j.attempts) FROM jobs j
                              WHERE j.document_id = d.id AND j.stage = 'index'), 0)::int
       ) AS attempts,
       coalesce((SELECT jsonb_array_length(er.warnings) FROM extraction_results er
                 WHERE er.document_id = d.id), 0) AS warnings_count
FROM documents d
"""


def list_documents(conn: Connection, workspace_id: uuid.UUID) -> list[dict[str, Any]]:
    return rows(conn.execute(
        text(_SUMMARY_SELECT + " WHERE d.workspace_id = :w ORDER BY d.created_at DESC, d.filename"),
        {"w": workspace_id},
    ))


def get_document(conn: Connection, workspace_id: uuid.UUID, document_id: uuid.UUID) -> dict[str, Any]:
    doc = row(conn.execute(text(_SUMMARY_SELECT + " WHERE d.workspace_id = :w AND d.id = :d"),
                           {"w": workspace_id, "d": document_id}))
    if doc is None:
        raise not_found("Document")
    return doc


def document_events(conn: Connection, document_id: uuid.UUID) -> list[dict[str, Any]]:
    return rows(conn.execute(
        text("SELECT event, stage, message, attempt, created_at FROM job_events "
             "WHERE document_id = :d ORDER BY id"),
        {"d": document_id},
    ))


def require_document(conn: Connection, workspace_id: uuid.UUID, document_id: uuid.UUID,
                     columns: str = "id") -> dict[str, Any]:
    # ``columns`` is always a literal from this module, never user input.
    r = row(conn.execute(text(f"SELECT {columns} FROM documents WHERE workspace_id = :w AND id = :d"),
                         {"w": workspace_id, "d": document_id}))
    if r is None:
        raise not_found("Document")
    return r


def page_image_url(workspace_id: uuid.UUID, document_id: uuid.UUID, page_no: int) -> str:
    return f"/api/workspaces/{workspace_id}/documents/{document_id}/pages/{page_no}/image"


def list_pages(conn: Connection, workspace_id: uuid.UUID, document_id: uuid.UUID) -> list[dict[str, Any]]:
    require_document(conn, workspace_id, document_id)
    pages = rows(conn.execute(
        text("SELECT page_no, width, height, rotation, source, ocr_confidence, transcription, "
             "image_key IS NOT NULL AS has_image FROM document_pages WHERE document_id = :d ORDER BY page_no"),
        {"d": document_id},
    ))
    for p in pages:
        has_image = p.pop("has_image")
        p["image_url"] = page_image_url(workspace_id, document_id, p["page_no"]) if has_image else None
    return pages


def get_page(conn: Connection, workspace_id: uuid.UUID, document_id: uuid.UUID, page_no: int) -> dict[str, Any]:
    require_document(conn, workspace_id, document_id)
    p = row(conn.execute(
        text("SELECT page_no, width, height, rotation, source, ocr_confidence, transcription, layout, "
             "image_key FROM document_pages WHERE document_id = :d AND page_no = :n"),
        {"d": document_id, "n": page_no},
    ))
    if p is None:
        raise not_found("Page")
    image_key = p.pop("image_key")
    p["image_url"] = page_image_url(workspace_id, document_id, page_no) if image_key else None
    return p


def page_image_key(conn: Connection, workspace_id: uuid.UUID, document_id: uuid.UUID, page_no: int) -> str:
    require_document(conn, workspace_id, document_id)
    key = conn.execute(text("SELECT image_key FROM document_pages WHERE document_id = :d AND page_no = :n"),
                       {"d": document_id, "n": page_no}).scalar_one_or_none()
    if not key:
        raise not_found("Page image")
    return key


def original_file(conn: Connection, workspace_id: uuid.UUID, document_id: uuid.UUID) -> dict[str, Any]:
    return require_document(conn, workspace_id, document_id, "id, filename, mime_type, storage_key")


# ----------------------------------------------------------------------------- export
def _inject_document_id(node: Any, document_id: str) -> Any:
    """Every ``Source`` in the export must carry its document id (CONTRACT §3)."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "source" and isinstance(value, dict) and not value.get("document_id"):
                value["document_id"] = document_id
            _inject_document_id(value, document_id)
    elif isinstance(node, list):
        for item in node:
            _inject_document_id(item, document_id)
    return node


def extraction_export(conn: Connection, workspace_id: uuid.UUID, document_id: uuid.UUID) -> dict[str, Any]:
    doc = require_document(conn, workspace_id, document_id,
                           "id, filename, workspace_id, mime_type, page_count, status, doc_type, content_sha256")
    result = row(conn.execute(
        text("SELECT data, warnings, schema_version, extractor_version FROM extraction_results "
             "WHERE document_id = :d"),
        {"d": document_id},
    ))
    if result is None:
        raise ApiError(409, "extraction_not_ready", "Structured extraction is not available for this document yet.",
                       {"status": doc["status"]})
    pages = rows(conn.execute(
        text("SELECT page_no, width, height, rotation, source, ocr_confidence, transcription "
             "FROM document_pages WHERE document_id = :d ORDER BY page_no"),
        {"d": document_id},
    ))
    doc_id = str(document_id)
    return {
        "schema_version": result["schema_version"] or SCHEMA_VERSION,
        "document": {**doc, "id": doc_id},
        "extractor_version": result["extractor_version"],
        "pages": pages,
        "data": _inject_document_id(result["data"] or {}, doc_id),
        "warnings": _inject_document_id(result["warnings"] or [], doc_id),
    }


# ----------------------------------------------------------------------------- mutations
def delete_document(conn: Connection, workspace_id: uuid.UUID, document_id: uuid.UUID) -> str:
    """Delete rows (pages, chunks, facts, jobs... cascade) and bump the workspace index version
    so cached answers citing this document can never be served again. Returns the storage prefix
    to remove once the transaction has committed."""
    r = row(conn.execute(
        text("DELETE FROM documents WHERE workspace_id = :w AND id = :d RETURNING firm_id"),
        {"w": workspace_id, "d": document_id},
    ))
    if r is None:
        raise not_found("Document")
    bump_index_version(conn, r["firm_id"], workspace_id)
    return original_key(r["firm_id"], workspace_id, document_id).rsplit("/", 1)[0]


def bump_index_version(conn: Connection, firm_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
    conn.execute(
        text(
            """
            INSERT INTO workspace_index_state (workspace_id, firm_id, version) VALUES (:w, :f, 1)
            ON CONFLICT (workspace_id) DO UPDATE
              SET version = workspace_index_state.version + 1, updated_at = now()
            """
        ),
        {"w": workspace_id, "f": firm_id},
    )
