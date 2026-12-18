"""Table detection on reconstructed lines (works for text-layer and OCR pages alike).

A table starts at a *header line*: >= 3 cells, all non-numeric labels, followed by lines that
align with those columns. Column ranges are derived from header cell positions (boundaries at
the middle of the gaps between header cells), so each data word is mapped to the column under
which it sits and the header -> cell mapping is preserved. Wrapped text in a single text
column is appended to the previous row. Summary lines ("Subtotal", "Amount due"...) end a table.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field

from app.extraction.models import BBox, Line, Word, union_bbox
from app.extraction.values import parse_amount, parse_percent

SUMMARY_LABEL_RE = re.compile(
    r"^\s*(page\s+)?(sub\s*-?\s*total|total|grand total|net (taxable|amount|value)|amount due|"
    r"balance due|igst|cgst|sgst|utgst|gst\b|tax\b|tax and|handling|freight|shipping|discount|"
    r"round(ing)?\s*off|printed total|records \d+ to|less:|add:)",
    re.I,
)


@dataclass
class TableRow:
    cells: list[str | None]
    cell_words: list[list[Word]]
    line_ids: list[str]

    @property
    def words(self) -> list[Word]:
        return [w for ws in self.cell_words for w in ws]

    def bbox(self) -> BBox:
        return union_bbox(self.words)

    def cell_conf(self, i: int) -> float:
        ws = self.cell_words[i]
        return sum(w.conf for w in ws) / len(ws) if ws else 0.0

    def cell_bbox(self, i: int) -> BBox | None:
        ws = self.cell_words[i]
        return union_bbox(ws) if ws else None

    def anchor(self) -> str:
        return " | ".join(c for c in self.cells if c)


@dataclass
class Table:
    page_no: int
    header: list[str]
    header_line_id: str
    header_bbox: BBox
    rows: list[TableRow] = field(default_factory=list)
    title: str | None = None
    continued_from_previous_page: bool = False

    def bbox(self) -> BBox:
        items = [self.header_bbox] + [r.bbox() for r in self.rows]
        return (min(b[0] for b in items), min(b[1] for b in items),
                max(b[2] for b in items), max(b[3] for b in items))

    @property
    def header_key(self) -> str:
        return "|".join(normalise_label(h) for h in self.header)

    def col(self, *patterns: str) -> int | None:
        """Index of the first column whose header matches one of the regex patterns."""
        for pat in patterns:
            for i, h in enumerate(self.header):
                if re.search(pat, h, re.I):
                    return i
        return None


def normalise_label(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


_SERIAL_HEADER = re.compile(r"^\s*(#|no\.?|sr\.?\s*no\.?|s\.?\s*no\.?|sl\.?\s*no\.?)\s*$", re.I)


def _is_numericish(text: str) -> bool:
    t = text.strip()
    return parse_amount(t) is not None or parse_percent(t) is not None or bool(re.fullmatch(r"[\d,.%/:-]+", t))


def is_header_line(line: Line) -> bool:
    cells = line.cells
    if len(cells) < 3:
        return False
    if any(_is_numericish(c.text) for c in cells):
        return False
    if any(len(c.words) > 5 for c in cells):
        return False
    if SUMMARY_LABEL_RE.match(line.plain):
        return False
    for c in cells:  # every header cell must read as a label
        chars = c.text.replace(" ", "")
        if _SERIAL_HEADER.match(c.text):
            continue
        if sum(ch.isalpha() for ch in chars) < 0.6 * len(chars):
            return False
    return True


def _is_noise(line: Line) -> bool:
    text = line.plain.strip()
    return len(text) <= 2 or all(w.conf < 0.3 for w in line.words)


class _Columns:
    def __init__(self, header_cells):
        self.spans = [(c.x0, c.x1) for c in header_cells]
        self.bounds: list[tuple[float, float]] = []
        for i, (x0, x1) in enumerate(self.spans):
            left = -1e9 if i == 0 else (self.spans[i - 1][1] + x0) / 2
            right = 1e9 if i == len(self.spans) - 1 else (x1 + self.spans[i + 1][0]) / 2
            self.bounds.append((left, right))

    def index_cell(self, cell) -> int:
        """Column with the largest horizontal overlap (ties/no overlap: by centre)."""
        best, best_ov = None, 0.0
        for i, (a, b) in enumerate(self.bounds):
            ov = min(b, cell.x1) - max(a, cell.x0)
            if ov > best_ov:
                best, best_ov = i, ov
        if best is None:
            mid = (cell.x0 + cell.x1) / 2
            return next((i for i, (a, b) in enumerate(self.bounds) if a <= mid < b), len(self.bounds) - 1)
        return best

    def index(self, w: Word) -> int:
        for i, (a, b) in enumerate(self.bounds):
            if a <= w.cx < b:
                return i
        return len(self.bounds) - 1


def detect_tables(lines: list[Line], page_no: int) -> tuple[list[Table], set[str]]:
    """Return tables found on a page and the ids of lines consumed by them."""
    tables: list[Table] = []
    used: set[str] = set()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not is_header_line(line) or i + 1 >= len(lines):
            i += 1
            continue
        cols = _Columns(line.cells)
        table = Table(page_no=page_no, header=[c.text for c in line.cells], header_line_id=line.id,
                      header_bbox=line.bbox())
        if i > 0 and len(lines[i - 1].plain) <= 80 and len(lines[i - 1].cells) <= 2 \
                and lines[i - 1].bbox()[3] > line.bbox()[1] - 4 * statistics.median(w.h for w in line.words):
            table.title = lines[i - 1].plain
        text_cols = set()
        pitch: list[float] = []
        last_y = line.bbox()[3]
        j = i + 1
        while j < len(lines):
            ln = lines[j]
            if SUMMARY_LABEL_RE.match(ln.plain):
                break
            if is_header_line(ln):
                if normalise_label(ln.text) == normalise_label(" | ".join(table.header)):
                    j += 1  # header repeated inside the same page
                    continue
                if not text_cols or len(text_cols) < len(cols.spans) - 1:
                    break  # a numeric table ends where a new label row starts
                # all-text tables (registers of remarks, control lists): label-like rows are data
            if _is_noise(ln):  # OCR speck / ruling artefact between rows
                j += 1
                continue
            h = statistics.median(w.h for w in ln.words)
            gap = ln.bbox()[1] - last_y
            max_gap = max(3.5 * h, 2.5 * statistics.median(pitch)) if pitch else 4.5 * h
            if gap > max_gap:
                break
            slots: list[list[Word]] = [[] for _ in cols.spans]
            for cell in ln.cells:  # whole cells, so a multi-word value never straddles columns
                slots[cols.index_cell(cell)].extend(cell.words)
            filled = [k for k, s in enumerate(slots) if s]
            if len(filled) >= 2 and len(ln.cells) >= 2:
                row = TableRow(cells=[" ".join(w.text for w in s) or None for s in slots],
                               cell_words=slots, line_ids=[ln.id])
                for k in filled:
                    if not _is_numericish(row.cells[k] or ""):
                        text_cols.add(k)
                if table.rows:
                    pitch.append(ln.bbox()[1] - table.rows[-1].bbox()[1])
                table.rows.append(row)
            elif len(filled) == 1 and table.rows and filled[0] in text_cols and gap <= 0.9 * h \
                    and ln.bbox()[2] <= cols.bounds[filled[0]][1]:
                # tightly spaced wrapped continuation of a text cell
                prev = table.rows[-1]
                k = filled[0]
                prev.cell_words[k] = prev.cell_words[k] + slots[k]
                prev.cells[k] = " ".join(w.text for w in prev.cell_words[k])
                prev.line_ids.append(ln.id)
            else:
                break
            last_y = ln.bbox()[3]
            j += 1
        if len(table.rows) >= 1:
            tables.append(table)
            used.add(line.id)
            for r in table.rows:
                used.update(r.line_ids)
            i = j
        else:
            i += 1
    return tables, used


def link_continuations(tables_by_page: list[list[Table]]) -> None:
    """Mark a page's first table as continuing the previous page's last table (same header)."""
    prev: Table | None = None
    for page_tables in tables_by_page:
        if page_tables and prev is not None and page_tables[0].header_key == prev.header_key:
            page_tables[0].continued_from_previous_page = True
        prev = page_tables[-1] if page_tables else None


def table_json(t: Table, document_id: str) -> dict:
    from app.extraction.models import source

    return {
        "page": t.page_no,
        "bbox": [round(v, 2) for v in t.bbox()],
        "title": t.title,
        "header": t.header,
        "header_line_id": t.header_line_id,
        "rows": [{"cells": r.cells, "source": source(document_id, t.page_no, r.bbox(), r.anchor()),
                  "line_ids": r.line_ids}
                 for r in t.rows],
        "continued_from_previous_page": t.continued_from_previous_page,
    }
