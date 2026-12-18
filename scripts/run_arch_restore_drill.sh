#!/usr/bin/env bash
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
KEEPASS_DB="/home/eohada/.local/share/keepassxc/boostudy-backups.kdbx"
INDEPENDENT_KEEPASS_COPY="/mnt/Musor/ORISTERA-Recovery/boostudy-backups.kdbx"
OUTPUT_ROOT="${XDG_CACHE_HOME:-$HOME/.cache}/oristera-backups/restore-drill"
DRIVE_CONFIG="${ORISTERA_GOOGLE_DRIVE_CONFIG:-$HOME/.config/oristera-backups/google-drive-oauth.json}"
BACKUP_ID_OVERRIDE="${ORISTERA_BACKUP_ID:-}"
REUSE_BACKUP_DIR="${ORISTERA_VERIFIED_BACKUP_DIR:-}"
KEY_FILE="${ORISTERA_BACKUP_PRIVATE_KEY:-/home/eohada/.local/share/boostudy-backup-keys/r-a09.1-20261212/private-key.asc}"
PASSPHRASE_FILE="${ORISTERA_BACKUP_PASSPHRASE_FILE:-/home/eohada/.local/share/boostudy-backup-keys/r-a09.1-20261212/passphrase.txt}"
RTO_START_SECONDS="$SECONDS"
FRESH_DOWNLOAD_ROOT=""
BACKUP_DIR=""
BACKUP_VERIFIED=0
DRILL_SUCCESS=0
RTO_LABEL="fresh Google Drive download through verified restore"
OUTBOX_REHEARSAL="${ORISTERA_SANDBOX_OUTBOX_REHEARSAL:-0}"
if [[ "$OUTBOX_REHEARSAL" != 0 && "$OUTBOX_REHEARSAL" != 1 ]]; then
    echo "ORISTERA_SANDBOX_OUTBOX_REHEARSAL must be 0 or 1." >&2
    exit 2
fi
RESTORE_EXTRA_ARGS=()
if [[ "$OUTBOX_REHEARSAL" == 1 ]]; then
    RESTORE_EXTRA_ARGS+=(--sandbox-outbox-rehearsal)
fi

cleanup_fresh_download() {
    if [[ -z "$FRESH_DOWNLOAD_ROOT" ]]; then
        return
    fi
    case "$FRESH_DOWNLOAD_ROOT" in
        "$OUTPUT_ROOT"/.fresh-restore.*)
            if [[ -d "$FRESH_DOWNLOAD_ROOT" && ! -L "$FRESH_DOWNLOAD_ROOT" ]]; then
                if [[ "$BACKUP_VERIFIED" == "1" && "$DRILL_SUCCESS" != "1" ]]; then
                    printf 'Verified encrypted backup retained for retry: %s\n' "$BACKUP_DIR" >&2
                else
                    rm -rf -- "$FRESH_DOWNLOAD_ROOT"
                fi
            fi
            ;;
        *)
            echo "Refusing to remove unexpected fresh-download path." >&2
            ;;
    esac
}
trap cleanup_fresh_download EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

command -v python3 >/dev/null 2>&1 || { echo "python3 is required." >&2; exit 2; }
command -v systemd-run >/dev/null 2>&1 || { echo "systemd-run is required to isolate restore memory and swap." >&2; exit 2; }
command -v sha256sum >/dev/null 2>&1 || { echo "sha256sum is required to verify the downloaded backup." >&2; exit 2; }
[[ -f "$SCRIPT_DIR/download_encrypted_backups_from_drive.py" ]] || { echo "The verified Drive downloader is missing." >&2; exit 2; }
if [[ -n "$BACKUP_ID_OVERRIDE" && ! "$BACKUP_ID_OVERRIDE" =~ ^r-a09\.1-[0-9]{8}T[0-9]{6}Z$ ]]; then
    echo "ORISTERA_BACKUP_ID must be a valid R-A09.1 backup ID." >&2
    exit 2
fi

mkdir -p -- "$OUTPUT_ROOT"
if [[ -L "$OUTPUT_ROOT" || ! -d "$OUTPUT_ROOT" || "$(stat -c '%u' "$OUTPUT_ROOT")" != "$(id -u)" ]]; then
    echo "Restore cache root must be a user-owned, non-symlink directory." >&2
    exit 2
fi
chmod 0700 "$OUTPUT_ROOT"
if [[ ! -r "$KEY_FILE" || -L "$KEY_FILE" || ! -r "$PASSPHRASE_FILE" || -L "$PASSPHRASE_FILE" ]]; then
    echo "The approved local GPG key or passphrase file is unavailable." >&2
    exit 2
fi

DOWNLOAD_START_SECONDS="$SECONDS"
if [[ -n "$REUSE_BACKUP_DIR" ]]; then
    if [[ ! "$REUSE_BACKUP_DIR" = /* || -L "$REUSE_BACKUP_DIR" ]] ||
        ! REUSE_BACKUP_DIR_CANONICAL="$(realpath -e -- "$REUSE_BACKUP_DIR" 2>/dev/null)" ||
        [[ "$REUSE_BACKUP_DIR" != "$REUSE_BACKUP_DIR_CANONICAL" ||
           "$REUSE_BACKUP_DIR_CANONICAL" != "$OUTPUT_ROOT"/* ]]; then
        echo "The reusable verified backup must be a canonical directory under the protected restore cache." >&2
        exit 2
    fi
    BACKUP_DIR="$REUSE_BACKUP_DIR_CANONICAL"
    RTO_LABEL="reused verified local backup through restore"
    printf 'Reusing local backup set %s; SHA-256 will be checked again.\n' "${BACKUP_DIR##*/}"
else
    if [[ ! -r "$DRIVE_CONFIG" || -L "$DRIVE_CONFIG" ]]; then
        echo "The protected Google Drive OAuth configuration is unavailable." >&2
        exit 2
    fi
    FRESH_DOWNLOAD_ROOT="$(mktemp -d "$OUTPUT_ROOT/.fresh-restore.XXXXXXXX")"
    chmod 0700 "$FRESH_DOWNLOAD_ROOT"
    DOWNLOAD_ARGS=(--config "$DRIVE_CONFIG" --output-root "$FRESH_DOWNLOAD_ROOT")
    if [[ -n "$BACKUP_ID_OVERRIDE" ]]; then
        DOWNLOAD_ARGS+=(--backup-id "$BACKUP_ID_OVERRIDE")
    fi
    if ! BACKUP_DIR="$(python3 "$SCRIPT_DIR/download_encrypted_backups_from_drive.py" \
        "${DOWNLOAD_ARGS[@]}")"; then
        echo "Restore drill stopped before decryption: the selected complete Drive set could not be downloaded and verified." >&2
        exit 1
    fi
fi
BACKUP_ID="$(basename -- "$BACKUP_DIR")"
EXPECTED_BACKUP_DIR="$FRESH_DOWNLOAD_ROOT/$BACKUP_ID"
if [[ -n "$REUSE_BACKUP_DIR" ]]; then
    EXPECTED_BACKUP_DIR="$REUSE_BACKUP_DIR_CANONICAL"
fi
if [[ ! "$BACKUP_ID" =~ ^r-a09\.1-[0-9]{8}T[0-9]{6}Z$ || "$BACKUP_DIR" != "$EXPECTED_BACKUP_DIR" ||
    -L "$BACKUP_DIR" || ! -d "$BACKUP_DIR" || "$(stat -c '%u' "$BACKUP_DIR")" != "$(id -u)" || "$(stat -c '%a' "$BACKUP_DIR")" != "700" ]]; then
    echo "The selected downloaded backup must be a user-owned, non-symlink directory with mode 0700." >&2
    exit 2
fi
if [[ -n "$BACKUP_ID_OVERRIDE" && "$BACKUP_ID" != "$BACKUP_ID_OVERRIDE" ]]; then
    echo "The reusable backup does not match ORISTERA_BACKUP_ID." >&2
    exit 2
fi
MINIMUM_BACKUP_ID="${ORISTERA_MIN_BACKUP_ID:-}"
if [[ -n "$MINIMUM_BACKUP_ID" ]]; then
    if [[ ! "$MINIMUM_BACKUP_ID" =~ ^r-a09\.1-[0-9]{8}T[0-9]{6}Z$ ]]; then
        echo "ORISTERA_MIN_BACKUP_ID must be a valid R-A09.1 backup ID." >&2
        exit 2
    fi
    BACKUP_TIMESTAMP="${BACKUP_ID#r-a09.1-}"
    BACKUP_TIMESTAMP="${BACKUP_TIMESTAMP//T/}"
    BACKUP_TIMESTAMP="${BACKUP_TIMESTAMP%Z}"
    MINIMUM_BACKUP_TIMESTAMP="${MINIMUM_BACKUP_ID#r-a09.1-}"
    MINIMUM_BACKUP_TIMESTAMP="${MINIMUM_BACKUP_TIMESTAMP//T/}"
    MINIMUM_BACKUP_TIMESTAMP="${MINIMUM_BACKUP_TIMESTAMP%Z}"
    if (( 10#$BACKUP_TIMESTAMP < 10#$MINIMUM_BACKUP_TIMESTAMP )); then
        printf 'Downloaded backup %s is older than the required minimum %s; restore was not started.\n' \
            "$BACKUP_ID" "$MINIMUM_BACKUP_ID" >&2
        exit 1
    fi
fi
MANIFEST="$BACKUP_DIR/$BACKUP_ID-SHA256SUMS"
if [[ -L "$MANIFEST" || ! -f "$MANIFEST" || "$(stat -c '%u' "$MANIFEST")" != "$(id -u)" || "$(stat -c '%a' "$MANIFEST")" != "600" ]]; then
    echo "The downloaded backup checksum manifest must be a user-owned regular file with mode 0600." >&2
    exit 2
fi
(cd "$BACKUP_DIR" && sha256sum --check --status "$(basename "$MANIFEST")") || {
    echo "Downloaded backup SHA-256 verification failed; restore was not started." >&2
    exit 1
}
for artifact in \
    "$BACKUP_DIR/$BACKUP_ID-postgres.sql.gz.gpg" \
    "$BACKUP_DIR/$BACKUP_ID-redis.rdb.gpg" \
    "$BACKUP_DIR/$BACKUP_ID-persistent-files.tar.gz.gpg" \
    "$BACKUP_DIR/$BACKUP_ID-private-config.tar.gz.gpg" \
    "$BACKUP_DIR/$BACKUP_ID-release.txt" \
    "$BACKUP_DIR/$BACKUP_ID-INTEGRITY-CHECKED.txt"; do
    if [[ -L "$artifact" || ! -f "$artifact" || "$(stat -c '%u' "$artifact")" != "$(id -u)" || "$(stat -c '%a' "$artifact")" != "600" ]]; then
        echo "A downloaded backup artifact is missing or has unsafe ownership/permissions: $(basename "$artifact")" >&2
        exit 2
    fi
done
BACKUP_VERIFIED=1
printf 'Backup %s passed complete-set SHA-256 verification.\n' "$BACKUP_ID"
if [[ -z "$REUSE_BACKUP_DIR" ]]; then
    printf 'RESTORE PHASE: external download and SHA-256 verification: %s seconds.\n' "$((SECONDS - DOWNLOAD_START_SECONDS))"
fi

if systemd-run --user --scope \
    --property=MemoryMax=6G \
    --property=MemorySwapMax=0 \
    -- bash "$SCRIPT_DIR/restore_drill_local.sh" \
    --database "$KEEPASS_DB" \
    --key-file "$KEY_FILE" \
    --passphrase-file "$PASSPHRASE_FILE" \
    --independent-keepass-copy "$INDEPENDENT_KEEPASS_COPY" \
    --backup-dir "$BACKUP_DIR" \
    --work-parent /dev/shm "${RESTORE_EXTRA_ARGS[@]}"; then
    printf 'RESTORE RTO: %s seconds (%s)\n' "$((SECONDS - RTO_START_SECONDS))" "$RTO_LABEL"
    DRILL_SUCCESS=1
else
    status=$?
    printf 'RESTORE DRILL failed: exit_code=%s elapsed_seconds=%s.\n' \
        "$status" "$((SECONDS - RTO_START_SECONDS))" >&2
    exit "$status"
fi
