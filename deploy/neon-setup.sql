-- One-time database setup for a managed Postgres (Neon, Supabase, RDS ...).
-- Run in the provider's SQL editor as the default/owner role.
--
-- The application must connect as a role that CANNOT bypass row-level security:
-- managed "owner" roles frequently carry BYPASSRLS, which would silently disable the
-- tenant-isolation policies. The app checks this on start and refuses to run otherwise.

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- choose a long random password and keep it only in the host's secret settings
CREATE ROLE pd_app LOGIN PASSWORD 'REPLACE_WITH_A_LONG_RANDOM_PASSWORD' NOSUPERUSER NOBYPASSRLS;
GRANT CREATE, USAGE ON SCHEMA public TO pd_app;
GRANT CONNECT ON DATABASE neondb TO pd_app;   -- replace neondb with your database name
