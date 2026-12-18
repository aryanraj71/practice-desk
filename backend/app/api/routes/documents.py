"""Documents inside a workspace: upload, status, pages, files, extraction, retry, delete."""
from __future__ import annotations

import json
import re
import uuid
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, File, Response, UploadFile
from fastapi.responses import JSONResponse

from app.api.errors import ApiError
from app.api.services import documents as docs
from app.api.services import gateways
from app.api.services.uploads import IncomingFile, ingest_files, read_capped
from app.config import get_settings
from app.security.audit import audit
from app.security.deps import WorkspaceDep, parse_uuid
from app.storage import get_storage

router = APIRouter(prefix="/workspaces/{workspace_id}/documents", tags=["documents"])


def _doc_id(document_id: str) -> uuid.UUID:
    return parse_uuid(document_id, "Document")


def _content_disposition(kind: str, filename: str) -> str:
    ascii_name = re.sub(r'[^A-Za-z0-9._ -]', "_", filename)[:150] or "document"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


@router.post("", status_code=202)
def upload(ws: WorkspaceDep, files: Annotated[list[UploadFile], File(description="1..N files")]) -> dict[str, Any]:
    limit = get_settings().max_upload_bytes
    incoming: list[IncomingFile] = []
    try:
        for f in files:
            incoming.append(read_capped(f.file, f.filename, limit))
    finally:
        for f in files:
            f.file.close()
    return ingest_files(ws.conn, firm_id=ws.firm_id, workspace_id=ws.id, user_id=ws.ctx.user.id,
                        files=incoming, ip=ws.ctx.user.ip)


@router.get("")
def list_documents(ws: WorkspaceDep) -> list[dict[str, Any]]:
    return docs.list_documents(ws.conn, ws.id)


@router.get("/{document_id}")
def get_document(document_id: str, ws: WorkspaceDep) -> dict[str, Any]:
    doc = docs.get_document(ws.conn, ws.id, _doc_id(document_id))
    return {**doc, "events": docs.document_events(ws.conn, doc["id"])}


@router.get("/{document_id}/pages")
def list_pages(document_id: str, ws: WorkspaceDep) -> list[dict[str, Any]]:
    return docs.list_pages(ws.conn, ws.id, _doc_id(document_id))


@router.get("/{document_id}/pages/{page_no}")
def get_page(document_id: str, page_no: int, ws: WorkspaceDep) -> dict[str, Any]:
    return docs.get_page(ws.conn, ws.id, _doc_id(document_id), page_no)


@router.get("/{document_id}/pages/{page_no}/image", response_class=Response)
def page_image(document_id: str, page_no: int, ws: WorkspaceDep) -> Response:
    key = docs.page_image_key(ws.conn, ws.id, _doc_id(document_id), page_no)
    return Response(get_storage().get(key), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=300"})


@router.get("/{document_id}/file", response_class=Response)
def original_file(document_id: str, ws: WorkspaceDep) -> Response:
    doc = docs.original_file(ws.conn, ws.id, _doc_id(document_id))
    return Response(
        get_storage().get(doc["storage_key"]),
        media_type=doc["mime_type"],
        headers={
            "Content-Disposition": _content_disposition("inline", doc["filename"]),
            "X-Content-Type-Options": "nosniff",
            # Rendered in a unique opaque origin: an embedded script in a PDF cannot reach the app.
            "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, max-age=300",
        },
    )


@router.get("/{document_id}/extraction")
def extraction(document_id: str, ws: WorkspaceDep) -> dict[str, Any]:
    return docs.extraction_export(ws.conn, ws.id, _doc_id(document_id))


@router.get("/{document_id}/export.json", response_class=JSONResponse)
def export_json(document_id: str, ws: WorkspaceDep) -> Response:
    export = docs.extraction_export(ws.conn, ws.id, _doc_id(document_id))
    stem = export["document"]["filename"].rsplit(".", 1)[0]
    body = json.dumps(export, default=str, ensure_ascii=False, indent=2)
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": _content_disposition("attachment", f"{stem}.extraction.json")})


@router.post("/{document_id}/retry", status_code=202)
def retry(document_id: str, ws: WorkspaceDep) -> dict[str, Any]:
    doc_id = _doc_id(document_id)
    doc = docs.get_document(ws.conn, ws.id, doc_id)
    if doc["status"] != "failed":
        raise ApiError(409, "not_retryable", "Only failed documents can be retried.", {"status": doc["status"]})
    try:
        job_id = gateways.retry_failed(ws.conn, ws.firm_id, ws.id, doc_id)
    except gateways.RetryNotAllowed:
        raise ApiError(409, "not_retryable", "This document cannot be retried right now.") from None
    audit(ws.conn, firm_id=ws.firm_id, user_id=ws.ctx.user.id, action="document.retried", target_type="document",
          target_id=doc_id, ip=ws.ctx.user.ip, meta={"failed_stage": doc["failed_stage"]})
    return {"document_id": doc_id, "job_id": job_id, "status": "queued", "stage": doc["failed_stage"]}


@router.delete("/{document_id}", status_code=204)
def delete(document_id: str, ws: WorkspaceDep, background: BackgroundTasks) -> Response:
    if ws.ctx.role == "client":
        raise ApiError(403, "forbidden", "Ask your accountant to remove documents.")
    doc_id = _doc_id(document_id)
    prefix = docs.delete_document(ws.conn, ws.id, doc_id)
    audit(ws.conn, firm_id=ws.firm_id, user_id=ws.ctx.user.id, action="document.deleted", target_type="document",
          target_id=doc_id, ip=ws.ctx.user.ip)
    # Objects are removed only after the transaction commits (background tasks run after the
    # dependency teardown), so a rolled-back delete never loses the original file.
    background.add_task(get_storage().delete_prefix, prefix)
    return Response(status_code=204)
