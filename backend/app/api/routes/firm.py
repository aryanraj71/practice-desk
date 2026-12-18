"""Firm administration (owner/admin only)."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Response
from sqlalchemy import text

from app.api.errors import ApiError, forbidden, not_found
from app.api.schemas import InviteIn, MemberRoleIn
from app.api.services import invitations as inv_service
from app.api.services import ops as ops_service
from app.db.session import row, rows
from app.security.audit import audit
from app.security.deps import AdminDep, ConnDep
from app.security.rate_limit import hit
from app.security.settings import get_security_settings

router = APIRouter(prefix="/firm", tags=["firm"])


@router.get("")
def get_firm(ctx: AdminDep, conn: ConnDep) -> dict[str, Any]:
    firm = row(conn.execute(text("SELECT id, name, slug, is_solo, created_at FROM firms WHERE id = :f"),
                            {"f": ctx.firm_id}))
    if firm is None:
        raise not_found("Firm")
    counts = row(conn.execute(
        text(
            """
            SELECT (SELECT count(*) FROM memberships WHERE firm_id = :f) AS members,
                   (SELECT count(*) FROM workspaces WHERE archived_at IS NULL) AS workspaces,
                   (SELECT count(*) FROM documents) AS documents
            """
        ),
        {"f": ctx.firm_id},
    ))
    return {**firm, "counts": counts}


@router.get("/members")
def list_members(ctx: AdminDep, conn: ConnDep) -> list[dict[str, Any]]:
    members = rows(conn.execute(
        text(
            """
            SELECT u.id AS user_id, u.email, u.full_name, m.role, m.client_workspace_id, m.created_at AS joined_at,
                   coalesce((
                     SELECT json_agg(json_build_object('id', w.id, 'name', w.name) ORDER BY w.name)
                     FROM workspace_assignments a JOIN workspaces w ON w.id = a.workspace_id
                     WHERE a.user_id = m.user_id AND w.archived_at IS NULL
                   ), '[]'::json) AS workspaces
            FROM memberships m JOIN users u ON u.id = m.user_id
            WHERE m.firm_id = :f
            ORDER BY array_position(ARRAY['owner','admin','accountant','client'], m.role), u.full_name
            """
        ),
        {"f": ctx.firm_id},
    ))
    for m in members:
        m["email"] = str(m["email"])
    return members


def _load_member(conn, firm_id: uuid.UUID, user_id: uuid.UUID) -> dict:
    m = row(conn.execute(
        text("SELECT role FROM memberships WHERE firm_id = :f AND user_id = :u FOR UPDATE"),
        {"f": firm_id, "u": user_id},
    ))
    if m is None:
        raise not_found("Member")
    return m


def _owner_count(conn, firm_id: uuid.UUID) -> int:
    return conn.execute(text("SELECT count(*) FROM memberships WHERE firm_id = :f AND role = 'owner'"),
                        {"f": firm_id}).scalar_one()


@router.patch("/members/{user_id}")
def change_role(user_id: uuid.UUID, body: MemberRoleIn, ctx: AdminDep, conn: ConnDep) -> dict[str, Any]:
    member = _load_member(conn, ctx.firm_id, user_id)
    if "owner" in (member["role"], body.role) and ctx.role != "owner":
        raise forbidden("Only an owner can grant or remove the owner role.")
    if member["role"] == "client":
        raise ApiError(400, "invalid_role_change", "Client users cannot be promoted; invite them as staff instead.")
    if member["role"] == "owner" and body.role != "owner" and _owner_count(conn, ctx.firm_id) <= 1:
        raise ApiError(409, "last_owner", "A firm must keep at least one owner.")
    conn.execute(
        text("UPDATE memberships SET role = :r, client_workspace_id = NULL WHERE firm_id = :f AND user_id = :u"),
        {"r": body.role, "f": ctx.firm_id, "u": user_id},
    )
    if body.role != "accountant":  # assignments only mean something for accountants
        conn.execute(text("DELETE FROM workspace_assignments WHERE user_id = :u"), {"u": user_id})
    audit(conn, firm_id=ctx.firm_id, user_id=ctx.user.id, action="member.role_changed", target_type="user",
          target_id=user_id, ip=ctx.user.ip, meta={"from": member["role"], "to": body.role})
    return {"user_id": user_id, "role": body.role}


@router.delete("/members/{user_id}", status_code=204)
def remove_member(user_id: uuid.UUID, ctx: AdminDep, conn: ConnDep) -> Response:
    member = _load_member(conn, ctx.firm_id, user_id)
    if member["role"] == "owner" and ctx.role != "owner":
        raise forbidden("Only an owner can remove an owner.")
    if member["role"] == "owner" and _owner_count(conn, ctx.firm_id) <= 1:
        raise ApiError(409, "last_owner", "A firm must keep at least one owner.")
    conn.execute(text("DELETE FROM workspace_assignments WHERE user_id = :u"), {"u": user_id})
    conn.execute(text("DELETE FROM memberships WHERE firm_id = :f AND user_id = :u"),
                 {"f": ctx.firm_id, "u": user_id})
    # Access is re-checked against memberships on every request; also drop the firm from sessions.
    conn.execute(text("UPDATE sessions SET active_firm_id = NULL WHERE user_id = :u AND active_firm_id = :f"),
                 {"u": user_id, "f": ctx.firm_id})
    audit(conn, firm_id=ctx.firm_id, user_id=ctx.user.id, action="member.removed", target_type="user",
          target_id=user_id, ip=ctx.user.ip, meta={"role": member["role"]})
    return Response(status_code=204)


@router.post("/invitations", status_code=201)
def create_invitation(body: InviteIn, ctx: AdminDep, conn: ConnDep) -> dict[str, Any]:
    hit(f"invite:user:{ctx.user.id}", get_security_settings().invite_rate_limit_per_hour, 3600)
    if body.role == "admin" and ctx.role != "owner":
        raise forbidden("Only an owner can invite admins.")
    if body.role == "client" and body.workspace_id is None:
        raise ApiError(422, "workspace_required", "Choose the client workspace this person may access.")
    if body.role == "admin" and body.workspace_id is not None:
        raise ApiError(422, "validation_error", "Admins see every workspace; do not pass a workspace.")
    if body.workspace_id is not None:
        exists = conn.execute(text("SELECT 1 FROM workspaces WHERE id = :id AND archived_at IS NULL"),
                              {"id": body.workspace_id}).scalar_one_or_none()
        if not exists:  # RLS: another firm's workspace id is simply not found
            raise not_found("Workspace")
    already = conn.execute(
        text("SELECT 1 FROM memberships m JOIN users u ON u.id = m.user_id WHERE m.firm_id = :f AND u.email = :e"),
        {"f": ctx.firm_id, "e": body.email},
    ).scalar_one_or_none()
    if already:
        raise ApiError(409, "already_member", "This person is already a member of the firm.")
    inv = inv_service.create_invitation(conn, firm_id=ctx.firm_id, created_by=ctx.user.id, email=body.email,
                                        role=body.role, workspace_id=body.workspace_id)
    audit(conn, firm_id=ctx.firm_id, user_id=ctx.user.id, action="invitation.created", target_type="invitation",
          target_id=inv["id"], ip=ctx.user.ip, meta={"role": body.role, "workspace_id": body.workspace_id})
    return inv


@router.get("/invitations")
def list_invitations(ctx: AdminDep, conn: ConnDep) -> list[dict[str, Any]]:
    return inv_service.pending_invitations(conn, ctx.firm_id)


@router.get("/ops")
def ops(ctx: AdminDep, conn: ConnDep) -> dict[str, Any]:
    return ops_service.firm_ops(conn, ctx.firm_id)
