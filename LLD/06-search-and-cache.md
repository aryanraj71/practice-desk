# 06 — Search, answers and the query cache

Code: `backend/app/search/{text,retrieval,entities,compose,cache,service}.py`.
Entry points: `search_passages(...)` (for `/search`) and `answer_question(...)` (for chat), both called
inside `tenant_tx(firm_id)`.

## 1. Chunking (written by the index stage)

Retrieval matches **lines and clauses**, not pages or whole documents.

| `kind` | Unit | `text` | `section_path` | `context_text` (≤ ~1,200 chars) |
|--------|------|--------|----------------|----------------------------------|
| `clause` | One numbered clause / sub-clause of an agreement | Clause text | `"13. Schedule C: temperature-controlled shipments"` | Enclosing section (heading + neighbouring clauses) |
| `paragraph` / `section` | Notice paragraph, prose block | Paragraph | Nearest heading | Neighbouring paragraphs |
| `table_row` | One row of a table | Header names folded in: `"SKU: NST-001 \| Description: … \| Qty: 12 \| Amount: 17,400.00"` | Table title / document section | Header + a few neighbouring rows |
| `field` | Key/value block (supplier block, buyer block, invoice header, totals) | Labelled lines | Block label | Whole block |
| `handwriting` | One legible handwriting region | Transcription | `"Handwritten note"` | Printed lines around it |

Each chunk has exactly one `page_no` and a `bbox` on that page, plus `anchors = {line_start, line_end,
block_ids}`. A long agreement therefore becomes hundreds of small, individually rankable units, so a
clause on page 14 can outrank a generic sentence on page 1 that shares most words.

## 2. Retrieval

```mermaid
flowchart LR
    Q["Question"] --> AN["Analyse: normalise, content terms,<br/>synonym concept groups,<br/>qualifiers, intent e.g. deadline"]
    AN --> DF["In-scope document frequency<br/>per term, IDF weights"]
    AN --> C1["Stage 1, SQL: candidates up to 250<br/>tsv matches OR-tsquery<br/>or trigram word similarity<br/>features ts_rank_cd, word_similarity"]
    DF --> RR
    C1 --> RR["Stage 2, Python re-ranker"]
    RR --> TOP["Ranked passages + best quote line"]
```

Scope filter applied to every SQL statement (bound parameters):

```sql
c.workspace_id = :ws AND d.workspace_id = :ws
AND d.status = 'ready' AND d.active_generation IS NOT NULL
AND c.index_generation = d.active_generation
AND (CAST(:doc AS uuid) IS NULL OR c.document_id = CAST(:doc AS uuid))   -- one document or all
```

### Ranking formula (per candidate)

```text
score = 0.50 · coverage          # IDF-weighted share of question concepts present (synonym groups count once)
      + 0.12 · lex / max_lex     # Postgres ts_rank_cd, normalised within the candidate set
      + 0.08 · min(trgm, 1)      # pg_trgm word_similarity (OCR-noise tolerant)
      + 0.08 · proximity         # matched concepts close together
      + 0.22 · heading_spec      # question qualifiers (e.g. "temperature-controlled") in the section heading
      + 0.12 if the intent needs a value and the chunk has one   (e.g. "within 7 days")
      + 0.05 if the chunk says it overrides and is heading-specific
      − 0.12 if the chunk is scope-limited to something else ("applies to standard shipments only")
      − 0.05 for table rows on deadline questions
```

Why the buried clause wins: the generic deadline on page 1 matches *claim* and *deadline* but not the
qualifier *temperature-controlled*; Schedule C's heading carries the qualifier (`heading_spec`), its
clause carries a value (`within N days`) and an override cue, while the general clause is scope-limited.

## 3. Entity questions use facts, not prose

"Who supplied…", "who manufactured…", "what GSTIN…" are answered from `facts` (role rows written at
indexing, each with page + bbox + `anchor_text`):

| Step | Rule |
|------|------|
| Split | Multi-part question → parts ("who supplied the steel", "who manufactured it", "GSTIN of the manufacturer"); pronouns inherit the previous topic |
| Role | Cue words map to `seller`, `manufacturer`, `buyer` (bill-to), `consignee`; GSTIN asked or not |
| Topic → documents | Documents whose line items / descriptions match the topic ("steel stock", "timber", "safety shoes"), ready + active generation only |
| Read | Facts for that role from those documents; each cited separately |
| Manufacturer GSTIN | Only from a `gst_registrant` fact (e.g. the scanned registration) whose legal/trade name fuzzy-matches the manufacturer's name, or a manufacturer fact that itself prints a GSTIN. **A seller/distributor GSTIN is never reused** |
| No evidence | Part goes to `unanswered`, answer says *Not found in the indexed documents* for that part |

So in Juniper "who supplied our steel" returns the seller on Juniper's steel invoice; in Meridian it
returns the distributor, plus the manufacturer named on the invoice and the manufacturer's GSTIN cited
from the **registration certificate** — two separate citations, because the documents differ per workspace.

## 4. Answering, no-answer threshold and conflicts

| Rule | Value / behaviour |
|------|-------------------|
| Candidate filter | `coverage > 0 or trgm ≥ 0.6` |
| **No-answer threshold** | Best coverage among top 25 `< 0.6` (`MIN_COVERAGE`) ⇒ part unanswered |
| Value questions (deadline, amount, date) | Need a candidate with an extracted value and coverage `≥ 0.45` (`RELATED_COVERAGE`) that does not say "not stated"; else unanswered |
| `status` | `answered` (all parts), `partial` (some), `not_found` (none); not-found text contains exactly **"Not found in the indexed documents"** |
| Primary passage | For value questions: highest *governing score* = `2·heading_spec + 0.6·override − 1.0·scope_limited − 0.3·generic + coverage` |
| **Conflicts** | Other related candidates with a *different* value are cited too; `conflicts[] = {summary, citation_ns}` explains which governs and why (specific schedule overrides general clause; scope-limited clause applies elsewhere) |
| "Does not state" | A document that explicitly says it does not set/change the value (e.g. the service notice deferring to the agreement) is cited as a note, not treated as a conflicting value |
| Context sent | Quote line + bounded section context per citation; never the whole agreement |
| Composer | Deterministic composer is the source of truth for status, citations, facts, conflicts. Optional LLM may only **rephrase** from the same numbered evidence (documents delimited as untrusted data); every `[n]` must exist or the LLM text is discarded; `LLMUnavailable` ⇒ deterministic text (`meta.model = "deterministic"`) |

## 5. Query cache (repeatable work on the search path)

**What is reused:** the complete `Answer` (retrieval + entity resolution + composition) for a repeated
question in the same scope.

### Key

```text
cache_key = sha256( firm_id | workspace_id | scope | document_id or "-" | normalized_query
                  | index_version | retrieval_version | model_version )
```

| Component | Ensures |
|-----------|---------|
| `firm_id`, `workspace_id` | Never shared across firms or client workspaces (also: table under RLS, lookups filter `workspace_id`) |
| `scope`, `document_id` | A single-document answer is never served for a workspace question, or for another document (a changed filter ⇒ new key) |
| `normalized_query` | Lower-cased, whitespace-collapsed, trailing `?.!` stripped — trivial rewording variants reuse |
| `index_version` | `workspace_index_state.version`, bumped **in the same transaction** that flips a document to ready (or deletes / re-indexes). New evidence ⇒ new key ⇒ miss. Stale evidence cannot be served after a document becomes searchable |
| `retrieval_version` | `PD_RETRIEVAL_VERSION` (`r1`); bump when ranking/chunking changes ⇒ global invalidation |
| `model_version` | `llm_model` or `deterministic`; model change ⇒ new key. An answer produced by the deterministic fallback while an LLM is configured is **not** stored under the LLM key |

### Limits and lifecycle

| Aspect | Rule |
|--------|------|
| Lifetime | `cache_ttl_seconds = 3600`; expired rows never served, purged on write |
| Size | `cache_max_entries_per_workspace = 500`; LRU by `coalesce(last_hit_at, created_at)` evicted on write |
| Failure isolation | Writes run in a savepoint; a cache error never fails the answer |
| Bypass | Questions that depend on chat history (pronouns/follow-ups like "and for timber?", ≤ 3-word fragments) ⇒ `meta.cache = "bypass"`, neither read nor written |
| Invalidation style | By construction (versioned keys), never by scanning; orphaned rows age out |

### Showing reuse vs fresh

Every `Answer.meta` carries `cache` (`hit` / `miss` / `bypass`), `cache_key`, `index_version`,
`retrieval_ms`, `total_ms`. The UI shows a "Reused answer" / "Fresh" badge with the index version.
Repeatable check: ask the same question twice ⇒ `miss` then `hit` with the same `cache_key`; upload a
new document and wait for ready ⇒ `index_version` + 1 ⇒ same question is a `miss` with a new key and
includes the new evidence when relevant.
