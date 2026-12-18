"""Idempotent demo seed (CONTRACT §5).

    python -m app.seed                  # firms, users, workspaces, assignments
    python -m app.seed --with-fixtures  # ...and upload the demo documents into their workspaces

Running it again changes nothing that already exists (users keep their passwords, documents
are de-duplicated by content hash through the normal upload path).
"""
from __future__ import annotations

import argparse
import pathlib
import sys
import uuid
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.api.services import accounts
from app.api.services.uploads import IncomingFile, ingest_files
from app.api.services.workspaces import create_workspace
from app.config import get_settings
from app.db.session import system_tx, tenant_tx
from app.security.passwords import hash_password, validate_password_policy, verify_password

FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "demo"
SKIP_FIXTURES = {"corrupted_invoice_expected_failure.pdf"}  # kept for the manual failure/retry demo


@dataclass
class DemoUser:
    email: str
    full_name: str
    role: str
    workspaces: list[str] = field(default_factory=list)  # accountant assignments / client workspace


@dataclass
class DemoFirm:
    name: str
    slug: str
    is_solo: bool
    workspaces: list[tuple[str, str | None]]  # (name, fixture folder)
    users: list[DemoUser]


DEMO: list[DemoFirm] = [
    DemoFirm(
        "Ledgerline Associates", "ledgerline", False,
        [("Juniper Transit", "01_Juniper_Transit"), ("Meridian Venue Works", "02_Meridian_Venue_Works"),
         ("Cedar Fulfilment", "03_Cedar_Fulfilment"), ("OCR Lab", "04_OCR_And_Recovery")],
        [
            DemoUser("owner@ledgerline.test", "Leela Narayan", "owner"),
            DemoUser("asha@ledgerline.test", "Asha Kulkarni", "accountant",
                     ["Juniper Transit", "Meridian Venue Works"]),
            DemoUser("ravi@ledgerline.test", "Ravi Shetty", "accountant", ["Cedar Fulfilment"]),
            DemoUser("client@junipertransit.test", "Juniper Transit (client)", "client", ["Juniper Transit"]),
        ],
    ),
    DemoFirm(
        "Northstar Tax Partners", "northstar", False, [("Harbor Foods", None)],
        [DemoUser("owner@northstar.test", "Nikhil Rao", "owner")],
    ),
    DemoFirm(
        "Priya Menon CA", "priya-solo", True, [],
        [DemoUser("priya@solo.test", "Priya Menon", "owner")],
    ),
]


def _ensure_user(conn: Connection, u: DemoUser, password: str, rotate_passwords: bool) -> uuid.UUID:
    existing = accounts.find_user_by_email(conn, u.email)
    if existing:
        if rotate_passwords and not verify_password(existing["password_hash"], password):
            conn.execute(text("UPDATE users SET password_hash = :h WHERE id = :id"),
                         {"h": hash_password(password), "id": existing["id"]})
            conn.execute(text("UPDATE sessions SET revoked_at = now() WHERE user_id = :id AND revoked_at IS NULL"),
                         {"id": existing["id"]})
        return existing["id"]
    created = accounts.create_user(conn, email=u.email, password=password, full_name=u.full_name)
    assert created is not None
    return created


def _ensure_firm(conn: Connection, f: DemoFirm) -> uuid.UUID:
    firm_id = conn.execute(text("SELECT id FROM firms WHERE slug = :s"), {"s": f.slug}).scalar_one_or_none()
    return firm_id or accounts.create_firm(conn, name=f.name, slug=f.slug, is_solo=f.is_solo)


def _ensure_workspace(conn: Connection, firm_id: uuid.UUID, name: str, owner_id: uuid.UUID) -> uuid.UUID:
    slug = accounts.slugify(name)
    ws_id = conn.execute(text("SELECT id FROM workspaces WHERE slug = :s"), {"s": slug}).scalar_one_or_none()
    return ws_id or create_workspace(conn, firm_id=firm_id, name=name, created_by=owner_id, slug=slug)["id"]


def seed(with_fixtures: bool = False, out=sys.stdout, *, password: str | None = None,
         rotate_passwords: bool = False) -> None:
    password = password or get_settings().demo_password
    if not password:
        raise SystemExit("Set PD_DEMO_PASSWORD in the server environment before seeding demo accounts.")
    validate_password_policy(password)
    for f in DEMO:
        with system_tx() as conn:
            firm_id = _ensure_firm(conn, f)
            user_ids = {u.email: _ensure_user(conn, u, password, rotate_passwords) for u in f.users}
        owner_id = user_ids[f.users[0].email]

        with tenant_tx(firm_id) as conn:
            ws_ids = {name: _ensure_workspace(conn, firm_id, name, owner_id) for name, _ in f.workspaces}
            for u in f.users:
                uid = user_ids[u.email]
                client_ws = ws_ids[u.workspaces[0]] if u.role == "client" else None
                accounts.add_membership(conn, firm_id=firm_id, user_id=uid, role=u.role,
                                        client_workspace_id=client_ws)
                if u.role == "accountant":
                    for name in u.workspaces:
                        conn.execute(
                            text("INSERT INTO workspace_assignments (firm_id, workspace_id, user_id, assigned_by) "
                                 "VALUES (:f, :w, :u, :by) ON CONFLICT (workspace_id, user_id) DO NOTHING"),
                            {"f": firm_id, "w": ws_ids[name], "u": uid, "by": owner_id},
                        )
        print(f"firm {f.slug}: {len(f.users)} users, {len(ws_ids)} workspaces", file=out)

        if with_fixtures:
            for name, folder in f.workspaces:
                if folder:
                    _upload_folder(firm_id, ws_ids[name], owner_id, FIXTURES / folder, out)


def _upload_folder(firm_id: uuid.UUID, ws_id: uuid.UUID, owner_id: uuid.UUID, folder: pathlib.Path, out) -> None:
    files = [IncomingFile(p.name, p.read_bytes()) for p in sorted(folder.iterdir())
             if p.is_file() and p.name not in SKIP_FIXTURES]
    with tenant_tx(firm_id) as conn:
        result = ingest_files(conn, firm_id=firm_id, workspace_id=ws_id, user_id=owner_id, files=files)
    for item in result["items"]:
        print(f"  {folder.name}/{item['filename']}: {item['outcome']}", file=out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed the Practice Desk demo tenants.")
    parser.add_argument("--with-fixtures", action="store_true", help="also upload the demo documents")
    parser.add_argument("--rotate-passwords", action="store_true", help="update only seeded demo account passwords")
    args = parser.parse_args(argv)
    seed(with_fixtures=args.with_fixtures, rotate_passwords=args.rotate_passwords)
    print("Demo seed complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
