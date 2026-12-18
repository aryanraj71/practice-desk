"""Search & answering: hybrid retrieval, entity (party/GSTIN) answers, cached Answers.

Public API (CONTRACT §4): ``search_passages``, ``answer_question`` (app.search.service) and
``cache_stats`` (app.search.cache).
"""
from app.search.cache import cache_stats
from app.search.service import answer_question, search_passages

__all__ = ["answer_question", "search_passages", "cache_stats"]
