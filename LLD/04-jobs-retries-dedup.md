# 04 — Jobs, retries and deduplication

## 1. Document state machine (user-visible)

```mermaid
stateDiagram-v2
    [*] --> queued: upload accepted, extract job enqueued in same tx
    queued --> processing_extraction: worker claims extract job
    processing_extraction --> processing_extraction: transient error, backoff retry
    processing_extraction --> processing_indexing: pages + extraction written, index job enqueued
    processing_extraction --> failed_extraction: permanent error, or attempts exhausted
    processing_indexing --> processing_indexing: transient error, backoff retry
    processing_indexing --> ready: generation flip + index_version bump, one tx
    processing_indexing --> failed_indexing: attempts exhausted
    failed_extraction --> queued: POST retry, new extract job
    failed_indexing --> processing_indexing: POST retry, new index job reusing stored extraction
    ready --> [*]
```

| UI label | `status` | `stage` | `failed_stage` |
|----------|----------|---------|----------------|
| Queued | `queued` | – | – |
| Processing · extracting | `processing` | `extraction` | – |
| Processing · indexing | `processing` | `indexing` | – |
| Ready | `ready` | – | – |
| Failed in extraction | `failed` | – | `extraction` (+ `error_code`, `error_message`) |
| Failed in indexing | `failed` | – | `indexing` |

Between stages the document stays `processing` with `stage=indexing` while its index job waits.
Previously ready documents in the workspace remain searchable throughout.

## 2. Job state machine (internal, `jobs` table)

```mermaid
stateDiagram-v2
    [*] --> queued: enqueue, attempts = 0
    queued --> running: claim, attempts += 1, lease starts
    running --> succeeded: stage committed
    running --> queued: transient error and attempts below max, run_after = now + backoff
    running --> queued: lease expired, heartbeat stale, attempts below max
    running --> failed: permanent error, no retry
    running --> dead: attempts reached max_attempts
    succeeded --> [*]
    failed --> [*]
    dead --> [*]
```

| Rule | Value |
|------|-------|
| Max attempts | `job_max_attempts = 3` (column `max_attempts`) |
| Backoff | `run_after = now() + base × 2^(attempt−1) × jitter(0.8–1.2)`, `base = 2 s` ⇒ ≈ 2 s, 4 s, then dead |
| Lease | `job_lease_seconds = 300`; worker updates `heartbeat_at` every ~10 s and between pages |
| Lease recovery | Any worker's sweep: `running AND heartbeat_at < now() − lease` ⇒ `queued` (or `dead` if attempts exhausted), event `lease_expired` |
| Error classes | **permanent** (corrupt/encrypted PDF, unsupported content, too many pages/pixels) ⇒ `failed` at once; **transient** (storage/DB/network error, OCR timeout, injected fault) ⇒ retry |
| Terminal effect on document | `failed` or `dead` ⇒ `documents.status='failed'`, `failed_stage` from the job's stage, `error_code`/`error_message` |
| One live job per stage | Partial unique index `(document_id, stage) WHERE state IN ('queued','running')` |
| Manual retry | `POST …/retry` (only `status=failed`) inserts a **new** job row for the failed stage with `attempts=0`; the dead/failed row stays as history |
| No infinite loops | Attempts are bounded per job row; a manual retry is an explicit, audited user action |

## 3. Claim query (fair, concurrent-safe)

Runs in `system_tx()` (jobs are global); all stage work afterwards runs in `tenant_tx(job.firm_id)`.

```sql
WITH running AS (
    SELECT firm_id, count(*) AS n FROM jobs WHERE state = 'running' GROUP BY firm_id
), candidate AS (
    SELECT j.id
    FROM jobs j
    LEFT JOIN running r ON r.firm_id = j.firm_id
    WHERE j.state = 'queued'
      AND j.run_after <= now()
      AND coalesce(r.n, 0) < :per_firm_max_running          -- fairness cap
    ORDER BY coalesce(r.n, 0), j.run_after                   -- weighted fair: idle firms first, then FIFO
    LIMIT 1
    FOR UPDATE OF j SKIP LOCKED                              -- concurrent workers never block or double-claim
)
UPDATE jobs SET state = 'running', attempts = attempts + 1,
       locked_by = :worker_id, locked_at = now(), heartbeat_at = now(), updated_at = now()
FROM candidate WHERE jobs.id = candidate.id
RETURNING jobs.*;
```

The cap check can be overshot by at most (number of workers − 1) under a race; production makes it
exact with `pg_advisory_xact_lock(hashtext(firm_id::text))` inside the candidate selection, or a
per-firm token table. Overshoot is harmless for correctness (only fairness).

## 4. Idempotency of each stage

| Stage | What it writes | Why a retry (even after partial work) is safe |
|-------|----------------|-----------------------------------------------|
| Upload | Object at `original_key(firm, ws, doc)`; `documents` row; extract job | Look up `(workspace_id, sha256)` first ⇒ `duplicate` without writing anything; otherwise put the object under a fresh server id, then `INSERT … ON CONFLICT (workspace_id, content_sha256) DO NOTHING`. Losing a concurrent race ⇒ the just-written prefix is deleted and the item reported `duplicate`. Enqueue runs in the same transaction as the insert (no document without a job, no job without a document). Next step: a sweeper for prefixes with no document row (left if a transaction rolls back after the put) |
| Enqueue | `jobs` row + `job_events(queued)` | Returns the existing live job if one exists (partial unique index) |
| Extract | Page PNGs at deterministic keys `pages/NNNN.png`; `document_pages`; `extraction_results`; index job | Object puts overwrite the same keys atomically; DB rows are **deleted and re-inserted in one transaction** (`extraction_results` PK = `document_id`, `document_pages` unique `(document_id, page_no)`); enqueue is idempotent |
| Index | `chunks` + `facts` with `index_generation = coalesce(active_generation, 0) + 1` | First deletes rows of any non-active generation (leftovers from a crashed attempt), then inserts generation N+1, then in **one transaction** sets `active_generation = N+1`, `status='ready'`, `ready_at`, bumps `workspace_index_state.version`, marks the job `succeeded`, and deletes generation N. A crash before the flip leaves only invisible rows; a crash after leaves a consistent ready document |
| Delete | Rows (cascade jobs/chunks/facts/pages) + storage prefix + version bump | A worker still holding the deleted document's job sees zero rows / FK violation and ends the job as cancelled |

Search reads only `documents.status='ready' AND chunks.index_generation = documents.active_generation`,
so partial or orphaned generations are never served.

## 5. Deduplication rules

| Case | Outcome |
|------|---------|
| Same bytes, same workspace (any filename) | `duplicate`, existing `document_id`, **no** new job, chunks or search hits |
| Same bytes uploaded concurrently twice | Unique constraint serialises; one `accepted`, one `duplicate` |
| Same filename, different bytes | New document (`accepted`) — filenames are display metadata only |
| Same bytes, different workspace or firm | Separate document in each workspace (no cross-tenant linkage or leakage) |
| PNG vs JPEG of the same scan | Different bytes ⇒ different documents (by design; the brief asks for exact-file dedup) |
| Duplicate of a `failed` document | `duplicate` pointing at the failed document; the user retries it instead |

## 6. Fault-injection demo (repeatable)

| Step | Action | Expected |
|------|--------|----------|
| 1 | Start the worker with `PD_FAULT_INJECTION=index:1` | — |
| 2 | Upload `steel__transient__.pdf` | `202`, `queued` |
| 3 | Watch the document page | Events: `queued` → `started(extract,1)` → `succeeded(extract)` → `started(index,1)` → `retry_scheduled(index,1, transient)` → `started(index,2)` → `succeeded(index)`; status `ready` |
| 4 | Search for a term in it | Exactly one hit per chunk (one active generation) |
| 5 | Upload `corrupted_invoice_expected_failure.pdf` in the same batch | `failed`, `failed_stage=extraction`, one attempt (permanent); other files reach `ready` |
| 6 | Kill the worker mid-extract, restart | Lease expires, job re-queued with `attempts=2`, completes; no duplicate pages |
| 7 | Set `PD_FAULT_INJECTION=index:3`, upload, then clear it and `POST …/retry` | `failed_stage=indexing` after 3 attempts (dead); retry runs **only** indexing, reusing stored extraction, then `ready` |
