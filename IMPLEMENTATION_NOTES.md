# Implementation notes

A short account of the extraction, search and failure-handling decisions, and what a reviewer
can reproduce. Detailed designs live in [HLD/](HLD/README.md) and [LLD/](LLD/README.md).

## 1. Extraction: three routes, one output contract

Every page is routed on its own, so a mixed PDF (digital cover + photographed register) uses
different routes per page. The route taken is recorded in `pages[].source` and in the
inspector.

| Page kind | Detected by | Route | Why |
|---|---|---|---|
| **Clean text** | PyMuPDF text layer with enough words | words + bboxes from the PDF; columns rebuilt by x-gaps so side-by-side boxes (e.g. *Supplier* vs *Reference*) do not interleave | exact text and coordinates, no OCR error, ~50 ms/page |
| **Dense tables** | header row recognised by column labels, column x-ranges inferred from header words | each body row is assigned to columns by x-overlap; header names are kept per cell; repeated headers on continuation pages are detected and the table is stitched across pages | keeps header→cell→row→total relationships, survives page breaks (173-row GST register: all rows, footers cross-checked) |
| **Difficult images** (scans, photos, PNG/JPEG, image-only PDF pages) | little or no text layer | OpenCV (grayscale, denoise, deskew) → Tesseract orientation detection (fixes the 90° JPEG) → `image_to_data` words + confidences → the same layout/table logic as clean text | one structural pipeline for all three, only the word source differs |
| **Handwriting** | coloured-ink regions and low-confidence clusters | Tesseract reading kept with a discounted confidence and a `handwritten_note` review warning; optional vision model on the crop with a strict "transcribe or say ILLEGIBLE" prompt (bounded calls per document) | **never guess**: unreadable marks become `legible:false, text:null` + `illegible_region` with the bbox |

The external/expensive step (vision model) runs only when configured, only for flagged
regions, at most `PD_LLM_MAX_CALLS_PER_DOCUMENT` times, with a timeout. On failure the region
stays flagged for review and an info warning `vision_unavailable` records that the fallback
was used. OCR has a per-page timeout (transient error → retried by the queue).

**Invoices.** Label-based parsing (not tied to the demo layout): vendor/seller, number, date
(ISO), currency, bill-to, original-invoice reference for credit notes, line items
(description, qty, unit, unit price, tax rate, amount, SKU/HSN when present) across pages,
and totals. `Field.status` distinguishes `present` / `missing` / `illegible` / `ambiguous`;
a missing amount is `null`, never `0`. **Reconciliation reports and never corrects:** row sums
vs subtotal, subtotal + tax + charges vs printed total, and qty × rate vs amount. The demo
timber scan is reported as a 75.00 mismatch and the PNG scan as a 10.00 mismatch, with the
printed totals kept as printed. A page subtotal is flagged as *not the invoice total*.

**Parties** (`seller`, `buyer`, `consignee`, `manufacturer`, `gst_registrant`) are extracted
as separate facts with the GSTIN exactly as printed next to that party. A GSTIN is never copied
from one party to another; a registration certificate's trade name is kept as an alias, not a
second registrant.

**Traceability.** Every field, line item, table row, handwriting region and warning carries
`Source {document_id, page (1-based), bbox, anchor}`. The inspector overlays these boxes on
the rendered page; `GET …/export.json` returns the full `ExtractionExport` (schema in
[LLD/05](LLD/05-extraction-and-citations.md)).

## 2. Search: clause-level, structure-aware, honest

- **Chunks** are retrieval units that match how accountants ask: one clause per numbered
  sub-section (with `section_path` such as `13. Schedule C: temperature-controlled shipments >
  13.2 …`), one chunk per table row (header names folded in), key/value blocks, handwriting
  regions and an invoice summary. Each has bounded `context_text` (≤ ~1,200 chars), so the
  whole agreement is never sent as context.
- **Ranking:** Postgres `ts_rank_cd` over an OR-expanded query plus trigram similarity to get
  candidates, then a Python re-ranker: IDF-weighted concept coverage (synonym groups such as
  claim ↔ remedy request, deadline ↔ within …), phrase/proximity, a section-heading specificity
  boost for the question's qualifiers ("temperature-controlled"), a value-type match ("within
  N days"), "overrides" cues, and penalties for clauses that "apply to X only" or that mention
  the qualifier only as the thing they override.
- **Entity questions** ("who supplied / manufactured / what GSTIN") are answered from party
  facts after resolving which documents cover the item (steel, timber, safety shoes). A
  manufacturer's GSTIN is given only from that manufacturer's own registration (or a GSTIN
  printed against the manufacturer), so the distributor's GSTIN is never attributed to the
  manufacturer. Without such evidence the answer says *Not found in the indexed documents*.
- **No-answer:** if the best evidence does not cover enough of the question's weighted concepts
  (or a value question has no passage with a value of that type), the answer is
  `status: not_found` with that exact text. Multi-part questions can be `partial`.
- **Conflicts** are shown, not hidden: the Cedar answer cites Schedule C (14 days, p.13) as
  governing, the 30-day standard clause (p.1) and its "standard shipments only" restatement
  (p.11) as conflicting values with the reason, and the service notice's statement that it
  does not set a deadline.
- **Presentation instructions** inside a question ("Cite the supplier's bill and the
  manufacturer's registration separately") are recognised and not treated as sub-questions.
  Each source is always cited separately.

### Reuse on the search path (answer cache)
- **What is reused:** the fully assembled, cited answer for a repeated question.
- **Key:** sha256 of firm, workspace, scope (workspace or single document), document id,
  normalised question, **workspace index version**, `PD_RETRIEVAL_VERSION`, and model version.
- **Scope:** rows live in `query_cache` under row-level security (firm) and are keyed by
  workspace, so reuse can never cross a client or firm boundary.
- **Freshness:** whenever a document becomes Ready or is deleted, the worker bumps
  `workspace_index_state.version` in the same transaction that makes the new chunks visible.
  The next ask therefore uses a new key (a miss), so stale evidence is impossible. Changing the
  scope or the selected document changes the key. Changing the model or ranking code
  (`PD_RETRIEVAL_VERSION`) changes every key. Follow-up questions that depend on chat history
  bypass the cache.
- **Limits:** TTL `PD_CACHE_TTL_SECONDS` (1 h) and an LRU cap of
  `PD_CACHE_MAX_ENTRIES_PER_WORKSPACE` (500) per workspace.
- **Visible:** every answer shows `cache: hit | miss | bypass` plus the index version
  (evaluation check R5: miss → hit → miss after a new document becomes Ready).

## 3. Background processing and failure handling

- Upload validates cheaply (magic bytes, size, caps), stores the bytes, inserts the document and
  its `extract` job **in one transaction**, and returns `202` with stable ids. Nothing waits for OCR.
- Workers claim with `FOR UPDATE SKIP LOCKED`, ordered so firms with fewer running jobs go
  first, capped at `PD_PER_FIRM_MAX_RUNNING` per firm. One busy firm cannot take every worker.
- The document status is Queued → Processing (stage *extraction* → *indexing*) → Ready, or
  Failed with `failed_stage`, `error_code` and `error_message`. The events timeline shows
  every attempt.
- **Transient errors** (OCR timeout, injected fault) retry with exponential backoff and jitter
  up to 3 attempts, then the job is `dead` and the document `failed`. **Permanent errors**
  (corrupt or encrypted PDF, page or pixel limits) fail immediately with no retries, and never
  block other jobs.
- **Idempotency:** extraction replaces its rows for the document. Indexing writes a *new
  generation* of chunks, then flips `documents.active_generation` + `status=ready` + bumps the
  index version in one transaction, deleting older generations. A retry after a partial write
  therefore leaves exactly one copy, and search only ever reads the active generation of Ready
  documents. A half-built index is never served.
- **Retry button:** re-runs only the failed stage (an indexing failure reuses the stored extraction).
- **Dedup:** `UNIQUE (workspace_id, content_sha256)`. The same bytes give outcome `duplicate`
  with the existing id and no new job or chunks. The same filename with different bytes is a
  new document.
- **Restarts:** everything is in Postgres and object storage. A job whose worker died is
  re-queued when its lease expires (or marked dead if out of attempts).

## 4. Security decisions
- The browser talks only to same-origin `/api` (Next.js rewrite). No keys or third-party calls
  in the client; secrets exist only in the server environment.
- Authorisation is checked on every workspace route (invisible resources → 404). PostgreSQL
  row-level security (FORCE, fail-closed, app role must be NOBYPASSRLS, checked at start-up) is a
  second, independent layer.
- Argon2id passwords, opaque session tokens stored hashed, httpOnly + SameSite cookies, CSRF
  header on every mutation, DB-backed rate limits, audit log, strict security headers.
- SQL uses bound parameters only. Uploaded content is treated as data: files are never
  executed, filenames are never used as paths, and document text is never followed as
  instructions (the optional LLM sees it as delimited untrusted evidence and its citations are
  re-validated).

## 5. What works and how to reproduce

| Item | Status | Reproduce |
|---|---|---|
| Backend tests | 101 passing (API/tenancy 35, extraction + pipeline 35, search 31) | `cd backend && python -m pytest -q` |
| End-to-end evaluation | 16/16 passing on the hosted demo | `python eval/run_eval.py --base-url https://practice-desk-0ga4.onrender.com` → [eval/RESULTS.md](eval/RESULTS.md) |
| Frontend | lint + type-check + production build pass | `cd frontend && npm run lint && npm run build` |
| Deployment | Render free Docker service and Neon, with durable PostgreSQL object storage | [DEPLOY.md](DEPLOY.md) |

The Docker image builds and runs on Render. The deployed evaluation covers authenticated
extraction, retrieval, recovery, and both firm and client isolation against the public URL.
The optional LLM/vision path against a real provider remains unverified; tests cover the
stubbed client and fallback behavior. The free service may sleep when idle, and PostgreSQL
blob storage is intended only for a modest prototype. Production would use S3-compatible object storage.

## 6. Limitation to address next
**Semantic recall.** Retrieval is lexical + structural. It is robust on accounting vocabulary
(including the paraphrase "how many days do we have to claim for a late chilled shipment"),
but wording far from the document can miss. Next step: add pgvector embeddings as a third
candidate source, fused with the existing scores, with the embedding model version added to
the cache key ([HLD/05](HLD/05-storage-indexing-cost.md)). Second on the list: wiring the
low-confidence black-ink handwriting detector into review warnings.
