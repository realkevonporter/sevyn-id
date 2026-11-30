#!/bin/bash
# SevynOS ID — shared Postgres init (runs once, on first boot only).
# Creates one role + one database per service on the single shared instance.
# Passwords come from the container environment (set by docker-compose from
# .env). All generated passwords are alphanumeric-only, so no quoting hazards.
# Idempotent: safe to re-run against an existing cluster (DO blocks + \gexec).
set -e

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v zitadel_password="$POSTGRES_ZITADEL_PASSWORD" \
  -v mas_password="$POSTGRES_MAS_PASSWORD" \
  -v synapse_password="$POSTGRES_SYNAPSE_PASSWORD" <<'EOSQL'
-- Roles (one per service; each owns only its own database).
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'zitadel') THEN
    CREATE ROLE zitadel LOGIN PASSWORD :'zitadel_password';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mas') THEN
    CREATE ROLE mas LOGIN PASSWORD :'mas_password';
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'synapse') THEN
    CREATE ROLE synapse LOGIN PASSWORD :'synapse_password';
  END IF;
END
$$;

-- Databases, owned by their service role.
SELECT 'CREATE DATABASE zitadel OWNER zitadel'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'zitadel')\gexec
SELECT 'CREATE DATABASE mas OWNER mas'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'mas')\gexec
SELECT 'CREATE DATABASE synapse OWNER synapse'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'synapse')\gexec
EOSQL
