#!/usr/bin/env bash
set -euo pipefail

for variable in ${!PG@}; do
    unset "$variable"
done

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
migration="$repo_dir/ops/sql/sandbox_telegram_outbox.sql"
work_dir="$(mktemp -d /tmp/oristera-sandbox-outbox.XXXXXXXX)"
install -m 0600 /dev/null "$work_dir/pgpass"
export PGPASSFILE="$work_dir/pgpass"
cleanup() {
    if [[ -f "$work_dir/data/postmaster.pid" ]]; then
        pg_ctl -D "$work_dir/data" -m fast -w stop >/dev/null || {
            echo "Could not stop the temporary PostgreSQL instance: $work_dir" >&2
            return
        }
    fi
    case "$work_dir" in
        /tmp/oristera-sandbox-outbox.*) rm -rf -- "$work_dir" ;;
        *) echo "Refusing to remove unexpected directory" >&2 ;;
    esac
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -m 0700 "$work_dir/socket"
initdb -D "$work_dir/data" -U test_admin --no-locale -E UTF8 -A trust >"$work_dir/init.log"
pg_ctl -D "$work_dir/data" -l "$work_dir/postgres.log" \
    -o "-c listen_addresses= -c unix_socket_directories=$work_dir/socket -c max_connections=12 -c shared_buffers=16MB" \
    -w start >/dev/null
export PGHOST="$work_dir/socket" PGUSER=test_admin PGDATABASE=postgres
psql -X -q -v ON_ERROR_STOP=1 -c 'CREATE ROLE sandbox_migrator LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'
psql -X -q -v ON_ERROR_STOP=1 -c 'CREATE ROLE sandbox_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'
psql -X -q -v ON_ERROR_STOP=1 -c 'CREATE DATABASE boostudy_sandbox OWNER sandbox_migrator'
psql -X -q -v ON_ERROR_STOP=1 -c 'CREATE DATABASE oristera_outbox_reference OWNER sandbox_migrator'
psql -X -q -v ON_ERROR_STOP=1 -c 'CREATE DATABASE boostudy_prod'
psql -X -q -v ON_ERROR_STOP=1 -c 'CREATE DATABASE boostudy_admin'
psql -X -q -v ON_ERROR_STOP=1 -c 'REVOKE CONNECT ON DATABASE boostudy_prod, boostudy_admin FROM PUBLIC'
export PGUSER=sandbox_migrator PGDATABASE=boostudy_sandbox
psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
CREATE TABLE public.alembic_version (version_num varchar(32) PRIMARY KEY);
INSERT INTO public.alembic_version VALUES ('f7b8c9d0e1f2');
CREATE TABLE public."Users" (id integer PRIMARY KEY);
CREATE TABLE public."UserNotifications" (notification_id integer PRIMARY KEY);
INSERT INTO public."Users" VALUES (1);
INSERT INTO public."UserNotifications" VALUES (1);
SQL
psql -X -q -v ON_ERROR_STOP=1 -d oristera_outbox_reference <<'SQL'
CREATE TABLE public."Users" (id integer PRIMARY KEY);
CREATE TABLE public."UserNotifications" (notification_id integer PRIMARY KEY);
SQL

expect_failure() {
    local reason="$1"
    shift
    if psql -X -q -v ON_ERROR_STOP=1 -v expected_role=sandbox_migrator -v runtime_role=sandbox_runtime "$@" -f "$migration" >"$work_dir/rejected.log" 2>&1; then
        echo "Migration unexpectedly accepted an invalid target" >&2
        exit 1
    fi
    if ! rg -Fq -- "$reason" "$work_dir/rejected.log"; then
        cat "$work_dir/rejected.log" >&2
        exit 1
    fi
}
expect_failure 'only accepts boostudy_sandbox' -d postgres
expect_failure 'unprivileged Sandbox migration role' -v expected_role=wrong_role
expect_failure 'unprivileged Sandbox migration role' -U test_admin -v expected_role=test_admin
expect_failure 'Runtime role is not isolated' -v runtime_role=test_admin
if psql -X -q -f "$migration" >"$work_dir/rejected.log" 2>&1; then
    echo "Migration unexpectedly accepted a missing role" >&2
    exit 1
fi
rg -Fq 'Provide the verified Sandbox migration role' "$work_dir/rejected.log"
if psql -X -q -v expected_role=sandbox_migrator -f "$migration" >"$work_dir/rejected.log" 2>&1; then
    echo "Migration unexpectedly accepted a missing runtime role" >&2
    exit 1
fi
rg -Fq 'Provide the verified Sandbox runtime role' "$work_dir/rejected.log"
psql -X -q -v ON_ERROR_STOP=1 -c "UPDATE public.alembic_version SET version_num = 'wrong_revision'"
expect_failure 'migration history differs'
psql -X -q -v ON_ERROR_STOP=1 -c "UPDATE public.alembic_version SET version_num = 'f7b8c9d0e1f2'"
psql -X -q -v ON_ERROR_STOP=1 -v expected_role=sandbox_migrator -v runtime_role=sandbox_runtime -f "$migration"
python3 "$repo_dir/scripts/ops/verify_sandbox_outbox_contract.py"
PGUSER=sandbox_runtime psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO public."TelegramDeliveries" (user_id, payload, dedupe_key)
VALUES (1, '{"text":"runtime"}', 'runtime-key');
UPDATE public."TelegramDeliveries" SET status = 'simulated' WHERE dedupe_key = 'runtime-key';
DELETE FROM public."TelegramDeliveries" WHERE dedupe_key = 'runtime-key' AND status = 'simulated';
SQL
psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO public."TelegramDeliveries" (user_id, notification_id, payload, dedupe_key)
VALUES (1, 1, '{"text":"synthetic"}', 'synthetic-key');
DO $check$
BEGIN
    IF (SELECT array_agg(column_name || ':' || udt_name ORDER BY ordinal_position)
        FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'TelegramDeliveries')
       IS DISTINCT FROM ARRAY[
           'delivery_id:int4', 'user_id:int4', 'notification_id:int4', 'telegram_chat_id:int8',
           'kind:varchar', 'payload:json', 'priority:varchar', 'dedupe_key:varchar', 'status:varchar',
           'attempt_count:int4', 'next_attempt_at:timestamptz', 'created_at:timestamptz',
           'processing_started_at:timestamptz', 'last_attempt_at:timestamptz',
           'sent_at:timestamptz', 'last_error:text'
       ] THEN
        RAISE EXCEPTION 'Outbox columns differ from the reviewed model';
    END IF;
    IF (SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' AND tablename = 'TelegramDeliveries') <> 13
       OR to_regclass('public.ix_telegram_delivery_due') IS NULL
       OR to_regclass('public.ix_telegram_delivery_recovery') IS NULL THEN
        RAISE EXCEPTION 'Outbox indexes differ from the reviewed contract';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.alembic_version WHERE version_num = 'f7b8c9d0e1f2') THEN
        RAISE EXCEPTION 'Alembic revision changed';
    END IF;
    BEGIN
        INSERT INTO public."TelegramDeliveries" (user_id, payload, dedupe_key)
        VALUES (1, '{}', 'synthetic-key');
        RAISE EXCEPTION 'Duplicate dedupe key accepted';
    EXCEPTION WHEN unique_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO public."TelegramDeliveries" (user_id, payload, dedupe_key)
        VALUES (999, '{}', 'missing-user');
        RAISE EXCEPTION 'Missing user accepted';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
    DELETE FROM public."UserNotifications" WHERE notification_id = 1;
    IF (SELECT notification_id IS NOT NULL FROM public."TelegramDeliveries" WHERE dedupe_key = 'synthetic-key') THEN
        RAISE EXCEPTION 'Notification reference was not cleared';
    END IF;
END
$check$;
SQL
expect_failure 'TelegramDeliveries already exists'
psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
DO $check$
BEGIN
    IF (SELECT count(*) FROM public."TelegramDeliveries" WHERE dedupe_key = 'synthetic-key') <> 1 THEN
        RAISE EXCEPTION 'Rejected rerun changed the outbox';
    END IF;
    DELETE FROM public."Users" WHERE id = 1;
    IF EXISTS (SELECT 1 FROM public."TelegramDeliveries") THEN
        RAISE EXCEPTION 'User deletion did not cascade';
    END IF;
END
$check$;
SQL
profile_migration="$repo_dir/ops/sql/sandbox_telegram_profile_compat.sql"
psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
CREATE TABLE public."Students" (student_id integer PRIMARY KEY);
CREATE TABLE public."UserProfiles" (profile_id integer PRIMARY KEY);
SQL
if psql -X -q -v expected_role=wrong_role -f "$profile_migration" >"$work_dir/profile-rejected.log" 2>&1; then
    echo 'Profile migration accepted an incorrect role' >&2
    exit 1
fi
rg -Fq 'Use the verified UserProfiles owner or DBA' "$work_dir/profile-rejected.log"
psql -X -q -v ON_ERROR_STOP=1 -v expected_role=sandbox_migrator -f "$profile_migration" >/dev/null
preferences_migration="$repo_dir/ops/sql/sandbox_telegram_preferences.sql"
if psql -X -q -v expected_role=sandbox_migrator -v runtime_role=test_admin -f "$preferences_migration" >"$work_dir/preferences-rejected.log" 2>&1; then
    echo 'Preferences migration accepted a privileged runtime role' >&2
    exit 1
fi
rg -Fq 'Runtime role is not isolated to Sandbox' "$work_dir/preferences-rejected.log"
psql -X -q -v ON_ERROR_STOP=1 -v expected_role=sandbox_migrator -v runtime_role=sandbox_runtime -f "$preferences_migration" >/dev/null
if psql -X -q -v expected_role=sandbox_migrator -v runtime_role=sandbox_runtime -f "$preferences_migration" >"$work_dir/preferences-rejected.log" 2>&1; then
    echo 'Preferences migration accepted an existing table' >&2
    exit 1
fi
rg -Fq 'Notification preferences already exist' "$work_dir/preferences-rejected.log"
psql -X -q -v ON_ERROR_STOP=1 -c 'INSERT INTO public."Users" VALUES (2)'
PGUSER=sandbox_runtime psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO public."UserNotificationPreferences" (user_id, role, event_kind) VALUES (2, 'student', 'news');
DELETE FROM public."UserNotificationPreferences" WHERE user_id = 2;
SQL
if psql -X -q -v expected_role=sandbox_migrator -f "$profile_migration" >"$work_dir/profile-rejected.log" 2>&1; then
    echo 'Profile migration accepted a repeated or partial target' >&2
    exit 1
fi
rg -Fq 'Profile columns already exist or are partially present' "$work_dir/profile-rejected.log"
psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
DO $check$
BEGIN
    IF (SELECT count(*) FROM information_schema.columns WHERE table_schema='public' AND table_name='UserProfiles'
        AND column_name IN ('profile_onboarding_completed_at', 'telegram_blocked_at', 'telegram_selected_child_id')) <> 3
       OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='fk_user_profiles_telegram_selected_child'
                      AND conrelid='public."UserProfiles"'::regclass AND confdeltype='n')
       OR NOT EXISTS (SELECT 1 FROM public.alembic_version WHERE version_num='f7b8c9d0e1f2') THEN
        RAISE EXCEPTION 'Profile compatibility migration did not match the reviewed contract';
    END IF;
    IF (SELECT array_agg(column_name || ':' || udt_name ORDER BY ordinal_position)
        FROM information_schema.columns WHERE table_schema='public' AND table_name='UserNotificationPreferences')
       IS DISTINCT FROM ARRAY['pref_id:int4', 'user_id:int4', 'role:varchar', 'event_kind:varchar',
           'is_enabled:bool', 'created_at:timestamp', 'updated_at:timestamp']
       OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='uq_user_role_event_pref'
                      AND conrelid='public."UserNotificationPreferences"'::regclass AND contype='u')
       OR NOT EXISTS (SELECT 1 FROM pg_constraint WHERE confrelid='public."Users"'::regclass
                      AND conrelid='public."UserNotificationPreferences"'::regclass AND confdeltype='c') THEN
        RAISE EXCEPTION 'Notification preferences differ from the reviewed contract';
    END IF;
END
$check$;
DROP TABLE public."UserProfiles", public."Students", public."UserNotificationPreferences";
DELETE FROM public."Users" WHERE id = 2;
SQL
python3 "$repo_dir/scripts/ops/test_telegram_task_outbox.py"
psql -X -q -v ON_ERROR_STOP=1 <<'SQL'
DROP TABLE public."TelegramDeliveries", public."UserNotificationPreferences", public."UserProfiles", public."Students";
CREATE TABLE public."Students" (student_id integer PRIMARY KEY);
CREATE TABLE public."UserProfiles" (profile_id integer PRIMARY KEY, telegram_blocked_at timestamp);
SQL
bundle="$repo_dir/ops/sql/sandbox_telegram_bundle.sql"
if PGUSER=test_admin psql -X -q -v expected_dba=test_admin -v runtime_role=sandbox_runtime -f "$bundle" >"$work_dir/bundle-rejected.log" 2>&1; then
    echo 'Bundle accepted a partially migrated profile' >&2
    exit 1
fi
rg -Fq 'Profile columns already exist or are partially present' "$work_dir/bundle-rejected.log"
if [[ "$(PGUSER=test_admin psql -X -At -c "SELECT to_regclass('public.\"TelegramDeliveries\"') IS NULL AND NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='oristera_sandbox_outbox_owner')")" != t ]]; then
    echo 'Failed bundle left an outbox or a role behind' >&2
    exit 1
fi
psql -X -q -v ON_ERROR_STOP=1 -c 'ALTER TABLE public."UserProfiles" DROP COLUMN telegram_blocked_at'
PGUSER=test_admin psql -X -q -v ON_ERROR_STOP=1 -v expected_dba=test_admin -v runtime_role=sandbox_runtime -f "$bundle" >/dev/null
if [[ "$(PGUSER=test_admin psql -X -At -c "SELECT NOT rolcanlogin AND NOT has_schema_privilege(oid, 'public', 'CREATE') FROM pg_roles WHERE rolname='oristera_sandbox_outbox_owner'")" != t ]]; then
    echo 'Bundle retained login or schema creation privileges' >&2
    exit 1
fi
echo 'Sandbox outbox migration: PASS (isolated PostgreSQL, synthetic data)'
