"""Upload intake: validation, de-duplication, storage and enqueue.

Shallow checks only (type by magic bytes, size, workspace caps). Deep checks - page count,
encryption, corruption, pixel limits - run in the worker, which fails the document with
``failed_stage='extraction'`` so the user sees a clear per-document outcome.
"""
from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, BinaryIO

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.api.services import gateways
from app.config import get_settings
from app.db.session import row
from app.security.audit import audit
from app.storage import get_storage, original_key

log = logging.getLogger("pd.uploads")

PDF, PNG, JPEG = "application/pdf", "image/png", "image/jpeg"
_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"%PDF-", PDF),
    (b"\x89PNG\r\n\x1a\n", PNG),
    (b"\xff\xd8\xff", JPEG),
)
_READ_CHUNK = 1024 * 1024
MAX_FILENAME_CHARS = 180

REJECTIONS = {
    "unsupported_type": "Only PDF, PNG and JPEG files are supported (checked by file content, not extension).",
    "file_too_large": "File exceeds the per-file size limit.",
    "empty_file": "File is empty.",
    "workspace_pdf_limit": "This workspace has reached its PDF limit.",
    "batch_too_large": "Too many files in one upload.",
}


@dataclass(frozen=True)
class IncomingFile:
    filename: str
    data: bytes | None          # None when rejected while reading (e.g. too large)
    error_code: str | None = None


def sniff_mime(data: bytes) -> str | None:
    """Type is decided by content only; extension and declared content type are ignored."""
    for magic, mime in _MAGIC:
        if data.startswith(magic):
            return mime
    return None


def sanitize_filename(name: str | None) -> str:
    """Display name only - never used in a storage path. Strips any directory part, control and
    bidi-override characters, and bounds the length while keeping the extension."""
    name = unicodedata.normalize("NFC", name or "")
    name = re.split(r"[\\/]", name)[-1]
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C")  # Cc, Cf (bidi), Co, Cn...
    name = " ".join(name.split()).strip(" .")
    if not name:
        return "upload"
    if len(name) > MAX_FILENAME_CHARS:
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= 10:
            name = stem[: MAX_FILENAME_CHARS - len(ext) - 1] + "." + ext
        else:
            name = name[:MAX_FILENAME_CHARS]
    return name


def read_capped(stream: BinaryIO, filename: str | None, max_bytes: int) -> IncomingFile:
    """Read at most ``max_bytes + 1`` bytes; never buffers more than that per file."""
    name = sanitize_filename(filename)
    buf = bytearray()
    while True:
        chunk = stream.read(_READ_CHUNK)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            return IncomingFile(name, None, "file_too_large")
    return IncomingFile(name, bytes(buf))


def _rejected(filename: str, code: str) -> dict[str, Any]:
    return {"filename": filename, "outcome": "rejected", "error": {"code": code, "message": REJECTIONS[code]}}


def ingest_files(conn: Connection, *, firm_id: uuid.UUID, workspace_id: uuid.UUID, user_id: uuid.UUID | None,
                 files: Sequence[IncomingFile], ip: str | None = None) -> dict[str, Any]:
    """Validate and accept a batch into a workspace the caller is authorised for.

    ``conn`` is the request's tenant transaction: every accepted document row and its
    ``extract`` job are committed together, so a document is never stranded without a job.
    """
    s = get_settings()
    storage = get_storage()
    batch_id = uuid.uuid4()
    # Serialise uploads per workspace so the PDF cap cannot be raced past.
    conn.execute(text("SELECT 1 FROM workspaces WHERE id = :w FOR UPDATE"), {"w": workspace_id})
    pdf_count = conn.execute(
        text("SELECT count(*) FROM documents WHERE workspace_id = :w AND mime_type = :pdf"),
        {"w": workspace_id, "pdf": PDF},
    ).scalar_one()

    items: list[dict[str, Any]] = []
    for index, f in enumerate(files):
        if index >= s.max_files_per_batch:
            items.append(_rejected(f.filename, "batch_too_large"))
            continue
        if f.error_code:
            items.append(_rejected(f.filename, f.error_code))
            continue
        data = f.data or b""
        if not data:
            items.append(_rejected(f.filename, "empty_file"))
            continue
        if len(data) > s.max_upload_bytes:
            items.append(_rejected(f.filename, "file_too_large"))
            continue
        mime = sniff_mime(data)
        if mime is None:
            items.append(_rejected(f.filename, "unsupported_type"))
            continue

        sha = hashlib.sha256(data).hexdigest()
        existing = _existing(conn, workspace_id, sha)
        if existing is not None:
            items.append({"filename": f.filename, "outcome": "duplicate", **existing})
            continue
        if mime == PDF and pdf_count >= s.max_pdfs_per_workspace:
            items.append(_rejected(f.filename, "workspace_pdf_limit"))
            continue

        doc_id = uuid.uuid4()
        key = original_key(firm_id, workspace_id, doc_id)
        storage.put(key, data, mime)  # keyed by server-generated ids only
        inserted = conn.execute(
            text(
                """
                INSERT INTO documents (id, firm_id, workspace_id, filename, content_sha256, mime_type, size_bytes,
                                       storage_key, status, uploaded_by, batch_id)
                VALUES (:id, :f, :w, :name, :sha, :mime, :size, :key, 'queued', :by, :batch)
                ON CONFLICT (workspace_id, content_sha256) DO NOTHING
                RETURNING id
                """
            ),
            {"id": doc_id, "f": firm_id, "w": workspace_id, "name": f.filename, "sha": sha, "mime": mime,
             "size": len(data), "key": key, "by": user_id, "batch": batch_id},
        ).scalar_one_or_none()
        if inserted is None:  # lost a race with a concurrent identical upload
            storage.delete_prefix(key.rsplit("/", 1)[0])
            items.append({"filename": f.filename, "outcome": "duplicate", **(_existing(conn, workspace_id, sha) or {})})
            continue

        gateways.enqueue_extract(conn, firm_id, workspace_id, doc_id)
        if mime == PDF:
            pdf_count += 1
        audit(conn, firm_id=firm_id, user_id=user_id, action="document.uploaded", target_type="document",
              target_id=doc_id, ip=ip, meta={"workspace_id": workspace_id, "batch_id": batch_id,
                                             "mime_type": mime, "size_bytes": len(data)})
        items.append({"filename": f.filename, "outcome": "accepted", "document_id": doc_id, "status": "queued"})

    accepted = sum(1 for i in items if i["outcome"] == "accepted")
    log.info("upload batch", extra={"batch_id": str(batch_id), "files": len(files), "accepted": accepted})
    return {"batch_id": batch_id, "items": items}


def _existing(conn: Connection, workspace_id: uuid.UUID, sha: str) -> dict[str, Any] | None:
    r = row(conn.execute(
        text("SELECT id AS document_id, status FROM documents WHERE workspace_id = :w AND content_sha256 = :sha"),
        {"w": workspace_id, "sha": sha},
    ))
    return r
