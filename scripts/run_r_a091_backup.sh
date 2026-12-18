#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

BACKUP_DIR="/var/backups/boostudy/r-a09.1"
GPG_HOME="/etc/boostudy-backups/gnupg"
RECIPIENT_FILE="/etc/boostudy-backups/recipient-fingerprint"
DB_CONTAINER="boostudy-db-1"
REDIS_CONTAINER="boostudy-redis-1"

die() {
    printf 'ENCRYPTED BACKUP FAILED: %s\n' "$*" >&2
    exit 1
}

prune_local_backups() {
    local manifest id suffix file complete verified_newest=0
    local -a manifests=() complete_sets=() suffixes=(postgres.sql.gz.gpg redis.rdb.gpg
        persistent-files.tar.gz.gpg private-config.tar.gz.gpg release.txt SHA256SUMS INTEGRITY-CHECKED.txt)
    mapfile -t manifests < <(find "$BACKUP_DIR" -maxdepth 1 -type f -name 'r-a09.1-*-SHA256SUMS' -printf '%f\n' | sort -r)
    for manifest in "${manifests[@]}"; do
        id="${manifest%-SHA256SUMS}"
        [[ "$id" =~ ^r-a09\.1-[0-9]{8}T[0-9]{6}Z$ ]] || continue
        complete=1
        for suffix in "${suffixes[@]}"; do
            file="$BACKUP_DIR/$id-$suffix"
            [[ -f "$file" && ! -L "$file" ]] || complete=0
        done
        (( complete == 1 )) && complete_sets+=("$id")
    done
    (( ${#complete_sets[@]} > 2 )) || return 0
    for id in "${complete_sets[@]:2}"; do
        [[ "$id" != r-a09.1-20261213T022457Z ]] || continue
        manifest="$BACKUP_DIR/$id-SHA256SUMS"
        [[ -n "$(find "$manifest" -mtime +14 -print -quit)" ]] || continue
        if (( verified_newest == 0 )); then
            for file in "${complete_sets[@]:0:2}"; do
                (cd "$BACKUP_DIR" && sha256sum --check --status "$file-SHA256SUMS") || {
                    echo 'Local retention skipped because a recent backup failed verification.' >&2
                    return 0
                }
            done
            verified_newest=1
        fi
        (cd "$BACKUP_DIR" && sha256sum --check --status "$id-SHA256SUMS") || {
            echo 'Local retention skipped an unverified backup.' >&2
            continue
        }
        for suffix in "${suffixes[@]}"; do rm -f -- "$BACKUP_DIR/$id-$suffix"; done
    done
}

[[ "$(id -u)" == 0 ]] || die "run as root"
if [[ "${1:-}" != --release-lock-held ]]; then
    exec flock --exclusive --nonblock --close /run/lock/boostudy-release.lock "$0" --release-lock-held
fi
[[ -d "$GPG_HOME" ]] || die "backup recipient keyring is missing"
[[ -f "$RECIPIENT_FILE" ]] || die "backup recipient fingerprint is missing"
docker inspect --format '{{.State.Running}}' "$DB_CONTAINER" | grep -qx true || die "PostgreSQL is not running"
docker inspect --format '{{.State.Running}}' "$REDIS_CONTAINER" | grep -qx true || die "Redis is not running"

pg_dumpall_version="$(docker exec "$DB_CONTAINER" pg_dumpall --version 2>/dev/null || true)"
pg_dumpall_version="${pg_dumpall_version#pg_dumpall (PostgreSQL) }"
[[ "$pg_dumpall_version" =~ ^[0-9]+([.][0-9]+){1,2}$ ]] || die "could not identify the PostgreSQL dump tool version"

checkout_commit="$(git -C /opt/boostudy rev-parse HEAD 2>/dev/null || true)"
[[ "$checkout_commit" =~ ^[0-9a-f]{40}$ ]] || checkout_commit="unknown"

upstream_file="/etc/nginx/snippets/boostudy-active-upstream.conf"
active_web_port="$(sed -nE 's#^[[:space:]]*proxy_pass http://127\.0\.0\.1:([0-9]+);[[:space:]]*$#\1#p' "$upstream_file" 2>/dev/null | head -n 1)"
case "$active_web_port" in
    8001) active_web_slot=blue; active_web_container=boostudy_web_blue ;;
    8002) active_web_slot=green; active_web_container=boostudy_web_green ;;
    *) active_web_slot=unknown; active_web_container=unknown ;;
esac

runtime_identity() {
    local identity revision image_id
    identity="$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}|{{.Image}}' "$1" 2>/dev/null || true)"
    IFS='|' read -r revision image_id <<< "$identity"
    [[ "$revision" =~ ^[0-9a-f]{40}$ ]] || revision=unknown
    [[ "$image_id" =~ ^sha256:[0-9a-f]{64}$ ]] || image_id=unknown
    printf '%s %s\n' "$revision" "$image_id"
}

read -r active_web_revision active_web_image_id < <(runtime_identity "$active_web_container")
read -r celery_worker_revision celery_worker_image_id < <(runtime_identity boostudy-a01-worker-celery-worker-1)
read -r celery_beat_revision celery_beat_image_id < <(runtime_identity boostudy-celery-beat-1)
read -r telegram_poller_revision telegram_poller_image_id < <(runtime_identity boostudy-telegram-poller-1)
# Keep the legacy key but define it as the revision serving production traffic.
release_commit="$active_web_revision"

recipient="$(tr -d '[:space:]' < "$RECIPIENT_FILE")"
[[ "$recipient" =~ ^[A-F0-9]{40}$ ]] || die "backup recipient fingerprint is unavailable"
gpg --batch --homedir "$GPG_HOME" --list-keys "$recipient" >/dev/null 2>&1 || die "backup recipient public key is missing"

install -d -o root -g root -m 700 "$BACKUP_DIR"
timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
stem="r-a09.1-$timestamp"
postgres_file="$BACKUP_DIR/$stem-postgres.sql.gz.gpg"
redis_file="$BACKUP_DIR/$stem-redis.rdb.gpg"
files_file="$BACKUP_DIR/$stem-persistent-files.tar.gz.gpg"
config_file="$BACKUP_DIR/$stem-private-config.tar.gz.gpg"
release_file="$BACKUP_DIR/$stem-release.txt"
manifest_file="$BACKUP_DIR/$stem-SHA256SUMS"
integrity_file="$BACKUP_DIR/$stem-INTEGRITY-CHECKED.txt"
backup_complete=0
snapshot_dir="$(mktemp -d "$BACKUP_DIR/.snapshot.XXXXXXXX")"

cleanup_incomplete() {
    unset sandbox_redis_password || true
    case "$snapshot_dir" in
        "$BACKUP_DIR"/.snapshot.*) rm -rf -- "$snapshot_dir" ;;
        *) die "unexpected snapshot directory" ;;
    esac
    if [[ "$backup_complete" != 1 ]]; then
        find "$BACKUP_DIR" -maxdepth 1 -type f -name "$stem-*" -delete
    fi
}
trap cleanup_incomplete EXIT

docker exec "$DB_CONTAINER" sh -c 'pg_dumpall --clean --if-exists -U "$POSTGRES_USER"' 2>/dev/null |
    gzip -1 |
    gpg --batch --no-tty --homedir "$GPG_HOME" --trust-model always --recipient "$recipient" --output "$postgres_file" --encrypt 2>/dev/null

docker exec "$REDIS_CONTAINER" redis-cli --rdb - 2>/dev/null |
    gpg --batch --no-tty --homedir "$GPG_HOME" --trust-model always --recipient "$recipient" --output "$redis_file" --encrypt 2>/dev/null

tar --numeric-owner --acls --xattrs -C /opt/boostudy -cf - uploads data sandbox-uploads sandbox-static-uploads |
    gzip -1 |
    gpg --batch --no-tty --homedir "$GPG_HOME" --trust-model always --recipient "$recipient" --output "$files_file" --encrypt 2>/dev/null

snapshot_files=()
deployment_state=(opt/boostudy/.deploy/active_color opt/boostudy/.deploy/lifecycle
    opt/boostudy/.deploy/manifests opt/boostudy/.deploy/qualified)
for state_file in opt/boostudy/.deploy/background-image-override.yml \
    opt/boostudy/.deploy/last_background_transition; do
    [[ ! -e "/$state_file" ]] || deployment_state+=("$state_file")
done
docker inspect --format '{{.State.Running}}' boostudy-redis-admin-1 | grep -qx true || die "Admin Redis is not running"
admin_redis_password="$(< /etc/boostudy-redis/admin-password)"
[[ "$admin_redis_password" =~ ^[A-Za-z0-9_-]{64}$ ]] || die "Admin Redis credential is invalid"
printf '%s\n' "$admin_redis_password" |
    docker exec -i boostudy-redis-admin-1 sh -c 'IFS= read -r password; export REDISCLI_AUTH="$password"; exec redis-cli --user admin --rdb -' 2>/dev/null |
    gpg --batch --no-tty --homedir "$GPG_HOME" --trust-model always --recipient "$recipient" \
        --output "$snapshot_dir/redis-admin.rdb.gpg" --encrypt 2>/dev/null
unset admin_redis_password
[[ -s "$snapshot_dir/redis-admin.rdb.gpg" ]] || die "Admin Redis snapshot is empty"
snapshot_files+=(redis-admin.rdb.gpg)
if [[ -f /etc/boostudy-redis/oristera-sandbox-redis.conf ]]; then
    docker inspect --format '{{.State.Running}}' oristera-sandbox-redis | grep -qx true || die "Sandbox Redis is not running"
    sandbox_redis_password="$(awk '$1 == "requirepass" {print $2}' /etc/boostudy-redis/oristera-sandbox-redis.conf)"
    [[ "$sandbox_redis_password" =~ ^[0-9a-f]{64}$ ]] || die "Sandbox Redis credential is invalid"
    printf '%s\n' "$sandbox_redis_password" |
        docker exec -i oristera-sandbox-redis sh -c 'IFS= read -r password; export REDISCLI_AUTH="$password"; exec redis-cli --rdb -' 2>/dev/null |
        gpg --batch --no-tty --homedir "$GPG_HOME" --trust-model always --recipient "$recipient" \
            --output "$snapshot_dir/redis-sandbox.rdb.gpg" --encrypt 2>/dev/null
    unset sandbox_redis_password
    [[ -s "$snapshot_dir/redis-sandbox.rdb.gpg" ]] || die "Sandbox Redis snapshot is empty"
    snapshot_files+=(redis-sandbox.rdb.gpg)
fi

tar --numeric-owner --acls --xattrs \
    --exclude='.env.trainer' \
    --exclude='*/.env.trainer' \
    --exclude='*/sandbox-rotation-*' \
    -C / -cf - \
    opt/boostudy/.env \
    opt/boostudy/.env.postgres \
    opt/boostudy/.env.admin \
    opt/boostudy/.env.beat \
    opt/boostudy/.env.sandbox \
    opt/boostudy/.env.telegram \
    opt/boostudy/.env.web_runtime \
    opt/boostudy/.env.worker \
    opt/boostudy/.env.web_legacy \
    opt/boostudy/livekit.prod.yaml \
    opt/boostudy-infra \
    opt/boostudy-release/docker-compose.bluegreen.yml \
    opt/docker-compose.r-a091-runtime.override.yml \
    opt/oristera-backups/requirements-drive-uploader.txt \
    opt/oristera-backups/upload_encrypted_backups_to_drive.py \
    opt/boostudy/.deploy/sandbox-baseline \
    "${deployment_state[@]}" \
    etc/oristera-backups/google-drive-oauth.json \
    etc/boostudy-backups/recipient.asc \
    etc/boostudy-backups/recipient-fingerprint \
    etc/boostudy-redis \
    etc/nginx/sites-available/boostudy-production.conf \
    etc/nginx/sites-available/boostudy-alias.conf \
    etc/nginx/sites-available/livekit-production.conf \
    etc/nginx/sites-enabled/boostudy-production.conf \
    etc/nginx/sites-enabled/boostudy-alias.conf \
    etc/nginx/sites-enabled/livekit-production.conf \
    etc/nginx/conf.d/boostudy-server-names.conf \
    etc/nginx/snippets/boostudy-r-a01-python-containment.conf \
    etc/nginx/snippets/boostudy-active-upstream.conf \
    etc/nginx/snippets/boostudy-main-proxy-locations.conf \
    etc/systemd/system/boostudy-r-a091-backup.service \
    etc/systemd/system/boostudy-r-a091-backup.timer \
    etc/systemd/system/boostudy-r-a091-health-snapshot.service \
    etc/systemd/system/boostudy-r-a091-health-snapshot.timer \
    etc/systemd/system/boostudy-drive-backup-upload.service \
    etc/systemd/system/boostudy-drive-backup-upload.timer \
    etc/systemd/system/boostudy-infrastructure-doctor.service \
    etc/systemd/system/boostudy-infrastructure-doctor.timer \
    usr/local/sbin/boostudy-r-a091-backup.sh \
    usr/local/sbin/boostudy-r-a091-health-snapshot.py \
    usr/local/sbin/boostudy-r-a091-receive-encrypted-archive.sh \
    usr/local/sbin/boostudy-deploy-bluegreen \
    usr/local/sbin/boostudy-release-async \
    usr/local/sbin/boostudy-infrastructure-doctor.py \
    usr/local/sbin/boostudy-infra-doctor-snapshot.py \
    usr/local/sbin/boostudy-validate-web-only \
    usr/local/sbin/oristera-ops-telemetry-snapshot \
    etc/ufw \
    etc/letsencrypt/live/boostudy.ru \
    etc/letsencrypt/archive/boostudy.ru \
    etc/letsencrypt/renewal/boostudy.ru.conf \
    etc/letsencrypt/live/admin.boostudy.ru \
    etc/letsencrypt/archive/admin.boostudy.ru \
    etc/letsencrypt/renewal/admin.boostudy.ru.conf \
    etc/letsencrypt/live/sandbox.boostudy.ru \
    etc/letsencrypt/archive/sandbox.boostudy.ru \
    etc/letsencrypt/renewal/sandbox.boostudy.ru.conf \
    etc/letsencrypt/live/demo.boostudy.ru \
    etc/letsencrypt/archive/demo.boostudy.ru \
    etc/letsencrypt/renewal/demo.boostudy.ru.conf \
    etc/letsencrypt/live/livekit.boostudy.ru \
    etc/letsencrypt/archive/livekit.boostudy.ru \
    etc/letsencrypt/renewal/livekit.boostudy.ru.conf \
    etc/letsencrypt/accounts \
    etc/letsencrypt/options-ssl-nginx.conf \
    etc/letsencrypt/ssl-dhparams.pem \
    -C "$snapshot_dir" "${snapshot_files[@]}" |
    gzip -1 |
    gpg --batch --no-tty --homedir "$GPG_HOME" --trust-model always --recipient "$recipient" --output "$config_file" --encrypt 2>/dev/null

printf 'created_utc=%s\nrelease_commit=%s\ncheckout_commit=%s\nactive_web_slot=%s\nactive_web_port=%s\nactive_web_revision=%s\nactive_web_image_id=%s\ncelery_worker_revision=%s\ncelery_worker_image_id=%s\ncelery_beat_revision=%s\ncelery_beat_image_id=%s\ntelegram_poller_revision=%s\ntelegram_poller_image_id=%s\npostgres_dump_tool_version=%s\n' \
    "$timestamp" "$release_commit" "$checkout_commit" "$active_web_slot" "$active_web_port" \
    "$active_web_revision" "$active_web_image_id" \
    "$celery_worker_revision" "$celery_worker_image_id" \
    "$celery_beat_revision" "$celery_beat_image_id" \
    "$telegram_poller_revision" "$telegram_poller_image_id" "$pg_dumpall_version" > "$release_file"
printf 'infra_recovery_format=4\n' >> "$release_file"
cd "$BACKUP_DIR"
sha256sum "${postgres_file##*/}" "${redis_file##*/}" "${files_file##*/}" "${config_file##*/}" "${release_file##*/}" > "$manifest_file"
chmod 600 "$postgres_file" "$redis_file" "$files_file" "$config_file" "$release_file" "$manifest_file"
sha256sum --check "${manifest_file##*/}"
printf 'verified_utc=%s\nverification=sha256sum --check %s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${manifest_file##*/}" > "$integrity_file"
chmod 600 "$integrity_file"
backup_complete=1
trap - EXIT

prune_local_backups
printf 'Encrypted backup complete: %s\n' "$timestamp"
du -sb "$BACKUP_DIR" | awk '{printf "Encrypted backup storage: %s bytes\n", $1}'
