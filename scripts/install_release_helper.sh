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
ASYNC_SOURCE="$APP_DIR/scripts/boostudy_release_async.sh"
ASYNC_SOURCE_RELATIVE="scripts/boostudy_release_async.sh"
TARGET_FILE="/usr/local/sbin/boostudy-deploy-bluegreen"
ASYNC_TARGET_FILE="/usr/local/sbin/boostudy-release-async"
BACKUP_DIR="/opt/boostudy/.deploy/helpers"
STATE_DIR="/opt/boostudy/.deploy"

if [[ "$(git -C "$APP_DIR" rev-parse HEAD)" != "$SOURCE_REVISION" ||
    "$SOURCE_RELATIVE" != scripts/deploy_blue_green.sh ||
    ! -f "$ASYNC_SOURCE" || -L "$ASYNC_SOURCE" ||
    -n "$(git -C "$APP_DIR" status --porcelain=v1 -- "$SOURCE_RELATIVE" "$ASYNC_SOURCE_RELATIVE")" ]]; then
    echo "The release control plane is not clean source from the requested Git commit." >&2
    exit 1
fi

SOURCE_SHA256="$(sha256sum "$SOURCE_FILE" | cut -d' ' -f1)"
ASYNC_SOURCE_SHA256="$(sha256sum "$ASYNC_SOURCE" | cut -d' ' -f1)"
mkdir -p "$BACKUP_DIR"
chmod 0700 "$BACKUP_DIR"
mkdir -p "$(dirname "$TARGET_FILE")"
TMP_FILE="$(mktemp "$(dirname "$TARGET_FILE")/.boostudy-deploy-bluegreen.XXXXXXXX")"
ASYNC_TMP_FILE="$(mktemp "$(dirname "$ASYNC_TARGET_FILE")/.boostudy-release-async.XXXXXXXX")"
CHECK_DIR="$(mktemp -d "$STATE_DIR/.helper-install-check.XXXXXXXX")"
BACKUP_FILE=""
ASYNC_BACKUP_FILE=""
INSTALL_COMPLETE=0
HELPER_CHANGED=0
ASYNC_CHANGED=0
restore_file() {
    local target="$1" backup="$2"
    if [[ -n "$backup" ]]; then
        local restore_file
        restore_file="$(mktemp "$(dirname "$target")/.$(basename "$target").restore.XXXXXXXX")"
        cp -- "$backup" "$restore_file"
        chmod 0750 "$restore_file"
        chown root:root "$restore_file"
        mv -f -- "$restore_file" "$target"
    else
        rm -f -- "$target"
    fi
}
cleanup() {
    rm -f -- "$TMP_FILE" "$ASYNC_TMP_FILE"
    if [[ "$INSTALL_COMPLETE" != "1" ]]; then
        if [[ "$ASYNC_CHANGED" == "1" ]]; then
            restore_file "$ASYNC_TARGET_FILE" "$ASYNC_BACKUP_FILE" || \
                echo "CRITICAL: could not restore the previous async runner." >&2
        fi
        if [[ "$HELPER_CHANGED" == "1" ]]; then
            restore_file "$TARGET_FILE" "$BACKUP_FILE" || \
                echo "CRITICAL: could not restore the previous release helper." >&2
        fi
    fi
    case "$CHECK_DIR" in
        "$STATE_DIR"/.helper-install-check.*) rm -rf -- "$CHECK_DIR" ;;
        *) echo "Refusing to remove unexpected helper check path." >&2 ;;
    esac
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

install --owner=root --group=root --mode=0750 "$SOURCE_FILE" "$TMP_FILE"
install --owner=root --group=root --mode=0750 "$ASYNC_SOURCE" "$ASYNC_TMP_FILE"
bash -n "$TMP_FILE"
bash -n "$ASYNC_TMP_FILE"
APP_DIR="$APP_DIR" STATE_DIR="$CHECK_DIR" "$TMP_FILE" self-check
"$ASYNC_TMP_FILE" --help >/dev/null

if [[ -f "$TARGET_FILE" ]]; then
    BACKUP_FILE="$BACKUP_DIR/boostudy-deploy-bluegreen.$(date -u +%Y%m%dT%H%M%SZ).sh"
    cp -p -- "$TARGET_FILE" "$BACKUP_FILE"
    chmod 0600 "$BACKUP_FILE"
fi
if [[ -f "$ASYNC_TARGET_FILE" ]]; then
    ASYNC_BACKUP_FILE="$BACKUP_DIR/boostudy-release-async.$(date -u +%Y%m%dT%H%M%SZ).sh"
    cp -p -- "$ASYNC_TARGET_FILE" "$ASYNC_BACKUP_FILE"
    chmod 0600 "$ASYNC_BACKUP_FILE"
fi

HELPER_CHANGED=1
mv -f -- "$TMP_FILE" "$TARGET_FILE"
ASYNC_CHANGED=1
mv -f -- "$ASYNC_TMP_FILE" "$ASYNC_TARGET_FILE"
if ! APP_DIR="$APP_DIR" STATE_DIR="$CHECK_DIR" "$TARGET_FILE" self-check; then
    echo "Installed release helper failed self-check; previous control plane will be restored." >&2
    exit 1
fi
if ! "$ASYNC_TARGET_FILE" --help >/dev/null; then
    echo "Installed async runner failed self-check; previous control plane will be restored." >&2
    exit 1
fi

installed_sha256="$(sha256sum "$TARGET_FILE" | cut -d' ' -f1)"
installed_async_sha256="$(sha256sum "$ASYNC_TARGET_FILE" | cut -d' ' -f1)"
if [[ "$installed_sha256" != "$SOURCE_SHA256" || "$installed_async_sha256" != "$ASYNC_SOURCE_SHA256" ]]; then
    echo "Installed control-plane checksum differs from reviewed source; previous files will be restored." >&2
    exit 1
fi
INSTALL_COMPLETE=1

printf 'Release control plane installed and self-checked.\nHelper SHA-256: %s\nAsync runner SHA-256: %s\n' \
    "$installed_sha256" "$installed_async_sha256"
if [[ -n "$BACKUP_FILE" ]]; then
    printf 'Previous helper preserved at: %s\n' "$BACKUP_FILE"
fi
if [[ -n "$ASYNC_BACKUP_FILE" ]]; then
    printf 'Previous async runner preserved at: %s\n' "$ASYNC_BACKUP_FILE"
fi
