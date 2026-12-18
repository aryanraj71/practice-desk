"""Data structures shared by the extraction layer.

The extraction layer is pure: it never touches the database or object storage. Geometry is
always expressed in the *page coordinate space* (PDF points for PDF pages, pixels of the
rotation-normalised image for PNG/JPEG uploads), which is what the API and the frontend
overlay use.

JSON-facing helpers (``field``, ``source``, ``warning``) build the plain dicts described in
CONTRACT section 3 so that every value carries its evidence.
"""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dc_field
from typing import Any

EXTRACTOR_VERSION = "1.0"
SCHEMA_VERSION = "1.0"

BBox = tuple[float, float, float, float]


# --------------------------------------------------------------------------- geometry
@dataclass(slots=True)
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = 1.0          # 0..1 (1.0 for text-layer words)
    hand: bool = False         # written in a different (handwriting) ink

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    def bbox(self) -> BBox:
        return (self.x0, self.y0, self.x1, self.y1)


def union_bbox(items) -> BBox:
    xs0, ys0, xs1, ys1 = zip(*[(i.x0, i.y0, i.x1, i.y1) for i in items], strict=True)
    return (min(xs0), min(ys0), max(xs1), max(ys1))


@dataclass(slots=True)
class Cell:
    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return min(w.x0 for w in self.words)

    @property
    def x1(self) -> float:
        return max(w.x1 for w in self.words)

    def bbox(self) -> BBox:
        return union_bbox(self.words)


@dataclass(slots=True)
class Line:
    id: str
    words: list[Word]
    cells: list[Cell]
    page_no: int

    @property
    def text(self) -> str:
        # Wide gaps (table cells) are rendered as " | " so a row stays readable in the
        # transcription; ordinary prose keeps single spaces.
        if len(self.cells) >= 3:
            return " | ".join(c.text for c in self.cells)
        return " ".join(c.text for c in self.cells)

    @property
    def plain(self) -> str:
        return " ".join(w.text for w in self.words)

    def bbox(self) -> BBox:
        return union_bbox(self.words)

    @property
    def conf(self) -> float:
        return sum(w.conf for w in self.words) / len(self.words)


@dataclass(slots=True)
class Block:
    id: str
    lines: list[Line]

    def bbox(self) -> BBox:
        return union_bbox([w for ln in self.lines for w in ln.words])

    @property
    def text(self) -> str:
        return "\n".join(ln.text for ln in self.lines)


@dataclass(slots=True)
class HandwritingRegion:
    bbox: BBox
    text: str | None
    legible: bool
    confidence: float
    method: str  # "ocr" | "vision"
    overlaps_print: bool = False  # pen strokes cross printed text: reading is less reliable


@dataclass(slots=True)
class PageResult:
    page_no: int
    width: float
    height: float
    rotation: int
    source: str                       # text_layer | ocr | mixed | vision
    ocr_confidence: float | None
    blocks: list[Block]
    image_png: bytes
    handwriting: list[HandwritingRegion] = dc_field(default_factory=list)
    route_reason: str = ""

    @property
    def lines(self) -> list[Line]:
        return [ln for b in self.blocks for ln in b.lines]

    @property
    def transcription(self) -> str:
        return "\n\n".join(b.text for b in self.blocks)

    def layout_json(self) -> dict[str, Any]:
        """Full geometry for the page viewer: blocks -> lines -> cells/words with bboxes."""
        def r(b: BBox) -> list[float]:
            return [round(v, 2) for v in b]

        return {
            "route": self.source,
            "route_reason": self.route_reason,
            "blocks": [
                {
                    "id": b.id,
                    "bbox": r(b.bbox()),
                    "lines": [
                        {
                            "id": ln.id,
                            "text": ln.text,
                            "bbox": r(ln.bbox()),
                            "cells": [{"text": c.text, "bbox": r(c.bbox())} for c in ln.cells],
                            # compact word tuples: [x0, y0, x1, y1, text, conf, hand]
                            "words": [[*r(w.bbox()), w.text, round(w.conf, 3), int(w.hand)]
                                      for w in ln.words],
                        }
                        for ln in b.lines
                    ],
                }
                for b in self.blocks
            ],
            "handwriting": [
                {"bbox": r(h.bbox), "text": h.text, "legible": h.legible,
                 "confidence": round(h.confidence, 3), "method": h.method,
                 "overlaps_print": h.overlaps_print}
                for h in self.handwriting
            ],
        }


@dataclass(slots=True)
class ExtractionOutput:
    document_id: str
    pages: list[PageResult]
    doc_type: str
    data: dict[str, Any]
    warnings: list[dict[str, Any]]
    extractor_version: str = EXTRACTOR_VERSION
    schema_version: str = SCHEMA_VERSION


# --------------------------------------------------------------------------- JSON helpers
def source(document_id: str, page: int, bbox: BBox | None = None,
           anchor: str | None = None) -> dict[str, Any]:
    return {
        "document_id": str(document_id),
        "page": int(page),
        "bbox": [round(v, 2) for v in bbox] if bbox else None,
        "anchor": anchor[:300] if anchor else None,
    }


def field(value: Any = None, *, raw: str | None = None, status: str | None = None,
          confidence: float = 0.0, src: dict | None = None) -> dict[str, Any]:
    """A typed value with its evidence. ``status`` defaults to present/missing by value."""
    if status is None:
        status = "present" if value is not None else "missing"
    return {
        "value": value,
        "raw": raw,
        "status": status,
        "confidence": round(float(confidence), 3) if status != "missing" else 0.0,
        "source": src,
    }


def missing() -> dict[str, Any]:
    return field(None, status="missing")


def warning(code: str, severity: str, message: str, src: dict | None = None) -> dict[str, Any]:
    return {"code": code, "severity": severity, "message": message, "source": src}
