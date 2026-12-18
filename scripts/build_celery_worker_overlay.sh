#!/usr/bin/env bash
set -euo pipefail
umask 077

if [[ $# -ne 1 || ! "$1" =~ ^[0-9a-f]{40}$ ]]; then
    echo "Usage: $0 <40-character-source-commit>" >&2
    exit 2
fi

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-$(git -C "$SCRIPT_DIR" rev-parse --show-toplevel)}"
SOURCE_REVISION="$1"
WORKER_CONTAINER="${WORKER_CONTAINER:-boostudy-a01-worker-celery-worker-1}"
BEAT_CONTAINER="${BEAT_CONTAINER:-boostudy-celery-beat-1}"
POLLER_CONTAINER="${POLLER_CONTAINER:-boostudy-telegram-poller-1}"
DOCKERFILE_PATH="ops/compose/production/Dockerfile.celery-worker-overlay"
SOURCE_FILES=(
    app/__init__.py
    celery_app.py
    app/runtime_state.py
    app/tasks/notifications.py
    app/tasks/telegram_daily_digest.py
    app/tasks/telegram_deadlines.py
    app/tasks/telegram_dispatch.py
    app/tasks/telegram_lesson_reminders.py
    app/telegram/notifications.py
    app/telegram/user_notify.py
)
OVERLAY_FILES="$(IFS=,; echo "${SOURCE_FILES[*]}")"

if [[ "$(git -C "$APP_DIR" rev-parse "$SOURCE_REVISION^{commit}")" != "$SOURCE_REVISION" ]]; then
    echo "The requested source is not an exact Git commit." >&2
    exit 2
fi
if [[ "$(git -C "$APP_DIR" rev-parse HEAD)" != "$SOURCE_REVISION" ]]; then
    echo "The checkout is not at the requested source commit; refusing to build." >&2
    exit 1
fi
dispatch_policy="$(git -C "$APP_DIR" show "$SOURCE_REVISION:ops/compose/production/telegram-dispatch-policy")"
case "$dispatch_policy" in
    enabled) dispatch_disabled=0 ;;
    paused) dispatch_disabled=1 ;;
    *) echo 'Invalid Telegram dispatch policy in the source commit.' >&2; exit 1 ;;
esac
for path in "${SOURCE_FILES[@]}" "$DOCKERFILE_PATH" scripts/runtime_task_contract.py app/telegram/polling.py app/models/__init__.py; do
    git -C "$APP_DIR" cat-file -e "$SOURCE_REVISION:$path" 2>/dev/null || {
        echo "The requested source commit is missing required file: $path" >&2
        exit 2
    }
done
if [[ -n "$(git -C "$APP_DIR" status --porcelain=v1 -- "${SOURCE_FILES[@]}" "$DOCKERFILE_PATH" scripts/runtime_task_contract.py app/telegram/polling.py app/models/__init__.py)" ]]; then
    echo "Worker overlay source files are locally modified; refusing to build." >&2
    exit 1
fi

if [[ "$(id -u)" -eq 0 ]]; then
    DOCKER=(docker)
else
    DOCKER=(sudo -n docker)
fi

container_state() {
    "${DOCKER[@]}" inspect --format '{{.State.Status}}|{{.Image}}|{{.Config.Image}}' "$1" 2>/dev/null
}

normalize_line_endings() {
    python3 - "$1" "$2" <<'PY'
from pathlib import Path
import sys

source=Path(sys.argv[1]).read_bytes()
Path(sys.argv[2]).write_bytes(source.replace(b"\r\n",b"\n"))
PY
}

normalized_sha256() {
    python3 - "$1" <<'PY'
from hashlib import sha256
from pathlib import Path
import sys

data=Path(sys.argv[1]).read_bytes().replace(b"\r\n",b"\n")
print(sha256(data).hexdigest())
PY
}

container_normalized_sha256() {
    local container="$1" path="$2"
    "${DOCKER[@]}" exec "$container" python -c \
        'from hashlib import sha256; from pathlib import Path; import sys; print(sha256(Path(sys.argv[1]).read_bytes().replace(b"\r\n",b"\n")).hexdigest())' \
        "$path"
}

worker_state="$(container_state "$WORKER_CONTAINER")"
beat_state="$(container_state "$BEAT_CONTAINER")"
IFS='|' read -r worker_status base_image_id base_image <<< "$worker_state"
IFS='|' read -r beat_status beat_image_id beat_image <<< "$beat_state"
if [[ "$worker_status" != running || "$beat_status" != running ||
    "$base_image_id" != "$beat_image_id" || "$base_image" != "$beat_image" ]]; then
    echo "Worker and Beat must both be running on the same image; refusing to build." >&2
    exit 1
fi
if [[ ! "$base_image_id" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    echo "The active Worker image ID could not be verified." >&2
    exit 1
fi
if [[ "$("${DOCKER[@]}" image inspect --format '{{.Id}}' "$base_image" 2>/dev/null || true)" != "$base_image_id" ]]; then
    echo "The Worker image tag no longer identifies the exact running image; refusing to build." >&2
    exit 1
fi
base_revision="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$base_image")"
if [[ ! "$base_revision" =~ ^[0-9a-f]{40}$ ]]; then
    echo "The active Worker base has no full source revision label; refusing to build." >&2
    exit 1
fi

poller_state="$(container_state "$POLLER_CONTAINER")"
IFS='|' read -r poller_status poller_image_id poller_image <<< "$poller_state"
if [[ "$poller_status" != running ]]; then
    echo "The production Telegram poller is not running; refusing to qualify this bundle." >&2
    exit 1
fi

BUILD_CONTEXT="$(mktemp -d "${TMPDIR:-/tmp}/oristera-worker-overlay.XXXXXXXX")"
cleanup() {
    case "$BUILD_CONTEXT" in
        "${TMPDIR:-/tmp}"/oristera-worker-overlay.*) rm -rf -- "$BUILD_CONTEXT" ;;
        *) echo "Refusing to remove unexpected build context." >&2 ;;
    esac
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for path in "${SOURCE_FILES[@]}" "$DOCKERFILE_PATH"; do
    mkdir -p "$BUILD_CONTEXT/$(dirname "$path")"
    normalize_line_endings "$APP_DIR/$path" "$BUILD_CONTEXT/$path"
    chmod 0644 "$BUILD_CONTEXT/$path"
done
normalize_line_endings "$APP_DIR/app/telegram/polling.py" "$BUILD_CONTEXT/polling.py"
source_poller_sha="$(normalized_sha256 "$BUILD_CONTEXT/polling.py")"
running_poller_sha="$(container_normalized_sha256 "$POLLER_CONTAINER" /app/app/telegram/polling.py)"
if [[ "$source_poller_sha" != "$running_poller_sha" ]]; then
    candidate="${ORISTERA_QUALIFIED_POLLER_TAG:-}"
    expected_tag="boostudy-telegram-poller:r-a09.2-${SOURCE_REVISION:0:12}"
    if [[ "$candidate" != "$expected_tag" ||
        "$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "org.opencontainers.image.base.id" }}' "$candidate" 2>/dev/null || true)" != "$poller_image_id" ||
        "$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$candidate" 2>/dev/null || true)" != "$SOURCE_REVISION" ]]; then
        echo "The changed Telegram poller has no verified candidate based on the running image." >&2
        exit 1
    fi
    candidate_poller_sha="$("${DOCKER[@]}" run --rm --network none --read-only --entrypoint python3 "$candidate" -c \
        'import hashlib; print(hashlib.sha256(open("/app/app/telegram/polling.py","rb").read().replace(b"\r\n",b"\n")).hexdigest())')"
    [[ "$candidate_poller_sha" == "$source_poller_sha" ]] || {
        echo "The qualified Telegram poller source differs from the release." >&2
        exit 1
    }
fi
normalize_line_endings "$APP_DIR/app/models/__init__.py" "$BUILD_CONTEXT/models_init.py"
source_models_sha="$(normalized_sha256 "$BUILD_CONTEXT/models_init.py")"
running_models_sha="$(container_normalized_sha256 "$WORKER_CONTAINER" /app/app/models/__init__.py)"
if [[ "$source_models_sha" != "$running_models_sha" ]]; then
    echo "The candidate notification task depends on a model export that differs from the active Worker; refusing to build." >&2
    exit 1
fi
find "$BUILD_CONTEXT" -type d -exec chmod 0755 {} +

overlay_sha256="$(cd "$BUILD_CONTEXT" && sha256sum "${SOURCE_FILES[@]}" | sha256sum | cut -d' ' -f1)"
image_tag="boostudy-celery-worker:r-a09.2-overlay-${SOURCE_REVISION:0:12}"

verify_runtime_config() {
    local base_config candidate_config
    base_config="$("${DOCKER[@]}" image inspect --format '{{json .Config.Env}}|{{json .Config.Entrypoint}}|{{json .Config.Cmd}}|{{json .Config.User}}|{{json .Config.WorkingDir}}|{{json .Config.Healthcheck}}|{{json .Config.Volumes}}|{{json .Config.StopSignal}}' "$base_image")"
    candidate_config="$("${DOCKER[@]}" image inspect --format '{{json .Config.Env}}|{{json .Config.Entrypoint}}|{{json .Config.Cmd}}|{{json .Config.User}}|{{json .Config.WorkingDir}}|{{json .Config.Healthcheck}}|{{json .Config.Volumes}}|{{json .Config.StopSignal}}' "$image_tag")"
    if [[ "$candidate_config" != "$base_config" ]]; then
        echo "Worker overlay changed runtime configuration; refusing qualification." >&2
        return 1
    fi
}

verify_overlay_files() {
    local path expected actual
    for path in "${SOURCE_FILES[@]}"; do
        expected="$(sha256sum "$BUILD_CONTEXT/$path" | cut -d' ' -f1)"
        actual="$("${DOCKER[@]}" run --rm --network none --read-only --entrypoint sha256sum \
            "$image_tag" "/app/$path" | cut -d' ' -f1)"
        if [[ "$actual" != "$expected" ]]; then
            echo "Worker overlay file differs from its pinned Git source: $path" >&2
            return 1
        fi
    done
}

verify_base_layers() {
    local base_layers candidate_layers
    base_layers="$("${DOCKER[@]}" image inspect --format '{{json .RootFS.Layers}}' "$base_image")"
    candidate_layers="$("${DOCKER[@]}" image inspect --format '{{json .RootFS.Layers}}' "$image_tag")"
    python3 - "$base_layers" "$candidate_layers" <<'PY'
import json,sys
base=json.loads(sys.argv[1])
candidate=json.loads(sys.argv[2])
if candidate[:len(base)] != base or len(candidate) <= len(base):
    raise SystemExit("candidate image does not preserve the exact running image layers")
PY
}

smoke_candidate() {
    local worker_contract="$BUILD_CONTEXT/worker-contract.json"
    python3 "$APP_DIR/scripts/runtime_task_contract.py" \
        --source-root "$APP_DIR" \
        --output "$BUILD_CONTEXT/release-contract.json"
    "${DOCKER[@]}" run --rm --network none --read-only \
        --tmpfs /tmp:rw,noexec,nosuid,size=32m \
        --volume "$APP_DIR/scripts/runtime_task_contract.py:/tmp/runtime_task_contract.py:ro" \
        --workdir /app --entrypoint python "$image_tag" \
        /tmp/runtime_task_contract.py --source-root /app > "$worker_contract"
    python3 "$APP_DIR/scripts/runtime_task_contract.py" \
        --source-root "$APP_DIR" \
        --compare-contract "$worker_contract" >/dev/null
    "${DOCKER[@]}" run --rm --network none --read-only \
        --tmpfs /tmp:rw,noexec,nosuid,size=32m \
        --tmpfs /app/instance:rw,noexec,nosuid,size=32m \
        --tmpfs /app/logs:rw,noexec,nosuid,size=32m \
        --tmpfs /app/uploads:rw,noexec,nosuid,size=64m \
        --memory=1g --cpus=1 --pids-limit=128 --cap-drop=ALL \
        --security-opt no-new-privileges \
        --entrypoint python \
        -e ENVIRONMENT=local -e FLASK_ENV=development \
        -e SECRET_KEY=qualification-only \
        -e DATABASE_URL=sqlite:////app/instance/qualification.db \
        -e CELERY_BROKER_URL=memory:// \
        -e CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/0 \
        -e TELEGRAM_DELIVERY_DISABLED=0 \
        "$image_tag" -c 'import logging; logging.disable(logging.CRITICAL); from celery_app import celery; celery.loader.import_default_modules(); task="app.tasks.notifications.send_notification_task"; assert task in celery.tasks; schedule=celery.conf.beat_schedule; assert "telegram-delivery-dispatch" in schedule and "telegram-delivery-recovery" in schedule; print("Celery import and dispatch schedule smoke: PASS; registered task count:", len(celery.tasks))'
}

if "${DOCKER[@]}" image inspect "$image_tag" >/dev/null 2>&1; then
    existing_id="$("${DOCKER[@]}" image inspect --format '{{.Id}}' "$image_tag")"
    existing_base="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.base-image-id" }}' "$image_tag")"
    existing_base_revision="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.base-revision" }}' "$image_tag")"
    existing_source="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.source-revision" }}' "$image_tag")"
    existing_files="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.files" }}' "$image_tag")"
    existing_overlay="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.sha256" }}' "$image_tag")"
    existing_dispatch="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.telegram-delivery-disabled" }}' "$image_tag")"
    if [[ "$existing_base" != "$base_image_id" || "$existing_base_revision" != "$base_revision" ||
        "$existing_source" != "$SOURCE_REVISION" || "$existing_files" != "$OVERLAY_FILES" ||
        "$existing_overlay" != "$overlay_sha256" || "$existing_dispatch" != "$dispatch_disabled" ]]; then
        echo "Existing candidate tag has different source or base identity; refusing to retag." >&2
        exit 1
    fi
    [[ "$existing_id" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "Existing candidate image ID is invalid." >&2; exit 1; }
    verify_runtime_config
    verify_base_layers
    verify_overlay_files
    smoke_candidate
    printf 'Worker overlay candidate already exists: %s (%s)\n' "$image_tag" "$existing_id"
    exit 0
fi

"${DOCKER[@]}" buildx build \
    --network=none --pull=false --load \
    --tag "$image_tag" \
    --build-arg "BASE_IMAGE=$base_image" \
    --build-arg "BASE_IMAGE_ID=$base_image_id" \
    --build-arg "BASE_REVISION=$base_revision" \
    --build-arg "SOURCE_REVISION=$SOURCE_REVISION" \
    --build-arg "OVERLAY_SHA256=$overlay_sha256" \
    --build-arg "OVERLAY_FILES=$OVERLAY_FILES" \
    --build-arg "TELEGRAM_DELIVERY_DISABLED=$dispatch_disabled" \
    --file "$BUILD_CONTEXT/$DOCKERFILE_PATH" \
    "$BUILD_CONTEXT"

candidate_id="$("${DOCKER[@]}" image inspect --format '{{.Id}}' "$image_tag")"
candidate_base="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.base-image-id" }}' "$image_tag")"
candidate_base_revision="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.base-revision" }}' "$image_tag")"
candidate_source="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.source-revision" }}' "$image_tag")"
candidate_files="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.files" }}' "$image_tag")"
candidate_overlay="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.sha256" }}' "$image_tag")"
candidate_dispatch="$("${DOCKER[@]}" image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.telegram-delivery-disabled" }}' "$image_tag")"
if [[ ! "$candidate_id" =~ ^sha256:[0-9a-f]{64}$ ||
    "$candidate_base" != "$base_image_id" || "$candidate_base_revision" != "$base_revision" ||
    "$candidate_source" != "$SOURCE_REVISION" || "$candidate_files" != "$OVERLAY_FILES" ||
    "$candidate_overlay" != "$overlay_sha256" || "$candidate_dispatch" != "$dispatch_disabled" ]]; then
    echo "Built Worker image provenance did not match the verified source and base." >&2
    exit 1
fi

verify_runtime_config
verify_base_layers
verify_overlay_files
smoke_candidate

printf 'Worker overlay candidate built: %s\nImage ID: %s\nBase revision label: %s\nBase image ID: %s\nOverlay source: %s\nOverlay SHA-256: %s\nRunning poller image: %s (%s)\nRunning poller source SHA-256: %s\n' \
    "$image_tag" "$candidate_id" "$base_revision" "$base_image_id" "$SOURCE_REVISION" "$overlay_sha256" \
    "$poller_image" "$POLLER_CONTAINER" "$running_poller_sha"
