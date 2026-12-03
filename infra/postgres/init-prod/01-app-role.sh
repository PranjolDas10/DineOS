#!/bin/sh
# Production version of ../init/*.sql: the app role gets APP_DB_PASSWORD instead of the public
# dev password. Runs once, on the first start of an empty data volume (Postgres entrypoint).
: "${APP_DB_PASSWORD:?set APP_DB_PASSWORD}"
psql -v ON_ERROR_STOP=1 -v pw="$APP_DB_PASSWORD" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
CREATE ROLE dineos_app LOGIN PASSWORD :'pw';
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO dineos_app;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
SQL
