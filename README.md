# Practice Desk

**Document intelligence for accounting practices.** Firms sign up, create client workspaces,
assign accountants, upload invoices, notices and agreements (PDF / PNG / JPEG), inspect a
page-by-page, source-linked extraction, and ask plain-language questions that are answered
only from that client's Ready documents, with citations that open the exact page with the
evidence highlighted.

> **Live demo:** [Practice Desk](https://practice-desk-0ga4.onrender.com)  
> Reviewer credentials are provided through the private submission form. The free host may take
> about a minute to wake after inactivity.

| Demo user | Firm | Role | Can see |
|---|---|---|---|
| `owner@ledgerline.test` | Ledgerline Associates | owner | all 4 client workspaces, team, ops |
| `asha@ledgerline.test` | Ledgerline Associates | accountant | Juniper Transit, Meridian Venue Works |
| `ravi@ledgerline.test` | Ledgerline Associates | accountant | Cedar Fulfilment only (the *unassigned member* for Juniper) |
| `client@junipertransit.test` | Ledgerline Associates | client | Juniper Transit only (upload + chat) |
| `owner@northstar.test` | Northstar Tax Partners | owner | Harbor Foods (the *other firm*) |
| `priya@solo.test` | Priya Menon CA | solo owner | one-person practice |

---

## What it does (mapped to the brief)

| Brief requirement | Where / how |
|---|---|
| Firms are tenants; solo practices; owner/admin create clients and assign accountants; client users limited to their workspace; signup never joins another firm | `backend/app/security/deps.py`, `app/api/services/*`, Postgres **row-level security** on every tenant table (`migrations/versions/0001_initial.sql`), [LLD/03](LLD/03-access-control.md) |
| Server-side enforcement for files, status, extraction, chat, search, exports, citation links | Every workspace route resolves access first; invisible = **404**; RLS is a second, independent layer |
| PDF/PNG/JPEG, batches, 50 PDFs per workspace, documented limits, clear rejection | magic-byte sniffing, per-file outcomes (`accepted` / `duplicate` / `rejected` + code), [limits](#input-limits) |
| Page-by-page transcription in reading order, tables with header→cell mapping, handwriting, illegible regions flagged | `backend/app/extraction/*`, [LLD/05](LLD/05-extraction-and-citations.md) |
| Invoice fields, line items, **missing ≠ zero**, mismatches reported, not corrected | `extraction/invoice.py` → `reconciliation` + `total_mismatch` warnings |
| Every field/row/warning points to document id + 1-based page + bbox/anchor; JSON export | `Source` objects everywhere; `GET …/extraction`, `…/export.json`; inspector **Raw JSON** tab |
| Background processing, stable IDs, Queued/Processing/Ready/Failed with failing stage | Postgres job queue + worker (`app/pipeline`, `app/worker.py`), [LLD/04](LLD/04-jobs-retries-dedup.md) |
| Old docs stay searchable; no partial index; dedup by bytes; same filename ≠ same doc; safe retries; bounded retries; broken files don't block | index **generations** flipped atomically; `UNIQUE(workspace_id, sha256)`; stage-level idempotent retries; max 3 attempts → dead; permanent errors fail fast |
| Chat with ranked evidence from Ready docs only, one document or whole workspace, seller/buyer/manufacturer/GST registrant separated, honest "Not found" | `backend/app/search/*`, [LLD/06](LLD/06-search-and-cache.md) |
| Buried clause in a long agreement beats similar early clause; clause-level match + bounded context | clause chunks with `section_path`; specificity/override-aware re-ranker; conflicts shown, not hidden |
| Reuse on the search path with visible hit/miss, scoped key, limits and invalidation | `search/cache.py`; `meta.cache` shown under every answer; key includes workspace **index version** |
| HLD / LLD | [HLD/](HLD/README.md), [LLD/](LLD/README.md) |
| Repeatable evaluation | [eval/RESULTS.md](eval/RESULTS.md) (16 end-to-end checks), 101 automated backend tests |

## Architecture at a glance

```
Browser ──same-origin /api──▶ Next.js (App Router, standalone) ──rewrite──▶ FastAPI ──▶ PostgreSQL 16
                                                                             │            (RLS per firm, jobs,
                                                                             ▼             chunks+FTS, cache)
                                                                     object storage  ◀── worker(s): extract → index
```

- **Frontend** `frontend/`: Next.js 15 + TypeScript + Tailwind + Radix, TanStack Query. The
  browser only ever calls same-origin `/api/*`; no keys or third-party calls in the bundle.
- **API** `backend/app/api`: FastAPI, SQLAlchemy Core with bound parameters only, Argon2id,
  opaque httpOnly session cookies, CSRF header, DB-backed rate limits, audit log, security headers.
- **Worker** `backend/app/worker.py`: `FOR UPDATE SKIP LOCKED` queue with leases, heartbeats,
  exponential backoff, per-firm running cap (fairness), transient vs permanent failures.
- **Extraction** `backend/app/extraction`: PyMuPDF text layer → OpenCV + Tesseract OCR (with
  orientation correction) → optional vision model for low-confidence handwriting, never guessing.
- **Search** `backend/app/search`: Postgres full-text + trigram candidates, Python re-ranker,
  structured party facts for entity questions, deterministic grounded answers (optional LLM
  rewrite with citation validation), Postgres-backed answer cache.

Full design: [HLD/01-system-overview.md](HLD/01-system-overview.md). Contract shared by all
modules: [CONTRACT.md](CONTRACT.md).

## Run locally

### Option A: Docker Compose
Set `PD_DEMO_PASSWORD` in your shell or a git-ignored root `.env` before starting.
```bash
docker compose up --build
# open http://localhost:7860, sign in with a demo user (fixtures are pre-uploaded)
```

### Option B: from source (Python 3.12+, Node 22, PostgreSQL 16, Tesseract 5)
```bash
# database: a NON-superuser role (superusers bypass row-level security)
createuser pd_app --pwprompt          # use: pd_app
createdb -O pd_app pd_dev
psql -d pd_dev -c "create extension pg_trgm; create extension citext; create extension pgcrypto;"

cd backend
pip install -r requirements-dev.txt
cp .env.example .env                   # adjust PD_DATABASE_URL and set PD_DEMO_PASSWORD
python -m app.db.migrate
python -m app.seed --with-fixtures     # demo firms/users + uploads the demo fixtures
uvicorn app.main:app --port 8000 &     # API (docs at /api/docs in development)
python -m app.worker &                 # background processing

cd ../frontend
cp .env.example .env                   # BACKEND_URL=http://127.0.0.1:8000
npm ci && npm run dev                  # http://localhost:3000
```

To demo safe recovery, start the worker with `PD_FAULT_INJECTION=index:1` and upload a file
whose name contains `__transient__`: the first indexing attempt fails, the job is retried
with backoff, and the document becomes Ready with exactly one copy of its chunks.

## Tests and evaluation

The hosted deployment passed all 16 end-to-end checks in [eval/RESULTS.md](eval/RESULTS.md).
GitHub Actions also runs the backend and frontend suites. To run the backend suite locally,
install the Poppler utilities (`pdfinfo`, `pdftotext`) in addition to Tesseract.

```bash
cd backend && python -m pytest -q          # 101 tests: API/tenancy, extraction, pipeline, search
cd backend && ruff check app tests
cd frontend && npm run lint && npm run build
python eval/run_eval.py --base-url http://localhost:3000   # 16 end-to-end checks → eval/RESULTS.md
```

CI (`.github/workflows/ci.yml`) runs lint + the full backend suite against Postgres 16 and
builds the frontend. See [eval/README.md](eval/README.md) and
[IMPLEMENTATION_NOTES.md](IMPLEMENTATION_NOTES.md) for the evidence and design decisions.

## Input limits

| Limit | Default | Setting |
|---|---|---|
| File types | PDF, PNG, JPEG (by magic bytes, not extension) | — |
| Max file size | 25 MB | `PD_MAX_UPLOAD_BYTES` |
| Max pages per PDF | 60 | `PD_MAX_PDF_PAGES` |
| Max image size | 40 megapixels | `PD_MAX_IMAGE_PIXELS` |
| Files per upload batch | 20 | `PD_MAX_FILES_PER_BATCH` |
| PDFs per client workspace | 50 | `PD_MAX_PDFS_PER_WORKSPACE` |
| Processing attempts per stage | 3 (exponential backoff), then Failed | `PD_JOB_MAX_ATTEMPTS` |

Rejections are explicit: `unsupported_type`, `file_too_large`, `empty_file`,
`workspace_pdf_limit`, `batch_too_large` at upload; `corrupt_file`, `encrypted_pdf`,
`too_many_pages`, `image_too_large` during extraction (shown as *Failed · extraction*).

## Deploy

See [DEPLOY.md](DEPLOY.md): one Docker image (web + API + worker) on a free container host,
with managed Postgres. The prototype can store original files and page images in Postgres;
S3-compatible object storage is also supported.

## Tools, libraries and services used

- **Backend:** FastAPI, SQLAlchemy, psycopg 3, PyMuPDF, Tesseract 5 (pytesseract), OpenCV,
  Pillow, NumPy, rapidfuzz, argon2-cffi, boto3, httpx; pytest, ruff.
- **Frontend:** Next.js, React, TypeScript, Tailwind CSS, Radix UI primitives, TanStack Query,
  lucide-react, system UI font and self-hosted Geist Mono.
- **Infrastructure:** PostgreSQL 16 (row-level security, full-text search, pg_trgm); optional
  S3-compatible object storage; Docker.
- **Optional model provider:** any OpenAI-compatible chat/vision endpoint (for example Gemini's
  OpenAI-compatible API) via `PD_LLM_*`. It is **off by default**; every answer and extraction
  in the demo and the evaluation is produced by the deterministic pipeline. When enabled it is
  only used to (a) transcribe low-confidence handwriting crops (bounded calls per document) and
  (b) reword an already-grounded answer, whose citations are re-validated.
- **AI assistance:** this codebase was built with the help of AI coding assistants (Claude and Codex);
  every module is covered by tests and documented so it can be explained and modified.

## Repository layout

```
backend/   FastAPI app, worker, extraction, search, migrations, tests, demo fixtures
frontend/  Next.js web app
HLD/       high-level design (system, scale, reliability, security, cost)
LLD/       low-level design (API, data model, access, jobs, extraction, search, sequence)
eval/      end-to-end evaluation script and latest results
deploy/    container entrypoint, DB setup scripts
```

## Known limitations / next steps

- **Handwriting:** Tesseract reads printed text well, but handwriting less reliably. Every handwritten
  reading is flagged for review and illegible marks are never guessed. Enabling the vision
  model improves transcription. Black-ink handwriting is detected only through low OCR
  confidence (the detector is colour-based).
- **Retrieval is lexical + structural:** Postgres FTS, trigram and a re-ranker with an accounting
  synonym map. Paraphrases far from the document wording can miss; pgvector embeddings are the
  planned next step ([HLD/05](HLD/05-storage-indexing-cost.md)).
- **Entity questions** use extracted party facts. Questions about a field that has no fact
  (for example an invoice's purchase-order number) fall back to passage search.
- **Email delivery** for invitations is out of scope: the invite link is shown once to the admin.
