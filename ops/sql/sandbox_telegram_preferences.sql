\set ON_ERROR_STOP on
\if :{?expected_role}
\else
\echo 'Provide the verified Sandbox DBA with -v expected_role=...'
DO $missing_role$ BEGIN RAISE EXCEPTION 'Expected role is required'; END $missing_role$;
\endif
\if :{?runtime_role}
\else
\echo 'Provide the verified isolated Sandbox runtime role with -v runtime_role=...'
DO $missing_role$ BEGIN RAISE EXCEPTION 'Runtime role is required'; END $missing_role$;
\endif

\if :{?oristera_transaction}
\else
BEGIN;
\endif
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;
SELECT set_config('oristera.expected_role', :'expected_role', true) AS expected_role \gset
SELECT set_config('oristera.runtime_role', :'runtime_role', true) AS runtime_role \gset

DO $guard$
BEGIN
    IF current_database() <> 'boostudy_sandbox' OR pg_is_in_recovery()
       OR current_user <> current_setting('oristera.expected_role')
       OR NOT has_schema_privilege(current_user, 'public', 'CREATE') THEN
        RAISE EXCEPTION 'Use the verified writable Sandbox DBA';
    END IF;
    IF (SELECT count(*) = 1 AND min(version_num) = 'f7b8c9d0e1f2'
        FROM public.alembic_version) IS NOT TRUE THEN
        RAISE EXCEPTION 'Sandbox migration history differs from the reviewed revision';
    END IF;
    IF to_regclass('public."UserNotificationPreferences"') IS NOT NULL THEN
        RAISE EXCEPTION 'Notification preferences already exist; inspect before proceeding';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles r WHERE r.rolname = current_setting('oristera.runtime_role') AND r.rolcanlogin
          AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls)
          AND has_database_privilege(r.oid, current_database(), 'CONNECT')
          AND NOT has_database_privilege(r.oid, 'boostudy_prod', 'CONNECT')
          AND NOT has_database_privilege(r.oid, 'boostudy_admin', 'CONNECT')
    ) THEN
        RAISE EXCEPTION 'Runtime role is not isolated to Sandbox';
    END IF;
END
$guard$;

CREATE TABLE public."UserNotificationPreferences" (
    pref_id serial PRIMARY KEY,
    user_id integer NOT NULL REFERENCES public."Users" (id) ON DELETE CASCADE,
    role varchar(32) NOT NULL,
    event_kind varchar(64) NOT NULL,
    is_enabled boolean NOT NULL DEFAULT true,
    created_at timestamp without time zone NOT NULL DEFAULT now(),
    updated_at timestamp without time zone NOT NULL DEFAULT now(),
    CONSTRAINT uq_user_role_event_pref UNIQUE (user_id, role, event_kind)
);
CREATE INDEX "ix_UserNotificationPreferences_user_id" ON public."UserNotificationPreferences" (user_id);
CREATE INDEX "ix_UserNotificationPreferences_role" ON public."UserNotificationPreferences" (role);
CREATE INDEX "ix_UserNotificationPreferences_event_kind" ON public."UserNotificationPreferences" (event_kind);
CREATE INDEX ix_user_role_event_pref ON public."UserNotificationPreferences" (user_id, role, event_kind);
GRANT SELECT, INSERT, UPDATE, DELETE ON public."UserNotificationPreferences" TO :"runtime_role";
GRANT USAGE, SELECT ON SEQUENCE public."UserNotificationPreferences_pref_id_seq" TO :"runtime_role";
\if :{?oristera_transaction}
\else
COMMIT;
\endif
