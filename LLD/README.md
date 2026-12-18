# Practice Desk — Low-Level Design

| # | Document | Covers |
|---|----------|--------|
| 01 | [API contracts](01-api-contracts.md) | Every endpoint with request/response examples and error codes |
| 02 | [Data model](02-data-model.md) | ER diagram, table notes, constraints that enforce dedup/idempotency, RLS policy |
| 03 | [Access control](03-access-control.md) | Role matrix, per-request check sequence, firm switch, client restrictions, citation-link authorisation |
| 04 | [Jobs, retries and dedup](04-jobs-retries-dedup.md) | Document and job state machines, claim query, backoff, leases, idempotency per stage, dedup rules, fault-injection demo |
| 05 | [Extraction and citations](05-extraction-and-citations.md) | Routing per page, `ExtractionExport` schema, Field/Source/Warning semantics, reconciliation, coordinate spaces, citation mapping |
| 06 | [Search and cache](06-search-and-cache.md) | Chunking, ranking formula, entity resolution with facts, no-answer threshold, conflicts, cache key/invalidation/bypass |
| 07 | [Upload-to-search sequence](07-upload-to-search-sequence.md) | End-to-end sequence: browser → proxy → API → storage/DB → worker extract → index → generation flip → chat cache miss/hit |

The authoritative implementation contract is [`../CONTRACT.md`](../CONTRACT.md); the schema is
[`backend/migrations/versions/`](../backend/migrations/versions/). High-level design is in
[`../HLD/`](../HLD/README.md).

## Code map

| Concern | Module |
|---------|--------|
| Settings and limits (`PD_*` env) | `backend/app/config.py` |
| DB scopes `tenant_tx(firm_id)` / `system_tx()` | `backend/app/db/session.py` |
| Sessions, CSRF, rate limits, passwords, audit | `backend/app/security/` |
| HTTP routes and services | `backend/app/api/` |
| Queue, worker, stages | `backend/app/pipeline/`, `backend/app/worker.py` |
| Extraction routes and structuring | `backend/app/extraction/` |
| Retrieval, answer composition, cache | `backend/app/search/` |
| Object storage keys | `backend/app/storage/` |
| Optional LLM / vision client | `backend/app/llm/` |
| UI (same-origin proxy in `next.config.ts`) | `frontend/` |
