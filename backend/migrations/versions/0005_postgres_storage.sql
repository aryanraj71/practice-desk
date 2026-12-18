-- Optional durable storage for a small prototype on an ephemeral container host.
CREATE TABLE storage_objects (
    firm_id uuid NOT NULL REFERENCES firms(id) ON DELETE CASCADE,
    object_key text NOT NULL,
    data bytea NOT NULL,
    content_type text NOT NULL,
    PRIMARY KEY (firm_id, object_key),
    CONSTRAINT storage_firm_prefix CHECK (object_key LIKE ('firms/' || firm_id::text || '/%'))
);

ALTER TABLE storage_objects ENABLE ROW LEVEL SECURITY;
ALTER TABLE storage_objects FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON storage_objects
    USING (firm_id = pd_current_firm())
    WITH CHECK (firm_id = pd_current_firm());
