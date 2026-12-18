# Practice Desk — High-Level Design

Practice Desk is a multi-tenant document-intelligence SaaS for accounting practices. Firms sign up,
create client workspaces, assign accountants, upload invoices / agreements / notices / scans, and ask
evidence-backed questions whose every answer links back to a page and a highlighted region.

| # | Document | Answers the brief's question |
|---|----------|------------------------------|
| 01 | [System overview](01-system-overview.md) | System diagram for upload, processing, indexing and chat, with firm and client boundaries; technology choices |
| 02 | [Scale and capacity](02-scale-and-capacity.md) | Production-scale assumptions (users, inflow, queries), capacity plan, what scales separately |
| 03 | [Reliability and backlog](03-reliability-and-backlog.md) | Backlog and query signals, SLOs and alerts, fairness so one busy firm cannot starve others, behaviour when OCR or an LLM is slow or down, what survives a restart |
| 04 | [Security and tenancy](04-security-and-tenancy.md) | Threat model, tenant isolation (API checks + Postgres RLS), prompt injection, upload attacks, secrets |
| 05 | [Storage, indexing and cost](05-storage-indexing-cost.md) | Storage, indexing and cost trade-offs, monthly cost at prototype vs 5k-user scale, when to add pgvector / OpenSearch / an OCR vendor |

Low-level details (API contracts, schema, state machines, ranking formula, sequence diagrams) are in
[`../LLD/`](../LLD/README.md). The implementation contract that all modules follow is
[`../CONTRACT.md`](../CONTRACT.md).

## Design principles

1. **Tenancy is enforced twice.** Every request is authorised in the API (role + workspace visibility)
   *and* every tenant query runs in a transaction whose Postgres row-level-security context is the
   caller's active firm. Missing context matches nothing (fail closed).
2. **Upload acknowledges, workers do the work.** `POST .../documents` returns `202` with stable
   document IDs; extraction and indexing run in separate worker processes from a durable Postgres
   queue. Chat never waits on ingestion.
3. **Search only sees complete work.** A document is searchable only when `status='ready'` and only
   its `active_generation` of chunks is visible. A re-index builds a new generation and flips it in
   one transaction.
4. **Never guess.** Illegible or ambiguous regions are flagged for review; missing values stay `null`,
   never `0`; totals that do not reconcile are reported, not corrected; unsupported answers say
   *"Not found in the indexed documents"*.
5. **Every external dependency is optional.** OCR is local (Tesseract). The vision/LLM endpoint is
   used only behind a budget, a timeout and a deterministic fallback, so the system is fully
   functional with no model configured.
6. **No secrets in the browser.** The browser talks only to its own origin; Next.js proxies `/api/*`
   to FastAPI server-side. Keys live only in server environment variables.

## Technology at a glance

| Layer | Choice | Why |
|-------|--------|-----|
| Web UI | Next.js (App Router, TypeScript, Tailwind) | Server-side rewrite proxy gives same-origin API (no CORS, cookie auth, no keys in bundles); standalone output fits in one image |
| API | FastAPI + SQLAlchemy Core (`text()` with bound params) | Typed request models, streaming file responses, explicit SQL that is easy to audit for tenancy; no ORM magic hiding a missing `workspace_id` filter |
| Workers | `python -m app.worker`, Postgres-backed queue (`FOR UPDATE SKIP LOCKED`) | Durable, transactional enqueue with the document insert, no extra broker to run on a free tier; scales horizontally |
| Database | PostgreSQL 16 (Neon in deployment) | Tenants, jobs, extraction JSON (`jsonb`), chunks with generated `tsvector` (GIN) + `pg_trgm`, facts, chat, query cache, audit — all under RLS |
| Object storage | S3-compatible (Cloudflare R2); local FS in dev | Originals + rendered page PNGs; server-generated keys only; zero egress cost on R2 |
| Extraction | PyMuPDF text layer; OpenCV + Tesseract 5 OCR with OSD rotation; optional vision LLM for low-confidence handwriting | Cheapest correct route per page; heavy steps only when needed and bounded |
| Retrieval | Postgres FTS (`ts_rank_cd`) + trigram + section-heading boost + Python re-ranker; structured party facts | Clause/row-level matching, deterministic and CPU-only; pgvector is the documented next step |
| Deploy | One Docker image (Next standalone + uvicorn + worker) on a free container host; Neon free; R2 free | Reviewers open a URL; nothing paid required |
