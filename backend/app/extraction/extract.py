"""Document extraction entry point: input validation, per-page routing, structured parsing.

Routing is decided *per page* and recorded on the page (``source`` + ``route_reason``):

* ``text_layer`` - the PDF page carries enough embedded text: words + exact geometry come
  from PyMuPDF, no OCR.
* ``ocr``        - scans, photos, image-only PDF pages: OpenCV normalisation (orientation,
  deskew, denoise, reverse-video) then Tesseract.
* ``mixed``      - a text layer plus large embedded images: text-layer words are kept and
  OCR words are added only where the text layer has nothing.

Handwriting (coloured-ink) regions are detected on raster pages and transcribed via the
optional vision model or ink-only OCR; illegible regions are flagged, never guessed.
"""
from __future__ import annotations

import io
import logging
import time

import cv2
import fitz  # PyMuPDF
import numpy as np
from PIL import Image

from app.config import Settings, get_settings
from app.extraction import handwriting as hw
from app.extraction.documents import classify, register_checks, sections, title_field
from app.extraction.fields import all_lines
from app.extraction.invoice import InvoiceParser, is_item_table
from app.extraction.layout import build_blocks
from app.extraction.models import ExtractionOutput, PageResult, Word, missing, source, warning
from app.extraction.ocr import MIN_OCR_SIDE, normalise, ocr_words
from app.extraction.parties import extract_parties
from app.extraction.tables import detect_tables, link_continuations, table_json

log = logging.getLogger("pd.extraction")

_MIN_TEXT_LAYER_CHARS = 40
_MIXED_IMAGE_COVERAGE = 0.25
_DISPLAY_MAX_SIDE = 1700
_DISPLAY_DPI = 144
_MAX_NOTE_WARNINGS_PER_PAGE = 3


class ExtractionError(Exception):
    """Raised for inputs that cannot be processed. ``permanent`` errors are never retried."""

    def __init__(self, code: str, message: str, *, permanent: bool = True):
        super().__init__(message)
        self.code = code
        self.message = message
        self.permanent = permanent


def sniff_type(data: bytes) -> str:
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    raise ExtractionError("unsupported_type", "File is not a PDF, PNG or JPEG.")


# ----------------------------------------------------------------------------- raster pages
def _png(color: np.ndarray) -> bytes:
    scale = _DISPLAY_MAX_SIDE / max(color.shape[:2])
    if scale < 1:
        color = cv2.resize(color, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".png", color, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    if not ok:
        raise ExtractionError("render_failed", "Could not encode page image.", permanent=False)
    return buf.tobytes()


def _run_tesseract(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except RuntimeError as exc:  # pytesseract signals timeouts with RuntimeError
        raise ExtractionError("ocr_timeout", "OCR exceeded the per-page time limit.", permanent=False) from exc


class _RasterResult:
    def __init__(self, words, regions, rotation, color, size):
        self.words = words
        self.regions = regions
        self.rotation = rotation
        self.color = color
        self.size = size  # (w, h) of normalised image in pixels


def _ocr_raster(color: np.ndarray, settings: Settings, budget: hw.VisionBudget) -> _RasterResult:
    """OCR one raster page. Returned geometry is in pixels of the normalised *input* image."""
    timeout = settings.ocr_page_timeout_seconds
    up = 1.0
    if max(color.shape[:2]) < MIN_OCR_SIDE:
        # low-resolution scans/photos: enlarge first so every later step sees legible glyphs
        up = min(2.5, MIN_OCR_SIDE / max(color.shape[:2]))
        color = cv2.resize(color, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
    norm = _run_tesseract(normalise, color, timeout)
    words = _run_tesseract(ocr_words, norm.gray, timeout)
    mask = hw.ink_mask(norm.color)
    hw.mark_hand_words(words, mask)
    boxes = hw.find_regions(mask, norm.color)
    regions = _run_tesseract(hw.transcribe_regions, norm.color, mask, boxes, budget, timeout)
    regions = [r for r in regions if not _is_coloured_print(r, words)]
    printed = [w for w in words if not w.hand and w.conf >= 0.6]
    for r in regions:
        x0, y0, x1, y1 = r.bbox
        if any(min(x1, w.x1) > max(x0, w.x0) and min(y1, w.y1) > max(y0, w.y0) for w in printed):
            r.overlaps_print = True
            r.confidence *= 0.6
    h, w = norm.gray.shape
    if up != 1.0:
        words = _scale_words(words, 1 / up)
        regions = _scale_regions(regions, 1 / up)
    return _RasterResult(words, regions, norm.rotation, norm.color, (round(w / up), round(h / up)))


def _is_coloured_print(region, words: list[Word]) -> bool:
    """Coloured *printed* labels (e.g. slate-blue footers) pass the ink test; they read as
    confident, multi-word ALL-CAPS text, which pen annotations practically never are."""
    x0, y0, x1, y1 = region.bbox
    inside = [w for w in words if x0 <= w.cx <= x1 and y0 <= w.cy <= y1]
    letters = "".join(ch for w in inside for ch in w.text if ch.isalpha())
    return (len(inside) >= 3 and letters.isupper() and len(letters) >= 8
            and sum(w.conf for w in inside) / len(inside) >= 0.9)


def _scale_words(words: list[Word], f: float) -> list[Word]:
    return [Word(w.text, w.x0 * f, w.y0 * f, w.x1 * f, w.y1 * f, w.conf, w.hand) for w in words]


def _scale_regions(regions, f: float):
    for r in regions:
        r.bbox = tuple(v * f for v in r.bbox)
    return regions


def _ocr_conf(words: list[Word]) -> float | None:
    printed = [w.conf for w in words if not w.hand] or [w.conf for w in words]
    return round(sum(printed) / len(printed), 3) if printed else None


# ----------------------------------------------------------------------------- PDF pages
def _pdf_page(page: fitz.Page, page_no: int, settings: Settings, budget: hw.VisionBudget) -> PageResult:
    rect = page.rect
    raw_words = [w for w in page.get_text("words") if w[4].strip()]
    text_chars = sum(len(w[4]) for w in raw_words)
    area = max(1.0, rect.width * rect.height)
    covered = 0.0
    for info in page.get_image_info():
        r = fitz.Rect(info["bbox"]) & rect
        covered += max(0.0, r.width * r.height)
    coverage = min(1.0, covered / area)
    tl_words = [Word(w[4], w[0], w[1], w[2], w[3]) for w in raw_words]

    if text_chars >= _MIN_TEXT_LAYER_CHARS and coverage < _MIXED_IMAGE_COVERAGE:
        blocks = build_blocks(tl_words, page_no, rect.width)
        png = page.get_pixmap(dpi=_DISPLAY_DPI).tobytes("png")
        return PageResult(page_no, rect.width, rect.height, 0, "text_layer", None, blocks, png,
                          route_reason=f"text layer with {text_chars} characters")

    dpi = settings.ocr_dpi
    pix = page.get_pixmap(dpi=dpi)
    arr = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)
    color = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR if pix.n == 3 else cv2.COLOR_RGBA2BGR)
    res = _ocr_raster(color, settings, budget)
    f = 72.0 / dpi
    ocr_w = _scale_words(res.words, f)
    regions = _scale_regions(res.regions, f)
    width, height = (rect.height, rect.width) if res.rotation in (90, 270) else (rect.width, rect.height)

    if text_chars >= _MIN_TEXT_LAYER_CHARS and res.rotation == 0:
        # mixed: keep exact text-layer words; add OCR words only where no text exists
        def overlaps(w: Word) -> bool:
            return any(min(w.x1, t.x1) > max(w.x0, t.x0) and min(w.y1, t.y1) > max(w.y0, t.y0) for t in tl_words)

        words = tl_words + [w for w in ocr_w if not overlaps(w)]
        src, reason = "mixed", f"text layer plus images covering {coverage:.0%} of the page"
    else:
        words = ocr_w
        src = "ocr"
        reason = "no usable text layer" if text_chars < _MIN_TEXT_LAYER_CHARS else "rotated scan"
    blocks = build_blocks(words, page_no, width)
    return PageResult(page_no, width, height, res.rotation, src, _ocr_conf(ocr_w), blocks, _png(res.color),
                      handwriting=regions, route_reason=reason)


def _open_pdf(data: bytes, settings: Settings) -> fitz.Document:
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ExtractionError("corrupt_file", "The PDF is damaged and cannot be opened.") from exc
    if doc.needs_pass or doc.is_encrypted:
        raise ExtractionError("encrypted_pdf", "The PDF is password-protected.")
    if doc.page_count < 1:
        raise ExtractionError("corrupt_file", "The PDF has no readable pages.")
    if doc.page_count > settings.max_pdf_pages:
        raise ExtractionError("too_many_pages",
                              f"The PDF has {doc.page_count} pages (limit {settings.max_pdf_pages}).")
    return doc


def _decode_image(data: bytes, settings: Settings) -> np.ndarray:
    try:
        with Image.open(io.BytesIO(data)) as im:  # header only: cheap size check before decoding
            w, h = im.size
    except Exception as exc:
        raise ExtractionError("corrupt_file", "The image is damaged and cannot be opened.") from exc
    if w * h > settings.max_image_pixels:
        raise ExtractionError("image_too_large", f"Image is {w}x{h} pixels (limit {settings.max_image_pixels}).")
    color = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if color is None:
        raise ExtractionError("corrupt_file", "The image is damaged and cannot be decoded.")
    return color


# ----------------------------------------------------------------------------- assembly
def extract_document(document_id: str, data: bytes, mime_type: str | None = None,
                     filename: str | None = None, settings: Settings | None = None) -> ExtractionOutput:
    """Extract pages, structure and evidence-linked fields from one uploaded file.

    ``mime_type``/``filename`` are informational only: the type is decided by magic bytes.
    Raises ``ExtractionError`` (``corrupt_file``, ``encrypted_pdf``, ``too_many_pages``,
    ``image_too_large``, ``unsupported_type`` permanent; ``ocr_timeout`` transient).
    """
    settings = settings or get_settings()
    document_id = str(document_id)
    started = time.monotonic()
    kind = sniff_type(data)
    budget = hw.VisionBudget(remaining=settings.llm_max_calls_per_document, enabled=settings.vision_enabled)
    pages: list[PageResult] = []

    if kind == "pdf":
        doc = _open_pdf(data, settings)
        try:
            for i in range(doc.page_count):
                try:
                    page = doc.load_page(i)
                except Exception as exc:
                    raise ExtractionError("corrupt_file", f"Page {i + 1} of the PDF is damaged.") from exc
                pages.append(_pdf_page(page, i + 1, settings, budget))
        finally:
            doc.close()
    else:
        color = _decode_image(data, settings)
        res = _ocr_raster(color, settings, budget)
        w, h = res.size
        pages.append(PageResult(1, float(w), float(h), res.rotation, "ocr", _ocr_conf(res.words),
                                build_blocks(res.words, 1, w), _png(res.color), handwriting=res.regions,
                                route_reason=f"{kind} image"))

    out = assemble(document_id, pages, budget)
    log.info("extracted document=%s pages=%d type=%s routes=%s in %.1fs", document_id, len(pages),
             out.doc_type, ",".join(p.source for p in pages), time.monotonic() - started)
    return out


def assemble(document_id: str, pages: list[PageResult], budget: hw.VisionBudget) -> ExtractionOutput:
    warnings: list[dict] = []
    lines = all_lines(pages)

    tables_by_page = [detect_tables(p.lines, p.page_no)[0] for p in pages]
    link_continuations(tables_by_page)
    tables = [t for pt in tables_by_page for t in pt]

    title = title_field(lines, document_id)
    doc_type, reason = classify(lines, tables, title["value"])
    parties = extract_parties(lines, document_id)

    data: dict = {
        "doc_type": doc_type,
        "classification_reason": reason,
        "title": title,
        "invoice": None,
        "parties": parties,
        "tables": [table_json(t, document_id) for t in tables],
        "handwriting": [],
        "sections": [],
    }

    for p in pages:
        if p.rotation:
            warnings.append(warning("rotation_corrected", "info",
                                    f"Page {p.page_no} was rotated {p.rotation} degrees clockwise to read it.",
                                    source(document_id, p.page_no)))
        if p.ocr_confidence is not None and p.ocr_confidence < 0.75:
            warnings.append(warning("low_ocr_confidence", "warning",
                                    f"Page {p.page_no} OCR confidence is {p.ocr_confidence:.0%}; verify values.",
                                    source(document_id, p.page_no)))
    for t in tables:
        if t.continued_from_previous_page:
            warnings.append(warning("table_continues", "info",
                                    f"Table on page {t.page_no} continues from page {t.page_no - 1} "
                                    "(header repeated).", source(document_id, t.page_no, t.header_bbox)))

    if doc_type in ("invoice", "credit_note") or (doc_type == "other" and any(is_item_table(t) for t in tables)):
        is_cn = doc_type == "credit_note"
        role = {p["role"]: p for p in parties}
        parser = InvoiceParser(document_id, lines, tables, is_cn)
        inv = parser.parse(bill_to=role["buyer"]["name"] if "buyer" in role else missing())
        inv["vendor"] = role["seller"]["name"] if "seller" in role else missing()
        data["invoice"] = inv
        warnings.extend(parser.warnings)
        if is_cn:
            ref = inv["original_invoice_ref"]["value"]
            warnings.append(warning("credit_note", "info",
                                    "Credit note: amounts are negative adjustments"
                                    + (f" against original invoice {ref}." if ref
                                       else "; original invoice not stated."),
                                    inv["original_invoice_ref"]["source"]))
    if doc_type == "agreement":
        data["sections"] = sections(lines, document_id)
    if doc_type == "gst_register":
        warnings.extend(register_checks(lines, tables, document_id))

    regions = 0
    for p in pages:
        legible = [r for r in p.handwriting if r.legible]
        if len(legible) > _MAX_NOTE_WARNINGS_PER_PAGE:
            # a handwritten form/register: one review item for the page instead of one per cell
            warnings.append(warning("handwritten_note", "review",
                                    f"Page {p.page_no} is largely handwritten ({len(legible)} handwritten "
                                    "entries read by OCR); verify entries against the image.",
                                    source(document_id, p.page_no)))
        for r in p.handwriting:
            regions += 1
            src = source(document_id, p.page_no, r.bbox, r.text)
            data["handwriting"].append({"text": r.text, "legible": r.legible,
                                        "confidence": round(r.confidence, 3), "method": r.method,
                                        "overlaps_print": r.overlaps_print, "source": src})
            if r.legible and len(legible) > _MAX_NOTE_WARNINGS_PER_PAGE:
                continue
            if r.legible:
                caveat = " It overlaps printed text; verify the reading." if r.overlaps_print else ""
                warnings.append(warning("handwritten_note", "review",
                                        f"Handwritten annotation on page {p.page_no}: \"{r.text}\" "
                                        f"(read by {r.method}, confidence {r.confidence:.0%}).{caveat}", src))
            else:
                warnings.append(warning("illegible_region", "review",
                                        f"Handwritten mark on page {p.page_no} could not be read reliably; "
                                        "it was not transcribed. Check the original.", src))
    if regions and (not budget.enabled or budget.unavailable):
        warnings.append(warning("vision_unavailable", "info",
                                "No vision model was available; handwriting was read with OCR only and "
                                "uncertain marks were flagged for review.", None))
    return ExtractionOutput(document_id=document_id, pages=pages, doc_type=doc_type, data=data, warnings=warnings)
