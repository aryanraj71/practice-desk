-- Search module: supporting indexes for retrieval and the query cache.
-- (Owned by app/search. Additive only.)

-- trigram matching on section headings (specificity / heading boosts)
CREATE INDEX IF NOT EXISTS chunks_section_trgm_idx
    ON chunks USING gin (coalesce(section_path, '') gin_trgm_ops);

-- fact lookups by document (entity answers read facts of the topic documents)
CREATE INDEX IF NOT EXISTS facts_doc_idx ON facts(document_id, index_generation);

-- cache housekeeping: LRU eviction per workspace and TTL sweeps
CREATE INDEX IF NOT EXISTS query_cache_lru_idx
    ON query_cache(workspace_id, coalesce(last_hit_at, created_at));
CREATE INDEX IF NOT EXISTS query_cache_expiry_idx ON query_cache(expires_at);
