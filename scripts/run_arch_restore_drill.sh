#!/usr/bin/env bash
set -euo pipefail
umask 077

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
KEEPASS_DB="/home/eohada/.local/share/keepassxc/boostudy-backups.kdbx"
INDEPENDENT_KEEPASS_COPY="/mnt/Musor/ORISTERA-Recovery/boostudy-backups.kdbx"
OUTPUT_ROOT="${XDG_CACHE_HOME:-$HOME/.cache}/oristera-backups/restore-drill"
DRIVE_CONFIG="${ORISTERA_GOOGLE_DRIVE_CONFIG:-$HOME/.config/oristera-backups/google-drive-oauth.json}"
KEY_FILE="${ORISTERA_BACKUP_PRIVATE_KEY:-/home/eohada/.local/share/boostudy-backup-keys/r-a09.1-20261212/private-key.asc}"
PASSPHRASE_FILE="${ORISTERA_BACKUP_PASSPHRASE_FILE:-/home/eohada/.local/share/boostudy-backup-keys/r-a09.1-20261212/passphrase.txt}"
RTO_START_SECONDS="$SECONDS"

command -v python3 >/dev/null 2>&1 || { echo "python3 is required." >&2; exit 2; }
command -v systemd-run >/dev/null 2>&1 || { echo "systemd-run is required to isolate restore memory and swap." >&2; exit 2; }
command -v sha256sum >/dev/null 2>&1 || { echo "sha256sum is required to verify the cached backup." >&2; exit 2; }
[[ -f "$SCRIPT_DIR/download_encrypted_backups_from_drive.py" ]] || { echo "The verified Drive downloader is missing." >&2; exit 2; }

if [[ ! -r "$DRIVE_CONFIG" || -L "$DRIVE_CONFIG" ]]; then
    echo "The protected Google Drive OAuth configuration is unavailable." >&2
    exit 2
fi
if [[ ! -r "$KEY_FILE" || -L "$KEY_FILE" || ! -r "$PASSPHRASE_FILE" || -L "$PASSPHRASE_FILE" ]]; then
    echo "The approved local GPG key or passphrase file is unavailable." >&2
    exit 2
fi

if ! BACKUP_DIR="$(python3 "$SCRIPT_DIR/download_encrypted_backups_from_drive.py" \
    --config "$DRIVE_CONFIG" --output-root "$OUTPUT_ROOT")"; then
    echo "Restore drill stopped before decryption: the newest complete Drive set could not be downloaded and verified." >&2
    exit 1
fi
BACKUP_ID="$(basename -- "$BACKUP_DIR")"
if [[ ! "$BACKUP_ID" =~ ^r-a09\.1-[0-9]{8}T[0-9]{6}Z$ || "$BACKUP_DIR" != "$OUTPUT_ROOT/$BACKUP_ID" ||
    -L "$BACKUP_DIR" || ! -d "$BACKUP_DIR" || "$(stat -c '%u' "$BACKUP_DIR")" != "$(id -u)" || "$(stat -c '%a' "$BACKUP_DIR")" != "700" ]]; then
    echo "The newest downloaded backup must be a user-owned, non-symlink directory with mode 0700." >&2
    exit 2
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
printf 'Newest Drive backup %s passed download and SHA-256 verification.\n' "$BACKUP_ID"

if systemd-run --user --scope \
    --property=MemoryMax=6G \
    --property=MemorySwapMax=0 \
    -- bash "$SCRIPT_DIR/restore_drill_local.sh" \
    --database "$KEEPASS_DB" \
    --key-file "$KEY_FILE" \
    --passphrase-file "$PASSPHRASE_FILE" \
    --independent-keepass-copy "$INDEPENDENT_KEEPASS_COPY" \
    --backup-dir "$BACKUP_DIR" \
    --work-parent /dev/shm; then
    printf 'RESTORE DRILL RTO: %s seconds (Drive refresh/download through verified restore)\n' \
        "$((SECONDS - RTO_START_SECONDS))"
else
    status=$?
    printf 'RESTORE DRILL did not complete successfully after %s seconds.\n' \
        "$((SECONDS - RTO_START_SECONDS))" >&2
    exit "$status"
fi
