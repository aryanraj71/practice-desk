"""Retrieval / answering quality on the demo fixtures (Cedar, Juniper, Meridian)."""
# ruff: noqa: I001  (test_search_support must be imported first: it sets PD_DATABASE_URL)
from __future__ import annotations

import pytest

from tests import test_search_support as S  # noqa: I001  (sets PD_DATABASE_URL first)

from app.db.session import tenant_tx
from app.search.service import answer_question, search_passages

CEDAR = S.FIXTURES / "03_Cedar_Fulfilment"
JUNIPER = S.FIXTURES / "01_Juniper_Transit"
MERIDIAN = S.FIXTURES / "02_Meridian_Venue_Works"
NOT_FOUND = "Not found in the indexed documents"


def ask(firm, ws, q, **kw):
    with tenant_tx(firm) as conn:
        return answer_question(conn, firm_id=firm, workspace_id=ws, user_id=None, question=q, **kw)


# ======================================================================= Cedar
@pytest.fixture(scope="module")
def cedar():
    firm = S.make_firm("Cedar test firm")
    ws = S.make_workspace(firm, "Cedar Fulfilment")
    notice = S.add_document(firm, ws, "01_cold_chain_service_notice.pdf", "notice",
                            S.paragraph_chunks(CEDAR / "01_cold_chain_service_notice.pdf"))
    agreement = S.add_document(firm, ws, "02_vendor_agreement_24_pages.pdf", "agreement",
                               S.agreement_chunks(CEDAR / "02_vendor_agreement_24_pages.pdf"))
    packet = S.add_document(firm, ws, "03_mixed_packet_handwritten_receiving_log.pdf", "receiving_log",
                            S.paragraph_chunks(CEDAR / "03_mixed_packet_handwritten_receiving_log.pdf"))
    return {"firm": firm, "ws": ws, "notice": notice, "agreement": agreement, "packet": packet}


def test_cedar_temperature_controlled_deadline(cedar):
    a = ask(cedar["firm"], cedar["ws"],
            "What is the claim deadline for a delayed temperature-controlled shipment?")
    assert a["status"] == "answered", a["answer"]
    top = a["citations"][0]
    assert top["document_id"] == cedar["agreement"]
    assert top["page_no"] == 13
    assert "Schedule C" in (top["section_path"] or "")
    assert "14 calendar days" in top["quote"]
    assert "14 calendar days" in a["answer"]
    assert a["answer"].index("14") < a["answer"].index("30")  # governing value first
    # the 30-day standard clause is surfaced as a conflict, with its citation
    assert a["conflicts"], a
    conflict = a["conflicts"][0]
    assert "30 calendar days" in conflict["summary"]
    cited = {c["n"]: c for c in a["citations"]}
    pages_30 = {cited[n]["page_no"] for n in conflict["citation_ns"] if "30" in cited[n]["quote"]}
    assert pages_30 & {1, 11}
    assert "overrid" in conflict["summary"]
    # notice says it does not state the deadline
    notice_cites = [c for c in a["citations"] if c["document_id"] == cedar["notice"]]
    assert notice_cites and "does not" in notice_cites[0]["quote"]
    # every [n] in the text refers to a real citation; quotes are clause-level, not the document
    import re
    assert {int(n) for n in re.findall(r"\[(\d+)\]", a["answer"])} <= set(cited)
    assert all(len(c["quote"]) <= 900 and len(c["context"]) <= 1300 for c in a["citations"])


def test_cedar_search_passages_ranks_schedule_c_first(cedar):
    with tenant_tx(cedar["firm"]) as conn:
        res = search_passages(conn, firm_id=cedar["firm"], workspace_id=cedar["ws"],
                              query="deadline for delayed temperature-controlled shipment remedy request")
    assert res and res[0]["page_no"] == 13
    assert set(res[0]) == {"chunk_id", "document_id", "filename", "page_no", "kind", "section_path",
                           "text", "context", "bbox", "score"}


@pytest.mark.parametrize("q", [
    "What is the late payment interest rate?",
    "Who is the CEO of Cedar?",
    "What is the penalty for early termination of the lease?",
])
def test_cedar_unanswerable(cedar, q):
    a = ask(cedar["firm"], cedar["ws"], q)
    assert a["status"] == "not_found", a["answer"]
    assert NOT_FOUND in a["answer"]
    assert a["citations"] == []


def test_cedar_standard_deadline_still_answerable(cedar):
    q = "Within how many days must a standard shipment delay remedy request be received?"
    a = ask(cedar["firm"], cedar["ws"], q)
    assert a["status"] == "answered"
    assert "30 calendar days" in a["answer"].split("\n")[0]


def test_document_scope_only_returns_that_document(cedar):
    a = ask(cedar["firm"], cedar["ws"], "deadline for delayed temperature-controlled shipment",
            document_id=cedar["notice"])
    assert all(c["document_id"] == cedar["notice"] for c in a["citations"])
    assert a["meta"]["scope"] == "document" and a["meta"]["document_id"] == cedar["notice"]
    with tenant_tx(cedar["firm"]) as conn:
        res = search_passages(conn, firm_id=cedar["firm"], workspace_id=cedar["ws"],
                              query="temperature shipment", document_id=cedar["agreement"])
    assert res and all(r["document_id"] == cedar["agreement"] for r in res)


# ======================================================================= Juniper
def _invoice_facts(seller, seller_gstin, buyer, manufacturer=None, mfr_gstin=None):
    facts = [{"role": "seller", "name": seller, "gstin": seller_gstin,
              "anchor_text": f"Legal name: {seller}"},
             {"role": "buyer", "name": buyer, "gstin": None, "anchor_text": f"Name: {buyer}"}]
    if manufacturer:
        facts.append({"role": "manufacturer", "name": manufacturer, "gstin": mfr_gstin,
                      "anchor_text": f"Manufacturer: {manufacturer}"})
    return facts


@pytest.fixture(scope="module")
def juniper():
    firm = S.make_firm("Juniper test firm")
    ws = S.make_workspace(firm, "Juniper Transit")
    steel = S.add_document(firm, ws, "01_steel_tax_invoice.pdf", "invoice",
                           S.invoice_chunks(JUNIPER / "01_steel_tax_invoice.pdf"),
                           _invoice_facts("Northforge Steelworks", "05DEMOX0441J1ZX", "Juniper Transit",
                                          "Northforge Steelworks"))
    timber = S.add_document(firm, ws, "02_timber_handwritten_scan.pdf", "invoice",
                            S.ocr_invoice_chunks(JUNIPER / "02_timber_handwritten_scan.pdf"),
                            _invoice_facts("Cedarline Timber Company", "05DEMOX0205T1ZX", "Juniper Transit"))
    shoes = S.add_document(firm, ws, "03_safety_footwear_invoice.pdf", "invoice",
                           S.invoice_chunks(JUNIPER / "03_safety_footwear_invoice.pdf"),
                           _invoice_facts("Dockstep Industrial Footwear", "05DEMOX0119D1ZX",
                                          "Juniper Transit", "Lockstep Footwear Works"))
    return {"firm": firm, "ws": ws, "steel": steel, "timber": timber, "shoes": shoes}


def test_juniper_suppliers_and_timber_gstin(juniper):
    a = ask(juniper["firm"], juniper["ws"],
            "Who supplied our steel stock, timber and safety shoes? What GSTIN is listed for the timber supplier?")
    assert a["status"] == "answered", a["answer"]
    lines = a["answer"].splitlines()
    steel_line = next(ln for ln in lines if ln.lower().startswith("steel"))
    timber_line = next(ln for ln in lines if ln.lower().startswith("timber"))
    shoes_line = next(ln for ln in lines if ln.lower().startswith("safety shoes"))
    assert "Northforge Steelworks" in steel_line and "Dockstep" not in steel_line
    assert "Cedarline Timber Company" in timber_line
    assert "Dockstep Industrial Footwear" in shoes_line
    gst_line = next(ln for ln in lines if ln.startswith("GSTIN"))
    assert "05DEMOX0205T1ZX" in gst_line and "Cedarline" in gst_line
    sellers = {f["name"]: f for f in a["facts"] if f["role"] == "seller"}
    assert set(sellers) == {"Northforge Steelworks", "Cedarline Timber Company", "Dockstep Industrial Footwear"}
    assert sellers["Cedarline Timber Company"]["document_id"] == juniper["timber"]
    assert sellers["Northforge Steelworks"]["document_id"] == juniper["steel"]
    # Lockstep is the manufacturer, never reported as the supplier
    assert all(f["name"] != "Lockstep Footwear Works" for f in a["facts"] if f["role"] == "seller")
    cited = {c["n"] for c in a["citations"]}
    assert all(f["citation_n"] in cited for f in a["facts"])


def test_juniper_unknown_item(juniper):
    a = ask(juniper["firm"], juniper["ws"], "Who supplied our cement?")
    assert a["status"] == "not_found"
    assert NOT_FOUND in a["answer"]


# ======================================================================= Meridian
def _meridian(with_registration: bool):
    firm = S.make_firm("Meridian test firm")
    ws = S.make_workspace(firm, "Meridian Venue Works")
    ids = {"firm": firm, "ws": ws}
    ids["invoice"] = S.add_document(
        firm, ws, "01_steel_distributor_invoice.pdf", "invoice",
        S.invoice_chunks(MERIDIAN / "01_steel_distributor_invoice.pdf"),
        _invoice_facts("Rivetlane Metals Distribution", "05DEMOX0071R1ZX", "Meridian Venue Works",
                       "Arcbeam Rolling Works"))
    ids["credit"] = S.add_document(
        firm, ws, "02_credit_note_with_original_reference.pdf", "credit_note",
        S.invoice_chunks(MERIDIAN / "02_credit_note_with_original_reference.pdf"),
        _invoice_facts("Rivetlane Metals Distribution", "05DEMOX0071R1ZX", "Meridian Venue Works",
                       "Arcbeam Rolling Works"))
    if with_registration:
        ids["registration"] = S.add_document(
            firm, ws, "03_manufacturer_registration_scan.pdf", "gst_registration",
            S.ocr_invoice_chunks(MERIDIAN / "03_manufacturer_registration_scan.pdf"),
            [{"role": "gst_registrant", "name": "Arcbeam Rolling Works", "gstin": "05DEMOX0105A1ZX",
              "attributes": {"trade_name": "Arcbeam Industrial Steel"},
              "anchor_text": "Legal name: Arcbeam Rolling Works"}])
    return ids


Q_MERIDIAN = "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?"


def test_meridian_manufacturer_gstin_from_registration():
    m = _meridian(with_registration=True)
    a = ask(m["firm"], m["ws"], Q_MERIDIAN)
    assert a["status"] == "answered", a["answer"]
    lines = a["answer"].splitlines()
    assert "Rivetlane Metals Distribution" in next(ln for ln in lines if "supplied by" in ln)
    assert "Arcbeam Rolling Works" in next(ln for ln in lines if "manufactured by" in ln)
    gst_line = next(ln for ln in lines if ln.startswith("GSTIN"))
    assert "05DEMOX0105A1ZX" in gst_line
    assert gst_line.index("05DEMOX0105A1ZX") < len(gst_line)
    cited = {c["n"]: c for c in a["citations"]}
    reg = next(f for f in a["facts"] if f["gstin"] == "05DEMOX0105A1ZX")
    assert reg["role"] == "gst_registrant" and reg["document_id"] == m["registration"]
    assert cited[reg["citation_n"]]["document_id"] == m["registration"]
    seller = next(f for f in a["facts"] if f["role"] == "seller")
    assert seller["document_id"] == m["invoice"]  # original invoice preferred over credit note
    assert cited[seller["citation_n"]]["document_id"] == m["invoice"]
    # the distributor's GSTIN is never attributed to the manufacturer
    for f in a["facts"]:
        if f["role"] in ("manufacturer", "gst_registrant"):
            assert f["gstin"] != "05DEMOX0071R1ZX"


def test_meridian_without_registration_manufacturer_gstin_not_found():
    m = _meridian(with_registration=False)
    a = ask(m["firm"], m["ws"], Q_MERIDIAN)
    assert a["status"] == "partial", a["answer"]
    gst_line = next(ln for ln in a["answer"].splitlines() if ln.startswith("GSTIN"))
    assert NOT_FOUND in gst_line
    assert "05DEMOX0071R1ZX" not in gst_line
    assert any("manufacturer" in u.lower() for u in a["unanswered"])
    assert all(f["gstin"] is None for f in a["facts"] if f["role"] == "manufacturer")


def test_meridian_trade_name_alias():
    m = _meridian(with_registration=True)
    a = ask(m["firm"], m["ws"], "What is the GSTIN of Arcbeam Industrial Steel?")
    assert a["status"] == "answered", a["answer"]
    assert "05DEMOX0105A1ZX" in a["answer"]
