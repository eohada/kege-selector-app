\set ON_ERROR_STOP on
\if :{?expected_role}
\else
\echo 'Provide the verified Sandbox table owner or DBA with -v expected_role=...'
DO $missing_role$ BEGIN RAISE EXCEPTION 'Expected role is required'; END $missing_role$;
\endif

\if :{?oristera_transaction}
\else
BEGIN;
\endif
SET LOCAL lock_timeout = '2s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;
SELECT set_config('oristera.expected_role', :'expected_role', true) AS expected_role \gset

DO $guard$
BEGIN
    IF current_database() <> 'boostudy_sandbox' OR pg_is_in_recovery() THEN
        RAISE EXCEPTION 'This migration only accepts a writable Sandbox';
    END IF;
    IF current_user <> current_setting('oristera.expected_role') OR NOT EXISTS (
        SELECT 1 FROM pg_class c JOIN pg_roles r ON r.rolname = current_user
        WHERE c.oid = to_regclass('public."UserProfiles"') AND (c.relowner = r.oid OR r.rolsuper)
    ) THEN
        RAISE EXCEPTION 'Use the verified UserProfiles owner or DBA';
    END IF;
    IF (SELECT count(*) = 1 AND min(version_num) = 'f7b8c9d0e1f2'
        FROM public.alembic_version) IS NOT TRUE THEN
        RAISE EXCEPTION 'Sandbox migration history differs from the reviewed revision';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('public."UserProfiles"')
          AND attname IN ('profile_onboarding_completed_at', 'telegram_blocked_at', 'telegram_selected_child_id')
          AND NOT attisdropped
    ) THEN
        RAISE EXCEPTION 'Profile columns already exist or are partially present; inspect before proceeding';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('public."Students"')
          AND attname = 'student_id' AND atttypid = 'integer'::regtype AND NOT attisdropped
    ) THEN
        RAISE EXCEPTION 'The reviewed Students foreign key target is missing';
    END IF;
END
$guard$;

ALTER TABLE public."UserProfiles"
    ADD COLUMN profile_onboarding_completed_at timestamp without time zone,
    ADD COLUMN telegram_blocked_at timestamp without time zone,
    ADD COLUMN telegram_selected_child_id integer,
    ADD CONSTRAINT fk_user_profiles_telegram_selected_child
        FOREIGN KEY (telegram_selected_child_id) REFERENCES public."Students" (student_id) ON DELETE SET NULL;
CREATE INDEX "ix_UserProfiles_profile_onboarding_completed_at" ON public."UserProfiles" (profile_onboarding_completed_at);
CREATE INDEX "ix_UserProfiles_telegram_blocked_at" ON public."UserProfiles" (telegram_blocked_at);
CREATE INDEX "ix_UserProfiles_telegram_selected_child_id" ON public."UserProfiles" (telegram_selected_child_id);
\if :{?oristera_transaction}
\else
COMMIT;
\endif
