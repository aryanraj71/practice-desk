# 01 — API contracts

All endpoints are under `/api`, JSON unless noted, authenticated by the httpOnly cookie `pd_session`.
The browser reaches them only through the Next.js same-origin rewrite (`/api/:path*` →
`${BACKEND_URL}/api/:path*`).

## Conventions

| Topic | Rule |
|-------|------|
| IDs | UUID strings |
| Times | ISO-8601 UTC (`2026-12-18T09:30:00+00:00`) |
| CSRF | Every non-GET request must send `X-CSRF-Token: <csrf_token from Me>` (except signup/login/invitation-accept, which have no session yet) |
| Firm scope | Firm-scoped endpoints use the session's `active_firm_id` and run in `tenant_tx(active_firm_id)` |
| Error body | `{"error": {"code": "snake_case", "message": "human text", "details": {...}?}}` — never stack traces or submitted input |

### Common error codes

| HTTP | `code` | When |
|------|--------|------|
| 401 | `unauthenticated` | No / expired / revoked session |
| 401 | `invalid_credentials` | Login failed (generic: never says which part was wrong) |
| 403 | `csrf_failed` | Missing or wrong `X-CSRF-Token` |
| 403 | `forbidden` | Visible resource, but the role may not perform the action |
| 403 | `no_active_firm` | No active firm, or membership was removed |
| 404 | `not_found` | Resource missing **or not visible to the caller** (other firm, unassigned workspace, other client, other user's chat session) |
| 409 | `email_unavailable` | Signup with an email that already has an account |
| 409 | `not_retryable` | Retry on a document that is not `failed` |
| 409 | `extraction_not_ready` | Extraction requested before the extract stage has written results |
| 409 | `last_owner` | Demoting/removing the last owner |
| 409 | `already_member` | Inviting or accepting for someone already in the firm |
| 409 | `login_required` | Accepting an invitation for an email that already has an account while not signed in as it |
| 413 | `payload_too_large` | Request body above the server limit |
| 422 | `validation_error` | Body fails schema (`details.fields[]` with `loc`, `msg`) |
| 422 | `weak_password` | Password policy |
| 429 | `rate_limited` | Login, invitation lookup or API rate limit (`Retry-After` header) |
| 500 | `internal_error` | Unhandled; `details.request_id` for support |

## Shared shapes

```jsonc
// Me
{
  "user": {"id": "6f1c…", "email": "asha@ledgerline.test", "full_name": "Asha Rao"},
  "active_firm": {"id": "a2b0…", "name": "Ledgerline Associates", "role": "accountant"},
  "memberships": [
    {"firm_id": "a2b0…", "firm_name": "Ledgerline Associates", "role": "accountant", "client_workspace_id": null}
  ],
  "csrf_token": "4n7…"
}

// DocumentSummary
{
  "id": "d9e1…", "filename": "01_steel_tax_invoice.pdf", "mime_type": "application/pdf",
  "size_bytes": 182311, "page_count": 3, "status": "ready", "stage": null,
  "failed_stage": null, "error_code": null, "error_message": null, "doc_type": "invoice",
  "content_sha256": "9b1f…", "created_at": "…", "updated_at": "…", "ready_at": "…",
  "attempts": {"extract": 1, "index": 1}, "warnings_count": 2
}
```

`status` ∈ `queued | processing | ready | failed`; `stage` ∈ `extraction | indexing` while processing;
`failed_stage` ∈ `extraction | indexing` when failed.

## Auth

| Method & path | Body | Success | Errors |
|---------------|------|---------|--------|
| `POST /auth/signup` | `{email, password, full_name, firm_name}` | `201 Me` — **always creates a new firm**, caller is `owner`; sets cookie | 409 `email_unavailable`, 422 `weak_password`/`validation_error`, 429 |
| `POST /auth/login` | `{email, password}` | `200 Me`, sets cookie (new session id) | 401 `invalid_credentials`, 429 `rate_limited` |
| `POST /auth/logout` | — | `204`, session revoked server-side, cookie cleared | 401, 403 `csrf_failed` |
| `GET /auth/me` | — | `200 Me` | 401 |
| `POST /auth/switch-firm` | `{firm_id}` | `200 Me` with new `active_firm` | 404 `not_found` if not a member of that firm, 403 `csrf_failed` |
| `GET /invitations/{token}` | — (public) | `200 {firm_name, email, role, workspace_name?}` | 404 `invitation_invalid` (unknown, expired or used), 429 |
| `POST /invitations/{token}/accept` | `{full_name, password}` | `200 Me`, membership created, active firm switched | 404 `invitation_invalid`; 409 `login_required` if the email already has an account and the caller is not signed in as that user; 409 `already_member` |

```http
POST /api/auth/login
Content-Type: application/json

{"email": "asha@ledgerline.test", "password": "<demo-password>"}
```
```http
HTTP/1.1 200 OK
Set-Cookie: pd_session=…; HttpOnly; SameSite=Lax; Path=/; Secure

{"user": {…}, "active_firm": {"id": "…", "name": "Ledgerline Associates", "role": "accountant"}, "memberships": […], "csrf_token": "…"}
```

## Firm administration (owner / admin)

| Method & path | Body | Success | Errors |
|---------------|------|---------|--------|
| `GET /firm` | — | `{id, name, slug, is_solo, created_at, counts:{members, workspaces, documents}}` | 403 for accountant/client |
| `GET /firm/members` | — | `[{user_id, email, full_name, role, client_workspace_id, workspaces:[{id,name}]}]` | 403 |
| `PATCH /firm/members/{user_id}` | `{role}` | `200` member | 403; 404; 409 `last_owner`; 400 `invalid_role_change` (client → staff) |
| `DELETE /firm/members/{user_id}` | — | `204` | 403; 404; 409 `last_owner` |
| `POST /firm/invitations` | `{email, role, workspace_id?}` (`workspace_id` required for `client`) | `201 {id, email, role, invite_url, expires_at}` — token shown **once** | 403; 404 unknown workspace; 422 `workspace_required` (client without workspace); 409 `already_member` |
| `GET /firm/invitations` | — | pending `[{id, email, role, workspace_id, created_at, expires_at}]` (no tokens) | 403 |
| `GET /firm/ops` | — | backlog signals for this firm (below) | 403 |

```json
{"queued": 4, "running": 1, "failed": 1, "dead": 0,
 "oldest_queued_age_seconds": 37.2, "avg_processing_seconds_24h": 11.8, "documents_ready": 23}
```

## Workspaces

| Method & path | Body | Success | Errors |
|---------------|------|---------|--------|
| `GET /workspaces` | — | visible only: `[{id, name, slug, created_at, document_counts:{total, ready, processing, queued, failed}}]` | 401 |
| `POST /workspaces` | `{name}` | `201` workspace (+ `workspace_index_state` row, version 0) | 403 for accountant/client; 422 |
| `GET /workspaces/{ws}` | — | workspace + `members:[{user_id, full_name, role}]` + `limits:{max_upload_bytes, max_pdfs_per_workspace, max_files_per_batch, max_pdf_pages}` | 404 |
| `POST /workspaces/{ws}/assignments` | `{user_id}` | `201` | 403; 404; 422 `invalid_assignee` if the user is not an accountant of this firm |
| `DELETE /workspaces/{ws}/assignments/{user_id}` | — | `204` | 403; 404 |

## Documents

### `POST /workspaces/{ws}/documents` — multipart, field `files` (1..N) → **202**

Per-file validation; one bad file never fails the batch.

```json
{
  "batch_id": "1c0a…",
  "items": [
    {"filename": "01_steel_tax_invoice.pdf", "outcome": "accepted", "document_id": "d9e1…", "status": "queued"},
    {"filename": "01_steel_tax_invoice (copy).pdf", "outcome": "duplicate", "document_id": "d9e1…", "status": "ready"},
    {"filename": "notes.docx", "outcome": "rejected",
     "error": {"code": "unsupported_type", "message": "Only PDF, PNG and JPEG files are supported."}}
  ]
}
```

| Item error code | Rule |
|-----------------|------|
| `unsupported_type` | Magic bytes not `%PDF-`, PNG signature or JPEG `FFD8FF` (extension and declared type ignored) |
| `file_too_large` | `> max_upload_bytes` (25 MB) |
| `empty_file` | 0 bytes |
| `workspace_pdf_limit` | Workspace already has `max_pdfs_per_workspace` (50) PDFs |
| `batch_too_large` | More than `max_files_per_batch` (20) files (whole request rejected, 422) |

Request-level errors: 401, 403 `csrf_failed`, 404 workspace, 413.
Deep checks (page count > 60, encrypted, corrupt, pixel bomb) happen in the worker and surface as
`status=failed, failed_stage=extraction, error_code=…`.

### Read and act on documents

| Method & path | Success | Notes / errors |
|---------------|---------|----------------|
| `GET /workspaces/{ws}/documents` | `[DocumentSummary]` | Polled by the UI every few seconds while anything is in flight |
| `GET /workspaces/{ws}/documents/{doc}` | `DocumentSummary + events:[{event, stage, message, attempt, created_at}]` | 404 if doc not in `ws` |
| `GET …/{doc}/pages` | `[{page_no, width, height, rotation, source, ocr_confidence, transcription, image_url}]` | `image_url` = `/api/workspaces/{ws}/documents/{doc}/pages/{n}/image` |
| `GET …/{doc}/pages/{n}` | page + `layout` (blocks/lines/words with bboxes) | 404 unknown page |
| `GET …/{doc}/pages/{n}/image` | `image/png`, `Cache-Control: private, max-age=300` | Authorised stream from storage |
| `GET …/{doc}/file` | Original bytes, `Content-Disposition: inline`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox` | |
| `GET …/{doc}/extraction` | `ExtractionExport` ([LLD/05](05-extraction-and-citations.md)) | 409 `extraction_not_ready` before the extract stage completes |
| `GET …/{doc}/export.json` | Same body, `Content-Disposition: attachment` | Audited |
| `POST …/{doc}/retry` | `202 {document_id, job_id, status: "queued", stage}` | Only when `status=failed`; re-runs **only the failed stage** (`stage` = the failed one); 409 `not_retryable` otherwise; audited |
| `DELETE …/{doc}` | `204` | Not for clients (403). Deletes rows (cascade jobs/chunks/facts) and bumps `workspace_index_state.version`; storage prefix removed after commit |

## Chat and search

| Method & path | Body | Success | Errors |
|---------------|------|---------|--------|
| `GET /workspaces/{ws}/chat/sessions` | — | caller's own sessions `[{id, title, created_at, updated_at}]` | 404 ws |
| `POST /workspaces/{ws}/chat/sessions` | `{title?}` | `201` session | 404 ws |
| `GET …/chat/sessions/{sid}/messages` | — | `[{id, role, content, answer, created_at}]` | 404 if `sid` belongs to another workspace or user |
| `POST …/chat/sessions/{sid}/messages` | `{question, document_id?}` | `{user_message, assistant_message}`; `assistant_message.answer` is an `Answer` | 404 `sid`/doc not in ws; 422 empty question |
| `GET /workspaces/{ws}/search?q=…&document_id=…` | — | `{results:[Passage], meta}` | 404; 422 |
| `GET /health` | — | `{status:"ok", db:"ok", worker:{last_heartbeat_age_seconds}}` | 503 `{status: "degraded", db: "unavailable", worker: null}` if DB down |

```http
POST /api/workspaces/7c2e…/chat/sessions/51aa…/messages
X-CSRF-Token: 4n7…

{"question": "What is the claim deadline for a delayed temperature-controlled shipment?"}
```
```json
{
  "user_message": {"id": "…", "role": "user", "content": "What is the claim deadline …", "created_at": "…"},
  "assistant_message": {
    "id": "…", "role": "assistant", "content": "Claims for delayed temperature-controlled shipments must be filed within … [1]. The service notice … [2].",
    "answer": {
      "answer": "Claims for delayed temperature-controlled shipments must be filed within … [1] …",
      "status": "answered",
      "citations": [
        {"n": 1, "document_id": "…", "filename": "02_vendor_agreement_24_pages.pdf", "page_no": 14,
         "chunk_id": "…", "kind": "clause",
         "section_path": "13. Schedule C: temperature-controlled shipments",
         "quote": "13.4 … claims … within … days …", "context": "13. Schedule C … 13.3 … 13.4 … 13.5 …",
         "bbox": [72.0, 410.5, 540.2, 452.0]},
        {"n": 2, "document_id": "…", "filename": "01_cold_chain_service_notice.pdf", "page_no": 1, "…": "…"}
      ],
      "facts": [],
      "conflicts": [{"summary": "The service notice states a general deadline; the agreement's Schedule C sets a specific one for temperature-controlled shipments.", "citation_ns": [1, 2]}],
      "unanswered": [],
      "meta": {"cache": "miss", "cache_key": "e3b0…", "index_version": 7, "model": "deterministic",
               "retrieval_ms": 41.7, "total_ms": 63.0, "scope": "workspace", "document_id": null}
    },
    "created_at": "…"
  }
}
```

`Passage = {chunk_id, document_id, filename, page_no, kind, section_path, text, context, bbox, score}`.
When nothing qualifies: `status = "not_found"` and `answer` contains exactly
`Not found in the indexed documents`.
