"""Invitations: the only way to join an existing firm.

Tokens are 256-bit random values shown once (in the invite URL); only their SHA-256 is stored.
The ``invitations`` table is not under RLS (it is read before any firm context exists), so
every firm-side query filters by ``firm_id`` explicitly.
"""
from __future__ import annotations

import secrets
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.api.errors import ApiError
from app.config import get_settings
from app.db.session import row, rows
from app.security.sessions import token_hash
from app.security.settings import get_security_settings

INVALID_INVITATION = ApiError(404, "invitation_invalid", "This invitation link is invalid or has expired.")


def create_invitation(conn: Connection, *, firm_id: uuid.UUID, created_by: uuid.UUID, email: str, role: str,
                      workspace_id: uuid.UUID | None) -> dict[str, Any]:
    """``conn`` is a tenant connection; the caller has validated ``workspace_id`` against the firm."""
    token = secrets.token_urlsafe(32)
    r = row(conn.execute(
        text(
            """
            INSERT INTO invitations (firm_id, email, role, workspace_id, token_hash, created_by, expires_at)
            VALUES (:f, :e, :r, :ws, :th, :by, now() + make_interval(hours => :ttl))
            RETURNING id, email, role, workspace_id, expires_at
            """
        ),
        {"f": firm_id, "e": email, "r": role, "ws": workspace_id, "th": token_hash(token), "by": created_by,
         "ttl": get_security_settings().invitation_ttl_hours},
    ))
    assert r is not None
    base = get_settings().public_base_url.rstrip("/")
    return {**r, "email": str(r["email"]), "invite_url": f"{base}/invite/{token}"}


def pending_invitations(conn: Connection, firm_id: uuid.UUID) -> list[dict[str, Any]]:
    out = rows(conn.execute(
        text(
            """
            SELECT i.id, i.email, i.role, i.workspace_id, w.name AS workspace_name, i.created_at, i.expires_at,
                   u.full_name AS invited_by
            FROM invitations i
            LEFT JOIN workspaces w ON w.id = i.workspace_id
            LEFT JOIN users u ON u.id = i.created_by
            WHERE i.firm_id = :f AND i.accepted_at IS NULL AND i.expires_at > now()
            ORDER BY i.created_at DESC
            """
        ),
        {"f": firm_id},
    ))
    for r in out:
        r["email"] = str(r["email"])
    return out


def lookup(conn: Connection, token: str, *, for_update: bool = False) -> dict[str, Any]:
    """Resolve a live invitation by token (global connection). Raises ``invitation_invalid``."""
    if not token or len(token) > 200:
        raise INVALID_INVITATION
    lock = " FOR UPDATE OF i" if for_update else ""
    r = row(conn.execute(
        text(
            "SELECT i.id, i.firm_id, f.name AS firm_name, i.email, i.role, i.workspace_id "
            "FROM invitations i JOIN firms f ON f.id = i.firm_id "
            "WHERE i.token_hash = :th AND i.accepted_at IS NULL AND i.expires_at > now()" + lock
        ),
        {"th": token_hash(token)},
    ))
    if r is None:
        raise INVALID_INVITATION
    r["email"] = str(r["email"])
    return r


def mark_accepted(conn: Connection, invitation_id: uuid.UUID) -> None:
    conn.execute(text("UPDATE invitations SET accepted_at = now() WHERE id = :id"), {"id": invitation_id})
