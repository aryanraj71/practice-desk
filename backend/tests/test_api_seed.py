"""The demo seed is idempotent and encodes the tenancy scenario used in the demo."""
from __future__ import annotations

import io

from app.seed import seed
from tests.conftest import PASSWORD, ApiClient


def _login(email: str) -> ApiClient:
    c = ApiClient()
    assert c.login(email, PASSWORD).status_code == 200
    return c


def _names(c: ApiClient) -> list[str]:
    return sorted(w["name"] for w in c.get("/api/workspaces").json())


def test_seed_is_idempotent_and_scoped():
    seed(out=io.StringIO(), password=PASSWORD)
    seed(out=io.StringIO(), password=PASSWORD)

    owner = _login("owner@ledgerline.test")
    assert _names(owner) == ["Cedar Fulfilment", "Juniper Transit", "Meridian Venue Works", "OCR Lab"]
    assert len(owner.get("/api/firm/members").json()) == 4
    assert _names(_login("asha@ledgerline.test")) == ["Juniper Transit", "Meridian Venue Works"]
    ravi = _login("ravi@ledgerline.test")
    assert _names(ravi) == ["Cedar Fulfilment"]
    assert _names(_login("client@junipertransit.test")) == ["Juniper Transit"]
    northstar = _login("owner@northstar.test")
    assert _names(northstar) == ["Harbor Foods"]
    solo = _login("priya@solo.test")
    assert _names(solo) == [] and solo.me["active_firm"]["name"] == "Priya Menon CA"

    juniper = next(w["id"] for w in owner.get("/api/workspaces").json() if w["name"] == "Juniper Transit")
    for outsider in (ravi, northstar):
        assert outsider.get(f"/api/workspaces/{juniper}/documents").status_code == 404


def test_seed_with_fixtures_uploads_through_the_normal_path(fake_services):
    out = io.StringIO()
    seed(with_fixtures=True, out=out, password=PASSWORD)
    seed(with_fixtures=True, out=out, password=PASSWORD)  # second run: every file is a duplicate
    lines = out.getvalue().splitlines()
    assert any("corrupted" in line for line in lines) is False
    owner = _login("owner@ledgerline.test")
    counts = {w["name"]: w["document_counts"]["total"] for w in owner.get("/api/workspaces").json()}
    assert counts == {"Juniper Transit": 3, "Meridian Venue Works": 4, "Cedar Fulfilment": 3, "OCR Lab": 4}
    uploads = [line for line in lines if line.startswith("  ")]
    assert len(uploads) == 28 and all(line.endswith(": duplicate") for line in uploads[14:])
