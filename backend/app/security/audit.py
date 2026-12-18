"""Append-only audit trail of security-relevant actions (tenant scoped, under RLS)."""
from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection


def audit(conn: Connection, *, firm_id: uuid.UUID, user_id: uuid.UUID | None, action: str,
          target_type: str | None = None, target_id: Any = None, ip: str | None = None,
          meta: dict[str, Any] | None = None) -> None:
    """Record an action. ``conn`` must be a ``tenant_tx(firm_id)`` connection.

    ``meta`` holds identifiers and small labels only - never document content or secrets.
    """
    conn.execute(
        text(
            """
            INSERT INTO audit_log (firm_id, user_id, action, target_type, target_id, ip, meta)
            VALUES (:firm, :user, :action, :tt, :tid, :ip, CAST(:meta AS jsonb))
            """
        ),
        {"firm": firm_id, "user": user_id, "action": action, "tt": target_type,
         "tid": str(target_id) if target_id is not None else None, "ip": ip,
         "meta": json.dumps(meta or {}, default=str)},
    )
