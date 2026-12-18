"""Pure-function tests for query analysis and the optional LLM composer's validation."""
# ruff: noqa: I001  (test_search_support must be imported first: it sets PD_DATABASE_URL)
from __future__ import annotations

from tests import test_search_support  # noqa: F401  (sets PD_DATABASE_URL first)

from app.search import compose
from app.search import entities as E
from app.search import text as T


def test_deadline_values():
    i = T.detect_intent("What is the claim deadline?")
    assert T.extract_value(i, "must be received within 14\ncalendar days after") == "14 calendar days"
    assert T.extract_value(i, "the 30-calendar-day deadline applies") == "30 calendar days"
    assert T.extract_value(i, "Delay: 2 hours 45 minutes") is None  # a duration, not a deadline


def test_synonyms_expand_claim_to_remedy_request():
    concepts = T.build_concepts("claim deadline for a delayed shipment")
    claim = next(c for c in concepts if c.label == "claim")
    assert T.concept_in(claim, T.stems("a remedy request must be received"))
    assert "remedy" in T.tsquery_terms(concepts)


def test_entity_question_parsing():
    parts, other = E.parse_entity_question(
        "Who supplied our steel, who manufactured it, and what GSTIN belongs to the manufacturer?")
    assert [p.roles for p in parts] == [["seller"], ["manufacturer"], []]
    assert parts[0].topics == ["steel"] and parts[1].topics == ["steel"]
    assert parts[2].gstin_of == "manufacturer" and parts[2].topics == ["steel"]
    parts, _ = E.parse_entity_question("Who supplied our steel stock, timber and safety shoes?")
    assert parts[0].topics == ["steel stock", "timber", "safety shoes"]
    assert not E.is_entity_question("Who is the CEO of Cedar?")


def test_names_match_aliases_but_not_different_entities():
    assert E.names_match("Arcbeam Rolling Works", "ARCBEAM ROLLING WORKS PVT LTD")
    assert not E.names_match("Arcbeam Rolling Works", "Rivetlane Metals Distribution")
    assert not E.names_match("Dockstep Industrial Footwear", "Lockstep Footwear Works")


def _cits():
    return [{"n": 1, "filename": "a.pdf", "page_no": 13, "section_path": "13", "quote": "within 14 days"}]


def test_llm_rewrite_rejects_invalid_citations(monkeypatch):
    from app.config import get_settings
    s = get_settings()
    monkeypatch.setattr(s, "llm_base_url", "http://llm.invalid")
    monkeypatch.setattr(s, "llm_api_key", "test")
    monkeypatch.setattr(s, "llm_model", "test-model")
    monkeypatch.setattr(compose, "chat", lambda *a, **k: "It is 14 days [7].")
    assert compose.llm_rewrite("q", "14 days [1]", _cits()) is None
    monkeypatch.setattr(compose, "chat", lambda *a, **k: "No citation here.")
    assert compose.llm_rewrite("q", "14 days [1]", _cits()) is None
    monkeypatch.setattr(compose, "chat", lambda *a, **k: "A remedy request is due within 14 days [1].")
    assert compose.llm_rewrite("q", "14 days [1]", _cits()) == "A remedy request is due within 14 days [1]."

    def boom(*a, **k):
        raise compose.LLMUnavailable("down")
    monkeypatch.setattr(compose, "chat", boom)
    assert compose.llm_rewrite("q", "14 days [1]", _cits()) is None


def test_llm_not_configured_returns_none():
    assert compose.llm_rewrite("q", "draft [1]", _cits()) is None
