#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# != 3 || ! "$2" =~ ^[0-9]+$ ]]; then
    echo 'Usage: rehearse_sandbox_outbox.sh <private restore socket> <port> <restore pgdata>' >&2
    exit 2
fi
socket="$1"
port="$2"
pgdata="$3"
restore_dir="$(dirname -- "$pgdata")"
if [[ "$restore_dir" != /dev/shm/boostudy-restore-drill.* ||
      "$socket" != "$restore_dir/socket" || "$pgdata" != "$restore_dir/pgdata" ||
      "$(realpath -e -- "$restore_dir")" != "$restore_dir" ||
      "$(stat -c %u "$restore_dir")" != "$(id -u)" ||
      "$(findmnt -n -o FSTYPE -T "$restore_dir")" != tmpfs ||
      ! -S "$socket/.s.PGSQL.$port" ]]; then
    echo 'Only the private tmpfs restore cluster is accepted.' >&2
    exit 2
fi
cgroup="/sys/fs/cgroup$(awk -F: '$1 == "0" {print $3; exit}' /proc/self/cgroup)"
if [[ ! -r "$cgroup/memory.swap.max" || "$(<"$cgroup/memory.swap.max")" != 0 ||
      ! -r "$cgroup/memory.max" || ! "$(<"$cgroup/memory.max")" =~ ^[0-9]+$ ]]; then
    echo 'The restore must run under a finite memory cap with swap disabled.' >&2
    exit 2
fi
psql_restore() {
    env -i PATH="$PATH" LC_ALL=C psql -X -v ON_ERROR_STOP=1 \
        -h "$socket" -p "$port" -U restorecheck -d boostudy_sandbox "$@"
}
if [[ "$(psql_restore -At -c 'SHOW data_directory')" != "$pgdata" ||
      -n "$(psql_restore -At -c 'SHOW listen_addresses')" ]]; then
    echo 'The connection is not the socket-only restore cluster.' >&2
    exit 2
fi

eligible="SELECT r.oid, r.rolname FROM pg_roles r
    WHERE r.rolcanlogin AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication OR r.rolbypassrls)
      AND has_database_privilege(r.oid, 'boostudy_sandbox', 'CONNECT')
      AND NOT has_database_privilege(r.oid, 'boostudy_prod', 'CONNECT')
      AND NOT has_database_privilege(r.oid, 'boostudy_admin', 'CONNECT')"
mapfile -t runtime_roles < <(psql_restore -At -c "SELECT rolname FROM ($eligible) r
    WHERE has_schema_privilege(oid, 'public', 'USAGE')
      AND has_table_privilege(oid, 'public.\"Users\"', 'SELECT')
      AND has_table_privilege(oid, 'public.\"UserProfiles\"', 'SELECT') ORDER BY rolname")
if [[ "${#runtime_roles[@]}" != 1 ]]; then
    printf 'Sandbox outbox rehearsal stopped: found %s eligible runtime roles; isolation or role selection needs review.\n' \
        "${#runtime_roles[@]}" >&2
    exit 1
fi
repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
snapshot_sql='SELECT (SELECT count(*) FROM public."Users"), (SELECT count(*) FROM public."UserNotifications"), (SELECT version_num FROM public.alembic_version)'
before="$(psql_restore -At -c "$snapshot_sql")"
psql_restore -q -v expected_dba=restorecheck -v runtime_role="${runtime_roles[0]}" \
    -f "$repo_dir/ops/sql/sandbox_telegram_bundle.sql" >/dev/null
psql_restore -q -v expected_dba=restorecheck -v runtime_role="${runtime_roles[0]}" \
    -f "$repo_dir/ops/sql/sandbox_periodic_contract.sql" >/dev/null
after="$(psql_restore -At -c "$snapshot_sql")"
if [[ "$before" != "$after" ]]; then
    echo 'Sandbox outbox rehearsal changed existing records or the Alembic revision.' >&2
    exit 1
fi
psql_restore -q -v runtime_role="${runtime_roles[0]}" >/dev/null <<'SQL'
SELECT set_config('oristera.runtime_role', :'runtime_role', false) \gset
DO $check$
BEGIN
    IF to_regclass('public."TelegramDeliveries"') IS NULL
       OR NOT has_table_privilege(current_setting('oristera.runtime_role'), 'public."TelegramDeliveries"', 'INSERT')
       OR NOT has_sequence_privilege(current_setting('oristera.runtime_role'), 'public."TelegramDeliveries_delivery_id_seq"', 'USAGE') THEN
        RAISE EXCEPTION 'Outbox table or runtime grants missing';
    END IF;
END
$check$;
SQL
echo 'Restored Sandbox schema rehearsal: PASS (additive contracts, unchanged counts and revision, runtime grants verified)'
uv run --offline --no-project --with-requirements "$repo_dir/scripts/ops/requirements-sandbox-outbox-test.txt" -- \
    python3 "$repo_dir/scripts/ops/rehearse_restored_telegram.py" "$socket" "$port" "$pgdata" "${runtime_roles[0]}"
