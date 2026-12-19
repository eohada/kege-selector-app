\set ON_ERROR_STOP on
\if :{?expected_dba}
\else
\echo 'Provide the verified Sandbox DBA with -v expected_dba=...'
DO $missing_role$ BEGIN RAISE EXCEPTION 'Expected DBA is required'; END $missing_role$;
\endif
\if :{?runtime_role}
\else
\echo 'Provide the verified isolated Sandbox runtime role with -v runtime_role=...'
DO $missing_role$ BEGIN RAISE EXCEPTION 'Runtime role is required'; END $missing_role$;
\endif

BEGIN;
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '30s';
SELECT set_config('oristera.expected_dba', :'expected_dba', true) AS expected_dba \gset
SELECT set_config('oristera.runtime_role', :'runtime_role', true) AS runtime_role \gset
DO $guard$
BEGIN
    IF current_database() <> 'boostudy_sandbox' OR pg_is_in_recovery()
       OR current_user <> session_user OR current_user <> current_setting('oristera.expected_dba')
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user AND rolsuper) THEN
        RAISE EXCEPTION 'Use the verified Sandbox DBA connection';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'oristera_sandbox_outbox_owner') THEN
        RAISE EXCEPTION 'The Sandbox outbox owner role already exists; inspect before proceeding';
    END IF;
END
$guard$;

CREATE ROLE oristera_sandbox_outbox_owner NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT CONNECT ON DATABASE boostudy_sandbox TO oristera_sandbox_outbox_owner;
GRANT USAGE, CREATE ON SCHEMA public TO oristera_sandbox_outbox_owner;
GRANT SELECT ON public.alembic_version TO oristera_sandbox_outbox_owner;
GRANT REFERENCES ON public."Users", public."UserNotifications" TO oristera_sandbox_outbox_owner;
SET LOCAL ROLE oristera_sandbox_outbox_owner;
\set expected_role oristera_sandbox_outbox_owner
\set oristera_transaction 1
\ir sandbox_telegram_outbox.sql
RESET ROLE;
\set expected_role :expected_dba
\ir sandbox_telegram_profile_compat.sql
\ir sandbox_telegram_preferences.sql
REVOKE REFERENCES ON public."Users", public."UserNotifications" FROM oristera_sandbox_outbox_owner;
REVOKE SELECT ON public.alembic_version FROM oristera_sandbox_outbox_owner;
REVOKE USAGE, CREATE ON SCHEMA public FROM oristera_sandbox_outbox_owner;
REVOKE CONNECT ON DATABASE boostudy_sandbox FROM oristera_sandbox_outbox_owner;
COMMIT;
\unset oristera_transaction
