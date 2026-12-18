"""FastAPI dependencies implementing authentication, CSRF and the tenancy rules (CONTRACT §1).

Layering: ``current_user`` (session + CSRF + per-user rate limit) → ``firm_context`` (active
firm + role, re-read from memberships on every request so revocation is immediate) →
``tenant_conn`` (one RLS-scoped transaction per request) → ``workspace_access`` (visibility).

Anything the caller may not see is reported as 404 ``not_found`` so ids from other
workspaces or other firms are indistinguishable from ids that do not exist.
"""
from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.api.errors import ApiError, forbidden, not_found, unauthenticated
from app.config import get_settings
from app.db.session import row, system_tx, tenant_tx
from app.security.rate_limit import hit
from app.security.sessions import (
    CSRF_HEADER,
    SessionInfo,
    client_ip,
    constant_time_equals,
    load_session,
    read_session_cookie,
)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
ADMIN_ROLES = frozenset({"owner", "admin"})


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    email: str
    full_name: str
    session: SessionInfo
    ip: str | None


@dataclass(frozen=True)
class FirmContext:
    user: CurrentUser
    firm_id: uuid.UUID
    firm_name: str
    role: str
    client_workspace_id: uuid.UUID | None

    @property
    def is_admin(self) -> bool:
        return self.role in ADMIN_ROLES


@dataclass(frozen=True)
class WorkspaceScope:
    ctx: FirmContext
    conn: Connection
    id: uuid.UUID
    name: str
    slug: str
    created_at: object

    @property
    def firm_id(self) -> uuid.UUID:
        return self.ctx.firm_id


def parse_uuid(value: str, what: str = "Resource") -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise not_found(what) from None


# ----------------------------------------------------------------------------- user
def _resolve_user(request: Request) -> CurrentUser | None:
    token = read_session_cookie(request)
    if not token:
        return None
    with system_tx() as conn:
        session = load_session(conn, token)
        if session is None:
            return None
        u = row(conn.execute(text("SELECT id, email, full_name FROM users WHERE id = :id"),
                             {"id": session.user_id}))
    if u is None:
        return None
    return CurrentUser(u["id"], str(u["email"]), u["full_name"], session, client_ip(request))


def _enforce_csrf(request: Request, user: CurrentUser) -> None:
    if request.method in SAFE_METHODS:
        return
    if not constant_time_equals(request.headers.get(CSRF_HEADER), user.session.csrf_token):
        raise ApiError(403, "csrf_failed", "Missing or invalid CSRF token. Reload the page and try again.")


def current_user(request: Request) -> CurrentUser:
    user = _resolve_user(request)
    if user is None:
        raise unauthenticated()
    _enforce_csrf(request, user)
    hit(f"user:{user.id}", get_settings().api_rate_limit_per_minute, 60)
    request.state.user_id = str(user.id)
    return user


def optional_user(request: Request) -> CurrentUser | None:
    """For endpoints usable both anonymously and signed in (e.g. accepting an invitation).
    A present session is held to the same CSRF rule as everywhere else."""
    user = _resolve_user(request)
    if user is not None:
        _enforce_csrf(request, user)
        request.state.user_id = str(user.id)
    return user


# ----------------------------------------------------------------------------- firm
def firm_context(user: Annotated[CurrentUser, Depends(current_user)]) -> FirmContext:
    firm_id = user.session.active_firm_id
    if firm_id is None:
        raise ApiError(403, "no_active_firm", "Select a firm to continue.")
    with system_tx() as conn:
        m = row(conn.execute(
            text(
                """
                SELECT m.role, m.client_workspace_id, f.name AS firm_name
                FROM memberships m JOIN firms f ON f.id = m.firm_id
                WHERE m.firm_id = :f AND m.user_id = :u
                """
            ),
            {"f": firm_id, "u": user.id},
        ))
    if m is None:  # membership was removed after the session picked this firm
        raise ApiError(403, "no_active_firm", "You no longer have access to this firm.")
    return FirmContext(user, firm_id, m["firm_name"], m["role"], m["client_workspace_id"])


def tenant_conn(ctx: Annotated[FirmContext, Depends(firm_context)]) -> Iterator[Connection]:
    """One RLS-scoped transaction for the whole request; committed when the handler returns,
    rolled back if it raises."""
    with tenant_tx(ctx.firm_id) as conn:
        yield conn


def require_role(*roles: str) -> Callable[..., FirmContext]:
    allowed = frozenset(roles)

    def dependency(ctx: Annotated[FirmContext, Depends(firm_context)]) -> FirmContext:
        if ctx.role not in allowed:
            raise forbidden()
        return ctx

    return dependency


require_admin = require_role("owner", "admin")


# ----------------------------------------------------------------------------- workspaces
def visible_workspaces_filter(ctx: FirmContext) -> tuple[str, dict]:
    """SQL predicate over alias ``w`` selecting the workspaces ``ctx`` may see.

    The predicate is chosen from fixed strings by role; all values are bound parameters.
    """
    params: dict = {"vw_firm": ctx.firm_id, "vw_user": ctx.user.id, "vw_client_ws": ctx.client_workspace_id}
    if ctx.role in ADMIN_ROLES:
        sql = "w.firm_id = :vw_firm"
    elif ctx.role == "accountant":
        sql = ("w.firm_id = :vw_firm AND EXISTS (SELECT 1 FROM workspace_assignments a "
               "WHERE a.workspace_id = w.id AND a.user_id = :vw_user)")
    elif ctx.role == "client":
        sql = "w.firm_id = :vw_firm AND w.id = CAST(:vw_client_ws AS uuid)"
    else:  # unknown role: fail closed
        sql = "false"
    return f"({sql} AND w.archived_at IS NULL)", params


def load_visible_workspace(conn: Connection, ctx: FirmContext, workspace_id: uuid.UUID) -> dict | None:
    where, params = visible_workspaces_filter(ctx)
    return row(conn.execute(
        text(f"SELECT w.id, w.name, w.slug, w.created_at FROM workspaces w WHERE w.id = :ws AND {where}"),
        {**params, "ws": workspace_id},
    ))


def workspace_access(
    workspace_id: str,
    ctx: Annotated[FirmContext, Depends(firm_context)],
    conn: Annotated[Connection, Depends(tenant_conn)],
) -> WorkspaceScope:
    ws_id = parse_uuid(workspace_id, "Workspace")
    ws = load_visible_workspace(conn, ctx, ws_id)
    if ws is None:
        raise not_found("Workspace")
    return WorkspaceScope(ctx, conn, ws["id"], ws["name"], ws["slug"], ws["created_at"])


def workspace_admin_access(scope: Annotated[WorkspaceScope, Depends(workspace_access)]) -> WorkspaceScope:
    if not scope.ctx.is_admin:
        raise forbidden()
    return scope


# Annotated aliases keep route signatures short and uniform.
UserDep = Annotated[CurrentUser, Depends(current_user)]
OptionalUserDep = Annotated[CurrentUser | None, Depends(optional_user)]
FirmDep = Annotated[FirmContext, Depends(firm_context)]
AdminDep = Annotated[FirmContext, Depends(require_admin)]
ConnDep = Annotated[Connection, Depends(tenant_conn)]
WorkspaceDep = Annotated[WorkspaceScope, Depends(workspace_access)]
WorkspaceAdminDep = Annotated[WorkspaceScope, Depends(workspace_admin_access)]
