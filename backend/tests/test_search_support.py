"""Shared helpers for the search tests (no tests in this module).

Creates firms / workspaces / documents / chunks / facts directly with SQL inside
``tenant_tx`` so the search module is tested independently of the pipeline. Chunk texts are
built from the real demo fixtures (``pdftotext -layout`` per page, OCR for scans) and split
the way the pipeline is contracted to split them (clause-level for agreements, one chunk per
table row, key/value field blocks, notice paragraphs).
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import pathlib
import re
import subprocess
import tempfile
import uuid

os.environ.setdefault("PD_DATABASE_URL", "postgresql+psycopg://pd_app:pd_app@/pd_test?host=/tmp")

from sqlalchemy import text  # noqa: E402

from app.db.session import system_tx, tenant_tx  # noqa: E402

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "demo"


# ----------------------------------------------------------------- tenancy
def make_firm(name: str = "Test Firm") -> str:
    fid = str(uuid.uuid4())
    with system_tx() as conn:
        conn.execute(text("INSERT INTO firms (id, name, slug) VALUES (:id, :n, :s)"),
                     {"id": fid, "n": name, "s": f"t-{fid[:12]}"})
    return fid


def make_workspace(firm_id: str, name: str) -> str:
    wid = str(uuid.uuid4())
    with tenant_tx(firm_id) as conn:
        conn.execute(text("INSERT INTO workspaces (id, firm_id, name, slug) VALUES (:id, :f, :n, :s)"),
                     {"id": wid, "f": firm_id, "n": name, "s": f"ws-{wid[:12]}"})
        conn.execute(text("INSERT INTO workspace_index_state (workspace_id, firm_id, version) VALUES (:w, :f, 1)"),
                     {"w": wid, "f": firm_id})
    return wid


def bump_index(conn, workspace_id: str) -> None:
    conn.execute(text("UPDATE workspace_index_state SET version = version + 1, updated_at = now() "
                      "WHERE workspace_id = :w"), {"w": workspace_id})


def add_document(firm_id: str, workspace_id: str, filename: str, doc_type: str,
                 chunks: list[dict], facts: list[dict] | None = None, *, status: str = "ready",
                 generation: int = 1, active_generation: int | None = 1) -> str:
    """Insert a document with chunks/facts at ``generation`` and bump the index version."""
    did = str(uuid.uuid4())
    with tenant_tx(firm_id) as conn:
        conn.execute(text("""
            INSERT INTO documents (id, firm_id, workspace_id, filename, content_sha256, mime_type,
                                   size_bytes, storage_key, status, doc_type, active_generation)
            VALUES (:id, :f, :w, :fn, :sha, 'application/pdf', 1000, :key, :st, :dt, :ag)"""),
            {"id": did, "f": firm_id, "w": workspace_id, "fn": filename,
             "sha": hashlib.sha256(did.encode()).hexdigest(), "key": f"k/{did}", "st": status,
             "dt": doc_type, "ag": active_generation if status == "ready" else None})
        insert_chunks(conn, firm_id, workspace_id, did, chunks, generation)
        insert_facts(conn, firm_id, workspace_id, did, facts or [], generation)
        bump_index(conn, workspace_id)
    return did


def insert_chunks(conn, firm_id, workspace_id, document_id, chunks, generation) -> None:
    for i, c in enumerate(chunks):
        conn.execute(text("""
            INSERT INTO chunks (firm_id, workspace_id, document_id, index_generation, chunk_index,
                                page_no, kind, section_path, text, context_text, bbox, anchors)
            VALUES (:f, :w, :d, :g, :i, :p, :k, :sp, :t, :ctx, CAST(:bbox AS jsonb), '{}'::jsonb)"""),
            {"f": firm_id, "w": workspace_id, "d": document_id, "g": generation, "i": i,
             "p": c["page_no"], "k": c["kind"], "sp": c.get("section_path"), "t": c["text"],
             "ctx": c.get("context_text"), "bbox": json.dumps(c.get("bbox") or [10, 10, 200, 40])})


def insert_facts(conn, firm_id, workspace_id, document_id, facts, generation) -> None:
    for f in facts:
        conn.execute(text("""
            INSERT INTO facts (firm_id, workspace_id, document_id, index_generation, page_no, role,
                               name, gstin, attributes, bbox, anchor_text)
            VALUES (:fi, :w, :d, :g, :p, :r, :n, :gst, CAST(:a AS jsonb), CAST(:b AS jsonb), :at)"""),
            {"fi": firm_id, "w": workspace_id, "d": document_id, "g": generation,
             "p": f.get("page_no", 1), "r": f["role"], "n": f.get("name"), "gst": f.get("gstin"),
             "a": json.dumps(f.get("attributes") or {}), "b": json.dumps([20, 80, 300, 120]),
             "at": f.get("anchor_text")})


# ----------------------------------------------------------------- fixture text
@functools.cache
def page_texts(pdf: pathlib.Path) -> tuple[str, ...]:
    info = subprocess.run(["pdfinfo", str(pdf)], capture_output=True, text=True, check=True).stdout
    n = int(re.search(r"Pages:\s+(\d+)", info).group(1))
    out = []
    for p in range(1, n + 1):
        t = subprocess.run(["pdftotext", "-layout", "-f", str(p), "-l", str(p), str(pdf), "-"],
                           capture_output=True, text=True, check=True).stdout
        if not t.strip():
            t = ocr_page(pdf, p)
        out.append(t)
    return tuple(out)


def ocr_page(pdf: pathlib.Path, page: int) -> str:
    with tempfile.TemporaryDirectory() as td:
        base = os.path.join(td, "p")
        subprocess.run(["pdftoppm", "-r", "150", "-png", "-f", str(page), "-l", str(page),
                        str(pdf), base], check=True, capture_output=True)
        png = next(pathlib.Path(td).glob("p*.png"))
        return subprocess.run(["tesseract", str(png), "-", "--psm", "4"], capture_output=True,
                              text=True).stdout


_FOOTER = re.compile(r"FICTIONAL QA SAMPLE|^\s*Vendor Service Agreement\s*$|Bluefen Logistics and Cedar Fulfilment \|")


def agreement_chunks(pdf: pathlib.Path) -> list[dict]:
    """Clause-level chunks: one per numbered sub-clause (1.2, 13.2 ...), with section heading."""
    chunks: list[dict] = []
    for pno, page in enumerate(page_texts(pdf), start=1):
        section = None
        cur_head, cur_lines = None, []
        section_lines: list[str] = []

        def flush(cur_head, cur_lines, section, pno=pno):
            if cur_head and cur_lines:
                body = " ".join(" ".join(ln.split()) for ln in cur_lines if ln.strip())
                chunks.append({"page_no": pno, "kind": "clause", "section_path": section,
                               "text": f"{cur_head}\n{body}", "context_text": None})

        for line in page.splitlines():
            if _FOOTER.search(line):
                continue
            m_sec = re.match(r"^(\d{2})\.\s+([A-Z][^.]{2,60}?)\s*$", line)
            m_sub = re.match(r"^\s*(\d{1,2}\.\d+)\s+(.+?)\s*$", line)
            if m_sec and not m_sub:
                section = f"{m_sec.group(1)}. {m_sec.group(2)}"
                continue
            if m_sub:
                flush(cur_head, cur_lines, section)
                cur_head, cur_lines = f"{m_sub.group(1)} {m_sub.group(2)}", []
                continue
            if cur_head is not None:
                cur_lines.append(line)
                section_lines.append(line)
        flush(cur_head, cur_lines, section)
        # bounded parent context = the section's clauses on this page (<= 1200 chars)
        sec_text = " ".join(c["text"].replace("\n", " ") for c in chunks if c["page_no"] == pno)
        for c in chunks:
            if c["page_no"] == pno:
                c["context_text"] = sec_text[:1200]
    return chunks


def paragraph_chunks(pdf: pathlib.Path, section: str | None = None) -> list[dict]:
    """Notice-style documents: paragraph chunks + one chunk per table row."""
    chunks = []
    for pno, page in enumerate(page_texts(pdf), start=1):
        blocks = re.split(r"\n\s*\n", page)
        for blk in blocks:
            lines = [ln for ln in blk.splitlines() if ln.strip() and not _FOOTER.search(ln)]
            if not lines:
                continue
            if len(lines) == 1 and re.match(r"^\s*\d{1,3}\s{2,}", lines[0]):
                cells = [c for c in re.split(r"\s{2,}", lines[0].strip()) if c]
                chunks.append({"page_no": pno, "kind": "table_row", "section_path": section,
                               "text": " | ".join(cells)})
            else:
                txt = " ".join(" ".join(ln.split()) for ln in lines)
                chunks.append({"page_no": pno, "kind": "paragraph", "section_path": section,
                               "text": txt, "context_text": txt[:1200]})
    return chunks


_ROW = re.compile(r"^\s*([A-Za-z]{1,4}-\d{3})\s+(.+?)\s{2,}(\d{4})\s+(.*)$")


def invoice_chunks(pdf: pathlib.Path) -> list[dict]:
    """Invoice-like documents: field blocks + one chunk per line item (header folded in)."""
    chunks = []
    for pno, page in enumerate(page_texts(pdf), start=1):
        field_lines: list[str] = []
        for line in page.splitlines():
            if _FOOTER.search(line):
                continue
            m = _ROW.match(line)
            if m:
                chunks.append({"page_no": pno, "kind": "table_row", "section_path": "Line items",
                               "text": f"SKU: {m.group(1)} | Description: {m.group(2).strip()} | "
                                       f"HSN: {m.group(3)} | {' '.join(m.group(4).split())}"})
                continue
            if line.strip():
                field_lines.append(" ".join(line.split()))
            elif field_lines:
                chunks.append({"page_no": pno, "kind": "field", "section_path": None,
                               "text": "\n".join(field_lines)})
                field_lines = []
        if field_lines:
            chunks.append({"page_no": pno, "kind": "field", "section_path": None,
                           "text": "\n".join(field_lines)})
    return chunks


def ocr_invoice_chunks(pdf: pathlib.Path) -> list[dict]:
    """Scanned documents: OCR lines; item lines become table rows, the rest field blocks."""
    chunks = []
    row = re.compile(r"^\s*(?:[A-Za-z]{1,3}-\d{3}\s+)?(.*\b(?:lot|board|sheet|runner|brace)\b.*)$", re.I)
    for pno, page in enumerate(page_texts(pdf), start=1):
        block: list[str] = []
        for line in page.splitlines():
            if row.match(line) and "/" in line:
                chunks.append({"page_no": pno, "kind": "table_row", "section_path": "Line items",
                               "text": "Description: " + line.strip()})
            elif line.strip():
                block.append(line.strip())
            elif block:
                chunks.append({"page_no": pno, "kind": "field", "section_path": None,
                               "text": "\n".join(block)})
                block = []
        if block:
            chunks.append({"page_no": pno, "kind": "field", "section_path": None, "text": "\n".join(block)})
    return chunks
