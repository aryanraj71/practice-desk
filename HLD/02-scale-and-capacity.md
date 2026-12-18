# 02 — Scale assumptions and capacity plan

The prototype runs on free tiers. This document sizes the same architecture for **thousands of
accountants across independent firms** and states every assumption so the numbers can be re-derived.

## 1. Workload assumptions

| Assumption | Value | Reasoning |
|------------|-------|-----------|
| Firms (tenants) | 1,500 | Mostly small practices: ~70% have 1–3 accountants, a few have 50+ |
| Active accountants | 5,000 | ≈ 3.3 per firm on average, heavily skewed |
| Client users (registered / weekly active) | 10,000 / 1,000 | Clients mostly upload; few chat |
| Client workspaces | ~60,000 | ~12 per accountant (≤ 50 PDFs each, enforced) |
| Docs uploaded per accountant per working day | 20 (normal), 50 (filing week) | Includes client uploads |
| Average pages per document | 3 | Invoices 1–3, agreements up to 60 (cap) |
| Working hours | 10 h/day (09:00–19:00 IST) | Single dominant timezone, so peaks align |
| Peak hour vs average hour | 2× | Morning batch uploads, deadline afternoons |
| Page mix | 55% text layer, 40% OCR, 5% contain a low-confidence handwriting region | Demo fixtures + typical SME scans |
| Questions per active accountant | ~1 every 3 min while working, 40% concurrently active at peak | Review sessions are bursty |

### Derived inflow

| Metric | Normal day | Filing-week day | Filing-week peak hour |
|--------|-----------:|----------------:|----------------------:|
| Documents | 100,000 | 250,000 | 50,000 (**≈ 14 docs/s**) |
| Pages | 300,000 | 750,000 | 150,000 (**≈ 42 pages/s**) |
| OCR pages | 120,000 | 300,000 | 60,000 (≈ 17 pages/s) |
| Vision-eligible regions (before budget) | 15,000 | 37,500 | 7,500 |
| Upload ingress (≈ 600 KB/doc) | 60 GB | 150 GB | 30 GB (≈ 67 Mbit/s) |

### Derived query traffic (filing-week peak)

| Request class | Rate | Cost per request |
|---------------|-----:|------------------|
| Chat questions (2,000 concurrent × 1 / 3 min, ×3 burst) | ~35 QPS | 30–80 ms SQL + ~20 ms re-rank (deterministic); +1–3 s wall, ~0 CPU, if LLM composer |
| `/search` passages | ~5 QPS | Same retrieval, no composer |
| Document-list status polling (≈1,000 tabs with in-flight docs, every 3 s) | ~330 RPS | One indexed `workspace_id` scan, < 5 ms |
| Page images, extraction views, exports | ~150 RPS | Streamed from object storage |
| **Total API** | **≈ 520 RPS** | Mostly cheap reads |

## 2. Per-page compute model

Measured order of magnitude on one modern vCPU (Tesseract 5, 220 dpi):

| Step | Applies to | vCPU-seconds / page |
|------|-----------|--------------------:|
| Text-layer parse, reading order, table rebuild (PyMuPDF) | 55% | 0.05 |
| Render page PNG for the viewer and citation crops | 100% | 0.15 |
| OpenCV preprocess + Tesseract OSD + OCR | 40% | 2.5 |
| Structuring + chunking + facts + DB writes | 100% | 0.05 |
| **Weighted average** | | **≈ 1.23** |

Vision LLM calls are I/O-bound (1–5 s wall each, negligible CPU) and capped per document
(`llm_max_calls_per_document = 6`) and per firm per day.

## 3. Capacity plan

| Component | Normal day | Filing-week peak hour | Scaling signal |
|-----------|-----------|-----------------------|----------------|
| **Extract workers (OCR pool)** | 8.3 pages/s × 1.23 ≈ 10 vCPU busy → **4 × 4-vCPU nodes** | 42 pages/s × 1.23 ≈ 52 vCPU busy → at 70% target **≈ 75 vCPU (19 nodes)** | Queue depth of `extract` jobs and oldest queued age (HPA/KEDA on a Postgres query) |
| **Index workers** | 1 node | 2–3 nodes | `index` queue depth; DB write latency |
| **API pods** (2 vCPU each, ~150 light RPS or ~25 deterministic chat QPS) | 2 (min, for HA) | 6 | CPU + p95 latency |
| **Next.js web pods** | 2 | 3 | CPU; mostly static + proxy |
| **Postgres primary** | 8 vCPU / 32 GB | 16 vCPU / 64 GB | Write throughput: ~42 pages/s × (1 page row + ~12 chunks) ≈ 550 rows/s + GIN maintenance |
| **Postgres read replicas** (search + UI reads) | 1 | 2 | Search p95, replica CPU |
| **Object storage** | unbounded | unbounded | Cost only |

**Peak strategy: absorb, don't over-provision.** Sizing OCR for the absolute peak hour would waste
most of the fleet for 50 weeks a year. Instead the pool autoscales between 4 and ~20 nodes and the
durable queue absorbs the rest. With the pool capped at 48 vCPU in the worst hour, backlog grows by
~(52 − 34) ≈ 18 vCPU-s/s ≈ 15 pages/s for that hour and drains within the following hour, keeping the
filing-week SLO of *p95 time-to-ready ≤ 15 min* (normal ≤ 5 min). Fairness rules (see
[03](03-reliability-and-backlog.md)) ensure that backlog is spread across firms, not concentrated on the
firm that uploaded last.

### Storage growth

| Data | Per page | Year 1 (≈ 80 M pages) | Where |
|------|---------:|----------------------:|-------|
| Original file | ~200 KB | 16 TB | Object storage |
| Rendered page image (PNG; WebP later ≈ 3× smaller) | ~250 KB | 20 TB | Object storage |
| `document_pages` (transcription + word geometry `layout` jsonb) | ~40 KB | 3.2 TB | Postgres → move `layout` to object storage (compressed) at scale |
| `chunks` + tsvector + GIN + trigram | ~30 KB | 2.4 TB | Postgres (hot) |
| `extraction_results`, `facts`, jobs, events | ~8 KB | 0.6 TB | Postgres |

Year-1 relational data at ~3 TB (after moving `layout` out) is reached gradually; mitigations in order:
(1) hash-partition the large tenant tables by `firm_id` (RLS policies apply per partition),
(2) keep only the current + previous financial year "hot" and detach older partitions to cheap storage
with re-index on demand, (3) move retrieval to OpenSearch or Citus only if (1)–(2) stop being enough
(see [05](05-storage-indexing-cost.md)).

## 4. What scales separately

```mermaid
flowchart LR
    LB["Load balancer"] --> WEB["Next.js pods<br/>scale on CPU"]
    WEB --> API["API pods<br/>scale on CPU and p95"]
    API --> PGP[("Postgres primary<br/>writes, queue claims")]
    API --> PGR[("Read replicas<br/>search, lists, extraction views")]
    PGP --> X["Extract workers<br/>text-layer route, cheap"]
    PGP --> OCR["OCR pool<br/>CPU-heavy, spot instances,<br/>scale on OCR queue age"]
    PGP --> IDX["Index workers<br/>scale on index queue depth"]
    OCR -.-> VIS["Vision LLM<br/>rate-limited by budget"]
    X --> S3[("Object storage")]
    OCR --> S3
```

| Unit | Why it is separate | State |
|------|--------------------|-------|
| API pods | Latency-sensitive, must never share CPU with OCR | Stateless |
| Extract workers (text layer) | Fast; should not queue behind scans | Stateless |
| OCR pool | 95% of ingestion CPU; spiky; safe on spot/preemptible nodes because jobs are leased and retried | Stateless |
| Index workers | DB-write bound, not CPU bound; scaling them is limited by primary write capacity | Stateless |
| Search read replicas | Reads scale independently of ingestion writes. Replica lag only delays when a new document appears (the flip is one transaction, so a replica shows the old or the new generation, never a partial one) | Replicated |
| Postgres primary | Vertical first; then partitioning by firm | Stateful |

In the prototype there is one `extract` stage that routes per page; production splits it into two
queues (`extract_text`, `extract_ocr`) by first sniffing the PDF for a text layer, so cheap documents
never wait behind scans.

## 5. Shared-resource limits (per tenant)

| Resource | Limit (prototype setting) | Purpose |
|----------|---------------------------|---------|
| File size | 25 MB (`max_upload_bytes`) | Memory and OCR bound |
| Pages per PDF | 60 (`max_pdf_pages`) | Bounds one job's runtime (24-page agreement fits) |
| Image pixels | 40 MP (`max_image_pixels`) | Decompression-bomb guard |
| Files per batch | 20 (`max_files_per_batch`) | Request size bound |
| PDFs per workspace | 50 (`max_pdfs_per_workspace`) | Brief requirement; bounds workspace index size |
| Running jobs per firm | 1 in prototype (`per_firm_max_running`), ~10% of pool in production | Fairness |
| Vision calls | 6 per document (`llm_max_calls_per_document`) + per-firm daily budget | Cost + dependency bound |
| OCR time per page | 60 s (`ocr_page_timeout_seconds`) | Pathological images cannot pin a worker |
| Pages per firm per day | Token bucket (production) sized by plan | Fair share of OCR pool |
| API requests | 240 / min / user, login 10 / min | Abuse + noisy neighbour |
| Query cache | 500 entries / workspace, TTL 1 h | Bounded memory per tenant |
