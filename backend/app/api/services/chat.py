"""Chat sessions and messages.

A session belongs to one user AND one workspace. Conversation history passed to the answer
engine comes only from the current session, so context never crosses workspaces or users.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.api.errors import not_found
from app.api.services import gateways
from app.db.session import row, rows

HISTORY_TURNS = 6  # messages (user + assistant) passed as conversational context
DEFAULT_TITLE = "New conversation"


def list_sessions(conn: Connection, workspace_id: uuid.UUID, user_id: uuid.UUID) -> list[dict[str, Any]]:
    return rows(conn.execute(
        text("SELECT id, title, created_at, updated_at FROM chat_sessions "
             "WHERE workspace_id = :w AND user_id = :u ORDER BY updated_at DESC"),
        {"w": workspace_id, "u": user_id},
    ))


def create_session(conn: Connection, *, firm_id: uuid.UUID, workspace_id: uuid.UUID, user_id: uuid.UUID,
                   title: str | None) -> dict[str, Any]:
    r = row(conn.execute(
        text("INSERT INTO chat_sessions (firm_id, workspace_id, user_id, title) VALUES (:f, :w, :u, :t) "
             "RETURNING id, title, created_at, updated_at"),
        {"f": firm_id, "w": workspace_id, "u": user_id, "t": title or DEFAULT_TITLE},
    ))
    assert r is not None
    return r


def require_session(conn: Connection, workspace_id: uuid.UUID, user_id: uuid.UUID, session_id: uuid.UUID,
                    *, for_update: bool = False) -> dict[str, Any]:
    """The session must belong to this user AND this workspace; anything else is not found.
    ``for_update`` serialises concurrent questions in one conversation (ordered history)."""
    lock = " FOR UPDATE" if for_update else ""
    s = row(conn.execute(
        text("SELECT id, title FROM chat_sessions WHERE id = :s AND workspace_id = :w AND user_id = :u" + lock),
        {"s": session_id, "w": workspace_id, "u": user_id},
    ))
    if s is None:
        raise not_found("Conversation")
    return s


def list_messages(conn: Connection, session_id: uuid.UUID) -> list[dict[str, Any]]:
    return rows(conn.execute(
        text("SELECT id, role, content, answer, created_at FROM chat_messages "
             "WHERE session_id = :s ORDER BY created_at, id"),
        {"s": session_id},
    ))


def _history(conn: Connection, session_id: uuid.UUID) -> list[dict[str, Any]]:
    recent = rows(conn.execute(
        text("SELECT role, content FROM chat_messages WHERE session_id = :s "
             "ORDER BY created_at DESC, id DESC LIMIT :n"),
        {"s": session_id, "n": HISTORY_TURNS},
    ))
    return list(reversed(recent))


def _insert_message(conn: Connection, *, firm_id: uuid.UUID, workspace_id: uuid.UUID, session_id: uuid.UUID,
                    role: str, content: str, answer: dict[str, Any] | None) -> dict[str, Any]:
    r = row(conn.execute(
        text(
            """
            INSERT INTO chat_messages (firm_id, workspace_id, session_id, role, content, answer, created_at)
            VALUES (:f, :w, :s, :role, :content, CAST(:answer AS jsonb), clock_timestamp())
            RETURNING id, role, content, answer, created_at
            """
        ),
        {"f": firm_id, "w": workspace_id, "s": session_id, "role": role, "content": content,
         "answer": json.dumps(answer, default=str) if answer is not None else None},
    ))
    assert r is not None
    return r


def ask(conn: Connection, *, firm_id: uuid.UUID, workspace_id: uuid.UUID, user_id: uuid.UUID,
        session: dict[str, Any], question: str, document_id: uuid.UUID | None) -> dict[str, Any]:
    if document_id is not None:
        in_workspace = conn.execute(
            text("SELECT 1 FROM documents WHERE id = :d AND workspace_id = :w"),
            {"d": document_id, "w": workspace_id},
        ).scalar_one_or_none()
        if not in_workspace:
            raise not_found("Document")

    history = _history(conn, session["id"])
    user_msg = _insert_message(conn, firm_id=firm_id, workspace_id=workspace_id, session_id=session["id"],
                               role="user", content=question, answer=None)
    answer = gateways.answer_question(conn, firm_id=firm_id, workspace_id=workspace_id, user_id=user_id,
                                      question=question, document_id=document_id, history=history or None)
    assistant_msg = _insert_message(conn, firm_id=firm_id, workspace_id=workspace_id, session_id=session["id"],
                                    role="assistant", content=str(answer.get("answer", "")), answer=answer)
    title = session["title"]
    if title == DEFAULT_TITLE:
        title = " ".join(question.split())[:80]
    conn.execute(text("UPDATE chat_sessions SET updated_at = now(), title = :t WHERE id = :s"),
                 {"t": title, "s": session["id"]})
    return {"user_message": user_msg, "assistant_message": assistant_msg}
