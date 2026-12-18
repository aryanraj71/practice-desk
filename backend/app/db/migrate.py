"""Minimal, ordered SQL migration runner.

Applies migrations/versions/NNNN_*.sql exactly once each, recording them in
schema_migrations, inside one transaction per file. Run: python -m app.db.migrate
"""
from __future__ import annotations

import pathlib
import sys

from sqlalchemy import text

from app.db.session import engine

VERSIONS = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions"


def check_role_cannot_bypass_rls() -> None:
    """Row-level security is defence in depth only if the app role cannot bypass it.

    Superusers and BYPASSRLS roles ignore every policy (managed Postgres default "owner"
    roles often have BYPASSRLS). In production this is a hard error; elsewhere a warning.
    """
    from app.config import get_settings

    with engine.connect() as conn:
        r = conn.execute(text(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
    if r.rolsuper or r.rolbypassrls:
        msg = ("database role can bypass row-level security (superuser or BYPASSRLS); "
               "connect as a dedicated NOBYPASSRLS role - see deploy/neon-setup.sql")
        if get_settings().is_production:
            raise SystemExit(f"refusing to start: {msg}")
        print(f"WARNING: {msg}", file=sys.stderr)


def migrate() -> list[str]:
    check_role_cannot_bypass_rls()
    applied: list[str] = []
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        ))
        conn.execute(text("SELECT pg_advisory_xact_lock(84210431)"))  # one migrator at a time
        done = {r[0] for r in conn.execute(text("SELECT version FROM schema_migrations"))}
        for path in sorted(VERSIONS.glob("*.sql")):
            if path.stem in done:
                continue
            # raw driver cursor without parameters: '%' in SQL is literal
            conn.connection.driver_connection.execute(path.read_text())
            conn.execute(text("INSERT INTO schema_migrations(version) VALUES (:v)"), {"v": path.stem})
            applied.append(path.stem)
    return applied


if __name__ == "__main__":
    out = migrate()
    print("applied:", ", ".join(out) if out else "nothing (up to date)")
    sys.exit(0)
