"""Authentication: signup, login, logout, current user, firm switching."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response
from sqlalchemy import text

from app.api.errors import ApiError, not_found
from app.api.schemas import LoginIn, SignupIn, SwitchFirmIn
from app.api.services import accounts
from app.config import get_settings
from app.db.session import row, system_tx, tenant_tx
from app.security.audit import audit
from app.security.deps import UserDep
from app.security.passwords import hash_password, needs_rehash, validate_password_policy, verify_password
from app.security.rate_limit import hashed, hit
from app.security.sessions import (
    clear_session_cookie,
    client_ip,
    create_session,
    revoke_session,
    set_active_firm,
    set_session_cookie,
)
from app.security.settings import get_security_settings

router = APIRouter(prefix="/auth", tags=["auth"])

_INVALID_CREDENTIALS = ApiError(401, "invalid_credentials", "Incorrect e-mail or password.")


@router.post("/signup", status_code=201)
def signup(body: SignupIn, request: Request, response: Response) -> dict[str, Any]:
    """Create a NEW firm with the caller as owner. Never joins an existing firm (that needs an
    invitation), whatever the firm name."""
    ip = client_ip(request)
    hit(f"signup:ip:{ip}", get_security_settings().signup_rate_limit_per_hour, 3600)
    validate_password_policy(body.password, email=body.email)

    with system_tx() as conn:
        user_id = accounts.create_user(conn, email=body.email, password=body.password, full_name=body.full_name)
        if user_id is None:
            raise ApiError(409, "email_unavailable",
                           "An account with this e-mail already exists. Sign in instead.")
        firm_id = accounts.create_firm(conn, name=body.firm_name)
        accounts.add_membership(conn, firm_id=firm_id, user_id=user_id, role="owner")
        token, session = create_session(conn, user_id=user_id, active_firm_id=firm_id,
                                        user_agent=request.headers.get("user-agent"), ip=ip)
        me = accounts.build_me(conn, user_id=user_id, active_firm_id=firm_id, csrf_token=session.csrf_token)
    with tenant_tx(firm_id) as conn:
        audit(conn, firm_id=firm_id, user_id=user_id, action="auth.signup", target_type="firm",
              target_id=firm_id, ip=ip)
    set_session_cookie(response, token)
    return me


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response) -> dict[str, Any]:
    ip = client_ip(request)
    limit = get_settings().login_rate_limit_per_minute
    email = body.email.strip().lower()
    hit(f"login:email:{hashed(email)}", limit, 60)  # slows guessing against one account
    hit(f"login:ip:{ip}", limit * 5, 60)             # slows spraying from one address

    with system_tx() as conn:
        user = accounts.find_user_by_email(conn, email)
        ok = verify_password(user["password_hash"] if user else None, body.password)
        if not ok or user is None or not user["is_active"]:
            raise _INVALID_CREDENTIALS
        if needs_rehash(user["password_hash"]):
            conn.execute(text("UPDATE users SET password_hash = :h WHERE id = :id"),
                         {"h": hash_password(body.password), "id": user["id"]})
        firm_id = accounts.default_firm(conn, user["id"])
        token, session = create_session(conn, user_id=user["id"], active_firm_id=firm_id,
                                        user_agent=request.headers.get("user-agent"), ip=ip)
        me = accounts.build_me(conn, user_id=user["id"], active_firm_id=firm_id, csrf_token=session.csrf_token)
    if firm_id is not None:
        with tenant_tx(firm_id) as conn:
            audit(conn, firm_id=firm_id, user_id=user["id"], action="auth.login", ip=ip)
    set_session_cookie(response, token)
    return me


@router.post("/logout", status_code=204)
def logout(user: UserDep) -> Response:
    with system_tx() as conn:
        revoke_session(conn, user.session.id)
    response = Response(status_code=204)
    clear_session_cookie(response)
    return response


@router.get("/me")
def me(user: UserDep) -> dict[str, Any]:
    with system_tx() as conn:
        return accounts.build_me(conn, user_id=user.id, active_firm_id=user.session.active_firm_id,
                                 csrf_token=user.session.csrf_token)


@router.post("/switch-firm")
def switch_firm(body: SwitchFirmIn, user: UserDep) -> dict[str, Any]:
    with system_tx() as conn:
        member = row(conn.execute(
            text("SELECT 1 AS ok FROM memberships WHERE firm_id = :f AND user_id = :u"),
            {"f": body.firm_id, "u": user.id},
        ))
        if member is None:
            raise not_found("Firm")
        set_active_firm(conn, user.session.id, body.firm_id)
        return accounts.build_me(conn, user_id=user.id, active_firm_id=body.firm_id,
                                 csrf_token=user.session.csrf_token)
