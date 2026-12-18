# 07 — Upload-to-search sequence

End-to-end path for one new document, while other users keep querying. Transaction boundaries are
shown as notes; `tenant_tx(F)` means a transaction with `app.firm_id = F` (RLS active).

```mermaid
sequenceDiagram
    autonumber
    actor U as Accountant browser
    participant N as Next.js server
    participant A as FastAPI API
    participant S as Object storage
    participant DB as Postgres
    participant WX as Worker extract
    participant WI as Worker index

    U->>N: POST /api/workspaces/WS/documents multipart files, X-CSRF-Token
    N->>A: rewrite to backend, same cookie and headers
    A->>DB: session, CSRF, membership, workspace visible
    A->>A: per file: empty, size, magic bytes, sha256
    A->>DB: existing document with same sha256 in WS?
    alt already present
        A-->>U: item outcome duplicate, existing document_id, nothing written
    end
    A->>A: 50-PDF cap
    A->>S: put firms/F/ws/WS/docs/DOC/original
    Note over A,DB: tenant_tx(F) begins
    A->>DB: INSERT documents status=queued ON CONFLICT (workspace_id, content_sha256) DO NOTHING
    alt conflict: concurrent identical upload won the race
        A->>S: delete object written for the unused id
        A-->>U: item outcome duplicate, existing document_id, no job
    else inserted
        A->>DB: INSERT jobs stage=extract state=queued + job_events queued
        Note over A,DB: COMMIT: document and job exist together or not at all
        A-->>U: 202 batch_id, item accepted, document_id, status queued
    end

    loop every 1 s
        WX->>DB: claim: queued, run_after due, firm under running cap, FOR UPDATE SKIP LOCKED
    end
    DB-->>WX: job extract, attempts=1, lease + heartbeat
    WX->>DB: tenant_tx(F): documents status=processing stage=extraction, event started
    WX->>S: get original
    WX->>WX: deep checks, per-page route text layer or OCR, layout, tables, fields, handwriting, reconciliation
    WX->>S: put pages/0001.png ... deterministic keys
    Note over WX,DB: tenant_tx(F) begins
    WX->>DB: DELETE + INSERT document_pages, extraction_results for DOC
    WX->>DB: documents stage=indexing, doc_type, page_count
    WX->>DB: enqueue index job, job extract succeeded
    Note over WX,DB: COMMIT

    WI->>DB: claim index job, SKIP LOCKED, per-firm cap
    WI->>DB: tenant_tx(F): read extraction_results + document_pages
    WI->>DB: DELETE chunks, facts of non-active generations of DOC
    WI->>DB: INSERT chunks and facts with index_generation = G+1
    Note over WI,DB: tenant_tx(F) single flip transaction
    WI->>DB: documents active_generation=G+1, status=ready, ready_at
    WI->>DB: workspace_index_state.version = V+1
    WI->>DB: DELETE generation G rows, job index succeeded, event succeeded
    Note over WI,DB: COMMIT: search sees all of G+1 or none of it

    par meanwhile, another accountant of firm F
        U->>N: GET /api/workspaces/WS/documents every 3 s
        N->>A: proxy
        A->>DB: tenant_tx(F) list
        A-->>U: statuses queued, processing extraction, processing indexing, ready
    and a user of another firm keeps querying
        Note right of A: their chat reads only their firm's ready generations and is never blocked by F's jobs
    end

    U->>N: POST /api/workspaces/WS/chat/sessions/SID/messages question
    N->>A: proxy
    A->>DB: tenant_tx(F): authz, session SID in WS and owned by user
    A->>DB: SELECT workspace_index_state.version = V+1
    A->>A: key = sha256(F, WS, scope, doc, normalized q, V+1, r1, model)
    A->>DB: query_cache lookup by WS + key, not expired
    alt miss: first time at version V+1
        A->>DB: retrieve: ready docs, active generation only, FTS + trigram candidates
        A->>A: re-rank, facts, compose, validate citations
        A->>DB: store in query_cache, purge expired, LRU cap 500
        A->>DB: insert chat_messages user + assistant
        A-->>U: answer with citations, meta.cache = miss, index_version = V+1
    else hit: same question again at version V+1
        A->>DB: hit_count + 1, last_hit_at
        A->>DB: insert chat_messages user + assistant
        A-->>U: same answer, meta.cache = hit, same cache_key
    end

    U->>N: open citation /w/WS/documents/DOC?page=P&hl=x0,y0,x1,y1
    N->>A: GET pages/P/image, re-authorised
    A->>S: get pages/000P.png
    A-->>U: image/png, Cache-Control private, highlight drawn as % of page size
```

## Guarantees illustrated

| Guarantee | Where in the sequence |
|-----------|-----------------------|
| Upload acknowledged without waiting for processing | `202` right after the commit of document + job |
| Duplicate bytes create no new searchable records | `ON CONFLICT … DO NOTHING` branch: no job, no chunks |
| Other work is not blocked | Workers claim with `SKIP LOCKED` and a per-firm cap; chat reads committed ready generations |
| No partial index served | Single flip transaction; search filters `status='ready'` and `active_generation` |
| New document becomes searchable when ready | `index_version` V+1 changes the cache key, so the next query is a fresh retrieval that includes it |
| Repeated query reuse is visible | `meta.cache` = `miss` then `hit`, identical `cache_key` |
| Evidence links are authorised | Citation deep link re-runs the full access check on page image / file requests |
