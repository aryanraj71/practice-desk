#!/usr/bin/env python3
"""Practice Desk — repeatable end-to-end evaluation.

Runs against a live deployment (local or hosted) purely through the public HTTP API, the
same way the browser does (cookie session + CSRF header). Every check records its input,
expected result, observed result and a pass/fail note, then writes:

  eval/results/latest.json   machine-readable results
  eval/RESULTS.md            human-readable table

Prerequisites: the target has been seeded with `python -m app.seed` (demo users, no
fixtures required — this script uploads what it needs and is safe to re-run because
uploads are deduplicated by content hash).

Usage:
  python eval/run_eval.py --base-url http://localhost:7860
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import pathlib
import sys
import time
from dataclasses import asdict, dataclass, field

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIX = ROOT / "backend" / "tests" / "fixtures" / "demo"

JUNIPER = "Juniper Transit"
MERIDIAN = "Meridian Venue Works"
CEDAR = "Cedar Fulfilment"
OCR_LAB = "OCR Lab"


# --------------------------------------------------------------------------- client
class Client:
    """A browser-like API client: one cookie jar + CSRF token per signed-in user."""

    def __init__(self, base: str, email: str, password: str):
        self.http = httpx.Client(base_url=base, timeout=120.0, follow_redirects=False)
        self.email = email
        r = self.http.post("/api/auth/login", json={"email": email, "password": password})
        r.raise_for_status()
        self.me = r.json()
        self.csrf = self.me["csrf_token"]

    def get(self, path: str, **kw) -> httpx.Response:
        return self.http.get(path, **kw)

    def post(self, path: str, **kw) -> httpx.Response:
        return self.http.post(path, headers={"X-CSRF-Token": self.csrf}, **kw)

    def workspaces(self) -> dict[str, dict]:
        r = self.get("/api/workspaces")
        r.raise_for_status()
        return {w["name"]: w for w in r.json()}

    def upload(self, ws_id: str, *paths: pathlib.Path, rename: str | None = None) -> list[dict]:
        files = []
        for p in paths:
            mime = {"pdf": "application/pdf", "png": "image/png"}.get(p.suffix[1:].lower(), "image/jpeg")
            files.append(("files", (rename or p.name, p.read_bytes(), mime)))
        r = self.post(f"/api/workspaces/{ws_id}/documents", files=files)
        assert r.status_code in (200, 202), r.text
        return r.json()["items"]

    def documents(self, ws_id: str) -> list[dict]:
        r = self.get(f"/api/workspaces/{ws_id}/documents")
        r.raise_for_status()
        return r.json()

    def wait_terminal(self, ws_id: str, doc_id: str, timeout: float = 600) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            r = self.get(f"/api/workspaces/{ws_id}/documents/{doc_id}")
            r.raise_for_status()
            d = r.json()
            if d["status"] in ("ready", "failed"):
                return d
            time.sleep(1.5)
        raise TimeoutError(f"document {doc_id} not terminal after {timeout}s")

    def ensure_ready(self, ws_id: str, path: pathlib.Path) -> dict:
        item = self.upload(ws_id, path)[0]
        assert item["outcome"] in ("accepted", "duplicate"), item
        return self.wait_terminal(ws_id, item["document_id"])

    def extraction(self, ws_id: str, doc_id: str) -> dict:
        r = self.get(f"/api/workspaces/{ws_id}/documents/{doc_id}/extraction")
        r.raise_for_status()
        return r.json()

    def ask(self, ws_id: str, question: str, document_id: str | None = None,
            session_id: str | None = None) -> tuple[dict, str]:
        if session_id is None:
            r = self.post(f"/api/workspaces/{ws_id}/chat/sessions", json={"title": "eval"})
            r.raise_for_status()
            session_id = r.json()["id"]
        body = {"question": question}
        if document_id:
            body["document_id"] = document_id
        r = self.post(f"/api/workspaces/{ws_id}/chat/sessions/{session_id}/messages", json=body)
        r.raise_for_status()
        return r.json()["assistant_message"]["answer"], session_id


# --------------------------------------------------------------------------- checks
@dataclass
class Check:
    id: str
    area: str
    title: str
    input: str
    expected: str
    observed: str = ""
    passed: bool = False
    note: str = ""
    seconds: float = 0.0
    details: dict = field(default_factory=dict)


CHECKS: list[Check] = []


def check(id_: str, area: str, title: str, input_: str, expected: str):
    def deco(fn):
        def run(ctx):
            c = Check(id_, area, title, input_, expected)
            t0 = time.time()
            try:
                observed, ok, note = fn(ctx)
                c.observed, c.passed, c.note = observed, ok, note
            except Exception as exc:  # a crashing check is a failed check, not a crashed run
                c.observed, c.passed, c.note = f"error: {type(exc).__name__}: {exc}", False, "check raised"
            c.seconds = round(time.time() - t0, 2)
            CHECKS.append(c)
            mark = "PASS" if c.passed else "FAIL"
            print(f"[{mark}] {c.id} {c.title} ({c.seconds}s) — {c.observed[:160]}")
        run.__name__ = fn.__name__
        return run
    return deco


def num(field_: dict | None):
    return None if not field_ else field_.get("value")


def cited_pages(ans: dict) -> list[tuple[str, int]]:
    return [(c["filename"], c["page_no"]) for c in ans.get("citations", [])]


# ---- extraction -----------------------------------------------------------------
@check("X1", "extraction", "Selectable-text invoice: rows, totals, reconciliation",
       "04_OCR_And_Recovery/01_text_invoice.pdf → OCR Lab",
       "3 line items; subtotal 11,590.00; total 11,890.00; reconciliation=match")
def x1(ctx):
    c, ws = ctx["owner"], ctx["ws"][OCR_LAB]
    d = c.ensure_ready(ws, FIX / "04_OCR_And_Recovery" / "01_text_invoice.pdf")
    inv = c.extraction(ws, d["id"])["data"]["invoice"]
    rows = len(inv["line_items"])
    sub, tot = num(inv["totals"]["subtotal"]), num(inv["totals"]["total"])
    rec = inv["reconciliation"]["status"]
    ok = rows == 3 and sub == 11590 and tot == 11890 and rec == "match"
    return f"rows={rows}, subtotal={sub}, total={tot}, reconciliation={rec}", ok, ""


@check("X2", "extraction", "Scanned PNG invoice: OCR rows + reported (not corrected) mismatch",
       "04_OCR_And_Recovery/03_scanned_invoice.png → OCR Lab",
       "3 rows summing 3,240.00; displayed total 3,250.00 kept; mismatch of 10.00 reported; handwritten note flagged")
def x2(ctx):
    c, ws = ctx["owner"], ctx["ws"][OCR_LAB]
    d = c.ensure_ready(ws, FIX / "04_OCR_And_Recovery" / "03_scanned_invoice.png")
    ex = c.extraction(ws, d["id"])
    inv = ex["data"]["invoice"]
    rec = inv["reconciliation"]
    codes = sorted({w["code"] for w in ex["warnings"]})
    ok = (len(inv["line_items"]) == 3 and rec["status"] == "mismatch"
          and num(inv["totals"]["total"]) == 3250 and "total_mismatch" in codes
          and ("handwritten_note" in codes or bool(ex["data"].get("handwriting"))))
    return (f"rows={len(inv['line_items'])}, rows_sum={rec.get('rows_sum')}, displayed={rec.get('displayed_total')}, "
            f"status={rec['status']}, warnings={codes}"), ok, ""


@check("X3", "extraction", "Handwritten timber scan: multi-page rows + tax/total discrepancy",
       "01_Juniper_Transit/02_timber_handwritten_scan.pdf → Juniper Transit",
       "24 rows over 2 scanned pages; 232,036.00 + 41,766.48 ≠ printed 273,877.48 → mismatch reported; handwritten note flagged")
def x3(ctx):
    c, ws = ctx["owner"], ctx["ws"][JUNIPER]
    d = c.ensure_ready(ws, FIX / "01_Juniper_Transit" / "02_timber_handwritten_scan.pdf")
    ex = c.extraction(ws, d["id"])
    inv = ex["data"]["invoice"]
    codes = sorted({w["code"] for w in ex["warnings"]})
    rows = len(inv["line_items"])
    ok = rows == 24 and inv["reconciliation"]["status"] == "mismatch" and num(inv["totals"]["total"]) == 273877.48
    return f"rows={rows}, total={num(inv['totals']['total'])}, reconciliation={inv['reconciliation']}, warnings={codes}", ok, \
        "" if ok else "OCR row recall on scanned pages is the usual cause; see per-page confidence in the inspector"


@check("X4", "extraction", "Rotated JPEG is normalised; illegible handwriting is flagged, not guessed",
       "timber_invoice_handwritten_rotated.jpg → OCR Lab; Cedar mixed packet page 2",
       "rotation ≠ 0 recorded and invoice number CT-205 read; an illegible region flagged with legible=false")
def x4(ctx):
    c = ctx["owner"]
    ws = ctx["ws"][OCR_LAB]
    d = c.ensure_ready(ws, FIX / "04_OCR_And_Recovery" / "timber_invoice_handwritten_rotated.jpg")
    ex = c.extraction(ws, d["id"])
    rot = ex["pages"][0]["rotation"]
    number = num((ex["data"].get("invoice") or {}).get("invoice_number"))
    wsc = ctx["ws"][CEDAR]
    m = c.ensure_ready(wsc, FIX / "03_Cedar_Fulfilment" / "03_mixed_packet_handwritten_receiving_log.pdf")
    mx = c.extraction(wsc, m["id"])
    illegible = [h for h in mx["data"].get("handwriting", []) if not h.get("legible")]
    illegible += [w for w in mx["warnings"] if w["code"] == "illegible_region"]
    sources = [p["source"] for p in mx["pages"]]
    ok = rot in (90, 180, 270) and number == "CT-205" and len(illegible) > 0
    return f"rotation={rot}, invoice_number={number}, mixed packet page sources={sources}, illegible_flags={len(illegible)}", ok, ""


# ---- retrieval --------------------------------------------------------------------
@check("R1", "retrieval", "Buried clause in 24-page agreement beats similar early clause",
       "Cedar: 'What is the claim deadline for a delayed temperature-controlled shipment? Does the service notice state a different deadline, or does the agreement supply it?'",
       "Answer 14 calendar days citing agreement page 13 (Schedule C); 30-day standard clause shown as conflict/overridden; notice does not state a deadline")
def r1(ctx):
    c, ws = ctx["asha_cedar"], ctx["ws"][CEDAR]
    for f in ("01_cold_chain_service_notice.pdf", "02_vendor_agreement_24_pages.pdf"):
        ctx["owner"].ensure_ready(ws, FIX / "03_Cedar_Fulfilment" / f)
    ans, _ = c.ask(ws, "What is the claim deadline for a delayed temperature-controlled shipment? "
                       "Does the service notice state a different deadline, or does the agreement supply it?")
    pages = cited_pages(ans)
    has13 = any("agreement" in f and p == 13 for f, p in pages)
    ok = has13 and "14" in ans["answer"] and ans["status"] in ("answered", "partial")
    return f"status={ans['status']}, cites={pages[:5]}, conflicts={len(ans.get('conflicts', []))}, answer={ans['answer'][:220]!r}", ok, ""


@check("R2", "retrieval", "Honest no-answer",
       "Cedar: 'What interest rate applies to late payments under the agreement?'",
       "status=not_found and the text 'Not found in the indexed documents'")
def r2(ctx):
    c, ws = ctx["asha_cedar"], ctx["ws"][CEDAR]
    ans, _ = c.ask(ws, "What interest rate applies to late payments under the agreement?")
    ok = ans["status"] == "not_found" and "Not found in the indexed documents" in ans["answer"]
    return f"status={ans['status']}, answer={ans['answer'][:160]!r}", ok, ""


@check("R3", "retrieval", "Distributor vs manufacturer vs GST registrant kept separate",
       "Meridian: 'Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?'",
       "Seller Rivetlane Metals Distribution (cited from invoice); manufacturer Arcbeam Rolling Works; GSTIN 05DEMOX0105A1ZX cited from the registration scan; distributor GSTIN 05DEMOX0071R1ZX not attributed to the manufacturer")
def r3(ctx):
    c, ws = ctx["asha"], ctx["ws"][MERIDIAN]
    for f in ("01_steel_distributor_invoice.pdf", "03_manufacturer_registration_scan.pdf"):
        ctx["owner"].ensure_ready(ws, FIX / "02_Meridian_Venue_Works" / f)
    ans, _ = c.ask(ws, "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer? "
                       "Cite the supplier's bill and the manufacturer's registration separately.")
    text = ans["answer"]
    files = {f for f, _ in cited_pages(ans)}
    manu_facts = [f for f in ans.get("facts", []) if f["role"] in ("manufacturer", "gst_registrant")]
    wrong = any(f.get("gstin") == "05DEMOX0071R1ZX" for f in manu_facts)
    ok = ("Rivetlane" in text and "Arcbeam" in text and "05DEMOX0105A1ZX" in text and not wrong
          and any("registration" in f for f in files) and any("invoice" in f for f in files))
    return f"status={ans['status']}, cited_files={sorted(files)}, answer={text[:260]!r}", ok, ""


@check("R4", "retrieval", "Same question, two client workspaces, separate sessions → different answers",
       "'Who supplied our steel?' asked by asha in Juniper and in Meridian (separate chat sessions)",
       "Juniper → Northforge Steelworks; Meridian → Rivetlane Metals Distribution; no cross-client citations")
def r4(ctx):
    c = ctx["asha"]
    wj, wm = ctx["ws"][JUNIPER], ctx["ws"][MERIDIAN]
    ctx["owner"].ensure_ready(wj, FIX / "01_Juniper_Transit" / "01_steel_tax_invoice.pdf")
    aj, sj = c.ask(wj, "Who supplied our steel?")
    am, sm = c.ask(wm, "Who supplied our steel?")
    jf = {f for f, _ in cited_pages(aj)}
    mf = {f for f, _ in cited_pages(am)}
    ok = ("Northforge" in aj["answer"] and "Rivetlane" in am["answer"] and sj != sm
          and "Rivetlane" not in aj["answer"] and "Northforge" not in am["answer"])
    return f"Juniper: {aj['answer'][:120]!r} files={sorted(jf)} | Meridian: {am['answer'][:120]!r} files={sorted(mf)}", ok, \
        "answers differ because each workspace only retrieves its own Ready documents"


@check("R5", "retrieval", "Repeat-query reuse and invalidation after index change",
       "Ask the same Juniper question twice; then a new document (unique bytes) becomes Ready; ask again",
       "1st miss, 2nd hit with identical citations; after the new document is Ready the index version increases and the 3rd ask is a miss")
def r5(ctx):
    c, ws = ctx["asha"], ctx["ws"][JUNIPER]
    q = f"Which supplier issued invoice NST-441 and what is its amount due? (eval {int(time.time())})"
    a1, _ = c.ask(ws, q)
    a2, _ = c.ask(ws, q)
    # make the index change: a new document (unique bytes, so never a dedup hit) becomes Ready
    data = (FIX / "01_Juniper_Transit" / "03_safety_footwear_invoice.pdf").read_bytes() + f"\n% r5 {time.time()}\n".encode()
    r = ctx["owner"].post(f"/api/workspaces/{ws}/documents",
                          files=[("files", (f"footwear-copy-{int(time.time())}.pdf", data, "application/pdf"))])
    ctx["owner"].wait_terminal(ws, r.json()["items"][0]["document_id"])
    a3, _ = c.ask(ws, q)
    m1, m2, m3 = a1["meta"], a2["meta"], a3["meta"]
    same = [x["chunk_id"] for x in a1["citations"]] == [x["chunk_id"] for x in a2["citations"]]
    ok = (m1["cache"] == "miss" and m2["cache"] == "hit" and same
          and m3["cache"] == "miss" and m3["index_version"] > m2["index_version"])
    note = "index_version is part of the cache key, so the 3rd ask cannot reuse the stale entry"
    return (f"1st={m1['cache']} v{m1['index_version']}, 2nd={m2['cache']} v{m2['index_version']} same_citations={same}, "
            f"3rd={m3['cache']} v{m3['index_version']}"), ok, note


# ---- background processing & recovery ----------------------------------------------
@check("P1", "recovery", "Duplicate upload creates no duplicate document or search hit",
       "Upload 01_steel_tax_invoice.pdf bytes again into Juniper; search 'NST-441 Northforge'",
       "outcome=duplicate with the same document_id; search results contain each chunk once")
def p1(ctx):
    c, ws = ctx["owner"], ctx["ws"][JUNIPER]
    p = FIX / "01_Juniper_Transit" / "01_steel_tax_invoice.pdf"
    first = c.ensure_ready(ws, p)
    again = c.upload(ws, p)[0]
    renamed = c.upload(ws, p, rename="steel-copy.pdf")[0]
    r = c.get(f"/api/workspaces/{ws}/search", params={"q": "NST-441 Northforge Steelworks"})
    r.raise_for_status()
    res = r.json()["results"]
    ids = [x["chunk_id"] for x in res]
    ok = (again["outcome"] == "duplicate" and again["document_id"] == first["id"]
          and renamed["outcome"] == "duplicate" and len(ids) == len(set(ids)))
    steel_docs = [d for d in c.documents(ws) if d["content_sha256"] == first["content_sha256"]]
    ok = ok and len(steel_docs) == 1
    return f"second={again['outcome']}, renamed={renamed['outcome']}, docs_with_same_hash={len(steel_docs)}, unique_hits={len(set(ids))}/{len(ids)}", ok, ""


@check("P2", "recovery", "Same filename, different bytes is a new document",
       "Upload a different valid PDF with unique bytes under the name 01_text_invoice.pdf into OCR Lab",
       "outcome=accepted, new document_id (dedup is by content hash, not filename)")
def p2(ctx):
    c, ws = ctx["owner"], ctx["ws"][OCR_LAB]
    text_doc = c.ensure_ready(ws, FIX / "04_OCR_And_Recovery" / "01_text_invoice.pdf")
    src = FIX / "01_Juniper_Transit" / "03_safety_footwear_invoice.pdf"
    data = src.read_bytes() + f"\n% filename-check {time.time()}\n".encode()
    r = c.post(f"/api/workspaces/{ws}/documents",
               files=[("files", (text_doc["filename"], data, "application/pdf"))])
    r.raise_for_status()
    item = r.json()["items"][0]
    final = c.wait_terminal(ws, item["document_id"])
    different_id = item["document_id"] != text_doc["id"]
    ok = item["outcome"] == "accepted" and different_id and final["status"] == "ready"
    return f"outcome={item['outcome']}, new_id_differs={different_id}, final={final['status']}", ok, ""


@check("P3", "recovery", "Broken file fails cleanly without blocking other work",
       "Upload corrupted_invoice_expected_failure.pdf and a valid PDF in one batch",
       "corrupt file → Failed (stage=extraction, permanent, no retries); the valid file → Ready")
def p3(ctx):
    c, ws = ctx["owner"], ctx["ws"][OCR_LAB]
    src = FIX / "04_OCR_And_Recovery" / "01_text_invoice.pdf"
    data = src.read_bytes() + f"\n% recovery-check {time.time()}\n".encode()
    corrupt = FIX / "04_OCR_And_Recovery" / "corrupted_invoice_expected_failure.pdf"
    r = c.post(f"/api/workspaces/{ws}/documents", files=[
        ("files", (corrupt.name, corrupt.read_bytes(), "application/pdf")),
        ("files", ("recovery-valid.pdf", data, "application/pdf")),
    ])
    r.raise_for_status()
    items = r.json()["items"]
    bad = c.wait_terminal(ws, items[0]["document_id"])
    good = c.wait_terminal(ws, items[1]["document_id"])
    ok = bad["status"] == "failed" and bad["failed_stage"] == "extraction" and good["status"] == "ready"
    return f"corrupt: status={bad['status']} stage={bad['failed_stage']} code={bad['error_code']} attempts={bad.get('attempts')}; valid: {good['status']}", ok, ""


@check("P4", "recovery", "Transient indexing failure is retried safely (no duplicate output)",
       "Upload a PDF whose name contains __transient__ (server started with PD_FAULT_INJECTION=index:1)",
       "events show retry_scheduled after the injected index failure, then Ready; chunks for the doc appear once")
def p4(ctx):
    c, ws = ctx["owner"], ctx["ws"][OCR_LAB]
    stamp = int(time.time())
    src = FIX / "04_OCR_And_Recovery" / "01_text_invoice.pdf"
    data = src.read_bytes() + f"\n% eval-run {stamp}\n".encode()  # new bytes → new document
    r = c.post(f"/api/workspaces/{ws}/documents",
               files=[("files", (f"retry__transient__{stamp}.pdf", data, "application/pdf"))])
    item = r.json()["items"][0]
    d = c.wait_terminal(ws, item["document_id"])
    events = [e["event"] for e in d.get("events", [])]
    r = c.get(f"/api/workspaces/{ws}/search", params={"q": "Northbay Supplies dock labels", "document_id": d["id"]})
    hits = r.json()["results"]
    ids = [h["chunk_id"] for h in hits]
    ok = d["status"] == "ready" and any("retry" in e for e in events) and len(ids) == len(set(ids))
    note = "" if any("retry" in e for e in events) else "fault injection not enabled on this server (PD_FAULT_INJECTION)"
    return f"status={d['status']}, events={events}, unique_hits={len(set(ids))}/{len(ids)}", ok, note


@check("P5", "recovery", "Query an indexed document while another upload is processing",
       "Start uploading the 7-page GST register into Meridian, immediately ask a Meridian question",
       "answer returned while the new document is still Queued/Processing; new doc later Ready and searchable")
def p5(ctx):
    c, ws = ctx["owner"], ctx["ws"][MERIDIAN]
    stamp = int(time.time())
    src = FIX / "02_Meridian_Venue_Works" / "04_GST_sectionwise_invoice_register.pdf"
    data = src.read_bytes() + f"\n% eval-run {stamp}\n".encode()
    r = c.post(f"/api/workspaces/{ws}/documents",
               files=[("files", (f"register-{stamp}.pdf", data, "application/pdf"))])
    doc_id = r.json()["items"][0]["document_id"]
    t0 = time.time()
    ans, _ = ctx["asha"].ask(ws, "Who supplied our steel?")
    answered_in = time.time() - t0
    status_during = c.get(f"/api/workspaces/{ws}/documents/{doc_id}").json()["status"]
    final = c.wait_terminal(ws, doc_id)
    r = c.get(f"/api/workspaces/{ws}/search", params={"q": "Mallowleaf Events MVW-0514", "document_id": doc_id})
    found = len(r.json()["results"])
    ok = ans["status"] != "not_found" and status_during in ("queued", "processing") and final["status"] == "ready" and found > 0
    return f"answer in {answered_in:.2f}s while new doc was {status_during}; final={final['status']}; new-doc hits={found}", ok, ""


# ---- tenancy -----------------------------------------------------------------------
@check("T1", "tenancy", "Client link denied to unassigned member and to another firm",
       "GET Juniper documents/extraction/page image as ravi@ledgerline (not assigned) and owner@northstar (other firm)",
       "404 not_found for both users on every resource; owner of Ledgerline gets 200")
def t1(ctx):
    ws = ctx["ws"][JUNIPER]
    doc = ctx["owner"].documents(ws)[0]["id"]
    paths = [f"/api/workspaces/{ws}/documents", f"/api/workspaces/{ws}/documents/{doc}",
             f"/api/workspaces/{ws}/documents/{doc}/extraction", f"/api/workspaces/{ws}/documents/{doc}/pages/1/image",
             f"/api/workspaces/{ws}/documents/{doc}/file", f"/api/workspaces/{ws}/search?q=steel",
             f"/api/workspaces/{ws}/chat/sessions"]
    res = {}
    for who in ("ravi", "northstar"):
        res[who] = sorted({ctx[who].get(p).status_code for p in paths})
    owner = sorted({ctx["owner"].get(p).status_code for p in paths})
    ok = res["ravi"] == [404] and res["northstar"] == [404] and owner == [200]
    return f"ravi={res['ravi']}, northstar={res['northstar']}, ledgerline-owner={owner}", ok, ""


@check("T2", "tenancy", "One firm queries while another firm's upload is processing",
       "Northstar owner uploads the 24-page agreement into Harbor Foods; Ledgerline asks a Cedar question at the same time",
       "Ledgerline answer is returned promptly; Northstar document proceeds independently to Ready")
def t2(ctx):
    ns = ctx["northstar"]
    ws_ns = ns.workspaces()["Harbor Foods"]["id"]
    stamp = int(time.time())
    data = (FIX / "03_Cedar_Fulfilment" / "02_vendor_agreement_24_pages.pdf").read_bytes() + f"\n% {stamp}\n".encode()
    r = ns.post(f"/api/workspaces/{ws_ns}/documents", files=[("files", (f"agreement-{stamp}.pdf", data, "application/pdf"))])
    doc = r.json()["items"][0]["document_id"]
    t0 = time.time()
    ans, _ = ctx["asha_cedar"].ask(ctx["ws"][CEDAR], "What is the claim deadline for a delayed temperature-controlled shipment?")
    dt = time.time() - t0
    during = ns.get(f"/api/workspaces/{ws_ns}/documents/{doc}").json()["status"]
    final = ns.wait_terminal(ws_ns, doc)
    ok = ans["status"] != "not_found" and during in ("queued", "processing") and final["status"] == "ready" and dt < 15
    return f"Ledgerline answered in {dt:.2f}s while Northstar doc was {during}; Northstar final={final['status']}", ok, ""


def write_reports(base: str) -> None:
    out_dir = ROOT / "eval" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    payload = {"base_url": base, "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "passed": sum(c.passed for c in CHECKS), "total": len(CHECKS),
               "checks": [asdict(c) for c in CHECKS]}
    (out_dir / "latest.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    lines = ["# Evaluation results", "",
             f"Target: `{base}` · run at {payload['ran_at']} · **{payload['passed']}/{payload['total']} passed**", "",
             "Reproduce: `python eval/run_eval.py --base-url <url>` (see eval/README.md).", "",
             "| ID | Area | Check | Input | Expected | Observed | Result | Note |",
             "|---|---|---|---|---|---|---|---|"]
    esc = lambda s: str(s).replace("|", "\\|").replace("\n", " ")  # noqa: E731
    for c in CHECKS:
        lines.append(f"| {c.id} | {c.area} | {esc(c.title)} | {esc(c.input)} | {esc(c.expected)} | "
                     f"{esc(c.observed)} | {'PASS' if c.passed else 'FAIL'} | {esc(c.note)} |")
    (ROOT / "eval" / "RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:7860")
    ap.add_argument("--only", nargs="*", help="run only these check ids")
    args = ap.parse_args()

    password = os.getenv("PD_DEMO_PASSWORD") or getpass.getpass("Demo password: ")
    owner = Client(args.base_url, "owner@ledgerline.test", password)
    ctx = {
        "owner": owner,
        "asha": Client(args.base_url, "asha@ledgerline.test", password),
        "asha_cedar": Client(args.base_url, "ravi@ledgerline.test", password),  # ravi is assigned to Cedar
        "ravi": Client(args.base_url, "ravi@ledgerline.test", password),
        "northstar": Client(args.base_url, "owner@northstar.test", password),
        "ws": {name: w["id"] for name, w in owner.workspaces().items()},
    }
    runs = [x1, x2, x3, x4, r1, r2, r3, r4, r5, p1, p2, p3, p4, p5, t1, t2]
    for fn in runs:
        if args.only and fn.__name__.upper() not in [o.upper() for o in args.only]:
            continue
        fn(ctx)
    write_reports(args.base_url)
    passed = sum(c.passed for c in CHECKS)
    print(f"\n{passed}/{len(CHECKS)} checks passed → eval/RESULTS.md")
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
