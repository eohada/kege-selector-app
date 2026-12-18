#!/usr/bin/env bash
set -euo pipefail
umask 077

[[ "$(id -u)" == 0 && "$(hostname -f)" == prod-01.boostudy.ru ]] &&
    hostname -I | grep -qw 194.190.70.135 || {
    echo 'Only the verified production host with root access is accepted.' >&2
    exit 1
}

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
sql_dir="$repo_dir/ops/sql"
files=(sandbox_telegram_bundle.sql sandbox_telegram_outbox.sql sandbox_telegram_profile_compat.sql sandbox_telegram_preferences.sql)
for file in "${files[@]}"; do
    [[ -f "$sql_dir/$file" && ! -L "$sql_dir/$file" ]] || exit 1
done

exec 9>>/run/lock/boostudy-release.lock
flock -n 9 || { echo 'A release operation holds the lock.' >&2; exit 1; }

sandbox_psql() {
    docker exec -i boostudy-db-1 sh -c 'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d boostudy_sandbox "$@"' sh "$@"
}
runtime_role=boostudy_sandbox_runtime
dba="$(sandbox_psql -At -c 'SELECT current_user')"
[[ "$dba" =~ ^[a-z_][a-z0-9_]*$ ]] || exit 1
sessions="$(sandbox_psql -At -c "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND usename='boostudy_sandbox_runtime'")"
other_sessions="$(sandbox_psql -At -c "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND usename NOT IN (current_user, 'boostudy_sandbox_runtime')")"
[[ "$sessions" =~ ^[1-9][0-9]*$ && "$other_sessions" == 0 ]] || {
    echo 'The expected isolated Sandbox runtime is not the only application role connected.' >&2
    exit 1
}

container_dir="$(docker exec boostudy-db-1 mktemp -d /tmp/oristera-sandbox-bundle.XXXXXXXX)"
[[ "$container_dir" =~ ^/tmp/oristera-sandbox-bundle\.[a-zA-Z0-9]+$ ]] || exit 1
cleanup() {
    docker exec boostudy-db-1 rm -rf -- "$container_dir" >/dev/null ||
        echo 'Temporary SQL directory could not be removed.' >&2
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
tar -C "$sql_dir" -cf - "${files[@]}" | docker exec -i boostudy-db-1 tar -xf - -C "$container_dir"
sandbox_psql -v "expected_dba=$dba" -v "runtime_role=$runtime_role" -f "$container_dir/sandbox_telegram_bundle.sql"
sandbox_psql -q <<'SQL'
SET default_transaction_read_only = on;
DO $verify$
BEGIN
    IF (SELECT count(*) = 1 AND min(version_num) = 'f7b8c9d0e1f2' FROM public.alembic_version) IS NOT TRUE
       OR NOT has_table_privilege('boostudy_sandbox_runtime', 'public."TelegramDeliveries"', 'INSERT')
       OR NOT has_table_privilege('boostudy_sandbox_runtime', 'public."UserNotificationPreferences"', 'INSERT')
       OR NOT has_sequence_privilege('boostudy_sandbox_runtime', 'public."TelegramDeliveries_delivery_id_seq"', 'USAGE') THEN
        RAISE EXCEPTION 'Sandbox verification failed';
    END IF;
END
$verify$;
SQL
echo 'Sandbox Telegram schema bundle applied and verified.'
