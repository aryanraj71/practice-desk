"""Structure-aware chunking and party facts (pure functions over stored extraction output).

Retrieval units follow the document's own structure so that every search hit is a precise,
citable piece of evidence:

* ``clause``         numbered agreement clause; ``section_path`` = "13. Schedule C ... > 13.2 ..."
* ``table_row``      one table row with header names folded in ("SKU: NST-001 | Qty/UOM: 45 KG")
* ``field_block``    a labelled key/value block (supplier, buyer, registrant profile ...)
* ``paragraph``      prose (notices, cover letters), split at sentence boundaries
* ``handwriting``    one handwritten annotation (or an explicit "illegible" marker)
* ``invoice_summary`` / ``reconciliation`` / ``parties``  document-level digests

Running headers/footers that repeat on most pages are dropped as boilerplate.
``context_text`` carries the enclosing section / neighbouring rows, bounded to ~1200 chars.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.extraction.documents import section_heading

CONTEXT_LIMIT = 1200
PARAGRAPH_LIMIT = 700


@dataclass
class Chunk:
    page_no: int
    kind: str
    text: str
    section_path: str | None = None
    context_text: str | None = None
    bbox: list[float] | None = None
    anchors: dict[str, Any] = field(default_factory=dict)


def _bound(text: str | None, limit: int = CONTEXT_LIMIT) -> str | None:
    if not text:
        return None
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rsplit(" ", 1)[0] + "\u2026"


def _union(boxes: list[list[float] | None]) -> list[float] | None:
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]


def _norm_boiler(text: str) -> str:
    return re.sub(r"\d+", "#", text.strip().lower())


def _margin_lines(page: dict) -> list[dict]:
    """Lines in the top/bottom 12% of the page, where running headers and footers live."""
    lines = [ln for b in page["layout"].get("blocks", []) for ln in b["lines"]]
    if not lines:
        return []
    height = page.get("height") or max(ln["bbox"][3] for ln in lines)
    return [ln for ln in lines if ln["bbox"][3] <= 0.12 * height or ln["bbox"][1] >= 0.88 * height]


def _boilerplate(pages: list[dict]) -> set[str]:
    """Normalised margin-line texts repeating on at least half of the pages (headers/footers)."""
    if len(pages) < 3:
        return set()
    counts: Counter[str] = Counter()
    for p in pages:
        counts.update({_norm_boiler(ln["text"]) for ln in _margin_lines(p)})
    return {t for t, n in counts.items() if n >= max(3, len(pages) // 2)}


_KV_RE = re.compile(r"^[A-Za-z][A-Za-z /().&-]{0,38}:\s*\S")


def _is_heading_text(text: str) -> bool:
    t = text.strip()
    letters = [c for c in t if c.isalpha()]
    return bool(letters) and len(t) <= 48 and ":" not in t and not re.search(r"\d", t) \
        and sum(c.isupper() for c in letters) / len(letters) >= 0.6


def _split_sentences(text: str, limit: int = PARAGRAPH_LIMIT) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    for sent in re.split(r"(?<=[.!?])\s+", text):
        if cur and len(cur) + len(sent) + 1 > limit:
            parts.append(cur)
            cur = sent
        else:
            cur = f"{cur} {sent}".strip()
    if cur:
        parts.append(cur)
    return parts


class ChunkBuilder:
    def __init__(self, filename: str, doc_type: str, pages: list[dict], data: dict):
        self.filename = filename
        self.doc_type = doc_type
        self.pages = sorted(pages, key=lambda p: p["page_no"])
        self.data = data
        self.chunks: list[Chunk] = []
        self.table_lines: set[str] = set()
        for t in data.get("tables", []):
            if t.get("header_line_id"):
                self.table_lines.add(t["header_line_id"])
            for r in t["rows"]:
                self.table_lines.update(r.get("line_ids", []))
        self.boiler = _boilerplate(self.pages)

    # ------------------------------------------------------------------ text lines
    def _content_lines(self, page: dict) -> list[list[dict]]:
        """Blocks of lines that are neither table rows nor running boilerplate."""
        out = []
        margin = {ln["id"] for ln in _margin_lines(page)}
        for b in page["layout"].get("blocks", []):
            lines = [dict(ln, block_id=b["id"]) for ln in b["lines"] if ln["id"] not in self.table_lines
                     and not (ln["id"] in margin and _norm_boiler(ln["text"]) in self.boiler)
                     and ln["text"].strip()]
            if lines:
                out.append(lines)
        return out

    def clauses(self) -> None:
        """Agreement chunking: one chunk per numbered (sub)clause, per page it occupies."""
        top: str | None = None
        sub: str | None = None
        body: list[dict] = []
        body_page: int | None = None
        clause_chunks: list[Chunk] = []

        def flush():
            nonlocal body
            if body and body_page is not None:
                text = " ".join(ln["text"] for ln in body)
                path = " > ".join(x for x in (top, sub) if x) or None
                clause_chunks.append(Chunk(
                    page_no=body_page, kind="clause" if path else "paragraph",
                    text=f"{sub or top or ''}\n{text}".strip() if path else text, section_path=path,
                    bbox=_union([ln["bbox"] for ln in body]),
                    anchors={"line_start": body[0]["id"], "line_end": body[-1]["id"],
                             "block_ids": sorted({ln["block_id"] for ln in body})}))
            body = []

        for page in self.pages:
            for block in self._content_lines(page):
                for ln in block:
                    h = section_heading(ln["text"])
                    if h:
                        flush()
                        level, heading = h
                        if level == 1:
                            top, sub = heading, None
                        else:
                            sub = heading
                        body_page = page["page_no"]
                        continue
                    if body and body_page != page["page_no"]:
                        flush()  # a clause continuing on the next page becomes a second chunk
                    body_page = page["page_no"]
                    body.append(ln)
        flush()
        # context: the enclosing top-level section's other clauses (bounded)
        by_top: dict[str, list[Chunk]] = {}
        for c in clause_chunks:
            by_top.setdefault((c.section_path or "").split(" > ")[0], []).append(c)
        for c in clause_chunks:
            key = (c.section_path or "").split(" > ")[0]
            siblings = [s.text for s in by_top.get(key, []) if s is not c]
            c.context_text = _bound(f"{key}\n" + "\n".join(siblings)) if key else None
        self.chunks.extend(clause_chunks)

    def blocks(self) -> None:
        """Generic chunking for non-agreement documents: field blocks and paragraphs."""
        for page in self.pages:
            heading: str | None = None
            for block in self._content_lines(page):
                texts = [ln["text"] for ln in block]
                if len(block) == 1 and _is_heading_text(texts[0]):
                    heading = texts[0]
                    continue
                kv = sum(1 for t in texts if _KV_RE.match(t))
                bbox = _union([ln["bbox"] for ln in block])
                anchors = {"line_start": block[0]["id"], "line_end": block[-1]["id"],
                           "block_ids": sorted({ln["block_id"] for ln in block})}
                if kv >= max(2, len(block) // 2):
                    body = "\n".join(texts)
                    self.chunks.append(Chunk(page["page_no"], "field_block",
                                             f"{heading}\n{body}" if heading else body,
                                             section_path=heading, context_text=_bound(body),
                                             bbox=bbox, anchors=anchors))
                else:
                    prose = " ".join(texts)
                    for part in _split_sentences(prose):
                        self.chunks.append(Chunk(page["page_no"], "paragraph", part, section_path=heading,
                                                 context_text=_bound(prose) if part != prose else None,
                                                 bbox=bbox, anchors=anchors))
                heading = None

    def table_rows(self) -> None:
        section_by_page: dict[int, str] = {}
        if self.doc_type == "agreement":
            for s in self.data.get("sections", []):
                if s.get("level", 1) == 1:
                    section_by_page.setdefault(s["page"], s["heading"])
        for ti, t in enumerate(self.data.get("tables", [])):
            header = t["header"]
            rows = t["rows"]
            path = section_by_page.get(t["page"]) or t.get("title")
            for ri, r in enumerate(rows):
                pairs = [f"{h}: {c}" for h, c in zip(header, r["cells"], strict=False) if c]
                if not pairs:
                    continue
                neighbours = [" | ".join(c or "" for c in rows[k]["cells"])
                              for k in (ri - 1, ri + 1) if 0 <= k < len(rows)]
                context = "Columns: " + " | ".join(header) + "\n" + "\n".join(neighbours)
                if t.get("title"):
                    context = f"{t['title']}\n{context}"
                self.chunks.append(Chunk(
                    page_no=r["source"]["page"], kind="table_row", text=" | ".join(pairs), section_path=path,
                    context_text=_bound(context), bbox=r["source"]["bbox"],
                    anchors={"table_index": ti, "row_index": ri, "line_ids": r.get("line_ids", [])}))

    def handwriting(self) -> None:
        for i, h in enumerate(self.data.get("handwriting", [])):
            src = h["source"]
            text = (f"Handwritten note: {h['text']}" if h["legible"]
                    else "Illegible handwritten mark (not transcribed; check the original image)")
            self.chunks.append(Chunk(src["page"], "handwriting", text, section_path="Handwritten annotations",
                                     context_text=f"confidence {h['confidence']:.2f}; read by {h.get('method', 'ocr')}",
                                     bbox=src["bbox"], anchors={"handwriting_index": i}))

    def document_digests(self) -> None:
        parties = self.data.get("parties", [])
        if parties:
            lines, first = [], None
            for p in parties:
                name = p["name"]["value"]
                gstin = p["gstin"]["value"]
                lines.append(f"{p['role'].replace('_', ' ').title()}: {name}"
                             + (f" (GSTIN {gstin})" if gstin else " (no GSTIN printed for this party)")
                             + (f"; trade name {p['attributes']['trade_name']} (alias)"
                                if p.get("attributes", {}).get("trade_name") else ""))
                first = first or p["name"]["source"]
            self.chunks.append(Chunk(first["page"] if first else 1, "parties", "\n".join(lines),
                                     section_path="Parties", bbox=None, anchors={}))
        inv = self.data.get("invoice")
        if not inv:
            return

        def v(f):
            return f["value"] if f else None

        tot = inv["totals"]
        label = "Credit note" if inv["is_credit_note"] else "Invoice"
        parts = [f"{label} {v(inv['invoice_number']) or '(number not found)'}"]
        if v(inv["date"]):
            parts.append(f"dated {v(inv['date'])}")
        if v(inv["vendor"]):
            parts.append(f"from {v(inv['vendor'])}")
        if v(inv["bill_to"]):
            parts.append(f"billed to {v(inv['bill_to'])}")
        cur = v(inv["currency"]) or ""
        money = []
        labels = (("subtotal", "Subtotal / net taxable value"), ("tax", "Tax"), ("total", "Amount due (as printed)"))
        for key, name in labels:
            if v(tot[key]) is not None:
                money.append(f"{name}: {cur} {v(tot[key]):,.2f}".replace("  ", " "))
            else:
                money.append(f"{name}: not printed")
        for c in tot["other_charges"]:
            money.append(f"{c['label']}: {cur} {c['amount']['value']:,.2f}")
        if v(inv["original_invoice_ref"]):
            money.append(f"Original invoice: {v(inv['original_invoice_ref'])}")
        money.append(f"{len(inv['line_items'])} line items")
        src = tot["total"]["source"] or inv["invoice_number"]["source"]
        self.chunks.append(Chunk(src["page"] if src else 1, "invoice_summary",
                                 " ".join(parts) + ".\n" + "\n".join(money), section_path="Invoice summary",
                                 bbox=src["bbox"] if src else None, anchors={}))
        rec = inv["reconciliation"]
        status = {"match": "Totals reconcile", "mismatch": "Totals DO NOT reconcile",
                  "insufficient_data": "Totals could not be fully reconciled"}[rec["status"]]
        text = f"{status}." + (f" Difference: {rec['difference']:,.2f}." if rec.get("difference") else "") \
            + "\n" + "\n".join(rec["checks"])
        self.chunks.append(Chunk(src["page"] if src else 1, "reconciliation", text, section_path="Reconciliation",
                                 bbox=src["bbox"] if src else None, anchors={}))

    def build(self) -> list[Chunk]:
        if self.doc_type == "agreement":
            self.clauses()
        else:
            self.blocks()
        self.table_rows()
        self.handwriting()
        self.document_digests()
        return [c for c in self.chunks if c.text.strip()]


def build_chunks(filename: str, doc_type: str, pages: list[dict], data: dict) -> list[Chunk]:
    """``pages``: [{page_no, layout, transcription}] as stored in ``document_pages``."""
    return ChunkBuilder(filename, doc_type, pages, data).build()


def build_facts(data: dict) -> list[dict]:
    """One fact per party role with name/GSTIN exactly as extracted (never cross-filled)."""
    facts = []
    for p in data.get("parties", []):
        name, gstin = p["name"], p["gstin"]
        src = name.get("source") or gstin.get("source")
        if not src or (name["value"] is None and gstin["value"] is None):
            continue
        attrs = {k: v for k, v in p.get("attributes", {}).items()}
        if gstin.get("source"):
            attrs["gstin_source"] = gstin["source"]
            attrs["gstin_format_valid"] = gstin.get("format_valid")
        facts.append({"role": p["role"], "name": name["value"], "gstin": gstin["value"],
                      "page_no": src["page"], "bbox": src["bbox"], "anchor_text": src["anchor"],
                      "attributes": attrs})
    return facts
