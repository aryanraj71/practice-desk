#!/usr/bin/env bash
# CI only: create the non-superuser application role (RLS does not apply to superusers)
# and the test database used by backend/tests (see tests/conftest.py).
set -euo pipefail
PSQL="psql -h localhost -U postgres -v ON_ERROR_STOP=1"
$PSQL -c "CREATE ROLE pd_app LOGIN PASSWORD 'pd_app' NOSUPERUSER NOBYPASSRLS CREATEDB;"
$PSQL -c "CREATE DATABASE pd_test OWNER pd_app;"
$PSQL -d pd_test -c "CREATE EXTENSION pg_trgm; CREATE EXTENSION citext; CREATE EXTENSION pgcrypto;"
echo "PD_DATABASE_URL=postgresql+psycopg://pd_app:pd_app@localhost:5432/pd_test" >> "$GITHUB_ENV"
