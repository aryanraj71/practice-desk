-- Local docker-compose only. The application role is deliberately NOT a superuser,
-- because superusers bypass row-level security.
CREATE ROLE pd_app LOGIN PASSWORD 'pd_app_local_only' NOSUPERUSER NOBYPASSRLS;
GRANT ALL ON DATABASE practicedesk TO pd_app;
ALTER DATABASE practicedesk OWNER TO pd_app;
\c practicedesk
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
GRANT ALL ON SCHEMA public TO pd_app;
