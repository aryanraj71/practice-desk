"""Image normalisation + Tesseract OCR for scans, photos and image-only PDF pages.

Pipeline per page image:

1. orientation  - Tesseract OSD; a 90/180/270 rotation is applied only when OSD is confident.
2. deskew       - projection-profile search for small skew (photographed pages).
3. denoise      - median filter (cheap, keeps thin strokes).
4. reverse video - white-on-dark header bars are inverted locally so their labels OCR.
5. OCR          - ``image_to_data`` -> words with confidences.

Coordinates returned are pixels of the *normalised* (rotated + deskewed) image.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import cv2
import numpy as np
import pytesseract

from app.extraction.models import Word

log = logging.getLogger("pd.extraction.ocr")

_OSD_CONFIDENT = 6.0  # above this OSD is trusted without a confirmation read
_MAX_OCR_SIDE = 3600
MIN_OCR_SIDE = 2400  # low-resolution inputs are enlarged to at least this before processing


@dataclass(slots=True)
class NormalisedImage:
    color: np.ndarray        # BGR, rotation + deskew applied (what the viewer shows)
    gray: np.ndarray         # preprocessed grayscale fed to Tesseract
    rotation: int            # clockwise degrees applied (0/90/180/270)
    skew: float              # small-angle correction applied (degrees)


def _rotate_quadrant(img: np.ndarray, degrees_cw: int) -> np.ndarray:
    if degrees_cw == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if degrees_cw == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    if degrees_cw == 270:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return img


def detect_rotation(gray: np.ndarray, timeout: int) -> int:
    """Clockwise rotation (0/90/180/270) that makes the text upright, per Tesseract OSD."""
    small = gray
    scale = 2400 / max(gray.shape)
    if scale < 1:
        small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    try:
        osd = pytesseract.image_to_osd(small, config="--psm 0 -c min_characters_to_try=40",
                                       timeout=timeout)
    except pytesseract.TesseractError as exc:  # too little text to decide
        log.info("osd unavailable: %s", type(exc).__name__)
        return 0
    rot = re.search(r"Rotate:\s*(\d+)", osd)
    conf = re.search(r"Orientation confidence:\s*([\d.]+)", osd)
    if not rot or not conf:
        return 0
    degrees, confidence = int(rot.group(1)) % 360, float(conf.group(1))
    if degrees not in (90, 180, 270) or confidence < 0.5:
        return 0
    if confidence >= _OSD_CONFIDENT:
        return degrees
    # OSD is unsure: confirm by reading a reduced copy both ways and keeping the better read.
    upright = _read_quality(small, timeout)
    turned = _read_quality(_rotate_quadrant(small, degrees), timeout)
    return degrees if turned > upright * 1.2 else 0


def _read_quality(gray: np.ndarray, timeout: int) -> float:
    """Sum of confidences of plausible words: higher means the orientation reads better."""
    scale = 1200 / max(gray.shape)
    img = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    data = pytesseract.image_to_data(img, config="--psm 3", timeout=timeout,
                                     output_type=pytesseract.Output.DICT)
    return sum(float(c) for t, c in zip(data["text"], data["conf"], strict=True)
               if float(c) > 50 and len(t.strip()) >= 3 and t.strip().isalnum())


def estimate_skew(gray: np.ndarray, max_angle: float = 4.0, step: float = 0.25) -> float:
    """Angle (degrees) maximising the variance of the row-ink profile."""
    scale = 900 / max(gray.shape)
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else gray
    ink = (small < 160).astype(np.float32)
    if ink.mean() < 0.002:
        return 0.0
    h, w = ink.shape
    centre = (w / 2, h / 2)
    best_angle, best_score = 0.0, -1.0
    for angle in np.arange(-max_angle, max_angle + 1e-6, step):
        m = cv2.getRotationMatrix2D(centre, float(angle), 1.0)
        rotated = cv2.warpAffine(ink, m, (w, h), flags=cv2.INTER_NEAREST)
        score = float(np.var(rotated.sum(axis=1)))
        if score > best_score:
            best_angle, best_score = float(angle), score
    return best_angle


def _invert_reverse_video(gray: np.ndarray) -> np.ndarray:
    """Invert filled dark rectangles (table headers / title bars) so white text becomes dark."""
    out = gray.copy()
    dark = (gray < 90).astype(np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15))
    closed = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, kernel)
    n, _, stats, _ = cv2.connectedComponentsWithStats(closed)
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if w < 80 or h < 12 or w < 2 * h:
            continue
        # trim to the rows/columns that are actually filled, so dark text touching the bar
        # (e.g. the first table row) is not swallowed into the inverted area
        filled = gray[y:y + h, x:x + w] < 90
        rows = np.where(filled.mean(axis=1) > 0.5)[0]
        cols = np.where(filled.mean(axis=0) > 0.5)[0]
        if len(rows) < 12 or len(cols) < 80:
            continue
        y, h = y + int(rows[0]), int(rows[-1] - rows[0] + 1)
        x, w = x + int(cols[0]), int(cols[-1] - cols[0] + 1)
        roi = gray[y:y + h, x:x + w]
        if (roi < 90).mean() > 0.55:  # mostly dark fill -> light text on dark background
            # invert, then binarise locally so the former fill becomes clean white paper
            _, binar = cv2.threshold(255 - roi, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            out[y:y + h, x:x + w] = binar
    return out


def normalise(color: np.ndarray, timeout: int) -> NormalisedImage:
    gray = cv2.cvtColor(color, cv2.COLOR_BGR2GRAY)
    rotation = detect_rotation(gray, timeout)
    if rotation:
        color = _rotate_quadrant(color, rotation)
        gray = _rotate_quadrant(gray, rotation)
    skew = estimate_skew(gray)
    if abs(skew) >= 0.3:
        h, w = gray.shape
        m = cv2.getRotationMatrix2D((w / 2, h / 2), skew, 1.0)
        color = cv2.warpAffine(color, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        gray = cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    else:
        skew = 0.0
    gray = cv2.medianBlur(gray, 3)
    gray = _invert_reverse_video(gray)
    return NormalisedImage(color=color, gray=gray, rotation=rotation, skew=skew)


def ocr_words(gray: np.ndarray, timeout: int, psm: int = 3) -> list[Word]:
    """Run Tesseract and return words (pixel coordinates of ``gray``), conf in 0..1."""
    scale = 1.0
    img = gray
    side = max(gray.shape)
    if side > _MAX_OCR_SIDE:
        scale = _MAX_OCR_SIDE / side
        img = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

    data = pytesseract.image_to_data(img, config=f"--psm {psm}", timeout=timeout,
                                     output_type=pytesseract.Output.DICT)
    words: list[Word] = []
    for i, text in enumerate(data["text"]):
        text = (text or "").strip()
        conf = float(data["conf"][i])
        if not text or conf < 0:
            continue
        x, y, w, h = (data[k][i] / scale for k in ("left", "top", "width", "height"))
        words.append(Word(text=text, x0=x, y0=y, x1=x + w, y1=y + h, conf=max(0.0, conf) / 100))
    return words
