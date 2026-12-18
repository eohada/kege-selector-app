#!/usr/bin/env bash
set -euo pipefail
umask 077

[[ "$(id -u)" == 0 && "$(hostname -f)" == prod-01.boostudy.ru ]] &&
    hostname -I | grep -qw 194.190.70.135 || {
    echo 'Only the verified production host with root access is accepted.' >&2
    exit 1
}
repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
sql="$repo_dir/ops/sql/sandbox_periodic_contract.sql"
[[ -f "$sql" && ! -L "$sql" ]] || exit 1
exec 9>>/run/lock/boostudy-release.lock
flock -n 9 || { echo 'A release operation holds the lock.' >&2; exit 1; }

sandbox_psql() {
    docker exec -i boostudy-db-1 sh -c 'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d boostudy_sandbox "$@"' sh "$@"
}
runtime_role=boostudy_sandbox_runtime
dba="$(sandbox_psql -At -c 'SELECT current_user')"
[[ "$dba" =~ ^[a-z_][a-z0-9_]*$ ]] || exit 1
sessions="$(sandbox_psql -At -c "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND usename='$runtime_role'")"
other_sessions="$(sandbox_psql -At -c "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND usename NOT IN (current_user, '$runtime_role')")"
[[ "$sessions" =~ ^[1-9][0-9]*$ && "$other_sessions" == 0 ]] || {
    echo 'Unexpected Sandbox database sessions; no schema changes made.' >&2
    exit 1
}
container_sql="$(docker exec boostudy-db-1 mktemp /tmp/oristera-periodic.XXXXXXXX.sql)"
[[ "$container_sql" =~ ^/tmp/oristera-periodic\.[a-zA-Z0-9]+\.sql$ ]] || exit 1
cleanup() { docker exec boostudy-db-1 rm -f -- "$container_sql" >/dev/null || true; }
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
docker exec -i boostudy-db-1 sh -c 'cat > "$1"' sh "$container_sql" < "$sql"
sandbox_psql -v "expected_dba=$dba" -v "runtime_role=$runtime_role" -f "$container_sql"
[[ "$(sandbox_psql -At -c "SELECT version_num FROM public.alembic_version")" == f7b8c9d0e1f2 ]] || exit 1
echo 'Sandbox periodic task schema contract applied; Alembic revision unchanged.'
