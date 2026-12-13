#!/usr/bin/env bash
set -euo pipefail
umask 077

usage() {
    cat <<'EOF'
Usage: scripts/restore_drill_local.sh --entry KEEPass_ENTRY --key-attachment FILE \
  --independent-keepass-copy PATH [--database PATH] [--backup-dir PATH] \
  [--passphrase-attribute NAME]

The KeePassXC database master password and GPG passphrase are entered only in
the local terminal. Run inside a systemd user scope with MemorySwapMax=0 and a
finite MemoryMax. The test restores into a new loopback-only temporary
PostgreSQL cluster and removes its plaintext working directory on exit.
EOF
}

KEEPASS_DB="/home/eohada/.local/share/keepassxc/boostudy-backups.kdbx"
BACKUP_DIR="/tmp/boostudy-r-a092-drive"
PASS_ATTRIBUTE="Password"
WORK_PARENT="${XDG_RUNTIME_DIR:-/dev/shm}"
KEEPASS_ENTRY=""
KEY_ATTACHMENT=""
INDEPENDENT_KEEPASS_COPY=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --database) KEEPASS_DB="$2"; shift 2 ;;
        --backup-dir) BACKUP_DIR="$2"; shift 2 ;;
        --passphrase-attribute) PASS_ATTRIBUTE="$2"; shift 2 ;;
        --work-parent) WORK_PARENT="$2"; shift 2 ;;
        --entry) KEEPASS_ENTRY="$2"; shift 2 ;;
        --key-attachment) KEY_ATTACHMENT="$2"; shift 2 ;;
        --independent-keepass-copy) INDEPENDENT_KEEPASS_COPY="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [[ -z "$KEEPASS_ENTRY" || -z "$KEY_ATTACHMENT" || -z "$INDEPENDENT_KEEPASS_COPY" ]]; then
    echo "The KeePassXC entry, key attachment, and independent KeePassXC copy are required." >&2
    usage >&2
    exit 2
fi
if [[ "$(id -u)" -eq 0 ]]; then
    echo "Run this drill as your normal Arch Linux user, not root." >&2
    exit 2
fi
for required in keepassxc-cli gpg gzip tar sha256sum initdb pg_ctl psql createdb redis-server redis-cli findmnt df; do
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
EXPECTED_FINGERPRINT="D6D9820C1C23F955F26F362BFECCB84E39927940"

for path in "$POSTGRES_FILE" "$REDIS_FILE" "$FILES_FILE" "$CONFIG_FILE"; do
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
KEY_FILE="$WORK_DIR/backup-private-key.asc"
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

echo "Enter the KeePassXC master password in the local terminal when prompted."
keepassxc-cli attachment-export "$KEEPASS_DB" "$KEEPASS_ENTRY" "$KEY_ATTACHMENT" "$KEY_FILE"
chmod 0600 "$KEY_FILE"
GPG_PASSPHRASE="$(keepassxc-cli show --attributes "$PASS_ATTRIBUTE" --show-protected "$KEEPASS_DB" "$KEEPASS_ENTRY")"
if [[ -z "$GPG_PASSPHRASE" ]]; then
    echo "The selected KeePassXC attribute is empty." >&2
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
PERSISTENT_BYTES="$(estimate_gzip_bytes "$FILES_FILE")"
PRIVATE_CONFIG_BYTES="$(estimate_gzip_bytes "$CONFIG_FILE")"
POSTGRES_SQL_BYTES="$(estimate_gzip_bytes "$POSTGRES_FILE")"
REDIS_RDB_BYTES="$(estimate_plain_bytes "$REDIS_FILE")"
if [[ ! "$PERSISTENT_BYTES" =~ ^[0-9]+$ || ! "$PRIVATE_CONFIG_BYTES" =~ ^[0-9]+$ || ! "$POSTGRES_SQL_BYTES" =~ ^[0-9]+$ || ! "$REDIS_RDB_BYTES" =~ ^[0-9]+$ ]]; then
    echo "Could not estimate decrypted backup size safely." >&2
    exit 1
fi
RESTORE_RESERVE_BYTES=1073741824
REQUIRED_BYTES=$((PERSISTENT_BYTES + PRIVATE_CONFIG_BYTES + POSTGRES_SQL_BYTES * 2 + REDIS_RDB_BYTES * 4))
AVAILABLE_BYTES="$(df --output=avail -B1 "$WORK_PARENT" | tail -n 1 | tr -d '[:space:]')"
HOST_MEM_AVAILABLE="$(awk '/^MemAvailable:/ {print $2 * 1024; exit}' /proc/meminfo)"
CGROUP_MEMORY_CURRENT="$(<"$CGROUP_DIR/memory.current")"
CGROUP_MEMORY_AVAILABLE=$((CGROUP_MEMORY_MAX - CGROUP_MEMORY_CURRENT))
MEMORY_AVAILABLE="$HOST_MEM_AVAILABLE"
if (( CGROUP_MEMORY_AVAILABLE < MEMORY_AVAILABLE )); then MEMORY_AVAILABLE="$CGROUP_MEMORY_AVAILABLE"; fi
SAFE_MEMORY_BUDGET=$((MEMORY_AVAILABLE - RESTORE_RESERVE_BYTES))
if [[ ! "$AVAILABLE_BYTES" =~ ^[0-9]+$ || ! "$HOST_MEM_AVAILABLE" =~ ^[0-9]+$ || ! "$CGROUP_MEMORY_CURRENT" =~ ^[0-9]+$ || "$AVAILABLE_BYTES" -lt "$REQUIRED_BYTES" || "$SAFE_MEMORY_BUDGET" -lt "$REQUIRED_BYTES" ]]; then
    echo "Insufficient tmpfs or no-swap memory headroom for a full restore; plaintext data has not been extracted." >&2
    exit 2
fi
printf 'Restore size estimate: PostgreSQL %s B; Redis %s B; user files %s B; private config %s B.\n' "$POSTGRES_SQL_BYTES" "$REDIS_RDB_BYTES" "$PERSISTENT_BYTES" "$PRIVATE_CONFIG_BYTES"

if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$REDIS_FILE" > "$WORK_DIR/redis.rdb" 2>/dev/null; then
    echo "Redis backup decryption failed." >&2
    exit 1
fi

if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$FILES_FILE" 2>/dev/null | tar -tzf - >/dev/null; then
    echo "Persistent-files archive decryption or integrity check failed." >&2
    exit 1
fi
if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$CONFIG_FILE" 2>/dev/null | tar -tzf - >/dev/null; then
    echo "Private-config archive decryption or integrity check failed." >&2
    exit 1
fi
mkdir -m 0700 "$WORK_DIR/persistent" "$WORK_DIR/private-config" "$WORK_DIR/redis-data"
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
mv "$WORK_DIR/redis.rdb" "$WORK_DIR/redis-data/dump.rdb"
if ! redis-server --daemonize yes --port 0 --unixsocket "$SOCKET_DIR/redis.sock" --unixsocketperm 700 --dir "$WORK_DIR/redis-data" --dbfilename dump.rdb --save '' --appendonly no --pidfile "$WORK_DIR/redis.pid" --logfile "$WORK_DIR/redis.log"; then
    echo "Could not start the isolated local Redis instance." >&2
    exit 1
fi
REDIS_STARTED=1
REDIS_PING=""
for attempt in $(seq 1 30); do
    REDIS_PING="$(redis-cli -s "$SOCKET_DIR/redis.sock" ping 2>/dev/null || true)"
    [[ "$REDIS_PING" == "PONG" ]] && break
    sleep 1
done
REDIS_KEYS="$(redis-cli --raw -s "$SOCKET_DIR/redis.sock" dbsize 2>/dev/null || true)"
if [[ "$REDIS_PING" != "PONG" || ! "$REDIS_KEYS" =~ ^[0-9]+$ || "$REDIS_KEYS" -lt 1 ]]; then
    echo "Redis RDB restore check failed in the isolated local instance." >&2
    exit 1
fi

PG_MAJOR="$(pg_config --version | awk '{print $2}' | cut -d. -f1)"
if [[ ! "$PG_MAJOR" =~ ^[0-9]+$ || "$PG_MAJOR" -lt 17 ]]; then
    echo "A local PostgreSQL 17 or newer installation is required for this restore drill." >&2
    exit 2
fi
if ! initdb -D "$PGDATA" -U restorecheck --auth-local=trust --auth-host=reject --no-instructions >"$WORK_DIR/initdb.log" 2>&1; then
    echo "Could not initialize the isolated local PostgreSQL cluster." >&2
    exit 1
fi
if ! pg_ctl -D "$PGDATA" -l "$WORK_DIR/postgres.log" -o "-c listen_addresses='' -c unix_socket_directories='$SOCKET_DIR' -p $PG_PORT" -w start >/dev/null 2>&1; then
    echo "Could not start the isolated local PostgreSQL cluster." >&2
    exit 1
fi
PG_STARTED=1
createdb -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck boostudy_restore_check
if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$POSTGRES_FILE" 2>/dev/null | gzip -dc | psql -X -q -v ON_ERROR_STOP=1 -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d boostudy_restore_check >"$WORK_DIR/restore.log" 2>&1; then
    echo "PostgreSQL restore into the isolated cluster failed." >&2
    exit 1
fi
TOTAL_TABLE_COUNT=0
TOTAL_ROW_COUNT=0
RESTORED_DB_COUNT=0
for database in boostudy_prod boostudy_admin boostudy_sandbox; do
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
    TOTAL_TABLE_COUNT=$((TOTAL_TABLE_COUNT + database_tables))
    TOTAL_ROW_COUNT=$((TOTAL_ROW_COUNT + database_rows))
    RESTORED_DB_COUNT=$((RESTORED_DB_COUNT + 1))
    printf 'PostgreSQL restore check: %s (%s tables; %s rows)\n' "$database" "$database_tables" "$database_rows"
done

printf 'BACKUP RESTORE DRILL: PASS (%s; %s databases; %s tables; %s rows; %s Redis keys; %s user files; %s config files)\n' \
    "$BACKUP_ID" "$RESTORED_DB_COUNT" "$TOTAL_TABLE_COUNT" "$TOTAL_ROW_COUNT" "$REDIS_KEYS" \
    "$PERSISTENT_FILE_COUNT" "$PRIVATE_CONFIG_FILE_COUNT"
