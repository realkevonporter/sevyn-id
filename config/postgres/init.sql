-- SevynOS ID — shared Postgres init (runs once, on first boot only).
-- Creates one database per service on the single shared instance.
-- The Zitadel / MAS / Synapse services connect to their own database by name.
-- This file is a skeleton: usernames/passwords come from .env at compose time;
-- the databases themselves are fixed names the configs reference.

CREATE DATABASE zitadel;
CREATE DATABASE mas;
CREATE DATABASE synapse;
