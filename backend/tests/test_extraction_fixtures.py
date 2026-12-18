"""Extraction accuracy on the demo fixtures (expectations from the fixture pack, not hard-coded logic)."""
# ruff: noqa: F811  (pytest fixtures imported from tests.conftest_pipeline are re-bound as test params)
from __future__ import annotations

import pytest

from tests.conftest_pipeline import extracted  # noqa: F401

STEEL = "01_Juniper_Transit/01_steel_tax_invoice.pdf"
TIMBER = "01_Juniper_Transit/02_timber_handwritten_scan.pdf"
FOOTWEAR = "01_Juniper_Transit/03_safety_footwear_invoice.pdf"
DISTRIBUTOR = "02_Meridian_Venue_Works/01_steel_distributor_invoice.pdf"
CREDIT = "02_Meridian_Venue_Works/02_credit_note_with_original_reference.pdf"
REGISTRATION = "02_Meridian_Venue_Works/03_manufacturer_registration_scan.pdf"
REGISTER = "02_Meridian_Venue_Works/04_GST_sectionwise_invoice_register.pdf"
NOTICE = "03_Cedar_Fulfilment/01_cold_chain_service_notice.pdf"
AGREEMENT = "03_Cedar_Fulfilment/02_vendor_agreement_24_pages.pdf"
MIXED = "03_Cedar_Fulfilment/03_mixed_packet_handwritten_receiving_log.pdf"
TEXT_INV = "04_OCR_And_Recovery/01_text_invoice.pdf"
SCANNED_PNG = "04_OCR_And_Recovery/03_scanned_invoice.png"
TIMBER_PNG = "04_OCR_And_Recovery/timber_invoice_handwritten_page.png"
TIMBER_JPG = "04_OCR_And_Recovery/timber_invoice_handwritten_rotated.jpg"


def party(out, role):
    return next((p for p in out.data["parties"] if p["role"] == role), None)


def codes(out):
    return [w["code"] for w in out.warnings]


def val(f):
    return f["value"]


def test_steel_invoice_multi_page_totals_and_parties(extracted):
    out = extracted(STEEL)
    inv = out.data["invoice"]
    assert out.doc_type == "invoice" and [p.source for p in out.pages] == ["text_layer", "text_layer"]
    assert val(inv["invoice_number"]) == "NST-441" and val(inv["date"]) == "2026-12-02"
    assert val(inv["currency"]) == "INR"
    assert len(inv["line_items"]) == 30
    assert {it["source"]["page"] for it in inv["line_items"]} == {1, 2}
    assert val(inv["totals"]["subtotal"]) == 95260.00
    assert val(inv["totals"]["tax"]) == 17146.80
    assert val(inv["totals"]["total"]) == 112406.80  # NOT the page-1 subtotal 55,613.00
    assert inv["reconciliation"]["status"] == "match" and inv["reconciliation"]["rows_sum"] == 95260.00
    assert "page_subtotal_not_total" in codes(out) and "table_continues" in codes(out)
    seller = party(out, "seller")
    assert val(seller["name"]) == "Northforge Steelworks" and val(seller["gstin"]) == "05DEMOX0441J1ZX"
    assert val(party(out, "buyer")["name"]) == "Juniper Transit"
    assert val(party(out, "manufacturer")["name"]) == "Northforge Steelworks"
    first = inv["line_items"][0]
    assert val(first["sku"]) == "NST-001" and val(first["quantity"]) == 45 and val(first["unit"]) == "KG"
    assert val(first["unit_price"]) == 94.0 and val(first["amount"]) == 4230.0 and val(first["tax_rate"]) == 18.0
    assert first["amount"]["source"]["page"] == 1 and first["amount"]["source"]["bbox"]


def test_reading_order_keeps_columns_together(extracted):
    lines = extracted(STEEL).pages[0].transcription.splitlines()
    supplier = lines.index("SUPPLIER / BILLED FROM")
    reference = lines.index("REFERENCE / DISPATCH")
    # the whole supplier column is read before the reference column starts
    assert reference > supplier and "Legal name: Northforge Steelworks" in lines[supplier:reference]
    assert not any("Legal name" in ln and "Document no" in ln for ln in lines)


def test_timber_scan_reports_total_mismatch_and_handwriting(extracted):
    out = extracted(TIMBER)
    inv = out.data["invoice"]
    assert [p.source for p in out.pages] == ["ocr", "ocr"]
    assert val(inv["invoice_number"]) == "CT-205"
    seller = party(out, "seller")
    assert val(seller["name"]) == "Cedarline Timber Company" and val(seller["gstin"]) == "05DEMOX0205T1ZX"
    assert len(inv["line_items"]) == 24
    assert val(inv["totals"]["subtotal"]) == 232036.00 and val(inv["totals"]["tax"]) == 41766.48
    assert val(inv["totals"]["total"]) == 273877.48  # printed value is kept, never corrected
    rec = inv["reconciliation"]
    assert rec["status"] == "mismatch" and rec["expected_total"] == 273802.48 and rec["difference"] == 75.00
    assert "total_mismatch" in codes(out)
    notes = out.data["handwriting"]
    assert {h["source"]["page"] for h in notes} == {1, 2}
    for h in notes:  # near the bottom half of each page, with evidence
        assert h["source"]["bbox"][1] > out.pages[0].height * 0.5
        assert h["confidence"] < 0.8  # OCR of handwriting is never presented as certain
    assert any(h["text"] and "Recheck" in h["text"] for h in notes)
    assert "vision_unavailable" in codes(out)


@pytest.mark.parametrize("rel,expected", [
    (FOOTWEAR, ("DS-119", "Dockstep Industrial Footwear", "Lockstep Footwear Works", 432575.02)),
    (DISTRIBUTOR, ("RM-071", "Rivetlane Metals Distribution", "Arcbeam Rolling Works", 102288.30)),
])
def test_seller_and_manufacturer_kept_distinct(extracted, rel, expected):
    number, seller, manufacturer, total = expected
    out = extracted(rel)
    inv = out.data["invoice"]
    assert val(inv["invoice_number"]) == number and val(inv["totals"]["total"]) == total
    assert inv["reconciliation"]["status"] == "match"
    assert val(party(out, "seller")["name"]) == seller
    m = party(out, "manufacturer")
    assert val(m["name"]) == manufacturer
    assert m["gstin"]["status"] == "missing"  # manufacturer GSTIN is not printed on the invoice


def test_distributor_gstin_not_copied_to_manufacturer(extracted):
    out = extracted(DISTRIBUTOR)
    assert val(party(out, "seller")["gstin"]) == "05DEMOX0071R1ZX"
    assert val(party(out, "manufacturer")["gstin"]) is None


def test_credit_note(extracted):
    out = extracted(CREDIT)
    inv = out.data["invoice"]
    assert out.doc_type == "credit_note" and inv["is_credit_note"] is True
    assert val(inv["invoice_number"]) == "CN-RM-071" and val(inv["original_invoice_ref"]) == "RM-071"
    assert val(inv["totals"]["total"]) == -2102.76 and inv["reconciliation"]["status"] == "match"
    assert all(val(it["amount"]) < 0 for it in inv["line_items"])
    assert "credit_note" in codes(out)


def test_text_invoice_handling_charge_and_missing_tax(extracted):
    out = extracted(TEXT_INV)
    inv = out.data["invoice"]
    assert val(inv["invoice_number"]) == "JT-2026-014" and val(inv["vendor"]) == "Northbay Supplies"
    assert [val(it["amount"]) for it in inv["line_items"]] == [3720.0, 5950.0, 1920.0]
    assert val(inv["totals"]["subtotal"]) == 11590.0 and val(inv["totals"]["total"]) == 11890.0
    assert [(c["label"], val(c["amount"])) for c in inv["totals"]["other_charges"]] == [("Handling", 300.0)]
    # missing is not zero: no tax line is printed, so tax is null/missing - never 0
    assert inv["totals"]["tax"] == {"value": None, "raw": None, "status": "missing", "confidence": 0.0,
                                    "source": None}
    assert inv["reconciliation"]["status"] == "match"


def test_scanned_png_invoice_mismatch_and_illegible_mark(extracted):
    out = extracted(SCANNED_PNG)
    inv = out.data["invoice"]
    assert out.pages[0].source == "ocr"
    assert val(inv["invoice_number"]) == "QP-2026-031" and val(inv["vendor"]) == "Quartz Paper Co."
    assert val(inv["bill_to"]) == "Pine Studio"
    assert inv["reconciliation"]["rows_sum"] == 3240.0 and val(inv["totals"]["total"]) == 3250.0
    assert inv["reconciliation"]["status"] == "mismatch" and inv["reconciliation"]["difference"] == 10.0
    legible = [h for h in out.data["handwriting"] if h["legible"]]
    illegible = [h for h in out.data["handwriting"] if not h["legible"]]
    assert any("Recheck" in h["text"] for h in legible)
    assert illegible and all(h["text"] is None for h in illegible)  # the squiggle is flagged, not guessed
    assert "illegible_region" in codes(out)


def test_rotated_jpeg_is_normalised(extracted):
    upright, rotated = extracted(TIMBER_PNG), extracted(TIMBER_JPG)
    assert rotated.pages[0].rotation == 90 and "rotation_corrected" in codes(rotated)
    assert (rotated.pages[0].width, rotated.pages[0].height) == (upright.pages[0].width, upright.pages[0].height)
    for out in (upright, rotated):
        inv = out.data["invoice"]
        assert val(inv["invoice_number"]) == "CT-205"
        assert len(inv["line_items"]) == 16
        assert val(party(out, "seller")["gstin"]) == "05DEMOX0205T1ZX"
        # a single page carries only a page subtotal: no invoice total is invented
        assert val(inv["totals"]["total"]) is None and inv["reconciliation"]["status"] == "insufficient_data"
        assert "page_subtotal_not_total" in codes(out)


def test_gst_registration_alias_and_handwriting(extracted):
    out = extracted(REGISTRATION)
    assert out.doc_type == "gst_registration"
    reg = party(out, "gst_registrant")
    assert val(reg["name"]) == "Arcbeam Rolling Works" and val(reg["gstin"]) == "05DEMOX0105A1ZX"
    assert reg["attributes"]["trade_name"] == "Arcbeam Industrial Steel" and reg["attributes"]["trade_name_is_alias"]
    assert len([p for p in out.data["parties"] if p["role"] == "gst_registrant"]) == 1
    assert len(out.data["handwriting"]) == 1


def test_gst_register_rows_across_pages(extracted):
    out = extracted(REGISTER)
    assert out.doc_type == "gst_register"
    tables = out.data["tables"]
    assert sum(len(t["rows"]) for t in tables) == 173
    assert all(t["continued_from_previous_page"] for t in tables[1:])
    assert "row_count_mismatch" not in codes(out)
    sections = {r["cells"][1] for t in tables for r in t["rows"]}
    assert {"B2B", "CREDIT", "AMEND"} <= sections
    header = tables[0]["header"]
    assert header[0] == "#" and "Taxable INR" in header


def test_agreement_sections(extracted):
    out = extracted(AGREEMENT)
    assert out.doc_type == "agreement" and len(out.pages) == 24
    s13 = [s for s in out.data["sections"] if s["heading"].startswith("13. ")]
    assert s13 and s13[0]["page"] == 13 and "temperature-controlled" in s13[0]["heading"]


def test_agreement_clause_chunk_for_schedule_c(extracted):
    from app.pipeline.chunking import build_chunks

    out = extracted(AGREEMENT)
    pages = [{"page_no": p.page_no, "layout": p.layout_json(), "height": p.height} for p in out.pages]
    chunks = build_chunks("agreement.pdf", out.doc_type, pages, out.data)
    hits = [c for c in chunks if c.kind == "clause" and "14" in c.text and "calendar days" in c.text]
    assert len(hits) == 1
    c = hits[0]
    assert c.page_no == 13 and c.section_path.startswith("13. Schedule C: temperature-controlled shipments")
    assert "overrides the standard shipment deadline" in c.text and c.bbox
    assert len(c.context_text) <= 1200
    standard = [c for c in chunks if c.kind == "clause" and "30 calendar days" in c.text]
    assert standard and standard[0].page_no == 1
    # filler control tables are chunked as table rows of their section, not as clauses
    assert any(c.kind == "table_row" and c.page_no == 13 for c in chunks)


def test_notice_tables_and_no_deadline(extracted):
    out = extracted(NOTICE)
    assert out.doc_type == "notice"
    assert [len(t["rows"]) for t in out.data["tables"]] == [14, 16]
    assert out.data["invoice"] is None


def test_mixed_pdf_routes_per_page_and_flags_illegible(extracted):
    out = extracted(MIXED)
    assert out.doc_type == "receiving_log"
    assert [p.source for p in out.pages] == ["text_layer", "ocr"]
    hand = out.data["handwriting"]
    assert all(h["source"]["page"] == 2 for h in hand) and len(hand) >= 20
    illegible = [h for h in hand if not h["legible"]]
    assert illegible and all(h["text"] is None for h in illegible)
    # the struck-out mark below the closing note is among the flagged regions
    note = next(h for h in hand if h["text"] and "logger" in h["text"])
    assert any(h["source"]["bbox"][1] > note["source"]["bbox"][3] for h in illegible)
    assert "illegible_region" in codes(out)
    register = [t for t in out.data["tables"] if t["page"] == 2]
    assert register and len(register[0]["rows"]) >= 12


def test_every_value_carries_evidence(extracted):
    for rel in (STEEL, TIMBER, SCANNED_PNG):
        out = extracted(rel)
        inv = out.data["invoice"]
        for it in inv["line_items"]:
            for key in ("description", "amount"):
                f = it[key]
                if f["status"] != "missing":
                    assert f["source"]["document_id"] == out.document_id
                    assert f["source"]["page"] >= 1 and len(f["source"]["bbox"]) == 4
        for w in out.warnings:
            assert set(w) == {"code", "severity", "message", "source"}
