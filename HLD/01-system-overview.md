# 01 — System overview

## 1. Context

```mermaid
flowchart LR
    subgraph FirmA["Firm A: Ledgerline Associates (tenant)"]
        OA["Owner / Admin"]
        AC["Accountants<br/>(assigned workspaces only)"]
        CU["Client user<br/>(own workspace only)"]
    end
    subgraph FirmB["Firm B: Northstar Tax Partners (tenant)"]
        OB["Owner"]
    end
    PD["Practice Desk<br/>(SaaS)"]
    LLM["Optional OpenAI-compatible<br/>LLM / vision endpoint"]
    OA -->|"manage members, workspaces, assignments"| PD
    AC -->|"upload, review extraction, ask questions"| PD
    CU -->|"upload + chat in own workspace"| PD
    OB -->|"same product, isolated data"| PD
    PD -.->|"server-side only, budgeted,<br/>optional"| LLM
```

Users never see each other's firms. A person can belong to several firms (one membership each) and
switches the **active firm** explicitly; the UI always shows the active firm and active client workspace.

## 2. Container diagram with tenancy boundaries

```mermaid
flowchart TB
    Browser["Browser<br/>(no secrets, same-origin only)"]

    subgraph Edge["Web tier"]
        Next["Next.js server<br/>App Router UI + rewrite /api/* to FastAPI"]
    end

    subgraph AppTier["Application tier (stateless, horizontally scaled)"]
        API["FastAPI API<br/>session + CSRF + rate limit<br/>role and workspace checks<br/>tenant_tx(active_firm)"]
        W1["Worker: extract<br/>PyMuPDF / OpenCV + Tesseract<br/>optional vision"]
        W2["Worker: index<br/>chunks + facts + generation flip"]
    end

    subgraph Data["Data tier"]
        subgraph PG["PostgreSQL 16 (RLS: firm_id = app.firm_id, FORCE, fail-closed)"]
            Global["Global tables<br/>users, firms, memberships,<br/>sessions, invitations, rate_limits, jobs"]
            subgraph TenantA["Firm A rows"]
                WSA1["Workspace: Juniper Transit<br/>documents, pages, extraction,<br/>chunks, facts, chat, cache"]
                WSA2["Workspace: Meridian Venue Works<br/>..."]
            end
            subgraph TenantB["Firm B rows"]
                WSB1["Workspace: Harbor Foods<br/>..."]
            end
        end
        S3["Object storage (R2)<br/>firms/FIRM/ws/WS/docs/DOC/original<br/>.../pages/NNNN.png"]
    end

    LLM["Optional LLM / vision<br/>(timeout, budget, circuit breaker)"]

    Browser -->|"HTTPS, cookie pd_session,<br/>X-CSRF-Token"| Next
    Next -->|"server-side rewrite<br/>(private network)"| API
    API --> Global
    API -->|"tenant_tx(firm)"| TenantA
    API -->|"tenant_tx(firm)"| TenantB
    API -->|"put original<br/>stream page images"| S3
    W1 -->|"claim job: SKIP LOCKED<br/>per-firm running cap"| Global
    W1 -->|"tenant_tx(job.firm_id)"| TenantA
    W1 --> S3
    W1 -.->|"low-confidence handwriting only"| LLM
    W2 -->|"tenant_tx(job.firm_id)"| TenantA
    API -.->|"optional answer composer,<br/>citations validated"| LLM
```

**Boundaries drawn explicitly**

| Boundary | Enforced by |
|----------|-------------|
| Browser ↔ server | Same-origin only; httpOnly `SameSite=Lax` session cookie; `X-CSRF-Token` on every non-GET; CSP; no API keys in client bundles |
| Firm ↔ firm | API resolves `active_firm_id` from the session and re-checks the membership on every request; every tenant query runs in `tenant_tx(firm_id)` so RLS hides other firms' rows even if a query forgets a filter |
| Client workspace ↔ client workspace (same firm) | API visibility rule: owner/admin see all; accountant only `workspace_assignments`; client only `memberships.client_workspace_id`. Every document, page, chunk, chat session and cache row carries `workspace_id`, and every query filters by it. Invisible ⇒ **404** |
| Storage | Keys are server-generated and prefixed `firms/<firm>/ws/<ws>/docs/<doc>/`; the browser never receives a bucket URL — bytes are streamed by the API after the same checks |
| Model provider | Only the minimum excerpt is sent (a cropped region for vision; retrieved passages for the composer); never whole workspaces; provider is optional |

## 3. Main flows

### 3.1 Upload (synchronous part, < 1 s per file)

```mermaid
flowchart LR
    U["Browser: multipart files"] --> P["Next proxy"] --> A["API: authz + CSRF"]
    A --> V{"Per-file checks<br/>magic bytes, size, empty,<br/>50-PDF cap, batch size"}
    V -->|"reject"| R["item outcome: rejected + code"]
    V -->|"ok"| H["sha256 of bytes"]
    H --> E{"same sha256 already<br/>in this workspace?"}
    E -->|"yes"| DUP["outcome: duplicate<br/>existing document_id, no job"]
    E -->|"no"| S["put original to storage<br/>key from fresh server id"]
    S --> D{"INSERT documents<br/>ON CONFLICT (workspace_id, sha256)<br/>DO NOTHING"}
    D -->|"lost a concurrent race"| DUP
    D -->|"inserted"| J["enqueue extract job<br/>same transaction"]
    J --> ACK["202 batch_id + items<br/>document_id, status=queued"]
```

### 3.2 Processing and indexing (asynchronous)

```mermaid
flowchart LR
    Q[("jobs: queued")] -->|"claim SKIP LOCKED,<br/>per-firm cap"| X["Extract stage"]
    X --> RT{"Route per page"}
    RT -->|"text layer present"| TL["PyMuPDF words + bboxes<br/>reading order, table rebuild"]
    RT -->|"scanned / image"| OCR["OpenCV preprocess<br/>Tesseract OSD rotate + OCR"]
    OCR -->|"low-confidence handwriting<br/>and budget left"| VIS["Vision LLM crop<br/>timeout, fallback = flag for review"]
    TL --> STR["Structure: invoice fields,<br/>line items, parties, tables,<br/>reconciliation, warnings"]
    OCR --> STR
    VIS --> STR
    STR --> W1["Replace document_pages +<br/>extraction_results; enqueue index"]
    W1 --> I["Index stage"]
    I --> CH["Chunks per clause / table row /<br/>field block / handwriting<br/>+ party facts, generation N+1"]
    CH --> FLIP["ONE transaction:<br/>active_generation = N+1, status=ready,<br/>workspace_index_state.version += 1"]
```

### 3.3 Chat (read path; never blocked by ingestion)

```mermaid
flowchart LR
    Qn["Question + scope<br/>(workspace or one document)"] --> AZ["API authz<br/>tenant_tx"]
    AZ --> K["cache key = sha256(firm, ws, scope, doc,<br/>normalized q, index_version,<br/>retrieval_version, model_version)"]
    K --> C{"query_cache<br/>hit and not expired?"}
    C -->|"hit"| OUT["Answer, meta.cache = hit"]
    C -->|"miss"| RET["Retrieve: FTS + trigram + heading boost<br/>only ready docs, active generation"]
    RET --> FA["Party facts for entity questions"]
    FA --> COMP["Compose: deterministic,<br/>or LLM with validated citations"]
    COMP --> NA{"evidence above<br/>threshold?"}
    NA -->|"no"| NF["Not found in the indexed documents"]
    NA -->|"yes"| CIT["Answer + citations + conflicts"]
    CIT --> STORE["store in cache, LRU cap"] --> OUT2["Answer, meta.cache = miss"]
```

Because ingestion writes a *new generation* and flips it atomically, a query that runs while a
document is processing sees exactly the previous ready set; the next query after the flip sees the new
document (the bumped `index_version` changes the cache key, so the old cached answer is never served).

## 4. Process model in the prototype

| Process | Command | Notes |
|---------|---------|-------|
| Web | `node server.js` (Next standalone) | Rewrites `/api/*` → `http://127.0.0.1:8000/api/*` |
| API | `uvicorn app.main:app` | Stateless; can run N replicas |
| Worker | `python -m app.worker` | `worker_concurrency` threads, heartbeats into Postgres |

All three run in one container under a small supervisor for the free-tier demo; in production each is a
separate deployment scaled on its own signal (see [02](02-scale-and-capacity.md)).

## 5. Why these technologies

| Decision | Alternatives considered | Rationale |
|----------|------------------------|-----------|
| Postgres queue instead of Redis/SQS/Celery | Celery + Redis, SQS | Enqueue is in the **same transaction** as the document insert (no lost or orphan jobs); state is queryable for status and backlog signals; one less managed service. At ~100 jobs/s peak Postgres `SKIP LOCKED` is comfortably within limits; swap to SQS/Kafka only if claims dominate DB load |
| Postgres FTS + trigram instead of a search cluster | OpenSearch, pgvector | Workspaces are small (≤ 50 PDFs), so per-workspace lexical search is fast; RLS covers search with the same policy; one consistency domain makes "never serve a partial index" a single transaction |
| Tesseract locally instead of a cloud OCR vendor | Textract, Document AI | Free, no data leaves the system, deterministic; vendor is a cost/accuracy trade-off documented in [05](05-storage-indexing-cost.md) |
| Deterministic composer by default | Always-LLM RAG | Works with no model configured, is reproducible in tests, cannot hallucinate a GSTIN; the LLM composer is an optional upgrade with validated citations |
| Next.js proxy | Direct browser → API with CORS | No CORS surface, cookie stays first-party, backend URL and keys never ship to the client |
