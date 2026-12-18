"""Upload validation, de-duplication, retry, delete, search wiring and error handling."""
from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from app.api.services import gateways
from app.api.services.uploads import sanitize_filename, sniff_mime
from app.config import get_settings
from app.db.session import tenant_tx
from app.storage import get_storage
from tests.conftest import ApiClient

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def pdf(tag: str) -> bytes:
    return b"%PDF-1.4\n% " + tag.encode() + b"\n%%EOF\n"


@pytest.fixture(scope="module")
def owner(fake_services) -> ApiClient:
    return ApiClient().signup("Upload Firm")


@pytest.fixture
def ws(owner: ApiClient) -> str:
    return owner.create_workspace("Uploads")


def _items(r) -> list[dict]:
    assert r.status_code == 202, r.text
    return r.json()["items"]


def _jobs(firm_id: str, doc_id: str) -> int:
    with tenant_tx(firm_id) as conn:
        return conn.execute(text("SELECT count(*) FROM jobs WHERE document_id = :d"), {"d": doc_id}).scalar()


def test_type_is_decided_by_magic_bytes(owner: ApiClient, ws: str):
    items = _items(owner.upload(ws, ("looks-like.pdf", PNG), ("photo.jpg", JPEG), ("doc.pdf", pdf("a")),
                                ("random.pdf", os.urandom(256)), ("script.png", b"<script>alert(1)</script>")))
    assert [i["outcome"] for i in items] == ["accepted", "accepted", "accepted", "rejected", "rejected"]
    assert items[3]["error"]["code"] == items[4]["error"]["code"] == "unsupported_type"
    docs = {d["id"]: d for d in owner.get(f"/api/workspaces/{ws}/documents").json()}
    assert docs[items[0]["document_id"]]["mime_type"] == "image/png"
    assert docs[items[1]["document_id"]]["mime_type"] == "image/jpeg"
    assert docs[items[2]["document_id"]]["status"] == "queued"
    assert docs[items[2]["document_id"]]["attempts"] == {"extract": 0, "index": 0}


def test_empty_and_too_large_files(owner: ApiClient, ws: str, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_upload_bytes", 1000)
    items = _items(owner.upload(ws, ("empty.pdf", b""), ("big.png", PNG + b"\x00" * 2000), ("ok.png", PNG)))
    assert [i["outcome"] for i in items] == ["rejected", "rejected", "accepted"]
    assert items[0]["error"]["code"] == "empty_file"
    assert items[1]["error"]["code"] == "file_too_large"


def test_batch_and_workspace_pdf_caps(owner: ApiClient, ws: str, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "max_pdfs_per_workspace", 2)
    items = _items(owner.upload(ws, ("1.pdf", pdf("1")), ("2.pdf", pdf("2")), ("3.pdf", pdf("3")),
                                ("img.png", PNG)))
    assert [i["outcome"] for i in items] == ["accepted", "accepted", "rejected", "accepted"]
    assert items[2]["error"]["code"] == "workspace_pdf_limit"

    monkeypatch.setattr(s, "max_files_per_batch", 1)
    items = _items(owner.upload(ws, ("a.png", PNG + b"a"), ("b.png", PNG + b"b")))
    assert [i["outcome"] for i in items] == ["accepted", "rejected"]
    assert items[1]["error"]["code"] == "batch_too_large"


def test_duplicate_bytes_share_one_document_and_one_job(owner: ApiClient, ws: str):
    first = _items(owner.upload(ws, ("invoice.pdf", pdf("dup"))))[0]
    second = _items(owner.upload(ws, ("renamed.pdf", pdf("dup"))))[0]
    assert first["outcome"] == "accepted" and second["outcome"] == "duplicate"
    assert second["document_id"] == first["document_id"]
    assert _jobs(owner.firm_id, first["document_id"]) == 1
    # duplicates inside one batch too
    batch = _items(owner.upload(ws, ("x.png", PNG + b"x"), ("y.png", PNG + b"x")))
    assert [i["outcome"] for i in batch] == ["accepted", "duplicate"]
    assert batch[0]["document_id"] == batch[1]["document_id"]


def test_same_filename_different_bytes_is_a_new_document(owner: ApiClient, ws: str):
    a = _items(owner.upload(ws, ("invoice.pdf", pdf("v1"))))[0]
    b = _items(owner.upload(ws, ("invoice.pdf", pdf("v2"))))[0]
    assert a["outcome"] == b["outcome"] == "accepted" and a["document_id"] != b["document_id"]


def test_same_bytes_in_another_workspace_is_independent(owner: ApiClient, ws: str):
    other = owner.create_workspace("Uploads elsewhere")
    a = _items(owner.upload(ws, ("s.pdf", pdf("shared"))))[0]
    b = _items(owner.upload(other, ("s.pdf", pdf("shared"))))[0]
    assert b["outcome"] == "accepted" and a["document_id"] != b["document_id"]


def test_filenames_are_sanitised_and_never_used_as_paths(owner: ApiClient, ws: str):
    item = _items(owner.upload(ws, ("../../etc/\u202epasswd.png", PNG + b"path")))[0]
    doc = owner.get(f"/api/workspaces/{ws}/documents/{item['document_id']}").json()
    assert doc["filename"] == "passwd.png"
    assert sanitize_filename("in\x00voice\r\n.pdf") == "invoice.pdf"
    assert sanitize_filename("C:\\Users\\a\\b.pdf") == "b.pdf"
    assert sanitize_filename("") == "upload"
    assert len(sanitize_filename("a" * 500 + ".pdf")) <= 180
    assert sniff_mime(b"%PDF-1.7") == "application/pdf" and sniff_mime(b"GIF89a") is None


def test_document_detail_has_events(owner: ApiClient, ws: str):
    item = _items(owner.upload(ws, ("e.png", PNG + b"events")))[0]
    doc = owner.get(f"/api/workspaces/{ws}/documents/{item['document_id']}").json()
    assert [e["event"] for e in doc["events"]] == ["queued"]
    r = owner.get(f"/api/workspaces/{ws}/documents/{item['document_id']}/extraction")
    assert r.status_code == 409 and r.json()["error"]["code"] == "extraction_not_ready"


def test_retry_only_when_failed(owner: ApiClient, ws: str):
    item = _items(owner.upload(ws, ("r.pdf", pdf("retry"))))[0]
    url = f"/api/workspaces/{ws}/documents/{item['document_id']}/retry"
    r = owner.post(url)
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_retryable"

    with tenant_tx(owner.firm_id) as conn:
        conn.execute(text("UPDATE jobs SET state = 'dead' WHERE document_id = :d"), {"d": item["document_id"]})
        conn.execute(text("UPDATE documents SET status = 'failed', failed_stage = 'indexing', error_code = 'x' "
                          "WHERE id = :d"), {"d": item["document_id"]})
    r = owner.post(url)
    assert r.status_code == 202 and r.json()["stage"] == "indexing"
    assert owner.get(f"/api/workspaces/{ws}/documents/{item['document_id']}").json()["status"] == "queued"


def test_delete_removes_rows_objects_and_bumps_index_version(owner: ApiClient, ws: str):
    item = _items(owner.upload(ws, ("d.png", PNG + b"delete")))[0]
    doc_id = item["document_id"]
    with tenant_tx(owner.firm_id) as conn:
        key = conn.execute(text("SELECT storage_key FROM documents WHERE id = :d"), {"d": doc_id}).scalar()
        before = conn.execute(text("SELECT version FROM workspace_index_state WHERE workspace_id = :w"),
                              {"w": ws}).scalar()
    assert get_storage().exists(key)
    assert owner.delete(f"/api/workspaces/{ws}/documents/{doc_id}").status_code == 204
    assert owner.get(f"/api/workspaces/{ws}/documents/{doc_id}").status_code == 404
    assert not get_storage().exists(key)
    with tenant_tx(owner.firm_id) as conn:
        after = conn.execute(text("SELECT version FROM workspace_index_state WHERE workspace_id = :w"),
                             {"w": ws}).scalar()
        assert conn.execute(text("SELECT count(*) FROM jobs WHERE document_id = :d"), {"d": doc_id}).scalar() == 0
    assert after == before + 1


def test_search_scoped_to_workspace(owner: ApiClient, ws: str, fake_services):
    r = owner.get(f"/api/workspaces/{ws}/search", params={"q": "steel invoice total"})
    assert r.status_code == 200 and r.json()["results"] == [] and r.json()["meta"]["scope"] == "workspace"
    assert str(fake_services.search_calls[-1]["workspace_id"]) == ws
    assert owner.get(f"/api/workspaces/{ws}/search", params={"q": ""}).status_code == 422


def test_unhandled_errors_are_generic(owner: ApiClient, ws: str, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(gateways, "search_passages", boom)
    r = owner.get(f"/api/workspaces/{ws}/search", params={"q": "x"})
    assert r.status_code == 500 and r.json()["error"]["code"] == "internal_error"
    assert "secret internal detail" not in r.text and "Traceback" not in r.text
    assert r.headers["x-content-type-options"] == "nosniff"
