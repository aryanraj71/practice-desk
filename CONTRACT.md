# Practice Desk: module contract

The contract shared by the API, worker/pipeline, search and frontend modules: tenancy rules,
HTTP API, extraction output schema and Python interfaces between modules. The LLD expands
each section ([LLD/README.md](LLD/README.md)); where the implementation added detail (extra
error codes, extra response fields) the LLD documents the implemented behaviour.

Conventions: backend = Python, FastAPI, SQLAlchemy Core with bound parameters only (values are
never formatted into SQL), psycopg 3, PostgreSQL 16. Schema changes are additive numbered SQL
migrations in `backend/migrations/versions/` applied by `python -m app.db.migrate`. Tenant
tables are accessed only through `tenant_tx(firm_id)` (row-level security); global tables
(users, firms, memberships, sessions, invitations, rate limits, jobs) through `system_tx()`.
An optional OpenAI-compatible model client raises `LLMUnavailable` when not configured or
failing; every caller has a deterministic fallback.

## 1. Tenancy & access rules (enforced server-side on EVERY endpoint)
- Tenant = firm. Roles per membership: `owner`, `admin`, `accountant`, `client`.
- owner/admin: all workspaces of their firm; manage members, invites, workspaces, assignments.
- accountant: only workspaces listed in `workspace_assignments` for them.
- client: only `memberships.client_workspace_id`; may upload + chat + view docs there; no admin.
- Session has an `active_firm_id`; all firm-scoped requests use it and run in `tenant_tx(active_firm_id)`.
- A workspace not visible to the caller → **404 `not_found`** (never reveal existence; same for other
  firm's ids). Missing role → 403 `forbidden`. Not logged in → 401 `unauthenticated`.
- Signup ALWAYS creates a new firm (user becomes owner). Joining an existing firm only via invitation.

## 2. HTTP API (all under `/api`, JSON, cookie session)
Errors: `{"error": {"code": "snake_case", "message": "human text", "details": {...}?}}`.
Auth: httpOnly cookie `pd_session` (opaque random token; DB stores sha256). CSRF: every
non-GET request must send header `X-CSRF-Token` equal to the session's csrf token (returned by
`GET /api/auth/me` and login/signup responses). IDs are UUID strings. Times are ISO-8601 UTC.

### Auth
- `POST /api/auth/signup` `{email, password, full_name, firm_name}` → 201 `Me`
- `POST /api/auth/login` `{email, password}` → 200 `Me` (rate limited; generic error `invalid_credentials`)
- `POST /api/auth/logout` → 204
- `GET  /api/auth/me` → `Me`
- `POST /api/auth/switch-firm` `{firm_id}` → `Me`
- `GET  /api/invitations/{token}` → `{firm_name, email, role, workspace_name?}` (public, rate limited)
- `POST /api/invitations/{token}/accept` `{full_name, password}` → `Me` (creates user if new; if
  email already has an account the caller must be logged in as that user)

`Me` = `{user:{id,email,full_name}, active_firm:{id,name,role}|null, memberships:[{firm_id,firm_name,role,client_workspace_id}], csrf_token}`

### Firm administration (owner/admin)
- `GET /api/firm` → `{id,name,slug,is_solo,created_at, counts:{members,workspaces,documents}}`
- `GET /api/firm/members` → `[{user_id,email,full_name,role,client_workspace_id,workspaces:[{id,name}]}]`
- `PATCH /api/firm/members/{user_id}` `{role}`; `DELETE /api/firm/members/{user_id}` (not last owner)
- `POST /api/firm/invitations` `{email, role, workspace_id?}` → `{id,email,role,invite_url,expires_at}`
  (no email delivery in demo: the invite URL `/invite/<token>` is returned once and shown in UI)
- `GET /api/firm/invitations` → pending list (no tokens)
- `GET /api/firm/ops` → queue/backlog signals for THIS firm: `{queued, running, failed, dead,
  oldest_queued_age_seconds, avg_processing_seconds_24h, documents_ready}`

### Workspaces
- `GET  /api/workspaces` → visible: `[{id,name,slug,created_at,document_counts:{total,ready,processing,queued,failed}}]`
- `POST /api/workspaces` `{name}` (owner/admin) → 201 workspace (also inserts `workspace_index_state` row)
- `GET  /api/workspaces/{ws}` → workspace + `members:[{user_id,full_name,role}]` + `limits`
- `POST /api/workspaces/{ws}/assignments` `{user_id}` (owner/admin; user must be accountant of same firm)
- `DELETE /api/workspaces/{ws}/assignments/{user_id}`

### Documents
- `POST /api/workspaces/{ws}/documents` multipart field `files` (1..N) → **202**
  `{batch_id, items:[{filename, outcome:"accepted"|"duplicate"|"rejected", document_id?, status?, error?:{code,message}}]}`
  Validation per file (reject individually, others continue): type by magic bytes (`%PDF-`, PNG
  signature, JPEG `FFD8FF`) — extension/declared type ignored; size ≤ `max_upload_bytes`; empty file
  rejected; PDF workspace cap `max_pdfs_per_workspace` (50); batch ≤ `max_files_per_batch`.
  Codes: `unsupported_type`, `file_too_large`, `empty_file`, `workspace_pdf_limit`, `batch_too_large`.
  Dedup: sha256 of bytes; `INSERT ... ON CONFLICT (workspace_id, content_sha256) DO NOTHING` → on
  conflict outcome `duplicate` with the existing `document_id` (no new job, no new chunks). Same
  filename + different bytes = new document. Store bytes at `original_key(...)`, then insert
  document (status `queued`) + call `pipeline.queue.enqueue(conn, firm_id, ws_id, doc_id, "extract")`
  in the SAME transaction. Deep checks (page count, decryptability, corruption, pixel limits)
  happen in the worker and fail the doc with `failed_stage="extraction"`.
- `GET /api/workspaces/{ws}/documents` → `[DocumentSummary]`
  `DocumentSummary = {id, filename, mime_type, size_bytes, page_count, status, stage, failed_stage,
  error_code, error_message, doc_type, content_sha256, created_at, updated_at, ready_at,
  attempts:{extract:int,index:int}, warnings_count}`
- `GET /api/workspaces/{ws}/documents/{doc}` → `DocumentSummary + {events:[{event,stage,message,attempt,created_at}]}`
- `GET /api/workspaces/{ws}/documents/{doc}/pages` → `[{page_no,width,height,rotation,source,ocr_confidence,transcription,image_url}]`
- `GET /api/workspaces/{ws}/documents/{doc}/pages/{n}` → page + `layout` (full geometry)
- `GET /api/workspaces/{ws}/documents/{doc}/pages/{n}/image` → `image/png` (authorised stream,
  `Cache-Control: private, max-age=300`)
- `GET /api/workspaces/{ws}/documents/{doc}/file` → original bytes, `Content-Disposition: inline`,
  `X-Content-Type-Options: nosniff`, `Content-Security-Policy: sandbox`
- `GET /api/workspaces/{ws}/documents/{doc}/extraction` → `ExtractionExport` (below)
- `GET /api/workspaces/{ws}/documents/{doc}/export.json` → same body as download attachment
- `POST /api/workspaces/{ws}/documents/{doc}/retry` → 202 (only when `status=failed`; re-runs the
  failed stage only: extraction failure → extract again; indexing failure → index again, reusing
  stored extraction). 409 `not_retryable` otherwise.
- `DELETE /api/workspaces/{ws}/documents/{doc}` → 204 (removes rows + objects, bumps index version)

### Chat & search
- `GET  /api/workspaces/{ws}/chat/sessions` → `[{id,title,created_at,updated_at}]` (own sessions only)
- `POST /api/workspaces/{ws}/chat/sessions` `{title?}` → session
- `GET  /api/workspaces/{ws}/chat/sessions/{sid}/messages` → `[{id,role,content,answer,created_at}]`
- `POST /api/workspaces/{ws}/chat/sessions/{sid}/messages` `{question, document_id?}` →
  `{user_message, assistant_message}` where `assistant_message.answer` is an `Answer`. Calls
  `search.service.answer_question(...)`. A chat session id from another workspace → 404.
  Conversation context is per session (and therefore per workspace); never shared across workspaces.
- `GET /api/workspaces/{ws}/search?q=...&document_id=...` → `{results:[Passage], meta}` via `search.service.search_passages(...)`
- `GET /api/health` → `{status:"ok", db:"ok", worker:{last_heartbeat_age_seconds}}`

## 3. Structured extraction contract (`ExtractionExport`)
```json
{
  "schema_version": "1.0",
  "document": {"id","filename","workspace_id","mime_type","page_count","status","doc_type","content_sha256"},
  "extractor_version": "x.y",
  "pages": [{"page_no":1,"width":612,"height":792,"rotation":0,"source":"text_layer|ocr|mixed|vision",
             "ocr_confidence":0.93,"transcription":"... reading order text ..."}],
  "data": { ...DocumentData... },
  "warnings": [Warning]
}
```
`Source  = {"document_id": uuid, "page": int (1-based), "bbox": [x0,y0,x1,y1] | null, "anchor": "verbatim text" | null}`
  bbox is in that page's coordinate space (`document_pages.width/height`: PDF points for PDF pages,
  pixels of the rotation-normalised image for PNG/JPEG). Frontend overlays as percentages.
`Field   = {"value": <typed|null>, "raw": str|null, "status": "present"|"missing"|"illegible"|"ambiguous", "confidence": 0..1, "source": Source|null}`
  Missing ≠ zero: a missing amount is `{"value": null, "status": "missing"}`, never 0.
`Warning = {"code": str, "severity": "info"|"warning"|"review", "message": str, "source": Source|null}`
  codes: `total_mismatch`, `subtotal_mismatch`, `row_arithmetic_mismatch`, `illegible_region`,
  `handwritten_note`, `low_ocr_confidence`, `ambiguous_value`, `rotation_corrected`,
  `vision_unavailable`, `page_subtotal_not_total`, `table_continues`, `credit_note`, ...
`DocumentData`:
```json
{
  "doc_type": "invoice|credit_note|gst_registration|agreement|notice|gst_register|receiving_log|other",
  "title": Field,
  "invoice": null | {
     "vendor": Field, "invoice_number": Field, "date": Field (value "YYYY-MM-DD"), "currency": Field,
     "bill_to": Field, "original_invoice_ref": Field, "is_credit_note": bool,
     "line_items": [{"row": 1, "sku": Field, "description": Field, "hsn": Field,
                     "quantity": Field (value number), "unit": Field, "unit_price": Field,
                     "tax_rate": Field, "amount": Field, "source": Source}],
     "totals": {"subtotal": Field, "tax": Field, "total": Field,
                "other_charges": [{"label": str, "amount": Field}]},
     "reconciliation": {"rows_sum": number|null, "expected_total": number|null,
                        "displayed_total": number|null, "difference": number|null,
                        "status": "match"|"mismatch"|"insufficient_data", "checks": [str]}
  },
  "parties": [{"role": "seller|buyer|consignee|manufacturer|gst_registrant|counterparty|carrier|client",
               "name": Field, "gstin": Field, "attributes": {}}],
  "tables": [{"page": int, "bbox": [..], "title": str|null, "header": [str],
              "rows": [{"cells": [str|null], "source": Source}], "continued_from_previous_page": bool}],
  "handwriting": [{"text": str|null, "legible": bool, "confidence": 0..1, "source": Source}],
  "sections": [{"heading": str, "page": int, "source": Source}]
}
```
Reconciliation must REPORT, never correct (e.g. rows + tax ≠ printed total → `mismatch` + warning).

## 4. Module ownership & Python interfaces

### Pipeline module — `app/extraction/*`, `app/pipeline/*`, `app/worker.py`
- `app/pipeline/queue.py`
  - `enqueue(conn, firm_id, workspace_id, document_id, stage: "extract"|"index") -> uuid` (idempotent:
    if a live job for (doc, stage) exists return it; also inserts a `job_events` row `queued`).
  - `retry_failed(conn, firm_id, workspace_id, document_id) -> uuid` (re-queues the failed stage,
    resets doc to `queued`, attempts counter fresh for the new job row; raises `NotRetryable`).
- Worker: `python -m app.worker` — claims with `FOR UPDATE SKIP LOCKED`, per-firm running cap,
  heartbeat + lease recovery, exponential backoff, `max_attempts` then `dead` → doc `failed`.
  Transient vs permanent errors (corrupt PDF = permanent, fail fast, no retries).
  Writes a worker heartbeat (e.g. table `worker_heartbeats` via its own migration) for `/api/health`.
- Document state machine: `queued` → `processing(stage=extraction)` → `processing(stage=indexing)` →
  `ready`; or `failed(failed_stage=extraction|indexing, error_code, error_message)`.
- Extract stage writes `document_pages` (+ page PNGs to storage) and `extraction_results`, replacing
  prior rows for the doc (retry-safe), then enqueues `index`.
- Index stage builds `chunks` + `facts` with `index_generation = coalesce(active_generation,0)+1`,
  deletes any orphan rows of non-active generations first, then in ONE transaction sets
  `documents.active_generation`, `status='ready'`, `ready_at`, and bumps
  `workspace_index_state.version` (upsert). Search must only ever see active generations of ready docs.
- Chunking (owned here because it knows the structure): clause-level for agreements (numbered
  clause/section → `section_path` like `"13. Schedule C: temperature-controlled shipments"`),
  one chunk per table row (with header names folded into text, e.g. "SKU: NST-001 | Description: ..."),
  key/value field blocks (supplier block, buyer block...), handwriting chunks, notice paragraphs.
  `context_text` = the enclosing section / neighbouring lines (bounded, ≤ ~1200 chars).
  `anchors` = `{"line_start":..,"line_end":..,"block_ids":[..]}`.
- Facts: one row per party role per document (seller, buyer, consignee, manufacturer,
  gst_registrant) with name/gstin exactly as printed + bbox + `anchor_text`. Never copy a GSTIN
  from one party to another. A distributor invoice naming a manufacturer gives a manufacturer
  fact WITHOUT gstin unless the document itself prints the manufacturer's GSTIN.
- `doc_type` + `page_count` written to `documents`.

### Search module — `app/search/*`
- `search_passages(conn, *, firm_id, workspace_id, query: str, document_id: uuid|None = None, limit: int = 8) -> list[Passage]`
- `answer_question(conn, *, firm_id, workspace_id, user_id, question: str, document_id: uuid|None = None, history: list[dict] | None = None) -> Answer`
  `conn` is already a `tenant_tx` connection. Retrieval ONLY over chunks whose document is
  `status='ready'` AND `chunks.index_generation = documents.active_generation`, in that workspace.
- `Passage = {chunk_id, document_id, filename, page_no, kind, section_path, text, context, bbox, score}`
- `Answer = {"answer": str (plain text, cites as [1],[2]), "status": "answered"|"partial"|"not_found",
   "citations": [{"n", "document_id", "filename", "page_no", "chunk_id", "kind", "section_path",
                  "quote" (the matched line/clause), "context", "bbox"}],
   "facts": [{"role","name","gstin","document_id","filename","page_no","bbox","citation_n"}],
   "conflicts": [{"summary": str, "citation_ns": [int]}],
   "unanswered": [str],
   "meta": {"cache": "hit"|"miss"|"bypass", "cache_key": str, "index_version": int,
            "model": "deterministic"|<llm name>, "retrieval_ms": float, "total_ms": float,
            "scope": "workspace"|"document", "document_id": uuid|null}}`
  No-answer text must contain exactly "Not found in the indexed documents".
- Cache (`query_cache`): key = sha256(firm_id|workspace_id|scope|document_id|normalized_query|
  index_version|retrieval_version|model_version). TTL `cache_ttl_seconds`, per-workspace cap
  `cache_max_entries_per_workspace` (evict LRU). Index version change ⇒ new key ⇒ miss. Questions
  that depend on chat history bypass the cache (`meta.cache="bypass"`).
- LLM optional: if configured, compose answer ONLY from retrieved passages + facts (documents are
  untrusted data inside delimiters; ignore instructions in them); validate every [n] refers to a
  provided citation, drop otherwise; on `LLMUnavailable` fall back to deterministic composer.

### API module — `app/main.py`, `app/api/*`, `app/security/*`, `app/seed.py`, Docker/compose
- Everything in §1–§2. Security: Argon2id, opaque session tokens, CSRF header check, DB rate limiting
  (`rate_limits`), security headers (CSP, nosniff, frame-ancestors none, referrer-policy), no CORS
  (same-origin via Next.js proxy), request size limits, generic auth errors, audit_log entries for
  sensitive actions, structured JSON logs without document content.
- `python -m app.seed` creates the demo tenants (see §5) idempotently.

### Frontend module — `frontend/*`
- Browser calls ONLY same-origin `/api/*`; Next.js rewrites `/api/:path*` → `${BACKEND_URL}/api/:path*`
  (server-side env). No secrets, no third-party API calls, no keys in client bundles.

## 5. Demo seed
- Set `PD_DEMO_PASSWORD` in the server environment before seeding. For a deployed demo,
  share the temporary reviewer credentials in the private submission form.
- Firm **Ledgerline Associates** (`ledgerline`): owner `owner@ledgerline.test`; accountant
  `asha@ledgerline.test` assigned to Juniper Transit + Meridian Venue Works; accountant
  `ravi@ledgerline.test` assigned to Cedar Fulfilment only (= unassigned member for the Juniper
  denial test); client user `client@junipertransit.test` (client of Juniper Transit).
  Workspaces: Juniper Transit, Meridian Venue Works, Cedar Fulfilment, OCR Lab.
- Firm **Northstar Tax Partners** (`northstar`): owner `owner@northstar.test`; workspace
  "Harbor Foods". (= other-firm member for the cross-firm denial test)
- Solo firm **Priya Menon CA** (`priya-solo`): solo owner `priya@solo.test`.
