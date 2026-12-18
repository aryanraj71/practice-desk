"""Users, firms, memberships and the ``Me`` view. All functions take an open connection.

``users``, ``firms`` and ``memberships`` are global tables (no RLS); every query here
filters explicitly by user or firm id.
"""
from __future__ import annotations

import re
import secrets
import unicodedata
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.db.session import row, rows
from app.security.passwords import hash_password


def slugify(value: str, max_len: int = 48) -> str:
    v = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    v = re.sub(r"[^a-z0-9]+", "-", v.lower()).strip("-")
    return (v[:max_len].strip("-")) or "item"


def find_user_by_email(conn: Connection, email: str) -> dict | None:
    return row(conn.execute(
        text("SELECT id, email, full_name, password_hash, is_active FROM users WHERE email = :e"),
        {"e": email},
    ))


def create_user(conn: Connection, *, email: str, password: str, full_name: str) -> uuid.UUID | None:
    """Returns None if the e-mail is already registered (race-safe)."""
    return conn.execute(
        text("INSERT INTO users (email, password_hash, full_name) VALUES (:e, :h, :n) "
             "ON CONFLICT (email) DO NOTHING RETURNING id"),
        {"e": email, "h": hash_password(password), "n": full_name},
    ).scalar_one_or_none()


def create_firm(conn: Connection, *, name: str, is_solo: bool = False, slug: str | None = None) -> uuid.UUID:
    """Always creates a NEW firm. Names are not unique; the slug gets a random suffix on clash."""
    base = slug or slugify(name)
    candidate = base
    for _ in range(8):
        firm_id = conn.execute(
            text("INSERT INTO firms (name, slug, is_solo) VALUES (:n, :s, :solo) "
                 "ON CONFLICT (slug) DO NOTHING RETURNING id"),
            {"n": name, "s": candidate, "solo": is_solo},
        ).scalar_one_or_none()
        if firm_id is not None:
            return firm_id
        candidate = f"{base}-{secrets.token_hex(3)}"
    raise RuntimeError("could not allocate a firm slug")


def add_membership(conn: Connection, *, firm_id: uuid.UUID, user_id: uuid.UUID, role: str,
                   client_workspace_id: uuid.UUID | None = None) -> bool:
    """Returns False if the user is already a member of the firm."""
    created = conn.execute(
        text("INSERT INTO memberships (firm_id, user_id, role, client_workspace_id) "
             "VALUES (:f, :u, :r, :cw) ON CONFLICT (firm_id, user_id) DO NOTHING RETURNING id"),
        {"f": firm_id, "u": user_id, "r": role, "cw": client_workspace_id},
    ).scalar_one_or_none()
    return created is not None


def memberships_of(conn: Connection, user_id: uuid.UUID) -> list[dict]:
    return rows(conn.execute(
        text(
            """
            SELECT m.firm_id, f.name AS firm_name, m.role, m.client_workspace_id
            FROM memberships m JOIN firms f ON f.id = m.firm_id
            WHERE m.user_id = :u
            ORDER BY (m.role = 'owner') DESC, m.created_at, f.name
            """
        ),
        {"u": user_id},
    ))


def default_firm(conn: Connection, user_id: uuid.UUID) -> uuid.UUID | None:
    ms = memberships_of(conn, user_id)
    return ms[0]["firm_id"] if ms else None


def build_me(conn: Connection, *, user_id: uuid.UUID, active_firm_id: uuid.UUID | None,
             csrf_token: str) -> dict[str, Any]:
    u = row(conn.execute(text("SELECT id, email, full_name FROM users WHERE id = :id"), {"id": user_id}))
    assert u is not None
    ms = memberships_of(conn, user_id)
    active = next((m for m in ms if m["firm_id"] == active_firm_id), None)
    return {
        "user": {"id": u["id"], "email": str(u["email"]), "full_name": u["full_name"]},
        "active_firm": (
            {"id": active["firm_id"], "name": active["firm_name"], "role": active["role"]} if active else None
        ),
        "memberships": ms,
        "csrf_token": csrf_token,
    }
