-- Practice Desk initial schema.
-- Tenant = accounting firm. Every tenant-owned table carries firm_id and is protected by
-- row-level security keyed on the transaction-local setting app.firm_id. If the setting
-- is missing, the policies match nothing (fail closed).

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE OR REPLACE FUNCTION pd_current_firm() RETURNS uuid
LANGUAGE sql STABLE AS $$
  SELECT nullif(current_setting('app.firm_id', true), '')::uuid
$$;

-- ---------------------------------------------------------------- identity (global)
CREATE TABLE users (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email          citext NOT NULL UNIQUE,
    password_hash  text NOT NULL,
    full_name      text NOT NULL,
    is_active      boolean NOT NULL DEFAULT true,
    created_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE firms (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    slug        text NOT NULL UNIQUE,
    is_solo     boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- role: owner | admin | accountant | client
CREATE TABLE memberships (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id              uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    user_id              uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role                 text NOT NULL CHECK (role IN ('owner','admin','accountant','client')),
    client_workspace_id  uuid NULL,  -- set only for role='client'
    created_at           timestamptz NOT NULL DEFAULT now(),
    UNIQUE (firm_id, user_id)
);
CREATE INDEX memberships_user_idx ON memberships(user_id);

CREATE TABLE sessions (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    token_hash     text NOT NULL UNIQUE,         -- sha256 of the opaque cookie token
    user_id        uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    active_firm_id uuid NULL REFERENCES firms(id) ON DELETE SET NULL,
    csrf_token     text NOT NULL,
    user_agent     text NULL,
    ip             text NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    last_seen_at   timestamptz NOT NULL DEFAULT now(),
    expires_at     timestamptz NOT NULL,
    revoked_at     timestamptz NULL
);
CREATE INDEX sessions_user_idx ON sessions(user_id);

-- invitations are looked up by unguessable token before any firm context exists,
-- so they are not under RLS; every API read filters by firm_id explicitly.
CREATE TABLE invitations (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id       uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    email         citext NOT NULL,
    role          text NOT NULL CHECK (role IN ('admin','accountant','client')),
    workspace_id  uuid NULL,
    token_hash    text NOT NULL UNIQUE,
    created_by    uuid NOT NULL REFERENCES users(id),
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL,
    accepted_at   timestamptz NULL
);

-- simple fixed-window rate limiter (survives restarts, shared across instances)
CREATE TABLE rate_limits (
    bucket       text NOT NULL,
    window_start timestamptz NOT NULL,
    count        integer NOT NULL DEFAULT 0,
    PRIMARY KEY (bucket, window_start)
);

-- ---------------------------------------------------------------- tenant data
CREATE TABLE workspaces (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id     uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    name        text NOT NULL,
    slug        text NOT NULL,
    created_by  uuid NULL REFERENCES users(id),
    created_at  timestamptz NOT NULL DEFAULT now(),
    archived_at timestamptz NULL,
    UNIQUE (firm_id, slug),
    UNIQUE (firm_id, id)
);

ALTER TABLE memberships
  ADD CONSTRAINT memberships_client_ws_fk FOREIGN KEY (firm_id, client_workspace_id)
  REFERENCES workspaces(firm_id, id) ON DELETE SET NULL (client_workspace_id);

CREATE TABLE workspace_assignments (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id       uuid NOT NULL,
    workspace_id  uuid NOT NULL,
    user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    assigned_by   uuid NULL REFERENCES users(id),
    created_at    timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (firm_id, workspace_id) REFERENCES workspaces(firm_id, id) ON DELETE CASCADE,
    UNIQUE (workspace_id, user_id)
);

-- Monotonic counter bumped whenever the set of searchable chunks in a workspace changes.
-- It is part of every query-cache key, so an index change can never serve stale evidence.
CREATE TABLE workspace_index_state (
    workspace_id  uuid PRIMARY KEY,
    firm_id       uuid NOT NULL,
    version       bigint NOT NULL DEFAULT 0,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (firm_id, workspace_id) REFERENCES workspaces(firm_id, id) ON DELETE CASCADE
);

-- status: queued | processing | ready | failed
-- failed_stage: extraction | indexing (NULL unless status = failed)
CREATE TABLE documents (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id            uuid NOT NULL,
    workspace_id       uuid NOT NULL,
    filename           text NOT NULL,
    content_sha256     char(64) NOT NULL,
    mime_type          text NOT NULL,
    size_bytes         bigint NOT NULL,
    page_count         integer NULL,
    storage_key        text NOT NULL,
    status             text NOT NULL DEFAULT 'queued'
                         CHECK (status IN ('queued','processing','ready','failed')),
    stage              text NULL CHECK (stage IN ('extraction','indexing')),
    failed_stage       text NULL CHECK (failed_stage IN ('extraction','indexing')),
    error_code         text NULL,
    error_message      text NULL,
    doc_type           text NULL,
    active_generation  integer NULL,     -- index generation currently served to search
    uploaded_by        uuid NULL REFERENCES users(id),
    batch_id           uuid NULL,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    ready_at           timestamptz NULL,
    FOREIGN KEY (firm_id, workspace_id) REFERENCES workspaces(firm_id, id) ON DELETE CASCADE,
    UNIQUE (workspace_id, content_sha256),  -- same bytes in one workspace = one document
    UNIQUE (firm_id, id)
);
CREATE INDEX documents_ws_idx ON documents(workspace_id, created_at DESC);

-- stage: extract | index ; state: queued | running | succeeded | failed | dead
-- Not under RLS: the worker must claim across firms. Holds no document content.
-- The API always filters jobs by an authorised workspace_id.
CREATE TABLE jobs (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id         uuid NOT NULL,
    workspace_id    uuid NOT NULL,
    document_id     uuid NOT NULL,
    stage           text NOT NULL CHECK (stage IN ('extract','index')),
    state           text NOT NULL DEFAULT 'queued'
                      CHECK (state IN ('queued','running','succeeded','failed','dead')),
    attempts        integer NOT NULL DEFAULT 0,
    max_attempts    integer NOT NULL DEFAULT 3,
    run_after       timestamptz NOT NULL DEFAULT now(),
    locked_by       text NULL,
    locked_at       timestamptz NULL,
    heartbeat_at    timestamptz NULL,
    last_error      text NULL,
    error_kind      text NULL CHECK (error_kind IN ('transient','permanent')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz NULL,
    FOREIGN KEY (firm_id, document_id) REFERENCES documents(firm_id, id) ON DELETE CASCADE
);
-- at most one live job per (document, stage): retries reuse the row instead of duplicating
CREATE UNIQUE INDEX jobs_one_live_per_stage ON jobs(document_id, stage)
  WHERE state IN ('queued','running');
CREATE INDEX jobs_claim_idx ON jobs(state, run_after) WHERE state = 'queued';
CREATE INDEX jobs_firm_running_idx ON jobs(firm_id) WHERE state = 'running';

CREATE TABLE job_events (
    id           bigserial PRIMARY KEY,
    firm_id      uuid NOT NULL,
    workspace_id uuid NOT NULL,
    document_id  uuid NOT NULL,
    job_id       uuid NULL,
    stage        text NULL,
    event        text NOT NULL,          -- e.g. queued, started, retry_scheduled, succeeded, failed, dead
    message      text NULL,
    attempt      integer NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (firm_id, document_id) REFERENCES documents(firm_id, id) ON DELETE CASCADE
);
CREATE INDEX job_events_doc_idx ON job_events(document_id, id);

-- page-by-page transcription in reading order, with word/line/block geometry
CREATE TABLE document_pages (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id         uuid NOT NULL,
    workspace_id    uuid NOT NULL,
    document_id     uuid NOT NULL,
    page_no         integer NOT NULL CHECK (page_no >= 1),   -- 1-based
    width           real NOT NULL,          -- page coordinate space (PDF points / image px)
    height          real NOT NULL,
    rotation        integer NOT NULL DEFAULT 0,  -- clockwise degrees applied to normalise
    source          text NOT NULL CHECK (source IN ('text_layer','ocr','mixed','vision')),
    ocr_confidence  real NULL,
    transcription   text NOT NULL,
    layout          jsonb NOT NULL DEFAULT '{}'::jsonb,
    image_key       text NULL,              -- rendered page image in object storage
    created_at      timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (firm_id, document_id) REFERENCES documents(firm_id, id) ON DELETE CASCADE,
    UNIQUE (document_id, page_no)
);

-- structured output for the whole document (one row per document, replaced on retry)
CREATE TABLE extraction_results (
    document_id        uuid PRIMARY KEY,
    firm_id            uuid NOT NULL,
    workspace_id       uuid NOT NULL,
    doc_type           text NOT NULL,
    data               jsonb NOT NULL,
    warnings           jsonb NOT NULL DEFAULT '[]'::jsonb,
    schema_version     text NOT NULL,
    extractor_version  text NOT NULL,
    created_at         timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (firm_id, document_id) REFERENCES documents(firm_id, id) ON DELETE CASCADE
);

-- retrieval units: clause / paragraph / table row / field / handwriting
CREATE TABLE chunks (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id           uuid NOT NULL,
    workspace_id      uuid NOT NULL,
    document_id       uuid NOT NULL,
    index_generation  integer NOT NULL,
    chunk_index       integer NOT NULL,
    page_no           integer NOT NULL,
    kind              text NOT NULL,
    section_path      text NULL,
    text              text NOT NULL,
    context_text      text NULL,
    bbox              jsonb NULL,          -- [x0,y0,x1,y1] in page coordinate space
    anchors           jsonb NOT NULL DEFAULT '{}'::jsonb,
    tsv               tsvector GENERATED ALWAYS AS (
                         setweight(to_tsvector('english', coalesce(section_path,'')), 'B') ||
                         setweight(to_tsvector('english', text), 'A')
                      ) STORED,
    created_at        timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (firm_id, document_id) REFERENCES documents(firm_id, id) ON DELETE CASCADE,
    UNIQUE (document_id, index_generation, chunk_index)
);
CREATE INDEX chunks_ws_idx ON chunks(workspace_id, document_id, index_generation);
CREATE INDEX chunks_tsv_idx ON chunks USING gin(tsv);
CREATE INDEX chunks_trgm_idx ON chunks USING gin(text gin_trgm_ops);

-- party / role facts (seller, buyer, consignee, manufacturer, gst_registrant ...)
CREATE TABLE facts (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id           uuid NOT NULL,
    workspace_id      uuid NOT NULL,
    document_id       uuid NOT NULL,
    index_generation  integer NOT NULL,
    page_no           integer NOT NULL,
    role              text NOT NULL,
    name              text NULL,
    gstin             text NULL,
    attributes        jsonb NOT NULL DEFAULT '{}'::jsonb,
    bbox              jsonb NULL,
    anchor_text       text NULL,
    created_at        timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (firm_id, document_id) REFERENCES documents(firm_id, id) ON DELETE CASCADE
);
CREATE INDEX facts_ws_idx ON facts(workspace_id, role);

CREATE TABLE chat_sessions (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id       uuid NOT NULL,
    workspace_id  uuid NOT NULL,
    user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title         text NOT NULL DEFAULT 'New conversation',
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (firm_id, workspace_id) REFERENCES workspaces(firm_id, id) ON DELETE CASCADE,
    UNIQUE (firm_id, id)
);

CREATE TABLE chat_messages (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id       uuid NOT NULL,
    workspace_id  uuid NOT NULL,
    session_id    uuid NOT NULL,
    role          text NOT NULL CHECK (role IN ('user','assistant')),
    content       text NOT NULL,
    answer        jsonb NULL,       -- full structured answer (citations, conflicts, meta)
    created_at    timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (firm_id, session_id) REFERENCES chat_sessions(firm_id, id) ON DELETE CASCADE
);
CREATE INDEX chat_messages_session_idx ON chat_messages(session_id, created_at);

CREATE TABLE query_cache (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    firm_id         uuid NOT NULL,
    workspace_id    uuid NOT NULL,
    cache_key       char(64) NOT NULL,
    index_version   bigint NOT NULL,
    model_version   text NOT NULL,
    scope           text NOT NULL,
    normalized_query text NOT NULL,
    result          jsonb NOT NULL,
    hit_count       integer NOT NULL DEFAULT 0,
    created_at      timestamptz NOT NULL DEFAULT now(),
    last_hit_at     timestamptz NULL,
    expires_at      timestamptz NOT NULL,
    FOREIGN KEY (firm_id, workspace_id) REFERENCES workspaces(firm_id, id) ON DELETE CASCADE,
    UNIQUE (workspace_id, cache_key)
);

CREATE TABLE audit_log (
    id          bigserial PRIMARY KEY,
    firm_id     uuid NOT NULL,
    user_id     uuid NULL,
    action      text NOT NULL,
    target_type text NULL,
    target_id   text NULL,
    ip          text NULL,
    meta        jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX audit_firm_idx ON audit_log(firm_id, created_at DESC);

-- ---------------------------------------------------------------- row-level security
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY[
    'workspaces','workspace_assignments','workspace_index_state','documents','job_events',
    'document_pages','extraction_results','chunks','facts','chat_sessions','chat_messages',
    'query_cache','audit_log'
  ] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (firm_id = pd_current_firm()) WITH CHECK (firm_id = pd_current_firm())', t);
  END LOOP;
END $$;
