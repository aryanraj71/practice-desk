"""Tenant / workspace isolation, generation + status filtering, and answer-cache behaviour."""
# ruff: noqa: I001  (test_search_support must be imported first: it sets PD_DATABASE_URL)
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests import test_search_support as S  # noqa: I001  (sets PD_DATABASE_URL first)

from app.db.session import tenant_tx
from app.search.cache import cache_stats, depends_on_history
from app.search.service import answer_question, search_passages

CLAUSE = ("13.2 Operative requirement\nFor a delayed temperature-controlled shipment, a remedy request "
          "must be received within {days} calendar days after the scheduled delivery date. Marker {marker}.")


def _clause(days: int, marker: str, page: int = 1, section="13. Schedule C: temperature-controlled shipments"):
    return {"page_no": page, "kind": "clause", "section_path": section,
            "text": CLAUSE.format(days=days, marker=marker)}


def _search(firm, ws, q, **kw):
    with tenant_tx(firm) as conn:
        return search_passages(conn, firm_id=firm, workspace_id=ws, query=q, **kw)


def _ask(firm, ws, q, **kw):
    with tenant_tx(firm) as conn:
        return answer_question(conn, firm_id=firm, workspace_id=ws, user_id=None, question=q, **kw)


@pytest.fixture(scope="module")
def tenants():
    a = S.make_firm("Firm A")
    b = S.make_firm("Firm B")
    ws1 = S.make_workspace(a, "A one")
    ws2 = S.make_workspace(a, "A two")
    ws3 = S.make_workspace(b, "B three")
    d1 = S.add_document(a, ws1, "agreement_a1.pdf", "agreement", [_clause(14, "alphaone")])
    d2 = S.add_document(a, ws2, "agreement_a2.pdf", "agreement", [_clause(21, "alphatwo")],
                        [{"role": "seller", "name": "Other Workspace Steel Co", "gstin": "05DEMOX9999Z1ZX"}])
    S.add_document(a, ws2, "steel_invoice.pdf", "invoice",
                   [{"page_no": 1, "kind": "table_row", "text": "SKU: X-1 | Description: Mild-steel flats"}],
                   [{"role": "seller", "name": "Other Workspace Steel Co", "gstin": "05DEMOX9999Z1ZX"}])
    d3 = S.add_document(b, ws3, "agreement_b.pdf", "agreement", [_clause(7, "bravo")])
    # not ready (still processing) -- must never be searchable
    S.add_document(a, ws1, "processing.pdf", "agreement", [_clause(99, "zebraprocessing")],
                   status="processing")
    # failed document
    S.add_document(a, ws1, "failed.pdf", "agreement", [_clause(98, "zebrafailed")], status="failed")
    # ready doc whose generation 1 is stale (active generation is 2)
    stale = S.add_document(a, ws1, "reindexed.pdf", "agreement", [_clause(97, "giraffestale")],
                           generation=1, active_generation=2)
    with tenant_tx(a) as conn:
        S.insert_chunks(conn, a, ws1, stale, [{"page_no": 2, "kind": "clause", "section_path": "Notes",
                                               "text": "Current generation text about pallet labels okapicurrent."}], 2)
    return {"a": a, "b": b, "ws1": ws1, "ws2": ws2, "ws3": ws3, "d1": d1, "d2": d2, "d3": d3,
            "stale": stale}


def test_workspace_isolation(tenants):
    t = tenants
    res = _search(t["a"], t["ws1"], "remedy request temperature-controlled shipment deadline")
    assert res and {r["document_id"] for r in res} == {t["d1"]}
    assert all("alphatwo" not in r["context"] and "bravo" not in r["context"] for r in res)
    ans = _ask(t["a"], t["ws1"], "What is the claim deadline for a delayed temperature-controlled shipment?")
    assert ans["status"] == "answered" and "14 calendar days" in ans["answer"]
    assert {c["document_id"] for c in ans["citations"]} == {t["d1"]}


def test_other_workspace_facts_not_used(tenants):
    t = tenants
    ans = _ask(t["a"], t["ws1"], "Who supplied our steel?")
    assert ans["status"] == "not_found"
    assert "Other Workspace Steel Co" not in ans["answer"]
    ans2 = _ask(t["a"], t["ws2"], "Who supplied our steel?")
    assert "Other Workspace Steel Co" in ans2["answer"]


def test_cross_firm_workspace_returns_nothing(tenants):
    t = tenants
    # firm A's transaction asking for firm B's workspace: RLS + explicit filter -> nothing
    assert _search(t["a"], t["ws3"], "remedy request temperature-controlled shipment") == []
    ans = _ask(t["a"], t["ws3"], "What is the claim deadline for a delayed temperature-controlled shipment?")
    assert ans["status"] == "not_found" and ans["citations"] == []
    # firm B sees its own
    res = _search(t["b"], t["ws3"], "remedy request temperature-controlled shipment")
    assert res and {r["document_id"] for r in res} == {t["d3"]}


@pytest.mark.parametrize("marker", ["zebraprocessing", "zebrafailed", "giraffestale"])
def test_non_ready_and_stale_generations_hidden(tenants, marker):
    assert _search(tenants["a"], tenants["ws1"], marker) == []
    res = _search(tenants["a"], tenants["ws1"], f"remedy request deadline {marker}")
    assert res and all(marker not in r["context"] for r in res)


def test_active_generation_visible(tenants):
    res = _search(tenants["a"], tenants["ws1"], "pallet labels okapicurrent")
    assert res and res[0]["document_id"] == tenants["stale"] and res[0]["page_no"] == 2


# ----------------------------------------------------------------------- cache
Q = "What is the claim deadline for a delayed temperature-controlled shipment?"


@pytest.fixture()
def fresh_ws():
    firm = S.make_firm("Cache firm")
    ws = S.make_workspace(firm, "Cache ws")
    doc = S.add_document(firm, ws, "general.pdf", "agreement",
                         [_clause(30, "generalrule", section="01. Scope and definitions")])
    return {"firm": firm, "ws": ws, "doc": doc}


def test_cache_hit_returns_identical_answer(fresh_ws):
    f = fresh_ws
    a1 = _ask(f["firm"], f["ws"], Q)
    a2 = _ask(f["firm"], f["ws"], "  what is the claim deadline for a delayed temperature-controlled shipment ")
    assert a1["meta"]["cache"] == "miss"
    assert a2["meta"]["cache"] == "hit"
    assert a2["meta"]["cache_key"] == a1["meta"]["cache_key"]
    assert a2["citations"] == a1["citations"] and a2["answer"] == a1["answer"]
    with tenant_tx(f["firm"]) as conn:
        st = cache_stats(conn, f["ws"])
        hits = conn.execute(text("SELECT hit_count FROM query_cache WHERE workspace_id = :w"),
                            {"w": f["ws"]}).scalar()
    assert st["entries"] == 1 and st["hits"] == 1 and hits == 1


def test_cache_invalidated_by_new_ready_document(fresh_ws):
    f = fresh_ws
    a1 = _ask(f["firm"], f["ws"], Q)
    assert "30 calendar days" in a1["answer"]
    new_doc = S.add_document(f["firm"], f["ws"], "schedule_c.pdf", "agreement", [
        {"page_no": 13, "kind": "clause", "section_path": "13. Schedule C: temperature-controlled shipments",
         "text": "13.2 Operative requirement\nFor a delayed temperature-controlled shipment, a remedy "
                 "request must be received within 14 calendar days after the scheduled delivery date. "
                 "This specific rule overrides the standard shipment deadline."}])
    a2 = _ask(f["firm"], f["ws"], Q)
    assert a2["meta"]["cache"] == "miss"
    assert a2["meta"]["index_version"] > a1["meta"]["index_version"]
    assert a2["citations"][0]["document_id"] == new_doc
    assert "14 calendar days" in a2["answer"]
    a3 = _ask(f["firm"], f["ws"], Q)
    assert a3["meta"]["cache"] == "hit" and a3["citations"] == a2["citations"]


def test_cache_key_differs_by_document_scope(fresh_ws):
    f = fresh_ws
    other = S.add_document(f["firm"], f["ws"], "other.pdf", "agreement", [_clause(45, "otherdoc")])
    a_ws = _ask(f["firm"], f["ws"], Q)
    a_doc = _ask(f["firm"], f["ws"], Q, document_id=f["doc"])
    a_doc2 = _ask(f["firm"], f["ws"], Q, document_id=other)
    keys = {a_ws["meta"]["cache_key"], a_doc["meta"]["cache_key"], a_doc2["meta"]["cache_key"]}
    assert len(keys) == 3
    assert a_doc["meta"]["cache"] == "miss" and a_doc2["meta"]["cache"] == "miss"
    assert {c["document_id"] for c in a_doc2["citations"]} == {other}


def test_cache_ttl_expiry(fresh_ws):
    f = fresh_ws
    _ask(f["firm"], f["ws"], Q)
    with tenant_tx(f["firm"]) as conn:
        conn.execute(text("UPDATE query_cache SET expires_at = now() - interval '1 second' "
                          "WHERE workspace_id = :w"), {"w": f["ws"]})
    a = _ask(f["firm"], f["ws"], Q)
    assert a["meta"]["cache"] == "miss"
    assert _ask(f["firm"], f["ws"], Q)["meta"]["cache"] == "hit"


def test_cache_lru_cap(fresh_ws, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "cache_max_entries_per_workspace", 2)
    f = fresh_ws
    for q in ("claim deadline shipment", "remedy request deadline", "scheduled delivery date deadline"):
        _ask(f["firm"], f["ws"], q)
    with tenant_tx(f["firm"]) as conn:
        n = conn.execute(text("SELECT count(*) FROM query_cache WHERE workspace_id = :w"), {"w": f["ws"]}).scalar()
    assert n == 2


def test_history_dependent_questions_bypass(fresh_ws):
    f = fresh_ws
    hist = [{"role": "user", "content": Q}, {"role": "assistant", "content": "30 calendar days [1]"}]
    a = _ask(f["firm"], f["ws"], "And what does it say about that deadline?", history=hist)
    assert a["meta"]["cache"] == "bypass"
    assert depends_on_history("What is the claim deadline?", None) is False
    assert _ask(f["firm"], f["ws"], Q, history=hist)["meta"]["cache"] in ("miss", "hit")
