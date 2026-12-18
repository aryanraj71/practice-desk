"""Opaque server-side sessions.

The cookie carries a random 256-bit token; the database stores only its SHA-256, so a
database leak does not yield usable sessions. Each session also has its own CSRF token that
must be echoed in the ``X-CSRF-Token`` header on every state-changing request.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass

from fastapi import Request, Response
from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import get_settings
from app.db.session import row
from app.security.settings import get_security_settings

CSRF_HEADER = "X-CSRF-Token"


@dataclass(frozen=True)
class SessionInfo:
    id: uuid.UUID
    user_id: uuid.UUID
    active_firm_id: uuid.UUID | None
    csrf_token: str


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def constant_time_equals(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    return hmac.compare_digest(a.encode(), b.encode())


def create_session(conn: Connection, *, user_id: uuid.UUID, active_firm_id: uuid.UUID | None,
                   user_agent: str | None, ip: str | None) -> tuple[str, SessionInfo]:
    """Insert a new session and return ``(cookie_token, info)``. Always a fresh token
    (prevents session fixation)."""
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    ttl = get_settings().session_ttl_hours
    r = row(conn.execute(
        text(
            """
            INSERT INTO sessions (token_hash, user_id, active_firm_id, csrf_token, user_agent, ip, expires_at)
            VALUES (:th, :uid, :fid, :csrf, :ua, :ip, now() + make_interval(hours => :ttl))
            RETURNING id
            """
        ),
        {"th": token_hash(token), "uid": user_id, "fid": active_firm_id, "csrf": csrf,
         "ua": (user_agent or "")[:300] or None, "ip": ip, "ttl": ttl},
    ))
    assert r is not None
    return token, SessionInfo(r["id"], user_id, active_firm_id, csrf)


def load_session(conn: Connection, token: str) -> SessionInfo | None:
    """Resolve a cookie token to a live session and apply sliding expiry."""
    if not token or len(token) > 200:
        return None
    s = get_settings()
    sec = get_security_settings()
    r = row(conn.execute(
        text(
            """
            SELECT s.id, s.user_id, s.active_firm_id, s.csrf_token,
                   s.last_seen_at < now() - make_interval(secs => :refresh) AS stale
            FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = :th AND s.revoked_at IS NULL AND s.expires_at > now()
              AND u.is_active
            """
        ),
        {"th": token_hash(token), "refresh": sec.session_refresh_seconds},
    ))
    if r is None:
        return None
    if r["stale"]:
        conn.execute(
            text(
                """
                UPDATE sessions SET last_seen_at = now(),
                  expires_at = least(now() + make_interval(hours => :ttl),
                                     created_at + make_interval(hours => :absmax))
                WHERE id = :id
                """
            ),
            {"id": r["id"], "ttl": s.session_ttl_hours, "absmax": sec.session_absolute_max_hours},
        )
    return SessionInfo(r["id"], r["user_id"], r["active_firm_id"], r["csrf_token"])


def revoke_session(conn: Connection, session_id: uuid.UUID) -> None:
    conn.execute(text("UPDATE sessions SET revoked_at = now() WHERE id = :id AND revoked_at IS NULL"),
                 {"id": session_id})


def set_active_firm(conn: Connection, session_id: uuid.UUID, firm_id: uuid.UUID | None) -> None:
    conn.execute(text("UPDATE sessions SET active_firm_id = :f WHERE id = :id"),
                 {"f": firm_id, "id": session_id})


# ----------------------------------------------------------------------------- cookies
def set_session_cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        s.session_cookie_name, token,
        max_age=get_security_settings().session_absolute_max_hours * 3600,
        httponly=True, secure=s.cookie_secure or s.is_production, samesite="lax", path="/",
    )


def clear_session_cookie(response: Response) -> None:
    s = get_settings()
    response.delete_cookie(s.session_cookie_name, path="/", httponly=True,
                           secure=s.cookie_secure or s.is_production, samesite="lax")


def read_session_cookie(request: Request) -> str | None:
    return request.cookies.get(get_settings().session_cookie_name)


def client_ip(request: Request) -> str | None:
    """Peer address, or the address added by the N-th trusted proxy in X-Forwarded-For."""
    hops = get_security_settings().trusted_proxy_hops
    if hops > 0:
        forwarded = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(forwarded) >= hops:
            return forwarded[-hops][:64]
    return request.client.host if request.client else None
