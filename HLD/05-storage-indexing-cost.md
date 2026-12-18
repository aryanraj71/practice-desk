# 05 — Storage, indexing and cost trade-offs

## 1. Where data lives

The small hosted prototype can use a PostgreSQL-backed object store (`PD_STORAGE_BACKEND=postgres`)
so originals and rendered pages survive an ephemeral container restart. Objects are keyed by firm
and document, and their table enforces row-level security. This avoids provisioning a separate
storage service for the demo. At production scale, use the S3-compatible design below to avoid
storing large blobs alongside transactional and search data.

| Data | Store | Why |
|------|-------|-----|
| Original uploads | Object storage (R2), key `firms/{firm}/ws/{ws}/docs/{doc}/original` | Large, immutable, cheap; zero egress fees on R2 |
| Rendered page PNGs | Object storage, `.../pages/{NNNN}.png` | Viewer + citation highlights without re-rendering; streamed through the API after authorisation |
| Page transcription + word geometry (`layout`) | Postgres `document_pages` (jsonb) | Needed for inspection and bbox mapping; moves to object storage (gzip JSON) at scale |
| Structured extraction | Postgres `extraction_results.data` (jsonb) | One row per document, replaced on retry, served as `ExtractionExport` |
| Retrieval units | Postgres `chunks` with generated `tsvector` (GIN) + trigram GIN | Same transaction domain as status flips; RLS applies to search |
| Party facts | Postgres `facts` | Typed lookup for "who supplied / manufactured / GSTIN" questions |
| Query cache | Postgres `query_cache` | Shared across API replicas; RLS-scoped; bounded per workspace |

## 2. Indexing trade-offs

| Option | Pros | Cons | Decision |
|--------|------|------|----------|
| **Postgres FTS + pg_trgm (chosen)** | No extra service; transactional with document status (atomic generation flip); RLS covers search; deterministic; exact tokens such as GSTINs, SKUs and invoice numbers match well; trigram tolerates OCR noise | Lexical only — synonyms/paraphrase weaker; global GIN index filtered by workspace | Right for ≤ 50 PDFs per workspace and clause-level questions |
| pgvector embeddings (hybrid) | Paraphrase recall ("late claim window" ↔ "notice of loss within") | Embedding model needs CPU/GPU or a paid API; non-deterministic across model versions; adds a re-index on model change | **Next step.** Not in the prototype: CPU-only free tier, determinism for repeatable checks, and lexical + section structure already finds buried clauses |
| OpenSearch / Elasticsearch | Mature BM25, aggregations, horizontal scale | Second consistency domain (must replicate the generation flip), separate tenancy enforcement, ops cost | Only when Postgres partitioning no longer keeps search p95 < 800 ms |
| Whole-document context to an LLM | Simple | Expensive, slow, violates "do not send the whole agreement", weaker citations | Rejected |

### How pgvector slots in (no redesign)

1. Migration adds `chunks.embedding vector(384)` + HNSW index, filled by the **index** stage for the new
   generation only (so it inherits the atomic flip).
2. Retrieval runs a second candidate query (`ORDER BY embedding <=> :qvec LIMIT 50`, same
   `workspace_id` / `active_generation` filters) and fuses with lexical candidates via reciprocal-rank
   fusion before the existing re-ranker.
3. `retrieval_version` is bumped (e.g. `r2`), which changes every cache key — no stale cached answers.
4. Embedding model name joins `model_version` in the cache key; changing the model triggers a background
   re-index that writes a new generation per document.

### Scaling the index

| Stage | Trigger | Action |
|-------|---------|--------|
| 1 | > 200 M chunk rows or GIN bloat | Hash-partition `chunks`, `facts`, `document_pages` by `firm_id`; add `btree_gin` composite `(workspace_id, tsv)` |
| 2 | Hot set too large for RAM | Keep current + previous financial year hot; detach older partitions; re-index on access |
| 3 | Search p95 > 800 ms after 1–2 | Move retrieval to OpenSearch (per-firm routing key) fed from the index stage; Postgres remains source of truth |

## 3. OCR: self-hosted vs vendor

| | Self-hosted Tesseract + OpenCV (chosen) | Managed OCR (e.g. Textract, Document AI, Azure DI) |
|-|----------------------------------------|---------------------------------------------------|
| Cost per 1,000 OCR pages | ≈ $0.02–0.05 of spot CPU (2.5 vCPU-s/page) | ≈ $1.50 (text) to $15+ (tables/forms) |
| Handwriting | Weak; flagged for review, optional vision fallback | Better |
| Tables | Our own reconstruction from word boxes | Native table output |
| Data residency | Never leaves our infra | Sent to vendor |
| Failure mode | We own capacity | Vendor quotas/outages → need the same breaker + fallback |

Recommendation: keep self-hosted as the default path and add a vendor as a **second route** for pages
where Tesseract mean confidence is low, behind the same budget/breaker as the vision LLM. That keeps
vendor spend proportional to difficult pages only (~5–10%).

## 4. Rough monthly cost

Prices are public list prices rounded (USD, Dec 2026 order of magnitude); they are for comparing options,
not quotes.

### Prototype (demo)

| Item | Service | Cost |
|------|---------|-----:|
| Container (Next + API + worker in one image) | Free container host tier | $0 |
| Postgres | Neon free (0.5 GB) | $0 |
| Object storage | Cloudflare R2 free (10 GB) | $0 |
| LLM / vision | Optional (free-tier OpenAI-compatible endpoint) or none | $0 |
| **Total** | | **$0** |

### Production at 5,000 accountants (filing-season month)

| Item | Sizing (from [02](02-scale-and-capacity.md)) | ≈ $/month |
|------|----------------------------------------------|----------:|
| API + web pods | 6–9 × 2 vCPU on-demand | 400 |
| OCR / extract workers | ~4 nodes baseline + autoscale to ~20 at peak, spot (≈ 10,000 vCPU-h) | 900 |
| Index workers | 2 × 4 vCPU | 150 |
| Postgres primary + 1 replica | 16 vCPU / 64 GB + 3 TB SSD, HA | 2,500 |
| Object storage | ~20 TB average in year 1 on R2 ($0.015/GB) | 300 |
| Vision LLM (Flash-class) | ~400 k regions/month × ~$0.0005 | 200 |
| Chat LLM composer (optional) | ~3 M questions/month × 70% cache-miss × ~3 k tokens | 1,000 |
| Observability, backups, egress | — | 400 |
| **Total** | | **≈ 5,850** (≈ $1.2 per accountant) |

### Cost levers

| Lever | Saving | Trade-off |
|-------|--------|-----------|
| Deterministic composer only | −$1,000 | Plainer answers |
| WebP page images at 150 dpi instead of PNG | −60% image storage | Slightly softer zoom |
| Move `layout` jsonb to object storage | −40% Postgres storage | One extra fetch on the inspection view |
| Spot instances for OCR | −60–70% OCR compute | Preemption ⇒ lease retry (already handled) |
| Query cache | Proportional to hit rate (~20–35% expected) | Bounded memory; versioned keys keep it correct |
| Managed OCR vendor for all pages | +$3,000–30,000 | Better handwriting/tables; only worth it per difficult page |
