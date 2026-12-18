"""Repeatable-answer cache (table ``query_cache``).

Key
---
``sha256(firm_id | workspace_id | scope | document_id | normalized_query | index_version |
retrieval_version | model_version)``

Invalidation is *by construction*, never by scanning:

* **New / deleted / re-indexed documents** -- the pipeline bumps
  ``workspace_index_state.version`` in the same transaction that flips a document to
  ``ready`` (or deletes it). The version is part of the key, so the next identical question
  computes a new key -> miss -> fresh retrieval over the new evidence. Old rows simply stop
  being addressable and age out (TTL / LRU).
* **Ranking or prompt changes** -- bump ``settings.retrieval_version`` (or the LLM model
  changes) -> every key changes.
* **Scope** -- workspace vs. single document (and which document) are in the key, so a
  document-scoped answer is never served for a workspace question or vice versa.
* **Tenancy** -- firm and workspace are in the key *and* the table is under RLS, and every
  query also filters ``workspace_id`` explicitly.
* **Time** -- rows expire after ``cache_ttl_seconds``; expired rows are never served and are
  purged opportunistically on write.
* **Size** -- at most ``cache_max_entries_per_workspace`` rows per workspace; the least
  recently used (``coalesce(last_hit_at, created_at)``) are evicted on write.
* **Conversation** -- questions that depend on chat history (follow-ups such as "what about
  it?") bypass the cache entirely (``meta.cache = "bypass"``), because the same text can
  mean different things in different conversations.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import get_settings
from app.search.text import normalize_query

_FOLLOW_UP = re.compile(
    r"\b(it|its|they|them|their|that|this|those|these|he|she|his|her|same|above|previous|"
    r"earlier|former|latter|what about|how about|and the|also)\b", re.I)


def depends_on_history(question: str, history: list[dict] | None) -> bool:
    """True when the question can only be understood with the conversation so far."""
    if not history:
        return False
    q = normalize_query(question)
    if _FOLLOW_UP.search(q):
        return True
    return len(q.split()) <= 3  # "and for timber?" style fragments


def get_index_version(conn: Connection, workspace_id) -> int:
    v = conn.execute(text("SELECT version FROM workspace_index_state WHERE workspace_id = :ws"),
                     {"ws": str(workspace_id)}).scalar()
    return int(v or 0)


def make_key(*, firm_id, workspace_id, scope: str, document_id, normalized_query: str,
             index_version: int, retrieval_version: str, model_version: str) -> str:
    raw = "|".join([str(firm_id), str(workspace_id), scope, str(document_id or "-"),
                    normalized_query, str(index_version), retrieval_version, model_version])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def lookup(conn: Connection, *, workspace_id, cache_key: str) -> dict | None:
    """Return the stored Answer and count the hit, or None (missing or expired)."""
    r = conn.execute(text("""
        UPDATE query_cache SET hit_count = hit_count + 1, last_hit_at = now()
        WHERE workspace_id = :ws AND cache_key = :k AND expires_at > now()
        RETURNING result"""), {"ws": str(workspace_id), "k": cache_key}).first()
    if r is None:
        return None
    res = r[0]
    return res if isinstance(res, dict) else json.loads(res)


def store(conn: Connection, *, firm_id, workspace_id, cache_key: str, index_version: int,
          model_version: str, scope: str, normalized_query: str, result: dict[str, Any]) -> None:
    s = get_settings()
    params = {"f": str(firm_id), "ws": str(workspace_id), "k": cache_key, "iv": index_version,
              "mv": model_version, "scope": scope, "nq": normalized_query[:2000],
              "res": json.dumps(result, default=str), "ttl": int(s.cache_ttl_seconds)}
    # Savepoint: a cache write failure must never break answering.
    with conn.begin_nested():
        conn.execute(text("""
            INSERT INTO query_cache (firm_id, workspace_id, cache_key, index_version, model_version,
                                     scope, normalized_query, result, expires_at)
            VALUES (:f, :ws, :k, :iv, :mv, :scope, :nq, CAST(:res AS jsonb),
                    now() + make_interval(secs => :ttl))
            ON CONFLICT (workspace_id, cache_key) DO UPDATE
              SET result = EXCLUDED.result, created_at = now(), expires_at = EXCLUDED.expires_at,
                  hit_count = 0, last_hit_at = NULL"""), params)
        conn.execute(text("DELETE FROM query_cache WHERE workspace_id = :ws AND expires_at <= now()"),
                     {"ws": str(workspace_id)})
        conn.execute(text("""
            DELETE FROM query_cache WHERE id IN (
                SELECT id FROM query_cache WHERE workspace_id = :ws
                ORDER BY coalesce(last_hit_at, created_at) DESC, created_at DESC
                OFFSET :cap)"""), {"ws": str(workspace_id), "cap": int(s.cache_max_entries_per_workspace)})


def cache_stats(conn: Connection, workspace_id) -> dict:
    r = conn.execute(text("""
        SELECT count(*) FILTER (WHERE expires_at > now()) AS live,
               count(*) FILTER (WHERE expires_at <= now()) AS expired,
               coalesce(sum(hit_count), 0) AS hits,
               max(last_hit_at) AS last_hit_at
        FROM query_cache WHERE workspace_id = :ws"""), {"ws": str(workspace_id)}).first()
    return {"entries": int(r.live), "expired": int(r.expired), "hits": int(r.hits),
            "last_hit_at": r.last_hit_at.isoformat() if r.last_hit_at else None,
            "index_version": get_index_version(conn, workspace_id),
            "max_entries": get_settings().cache_max_entries_per_workspace,
            "ttl_seconds": get_settings().cache_ttl_seconds}
