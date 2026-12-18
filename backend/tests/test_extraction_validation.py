"""Input validation and pure parsing helpers."""
from __future__ import annotations

import io
from decimal import Decimal

import fitz
import pytest
from PIL import Image

from app.extraction import ExtractionError, extract_document
from app.extraction.values import find_date, normalise_gstin, parse_amount, parse_quantity
from tests.conftest_pipeline import FIXTURES


def _err(data: bytes, **settings_overrides) -> ExtractionError:
    from app.config import get_settings

    s = get_settings().model_copy(update=settings_overrides)
    with pytest.raises(ExtractionError) as exc:
        extract_document("d", data, settings=s)
    return exc.value


def test_corrupt_pdf_is_permanent():
    e = _err((FIXTURES / "04_OCR_And_Recovery" / "corrupted_invoice_expected_failure.pdf").read_bytes())
    assert e.code == "corrupt_file" and e.permanent


def test_encrypted_pdf():
    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "secret invoice")
    data = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    e = _err(data)
    assert e.code == "encrypted_pdf" and e.permanent


def test_too_many_pages():
    doc = fitz.open()
    for _ in range(4):
        doc.new_page()
    assert _err(doc.tobytes(), max_pdf_pages=3).code == "too_many_pages"


def test_image_too_large():
    buf = io.BytesIO()
    Image.new("RGB", (300, 300), "white").save(buf, "PNG")
    assert _err(buf.getvalue(), max_image_pixels=10_000).code == "image_too_large"


def test_unsupported_type():
    assert _err(b"GIF89a....").code == "unsupported_type"


def test_value_parsers():
    assert parse_amount("1,23,456.50") == Decimal("123456.50")
    assert parse_amount("-2,102.76") == Decimal("-2102.76")
    assert parse_amount("(300.00)") == Decimal("-300.00")
    assert parse_amount("INR 55,613.00") == Decimal("55613.00")
    assert parse_amount("n/a") is None and parse_amount("") is None
    assert parse_quantity("9M") == (Decimal("9"), "M", False)
    assert parse_quantity("45 KG") == (Decimal("45"), "KG", False)
    assert parse_quantity("SEA", ocr=True) == (Decimal("5"), "EA", True)
    assert parse_quantity("SEA", ocr=False) == (None, None, False)
    assert find_date("NST-441 | 02 DEC 2026 | INR")[0] == "2026-12-02"
    assert find_date("Doc date 01/10/2026")[0] == "2026-10-01"
    assert normalise_gstin("05DEMOX0441J1ZX", ocr=False) == ("05DEMOX0441J1ZX", True, False)
    assert normalise_gstin("OSDEMOX0205T1ZX", ocr=True) == ("05DEMOX0205T1ZX", True, True)
    # text-layer values are never altered, even when malformed
    assert normalise_gstin("DEMO-BUYER-NST-441", ocr=False) == ("DEMO-BUYER-NST-441", False, False)


def test_vision_fallback_is_bounded_and_reported(monkeypatch):
    """With a vision endpoint 'configured' but failing, extraction falls back to OCR."""
    from app import llm
    from app.config import get_settings

    calls = []

    def failing_vision(prompt, png, **kw):
        calls.append(len(png))
        raise llm.LLMUnavailable("llm_http_503")

    monkeypatch.setattr(llm, "vision", failing_vision)
    s = get_settings().model_copy(update={"llm_base_url": "https://llm.invalid", "llm_api_key": "k",
                                          "llm_model": "m", "llm_max_calls_per_document": 1})
    data = (FIXTURES / "04_OCR_And_Recovery" / "03_scanned_invoice.png").read_bytes()
    out = extract_document("d", data, settings=s)
    assert len(calls) == 1  # bounded by llm_max_calls_per_document
    assert "vision_unavailable" in [w["code"] for w in out.warnings]
    assert all(h["method"] == "ocr" for h in out.data["handwriting"])
