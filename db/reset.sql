-- Rebuilds the sandbox data from scratch in one transaction: all of it or none of it.
-- DESTROYS everything in schema "ops". Run through scripts/seed_db.py only.
-- (This is sandbox setup, so it commits. Test runs of generated scripts never do.)
\set ON_ERROR_STOP on
SET client_min_messages = warning;

BEGIN;
DROP SCHEMA IF EXISTS ops CASCADE;
CREATE SCHEMA ops;
\ir schema.sql
\ir seed.sql
\ir roles.sql
COMMIT;

SELECT 'merchants' AS table_name, count(*) AS row_count FROM ops.merchants
UNION ALL SELECT 'transactions', count(*) FROM ops.transactions
UNION ALL SELECT 'chargebacks', count(*) FROM ops.chargebacks
UNION ALL SELECT 'disputes', count(*) FROM ops.disputes
UNION ALL SELECT 'reserves', count(*) FROM ops.reserves
UNION ALL SELECT 'ach_returns', count(*) FROM ops.ach_returns;
