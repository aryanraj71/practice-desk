"""Thin adapters to the pipeline and search modules.

The API depends on those modules only through these functions, so the coupling is explicit,
imports are lazy (the API starts even if a module fails to import) and tests can substitute
them without touching the other packages.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.engine import Connection


class RetryNotAllowed(Exception):
    """The document is not in a state that can be retried."""


def enqueue_extract(conn: Connection, firm_id: uuid.UUID, workspace_id: uuid.UUID,
                    document_id: uuid.UUID) -> Any:
    from app.pipeline.queue import enqueue

    return enqueue(conn, firm_id, workspace_id, document_id, "extract")


def retry_failed(conn: Connection, firm_id: uuid.UUID, workspace_id: uuid.UUID,
                 document_id: uuid.UUID) -> Any:
    from app.pipeline.queue import NotRetryable
    from app.pipeline.queue import retry_failed as _retry_failed

    try:
        return _retry_failed(conn, firm_id, workspace_id, document_id)
    except NotRetryable as exc:
        raise RetryNotAllowed(str(exc)) from exc


def answer_question(conn: Connection, *, firm_id: uuid.UUID, workspace_id: uuid.UUID, user_id: uuid.UUID,
                    question: str, document_id: uuid.UUID | None,
                    history: list[dict[str, Any]] | None) -> dict[str, Any]:
    from app.search.service import answer_question as _answer

    return _answer(conn, firm_id=firm_id, workspace_id=workspace_id, user_id=user_id,
                   question=question, document_id=document_id, history=history)


def search_passages(conn: Connection, *, firm_id: uuid.UUID, workspace_id: uuid.UUID, query: str,
                    document_id: uuid.UUID | None, limit: int) -> list[dict[str, Any]]:
    from app.search.service import search_passages as _search

    return _search(conn, firm_id=firm_id, workspace_id=workspace_id, query=query,
                   document_id=document_id, limit=limit)
