"""Public invitation endpoints (token in the URL is the credential)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from app.api.errors import ApiError
from app.api.schemas import AcceptInviteIn
from app.api.services import accounts
from app.api.services import invitations as inv_service
from app.db.session import system_tx, tenant_tx
from app.security.audit import audit
from app.security.deps import OptionalUserDep
from app.security.passwords import validate_password_policy
from app.security.rate_limit import hit
from app.security.sessions import client_ip, create_session, set_active_firm, set_session_cookie
from app.security.settings import get_security_settings

router = APIRouter(prefix="/invitations", tags=["invitations"])


def _limit(request: Request) -> str | None:
    ip = client_ip(request)
    hit(f"invite-lookup:ip:{ip}", get_security_settings().invite_lookup_rate_limit_per_minute, 60)
    return ip


@router.get("/{token}")
def get_invitation(token: str, request: Request) -> dict[str, Any]:
    _limit(request)
    with system_tx() as conn:
        inv = inv_service.lookup(conn, token)
    workspace_name = None
    if inv["workspace_id"]:
        with tenant_tx(inv["firm_id"]) as conn:
            workspace_name = conn.execute(text("SELECT name FROM workspaces WHERE id = :id"),
                                          {"id": inv["workspace_id"]}).scalar_one_or_none()
    return {"firm_name": inv["firm_name"], "email": inv["email"], "role": inv["role"],
            "workspace_name": workspace_name}


@router.post("/{token}/accept")
def accept_invitation(token: str, body: AcceptInviteIn, request: Request, response: Response,
                      user: OptionalUserDep) -> dict[str, Any]:
    ip = _limit(request)
    with system_tx() as conn:
        firm_id = inv_service.lookup(conn, token)["firm_id"]

    # One transaction for the whole acceptance. Global tables (users, memberships, sessions,
    # invitations) are reachable from a tenant transaction; tenant tables are scoped to the firm.
    with tenant_tx(firm_id) as conn:
        inv = inv_service.lookup(conn, token, for_update=True)
        existing = accounts.find_user_by_email(conn, inv["email"])
        new_cookie: str | None = None

        if existing is not None:
            if user is None or user.id != existing["id"]:
                raise ApiError(409, "login_required",
                               "An account already exists for this e-mail. Sign in as that user and open "
                               "the invitation link again.")
            user_id, session_id, csrf = user.id, user.session.id, user.session.csrf_token
        else:
            if not body.full_name or not body.password:
                raise ApiError(422, "validation_error", "Your name and a password are required.",
                               {"fields": [{"loc": ["body", "full_name"], "msg": "required"},
                                           {"loc": ["body", "password"], "msg": "required"}]})
            validate_password_policy(body.password, email=inv["email"])
            created = accounts.create_user(conn, email=inv["email"], password=body.password,
                                           full_name=body.full_name)
            if created is None:  # registered concurrently
                raise ApiError(409, "login_required", "An account already exists for this e-mail. Sign in first.")
            user_id = created
            new_cookie, session = create_session(conn, user_id=user_id, active_firm_id=firm_id,
                                                 user_agent=request.headers.get("user-agent"), ip=ip)
            session_id, csrf = session.id, session.csrf_token

        client_ws = inv["workspace_id"] if inv["role"] == "client" else None
        if client_ws is not None:
            ws_exists = conn.execute(text("SELECT 1 FROM workspaces WHERE id = :id AND archived_at IS NULL"),
                                     {"id": client_ws}).scalar_one_or_none()
            if not ws_exists:
                raise inv_service.INVALID_INVITATION
        if not accounts.add_membership(conn, firm_id=firm_id, user_id=user_id, role=inv["role"],
                                       client_workspace_id=client_ws):
            raise ApiError(409, "already_member", "You are already a member of this firm.")
        if inv["role"] == "accountant" and inv["workspace_id"]:
            conn.execute(
                text(
                    """
                    INSERT INTO workspace_assignments (firm_id, workspace_id, user_id, assigned_by)
                    SELECT w.firm_id, w.id, :u, i.created_by
                    FROM workspaces w JOIN invitations i ON i.id = :inv
                    WHERE w.id = :ws
                    ON CONFLICT (workspace_id, user_id) DO NOTHING
                    """
                ),
                {"u": user_id, "inv": inv["id"], "ws": inv["workspace_id"]},
            )
        inv_service.mark_accepted(conn, inv["id"])
        set_active_firm(conn, session_id, firm_id)
        audit(conn, firm_id=firm_id, user_id=user_id, action="invitation.accepted", target_type="invitation",
              target_id=inv["id"], ip=ip, meta={"role": inv["role"]})
        me = accounts.build_me(conn, user_id=user_id, active_firm_id=firm_id, csrf_token=csrf)

    if new_cookie:
        set_session_cookie(response, new_cookie)
    return me
