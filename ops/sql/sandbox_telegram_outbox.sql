\set ON_ERROR_STOP on
\if :{?expected_role}
\else
\echo 'Provide the verified Sandbox migration role with -v expected_role=...'
DO $missing_role$ BEGIN RAISE EXCEPTION 'Expected Sandbox migration role is required'; END $missing_role$;
\endif
\if :{?runtime_role}
\else
\echo 'Provide the verified Sandbox runtime role with -v runtime_role=...'
DO $missing_role$ BEGIN RAISE EXCEPTION 'Sandbox runtime role is required'; END $missing_role$;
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
    IF current_database() <> 'boostudy_sandbox' THEN
        RAISE EXCEPTION 'This migration only accepts boostudy_sandbox';
    END IF;
    IF current_user <> current_setting('oristera.expected_role') OR EXISTS (
        SELECT 1 FROM pg_roles WHERE rolname = current_user
          AND (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls)
    ) THEN
        RAISE EXCEPTION 'Use the verified, unprivileged Sandbox migration role';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles r
        WHERE r.rolname = current_setting('oristera.runtime_role') AND r.rolcanlogin
          AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls)
          AND has_database_privilege(r.oid, current_database(), 'CONNECT')
          AND NOT EXISTS (
              SELECT 1 FROM pg_database d WHERE d.datname IN ('boostudy_prod', 'boostudy_admin')
                AND has_database_privilege(r.oid, d.oid, 'CONNECT')
          )
    ) THEN
        RAISE EXCEPTION 'Runtime role is not isolated to Sandbox';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_database d WHERE d.datname IN ('boostudy_prod', 'boostudy_admin')
          AND has_database_privilege(current_user, d.oid, 'CONNECT')
    ) THEN
        RAISE EXCEPTION 'Migration role can connect to another environment';
    END IF;
    IF pg_is_in_recovery() THEN
        RAISE EXCEPTION 'The target must be a writable Sandbox database';
    END IF;
    IF to_regclass('public.alembic_version') IS NULL THEN
        RAISE EXCEPTION 'Sandbox migration history is missing';
    END IF;
    IF (SELECT count(*) = 1 AND min(version_num) = 'f7b8c9d0e1f2'
        FROM public.alembic_version) IS NOT TRUE THEN
        RAISE EXCEPTION 'Sandbox migration history differs from the reviewed revision';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND lower(c.relname) = 'telegramdeliveries'
    ) THEN
        RAISE EXCEPTION 'TelegramDeliveries already exists; inspect it before proceeding';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('public."Users"')
          AND attname = 'id' AND atttypid = 'integer'::regtype AND NOT attisdropped
    ) OR NOT EXISTS (
        SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass('public."UserNotifications"')
          AND attname = 'notification_id' AND atttypid = 'integer'::regtype AND NOT attisdropped
    ) THEN
        RAISE EXCEPTION 'Required Sandbox foreign key columns differ from the reviewed schema';
    END IF;
END
$guard$;

CREATE TABLE public."TelegramDeliveries" (
    delivery_id serial PRIMARY KEY,
    user_id integer NOT NULL REFERENCES public."Users"(id) ON DELETE CASCADE,
    notification_id integer REFERENCES public."UserNotifications"(notification_id) ON DELETE SET NULL,
    telegram_chat_id bigint,
    kind varchar(50) NOT NULL DEFAULT 'generic',
    payload json NOT NULL,
    priority varchar(20) NOT NULL DEFAULT 'normal',
    dedupe_key varchar(255) NOT NULL,
    status varchar(20) NOT NULL DEFAULT 'pending',
    attempt_count integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    processing_started_at timestamptz,
    last_attempt_at timestamptz,
    sent_at timestamptz,
    last_error text,
    CONSTRAINT uq_telegram_delivery_dedupe UNIQUE (dedupe_key)
);

CREATE INDEX "ix_TelegramDeliveries_user_id" ON public."TelegramDeliveries" (user_id);
CREATE INDEX "ix_TelegramDeliveries_notification_id" ON public."TelegramDeliveries" (notification_id);
CREATE INDEX "ix_TelegramDeliveries_telegram_chat_id" ON public."TelegramDeliveries" (telegram_chat_id);
CREATE INDEX "ix_TelegramDeliveries_kind" ON public."TelegramDeliveries" (kind);
CREATE INDEX "ix_TelegramDeliveries_priority" ON public."TelegramDeliveries" (priority);
CREATE INDEX "ix_TelegramDeliveries_status" ON public."TelegramDeliveries" (status);
CREATE INDEX "ix_TelegramDeliveries_next_attempt_at" ON public."TelegramDeliveries" (next_attempt_at);
CREATE INDEX "ix_TelegramDeliveries_created_at" ON public."TelegramDeliveries" (created_at);
CREATE INDEX "ix_TelegramDeliveries_processing_started_at" ON public."TelegramDeliveries" (processing_started_at);
CREATE INDEX ix_telegram_delivery_due ON public."TelegramDeliveries" (status, next_attempt_at);
CREATE INDEX ix_telegram_delivery_recovery ON public."TelegramDeliveries" (status, processing_started_at);

GRANT SELECT, INSERT, UPDATE, DELETE ON public."TelegramDeliveries" TO :"runtime_role";
GRANT USAGE, SELECT ON SEQUENCE public."TelegramDeliveries_delivery_id_seq" TO :"runtime_role";

\if :{?oristera_transaction}
\else
COMMIT;
\endif
