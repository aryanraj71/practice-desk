"""Handwriting / annotation detection and transcription.

Detection is ink based: printed text on business documents is near-neutral (black/grey),
whereas pen annotations are usually coloured ink (blue/violet/red/green). Pixels that are
saturated, not dark-filled (header bars) and form thin strokes are grouped into regions.

Each region is transcribed in priority order:

1. vision model (if configured and within the per-document call budget) with a strict
   "transcribe only, answer ILLEGIBLE if unsure" prompt;
2. an *ink-only* re-OCR: printed pixels are removed so overlapping print does not pollute
   the reading, then Tesseract reads the crop.

A region is only reported as legible when the reading is confident and well-formed;
otherwise ``legible=False`` and ``text=None`` - the system never guesses.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import cv2
import numpy as np
import pytesseract

from app import llm
from app.extraction.models import HandwritingRegion, Word

log = logging.getLogger("pd.extraction.handwriting")

VISION_PROMPT = (
    "You are transcribing a cropped region of a scanned business document. Transcribe the "
    "handwritten text exactly as written, character for character. Do not correct, complete, "
    "interpret or summarise. If any part is not clearly readable, or the mark is a scribble, "
    "signature or struck-out text, answer exactly ILLEGIBLE. Output only the transcription."
)

_MIN_LEGIBLE_CONF = 0.50
_LOW_CONF_TEXT = 0.30
_MIN_REGION_SATURATION = 44
_STRICT_SATURATION = 55
# Tesseract is not a handwriting model: its own confidence on pen strokes is optimistic,
# so OCR readings of handwriting are discounted and always routed to review.
_OCR_HANDWRITING_DISCOUNT = 0.8


@dataclass
class VisionBudget:
    """Per-document cap on vision calls (``llm_max_calls_per_document``)."""
    remaining: int
    enabled: bool
    used: int = 0
    unavailable: bool = False

    def take(self) -> bool:
        if not self.enabled or self.remaining <= 0:
            return False
        self.remaining -= 1
        self.used += 1
        return True


def ink_mask(color: np.ndarray) -> np.ndarray:
    """Binary mask (uint8 0/1) of coloured pen-ink strokes."""
    hsv = cv2.cvtColor(color, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    coloured = (s >= 40) & (v >= 100) & (v <= 235)
    # blue/violet (most common pen inks), red and green inks
    hue_ok = ((h >= 90) & (h <= 150)) | (h <= 8) | (h >= 170) | ((h >= 40) & (h <= 85))
    mask = (coloured & hue_ok).astype(np.uint8)
    # exclude filled dark-coloured areas (title bars, table headers) and their edges
    fill = ((v < 110) & (s > 60)).astype(np.uint8)
    fill = cv2.morphologyEx(fill, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
    fill = cv2.dilate(fill, np.ones((9, 9), np.uint8))
    mask[fill > 0] = 0
    return cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))


def find_regions(mask: np.ndarray, color: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Group ink strokes into word/phrase regions (pixel boxes).

    Regions whose ink is only faintly coloured (e.g. slate-grey printed footers, whose
    anti-aliased edges pass the pixel test) are discarded: pen ink is strongly saturated.
    """
    sat = cv2.cvtColor(color, cv2.COLOR_BGR2HSV)[..., 1]
    h, w = mask.shape
    unit = max(4, int(round(max(h, w) / 300)))  # ~ stroke scale of the page
    grouped = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, (unit * 5, unit * 2)))
    n, _, stats, _ = cv2.connectedComponentsWithStats(grouped)
    boxes = []
    for i in range(1, n):
        x, y, bw, bh, _ = stats[i]
        ink = int(mask[y:y + bh, x:x + bw].sum())
        if bh < unit * 2 or bw < unit * 1.5 or ink < unit * unit * 2:
            continue  # specks, ruling fragments
        if bh < unit * 1.2 * 2 and bw > w * 0.5:
            continue  # long thin coloured rule
        region_mask = mask[y:y + bh, x:x + bw] > 0
        if float(np.median(sat[y:y + bh, x:x + bw][region_mask])) < _MIN_REGION_SATURATION:
            continue  # faintly tinted print, not pen ink
        boxes.append((int(x), int(y), int(x + bw), int(y + bh)))
    return sorted(boxes, key=lambda b: (b[1], b[0]))


def _ink_only_crop(color: np.ndarray, mask: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    x0, y0, x1, y1 = box
    pad = 6
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    x1, y1 = min(mask.shape[1], x1 + pad), min(mask.shape[0], y1 + pad)
    crop = np.full((y1 - y0, x1 - x0), 255, np.uint8)
    gray = cv2.cvtColor(color[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    m = cv2.dilate(mask[y0:y1, x0:x1], np.ones((2, 2), np.uint8)) > 0
    crop[m] = np.minimum(gray[m], 90)
    return cv2.copyMakeBorder(crop, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _plausible(text: str) -> bool:
    letters = sum(c.isalnum() for c in text)
    if letters < 2:
        return False
    tokens = text.split()
    odd = sum(1 for t in tokens if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9'.,:;!?/&()%-]*", t))
    return letters / max(1, len(text.replace(" ", ""))) >= 0.7 and odd <= len(tokens) / 3


def _ocr_crop(crop: np.ndarray, timeout: int) -> tuple[str, float]:
    psm = 7 if crop.shape[0] < 140 else 6
    data = pytesseract.image_to_data(crop, config=f"--psm {psm}", timeout=timeout,
                                     output_type=pytesseract.Output.DICT)
    words = [(t.strip(), float(c)) for t, c in zip(data["text"], data["conf"], strict=True)
             if t.strip() and float(c) >= 0]
    if not words:
        return "", 0.0
    text = _clean(" ".join(t for t, _ in words))
    conf = sum(c for _, c in words) / len(words) / 100
    return text, conf


def transcribe_regions(color: np.ndarray, mask: np.ndarray, boxes, budget: VisionBudget,
                       timeout: int) -> list[HandwritingRegion]:
    out: list[HandwritingRegion] = []
    # Reading uses only the strongly coloured stroke cores: overlapping grey print is dropped.
    sat = cv2.cvtColor(color, cv2.COLOR_BGR2HSV)[..., 1]
    strict = (mask > 0) & (sat >= _STRICT_SATURATION)
    for box in boxes:
        x0, y0, x1, y1 = box
        core = strict[y0:y1, x0:x1].sum()
        use = strict.astype(np.uint8) if core >= 0.4 * mask[y0:y1, x0:x1].sum() else mask
        crop = _ink_only_crop(color, use, box)
        region: HandwritingRegion | None = None
        if budget.take():
            region = _vision(color, box)
            if region is None:
                budget.unavailable = True
        if region is None:
            text, conf = _ocr_crop(crop, timeout)
            if text and conf >= _MIN_LEGIBLE_CONF and _plausible(text):
                region = HandwritingRegion(box, text, True, conf * _OCR_HANDWRITING_DISCOUNT, "ocr")
            else:
                region = HandwritingRegion(box, None, False, conf, "ocr")
        out.append(region)
    return out


def _vision(color: np.ndarray, box) -> HandwritingRegion | None:
    x0, y0, x1, y1 = box
    pad = 12
    crop = color[max(0, y0 - pad):y1 + pad, max(0, x0 - pad):x1 + pad]
    ok, png = cv2.imencode(".png", crop)
    if not ok:
        return None
    try:
        answer = _clean(llm.vision(VISION_PROMPT, png.tobytes(), max_tokens=200))
    except llm.LLMUnavailable as exc:
        log.info("vision unavailable: %s", exc)
        return None
    if not answer or "ILLEGIBLE" in answer.upper():
        return HandwritingRegion(box, None, False, 0.0, "vision")
    return HandwritingRegion(box, answer, True, 0.8, "vision")


def mark_hand_words(words: list[Word], mask: np.ndarray, scale: float = 1.0) -> None:
    """Flag OCR words whose dark pixels are mostly pen ink (``Word.hand``)."""
    for w in words:
        x0, y0 = int(w.x0 * scale), int(w.y0 * scale)
        x1, y1 = int(w.x1 * scale) + 1, int(w.y1 * scale) + 1
        roi = mask[y0:y1, x0:x1]
        if roi.size and roi.mean() > 0.06:
            w.hand = True


def low_confidence_clusters(words: list[Word], threshold: float = _LOW_CONF_TEXT) -> list[list[Word]]:
    """Runs of adjacent low-confidence printed words (possible damage / black-ink writing)."""
    weak = sorted([w for w in words if w.conf < threshold and not w.hand and len(w.text) > 1],
                  key=lambda w: (round(w.cy / max(w.h, 1)), w.x0))
    clusters: list[list[Word]] = []
    for w in weak:
        if clusters:
            last = clusters[-1][-1]
            if abs(last.cy - w.cy) < last.h and w.x0 - last.x1 < 3 * last.h:
                clusters[-1].append(w)
                continue
        clusters.append([w])
    return [c for c in clusters if len(c) >= 3]
