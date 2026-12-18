# Evaluation

`run_eval.py` exercises a running deployment through the public HTTP API, exactly like the
browser (cookie session + CSRF header), and writes [RESULTS.md](RESULTS.md) and
`results/latest.json` with **input, expected result, observed result, pass/fail and a note**
for every check.

```bash
pip install httpx
python eval/run_eval.py --base-url http://localhost:7860          # docker compose
python eval/run_eval.py --base-url https://<your-service>.onrender.com  # deployed demo
python eval/run_eval.py --only R1 R5                               # subset
```

The target must be seeded (`python -m app.seed`; the container does this on start). Set
`PD_DEMO_PASSWORD` in your environment or enter it at the evaluation script's prompt. The
script uploads what it needs and is safe to re-run: uploads are deduplicated by content hash,
and checks that need a *new* document append a unique trailer to the bytes. Check P4 needs
the server started with `PD_FAULT_INJECTION=index:1`.

| ID | Area | What it proves |
|---|---|---|
| X1 | extraction | selectable-text invoice: rows, subtotal, charges, total, reconciliation = match |
| X2 | extraction | scanned PNG: OCR rows; printed 3,250 kept; 10.00 mismatch reported; handwriting flagged |
| X3 | extraction | 2-page handwritten timber scan: 24 rows; tax/total discrepancy (75.00) reported |
| X4 | extraction | rotated JPEG normalised (90°); illegible struck-out mark flagged, not guessed |
| R1 | retrieval | 24-page agreement: Schedule C (p.13, 14 days) beats the similar p.1 clause; conflict shown |
| R2 | retrieval | honest "Not found in the indexed documents" |
| R3 | retrieval | seller vs manufacturer vs GST registrant; manufacturer GSTIN cited from the registration |
| R4 | retrieval | same question in two client workspaces, separate sessions → different, correctly scoped answers |
| R5 | retrieval | repeat-query reuse (miss → hit, identical citations) and invalidation when the index changes |
| P1 | recovery | duplicate bytes (even renamed) → no new document, no duplicate search hits |
| P2 | recovery | same filename, different bytes → different document |
| P3 | recovery | corrupt PDF fails at extraction (permanent, no retries) while a valid file in the same batch succeeds |
| P4 | recovery | injected transient indexing failure → retry with backoff → Ready with one copy of the chunks |
| P5 | recovery | querying Ready documents while a 7-page upload is still queued/processing; new doc becomes searchable |
| T1 | tenancy | client links → 404 for an unassigned member of the same firm and for another firm |
| T2 | tenancy | one firm answers instantly while another firm's 24-page upload is processing |

Automated tests (`cd backend && python -m pytest`) cover the same areas at unit/integration
level, including deduplication, every status transition, lease recovery, per-firm fairness,
output validation of the extraction contract, RLS, CSRF and rate limits.

**How outdated results are avoided (R5):** the cache key contains the workspace's
`index_version`, which the worker increments in the same transaction that makes a new document's
chunks searchable. A question asked after any document becomes Ready (or is deleted) can never
match an older entry.

