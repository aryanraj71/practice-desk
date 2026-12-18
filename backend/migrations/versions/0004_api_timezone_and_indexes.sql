-- API module: serve every timestamp in UTC (ISO-8601 "+00:00") regardless of server locale,
-- and index the lookups the API performs on every request.
-- The application also sets UTC on every connection (app/db/session.py), so this
-- database-level default is a convenience for ad-hoc sessions. Managed providers often do
-- not let the (deliberately unprivileged) app role own the database; skip it then.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_database d
             WHERE d.datname = current_database() AND pg_has_role(current_user, d.datdba, 'MEMBER')) THEN
    EXECUTE format('ALTER DATABASE %I SET timezone TO %L', current_database(), 'UTC');
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS invitations_firm_pending_idx ON invitations(firm_id) WHERE accepted_at IS NULL;
CREATE INDEX IF NOT EXISTS workspace_assignments_user_idx ON workspace_assignments(user_id);
CREATE INDEX IF NOT EXISTS chat_sessions_owner_idx ON chat_sessions(workspace_id, user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS jobs_document_idx ON jobs(document_id, stage);
