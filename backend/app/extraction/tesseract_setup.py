"""Locate the Tesseract executable once, at import time.

Order: ``PD_TESSERACT_CMD`` (explicit path) → ``tesseract`` on PATH → the standard install
folders on Windows (the UB-Mannheim installer does not add itself to PATH). If none is found,
pytesseract keeps its default and OCR pages fail with a clear ``TesseractNotFoundError``.
"""
from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

import pytesseract

log = logging.getLogger("pd.ocr")

_WINDOWS_CANDIDATES = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
)


def configure_tesseract() -> str | None:
    from app.config import get_settings  # reads PD_TESSERACT_CMD from the environment or .env

    explicit = get_settings().tesseract_cmd.strip()
    candidates = [explicit] if explicit else []
    on_path = shutil.which("tesseract")
    if on_path:
        candidates.append(on_path)
    if os.name == "nt":
        candidates.extend(_WINDOWS_CANDIDATES)
    for c in candidates:
        if c and Path(c).is_file():
            pytesseract.pytesseract.tesseract_cmd = c
            return c
    log.warning("tesseract executable not found; scanned pages will fail until it is installed")
    return None
