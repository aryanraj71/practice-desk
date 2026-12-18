# 03 — Reliability, backlog signals and fairness

## 1. Signals: how we detect a growing backlog or slower queries

All ingestion state lives in Postgres (`jobs`, `job_events`, `documents`), so backlog signals are SQL
queries, not log scraping. The prototype exposes the per-firm view at `GET /api/firm/ops` and worker
liveness at `GET /api/health`; production exports the same queries as Prometheus gauges every 15 s.

| Signal | Definition (source) | Why it matters |
|--------|---------------------|----------------|
| Queue depth by state and stage | `count(*) FROM jobs GROUP BY stage, state` | Raw backlog; autoscaling input |
| **Oldest queued age** | `now() - min(run_after) WHERE state='queued' AND run_after <= now()` | Best single backlog signal — depth can be high but healthy |
| Per-firm oldest queued age | Same, `GROUP BY firm_id` (top-N) | Detects starvation of one tenant even when global age looks fine |
| Running vs cap | `count(*) WHERE state='running' GROUP BY firm_id` | Verifies fairness cap is effective |
| Time-to-ready p50/p95 | `documents.ready_at - documents.created_at` (last 1 h) | User-facing ingestion SLO |
| Stage duration p95 | `job_events` `started` → `succeeded` per stage | Separates OCR slowness from indexing slowness |
| Failure rate / dead rate | `failed`, `dead` per hour ÷ finished | Distinguishes bad files (permanent) from dependency trouble (transient → dead) |
| Retry rate | `retry_scheduled` events per hour | Early warning of a flapping dependency |
| Lease recoveries | Jobs re-queued after `heartbeat_at` older than `job_lease_seconds` | Worker crashes / OOM |
| Worker heartbeat age | `/api/health.worker.last_heartbeat_age_seconds` | No workers alive |
| Search latency p95/p99 | `meta.retrieval_ms`, `meta.total_ms` in structured logs | Query slowness |
| Cache hit rate | `meta.cache` = hit / (hit + miss), bypass tracked separately | Reuse effectiveness; sudden drop after deploy = version bump |
| Not-found rate | `status='not_found'` share | Retrieval regressions or extraction gaps |
| Vision / LLM health | Calls, timeouts, `LLMUnavailable` reasons, breaker state | Dependency degradation |

## 2. SLOs and alerts

| SLO | Target | Alert (page) | Alert (ticket) |
|-----|--------|--------------|----------------|
| Upload acknowledgement | p99 < 2 s | p99 > 5 s for 10 min | — |
| Time-to-ready | p95 ≤ 5 min (≤ 15 min filing week) | Oldest queued age > 20 min | Per-firm oldest age > 2× global for 15 min |
| Chat answer (deterministic) | p95 < 800 ms, p99 < 2 s | p99 > 4 s for 10 min | p95 > 1 s for 1 h |
| Availability (API) | 99.9% monthly | 5xx > 2% for 5 min | — |
| Processing correctness | dead rate < 0.5% of jobs | dead rate > 5% for 15 min (dependency outage) | Permanent-failure spike for one firm (bad batch) |
| Worker liveness | heartbeat < 30 s | No heartbeat for 2 min | — |

## 3. Fairness: one busy firm cannot starve others

Three layers, cheapest first:

| Layer | Mechanism | Prototype | Production |
|-------|-----------|-----------|------------|
| 1. Admission | Per-file limits (size, pages, pixels), batch ≤ 20, ≤ 50 PDFs per workspace, API rate limit | Yes | Plus per-firm **page token bucket** (e.g. 5,000 pages/h refill, burst 20,000) — excess uploads are accepted and queued with a later `run_after`, never rejected silently |
| 2. Claim | Worker only claims a job whose firm has fewer than `per_firm_max_running` running jobs (`FOR UPDATE SKIP LOCKED`) | Cap = 1 per firm | Cap = max(1, 10% of pool); **weighted fair claim**: order candidates by the firm's running count, then by age, so a firm with 0 running jobs goes before a firm with 9 |
| 3. Execution | OCR page timeout 60 s; vision calls per document ≤ 6 and per firm/day budget; max 60 pages per PDF | Yes | Separate OCR queue so text-layer documents never wait behind scans |

Effect: if Firm A uploads 2,000 scanned pages and Firm B uploads one invoice, Firm B's job is claimed by
the next free slot because A is at its running cap; A's backlog drains at its fair share and soaks up
idle capacity when nobody else is waiting (work-conserving). The claim query is in
[LLD/04](../LLD/04-jobs-retries-dedup.md).

## 4. Degraded modes

```mermaid
flowchart TB
    subgraph OCRdep["OCR slow or failing"]
        O1["Per-page timeout 60 s"] --> O2["Page marked low confidence,<br/>warning low_ocr_confidence / illegible_region"]
        O1 --> O3["Process crash or OOM:<br/>lease expires, job re-queued,<br/>attempt counted"]
        O3 --> O4["3 attempts then dead,<br/>document failed at extraction,<br/>manual retry available"]
    end
    subgraph LLMdep["Vision or LLM slow or down"]
        L1["Timeout llm_timeout_seconds"] --> L2["LLMUnavailable raised"]
        L2 --> L3["Circuit breaker opens after N consecutive<br/>failures, half-open probe later"]
        L2 --> L4["Extraction: region flagged for review,<br/>warning vision_unavailable, never guessed"]
        L2 --> L5["Chat: deterministic composer,<br/>meta.model = deterministic"]
    end
    subgraph DBdep["Database slow"]
        D1["Statement timeout on search"] --> D2["503 with retry hint;<br/>ingestion slows, queue grows then drains"]
    end
```

| Dependency state | Upload | Processing | Chat |
|------------------|--------|-----------|------|
| All healthy | 202 | normal | normal |
| OCR pool saturated | 202 (unaffected) | Queue grows; per-firm fairness keeps all tenants progressing; autoscale on oldest age | Unaffected — reads existing ready generations |
| Vision LLM down | 202 | Continues; low-confidence handwriting flagged `review` + `vision_unavailable` instead of transcribed | — |
| Chat LLM down | — | — | Deterministic grounded answer; same citations, plainer wording |
| Worker process killed | 202 | Running job's heartbeat stops → lease expiry (300 s) → re-queued; stage is idempotent so no duplicates | Unaffected |
| Object storage down | Upload fails before the DB insert (nothing half-created) → 503 | Jobs fail transiently → backoff → retry | Page images unavailable; text answers still work |
| Postgres down | 503 | Workers back off | 503 |

Breaker policy (production): open after 5 consecutive failures or > 50% errors in 30 s, stay open 60 s,
then allow one probe. While open, callers skip the dependency immediately (no timeout wait).

## 5. What survives a restart

| State | Durable? | Where |
|-------|----------|-------|
| Uploaded originals | Yes | Object storage, written **before** the DB row commits |
| Document rows, statuses, errors | Yes | `documents` |
| Queue, attempts, backoff schedule | Yes | `jobs` (`state`, `attempts`, `run_after`) |
| History of what happened | Yes | `job_events` (shown on the document page) |
| In-flight job on a killed worker | Recovered | Lease expiry re-queues it; partial outputs are overwritten (extract) or are an invisible non-active generation (index) |
| Sessions, rate-limit windows | Yes | `sessions`, `rate_limits` (shared across replicas) |
| Query cache | Yes (but disposable) | `query_cache`; correctness never depends on it |
| Circuit-breaker state, in-process LLM budget counters | No | Rebuilt on start; per-document budget is re-derived from the job |

Retries are bounded: `job_max_attempts = 3` with exponential backoff (2 s, 4 s), then `dead`.
There is no infinite retry loop; a human retry (`POST .../retry`) creates a fresh job row for only the
failed stage.

## 6. Recovery demo (fault injection)

`PD_FAULT_INJECTION=index:1` makes the first indexing attempt fail with a transient error for files
whose name contains `__transient__`. Expected timeline on the document page:

`queued → started(extract) → succeeded(extract) → started(index) → retry_scheduled(attempt 1) →
started(index, attempt 2) → succeeded → ready`, with exactly one generation of chunks and one search hit.
The corrupted fixture `corrupted_invoice_expected_failure.pdf` shows the permanent path:
`failed(failed_stage=extraction)` with a permanent error code (e.g. a corrupt-PDF code) on the first attempt, no retries, while other jobs in the
same batch complete.
