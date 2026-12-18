"""Database access.

Two kinds of connection scope exist and every query must use one of them:

* ``tenant_tx(firm_id)``  - a transaction with ``app.firm_id`` set (SET LOCAL semantics).
  Row-level security policies restrict every tenant table to that firm. Use it for all
  workspace / document / chunk / chat / cache access.
* ``system_tx()``         - a transaction without tenant context. RLS-protected tables return
  nothing here (fail closed). Use it only for global tables: users, firms, memberships,
  sessions, invitations, rate_limits, jobs.

All SQL is written with bound parameters (``text("... :name")``). String formatting of
values into SQL is forbidden.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Connection

from app.config import get_settings

_settings = get_settings()

engine = create_engine(
    _settings.database_url,
    pool_size=_settings.db_pool_size,
    max_overflow=5,
    pool_pre_ping=True,
    pool_recycle=300,
    future=True,
)


@event.listens_for(engine, "connect")
def _utc_session(dbapi_conn, _record) -> None:
    """Every timestamp is read and written in UTC, whatever the server or role default is."""
    with dbapi_conn.cursor() as cur:
        cur.execute("SET TIME ZONE 'UTC'")
    dbapi_conn.commit()


@contextmanager
def system_tx() -> Iterator[Connection]:
    with engine.begin() as conn:
        yield conn


@contextmanager
def tenant_tx(firm_id: uuid.UUID | str) -> Iterator[Connection]:
    firm = str(uuid.UUID(str(firm_id)))  # validates format; raises ValueError otherwise
    with engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.firm_id', :f, true)"), {"f": firm})
        yield conn


def rows(result) -> list[dict]:
    """Convert a SQLAlchemy result into a list of plain dicts."""
    return [dict(r._mapping) for r in result]


def row(result) -> dict | None:
    r = result.first()
    return dict(r._mapping) if r is not None else None
