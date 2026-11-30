#!/bin/bash
# SevynOS ID — shared Postgres init (runs once, on first boot only).
# Creates one role + one database per service on the single shared instance.
# Passwords come from the container environment (set by docker-compose from
# .env). All generated passwords are alphanumeric-only, so no quoting hazards.
# Idempotent: safe to re-run against an existing cluster
# (format() + \gexec, each guarded by WHERE NOT EXISTS).
set -e

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v zitadel_password="$POSTGRES_ZITADEL_PASSWORD" \
  -v mas_password="$POSTGRES_MAS_PASSWORD" \
  -v synapse_password="$POSTGRES_SYNAPSE_PASSWORD" <<'EOSQL'
-- Roles (one per service; each owns only its own database).
-- NOTE: psql does NOT interpolate :'var' inside a DO $$ ... $$ block —
-- the server receives the literal :'var' and the CREATE ROLE fails, so a
-- first boot created no roles or databases. The :'var' references below
-- sit in plain SQL text (inside format()), where psql interpolates them,
-- and \gexec runs the generated statement.
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', 'zitadel', :'zitadel_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'zitadel')\gexec
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', 'mas', :'mas_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mas')\gexec
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', 'synapse', :'synapse_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'synapse')\gexec

-- Databases, owned by their service role.
SELECT 'CREATE DATABASE zitadel OWNER zitadel'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'zitadel')\gexec
SELECT 'CREATE DATABASE mas OWNER mas'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'mas')\gexec
SELECT 'CREATE DATABASE synapse OWNER synapse'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'synapse')\gexec
EOSQL
