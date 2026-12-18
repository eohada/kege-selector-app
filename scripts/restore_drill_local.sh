#!/usr/bin/env bash
set -euo pipefail
umask 077

usage() {
    cat <<'EOF'
Usage: scripts/restore_drill_local.sh --key-file PATH --passphrase-file PATH \
  --independent-keepass-copy PATH [--database PATH] [--backup-dir PATH] \
  [--work-parent PATH] [--sandbox-outbox-rehearsal]

The GPG key and passphrase are read from owner-only local files; neither is
printed or passed in argv. Run inside a systemd user scope with MemorySwapMax=0
and a finite MemoryMax. The test restores into a new loopback-only temporary
PostgreSQL cluster and removes its plaintext working directory on exit.
EOF
}

KEEPASS_DB="/home/eohada/.local/share/keepassxc/boostudy-backups.kdbx"
BACKUP_DIR="/tmp/boostudy-r-a092-drive"
KEY_FILE="/home/eohada/.local/share/boostudy-backup-keys/r-a09.1-20261212/private-key.asc"
PASSPHRASE_FILE="/home/eohada/.local/share/boostudy-backup-keys/r-a09.1-20261212/passphrase.txt"
WORK_PARENT="${XDG_RUNTIME_DIR:-/dev/shm}"
INDEPENDENT_KEEPASS_COPY=""
OUTBOX_REHEARSAL=0
while [[ $# -gt 0 ]]; do
    case "$1" in
        --database) KEEPASS_DB="$2"; shift 2 ;;
        --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
        --work-parent) WORK_PARENT="$2"; shift 2 ;;
        --key-file) KEY_FILE="$2"; shift 2 ;;
        --passphrase-file) PASSPHRASE_FILE="$2"; shift 2 ;;
        --independent-keepass-copy) INDEPENDENT_KEEPASS_COPY="$2"; shift 2 ;;
        --sandbox-outbox-rehearsal) OUTBOX_REHEARSAL=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [[ -z "$KEY_FILE" || -z "$PASSPHRASE_FILE" || -z "$INDEPENDENT_KEEPASS_COPY" ]]; then
    echo "The local GPG key, passphrase file, and independent KeePassXC copy are required." >&2
    usage >&2
    exit 2
fi
if [[ "$(id -u)" -eq 0 ]]; then
    echo "Run this drill as your normal Arch Linux user, not root." >&2
    exit 2
fi
for required in gpg gzip tar sha256sum initdb pg_ctl psql createdb redis-server redis-cli redis-check-rdb localedef locale findmnt df; do
    command -v "$required" >/dev/null 2>&1 || { echo "Required local command is missing: $required" >&2; exit 2; }
done
[[ -r "$KEEPASS_DB" ]] || { echo "KeePassXC database is not readable: $KEEPASS_DB" >&2; exit 2; }
[[ -f "$KEEPASS_DB" && ! -L "$KEEPASS_DB" ]] || { echo "The primary KeePassXC database must be a regular, non-symlink file." >&2; exit 2; }
PRIMARY_MODE="$(stat -c '%a' "$KEEPASS_DB")"
PRIMARY_OWNER="$(stat -c '%u' "$KEEPASS_DB")"
if [[ "$PRIMARY_MODE" != "600" || "$PRIMARY_OWNER" != "$(id -u)" ]]; then
    echo "The primary KeePassXC database must be owned by this user with mode 0600." >&2
    exit 2
fi
for secret_file in "$KEY_FILE" "$PASSPHRASE_FILE"; do
    if [[ -L "$secret_file" || ! -f "$secret_file" || "$(stat -c '%a:%u' "$secret_file")" != "600:$(id -u)" ]]; then
        echo "A local GPG secret file must be a user-owned regular file with mode 0600." >&2
        exit 2
    fi
    secret_dir="$(dirname -- "$secret_file")"
    if [[ -L "$secret_dir" || ! -d "$secret_dir" || "$(stat -c '%a:%u' "$secret_dir")" != "700:$(id -u)" ]]; then
        echo "The directory containing local GPG secret files must be user-owned with mode 0700." >&2
        exit 2
    fi
done
[[ -r "$INDEPENDENT_KEEPASS_COPY" && -f "$INDEPENDENT_KEEPASS_COPY" && ! -L "$INDEPENDENT_KEEPASS_COPY" ]] || {
    echo "An independent regular KeePassXC copy is required before temporary secret files may be cleaned up." >&2
    exit 2
}
COPY_FSTYPE="$(findmnt -n -o FSTYPE -T "$INDEPENDENT_KEEPASS_COPY")"
python3 - "$KEEPASS_DB" "$INDEPENDENT_KEEPASS_COPY" "$COPY_FSTYPE" <<'PY'
import hashlib, os, stat, sys
from pathlib import Path

source=Path(sys.argv[1]).resolve(strict=True)
copy=Path(sys.argv[2]).resolve(strict=True)
copy_fstype=sys.argv[3].lower()
source_stat=source.stat()
copy_stat=copy.stat()
if source.samefile(copy) or source_stat.st_dev == copy_stat.st_dev:
    raise SystemExit("Independent KeePassXC copy must be on a different filesystem.")
if copy_fstype in {"fuseblk", "ntfs", "ntfs3", "ntfs-3g", "fuse.ntfs-3g"}:
    print("KeePassXC copy: separate NTFS filesystem; POSIX owner/mode bits are treated as unavailable.", file=sys.stderr)
    print("The KDBX file is encrypted; whole-volume encryption is unverified. No chmod will be attempted.", file=sys.stderr)
else:
    if stat.S_IMODE(copy_stat.st_mode) != 0o600 or copy_stat.st_uid != os.getuid():
        raise SystemExit("Independent KeePassXC copy must be owned by this user with mode 0600.")
def digest(path):
    value=hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            value.update(chunk)
    return value.digest()
if digest(source) != digest(copy):
    raise SystemExit("Independent KeePassXC copy does not match the current database.")
print("Independent KeePassXC copy SHA-256: match", file=sys.stderr)
PY
[[ -d "$BACKUP_DIR" ]] || { echo "Encrypted backup directory is not available: $BACKUP_DIR" >&2; exit 2; }
[[ -d "$WORK_PARENT" && -w "$WORK_PARENT" ]] || { echo "Temporary work parent is not writable: $WORK_PARENT" >&2; exit 2; }
if [[ "$(findmnt -n -o FSTYPE -T "$WORK_PARENT")" != "tmpfs" ]]; then
    echo "Restore working data must be placed on tmpfs; use /dev/shm or an encrypted tmpfs." >&2
    exit 2
fi
if [[ ! -r /sys/fs/cgroup/cgroup.controllers ]]; then
    echo "A cgroup v2 systemd scope with swap disabled is required before restoring plaintext." >&2
    exit 2
fi
CGROUP_REL="$(awk -F: '$1 == "0" {print $3; exit}' /proc/self/cgroup)"
CGROUP_DIR="/sys/fs/cgroup${CGROUP_REL}"
if [[ -z "$CGROUP_REL" || ! -r "$CGROUP_DIR/memory.swap.max" || ! -r "$CGROUP_DIR/memory.max" || ! -r "$CGROUP_DIR/memory.current" ]]; then
    echo "Cannot verify this process's cgroup v2 memory limits." >&2
    exit 2
fi
CGROUP_SWAP_MAX="$(<"$CGROUP_DIR/memory.swap.max")"
CGROUP_MEMORY_MAX="$(<"$CGROUP_DIR/memory.max")"
if [[ "$CGROUP_SWAP_MAX" != "0" || ! "$CGROUP_MEMORY_MAX" =~ ^[0-9]+$ || "$CGROUP_MEMORY_MAX" -lt 1073741824 ]]; then
    echo "Plaintext restore requires memory.swap.max=0 and a finite memory.max of at least 1 GiB." >&2
    echo "Use: systemd-run --user --scope --property=MemorySwapMax=0 --property=MemoryMax=6G ..." >&2
    exit 2
fi
echo "Restore scope verified: swap disabled; finite memory cap active."

shopt -s nullglob
all_manifests=("$BACKUP_DIR"/*-SHA256SUMS)
manifests=()
for candidate in "${all_manifests[@]}"; do
    [[ "$(basename "$candidate")" == *-persistent-files.parts.SHA256SUMS ]] || manifests+=("$candidate")
done
if [[ "${#manifests[@]}" -ne 1 ]]; then
    echo "Expected exactly one complete backup checksum manifest in $BACKUP_DIR." >&2
    exit 2
fi
MANIFEST="${manifests[0]}"
BACKUP_ID="$(basename "$MANIFEST" -SHA256SUMS)"
POSTGRES_FILE="$BACKUP_DIR/$BACKUP_ID-postgres.sql.gz.gpg"
REDIS_FILE="$BACKUP_DIR/$BACKUP_ID-redis.rdb.gpg"
FILES_FILE="$BACKUP_DIR/$BACKUP_ID-persistent-files.tar.gz.gpg"
CONFIG_FILE="$BACKUP_DIR/$BACKUP_ID-private-config.tar.gz.gpg"
RELEASE_FILE="$BACKUP_DIR/$BACKUP_ID-release.txt"
EXPECTED_FINGERPRINT="D6D9820C1C23F955F26F362BFECCB84E39927940"

for path in "$POSTGRES_FILE" "$REDIS_FILE" "$FILES_FILE" "$CONFIG_FILE" "$RELEASE_FILE"; do
    [[ -f "$path" && ! -L "$path" ]] || { echo "Required encrypted backup artifact is missing: $(basename "$path")" >&2; exit 2; }
done
(cd "$BACKUP_DIR" && sha256sum --check --status "$(basename "$MANIFEST")") || {
    echo "Encrypted backup SHA-256 manifest failed." >&2
    exit 1
}
PARTS_MANIFEST="$BACKUP_DIR/$BACKUP_ID-persistent-files.parts.SHA256SUMS"
PERSISTENT_PARTS=("$BACKUP_DIR/$BACKUP_ID-persistent-files.tar.gz.gpg.part"*)
if [[ -f "$PARTS_MANIFEST" ]]; then
    if [[ "${#PERSISTENT_PARTS[@]}" -eq 0 ]] || ! (cd "$BACKUP_DIR" && sha256sum --check --status "$(basename "$PARTS_MANIFEST")"); then
        echo "Persistent archive parts are incomplete or fail their checksum manifest." >&2
        exit 1
    fi
    if ! cat "${PERSISTENT_PARTS[@]}" | cmp -s - "$FILES_FILE"; then
        echo "Persistent archive parts do not reconstruct the checksum-verified archive." >&2
        exit 1
    fi
elif [[ "${#PERSISTENT_PARTS[@]}" -gt 0 ]]; then
    echo "Persistent archive parts are present without their checksum manifest." >&2
    exit 1
fi

WORK_DIR="$(mktemp -d "$WORK_PARENT/boostudy-restore-drill.XXXXXXXX")"
chmod 0700 "$WORK_DIR"
GNUPGHOME="$WORK_DIR/gnupg"
PGDATA="$WORK_DIR/pgdata"
SOCKET_DIR="$WORK_DIR/socket"
mkdir -m 0700 "$GNUPGHOME" "$SOCKET_DIR"
PG_PORT=$((54000 + ($$ % 1000)))
PG_STARTED=0
REDIS_STARTED=0

cleanup() {
    unset GPG_PASSPHRASE || true
    if [[ "$PG_STARTED" == "1" ]]; then
        pg_ctl -D "$PGDATA" -m immediate -w stop >/dev/null 2>&1 || true
    fi
    if [[ "$REDIS_STARTED" == "1" ]]; then
        redis-cli -s "$SOCKET_DIR/redis.sock" shutdown nosave >/dev/null 2>&1 || true
    fi
    case "$WORK_DIR" in
        "$WORK_PARENT"/boostudy-restore-drill.*) rm -rf -- "$WORK_DIR" ;;
        *) echo "Refusing to remove unexpected restore path: $WORK_DIR" >&2 ;;
    esac
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

read -r GPG_PASSPHRASE < "$PASSPHRASE_FILE"
if [[ -z "$GPG_PASSPHRASE" ]]; then
    echo "The local GPG passphrase file is empty." >&2
    exit 1
fi

if ! GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --import "$KEY_FILE" >/dev/null 2>&1; then
    echo "Private GPG key import failed." >&2
    exit 1
fi
IMPORTED_FINGERPRINT="$(GNUPGHOME="$GNUPGHOME" gpg --batch --with-colons --list-secret-keys 2>/dev/null | awk -F: '$1=="fpr" {print $10; exit}')"
if [[ "$IMPORTED_FINGERPRINT" != "$EXPECTED_FINGERPRINT" ]]; then
    echo "Imported GPG fingerprint does not match the recorded backup recipient." >&2
    exit 1
fi

estimate_gzip_bytes() {
    local file="$1"
    printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$file" 2>/dev/null | gzip -dc | wc -c | tr -d '[:space:]'
}
estimate_plain_bytes() {
    local file="$1"
    printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$file" 2>/dev/null | wc -c | tr -d '[:space:]'
}
PHASE_START="$SECONDS"
PERSISTENT_BYTES="$(estimate_gzip_bytes "$FILES_FILE")"
PRIVATE_CONFIG_BYTES="$(estimate_gzip_bytes "$CONFIG_FILE")"
POSTGRES_SQL_BYTES="$(estimate_gzip_bytes "$POSTGRES_FILE")"
REDIS_RDB_BYTES="$(estimate_plain_bytes "$REDIS_FILE")"
printf 'RESTORE PHASE: decryption and size preflight: %s seconds.\n' "$((SECONDS - PHASE_START))"
if [[ ! "$PERSISTENT_BYTES" =~ ^[0-9]+$ || ! "$PRIVATE_CONFIG_BYTES" =~ ^[0-9]+$ || ! "$POSTGRES_SQL_BYTES" =~ ^[0-9]+$ || ! "$REDIS_RDB_BYTES" =~ ^[0-9]+$ ]]; then
    echo "Could not estimate decrypted backup size safely." >&2
    exit 1
fi
RESTORE_RESERVE_BYTES=1073741824
PG_RESTORE_PEAK_BYTES=$((PERSISTENT_BYTES + PRIVATE_CONFIG_BYTES + POSTGRES_SQL_BYTES * 2 + RESTORE_RESERVE_BYTES / 2))
REDIS_RESTORE_PEAK_BYTES=$((REDIS_RDB_BYTES * 4 + RESTORE_RESERVE_BYTES / 4))
REQUIRED_BYTES="$PG_RESTORE_PEAK_BYTES"
if (( REDIS_RESTORE_PEAK_BYTES > REQUIRED_BYTES )); then REQUIRED_BYTES="$REDIS_RESTORE_PEAK_BYTES"; fi
AVAILABLE_BYTES="$(df --output=avail -B1 "$WORK_PARENT" | tail -n 1 | tr -d '[:space:]')"
HOST_MEM_AVAILABLE="$(awk '/^MemAvailable:/ {print $2 * 1024; exit}' /proc/meminfo)"
CGROUP_MEMORY_CURRENT="$(<"$CGROUP_DIR/memory.current")"
CGROUP_MEMORY_AVAILABLE=$((CGROUP_MEMORY_MAX - CGROUP_MEMORY_CURRENT))
CGROUP_SAFE_BUDGET=$((CGROUP_MEMORY_AVAILABLE - RESTORE_RESERVE_BYTES))
MIN_HOST_HEADROOM_BYTES="$RESTORE_RESERVE_BYTES"
if [[ ! "$AVAILABLE_BYTES" =~ ^[0-9]+$ || ! "$HOST_MEM_AVAILABLE" =~ ^[0-9]+$ || ! "$CGROUP_MEMORY_CURRENT" =~ ^[0-9]+$ \
    || "$AVAILABLE_BYTES" -lt "$REQUIRED_BYTES" || "$HOST_MEM_AVAILABLE" -lt "$MIN_HOST_HEADROOM_BYTES" \
    || "$CGROUP_SAFE_BUDGET" -lt "$REQUIRED_BYTES" ]]; then
    printf 'Restore preflight stopped before plaintext extraction: tmpfs available=%s B, estimated phase peak=%s B (PostgreSQL=%s B, Redis=%s B); host MemAvailable=%s B, minimum=%s B; cgroup safe budget=%s B.\n' \
        "$AVAILABLE_BYTES" "$REQUIRED_BYTES" "$PG_RESTORE_PEAK_BYTES" "$REDIS_RESTORE_PEAK_BYTES" \
        "$HOST_MEM_AVAILABLE" "$MIN_HOST_HEADROOM_BYTES" "$CGROUP_SAFE_BUDGET" >&2
    exit 2
fi
printf 'Restore phase estimates: PostgreSQL %s B; Redis %s B; user files %s B; private config %s B.\n' \
    "$PG_RESTORE_PEAK_BYTES" "$REDIS_RESTORE_PEAK_BYTES" "$PERSISTENT_BYTES" "$PRIVATE_CONFIG_BYTES"

PHASE_START="$SECONDS"
if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$REDIS_FILE" > "$WORK_DIR/redis.rdb" 2>/dev/null; then
    echo "Redis backup decryption failed." >&2
    exit 1
fi

mkdir -m 0700 "$WORK_DIR/redis-data"
mv "$WORK_DIR/redis.rdb" "$WORK_DIR/redis-data/dump.rdb"
REDIS_SERVER_VERSION="$(redis-server --version 2>&1)"
REDIS_COMPAT_ARGS=()
if ! redis-check-rdb "$WORK_DIR/redis-data/dump.rdb" >"$WORK_DIR/redis-check.log" 2>&1; then
    echo "Redis RDB structural check failed." >&2
    tail -n 12 "$WORK_DIR/redis-check.log" >&2 || true
    exit 1
fi
if grep -Fq "requires config 'rdb-version-check relaxed'" "$WORK_DIR/redis-check.log"; then
    if [[ "$REDIS_SERVER_VERSION" != *"Valkey server"* ]]; then
        echo "The local RDB checker requests a compatibility bypass for a non-Valkey runtime; refusing to continue." >&2
        tail -n 12 "$WORK_DIR/redis-check.log" >&2 || true
        exit 1
    fi
    REDIS_COMPAT_ARGS+=(--rdb-version-check relaxed)
    echo "RDB is valid; local Valkey requires relaxed RDB-version compatibility for this Redis backup."
fi
printf 'Redis restore runtime: %s\n' "$REDIS_SERVER_VERSION"
if ! redis-server --daemonize yes --port 0 --unixsocket "$SOCKET_DIR/redis.sock" --unixsocketperm 700 --dir "$WORK_DIR/redis-data" --dbfilename dump.rdb --save '' --appendonly no "${REDIS_COMPAT_ARGS[@]}" --pidfile "$WORK_DIR/redis.pid" --logfile "$WORK_DIR/redis.log"; then
    echo "Could not start the isolated local Redis instance." >&2
    grep -Ei 'RDB|Loading|Fatal|Error' "$WORK_DIR/redis.log" | tail -n 12 >&2 || true
    exit 1
fi
REDIS_STARTED=1
REDIS_PING=""
for attempt in $(seq 1 30); do
    REDIS_PING="$(redis-cli -s "$SOCKET_DIR/redis.sock" ping 2>/dev/null || true)"
    [[ "$REDIS_PING" == "PONG" ]] && break
    sleep 1
done
REDIS_KEYSPACE="$(redis-cli --raw -s "$SOCKET_DIR/redis.sock" info keyspace 2>/dev/null || true)"
REDIS_KEYS="$(awk -F '[=,]' '/^db[0-9]+:/ { total += $2 } END { print total + 0 }' <<< "$REDIS_KEYSPACE")"
if [[ "$REDIS_PING" != "PONG" || ! "$REDIS_KEYS" =~ ^[0-9]+$ || "$REDIS_KEYS" -lt 1 ]]; then
    echo "Redis RDB restore check failed in the isolated local instance." >&2
    grep -Ei 'RDB|Loading|Fatal|Error' "$WORK_DIR/redis.log" | tail -n 12 >&2 || true
    if [[ -n "$REDIS_KEYSPACE" ]]; then
        printf 'Restored Redis keyspace summary: %s\n' "$(tr '\n' ' ' <<< "$REDIS_KEYSPACE" | sed -E 's/[[:space:]]+/ /g')" >&2
    fi
    exit 1
fi
printf 'Redis RDB restore check: PASS; all databases contain %s non-expired keys after natural TTL processing.\n' "$REDIS_KEYS"
if ! redis-cli -s "$SOCKET_DIR/redis.sock" shutdown nosave >/dev/null 2>&1; then
    echo "Could not stop the isolated Redis instance after validation." >&2
    exit 1
fi
REDIS_STARTED=0
find "$WORK_DIR/redis-data" -depth -type f -delete
rmdir "$WORK_DIR/redis-data"
printf 'RESTORE PHASE: Redis decryption, restore and verification: %s seconds.\n' "$((SECONDS - PHASE_START))"

PHASE_START="$SECONDS"
if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$FILES_FILE" 2>/dev/null | tar -tzf - >/dev/null; then
    echo "Persistent-files archive decryption or integrity check failed." >&2
    exit 1
fi
if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$CONFIG_FILE" 2>/dev/null | tar -tzf - >/dev/null; then
    echo "Private-config archive decryption or integrity check failed." >&2
    exit 1
fi
mkdir -m 0700 "$WORK_DIR/persistent" "$WORK_DIR/private-config"
if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$FILES_FILE" 2>/dev/null | tar --no-same-owner --no-same-permissions -xzf - -C "$WORK_DIR/persistent"; then
    echo "Persistent-files restore into tmpfs failed." >&2
    exit 1
fi
if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$CONFIG_FILE" 2>/dev/null | tar --no-same-owner --no-same-permissions -xzf - -C "$WORK_DIR/private-config"; then
    echo "Private-config restore into tmpfs failed." >&2
    exit 1
fi
PERSISTENT_FILE_COUNT="$(find "$WORK_DIR/persistent" -type f -printf '.' | wc -c | tr -d '[:space:]')"
PRIVATE_CONFIG_FILE_COUNT="$(find "$WORK_DIR/private-config" -type f -printf '.' | wc -c | tr -d '[:space:]')"
if [[ ! "$PERSISTENT_FILE_COUNT" =~ ^[0-9]+$ || "$PERSISTENT_FILE_COUNT" -lt 1 \
    || ! "$PRIVATE_CONFIG_FILE_COUNT" =~ ^[0-9]+$ || "$PRIVATE_CONFIG_FILE_COUNT" -lt 1 ]]; then
    echo "Restored user files or private configuration archive is empty." >&2
    exit 1
fi
for redis_config in \
    "$WORK_DIR/private-config/etc/boostudy-redis/admin-users.acl" \
    "$WORK_DIR/private-config/etc/boostudy-redis/admin.env" \
    "$WORK_DIR/private-config/etc/boostudy-redis/admin-password" \
    "$WORK_DIR/private-config/etc/boostudy-redis/sandbox-users.acl" \
    "$WORK_DIR/private-config/etc/boostudy-redis/sandbox.env" \
    "$WORK_DIR/private-config/etc/boostudy-redis/sandbox-password"; do
    if [[ ! -s "$redis_config" ]]; then
        echo "Required isolated Redis configuration is missing from the restored private-config archive." >&2
        exit 1
    fi
done
printf 'Isolated Admin/Sandbox Redis configuration: PASS (6 required files)\n'

if grep -Eq '^infra_recovery_format=[234]$' "$RELEASE_FILE"; then
    for recovery_file in \
        opt/boostudy/.deploy/active_color \
        opt/boostudy/.deploy/lifecycle \
        opt/boostudy/.deploy/manifests \
        opt/boostudy/.deploy/qualified \
        etc/oristera-backups/google-drive-oauth.json \
        usr/local/sbin/boostudy-deploy-bluegreen \
        usr/local/sbin/boostudy-release-async \
        usr/local/sbin/boostudy-infrastructure-doctor.py; do
        [[ -e "$WORK_DIR/private-config/$recovery_file" ]] || {
            echo 'Required deployment recovery configuration is missing.' >&2
            exit 1
        }
    done
    grep -Eq '^(blue|green)$' "$WORK_DIR/private-config/opt/boostudy/.deploy/active_color" || {
        echo 'Restored active deployment slot is invalid.' >&2
        exit 1
    }
    printf 'Deployment recovery configuration: PASS\n'
fi
if grep -Eq '^infra_recovery_format=[34]$' "$RELEASE_FILE"; then
    [[ -s "$WORK_DIR/private-config/usr/local/sbin/oristera-ops-telemetry-snapshot" ]] || {
        echo 'Operations telemetry recovery configuration is missing.' >&2
        exit 1
    }
fi
if grep -qx 'infra_recovery_format=4' "$RELEASE_FILE"; then
    for recovery_file in \
        opt/boostudy-release/docker-compose.bluegreen.yml \
        opt/docker-compose.r-a091-runtime.override.yml \
        opt/oristera-backups/requirements-drive-uploader.txt \
        opt/oristera-backups/upload_encrypted_backups_to_drive.py \
        etc/systemd/system/boostudy-drive-backup-upload.service \
        etc/systemd/system/boostudy-drive-backup-upload.timer \
        etc/systemd/system/boostudy-infrastructure-doctor.service \
        etc/systemd/system/boostudy-infrastructure-doctor.timer \
        usr/local/sbin/boostudy-infra-doctor-snapshot.py \
        usr/local/sbin/boostudy-validate-web-only; do
        [[ -s "$WORK_DIR/private-config/$recovery_file" ]] || {
            echo 'Operations or deployment recovery configuration is missing.' >&2
            exit 1
        }
    done
    printf 'Operations and uploader recovery configuration: PASS\n'
fi

verify_extra_redis() {
    local name="$1" data_dir="$WORK_DIR/$1-redis-data" ping=""
    [[ "$name" == admin || "$name" == sandbox ]] || return 1
    mkdir -m 0700 "$data_dir"
    if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback \
        --passphrase-fd 0 --decrypt "$WORK_DIR/private-config/redis-$name.rdb.gpg" \
        > "$data_dir/dump.rdb" 2>/dev/null; then
        echo "$name Redis snapshot decryption failed." >&2
        exit 1
    fi
    if ! redis-check-rdb "$data_dir/dump.rdb" > "$WORK_DIR/$name-redis-check.log" 2>&1; then
        echo "$name Redis snapshot integrity check failed." >&2
        exit 1
    fi
    if ! redis-server --daemonize yes --port 0 --unixsocket "$SOCKET_DIR/redis.sock" --unixsocketperm 700 \
        --dir "$data_dir" --dbfilename dump.rdb --save '' --appendonly no \
        "${REDIS_COMPAT_ARGS[@]}" --pidfile "$WORK_DIR/redis.pid" --logfile "$WORK_DIR/$name-redis.log"; then
        echo "$name Redis could not start in isolation." >&2
        exit 1
    fi
    REDIS_STARTED=1
    for attempt in $(seq 1 30); do
        ping="$(redis-cli -s "$SOCKET_DIR/redis.sock" ping 2>/dev/null || true)"
        [[ "$ping" == PONG ]] && break
        sleep 1
    done
    [[ "$ping" == PONG ]] || { echo "$name Redis restore check failed." >&2; exit 1; }
    redis-cli -s "$SOCKET_DIR/redis.sock" shutdown nosave >/dev/null 2>&1 || exit 1
    REDIS_STARTED=0
    printf '%s Redis snapshot restore: PASS\n' "$name"
}

if grep -qx 'infra_recovery_format=4' "$RELEASE_FILE"; then
    verify_extra_redis admin
fi
if [[ -f "$WORK_DIR/private-config/etc/boostudy-redis/oristera-sandbox-redis.conf" ]]; then
    for sandbox_config in \
        "$WORK_DIR/private-config/etc/boostudy-redis/oristera-sandbox-web.env" \
        "$WORK_DIR/private-config/etc/boostudy-redis/oristera-sandbox-python.env" \
        "$WORK_DIR/private-config/etc/boostudy-redis/oristera-sandbox-images.env" \
        "$WORK_DIR/private-config/etc/boostudy-redis/oristera-sandbox-livekit.yaml" \
        "$WORK_DIR/private-config/opt/boostudy/.deploy/sandbox-baseline/state.json"; do
        [[ -s "$sandbox_config" ]] || { echo "Sandbox recovery configuration is incomplete." >&2; exit 1; }
    done
    verify_extra_redis sandbox
    printf 'Sandbox Redis and recovery configuration: PASS\n'
fi

printf 'RESTORE PHASE: file and configuration decryption, extraction and checks: %s seconds.\n' "$((SECONDS - PHASE_START))"
PHASE_START="$SECONDS"
PG_MAJOR="$(pg_config --version | awk '{print $2}' | cut -d. -f1)"
if [[ ! "$PG_MAJOR" =~ ^[0-9]+$ || "$PG_MAJOR" -lt 17 ]]; then
    echo "A local PostgreSQL 17 or newer installation is required for this restore drill." >&2
    exit 2
fi
PG_LOCALE_DIR="$WORK_DIR/locales"
mkdir -m 0700 -p "$PG_LOCALE_DIR/usr/lib/locale"
if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$POSTGRES_FILE" 2>/dev/null | gzip -dc | python3 -c '
import re,sys
locales=set()
source_version="unknown"
dump_version="unknown"
for line in sys.stdin:
    if line.startswith("-- Dumped from database version "):
        source_version=line.rsplit(" ",1)[-1].strip()
    elif line.startswith("-- Dumped by pg_dumpall version "):
        dump_version=line.rsplit(" ",1)[-1].strip()
    elif line.startswith("CREATE DATABASE "):
        match=re.search(r"\b(?:LC_COLLATE|LOCALE)\s*=\s*\x27([^\x27]+)",line,re.I)
        if match:
            locales.add(match.group(1))
print("source_server="+source_version)
print("dump_tool="+dump_version)
for value in sorted(locales):
    print("locale="+value)
' >"$WORK_DIR/postgres-metadata.txt"; then
    echo "Could not inspect safe PostgreSQL restore metadata." >&2
    exit 1
fi
release_dump_tool_version="$(sed -nE 's/^postgres_dump_tool_version=([0-9]+([.][0-9]+){1,2})$/\1/p' "$RELEASE_FILE" | head -n 1)"
if [[ -n "$release_dump_tool_version" ]]; then
    sed -i "s/^dump_tool=.*/dump_tool=pg_dumpall $release_dump_tool_version/" "$WORK_DIR/postgres-metadata.txt"
fi
PG_SOURCE_VERSION="$(sed -n 's/^source_server=//p' "$WORK_DIR/postgres-metadata.txt" | head -n 1)"
PG_DUMP_VERSION="$(sed -n 's/^dump_tool=//p' "$WORK_DIR/postgres-metadata.txt" | head -n 1)"
mapfile -t PG_REQUIRED_LOCALES < <(sed -n 's/^locale=//p' "$WORK_DIR/postgres-metadata.txt")
AVAILABLE_LOCALES="$(locale -a | tr '[:upper:]' '[:lower:]' | tr -d '._-')"
for pg_locale in "${PG_REQUIRED_LOCALES[@]}"; do
    if [[ ! "$pg_locale" =~ ^[A-Za-z0-9._@+-]+$ ]]; then
        echo "The database dump contains an unsafe or unsupported locale name." >&2
        exit 1
    fi
    normalized_locale="$(printf '%s' "$pg_locale" | tr '[:upper:]' '[:lower:]' | tr -d '._-')"
    if grep -Fqx "$normalized_locale" <<<"$AVAILABLE_LOCALES"; then
        continue
    fi
    locale_source="${pg_locale%%.*}"
    locale_codeset="${pg_locale#*.}"
    locale_codeset="${locale_codeset%%@*}"
    case "${locale_codeset,,}" in
        utf8|utf-8) locale_charmap="UTF-8" ;;
        *) echo "No safe local charmap mapping exists for the required database locale." >&2; exit 1 ;;
    esac
    if [[ ! -f "/usr/share/i18n/locales/$locale_source" || ! -f /usr/share/i18n/charmaps/UTF-8.gz ]]; then
        echo "The system locale source required by the database dump is unavailable." >&2
        exit 1
    fi
    if ! localedef --no-archive --quiet --prefix="$PG_LOCALE_DIR" -i "$locale_source" -f "$locale_charmap" "$pg_locale" >"$WORK_DIR/localedef.log" 2>&1; then
        echo "Could not build the required PostgreSQL locale in protected tmpfs." >&2
        tail -n 8 "$WORK_DIR/localedef.log" >&2 || true
        exit 1
    fi
    if ! LOCPATH="$PG_LOCALE_DIR/usr/lib/locale:/usr/lib/locale" LC_ALL="$pg_locale" locale charmap >"$WORK_DIR/locale-check.log" 2>&1; then
        echo "The generated PostgreSQL locale could not be loaded from protected tmpfs." >&2
        cat "$WORK_DIR/locale-check.log" >&2 || true
        find "$PG_LOCALE_DIR" -maxdepth 8 -type f -printf '%P\n' | head -n 16 >&2
        exit 1
    fi
done
export LOCPATH="$PG_LOCALE_DIR/usr/lib/locale:/usr/lib/locale"
printf 'PostgreSQL restore runtime: %s; backup server: %s; dump tool: %s.\n' \
    "$(pg_config --version)" "${PG_SOURCE_VERSION:-unknown}" "${PG_DUMP_VERSION:-unknown}"
if ! LC_ALL=C initdb -D "$PGDATA" -U restorecheck --encoding=UTF8 --locale=C --auth-local=trust --auth-host=reject --no-instructions >"$WORK_DIR/initdb.log" 2>&1; then
    echo "Could not initialize the isolated local PostgreSQL cluster." >&2
    exit 1
fi
if ! LC_ALL=C pg_ctl -D "$PGDATA" -l "$WORK_DIR/postgres.log" -o "-c listen_addresses='' -c unix_socket_directories='$SOCKET_DIR' -p $PG_PORT" -w start >/dev/null 2>&1; then
    echo "Could not start the isolated local PostgreSQL cluster." >&2
    exit 1
fi
PG_STARTED=1
LC_ALL=C createdb -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck boostudy_restore_check
if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$POSTGRES_FILE" 2>/dev/null | gzip -dc | LC_ALL=C psql -X -q -v ON_ERROR_STOP=1 -v VERBOSITY=terse -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d boostudy_restore_check >"$WORK_DIR/restore.log" 2>&1; then
    echo "PostgreSQL restore into the isolated cluster failed." >&2
    python3 - "$WORK_DIR/restore.log" <<'PY' >&2
import re, sys
path=sys.argv[1]
shown=0
try:
    with open(path,encoding="utf-8",errors="replace") as stream:
        for line in stream:
            if line.startswith(("ERROR:", "FATAL:")):
                safe=re.sub(r"'[^']*'|\"[^\"]*\"", "<redacted>", line.rstrip())
                print(safe[:240])
                shown+=1
                if shown == 5:
                    break
except OSError:
    pass
if not shown:
    print("No SQL error line was available; detailed restore output remains private and was removed from tmpfs.")
PY
    exit 1
fi
printf 'RESTORE PHASE: PostgreSQL initialization and streamed decryption/restore: %s seconds.\n' "$((SECONDS - PHASE_START))"
PHASE_START="$SECONDS"
RESTORED_ROLE_COUNT="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d postgres \
    -c "SELECT count(*) FROM pg_roles WHERE rolname NOT LIKE 'pg_%' AND rolname <> 'restorecheck';")"
RESTORED_ROLE_MEMBERSHIP_COUNT="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d postgres \
    -c 'SELECT count(*) FROM pg_auth_members;')"
RESTORED_DATABASE_ACL_COUNT="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d postgres \
    -c "SELECT count(*) FROM pg_database WHERE datname IN ('boostudy_prod', 'boostudy_admin', 'boostudy_sandbox') AND datacl IS NOT NULL;")"
if [[ ! "$RESTORED_ROLE_COUNT" =~ ^[0-9]+$ || "$RESTORED_ROLE_COUNT" -lt 1 ||
      ! "$RESTORED_ROLE_MEMBERSHIP_COUNT" =~ ^[0-9]+$ || "$RESTORED_ROLE_MEMBERSHIP_COUNT" -lt 1 ||
      ! "$RESTORED_DATABASE_ACL_COUNT" =~ ^[0-9]+$ || "$RESTORED_DATABASE_ACL_COUNT" -lt 1 ]]; then
    echo "Restored PostgreSQL cluster is missing roles, role memberships, or database grants." >&2
    exit 1
fi
printf 'PostgreSQL cluster privilege check: PASS (%s non-system roles; %s role memberships; %s database ACLs).\n' \
    "$RESTORED_ROLE_COUNT" "$RESTORED_ROLE_MEMBERSHIP_COUNT" "$RESTORED_DATABASE_ACL_COUNT"
TOTAL_TABLE_COUNT=0
TOTAL_ROW_COUNT=0
RESTORED_DB_COUNT=0
TOTAL_SEQUENCE_COUNT=0
TOTAL_RELATION_ACL_COUNT=0
RESTORE_DATABASES=(boostudy_prod boostudy_admin boostudy_sandbox)
if [[ -f "$WORK_DIR/private-config/opt/boostudy/.deploy/sandbox-baseline/state.json" ]]; then
    RESTORE_DATABASES+=(boostudy_sandbox_legacy_ra092)
fi
for database in "${RESTORE_DATABASES[@]}"; do
    if ! psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d postgres \
        -c "SELECT 1 FROM pg_database WHERE datname='${database}'" | grep -qx 1; then
        echo "Restored PostgreSQL cluster is missing an expected application database: ${database}." >&2
        exit 1
    fi
    table_names="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d "$database" \
        -c "SELECT quote_ident(tablename) FROM pg_tables WHERE schemaname='public' ORDER BY tablename;")"
    database_tables=0
    database_rows=0
    while IFS= read -r table_name; do
        [[ -n "$table_name" ]] || continue
        row_count="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d "$database" \
            -c "SELECT count(*) FROM ${table_name};")"
        [[ "$row_count" =~ ^[0-9]+$ ]] || { echo "Could not count restored PostgreSQL rows." >&2; exit 1; }
        database_tables=$((database_tables + 1))
        database_rows=$((database_rows + row_count))
    done <<< "$table_names"
    if (( database_tables < 1 || database_rows < 1 )); then
        echo "Restored PostgreSQL database is empty or has no application tables: ${database}." >&2
        exit 1
    fi
    extension_count="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d "$database" \
        -c 'SELECT count(*) FROM pg_extension;')"
    sequence_count="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d "$database" \
        -c 'SELECT count(*) FROM pg_sequences;')"
    relation_acl_count="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d "$database" \
        -c 'SELECT count(*) FROM pg_class WHERE relacl IS NOT NULL;')"
    migration_head_count="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d "$database" \
        -c 'SELECT count(*) FROM alembic_version;')"
    for metric in "$extension_count" "$sequence_count" "$relation_acl_count" "$migration_head_count"; do
        [[ "$metric" =~ ^[0-9]+$ ]] || { echo "Could not verify PostgreSQL restore metadata." >&2; exit 1; }
    done
    if (( extension_count < 1 || sequence_count < 1 || relation_acl_count < 1 || migration_head_count != 1 )); then
        echo "Restored PostgreSQL metadata is incomplete: ${database} extensions/sequences/ACLs/migration head." >&2
        exit 1
    fi
    if [[ "$database" == "boostudy_prod" ]]; then
        restored_users="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d "$database" \
            -c 'SELECT count(*) FROM public."Users";')"
        restored_lessons="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d "$database" \
            -c 'SELECT count(*) FROM public."Lessons";')"
        if [[ ! "$restored_users" =~ ^[0-9]+$ || "$restored_users" -lt 1 ||
              ! "$restored_lessons" =~ ^[0-9]+$ || "$restored_lessons" -lt 1 ]]; then
            echo "Restored production critical records are missing." >&2
            exit 1
        fi
        printf 'PostgreSQL critical records: PASS (%s Users; %s Lessons).\n' "$restored_users" "$restored_lessons"
    fi
    TOTAL_SEQUENCE_COUNT=$((TOTAL_SEQUENCE_COUNT + sequence_count))
    TOTAL_RELATION_ACL_COUNT=$((TOTAL_RELATION_ACL_COUNT + relation_acl_count))
    TOTAL_TABLE_COUNT=$((TOTAL_TABLE_COUNT + database_tables))
    TOTAL_ROW_COUNT=$((TOTAL_ROW_COUNT + database_rows))
    RESTORED_DB_COUNT=$((RESTORED_DB_COUNT + 1))
    printf 'PostgreSQL restore check: %s (%s tables; %s rows)\n' "$database" "$database_tables" "$database_rows"
done

printf 'RESTORE PHASE: PostgreSQL verification: %s seconds.\n' "$((SECONDS - PHASE_START))"
if [[ "$OUTBOX_REHEARSAL" == 1 ]]; then
    bash "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/ops/rehearse_sandbox_outbox.sh" \
        "$SOCKET_DIR" "$PG_PORT" "$PGDATA"
fi

printf 'BACKUP RESTORE DRILL: PASS (%s; %s databases; %s tables; %s rows; %s sequences; %s relation ACLs; %s Redis keys; %s user files; %s config files)\n' \
    "$BACKUP_ID" "$RESTORED_DB_COUNT" "$TOTAL_TABLE_COUNT" "$TOTAL_ROW_COUNT" "$TOTAL_SEQUENCE_COUNT" \
    "$TOTAL_RELATION_ACL_COUNT" "$REDIS_KEYS" \
    "$PERSISTENT_FILE_COUNT" "$PRIVATE_CONFIG_FILE_COUNT"
