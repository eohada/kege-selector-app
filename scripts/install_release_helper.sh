#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Run this maintenance procedure as root." >&2
    exit 1
fi
if [[ $# -ne 2 || ! "$2" =~ ^[0-9a-f]{40}$ || ! -f "$1" || -L "$1" ]]; then
    echo "Usage: $0 <committed-deploy_blue_green.sh> <40-character-source-commit>" >&2
    exit 2
fi

SOURCE_FILE="$(realpath -- "$1")"
SOURCE_REVISION="$2"
APP_DIR="$(git -C "$(dirname "$SOURCE_FILE")" rev-parse --show-toplevel)"
SOURCE_RELATIVE="${SOURCE_FILE#"$APP_DIR"/}"
TARGET_FILE="/usr/local/sbin/boostudy-deploy-bluegreen"
BACKUP_DIR="/opt/boostudy/.deploy/helpers"
STATE_DIR="/opt/boostudy/.deploy"

if [[ "$(git -C "$APP_DIR" rev-parse HEAD)" != "$SOURCE_REVISION" ||
    "$SOURCE_RELATIVE" != scripts/deploy_blue_green.sh ||
    -n "$(git -C "$APP_DIR" status --porcelain=v1 -- "$SOURCE_RELATIVE")" ]]; then
    echo "The release helper is not clean source from the requested Git commit." >&2
    exit 1
fi

SOURCE_SHA256="$(sha256sum "$SOURCE_FILE" | cut -d' ' -f1)"
mkdir -p "$BACKUP_DIR"
chmod 0700 "$BACKUP_DIR"
mkdir -p "$(dirname "$TARGET_FILE")"
TMP_FILE="$(mktemp "$(dirname "$TARGET_FILE")/.boostudy-deploy-bluegreen.XXXXXXXX")"
CHECK_DIR="$(mktemp -d "$STATE_DIR/.helper-install-check.XXXXXXXX")"
BACKUP_FILE=""
cleanup() {
    rm -f -- "$TMP_FILE"
    case "$CHECK_DIR" in
        "$STATE_DIR"/.helper-install-check.*) rm -rf -- "$CHECK_DIR" ;;
        *) echo "Refusing to remove unexpected helper check path." >&2 ;;
    esac
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

install --owner=root --group=root --mode=0750 "$SOURCE_FILE" "$TMP_FILE"
bash -n "$TMP_FILE"
APP_DIR="$APP_DIR" STATE_DIR="$CHECK_DIR" "$TMP_FILE" self-check

if [[ -f "$TARGET_FILE" ]]; then
    BACKUP_FILE="$BACKUP_DIR/boostudy-deploy-bluegreen.$(date -u +%Y%m%dT%H%M%SZ).sh"
    cp -p -- "$TARGET_FILE" "$BACKUP_FILE"
    chmod 0600 "$BACKUP_FILE"
fi

mv -f -- "$TMP_FILE" "$TARGET_FILE"
if ! APP_DIR="$APP_DIR" STATE_DIR="$CHECK_DIR" "$TARGET_FILE" self-check; then
    if [[ -n "$BACKUP_FILE" ]]; then
        RESTORE_FILE="$(mktemp "$(dirname "$TARGET_FILE")/.boostudy-deploy-bluegreen.restore.XXXXXXXX")"
        cp -- "$BACKUP_FILE" "$RESTORE_FILE"
        chmod 0750 "$RESTORE_FILE"
        chown root:root "$RESTORE_FILE"
        mv -f -- "$RESTORE_FILE" "$TARGET_FILE"
    else
        rm -f -- "$TARGET_FILE"
    fi
    echo "Installed helper failed its self-check; previous helper restored." >&2
    exit 1
fi

installed_sha256="$(sha256sum "$TARGET_FILE" | cut -d' ' -f1)"
if [[ "$installed_sha256" != "$SOURCE_SHA256" ]]; then
    echo "Installed helper checksum differs from the reviewed source; restoring the previous helper." >&2
    if [[ -n "$BACKUP_FILE" ]]; then
        RESTORE_FILE="$(mktemp "$(dirname "$TARGET_FILE")/.boostudy-deploy-bluegreen.restore.XXXXXXXX")"
        cp -- "$BACKUP_FILE" "$RESTORE_FILE"
        chmod 0750 "$RESTORE_FILE"
        chown root:root "$RESTORE_FILE"
        mv -f -- "$RESTORE_FILE" "$TARGET_FILE"
    else
        rm -f -- "$TARGET_FILE"
    fi
    exit 1
fi

printf 'Release helper installed and self-checked.\nSHA-256: %s\n' "$installed_sha256"
if [[ -n "$BACKUP_FILE" ]]; then
    printf 'Previous helper preserved at: %s\n' "$BACKUP_FILE"
fi
