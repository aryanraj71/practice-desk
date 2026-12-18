"""Shared helpers for label-based field extraction over reconstructed lines."""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.extraction.models import BBox, Line, PageResult, Word, union_bbox


@dataclass(slots=True)
class LineRef:
    """A line together with the page it belongs to (reading order across the document)."""
    page: PageResult
    line: Line

    @property
    def page_no(self) -> int:
        return self.page.page_no

    @property
    def ocr(self) -> bool:
        return self.page.source != "text_layer"


@dataclass(slots=True)
class KeyValue:
    label: str
    value: str
    value_words: list[Word]
    ref: LineRef

    def value_bbox(self) -> BBox:
        return union_bbox(self.value_words) if self.value_words else self.ref.line.bbox()

    @property
    def conf(self) -> float:
        ws = self.value_words or self.ref.line.words
        return sum(w.conf for w in ws) / len(ws)


def all_lines(pages: list[PageResult]) -> list[LineRef]:
    return [LineRef(p, ln) for p in pages for ln in p.lines]


def key_value(ref: LineRef) -> KeyValue | None:
    """Split ``Label: value`` lines. The label must be short and start with a letter."""
    words = ref.line.words
    for i, w in enumerate(words):
        if w.text.endswith(":") or (":" in w.text and not re.search(r"\d:\d", w.text)):
            head, _, tail = w.text.partition(":")
            label = " ".join([x.text for x in words[:i]] + [head]).strip()
            if not label or len(label) > 40 or not label[0].isalpha():
                return None
            value_words = ([Word(tail, w.x0, w.y0, w.x1, w.y1, w.conf, w.hand)] if tail.strip() else []) \
                + words[i + 1:]
            value = " ".join(x.text for x in value_words).strip()
            if not value:
                return None
            return KeyValue(label=label, value=value, value_words=value_words, ref=ref)
    return None


_HEADING_ROLE = [
    ("consignee", re.compile(r"\b(ship(ped)?\s+to|consignee|deliver(y)?\s+to)\b", re.I)),
    ("buyer", re.compile(r"\b(bill(ed)?\s+to|buyer|sold\s+to|customer|recipient)\b", re.I)),
    ("seller", re.compile(r"\b(supplier|seller|vendor|billed\s+from|sold\s+by)\b", re.I)),
    ("gst_registrant", re.compile(r"\b(registrant|taxpayer)\b", re.I)),
]


def is_heading(line: Line) -> bool:
    """Short label-like line without a ``key: value`` payload (``BUYER / BILL TO``)."""
    text = line.plain.strip()
    if not text or len(text) > 48 or len(line.words) > 6:
        return False
    if re.search(r":\s*\S", text) or re.search(r"\d", text):
        return False
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(c.isupper() for c in letters) / len(letters) >= 0.6


def heading_role(line: Line) -> str | None:
    if not is_heading(line):
        return None
    for role, pat in _HEADING_ROLE:
        if pat.search(line.plain):
            return role
    return None
