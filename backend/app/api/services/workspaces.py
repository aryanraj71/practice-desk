"""Workspace creation (shared by the API and the demo seed)."""
from __future__ import annotations

import secrets
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.api.services.accounts import slugify
from app.db.session import row


def create_workspace(conn: Connection, *, firm_id: uuid.UUID, name: str, created_by: uuid.UUID | None,
                     slug: str | None = None) -> dict[str, Any]:
    """Create a workspace (+ its index-state row). Used by the API and the seed."""
    base = slug or slugify(name)
    candidate = base
    for _ in range(8):
        ws = row(conn.execute(
            text(
                """
                INSERT INTO workspaces (firm_id, name, slug, created_by) VALUES (:f, :n, :s, :by)
                ON CONFLICT (firm_id, slug) DO NOTHING
                RETURNING id, name, slug, created_at
                """
            ),
            {"f": firm_id, "n": name, "s": candidate, "by": created_by},
        ))
        if ws is not None:
            conn.execute(
                text("INSERT INTO workspace_index_state (workspace_id, firm_id) VALUES (:w, :f) "
                     "ON CONFLICT (workspace_id) DO NOTHING"),
                {"w": ws["id"], "f": firm_id},
            )
            return ws
        candidate = f"{base}-{secrets.token_hex(2)}"
    raise RuntimeError("could not allocate a workspace slug")
