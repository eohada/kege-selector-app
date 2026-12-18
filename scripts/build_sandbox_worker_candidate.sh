#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# -ne 1 || ! "$1" =~ ^[0-9a-f]{40}$ ]]; then
    echo "Usage: $0 <40-character-source-commit>" >&2
    exit 2
fi

APP_DIR="${APP_DIR:-$(git rev-parse --show-toplevel)}"
SOURCE_REVISION="$1"
# The older Sandbox base lacks the models required by the notification tasks.
BASE_IMAGE="boostudy-sandbox-worker-base:r-a09.2-f65d3aa64558"
BASE_IMAGE_ID="sha256:f01384e3d639e3915d01312966ff92cadcc3c1e3756df3cae7b02928846a8e95"
BASE_REVISION="f65d3aa645580d15a7ca6fd17010f35a91202b64"
IMAGE_TAG="boostudy-sandbox-worker:r-a09.2-${SOURCE_REVISION:0:12}"
DOCKERFILE_PATH="ops/compose/production/Dockerfile.sandbox-worker-overlay"
SOURCE_FILES=(
    app/__init__.py
    app/tasks/notifications.py
    app/tasks/code_check.py
    app/tasks/telegram_dispatch.py
    app/tasks/telegram_deadlines.py
    app/tasks/telegram_lesson_reminders.py
    app/tasks/telegram_homework_notes.py
    app/tasks/telegram_daily_digest.py
    app/telegram/delivery.py
    app/telegram/notifications.py
    app/telegram/user_notify.py
    app/python_sandbox_client.py
    app/sandbox/__init__.py
    app/sandbox/python_runner.py
    app/sandbox_worker_entrypoint.py
)

if [[ "$(git -C "$APP_DIR" rev-parse "$SOURCE_REVISION^{commit}")" != "$SOURCE_REVISION" ]]; then
    echo "The requested sandbox worker source is not an exact Git commit." >&2
    exit 2
fi
for path in "${SOURCE_FILES[@]}" "$DOCKERFILE_PATH"; do
    git -C "$APP_DIR" cat-file -e "$SOURCE_REVISION:$path" 2>/dev/null || {
        echo "The requested source commit is missing required file: $path" >&2
        exit 2
    }
done

if [[ "$(id -u)" -eq 0 ]]; then
    DOCKER=(docker)
else
    DOCKER=(sudo -n docker)
fi
if [[ "$("${DOCKER[@]}" image inspect --format '{{.Id}}' "$BASE_IMAGE" 2>/dev/null || true)" != "$BASE_IMAGE_ID" ]]; then
    echo "The recorded Sandbox base image is absent or has changed; refusing to build." >&2
    exit 1
fi
if [[ "$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$BASE_IMAGE")" != "$BASE_REVISION" ]]; then
    echo "The recorded Sandbox base revision has changed; refusing to build." >&2
    exit 1
fi

verify_sandbox_candidate() {
    "${DOCKER[@]}" run --rm --network none --read-only --cap-drop ALL \
        --security-opt no-new-privileges --memory 1g --cpus 1 --pids-limit 128 \
        --tmpfs /tmp:rw,noexec,nosuid,size=32m \
        --tmpfs /app/instance:rw,noexec,nosuid,size=32m \
        --tmpfs /app/logs:rw,noexec,nosuid,size=32m \
        -e ENVIRONMENT=local -e ORISTERA_SANDBOX_WORKER=1 -e DISABLE_BACKGROUND_WORKERS=1 \
        -e BOOSTUDY_SKIP_DATABASE_BOOTSTRAP=1 -e AUTO_DB_SCHEMA_SYNC=0 \
        -e TELEGRAM_DELIVERY_DISABLED=1 -e SECRET_KEY=qualification-only \
        -e DATABASE_URL=postgresql://sandbox_user@db/boostudy_sandbox \
        -e CELERY_BROKER_URL=redis://redis-sandbox:6379/0 \
        -e CELERY_RESULT_BACKEND=redis://redis-sandbox:6379/0 \
        --entrypoint python "$IMAGE_TAG" -c \
        'import logging; logging.disable(logging.CRITICAL); from app.sandbox_worker_entrypoint import configure_celery, QUALIFIED_TASKS; celery=configure_celery(); actual={name for name in celery.tasks if name.startswith("app.")}; assert actual == QUALIFIED_TASKS; print("Sandbox worker registry and isolation smoke: PASS")'
}

if "${DOCKER[@]}" image inspect "$IMAGE_TAG" >/dev/null 2>&1; then
    existing_revision="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$IMAGE_TAG")"
    existing_base="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.base-image-id" }}' "$IMAGE_TAG")"
    if [[ "$existing_revision" != "$SOURCE_REVISION" || "$existing_base" != "$BASE_IMAGE_ID" ]]; then
        echo "The existing candidate tag is bound to different source or base image; refusing to retag." >&2
        exit 1
    fi
    verify_sandbox_candidate
    printf 'Sandbox worker candidate already exists: %s (%s)\n' \
        "$IMAGE_TAG" "$("${DOCKER[@]}" image inspect --format '{{.Id}}' "$IMAGE_TAG")"
    exit 0
fi

BUILD_CONTEXT="$(mktemp -d "${TMPDIR:-/tmp}/oristera-sandbox-worker.XXXXXXXX")"
cleanup() {
    case "$BUILD_CONTEXT" in
        "${TMPDIR:-/tmp}"/oristera-sandbox-worker.*) rm -rf -- "$BUILD_CONTEXT" ;;
        *) echo "Refusing to remove unexpected build context." >&2 ;;
    esac
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for path in "${SOURCE_FILES[@]}"; do
    mkdir -p "$BUILD_CONTEXT/$(dirname "$path")"
    git -C "$APP_DIR" show "$SOURCE_REVISION:$path" > "$BUILD_CONTEXT/$path"
    chmod 0644 "$BUILD_CONTEXT/$path"
done
mkdir -p "$BUILD_CONTEXT/$(dirname "$DOCKERFILE_PATH")"
git -C "$APP_DIR" show "$SOURCE_REVISION:$DOCKERFILE_PATH" > "$BUILD_CONTEXT/$DOCKERFILE_PATH"
chmod 0644 "$BUILD_CONTEXT/$DOCKERFILE_PATH"
find "$BUILD_CONTEXT" -type d -exec chmod 0755 {} +

"${DOCKER[@]}" buildx build \
    --network=none \
    --tag "$IMAGE_TAG" \
    --label "org.opencontainers.image.revision=$SOURCE_REVISION" \
    --build-arg "BASE_IMAGE=$BASE_IMAGE" \
    --build-arg "BASE_IMAGE_ID=$BASE_IMAGE_ID" \
    --build-arg "SOURCE_REVISION=$SOURCE_REVISION" \
    --load \
    --file "$BUILD_CONTEXT/$DOCKERFILE_PATH" \
    "$BUILD_CONTEXT"

actual_image_id="$("${DOCKER[@]}" image inspect --format '{{.Id}}' "$IMAGE_TAG")"
actual_revision="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$IMAGE_TAG")"
actual_base="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.base-image-id" }}' "$IMAGE_TAG")"
if [[ ! "$actual_image_id" =~ ^sha256:[0-9a-f]{64}$ ||
    "$actual_revision" != "$SOURCE_REVISION" || "$actual_base" != "$BASE_IMAGE_ID" ]]; then
    echo "Built candidate identity did not match the requested source and base image." >&2
    exit 1
fi
verify_sandbox_candidate

printf 'Sandbox worker candidate built: %s\nImage ID: %s\nSource revision: %s\nBase image ID: %s\n' \
    "$IMAGE_TAG" "$actual_image_id" "$SOURCE_REVISION" "$BASE_IMAGE_ID"
