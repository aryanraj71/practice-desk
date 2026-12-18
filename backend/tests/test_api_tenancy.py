"""Multi-tenant access control: roles, workspace visibility, cross-firm isolation, RLS."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import system_tx, tenant_tx
from app.storage import get_storage, page_image_key
from tests.conftest import ApiClient

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


@dataclass
class World:
    owner: ApiClient
    asha: ApiClient       # accountant assigned to juniper
    ravi: ApiClient       # accountant of the same firm, NOT assigned to juniper
    client: ApiClient     # client user of juniper
    other: ApiClient      # owner of a different firm
    juniper: str
    cedar: str
    other_ws: str
    doc: str
    chat_session: str


@pytest.fixture(scope="module")
def world(fake_services) -> World:
    owner = ApiClient().signup("Ledger Tenancy")
    juniper = owner.create_workspace("Juniper Transit")
    cedar = owner.create_workspace("Cedar Fulfilment")
    asha = owner.invite("accountant", juniper)
    ravi = owner.invite("accountant", cedar)
    client = owner.invite("client", juniper)
    other = ApiClient().signup("Northstar Tenancy")
    other_ws = other.create_workspace("Harbor Foods")

    r = owner.upload(juniper, ("invoice.png", PNG_1PX))
    doc = r.json()["items"][0]["document_id"]
    firm = owner.firm_id
    # Simulate a processed document: one page with an image and an extraction result.
    key = page_image_key(firm, juniper, doc, 1)
    get_storage().put(key, PNG_1PX, "image/png")
    with tenant_tx(firm) as conn:
        conn.execute(text(
            "INSERT INTO document_pages (firm_id, workspace_id, document_id, page_no, width, height, source, "
            "transcription, image_key) VALUES (:f, :w, :d, 1, 1, 1, 'ocr', 'TAX INVOICE', :k)"),
            {"f": firm, "w": juniper, "d": doc, "k": key})
        data = {"doc_type": "invoice", "title": {"value": "Tax Invoice", "raw": "TAX INVOICE", "status": "present",
                                                 "confidence": 0.9, "source": {"page": 1, "bbox": None,
                                                                               "anchor": "TAX INVOICE"}}}
        conn.execute(text(
            "INSERT INTO extraction_results (document_id, firm_id, workspace_id, doc_type, data, warnings, "
            "schema_version, extractor_version) VALUES (:d, :f, :w, 'invoice', CAST(:data AS jsonb), "
            "CAST(:warn AS jsonb), '1.0', '0.1')"),
            {"d": doc, "f": firm, "w": juniper, "data": json.dumps(data),
             "warn": json.dumps([{"code": "low_ocr_confidence", "severity": "review", "message": "x",
                                  "source": {"page": 1, "bbox": [0, 0, 1, 1], "anchor": None}}])})
        conn.execute(text("UPDATE documents SET status = 'ready', page_count = 1, doc_type = 'invoice' "
                          "WHERE id = :d"), {"d": doc})
    chat_session = owner.post(f"/api/workspaces/{juniper}/chat/sessions", json={}).json()["id"]
    return World(owner, asha, ravi, client, other, juniper, cedar, other_ws, doc, chat_session)


def _ws_ids(c: ApiClient) -> list[str]:
    r = c.get("/api/workspaces")
    assert r.status_code == 200, r.text
    return sorted(w["id"] for w in r.json())


def test_workspace_visibility_by_role(world: World):
    assert _ws_ids(world.owner) == sorted([world.juniper, world.cedar])
    assert _ws_ids(world.asha) == [world.juniper]
    assert _ws_ids(world.ravi) == [world.cedar]
    assert _ws_ids(world.client) == [world.juniper]
    assert _ws_ids(world.other) == [world.other_ws]


def test_role_checks(world: World):
    for c in (world.asha, world.client):
        assert c.post("/api/workspaces", json={"name": "Nope"}).status_code == 403
        assert c.get("/api/firm/members").status_code == 403
        assert c.get("/api/firm/ops").status_code == 403
        r = c.post("/api/firm/invitations", json={"email": "x@example.test", "role": "client",
                                                   "workspace_id": world.juniper})
        assert r.status_code == 403 and r.json()["error"]["code"] == "forbidden"
    assert world.asha.post(f"/api/workspaces/{world.juniper}/assignments",
                           json={"user_id": world.ravi.user_id}).status_code == 403
    ops = world.owner.get("/api/firm/ops").json()
    assert set(ops) >= {"queued", "running", "failed", "dead", "oldest_queued_age_seconds",
                        "avg_processing_seconds_24h", "documents_ready"}


def _doc_urls(ws: str, doc: str, session: str) -> list[tuple[str, str]]:
    base = f"/api/workspaces/{ws}"
    d = f"{base}/documents/{doc}"
    return [
        ("GET", base),
        ("GET", f"{base}/documents"),
        ("GET", d),
        ("GET", f"{d}/pages"),
        ("GET", f"{d}/pages/1"),
        ("GET", f"{d}/pages/1/image"),
        ("GET", f"{d}/file"),
        ("GET", f"{d}/extraction"),
        ("GET", f"{d}/export.json"),
        ("GET", f"{base}/chat/sessions"),
        ("GET", f"{base}/chat/sessions/{session}/messages"),
        ("POST", f"{base}/chat/sessions/{session}/messages"),
        ("POST", f"{base}/chat/sessions"),
        ("GET", f"{base}/search?q=invoice"),
        ("POST", f"{base}/documents/{doc}/retry"),
        ("DELETE", d),
    ]


def _call(c: ApiClient, method: str, url: str):
    if method == "GET":
        return c.get(url)
    if method == "DELETE":
        return c.delete(url)
    return c.post(url, json={"question": "who is the vendor?"} if url.endswith("messages") else {})


@pytest.mark.parametrize("who", ["ravi", "other"])
def test_client_workspace_denied_as_not_found(world: World, who: str):
    """An unassigned accountant of the same firm and a member of another firm get 404 for every
    workspace-scoped endpoint - indistinguishable from an id that does not exist."""
    caller: ApiClient = getattr(world, who)
    for method, url in _doc_urls(world.juniper, world.doc, world.chat_session):
        r = _call(caller, method, url)
        assert r.status_code == 404, (who, method, url, r.status_code, r.text)
        assert r.json()["error"]["code"] == "not_found"
    # random ids look exactly the same
    r = caller.get(f"/api/workspaces/{uuid.uuid4()}/documents")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


def test_document_from_other_workspace_is_not_found_through_visible_workspace(world: World):
    # Owner can see Cedar, but the Juniper document id must not resolve under Cedar's path.
    for method, url in _doc_urls(world.cedar, world.doc, world.chat_session):
        if url.endswith(world.cedar) or url.endswith("/documents") or url.endswith("/chat/sessions") \
                or "search" in url:
            continue  # workspace-level endpoints are legitimately visible
        r = _call(world.owner, method, url)
        assert r.status_code == 404, (method, url, r.text)


def test_assigned_users_can_read(world: World):
    for c in (world.owner, world.asha, world.client):
        base = f"/api/workspaces/{world.juniper}/documents/{world.doc}"
        assert c.get(base).status_code == 200
        img = c.get(f"{base}/pages/1/image")
        assert img.status_code == 200 and img.headers["content-type"] == "image/png"
        assert img.headers["cache-control"] == "private, max-age=300"
        f = c.get(f"{base}/file")
        assert f.status_code == 200 and f.content == PNG_1PX
        assert f.headers["content-security-policy"] == "sandbox"
        assert f.headers["content-disposition"].startswith("inline;")
        ex = c.get(f"{base}/extraction").json()
        assert ex["document"]["id"] == world.doc
        assert ex["data"]["title"]["source"]["document_id"] == world.doc  # injected
        assert ex["warnings"][0]["source"]["document_id"] == world.doc
        exp = c.get(f"{base}/export.json")
        assert exp.headers["content-disposition"].startswith("attachment;")


def test_client_user_is_restricted(world: World):
    assert world.client.get(f"/api/workspaces/{world.cedar}").status_code == 404
    assert world.client.delete(f"/api/workspaces/{world.juniper}/documents/{world.doc}").status_code == 403
    r = world.client.upload(world.juniper, ("note.png", PNG_1PX + b"client"))
    assert r.status_code == 202 and r.json()["items"][0]["outcome"] == "accepted"


def test_chat_sessions_are_private_and_workspace_bound(world: World, fake_services):
    owner, base = world.owner, f"/api/workspaces/{world.juniper}/chat/sessions"
    # asha can see juniper but not the owner's conversation
    assert world.asha.get(base).json() == []
    assert world.asha.get(f"{base}/{world.chat_session}/messages").status_code == 404
    # the same session id under another (visible) workspace is not found
    r = owner.post(f"/api/workspaces/{world.cedar}/chat/sessions/{world.chat_session}/messages",
                   json={"question": "hello"})
    assert r.status_code == 404

    sid = owner.post(base, json={"title": "Vendor questions"}).json()["id"]
    r1 = owner.post(f"{base}/{sid}/messages", json={"question": "Who is the vendor?"})
    assert r1.status_code == 200, r1.text
    assert r1.json()["assistant_message"]["answer"]["status"] == "not_found"
    owner.post(f"{base}/{sid}/messages", json={"question": "And their GSTIN?"})
    last = fake_services.answer_calls[-1]
    assert [m["content"] for m in last["history"]][:1] == ["Who is the vendor?"]
    assert str(last["workspace_id"]) == world.juniper
    msgs = owner.get(f"{base}/{sid}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    # a document id from another firm's workspace is not accepted as chat scope
    r = owner.post(f"{base}/{sid}/messages", json={"question": "x", "document_id": str(uuid.uuid4())})
    assert r.status_code == 404


def test_rls_blocks_cross_firm_reads_even_with_direct_sql(world: World):
    other_doc = world.other.upload(world.other_ws, ("b.png", PNG_1PX + b"other-firm")).json()["items"][0]
    with tenant_tx(world.owner.firm_id) as conn:
        found = conn.execute(text("SELECT id FROM documents WHERE id = :d"), {"d": other_doc["document_id"]})
        assert found.first() is None
        ws = conn.execute(text("SELECT id FROM workspaces WHERE id = :w"), {"w": world.other_ws}).first()
        assert ws is None
        # and writes into another firm are rejected by the policy's WITH CHECK
        with pytest.raises(DBAPIError, match="row-level security"), conn.begin_nested():
            conn.execute(text("INSERT INTO chat_sessions (firm_id, workspace_id, user_id) VALUES (:f, :w, :u)"),
                         {"f": world.other.firm_id, "w": world.other_ws, "u": world.owner.user_id})
    with system_tx() as conn:  # no tenant context at all: fail closed
        assert conn.execute(text("SELECT count(*) FROM documents")).scalar() == 0


def test_assignment_changes_take_effect_immediately(world: World):
    base = f"/api/workspaces/{world.juniper}/assignments"
    assert world.owner.post(base, json={"user_id": world.ravi.user_id}).status_code == 201
    assert world.ravi.get(f"/api/workspaces/{world.juniper}/documents").status_code == 200
    assert world.owner.delete(f"{base}/{world.ravi.user_id}").status_code == 204
    assert world.ravi.get(f"/api/workspaces/{world.juniper}/documents").status_code == 404
    # only accountants can be assigned
    r = world.owner.post(base, json={"user_id": world.client.user_id})
    assert r.status_code == 422


def test_switching_firms_changes_scope(world: World):
    email = world.owner.me["user"]["email"]
    r = world.other.post("/api/firm/invitations", json={"email": email, "role": "admin"})
    token = r.json()["invite_url"].rsplit("/", 1)[-1]
    member = ApiClient()
    member.login(email)
    assert member.post(f"/api/invitations/{token}/accept", json={}).status_code == 200
    assert _ws_ids(member) == [world.other_ws]  # accepting switches to the new firm
    first = next(m["firm_id"] for m in member.me["memberships"] if m["firm_id"] == world.owner.firm_id)
    assert member.post("/api/auth/switch-firm", json={"firm_id": first}).status_code == 200
    assert _ws_ids(member) == sorted([world.juniper, world.cedar])
    r = member.post("/api/auth/switch-firm", json={"firm_id": str(uuid.uuid4())})
    assert r.status_code == 404


def test_removed_member_loses_access(world: World):
    temp = world.owner.invite("accountant", world.juniper)
    assert temp.get("/api/workspaces").status_code == 200
    assert world.owner.delete(f"/api/firm/members/{temp.user_id}").status_code == 204
    assert temp.get("/api/workspaces").status_code == 403
    # the last owner cannot be demoted or removed
    r = world.owner.patch(f"/api/firm/members/{world.owner.user_id}", json={"role": "admin"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "last_owner"
