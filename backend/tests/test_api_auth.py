"""Authentication, sessions, CSRF, rate limiting, invitations, error format, headers."""
from __future__ import annotations

from sqlalchemy import text

from app.db.session import system_tx
from tests.conftest import PASSWORD, ApiClient, unique_email


def test_signup_creates_new_firm_even_with_existing_firm_name():
    a = ApiClient().signup("Acme Accounting")
    b = ApiClient().signup("Acme Accounting")
    assert a.firm_id != b.firm_id
    assert a.me["active_firm"]["role"] == "owner" and b.me["active_firm"]["role"] == "owner"
    assert len(b.me["memberships"]) == 1  # never joined A's firm
    # B's owner cannot see A's members
    members = b.get("/api/firm/members").json()
    assert [m["user_id"] for m in members] == [b.user_id]


def test_signup_validation_and_duplicate_email():
    c = ApiClient()
    r = c.post("/api/auth/signup", json={"email": "not-an-email", "password": PASSWORD, "full_name": "X",
                                         "firm_name": "Y"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"
    assert PASSWORD not in r.text  # input is never echoed

    r = c.post("/api/auth/signup", json={"email": unique_email(), "password": "short", "full_name": "X",
                                         "firm_name": "Y"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "weak_password"

    email = unique_email()
    ApiClient().signup("First", email=email)
    r = ApiClient().post("/api/auth/signup", json={"email": email, "password": PASSWORD, "full_name": "X",
                                                   "firm_name": "Second"})
    assert r.status_code == 409


def test_login_me_logout():
    email = unique_email()
    ApiClient().signup("Login Firm", email=email)

    c = ApiClient()
    assert c.get("/api/auth/me").status_code == 401
    assert c.get("/api/auth/me").json()["error"]["code"] == "unauthenticated"

    bad = c.login(email, "wrong-password-123")
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_credentials"
    unknown = c.login(unique_email(), "wrong-password-123")
    assert unknown.json() == bad.json()  # no account enumeration

    r = c.login(email.upper())  # e-mail is case-insensitive
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie and "path=/" in cookie
    token = c.http.cookies.get("pd_session")
    with system_tx() as conn:  # only the hash is stored
        assert conn.execute(text("SELECT count(*) FROM sessions WHERE token_hash = :t"), {"t": token}).scalar() == 0

    me = c.get("/api/auth/me").json()
    assert me["user"]["email"] == email and me["csrf_token"] == c.csrf

    assert c.post("/api/auth/logout").status_code == 204
    assert c.get("/api/auth/me").status_code == 401
    # replaying the old cookie after logout does not work
    c.http.cookies.set("pd_session", token)
    assert c.get("/api/auth/me").status_code == 401


def test_csrf_required_on_state_changing_requests():
    c = ApiClient().signup("Csrf Firm")
    r = c.http.post("/api/workspaces", json={"name": "No token"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf_failed"
    r = c.http.post("/api/workspaces", json={"name": "Wrong"}, headers={"X-CSRF-Token": "nope"})
    assert r.status_code == 403
    assert c.post("/api/workspaces", json={"name": "With token"}).status_code == 201
    assert c.http.post("/api/auth/logout").status_code == 403


def test_login_rate_limited():
    c = ApiClient()
    email = unique_email("victim")
    # 25 attempts: even if a one-minute window boundary falls inside the loop, one window sees > 10.
    responses = [c.login(email, "wrong-password-123") for _ in range(25)]
    codes = [r.status_code for r in responses]
    assert codes[:10] == [401] * 10 and 429 in codes
    limited = responses[codes.index(429)]
    assert limited.json()["error"]["code"] == "rate_limited" and "retry-after" in limited.headers


def test_invitation_flow_and_single_use():
    owner = ApiClient().signup("Invite Firm")
    ws = owner.create_workspace("Client Co")
    email = unique_email("acct")
    r = owner.post("/api/firm/invitations", json={"email": email, "role": "accountant", "workspace_id": ws})
    assert r.status_code == 201
    token = r.json()["invite_url"].rsplit("/", 1)[-1]
    assert "invite_url" not in owner.get("/api/firm/invitations").json()[0]  # token shown once only

    guest = ApiClient()
    info = guest.get(f"/api/invitations/{token}").json()
    assert info == {"firm_name": "Invite Firm", "email": email, "role": "accountant", "workspace_name": "Client Co"}
    r = guest.post(f"/api/invitations/{token}/accept", json={"full_name": "New Accountant", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["active_firm"]["role"] == "accountant"
    assert [w["id"] for w in guest.get("/api/workspaces").json()] == [ws]

    again = ApiClient().post(f"/api/invitations/{token}/accept", json={"full_name": "X", "password": PASSWORD})
    assert again.status_code == 404 and again.json()["error"]["code"] == "invitation_invalid"
    assert ApiClient().get("/api/invitations/not-a-real-token").status_code == 404


def test_existing_account_must_sign_in_to_accept():
    owner_b = ApiClient().signup("Firm B")
    email = unique_email("existing")
    existing = ApiClient().signup("Own Firm", email=email)
    r = owner_b.post("/api/firm/invitations", json={"email": email, "role": "admin"})
    token = r.json()["invite_url"].rsplit("/", 1)[-1]
    r = ApiClient().post(f"/api/invitations/{token}/accept", json={"full_name": "Hijack", "password": PASSWORD})
    assert r.status_code == 409 and r.json()["error"]["code"] == "login_required"
    r = existing.post(f"/api/invitations/{token}/accept", json={})
    assert r.status_code == 200 and len(r.json()["memberships"]) == 2


def test_security_headers_and_request_id():
    r = ApiClient().get("/api/health")
    assert r.status_code == 200 and r.json()["db"] == "ok"
    h = r.headers
    csp = h["content-security-policy"]
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert h["x-content-type-options"] == "nosniff"
    assert h["referrer-policy"] == "no-referrer"
    assert "permissions-policy" in h and h["x-request-id"]
    assert "access-control-allow-origin" not in h


def test_unknown_route_and_oversized_body_use_error_format():
    c = ApiClient()
    r = c.get("/api/definitely-not-here")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    r = c.http.post("/api/auth/login", content=b"x" * (2 * 1024 * 1024), headers={"content-type": "application/json"})
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
