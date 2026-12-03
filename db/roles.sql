-- Restricted role the application uses for sandbox test runs. Safe to re-run.
-- Name and password come from the container environment, never from this file.
--
-- These grants limit WHAT the role can change. They cannot stop it committing an allowed
-- update: the sandbox runner has to control the transaction and always roll back.

\getenv sandbox_user SANDBOX_DB_USER
\getenv sandbox_password SANDBOX_DB_PASSWORD

-- Refuse empty values, and never demote the admin account by reusing its name
SELECT length(:'sandbox_user') > 0
   AND length(:'sandbox_password') > 0
   AND :'sandbox_user' <> current_user AS role_settings_ok \gset
\if :role_settings_ok
\else
    DO $$ BEGIN RAISE EXCEPTION
        'SANDBOX_DB_USER and SANDBOX_DB_PASSWORD must be set, and the user must differ from the admin';
    END $$;
\endif

SELECT format('CREATE ROLE %I LOGIN', :'sandbox_user')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'sandbox_user') \gexec

ALTER ROLE :"sandbox_user" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOREPLICATION NOBYPASSRLS PASSWORD :'sandbox_password';
ALTER ROLE :"sandbox_user" SET search_path = ops;
ALTER ROLE :"sandbox_user" SET statement_timeout = '5s';
ALTER ROLE :"sandbox_user" SET lock_timeout = '2s';
ALTER ROLE :"sandbox_user" SET idle_in_transaction_session_timeout = '30s';

-- By default every role may create temporary tables; this one needs no DDL at all
REVOKE CREATE, TEMPORARY ON DATABASE :"DBNAME" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"DBNAME" TO :"sandbox_user";

GRANT USAGE ON SCHEMA ops TO :"sandbox_user";
GRANT SELECT ON ops.merchants, ops.transactions, ops.chargebacks, ops.disputes,
    ops.reserves, ops.ach_returns TO :"sandbox_user";

-- Column-level write access, added one category at a time
-- Chargeback Status Update
GRANT UPDATE (status, status_reason, updated_at) ON ops.chargebacks TO :"sandbox_user";
