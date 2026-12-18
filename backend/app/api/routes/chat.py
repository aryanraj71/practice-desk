"""Workspace chat: sessions are private to one user in one workspace."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.schemas import ChatMessageIn, ChatSessionIn
from app.api.services import chat as chat_service
from app.security.deps import WorkspaceDep, parse_uuid

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["chat"])


@router.get("/chat/sessions")
def list_sessions(ws: WorkspaceDep) -> list[dict[str, Any]]:
    return chat_service.list_sessions(ws.conn, ws.id, ws.ctx.user.id)


@router.post("/chat/sessions", status_code=201)
def create_session(ws: WorkspaceDep, body: ChatSessionIn | None = None) -> dict[str, Any]:
    return chat_service.create_session(ws.conn, firm_id=ws.firm_id, workspace_id=ws.id, user_id=ws.ctx.user.id,
                                       title=body.title if body else None)


@router.get("/chat/sessions/{session_id}/messages")
def list_messages(session_id: str, ws: WorkspaceDep) -> list[dict[str, Any]]:
    session = chat_service.require_session(ws.conn, ws.id, ws.ctx.user.id, parse_uuid(session_id, "Conversation"))
    return chat_service.list_messages(ws.conn, session["id"])


@router.post("/chat/sessions/{session_id}/messages")
def post_message(session_id: str, body: ChatMessageIn, ws: WorkspaceDep) -> dict[str, Any]:
    session = chat_service.require_session(ws.conn, ws.id, ws.ctx.user.id, parse_uuid(session_id, "Conversation"),
                                           for_update=True)
    return chat_service.ask(ws.conn, firm_id=ws.firm_id, workspace_id=ws.id, user_id=ws.ctx.user.id,
                            session=session, question=body.question.strip(), document_id=body.document_id)
