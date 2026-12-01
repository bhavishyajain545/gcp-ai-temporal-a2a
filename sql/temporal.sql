-- Role temporal owns temporal + temporal_visibility (the Temporal chart migrates the schemas);
-- role refunds owns database refunds (the worker creates its tables on start). Idempotent.
-- psql -v tpw=... -v rpw=...   (as the postgres superuser)
SELECT 'CREATE ROLE temporal LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'temporal') \gexec
ALTER ROLE temporal PASSWORD :'tpw';
SELECT 'CREATE DATABASE temporal OWNER temporal' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'temporal') \gexec
SELECT 'CREATE DATABASE temporal_visibility OWNER temporal' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'temporal_visibility') \gexec
SELECT 'CREATE ROLE refunds LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'refunds') \gexec
ALTER ROLE refunds PASSWORD :'rpw';
SELECT 'CREATE DATABASE refunds OWNER refunds' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'refunds') \gexec
