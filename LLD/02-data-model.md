# 02 — Data model

Source of truth: `backend/migrations/versions/0001_initial.sql` (+ additive `0002+` migrations per module).
PostgreSQL 16 with `pgcrypto`, `citext`, `pg_trgm`.

## 1. ER diagram

```mermaid
erDiagram
    users ||--o{ memberships : "has"
    firms ||--o{ memberships : "has"
    users ||--o{ sessions : "owns"
    firms ||--o{ invitations : "issues"
    firms ||--o{ workspaces : "owns"
    workspaces ||--o{ workspace_assignments : "assigned via"
    users ||--o{ workspace_assignments : "assigned"
    workspaces ||--|| workspace_index_state : "versioned by"
    workspaces ||--o{ documents : "contains"
    documents ||--o{ jobs : "processed by"
    documents ||--o{ job_events : "history"
    documents ||--o{ document_pages : "has"
    documents ||--o| extraction_results : "extracted to"
    documents ||--o{ chunks : "indexed as"
    documents ||--o{ facts : "states"
    workspaces ||--o{ chat_sessions : "scopes"
    users ||--o{ chat_sessions : "owns"
    chat_sessions ||--o{ chat_messages : "contains"
    workspaces ||--o{ query_cache : "caches"
    firms ||--o{ audit_log : "records"

    users {
        uuid id PK
        citext email UK
        text password_hash
        text full_name
    }
    firms {
        uuid id PK
        text name
        text slug UK
        bool is_solo
    }
    memberships {
        uuid id PK
        uuid firm_id FK
        uuid user_id FK
        text role
        uuid client_workspace_id FK
    }
    sessions {
        uuid id PK
        text token_hash UK
        uuid user_id FK
        uuid active_firm_id FK
        text csrf_token
        timestamptz expires_at
    }
    invitations {
        uuid id PK
        uuid firm_id FK
        citext email
        text role
        uuid workspace_id
        text token_hash UK
        timestamptz expires_at
    }
    workspaces {
        uuid id PK
        uuid firm_id FK
        text name
        text slug
    }
    workspace_assignments {
        uuid id PK
        uuid firm_id
        uuid workspace_id FK
        uuid user_id FK
    }
    workspace_index_state {
        uuid workspace_id PK
        uuid firm_id
        bigint version
    }
    documents {
        uuid id PK
        uuid firm_id
        uuid workspace_id FK
        text filename
        char64 content_sha256
        text status
        text stage
        text failed_stage
        text error_code
        int active_generation
    }
    jobs {
        uuid id PK
        uuid firm_id
        uuid document_id FK
        text stage
        text state
        int attempts
        timestamptz run_after
        timestamptz heartbeat_at
        text error_kind
    }
    job_events {
        bigint id PK
        uuid document_id FK
        uuid job_id
        text event
        int attempt
    }
    document_pages {
        uuid id PK
        uuid document_id FK
        int page_no
        real width
        real height
        text source
        text transcription
        jsonb layout
    }
    extraction_results {
        uuid document_id PK
        text doc_type
        jsonb data
        jsonb warnings
    }
    chunks {
        uuid id PK
        uuid document_id FK
        int index_generation
        int chunk_index
        int page_no
        text kind
        text section_path
        text text
        jsonb bbox
        tsvector tsv
    }
    facts {
        uuid id PK
        uuid document_id FK
        int index_generation
        text role
        text name
        text gstin
        jsonb bbox
    }
    chat_sessions {
        uuid id PK
        uuid workspace_id FK
        uuid user_id FK
    }
    chat_messages {
        uuid id PK
        uuid session_id FK
        text role
        jsonb answer
    }
    query_cache {
        uuid id PK
        uuid workspace_id FK
        char64 cache_key
        bigint index_version
        jsonb result
        timestamptz expires_at
    }
    audit_log {
        bigint id PK
        uuid firm_id
        uuid user_id
        text action
    }
```

## 2. Table notes

| Table | RLS | Purpose | Key constraints and why |
|-------|:---:|---------|-------------------------|
| `users` | – | Global identity | `email citext UNIQUE` (case-insensitive) |
| `firms` | – | Tenant | `slug UNIQUE` |
| `memberships` | – | User ↔ firm with role | `UNIQUE (firm_id, user_id)`; composite FK `(firm_id, client_workspace_id) → workspaces(firm_id, id)` so a client can only be bound to a workspace **of the same firm** |
| `sessions` | – | Server-side sessions | `token_hash` = sha256(cookie token); `active_firm_id`; `csrf_token`; `expires_at`, `revoked_at` |
| `invitations` | – | Join an existing firm | `token_hash UNIQUE`; single use (`accepted_at`), expiring; looked up before any firm context exists |
| `rate_limits` | – | Fixed-window counters | `PK (bucket, window_start)`; shared by all API replicas |
| `workspaces` | ✔ | Client workspace | `UNIQUE (firm_id, slug)`, `UNIQUE (firm_id, id)` (target of composite FKs) |
| `workspace_assignments` | ✔ | Accountant ↔ workspace | `UNIQUE (workspace_id, user_id)`; composite FK to the same firm's workspace |
| `workspace_index_state` | ✔ | Monotonic `version` per workspace | Bumped when the searchable set changes (doc ready, re-index, delete); part of every cache key |
| `documents` | ✔ | One per unique byte content per workspace | **`UNIQUE (workspace_id, content_sha256)`** = dedup; status/stage/failed_stage CHECKs; `active_generation` = generation served to search |
| `jobs` | – | Durable queue | **Partial unique index `(document_id, stage) WHERE state IN ('queued','running')`** = at most one live job per stage; `jobs_claim_idx (state, run_after) WHERE state='queued'`; `jobs_firm_running_idx (firm_id) WHERE state='running'` for the fairness cap. No document content |
| `job_events` | ✔ | Append-only history shown in the UI | `(document_id, id)` index |
| `document_pages` | ✔ | Transcription in reading order + geometry | `UNIQUE (document_id, page_no)`; `page_no ≥ 1`; `width/height` define the bbox space |
| `extraction_results` | ✔ | One structured result per document | `PK document_id` → replaced, never duplicated, on retry |
| `chunks` | ✔ | Retrieval units | `UNIQUE (document_id, index_generation, chunk_index)`; generated `tsv` (section_path weight B, text weight A) with GIN; trigram GIN on `text` and on `section_path` |
| `facts` | ✔ | Party/role facts | Tagged with `index_generation` so they flip with chunks |
| `chat_sessions` / `chat_messages` | ✔ | Per-user, per-workspace conversation | Composite FK keeps messages in the session's firm; context never crosses workspaces |
| `query_cache` | ✔ | Reusable answers | `UNIQUE (workspace_id, cache_key)`; `expires_at`; LRU index on `coalesce(last_hit_at, created_at)` |
| `audit_log` | ✔ | Sensitive actions | `(firm_id, created_at DESC)` |

Every tenant table carries `firm_id`, and child tables reference parents through **composite
`(firm_id, id)` foreign keys**, so a row can never point at a parent in another firm even if application
code passed a mismatched id.

## 3. Row-level security policy

```sql
CREATE FUNCTION pd_current_firm() RETURNS uuid LANGUAGE sql STABLE AS $$
  SELECT nullif(current_setting('app.firm_id', true), '')::uuid
$$;

-- for each of the 13 tenant tables:
ALTER TABLE <t> ENABLE ROW LEVEL SECURITY;
ALTER TABLE <t> FORCE  ROW LEVEL SECURITY;          -- applies to the table owner too
CREATE POLICY tenant_isolation ON <t>
  USING      (firm_id = pd_current_firm())           -- reads, updates, deletes
  WITH CHECK (firm_id = pd_current_firm());          -- inserts, updates
```

| Property | How it holds |
|----------|--------------|
| Fail closed | No `app.firm_id` ⇒ `pd_current_firm()` is NULL ⇒ `firm_id = NULL` is never true ⇒ zero rows |
| No leakage across pooled connections | `tenant_tx` uses `set_config('app.firm_id', :f, true)` — transaction-local, cleared at COMMIT/ROLLBACK |
| No bypass | App role `pd_app` is not a superuser and has no `BYPASSRLS`; `FORCE` covers the owner case |
| Bound value | `firm_id` is validated as a UUID before being set, and passed as a bound parameter |
| Worker writes | Worker claims from `jobs` in `system_tx()` then performs all stage writes in `tenant_tx(job.firm_id)` |

## 4. Additive migrations

| File | Owner | Adds |
|------|-------|------|
| `0002_pipeline_*.sql` | pipeline | `worker_heartbeats` (for `/api/health`) and any queue helpers |
| `0003_search_indexes.sql` | search | Trigram GIN on `section_path`, `facts(document_id, index_generation)`, cache LRU and expiry indexes |
| `0004_api_timezone_and_indexes.sql` | api | DB timezone UTC; indexes for pending invitations, assignments by user, chat sessions by owner, jobs by document |

## 5. Known schema gaps (accepted for the prototype)

| Gap | Impact | Fix |
|-----|--------|-----|
| `audit_log.firm_id` is `NOT NULL`, so a failed login (no firm) cannot be audited there | Failed logins appear only in structured logs + `rate_limits` | Separate global `auth_events` table |
| `facts` has no unique key per `(document_id, index_generation, role, name)` | Idempotency relies on the index stage deleting non-active generations first | Add the unique index |
| `jobs` is outside RLS | Any query on it must filter by an authorised `workspace_id` (API does) | Expose via a `SECURITY DEFINER` view per firm if needed |
