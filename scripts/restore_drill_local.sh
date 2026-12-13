#!/usr/bin/env bash
set -euo pipefail
umask 077

usage() {
    cat <<'EOF'
Usage: scripts/restore_drill_local.sh --entry KEEPass_ENTRY --key-attachment FILE \
  --independent-keepass-copy PATH [--database PATH] [--backup-dir PATH] \
  [--passphrase-attribute NAME]

The KeePassXC database master password and GPG passphrase are entered only in
the local terminal. The test restores into a new loopback-only temporary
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
[[ -r "$INDEPENDENT_KEEPASS_COPY" && -f "$INDEPENDENT_KEEPASS_COPY" && ! -L "$INDEPENDENT_KEEPASS_COPY" ]] || {
    echo "An independent regular KeePassXC copy is required before temporary secret files may be cleaned up." >&2
    exit 2
}
python3 - "$KEEPASS_DB" "$INDEPENDENT_KEEPASS_COPY" <<'PY'
import hashlib, os, stat, sys
from pathlib import Path

source=Path(sys.argv[1]).resolve(strict=True)
copy=Path(sys.argv[2]).resolve(strict=True)
source_stat=source.stat()
copy_stat=copy.stat()
if source.samefile(copy) or source_stat.st_dev == copy_stat.st_dev:
    raise SystemExit("Independent KeePassXC copy must be on a different filesystem.")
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
PY
[[ -d "$BACKUP_DIR" ]] || { echo "Encrypted backup directory is not available: $BACKUP_DIR" >&2; exit 2; }
[[ -d "$WORK_PARENT" && -w "$WORK_PARENT" ]] || { echo "Temporary work parent is not writable: $WORK_PARENT" >&2; exit 2; }
if [[ "$(findmnt -n -o FSTYPE -T "$WORK_PARENT")" != "tmpfs" ]]; then
    echo "Restore working data must be placed on tmpfs; use /dev/shm or an encrypted tmpfs." >&2
    exit 2
fi

shopt -s nullglob
manifests=("$BACKUP_DIR"/*-SHA256SUMS)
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

if ! printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$REDIS_FILE" > "$WORK_DIR/redis.rdb" 2>/dev/null; then
    echo "Redis backup decryption failed." >&2
    exit 1
fi

estimate_gzip_bytes() {
    local file="$1"
    printf '%s\n' "$GPG_PASSPHRASE" | GNUPGHOME="$GNUPGHOME" gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 0 --decrypt "$file" 2>/dev/null | gzip -dc | wc -c | tr -d '[:space:]'
}
PERSISTENT_BYTES="$(estimate_gzip_bytes "$FILES_FILE")"
PRIVATE_CONFIG_BYTES="$(estimate_gzip_bytes "$CONFIG_FILE")"
POSTGRES_SQL_BYTES="$(estimate_gzip_bytes "$POSTGRES_FILE")"
if [[ ! "$PERSISTENT_BYTES" =~ ^[0-9]+$ || ! "$PRIVATE_CONFIG_BYTES" =~ ^[0-9]+$ || ! "$POSTGRES_SQL_BYTES" =~ ^[0-9]+$ ]]; then
    echo "Could not estimate decrypted backup size safely." >&2
    exit 1
fi
REQUIRED_BYTES=$((PERSISTENT_BYTES + PRIVATE_CONFIG_BYTES + POSTGRES_SQL_BYTES * 2 + 1073741824))
AVAILABLE_BYTES="$(df --output=avail -B1 "$WORK_PARENT" | tail -n 1 | tr -d '[:space:]')"
if [[ ! "$AVAILABLE_BYTES" =~ ^[0-9]+$ || "$AVAILABLE_BYTES" -lt "$REQUIRED_BYTES" ]]; then
    echo "Insufficient tmpfs space for a full restore; no data was extracted." >&2
    exit 2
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
TABLE_COUNT="$(psql -X -At -h "$SOCKET_DIR" -p "$PG_PORT" -U restorecheck -d boostudy_restore_check -c "SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema');")"
if [[ ! "$TABLE_COUNT" =~ ^[0-9]+$ || "$TABLE_COUNT" -lt 1 ]]; then
    echo "Restored PostgreSQL database contains no application tables." >&2
    exit 1
fi

printf 'BACKUP RESTORE DRILL: PASS (%s; %s application tables; %s Redis keys)\n' "$BACKUP_ID" "$TABLE_COUNT" "$REDIS_KEYS"
