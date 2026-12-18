"""Shared pytest configuration.

* The database comes from ``PD_DATABASE_URL`` (default: local ``pd_test``). It must be a
  NON-superuser role so row-level security is exercised.
* Set ``PD_TEST_FRESH_DB=1`` (plus ``PD_TEST_ADMIN_URL``, a superuser URL on the same server) to
  drop and recreate the database before the run; otherwise migrations are applied in place.
* Object storage is a throw-away local directory per test session.

Tests create their own uniquely named users/firms, so they do not need an empty database.
"""
from __future__ import annotations

import itertools
import os
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

# Configure before any ``app`` module is imported (the engine and settings read the environment once).
os.environ.setdefault("PD_DATABASE_URL", "postgresql+psycopg://pd_app:pd_app@/pd_test?host=/tmp")
os.environ.setdefault("PD_ENV", "test")
_STORAGE_DIR = tempfile.mkdtemp(prefix="pd-test-storage-")
os.environ["PD_STORAGE_LOCAL_DIR"] = _STORAGE_DIR



def recreate_database(app_url: str, admin_url: str) -> None:
    """Drop and recreate the app database (owned by the app role) with required extensions."""
    target = make_url(app_url)
    admin = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                          "WHERE datname = :d AND pid <> pg_backend_pid()"), {"d": target.database})
        # Identifiers cannot be bound parameters; both come from the test environment, not user input.
        conn.execute(text(f'DROP DATABASE IF EXISTS "{target.database}"'))
        conn.execute(text(f'CREATE DATABASE "{target.database}" OWNER "{target.username}"'))
    admin.dispose()
    ext = create_engine(make_url(admin_url).set(database=target.database), isolation_level="AUTOCOMMIT")
    with ext.connect() as conn:
        for name in ("pgcrypto", "citext", "pg_trgm"):
            conn.execute(text(f"CREATE EXTENSION IF NOT EXISTS {name}"))
    ext.dispose()


@pytest.fixture(scope="session", autouse=True)
def migrated_database():
    if os.environ.get("PD_TEST_FRESH_DB") == "1":
        recreate_database(os.environ["PD_DATABASE_URL"], os.environ["PD_TEST_ADMIN_URL"])
    from app.db.migrate import migrate

    migrate()
    yield
    shutil.rmtree(_STORAGE_DIR, ignore_errors=True)


# --------------------------------------------------------------------------- HTTP API helpers
PASSWORD = "Correct-Horse-42"
_ip_counter = itertools.count(1)


def unique_email(prefix: str = "user") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}@example.test"


class ApiClient:
    """A browser-like client: own cookie jar, own source IP, sends the CSRF header automatically."""

    def __init__(self) -> None:
        from fastapi.testclient import TestClient

        from app.main import app

        n = next(_ip_counter)
        self.http = TestClient(app, client=(f"10.{(n >> 16) & 255}.{(n >> 8) & 255}.{n & 255}", 50000),
                               raise_server_exceptions=False)
        self.csrf: str | None = None
        self.me: dict[str, Any] | None = None

    def _remember(self, response):
        if response.status_code in (200, 201) and "csrf_token" in (response.json() or {}):
            self.me = response.json()
            self.csrf = self.me["csrf_token"]
        return response

    def _headers(self, extra: dict | None) -> dict:
        headers = {"X-CSRF-Token": self.csrf} if self.csrf else {}
        headers.update(extra or {})
        return headers

    def get(self, path: str, **kw):
        return self.http.get(path, **kw)

    def post(self, path: str, json: Any = None, headers: dict | None = None, **kw):
        return self._remember(self.http.post(path, json=json, headers=self._headers(headers), **kw))

    def patch(self, path: str, json: Any = None, headers: dict | None = None):
        return self.http.patch(path, json=json, headers=self._headers(headers))

    def delete(self, path: str, headers: dict | None = None):
        return self.http.delete(path, headers=self._headers(headers))

    # -- flows
    def signup(self, firm_name: str, email: str | None = None, full_name: str = "Test Owner"):
        r = self.post("/api/auth/signup", json={"email": email or unique_email("owner"), "password": PASSWORD,
                                                "full_name": full_name, "firm_name": firm_name})
        assert r.status_code == 201, r.text
        return self

    def login(self, email: str, password: str = PASSWORD):
        return self.post("/api/auth/login", json={"email": email, "password": password})

    @property
    def firm_id(self) -> str:
        assert self.me and self.me["active_firm"]
        return self.me["active_firm"]["id"]

    @property
    def user_id(self) -> str:
        assert self.me
        return self.me["user"]["id"]

    def create_workspace(self, name: str) -> str:
        r = self.post("/api/workspaces", json={"name": name})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def invite(self, role: str, workspace_id: str | None = None) -> ApiClient:
        """Invite a brand-new user into this client's active firm and return them signed in."""
        email = unique_email(role)
        r = self.post("/api/firm/invitations", json={"email": email, "role": role, "workspace_id": workspace_id})
        assert r.status_code == 201, r.text
        token = r.json()["invite_url"].rsplit("/", 1)[-1]
        invitee = ApiClient()
        r = invitee.post(f"/api/invitations/{token}/accept",
                         json={"full_name": f"Invited {role}", "password": PASSWORD})
        assert r.status_code == 200, r.text
        return invitee

    def upload(self, workspace_id: str, *files: tuple[str, bytes]):
        return self.post(f"/api/workspaces/{workspace_id}/documents",
                         files=[("files", (name, data, "application/octet-stream")) for name, data in files])


@pytest.fixture
def api() -> Iterator[type[ApiClient]]:
    """Factory: ``api()`` returns a fresh anonymous client."""
    yield ApiClient


class FakeServices:
    """Stand-ins for the pipeline queue and search service so API tests do not depend on them.
    The fake enqueue writes the same rows the real one does (a job + a ``queued`` event)."""

    def __init__(self) -> None:
        self.answer_calls: list[dict[str, Any]] = []
        self.search_calls: list[dict[str, Any]] = []

    @staticmethod
    def enqueue_extract(conn, firm_id, workspace_id, document_id):
        job_id = conn.execute(
            text("INSERT INTO jobs (firm_id, workspace_id, document_id, stage) VALUES (:f, :w, :d, 'extract') "
                 "RETURNING id"),
            {"f": firm_id, "w": workspace_id, "d": document_id},
        ).scalar_one()
        conn.execute(
            text("INSERT INTO job_events (firm_id, workspace_id, document_id, job_id, stage, event) "
                 "VALUES (:f, :w, :d, :j, 'extract', 'queued')"),
            {"f": firm_id, "w": workspace_id, "d": document_id, "j": job_id},
        )
        return job_id

    @staticmethod
    def retry_failed(conn, firm_id, workspace_id, document_id):
        from app.api.services.gateways import RetryNotAllowed

        doc = conn.execute(text("SELECT status, failed_stage FROM documents WHERE id = :d"),
                           {"d": document_id}).first()
        if doc is None or doc.status != "failed":
            raise RetryNotAllowed("not failed")
        stage = "index" if doc.failed_stage == "indexing" else "extract"
        conn.execute(text("UPDATE documents SET status = 'queued', failed_stage = NULL WHERE id = :d"),
                     {"d": document_id})
        return conn.execute(
            text("INSERT INTO jobs (firm_id, workspace_id, document_id, stage) VALUES (:f, :w, :d, :s) RETURNING id"),
            {"f": firm_id, "w": workspace_id, "d": document_id, "s": stage},
        ).scalar_one()

    def answer_question(self, conn, *, firm_id, workspace_id, user_id, question, document_id, history):
        self.answer_calls.append({"workspace_id": workspace_id, "question": question, "history": history,
                                  "document_id": document_id})
        return {"answer": "Not found in the indexed documents.", "status": "not_found", "citations": [],
                "facts": [], "conflicts": [], "unanswered": [question],
                "meta": {"cache": "bypass" if history else "miss", "model": "deterministic",
                         "scope": "document" if document_id else "workspace"}}

    def search_passages(self, conn, *, firm_id, workspace_id, query, document_id, limit):
        self.search_calls.append({"workspace_id": workspace_id, "query": query})
        return []


@pytest.fixture(scope="session")
def fake_services() -> Iterator[FakeServices]:
    from app.api.services import gateways

    fake = FakeServices()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gateways, "enqueue_extract", fake.enqueue_extract)
        mp.setattr(gateways, "retry_failed", fake.retry_failed)
        mp.setattr(gateways, "answer_question", fake.answer_question)
        mp.setattr(gateways, "search_passages", fake.search_passages)
        yield fake
