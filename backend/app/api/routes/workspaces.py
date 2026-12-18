"""Client workspaces and accountant assignments."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Response
from sqlalchemy import text

from app.api.errors import ApiError, not_found
from app.api.schemas import AssignmentIn, WorkspaceIn
from app.api.services.workspaces import create_workspace
from app.config import get_settings
from app.db.session import row, rows
from app.security.audit import audit
from app.security.deps import AdminDep, ConnDep, FirmDep, WorkspaceAdminDep, WorkspaceDep, visible_workspaces_filter

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

_COUNTS_SQL = """
    json_build_object(
      'total',      count(d.id),
      'ready',      count(d.id) FILTER (WHERE d.status = 'ready'),
      'processing', count(d.id) FILTER (WHERE d.status = 'processing'),
      'queued',     count(d.id) FILTER (WHERE d.status = 'queued'),
      'failed',     count(d.id) FILTER (WHERE d.status = 'failed')
    ) AS document_counts
"""


@router.get("")
def list_workspaces(ctx: FirmDep, conn: ConnDep) -> list[dict[str, Any]]:
    where, params = visible_workspaces_filter(ctx)
    return rows(conn.execute(
        text(
            f"""
            SELECT w.id, w.name, w.slug, w.created_at, {_COUNTS_SQL}
            FROM workspaces w LEFT JOIN documents d ON d.workspace_id = w.id
            WHERE {where}
            GROUP BY w.id ORDER BY w.name
            """
        ),
        params,
    ))


@router.post("", status_code=201)
def create(body: WorkspaceIn, ctx: AdminDep, conn: ConnDep) -> dict[str, Any]:
    ws = create_workspace(conn, firm_id=ctx.firm_id, name=body.name, created_by=ctx.user.id)
    audit(conn, firm_id=ctx.firm_id, user_id=ctx.user.id, action="workspace.created", target_type="workspace",
          target_id=ws["id"], ip=ctx.user.ip)
    return {**ws, "document_counts": {"total": 0, "ready": 0, "processing": 0, "queued": 0, "failed": 0}}


@router.get("/{workspace_id}")
def get_workspace(ws: WorkspaceDep) -> dict[str, Any]:
    conn, s = ws.conn, get_settings()
    counts = row(conn.execute(
        text(f"SELECT {_COUNTS_SQL}, count(d.id) FILTER (WHERE d.mime_type = 'application/pdf') AS pdfs "
             "FROM documents d WHERE d.workspace_id = :w"),
        {"w": ws.id},
    )) or {}
    # Owners/admins (see everything) + accountants assigned here + clients of this workspace.
    members = rows(conn.execute(
        text(
            """
            SELECT u.id AS user_id, u.full_name, m.role
            FROM memberships m JOIN users u ON u.id = m.user_id
            WHERE m.firm_id = :f AND (
                  m.role IN ('owner','admin')
               OR (m.role = 'accountant' AND EXISTS (
                     SELECT 1 FROM workspace_assignments a WHERE a.workspace_id = :w AND a.user_id = m.user_id))
               OR (m.role = 'client' AND m.client_workspace_id = :w))
            ORDER BY array_position(ARRAY['owner','admin','accountant','client'], m.role), u.full_name
            """
        ),
        {"f": ws.firm_id, "w": ws.id},
    ))
    return {
        "id": ws.id, "name": ws.name, "slug": ws.slug, "created_at": ws.created_at,
        "document_counts": counts.get("document_counts"),
        "members": members,
        "limits": {
            "max_upload_bytes": s.max_upload_bytes,
            "max_files_per_batch": s.max_files_per_batch,
            "max_pdfs_per_workspace": s.max_pdfs_per_workspace,
            "max_pdf_pages": s.max_pdf_pages,
            "pdf_count": counts.get("pdfs", 0),
            "accepted_types": ["application/pdf", "image/png", "image/jpeg"],
        },
    }


@router.post("/{workspace_id}/assignments", status_code=201)
def assign(body: AssignmentIn, ws: WorkspaceAdminDep) -> dict[str, Any]:
    conn = ws.conn
    role = conn.execute(text("SELECT role FROM memberships WHERE firm_id = :f AND user_id = :u"),
                        {"f": ws.firm_id, "u": body.user_id}).scalar_one_or_none()
    if role is None:
        raise not_found("Member")
    if role != "accountant":
        raise ApiError(422, "invalid_assignee", "Only accountants are assigned to workspaces; "
                                                "owners and admins already see every workspace.")
    conn.execute(
        text("INSERT INTO workspace_assignments (firm_id, workspace_id, user_id, assigned_by) "
             "VALUES (:f, :w, :u, :by) ON CONFLICT (workspace_id, user_id) DO NOTHING"),
        {"f": ws.firm_id, "w": ws.id, "u": body.user_id, "by": ws.ctx.user.id},
    )
    audit(conn, firm_id=ws.firm_id, user_id=ws.ctx.user.id, action="workspace.assigned", target_type="workspace",
          target_id=ws.id, ip=ws.ctx.user.ip, meta={"user_id": body.user_id})
    return {"workspace_id": ws.id, "user_id": body.user_id}


@router.delete("/{workspace_id}/assignments/{user_id}", status_code=204)
def unassign(user_id: uuid.UUID, ws: WorkspaceAdminDep) -> Response:
    deleted = ws.conn.execute(
        text("DELETE FROM workspace_assignments WHERE workspace_id = :w AND user_id = :u RETURNING id"),
        {"w": ws.id, "u": user_id},
    ).scalar_one_or_none()
    if deleted is None:
        raise not_found("Assignment")
    audit(ws.conn, firm_id=ws.firm_id, user_id=ws.ctx.user.id, action="workspace.unassigned",
          target_type="workspace", target_id=ws.id, ip=ws.ctx.user.ip, meta={"user_id": user_id})
    return Response(status_code=204)
