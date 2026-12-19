#!/usr/bin/env bash
set -euo pipefail

# BooStudy blue-green deploy helper.
#
# Expected server layout:
#   /opt/boostudy
#   /opt/boostudy/docker-compose.bluegreen.yml
#   /etc/nginx/snippets/boostudy-active-upstream.conf
#
# Usage:
#   scripts/deploy_blue_green.sh prepare
#   scripts/deploy_blue_green.sh promote
#   scripts/deploy_blue_green.sh deploy
#   scripts/deploy_blue_green.sh status
#   scripts/deploy_blue_green.sh rollback
#   scripts/deploy_blue_green.sh self-check
#   scripts/deploy_blue_green.sh background-self-check
#
# Prepare builds and starts the inactive slot without changing traffic. Promote
# revalidates the prepared commit, image IDs, active slot, and readiness before
# switching traffic. Rollback never downgrades the database.

APP_DIR="${APP_DIR:-/opt/boostudy-release}"
ENV_FILE="${ENV_FILE:-/opt/boostudy/.env}"
BRANCH="${BRANCH:-}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.bluegreen.yml}"
COMPOSE_OVERRIDE_FILE="${COMPOSE_OVERRIDE_FILE:-/opt/docker-compose.r-a091-runtime.override.yml}"
COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-boostudy}"
PRODUCTION_RUNTIME_NETWORK="${PRODUCTION_RUNTIME_NETWORK:-${COMPOSE_PROJECT_NAME}_production_runtime}"
BACKGROUND_COMPOSE_FILE="${BACKGROUND_COMPOSE_FILE:-/opt/boostudy-infra/deploy/migration/docker-compose.background.hosted.yml}"
STATE_DIR="${STATE_DIR:-/opt/boostudy/.deploy}"
BACKGROUND_OVERRIDE_FILE="${BACKGROUND_OVERRIDE_FILE:-$STATE_DIR/background-image-override.yml}"
ACTIVE_FILE="${ACTIVE_FILE:-$STATE_DIR/active_color}"
RELEASE_LOCK_FILE="${RELEASE_LOCK_FILE:-/run/lock/boostudy-release.lock}"
NGINX_UPSTREAM_FILE="${NGINX_UPSTREAM_FILE:-/etc/nginx/snippets/boostudy-active-upstream.conf}"
NGINX_TEST_CMD="${NGINX_TEST_CMD:-nginx -t}"
NGINX_RELOAD_CMD="${NGINX_RELOAD_CMD:-nginx -s reload}"
BLUE_PORT="${BLUE_PORT:-8001}"
GREEN_PORT="${GREEN_PORT:-8002}"
DRAIN_SECONDS="${DRAIN_SECONDS:-90}"
STOP_OLD_AFTER_DRAIN="${STOP_OLD_AFTER_DRAIN:-0}"
RUN_MIGRATIONS="${RUN_MIGRATIONS:-0}"
EXPECTED_COMMIT_SHA="${EXPECTED_COMMIT_SHA:-}"
PREPARED_FILE="${PREPARED_FILE:-$STATE_DIR/prepared_release}"
PREPARED_RUNTIME_FILE="${PREPARED_RUNTIME_FILE:-$STATE_DIR/prepared_runtime_snapshot}"
PREPARED_BACKGROUND_FILE="${PREPARED_BACKGROUND_FILE:-$STATE_DIR/prepared_background_release}"
PREPARED_STAGED_FILE="${PREPARED_STAGED_FILE:-$STATE_DIR/prepared_staged_release}"
PREPARED_POLLER_FILE="${PREPARED_POLLER_FILE:-$STATE_DIR/prepared_poller_transition.json}"
LAST_POLLER_FILE="${LAST_POLLER_FILE:-$STATE_DIR/last_poller_transition.json}"
PENDING_POLLER_FILE="${PENDING_POLLER_FILE:-$STATE_DIR/pending_poller_transition}"
WEB_ONLY_VALIDATOR="${WEB_ONLY_VALIDATOR:-/usr/local/sbin/boostudy-validate-web-only}"
REQUIRE_STAGED="${REQUIRE_STAGED:-0}"
LAST_BACKGROUND_FILE="${LAST_BACKGROUND_FILE:-$STATE_DIR/last_background_transition}"
DEPLOYMENT_MANIFEST_DIR="${DEPLOYMENT_MANIFEST_DIR:-$STATE_DIR/manifests}"
SANDBOX_IMAGE_TAG="${SANDBOX_IMAGE_TAG:-boostudy-python-sandbox-controller:2026-12-a01-v1}"
PREPARED_COMMIT=""
PREPARED_CURRENT=""
PREPARED_TARGET=""
PREPARED_WEB_IMAGE=""
PREPARED_SANDBOX_IMAGE=""
PREPARED_BACKGROUND_TAG=""
PREPARED_BACKGROUND_ID=""
PREPARED_BACKGROUND_BASE_TAG=""
PREPARED_BACKGROUND_BASE_ID=""
PREPARED_POLLER_ID=""
PREPARED_POLLER_IMAGE_ID=""
PREPARED_POLLER_CHANGED=0
BACKGROUND_RELEASE_REQUIRED=0
DEPLOYMENT_ID=""
MATH_IMPORT_FIRST6_SHA256="${MATH_IMPORT_FIRST6_SHA256:-}"
MATH_IMPORT_ARTICLES_07_12_SHA256="${MATH_IMPORT_ARTICLES_07_12_SHA256:-}"
operation="${1:-deploy}"
LIFECYCLE_STARTED=0
LIFECYCLE_SHA=""
if [[ "$operation" =~ ^(prepare|promote|deploy)$ ]]; then
    [[ "$RUN_MIGRATIONS" == 0 ]] || { echo "Unqualified database migrations are disabled." >&2; exit 2; }
    REQUIRE_STAGED=1
fi

lifecycle_mark() {
    python3 "$APP_DIR/scripts/release_lifecycle.py" --sha "$1" "$2" "${@:3}" >/dev/null
}

lifecycle_exit() {
    local code=$?
    trap - EXIT
    if [[ "$code" != 0 && "$LIFECYCLE_STARTED" == 1 ]]; then
        lifecycle_mark "$LIFECYCLE_SHA" FAILED --reason production-workflow-failed || true
    fi
    exit "$code"
}
if [[ "$operation" == "deploy" && ! -t 0 ]]; then
    deploy_input="$(cat)"
    if [[ -n "$deploy_input" ]]; then
        if [[ -n "$MATH_IMPORT_FIRST6_SHA256" || -n "$MATH_IMPORT_ARTICLES_07_12_SHA256" ]]; then
            echo "Do not combine theory package hashes in the environment and on standard input." >&2
            exit 2
        fi
        mapfile -t deploy_input_lines <<< "$deploy_input"
        if [[ "${#deploy_input_lines[@]}" -ne 2 ||
            ! "${deploy_input_lines[0]}" =~ ^[a-f0-9]{64}$ ||
            ! "${deploy_input_lines[1]}" =~ ^[a-f0-9]{64}$ ]]; then
            echo "Expected exactly two validated theory package SHA-256 values on stdin." >&2
            exit 2
        fi
        MATH_IMPORT_FIRST6_SHA256="${deploy_input_lines[0]}"
        MATH_IMPORT_ARTICLES_07_12_SHA256="${deploy_input_lines[1]}"
    fi
fi
if [[ -n "$MATH_IMPORT_FIRST6_SHA256" || -n "$MATH_IMPORT_ARTICLES_07_12_SHA256" ]]; then
    if [[ "$operation" != "deploy" || ! "$MATH_IMPORT_FIRST6_SHA256" =~ ^[a-f0-9]{64}$ ||
        ! "$MATH_IMPORT_ARTICLES_07_12_SHA256" =~ ^[a-f0-9]{64}$ ]]; then
        echo "Theory package import requires deploy and exactly two valid SHA-256 values." >&2
        exit 2
    fi
fi

cd "$APP_DIR"
if [[ -z "$BRANCH" ]]; then
    BRANCH="$(git branch --show-current)"
    BRANCH="${BRANCH:-main}"
fi
if [[ "$operation" != "status" ]]; then
    mkdir -p "$STATE_DIR"
fi

compose() {
    local -a compose_args=(--project-name "$COMPOSE_PROJECT_NAME")
    if [[ -f "$ENV_FILE" ]]; then
        compose_args+=(--env-file "$ENV_FILE")
    else
        echo "Required private Compose environment file is missing: $ENV_FILE" >&2
        return 2
    fi
    compose_args+=(-f "$COMPOSE_FILE")
    if [[ -n "$COMPOSE_OVERRIDE_FILE" ]]; then
        compose_args+=(-f "$COMPOSE_OVERRIDE_FILE")
    fi
    docker compose "${compose_args[@]}" "$@"
}

ensure_production_runtime_network() {
    local color="$1" container_name="boostudy_web_${1}" attached_networks
    if [[ ! "$color" =~ ^(blue|green)$ ]]; then
        echo "Invalid web slot for runtime network attachment: $color" >&2
        return 2
    fi
    if ! docker network inspect "$PRODUCTION_RUNTIME_NETWORK" >/dev/null 2>&1; then
        echo "Required production runtime network is missing: $PRODUCTION_RUNTIME_NETWORK" >&2
        return 1
    fi
    if ! docker inspect "$container_name" >/dev/null 2>&1; then
        echo "Target web container is missing: $container_name" >&2
        return 1
    fi

    attached_networks="$(docker inspect --format '{{range $name, $network := .NetworkSettings.Networks}}{{println $name}}{{end}}' "$container_name")"
    if ! grep -Fxq -- "$PRODUCTION_RUNTIME_NETWORK" <<<"$attached_networks"; then
        docker network connect "$PRODUCTION_RUNTIME_NETWORK" "$container_name"
    fi

    attached_networks="$(docker inspect --format '{{range $name, $network := .NetworkSettings.Networks}}{{println $name}}{{end}}' "$container_name")"
    if ! grep -Fxq -- "$PRODUCTION_RUNTIME_NETWORK" <<<"$attached_networks"; then
        echo "Could not attach $container_name to $PRODUCTION_RUNTIME_NETWORK." >&2
        return 1
    fi
    echo "$container_name attached to $PRODUCTION_RUNTIME_NETWORK"
}

verify_public_sandbox() {
    python3 /opt/boostudy-infra/scripts/ops/verify_public_sandbox.py \
        --sha "$EXPECTED_COMMIT_SHA" --lock-fd "$RELEASE_LOCK_FD"
}

acquire_release_lock() {
    if ! command -v flock >/dev/null 2>&1; then
        echo "Deployment stopped: util-linux flock is required for release serialization." >&2
        return 2
    fi

    if [[ -n "${BOOSTUDY_RELEASE_LOCK_FD:-}" ]]; then
        local expected_target inherited_target
        RELEASE_LOCK_FD="$BOOSTUDY_RELEASE_LOCK_FD"
        if [[ ! "$RELEASE_LOCK_FD" =~ ^[0-9]+$ || ! -e "/proc/$$/fd/$RELEASE_LOCK_FD" ]]; then
            echo "Invalid inherited release lock descriptor." >&2
            return 75
        fi
        inherited_target="$(readlink "/proc/$$/fd/$RELEASE_LOCK_FD")"
        expected_target="$(readlink -m "$RELEASE_LOCK_FILE")"
        if [[ "$inherited_target" != "$expected_target" ]]; then
            echo "Inherited descriptor does not refer to the global release lock." >&2
            return 75
        fi
    else
        local previous_umask
        previous_umask="$(umask)"
        umask 077
        exec 9>>"$RELEASE_LOCK_FILE"
        umask "$previous_umask"
        chmod 600 "$RELEASE_LOCK_FILE"
        RELEASE_LOCK_FD=9
    fi

    if ! flock -n "$RELEASE_LOCK_FD"; then
        echo "Another production operation holds $RELEASE_LOCK_FILE; refusing to run concurrently." >&2
        return 75
    fi

    echo "Acquired release lock: $RELEASE_LOCK_FILE"
}

ensure_clean_worktree() {
    if ! git diff --quiet || ! git diff --cached --quiet || [[ -n "$(git ls-files --others --exclude-standard)" ]]; then
        echo "Deployment stopped: the server checkout contains local changes or untracked files." >&2
        echo "Commit them to the release branch or move them outside $APP_DIR, then run deploy again." >&2
        return 1
    fi
}

verify_redis_log_redaction() {
    python3 - "$APP_DIR" "$1" "$2" <<'PY'
import subprocess
import sys

root, previous, candidate = sys.argv[1:]
def source(revision):
    return subprocess.check_output(["git", "-C", root, "show", f"{revision}:app/__init__.py"])

before = b'logger.info("SocketIO configured with Redis message queue on %s (channel: %s)", redis_url, socketio_kwargs["channel"])'
after = b'logger.info("SocketIO configured with Redis message queue (channel: %s)", socketio_kwargs["channel"])'
old, new = source(previous), source(candidate)
if old.count(before) != 1 or old.replace(before, after) != new:
    raise SystemExit(1)
PY
}

verify_runtime_release() {
    local active_service active_container active_revision changed_files runtime_changes path unqualified poller_preparation web_contract
    BACKGROUND_RELEASE_REQUIRED=0
    PREPARED_POLLER_CHANGED=0
    rm -f "$PREPARED_POLLER_FILE"
    active_service="$(service_for_color "$(active_color)")"
    active_container="$(compose ps -q "$active_service")"
    if [[ -z "$active_container" ]]; then
        echo "Cannot verify the active web source revision; refusing the release." >&2
        return 1
    fi
    active_revision="$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$active_container")"
    if [[ ! "$active_revision" =~ ^[0-9a-f]{40}$ ]]; then
        echo "Active web image has no verified source revision; refusing the release." >&2
        return 1
    fi
    if ! git cat-file -e "$active_revision^{commit}" 2>/dev/null; then
        echo "Active web revision is not present in the release checkout history; refusing the release." >&2
        return 1
    fi
    changed_files="$(git diff --name-only "$active_revision" HEAD)"
    runtime_changes="$(printf '%s\n' "$changed_files" | grep -E '^(app/|core/|migrations/|ops/compose/production/telegram-dispatch-policy$|celery_app\.py$|wsgi\.py$|config\.py$|requirements[^/]*\.txt$|Dockerfile[^/]*$|docker-compose[^/]*\.ya?ml$|pyproject\.toml$|setup\.py$|alembic\.ini$)' || true)"
    if [[ -n "$runtime_changes" ]]; then
        unqualified=""
        while IFS= read -r path; do
            case "$path" in
                requirements-deploy-tests.txt)
                    # This legacy root path was moved under tests/ and is never installed at runtime.
                    ;;
                app/utils/schema_contract.py)
                    ;;
                app/__init__.py)
                    if verify_redis_log_redaction "$active_revision" HEAD; then
                        BACKGROUND_RELEASE_REQUIRED=1
                    else
                        unqualified+="${path}"$'\n'
                    fi
                    ;;
                app/lessons/lesson_socket.py|app/runtime_state.py|app/sandbox_worker_entrypoint.py|app/tasks/notifications.py|app/tasks/telegram_daily_digest.py|app/tasks/telegram_deadlines.py|app/tasks/telegram_dispatch.py|app/tasks/telegram_lesson_reminders.py|app/telegram/notifications.py|app/telegram/user_notify.py|app/telegram/polling.py|celery_app.py|ops/compose/production/telegram-dispatch-policy|migrations/versions/*.py)
                    BACKGROUND_RELEASE_REQUIRED=1
                    ;;
                *)
                    unqualified+="${path}"$'\n'
                    ;;
            esac
        done <<< "$runtime_changes"
        if [[ -n "$unqualified" ]]; then
            if [[ "$REQUIRE_STAGED" == 1 ]]; then
                web_contract="$(python3 "$WEB_ONLY_VALIDATOR" --repo "$APP_DIR" \
                    --base "$active_revision" --sha "$EXPECTED_COMMIT_SHA")" || return 1
                if [[ "$web_contract" == null || -z "$web_contract" ]]; then
                    echo "Runtime changes have no reviewed Web-only contract." >&2
                    return 1
                fi
            else
                echo "Release contains runtime changes outside the qualified coordinated bundle." >&2
                printf '%s' "$unqualified" >&2
                return 1
            fi
        fi
        if [[ "$BACKGROUND_RELEASE_REQUIRED" == "1" ]]; then
            [[ -f "$BACKGROUND_COMPOSE_FILE" ]] || {
                echo "Production background Compose file is missing; refusing the coordinated release." >&2
                return 1
            }
            [[ -x "$APP_DIR/scripts/build_celery_worker_overlay.sh" ]] || {
                echo "Provenance-preserving Worker overlay builder is missing or not executable." >&2
                return 1
            }
            poller_preparation="$(python3 "$APP_DIR/scripts/telegram_poller_transition.py" prepare \
                --state "$PREPARED_POLLER_FILE" --sha "$EXPECTED_COMMIT_SHA")" || return 1
            case "$poller_preparation" in
                UNCHANGED)
                    "$APP_DIR/scripts/build_celery_worker_overlay.sh" "$EXPECTED_COMMIT_SHA"
                    ;;
                PREPARED)
                    PREPARED_POLLER_CHANGED=1
                    ORISTERA_QUALIFIED_POLLER_TAG="boostudy-telegram-poller:r-a09.2-${EXPECTED_COMMIT_SHA:0:12}" \
                        "$APP_DIR/scripts/build_celery_worker_overlay.sh" "$EXPECTED_COMMIT_SHA"
                    ;;
                *) echo "Invalid poller preparation result." >&2; return 1 ;;
            esac
            PREPARED_BACKGROUND_TAG="boostudy-celery-worker:r-a09.2-overlay-${EXPECTED_COMMIT_SHA:0:12}"
            PREPARED_BACKGROUND_ID="$(docker image inspect --format '{{.Id}}' "$PREPARED_BACKGROUND_TAG")"
            PREPARED_BACKGROUND_BASE_ID="$(docker inspect --format '{{.Image}}' boostudy-a01-worker-celery-worker-1)"
            PREPARED_BACKGROUND_BASE_TAG="$(docker inspect --format '{{.Config.Image}}' boostudy-a01-worker-celery-worker-1)"
            PREPARED_POLLER_ID="$(docker inspect --format '{{.Id}}' boostudy-telegram-poller-1)"
            PREPARED_POLLER_IMAGE_ID="$(docker inspect --format '{{.Image}}' boostudy-telegram-poller-1)"
            if [[ ! "$PREPARED_BACKGROUND_ID" =~ ^sha256:[0-9a-f]{64}$ ||
                ! "$PREPARED_BACKGROUND_BASE_ID" =~ ^sha256:[0-9a-f]{64}$ ||
                ! "$PREPARED_POLLER_ID" =~ ^[0-9a-f]{64}$ ||
                ! "$PREPARED_POLLER_IMAGE_ID" =~ ^sha256:[0-9a-f]{64}$ ||
                "$(docker image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.base-image-id" }}' "$PREPARED_BACKGROUND_TAG")" != "$PREPARED_BACKGROUND_BASE_ID" ||
                "$(docker image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.source-revision" }}' "$PREPARED_BACKGROUND_TAG")" != "$EXPECTED_COMMIT_SHA" ]]; then
                echo "Coordinated Worker candidate identity could not be verified." >&2
                return 1
            fi
            echo "Coordinated runtime release qualified; Worker/Beat and Poller identities are pinned."
        else
            echo "Allowing the audited Web-only schema-readiness change; task and background runtime paths are unchanged."
        fi
    fi
}

active_color() {
    if [[ -f "$ACTIVE_FILE" ]]; then
        tr -d '[:space:]' < "$ACTIVE_FILE"
    else
        echo "blue"
    fi
}

opposite_color() {
    case "${1:-$(active_color)}" in
        blue) echo "green" ;;
        green) echo "blue" ;;
        *) echo "blue" ;;
    esac
}

port_for_color() {
    case "$1" in
        blue) echo "$BLUE_PORT" ;;
        green) echo "$GREEN_PORT" ;;
        *) echo "Unknown color: $1" >&2; exit 2 ;;
    esac
}

service_for_color() {
    echo "web_$1"
}

wait_ready() {
    local color="$1"
    local port
    port="$(port_for_color "$color")"
    local url="http://127.0.0.1:${port}/ready"
    local response_file="/tmp/boostudy-ready-${color}.json"
    echo "Waiting for $color readiness at $url"
    for attempt in $(seq 1 60); do
        local code
        code="$(curl -sS -o "$response_file" -w '%{http_code}' --max-time 5 "$url" || true)"
        if [[ "$code" == "200" ]]; then
            echo "$color is ready"
            return 0
        fi
        echo "Readiness attempt $attempt failed with HTTP $code"
        if [[ -s "$response_file" ]]; then
            sed -n '1,8p' "$response_file"
        fi
        sleep 2
    done
    echo "$color did not become ready" >&2
    return 1
}

smoke_prepared() {
    load_prepared_state
    local port path code
    port="$(port_for_color "$PREPARED_TARGET")"
    for path in /health /ready; do
        code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 \
            -H 'Host: boostudy.ru' "http://127.0.0.1:${port}${path}" || true)"
        if [[ "$code" != "200" ]]; then
            echo "Prepared $PREPARED_TARGET smoke check failed for $path with HTTP ${code:-ERR}; traffic was not switched." >&2
            return 1
        fi
        echo "Prepared $PREPARED_TARGET smoke check passed: $path (HTTP 200)"
    done
}

write_nginx_upstream() {
    local color="$1"
    local port
    local nginx_dir staged previous active_tmp
    port="$(port_for_color "$color")"
    nginx_dir="$(dirname "$NGINX_UPSTREAM_FILE")"
    if [[ ! -f "$NGINX_UPSTREAM_FILE" ]]; then
        echo "Active Nginx upstream file is missing: $NGINX_UPSTREAM_FILE" >&2
        return 1
    fi
    staged="$(mktemp "$nginx_dir/.boostudy-upstream.new.XXXXXX")"
    previous="$(mktemp "$nginx_dir/.boostudy-upstream.previous.XXXXXX")"
    active_tmp="$(mktemp "$STATE_DIR/.active-color.XXXXXX")"
    cp -p "$NGINX_UPSTREAM_FILE" "$previous"
    printf 'proxy_pass http://127.0.0.1:%s;\n' "$port" > "$staged"
    chmod --reference="$NGINX_UPSTREAM_FILE" "$staged"
    mv -f "$staged" "$NGINX_UPSTREAM_FILE"
    if ! $NGINX_TEST_CMD; then
        mv -f "$previous" "$NGINX_UPSTREAM_FILE"
        rm -f "$active_tmp"
        echo "Nginx validation failed; the prior upstream file was restored." >&2
        return 1
    fi
    if ! $NGINX_RELOAD_CMD; then
        mv -f "$previous" "$NGINX_UPSTREAM_FILE"
        $NGINX_TEST_CMD || true
        $NGINX_RELOAD_CMD || true
        rm -f "$active_tmp"
        echo "Nginx reload failed; the prior upstream file was restored." >&2
        return 1
    fi
    rm -f "$previous"
    printf '%s\n' "$color" > "$active_tmp"
    chmod 0600 "$active_tmp"
    mv -f "$active_tmp" "$ACTIVE_FILE"
    echo "Traffic switched to $color on port $port"
}

image_id_for_service() {
    local service="$1"
    local container_id
    container_id="$(compose ps -q "$service")"
    if [[ -z "$container_id" ]]; then
        echo "No container is running for $service." >&2
        return 1
    fi
    docker inspect --format '{{.Image}}' "$container_id"
}

verify_slot_container() {
    local color="$1" expected_id="${2:-}" container_id image_id revision state health
    container_id="boostudy_web_${color}"
    if ! docker inspect "$container_id" >/dev/null 2>&1; then
        echo "Rollback candidate $color is absent; refusing to recreate it." >&2
        return 1
    fi
    state="$(docker inspect --format '{{.State.Status}}' "$container_id")"
    health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$container_id")"
    image_id="$(docker inspect --format '{{.Image}}' "$container_id")"
    revision="$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$container_id")"
    if [[ "$state" != "running" || "$health" != "healthy" ||
        ! "$revision" =~ ^[0-9a-f]{40}$ ||
        ! "$image_id" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "Rollback candidate $color is not a healthy, revision-pinned running container." >&2
        return 1
    fi
    if [[ -n "$expected_id" && "$image_id" != "$expected_id" ]]; then
        echo "Rollback candidate $color changed during verification; refusing to switch." >&2
        return 1
    fi
    printf '%s|%s|%s\n' "$container_id" "$image_id" "$revision"
}

verify_singleton_runtime() {
    local name running service instance_ids instance_count postgres_count
    for name in \
        boostudy-db-1 \
        boostudy-redis-1 \
        boostudy-a01-worker-celery-worker-1 \
        boostudy-celery-beat-1 \
        boostudy-telegram-poller-1; do
        running="$(docker inspect --format '{{.State.Running}}' "$name" 2>/dev/null || true)"
        if [[ "$running" != "true" ]]; then
            echo "Required singleton $name is absent or not running; refusing to prepare a release." >&2
            return 1
        fi
    done
    for service in db redis celery-worker celery-beat telegram-poller; do
        instance_ids="$(docker ps \
            --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
            --filter "label=com.docker.compose.service=$service" \
            --format '{{.ID}}')"
        instance_count="$(printf '%s\n' "$instance_ids" | sed '/^[[:space:]]*$/d' | wc -l)"
        if [[ "$instance_count" -ne 1 ]]; then
            echo "Required singleton Compose service $service has $instance_count running instances; refusing release." >&2
            return 1
        fi
    done
    postgres_count=0
    while IFS= read -r name; do
        [[ -n "$name" ]] || continue
        if docker inspect --format '{{.Config.Image}}' "$name" | grep -Eq '^postgres:'; then
            postgres_count=$((postgres_count + 1))
        fi
    done < <(docker ps --quiet)
    if [[ "$postgres_count" -ne 1 ]]; then
        echo "Expected exactly one running PostgreSQL container on target; found $postgres_count." >&2
        return 1
    fi
}

runtime_snapshot_json() {
    local name details
    local -a rows=()
    for name in \
        boostudy-db-1 \
        boostudy-redis-1 \
        boostudy-a01-worker-celery-worker-1 \
        boostudy-celery-beat-1 \
        boostudy-telegram-poller-1; do
        details="$(docker inspect --format '{{.Id}}|{{.Image}}|{{.Config.Image}}|{{index .Config.Labels "org.opencontainers.image.revision"}}|{{.State.Status}}' "$name" 2>/dev/null || true)"
        rows+=("$name|$details")
    done
    printf '%s\n' "${rows[@]}" | python3 -c '
import json,sys
result={}
for line in sys.stdin:
    parts=line.rstrip("\n").split("|")
    name=parts[0]
    values=parts[1:]
    revision=values[3] if len(values)>3 and values[3] not in ("", "<no value>") else None
    result[name]={"container_id":values[0] if len(values)>0 and values[0] else None,
                  "image_id":values[1] if len(values)>1 and values[1] else None,
                  "image":values[2] if len(values)>2 and values[2] else None,
                  "revision":revision,
                  "state":values[4] if len(values)>4 and values[4] else "missing"}
print(json.dumps(result,sort_keys=True))'
}

write_prepared_runtime_snapshot() {
    local tmp
    tmp="$(mktemp "$STATE_DIR/.prepared-runtime.XXXXXX")"
    runtime_snapshot_json > "$tmp"
    chmod 0600 "$tmp"
    mv -f "$tmp" "$PREPARED_RUNTIME_FILE"
}

verify_prepared_runtime_unchanged() {
    local expected_runtime current_runtime
    if [[ ! -f "$PREPARED_RUNTIME_FILE" ]]; then
        echo "Prepared background-runtime snapshot is missing; refusing promotion." >&2
        return 1
    fi
    expected_runtime="$(cat "$PREPARED_RUNTIME_FILE")"
    current_runtime="$(runtime_snapshot_json)"
    if [[ "$current_runtime" != "$expected_runtime" ]]; then
        echo "PostgreSQL, Redis, Worker, Beat, or Poller changed after prepare; refusing promotion." >&2
        echo "Prepare a new complete release bundle after the runtime is stable." >&2
        return 1
    fi
}

background_compose() {
    docker compose --project-directory "$(dirname "$BACKGROUND_COMPOSE_FILE")" \
        --project-name "$COMPOSE_PROJECT_NAME" \
        -f "$BACKGROUND_COMPOSE_FILE" -f "$BACKGROUND_OVERRIDE_FILE" "$@"
}

background_compose_timeout() {
    local duration="$1"
    shift
    timeout "$duration" docker compose --project-directory "$(dirname "$BACKGROUND_COMPOSE_FILE")" \
        --project-name "$COMPOSE_PROJECT_NAME" \
        -f "$BACKGROUND_COMPOSE_FILE" -f "$BACKGROUND_OVERRIDE_FILE" "$@"
}

write_background_override() {
    local image_tag="$1" dispatch_disabled="$2" tmp
    if [[ ! "$image_tag" =~ ^boostudy-celery-worker:[A-Za-z0-9._-]+$ ]]; then
        echo "Invalid background image tag; refusing to write Compose override." >&2
        return 1
    fi
    [[ "$dispatch_disabled" == 0 || "$dispatch_disabled" == 1 ]] || return 1
    tmp="$(mktemp "$STATE_DIR/.background-override.XXXXXX")"
    cat > "$tmp" <<EOF
services:
  celery-worker:
    image: $image_tag
  celery-beat:
    image: $image_tag
    environment:
      TELEGRAM_DELIVERY_DISABLED: "$dispatch_disabled"
EOF
    chmod 0600 "$tmp"
    mv -f "$tmp" "$BACKGROUND_OVERRIDE_FILE"
}

verify_background_runtime_image() {
    local expected_image_id="$1" worker_state beat_state worker_running beat_running worker_state_image beat_state_image
    local worker_count beat_count ping_output
    worker_state="$(docker inspect --format '{{.State.Status}}|{{.Image}}' boostudy-a01-worker-celery-worker-1 2>/dev/null || true)"
    beat_state="$(docker inspect --format '{{.State.Status}}|{{.Image}}' boostudy-celery-beat-1 2>/dev/null || true)"
    IFS='|' read -r worker_running worker_state_image <<< "$worker_state"
    IFS='|' read -r beat_running beat_state_image <<< "$beat_state"
    [[ "$worker_running" == running && "$beat_running" == running &&
        "$worker_state_image" == "$expected_image_id" && "$beat_state_image" == "$expected_image_id" ]] || return 1

    worker_count="$(docker ps --filter label=com.docker.compose.project="$COMPOSE_PROJECT_NAME" \
        --filter label=com.docker.compose.service=celery-worker --format '{{.Names}}' | wc -l)"
    beat_count="$(docker ps --filter label=com.docker.compose.project="$COMPOSE_PROJECT_NAME" \
        --filter label=com.docker.compose.service=celery-beat --format '{{.Names}}' | wc -l)"
    [[ "$worker_count" -eq 1 && "$beat_count" -eq 1 ]] || return 1

    if ! docker exec boostudy-celery-beat-1 sh -c 'tr "\\000" " " </proc/1/cmdline | grep -Eq "celery.*beat"'; then
        return 1
    fi
    ping_output="$(timeout 20s docker exec boostudy-a01-worker-celery-worker-1 \
        celery -A celery_app.celery inspect ping --timeout=5 2>&1 || true)"
    printf '%s' "$ping_output" | grep -qi pong
}

wait_background_runtime_image() {
    local expected_image_id="$1" attempt
    for attempt in $(seq 1 60); do
        if verify_background_runtime_image "$expected_image_id"; then
            return 0
        fi
        sleep 2
    done
    echo "Worker/Beat did not become healthy on the prepared image." >&2
    return 1
}

verify_no_active_lessons() {
    local lessons leases
    if ! lessons="$(docker exec boostudy-db-1 sh -c 'exec psql -X -v ON_ERROR_STOP=1 -At -U "$POSTGRES_USER" -d boostudy_prod -c "$1"' sh "SELECT count(*) FROM public.\"Lessons\" WHERE status IN ('in_progress','started')")"; then
        echo "Could not verify active production lessons; refusing the background transition." >&2
        return 1
    fi
    [[ "$lessons" == 0 ]] || { echo "Active lessons exist; refusing the background transition." >&2; return 1; }
    [[ "$(docker exec boostudy-redis-1 redis-cli ping)" == PONG ]] || return 1
    leases="$(docker exec boostudy-redis-1 redis-cli --scan --pattern 'boostudy:conn_lease:*')" || return 1
    [[ -z "$leases" ]] || { echo "Active lesson connections exist; refusing the background transition." >&2; return 1; }
    if ! python3 - "$APP_DIR/scripts/ops/production_telemetry_snapshot.py" <<'PY'
import runpy, sys
probe = runpy.run_path(sys.argv[1])["livekit_metrics"]()
if probe.get("status") != "HEALTHY" or probe.get("active_rooms") != 0:
    raise SystemExit("LiveKit rooms are active or cannot be verified.")
PY
    then
        echo "Could not establish an idle LiveKit window; refusing the background transition." >&2
        return 1
    fi
}

verify_background_rehearsal_quiescent() {
    local worker="$1" action output
    for action in active reserved scheduled; do
        if ! output="$(timeout 20s docker exec "$worker" \
            celery -A celery_app.celery inspect "$action" --timeout=5 --json 2>/dev/null)"; then
            echo "Could not verify an empty Celery $action set; refusing the live Worker/Beat rehearsal." >&2
            return 1
        fi
        if ! python3 -c '
import json,sys
try:
    payload=json.load(sys.stdin)
except Exception:
    raise SystemExit(2)
if not isinstance(payload,dict) or not payload:
    raise SystemExit(2)
if any(not isinstance(tasks,list) or tasks for tasks in payload.values()):
    raise SystemExit(1)
' <<<"$output"; then
            echo "Celery $action is nonempty or could not be parsed; refusing the live Worker/Beat rehearsal." >&2
            return 1
        fi
    done
    verify_no_active_lessons
}

verify_prepared_poller_unchanged() {
    local poller_id poller_image_id
    poller_id="$(docker inspect --format '{{.Id}}' boostudy-telegram-poller-1 2>/dev/null || true)"
    poller_image_id="$(docker inspect --format '{{.Image}}' boostudy-telegram-poller-1 2>/dev/null || true)"
    if [[ "$poller_id" != "$PREPARED_POLLER_ID" || "$poller_image_id" != "$PREPARED_POLLER_IMAGE_ID" ]]; then
        echo "Telegram poller changed after prepare; refusing to switch the coordinated bundle." >&2
        return 1
    fi
}

save_last_poller_transition() {
    local tmp
    [[ "$PREPARED_POLLER_CHANGED" == 1 ]] || return 0
    python3 "$APP_DIR/scripts/telegram_poller_transition.py" verify --state "$PREPARED_POLLER_FILE" \
        --sha "$PREPARED_COMMIT" --direction base >/dev/null || return 1
    tmp="$(mktemp "$STATE_DIR/.last-poller.XXXXXX")"
    install -m 0600 "$PREPARED_POLLER_FILE" "$tmp" || { rm -f "$tmp"; return 1; }
    mv -f "$tmp" "$LAST_POLLER_FILE"
}

save_pending_poller_transition() {
    local tmp old_image
    [[ "$PREPARED_POLLER_CHANGED" == 1 ]] || return 0
    old_image="$(docker inspect --format '{{.Image}}' "boostudy_web_$PREPARED_CURRENT")"
    [[ "$old_image" =~ ^sha256:[0-9a-f]{64}$ && "$PREPARED_WEB_IMAGE" =~ ^sha256:[0-9a-f]{64}$ ]] || return 1
    tmp="$(mktemp "$STATE_DIR/.pending-poller.XXXXXX")"
    printf '%s\n%s\n%s\n%s\n%s\n' "$PREPARED_COMMIT" "$PREPARED_CURRENT" "$old_image" \
        "$PREPARED_TARGET" "$PREPARED_WEB_IMAGE" > "$tmp"
    chmod 0600 "$tmp"
    mv -f "$tmp" "$PENDING_POLLER_FILE"
}

switch_prepared_poller() {
    local direction="$1" state="$2" identity
    identity="$(python3 "$APP_DIR/scripts/telegram_poller_transition.py" switch --state "$state" \
        --sha "$PREPARED_COMMIT" --direction "$direction")" || return 1
    [[ "$identity" =~ ^[0-9a-f]{64}$ ]] || return 1
    PREPARED_POLLER_ID="$identity"
}

apply_background_image() {
    local image_tag="$1" image_id="$2" mode="${3:-restore}" dispatch_disabled current_dispatch pending
    if [[ "$(docker image inspect --format '{{.Id}}' "$image_tag" 2>/dev/null || true)" != "$image_id" ]]; then
        echo "Background image tag no longer identifies the prepared image; refusing transition." >&2
        return 1
    fi
    verify_prepared_poller_unchanged || return 1
    dispatch_disabled="$(docker image inspect --format '{{ index .Config.Labels "io.oristera.worker-overlay.telegram-delivery-disabled" }}' "$image_tag")" || return 1
    if [[ "$dispatch_disabled" == "<no value>" || -z "$dispatch_disabled" ]]; then
        # Images preceding the policy were deployed with dispatch paused.
        dispatch_disabled=1
    fi
    [[ "$dispatch_disabled" == 0 || "$dispatch_disabled" == 1 ]] || return 1
    if [[ "$mode" == rehearsal ]]; then
        dispatch_disabled=1
    elif [[ "$mode" == promote && "$dispatch_disabled" == 0 ]]; then
        current_dispatch="$(docker exec boostudy-celery-beat-1 sh -c 'printf %s "${TELEGRAM_DELIVERY_DISABLED:-}"')" || return 1
        if [[ "$current_dispatch" == 1 || "$current_dispatch" == true || "$current_dispatch" == yes ]]; then
            pending="$(docker exec boostudy-db-1 sh -c 'exec psql -X -v ON_ERROR_STOP=1 -At -U "$POSTGRES_USER" -d boostudy_prod -c "$1"' sh "SELECT count(*) FROM public.\"TelegramDeliveries\" WHERE status IN ('pending','retry','processing')")" || return 1
            [[ "$pending" == 0 ]] || { echo "Existing Telegram deliveries require review before enabling dispatch." >&2; return 1; }
        elif [[ "$current_dispatch" != 0 && "$current_dispatch" != false && "$current_dispatch" != no && -n "$current_dispatch" ]]; then
            echo "Current Telegram dispatch state is unknown." >&2
            return 1
        fi
    fi
    write_background_override "$image_tag" "$dispatch_disabled" || return 1
    background_compose_timeout 30s config --quiet || return 1
    background_compose_timeout 180s up --no-deps --force-recreate --pull never -d celery-worker celery-beat || return 1
    wait_background_runtime_image "$image_id" || return 1
    docker exec boostudy-celery-beat-1 sh -c 'test "${TELEGRAM_DELIVERY_DISABLED:-}" = "$1"' sh "$dispatch_disabled" || return 1
    verify_prepared_poller_unchanged
}

restore_prepared_background() {
    if [[ "$BACKGROUND_RELEASE_REQUIRED" != "1" ]]; then
        return 0
    fi
    if [[ "$PREPARED_POLLER_CHANGED" == 1 ]]; then
        if ! switch_prepared_poller base "$PREPARED_POLLER_FILE"; then
            echo "CRITICAL: failed to restore the previous Telegram poller." >&2
            return 1
        fi
    fi
    if ! apply_background_image "$PREPARED_BACKGROUND_BASE_TAG" "$PREPARED_BACKGROUND_BASE_ID"; then
        echo "CRITICAL: failed to restore the previous Worker/Beat image." >&2
        return 1
    fi
    if [[ -f "$LAST_BACKGROUND_FILE" ]] &&
        [[ "$(head -n 1 "$LAST_BACKGROUND_FILE")" == "$PREPARED_COMMIT" ]]; then
        rm -f "$LAST_BACKGROUND_FILE"
    fi
    if [[ "$PREPARED_POLLER_CHANGED" == 1 ]]; then
        rm -f "$LAST_POLLER_FILE" "$PENDING_POLLER_FILE"
    fi
}

save_last_background_transition() {
    local tmp
    [[ "$BACKGROUND_RELEASE_REQUIRED" == "1" ]] || return 0
    tmp="$(mktemp "$STATE_DIR/.last-background.XXXXXX")"
    printf '%s\n%s\n%s\n%s\n%s\n%s\n%s\n' \
        "$PREPARED_COMMIT" "$PREPARED_BACKGROUND_TAG" "$PREPARED_BACKGROUND_ID" \
        "$PREPARED_BACKGROUND_BASE_TAG" "$PREPARED_BACKGROUND_BASE_ID" \
        "$PREPARED_POLLER_ID" "$PREPARED_POLLER_IMAGE_ID" > "$tmp"
    chmod 0600 "$tmp"
    mv -f "$tmp" "$LAST_BACKGROUND_FILE"
}

load_last_background_transition() {
    local values=()
    PREPARED_POLLER_CHANGED=0
    if [[ ! -f "$LAST_BACKGROUND_FILE" ]]; then
        BACKGROUND_RELEASE_REQUIRED=0
        return 0
    fi
    mapfile -t values < "$LAST_BACKGROUND_FILE"
    if [[ "${#values[@]}" -ne 7 ||
        ! "${values[0]}" =~ ^[0-9a-f]{40}$ ||
        ! "${values[1]}" =~ ^boostudy-celery-worker:r-a09\.2-overlay-[0-9a-f]{12}$ ||
        ! "${values[2]}" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "${values[3]}" =~ ^boostudy-celery-worker:[A-Za-z0-9._-]+$ ||
        ! "${values[4]}" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "${values[5]}" =~ ^[0-9a-f]{64}$ ||
        ! "${values[6]}" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "Last background transition state is invalid; refusing rollback." >&2
        return 1
    fi
    PREPARED_COMMIT="${values[0]}"
    PREPARED_BACKGROUND_TAG="${values[1]}"
    PREPARED_BACKGROUND_ID="${values[2]}"
    PREPARED_BACKGROUND_BASE_TAG="${values[3]}"
    PREPARED_BACKGROUND_BASE_ID="${values[4]}"
    PREPARED_POLLER_ID="${values[5]}"
    PREPARED_POLLER_IMAGE_ID="${values[6]}"
    if [[ -f "$LAST_POLLER_FILE" ]]; then
        local poller_commit
        poller_commit="$(python3 "$APP_DIR/scripts/telegram_poller_transition.py" identity --state "$LAST_POLLER_FILE")" || return 1
        if [[ "$poller_commit" == "$PREPARED_COMMIT" ]]; then
            PREPARED_POLLER_CHANGED=1
        fi
    fi
    BACKGROUND_RELEASE_REQUIRED=1
}

verify_active_https_readiness() {
    local response_file="$1" code
    code="$(curl -sS -o "$response_file" -w '%{http_code}' --max-time 10 \
        --resolve boostudy.ru:443:127.0.0.1 "https://boostudy.ru/ready" || true)"
    if [[ "$code" != "200" ]]; then
        echo "Active Nginx HTTPS readiness failed with HTTP ${code:-ERR}." >&2
        sed -n '1,8p' "$response_file" >&2
        return 1
    fi
}

write_deployment_manifest() {
    local status="$1" tmp runtime_json
    mkdir -p "$DEPLOYMENT_MANIFEST_DIR"
    chmod 0700 "$DEPLOYMENT_MANIFEST_DIR"
    runtime_json="$(runtime_snapshot_json)"
    tmp="$(mktemp "$DEPLOYMENT_MANIFEST_DIR/.manifest.XXXXXX")"
    DEPLOYMENT_ID="$DEPLOYMENT_ID" \
    MANIFEST_PATH="$DEPLOYMENT_MANIFEST_DIR/$DEPLOYMENT_ID.json" \
    MANIFEST_STATUS="$status" \
    MANIFEST_COMMIT="$PREPARED_COMMIT" \
    MANIFEST_PREVIOUS_SLOT="$PREPARED_CURRENT" \
    MANIFEST_ACTIVE_SLOT="$PREPARED_TARGET" \
    MANIFEST_WEB_IMAGE="$PREPARED_WEB_IMAGE" \
    MANIFEST_SANDBOX_IMAGE="$PREPARED_SANDBOX_IMAGE" \
    MANIFEST_RUNTIME_JSON="$runtime_json" \
    MANIFEST_BACKGROUND_FILE="$PREPARED_BACKGROUND_FILE" \
    MANIFEST_POLLER_FILE="$LAST_POLLER_FILE" \
    MANIFEST_MIGRATIONS="$RUN_MIGRATIONS" \
    MANIFEST_DRAIN_SECONDS="$DRAIN_SECONDS" \
    python3 - "$tmp" <<'PY'
import json, os, sys
from datetime import datetime, timezone

manifest_path=os.environ["MANIFEST_PATH"]
try:
    with open(manifest_path,encoding="utf-8") as previous_stream:
        previous=json.load(previous_stream)
except FileNotFoundError:
    previous={}
now=datetime.now(timezone.utc).isoformat(timespec="seconds")
manifest={
    "schema_version":1,
    "deployment_id":os.environ["DEPLOYMENT_ID"],
    "status":os.environ["MANIFEST_STATUS"],
    "created_at_utc":previous.get("created_at_utc",now),
    "updated_at_utc":now,
    "release_commit":os.environ["MANIFEST_COMMIT"],
    "previous_slot":os.environ["MANIFEST_PREVIOUS_SLOT"],
    "active_slot":os.environ["MANIFEST_ACTIVE_SLOT"],
    "images":{"web":os.environ["MANIFEST_WEB_IMAGE"],"sandbox_controller":os.environ["MANIFEST_SANDBOX_IMAGE"]},
    "background_runtime":json.loads(os.environ["MANIFEST_RUNTIME_JSON"]),
    "migrations_enabled":os.environ["MANIFEST_MIGRATIONS"] == "1",
    "local_health_checks":["/health HTTP 200","/ready HTTP 200"],
    "drain_seconds":int(os.environ["MANIFEST_DRAIN_SECONDS"]),
    "database_policy":{"target_postgresql_writer_count_verified":1,"legacy_writer_status":"not reverified in this release operation","cross_host_dual_write_assertion":"NOT_ASSERTED"},
}
background_file=os.environ["MANIFEST_BACKGROUND_FILE"]
try:
    with open(background_file,encoding="utf-8") as background_stream:
        background=background_stream.read().splitlines()
except FileNotFoundError:
    background=[]
if background:
    if len(background) != 7:
        raise SystemExit("prepared background manifest state is invalid")
    manifest["background_transition"]={
        "phase":os.environ["MANIFEST_STATUS"],
        "release_commit":background[0],
        "candidate_image":background[1],
        "candidate_image_id":background[2],
        "previous_image":background[3],
        "previous_image_id":background[4],
        "telegram_poller_container_id":background[5],
        "telegram_poller_image_id":background[6],
    }
try:
    with open(os.environ["MANIFEST_POLLER_FILE"],encoding="utf-8") as stream:
        poller=json.load(stream)
except FileNotFoundError:
    poller={}
if poller.get("source_revision") == os.environ["MANIFEST_COMMIT"]:
    manifest["poller_transition"]={
        key:poller[key] for key in ("source_revision","base_image","base_tag","candidate_image","candidate_tag")
    }
if os.environ["MANIFEST_STATUS"] == "promoted":
    manifest["promoted_at_utc"]=now
elif os.environ["MANIFEST_STATUS"] == "complete":
    manifest["promoted_at_utc"]=previous.get("promoted_at_utc",now)
    manifest["completed_at_utc"]=now
with open(sys.argv[1],"w",encoding="utf-8") as stream:
    json.dump(manifest,stream,ensure_ascii=False,indent=2,sort_keys=True)
    stream.write("\n")
PY
    chmod 0600 "$tmp"
    mv -f "$tmp" "$DEPLOYMENT_MANIFEST_DIR/$DEPLOYMENT_ID.json"
    echo "Deployment manifest $status: $DEPLOYMENT_MANIFEST_DIR/$DEPLOYMENT_ID.json"
}

deployment_manifest_self_check() {
    local check_dir original_path original_background_file manifest created_at
    check_dir="$(mktemp -d "$STATE_DIR/.manifest-self-check.XXXXXX")"
    mkdir -m 0700 "$check_dir/bin"
    cat > "$check_dir/bin/docker" <<'SH'
#!/usr/bin/env bash
if [[ "${*:-}" == *"State.Status"* ]]; then
    printf 'sha256:%064d|sha256:%064d|test-image:release|%040d|running\n' 0 0 0
else
    echo true
fi
SH
    chmod 0700 "$check_dir/bin/docker"
    original_path="$PATH"
    PATH="$check_dir/bin:$PATH"
    original_background_file="$PREPARED_BACKGROUND_FILE"
    PREPARED_BACKGROUND_FILE="$check_dir/prepared-background-state"
    DEPLOYMENT_MANIFEST_DIR="$check_dir/manifests"
    DEPLOYMENT_ID="20261213T120000Z-12345-0123456789ab"
    PREPARED_COMMIT="0123456789012345678901234567890123456789"
    PREPARED_CURRENT=blue
    PREPARED_TARGET=green
    PREPARED_WEB_IMAGE="sha256:$(printf '1%.0s' {1..64})"
    PREPARED_SANDBOX_IMAGE="sha256:$(printf '2%.0s' {1..64})"
    RUN_MIGRATIONS=0
    DRAIN_SECONDS=90
    write_deployment_manifest prepared >/dev/null
    manifest="$DEPLOYMENT_MANIFEST_DIR/$DEPLOYMENT_ID.json"
    created_at="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["created_at_utc"])' "$manifest")"
    write_deployment_manifest complete >/dev/null
    python3 - "$manifest" "$created_at" <<'PY'
import json,os,stat,sys
data=json.load(open(sys.argv[1],encoding="utf-8"))
assert data["status"] == "complete"
assert data["created_at_utc"] == sys.argv[2]
assert data["promoted_at_utc"] and data["completed_at_utc"]
assert data["database_policy"]["cross_host_dual_write_assertion"] == "NOT_ASSERTED"
assert len(data["background_runtime"]) == 5
assert stat.S_IMODE(os.stat(sys.argv[1]).st_mode) == 0o600
PY
    PATH="$original_path"
    PREPARED_BACKGROUND_FILE="$original_background_file"
    case "$check_dir" in
        "$STATE_DIR"/.manifest-self-check.*) rm -rf -- "$check_dir" ;;
        *) echo "Refusing to remove unexpected manifest self-check path." >&2; return 1 ;;
    esac
    echo "Deployment manifest self-check: PASS"
}

write_prepared_background_state() {
    local tmp
    if [[ "$BACKGROUND_RELEASE_REQUIRED" != "1" ]]; then
        rm -f "$PREPARED_BACKGROUND_FILE"
        return 0
    fi
    if [[ ! "$PREPARED_BACKGROUND_TAG" =~ ^boostudy-celery-worker:r-a09\.2-overlay-[0-9a-f]{12}$ ||
        ! "$PREPARED_BACKGROUND_ID" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "$PREPARED_BACKGROUND_BASE_TAG" =~ ^boostudy-celery-worker:[A-Za-z0-9._-]+$ ||
        ! "$PREPARED_BACKGROUND_BASE_ID" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "$PREPARED_POLLER_ID" =~ ^[0-9a-f]{64}$ ||
        ! "$PREPARED_POLLER_IMAGE_ID" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "Prepared background transition metadata is invalid." >&2
        return 1
    fi
    tmp="$(mktemp "$STATE_DIR/.prepared-background.XXXXXX")"
    printf '%s\n%s\n%s\n%s\n%s\n%s\n%s\n' \
        "$PREPARED_COMMIT" "$PREPARED_BACKGROUND_TAG" "$PREPARED_BACKGROUND_ID" \
        "$PREPARED_BACKGROUND_BASE_TAG" "$PREPARED_BACKGROUND_BASE_ID" \
        "$PREPARED_POLLER_ID" "$PREPARED_POLLER_IMAGE_ID" > "$tmp"
    chmod 0600 "$tmp"
    mv -f "$tmp" "$PREPARED_BACKGROUND_FILE"
}

load_prepared_background_state() {
    local values=()
    PREPARED_POLLER_CHANGED=0
    if [[ ! -f "$PREPARED_BACKGROUND_FILE" ]]; then
        BACKGROUND_RELEASE_REQUIRED=0
        return 0
    fi
    mapfile -t values < "$PREPARED_BACKGROUND_FILE"
    if [[ "${#values[@]}" -ne 7 ||
        ! "${values[0]}" =~ ^[0-9a-f]{40}$ ||
        ! "${values[1]}" =~ ^boostudy-celery-worker:r-a09\.2-overlay-[0-9a-f]{12}$ ||
        ! "${values[2]}" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "${values[3]}" =~ ^boostudy-celery-worker:[A-Za-z0-9._-]+$ ||
        ! "${values[4]}" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "${values[5]}" =~ ^[0-9a-f]{64}$ ||
        ! "${values[6]}" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "Prepared background transition state is invalid." >&2
        return 1
    fi
    PREPARED_COMMIT="${values[0]}"
    PREPARED_BACKGROUND_TAG="${values[1]}"
    PREPARED_BACKGROUND_ID="${values[2]}"
    PREPARED_BACKGROUND_BASE_TAG="${values[3]}"
    PREPARED_BACKGROUND_BASE_ID="${values[4]}"
    PREPARED_POLLER_ID="${values[5]}"
    PREPARED_POLLER_IMAGE_ID="${values[6]}"
    if [[ -f "$PREPARED_POLLER_FILE" ]]; then
        PREPARED_POLLER_CHANGED=1
    fi
    BACKGROUND_RELEASE_REQUIRED=1
}

write_prepared_state() {
    local current="$1" target="$2" commit="$3"
    local web_image sandbox_image tmp
    web_image="$(image_id_for_service "$(service_for_color "$target")")"
    sandbox_image="$(docker image inspect --format '{{.Id}}' "$SANDBOX_IMAGE_TAG")"
    if [[ ! "$web_image" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "$sandbox_image" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "Prepared image identity could not be verified." >&2
        return 1
    fi
    DEPLOYMENT_ID="$(date -u +%Y%m%dT%H%M%SZ)-$$-${commit:0:12}"
    tmp="$(mktemp "$STATE_DIR/.prepared-release.XXXXXX")"
    printf '%s\n%s\n%s\n%s\n%s\n%s\n' \
        "$commit" "$current" "$target" "$web_image" "$sandbox_image" "$DEPLOYMENT_ID" > "$tmp"
    chmod 0600 "$tmp"
    mv -f "$tmp" "$PREPARED_FILE"
    PREPARED_COMMIT="$commit"
    PREPARED_CURRENT="$current"
    PREPARED_TARGET="$target"
    PREPARED_WEB_IMAGE="$web_image"
    PREPARED_SANDBOX_IMAGE="$sandbox_image"
    write_prepared_runtime_snapshot
    write_prepared_background_state
    write_deployment_manifest prepared
}

load_prepared_state() {
    local values=()
    if [[ ! -f "$PREPARED_FILE" ]]; then
        echo "No prepared release state found at $PREPARED_FILE." >&2
        return 1
    fi
    mapfile -t values < "$PREPARED_FILE"
    if [[ "${#values[@]}" -ne 6 ||
        ! "${values[0]}" =~ ^[0-9a-f]{40}$ ||
        ! "${values[1]}" =~ ^(blue|green)$ ||
        ! "${values[2]}" =~ ^(blue|green)$ ||
        ! "${values[3]}" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "${values[4]}" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "${values[5]}" =~ ^[0-9]{8}T[0-9]{6}Z-[0-9]+-[0-9a-f]{12}$ ]]; then
        echo "Prepared release state is invalid." >&2
        return 1
    fi
    PREPARED_COMMIT="${values[0]}"
    PREPARED_CURRENT="${values[1]}"
    PREPARED_TARGET="${values[2]}"
    PREPARED_WEB_IMAGE="${values[3]}"
    PREPARED_SANDBOX_IMAGE="${values[4]}"
    DEPLOYMENT_ID="${values[5]}"
}

run_expand_only_migrations() {
    [[ "$RUN_MIGRATIONS" == 0 ]] || {
        echo "Database migrations require a separately rehearsed, protected plan." >&2
        return 1
    }
    echo "Skipping database migrations for the qualified release."
}

ensure_internal_token() {
    local env_file="$ENV_FILE"
    local token
    [[ -f "$env_file" ]] || return 0
    if grep -Eq '^BOT_INTERNAL_TOKEN=[^[:space:]]' "$env_file"; then
        return 0
    fi

    if command -v openssl >/dev/null 2>&1; then
        token="$(openssl rand -hex 32)"
    else
        token="$(head -c 32 /dev/urandom | od -An -tx1 | tr -d '[:space:]')"
    fi
    if grep -q '^BOT_INTERNAL_TOKEN=' "$env_file"; then
        sed -i "s#^BOT_INTERNAL_TOKEN=.*#BOT_INTERNAL_TOKEN=$token#" "$env_file"
    else
        printf '\nBOT_INTERNAL_TOKEN=%s\n' "$token" >> "$env_file"
    fi
    chmod 600 "$env_file"
    echo "Generated missing BOT_INTERNAL_TOKEN in $env_file"
}

ensure_sandbox_token() {
    local env_file="$ENV_FILE"
    local token
    [[ -f "$env_file" ]] || return 0
    if grep -Eq '^PYTHON_TASK_SANDBOX_TOKEN=[^[:space:]]' "$env_file"; then
        return 0
    fi

    if command -v openssl >/dev/null 2>&1; then
        token="$(openssl rand -hex 32)"
    else
        token="$(head -c 32 /dev/urandom | od -An -tx1 | tr -d '[:space:]')"
    fi
    if grep -q '^PYTHON_TASK_SANDBOX_TOKEN=' "$env_file"; then
        sed -i "s#^PYTHON_TASK_SANDBOX_TOKEN=.*#PYTHON_TASK_SANDBOX_TOKEN=$token#" "$env_file"
    else
        printf '\nPYTHON_TASK_SANDBOX_TOKEN=%s\n' "$token" >> "$env_file"
    fi
    chmod 600 "$env_file"
    echo "Generated missing PYTHON_TASK_SANDBOX_TOKEN in $env_file"
}

prepare_deploy() {
    local current target current_service target_service
    local remote_commit checked_out_commit staged_image="" previous_image marker
    if [[ ! "$EXPECTED_COMMIT_SHA" =~ ^[0-9a-f]{40}$ ]]; then
        echo "Deploy requires EXPECTED_COMMIT_SHA with the exact 40-character release commit." >&2
        return 2
    fi
    verify_public_sandbox || return 1
    current="$(active_color)"
    target="$(opposite_color "$current")"
    current_service="$(service_for_color "$current")"
    target_service="$(service_for_color "$target")"

    echo "Current: $current, target: $target"
    verify_singleton_runtime
    verify_slot_container "$current" >/dev/null
    wait_ready "$current"
    ensure_clean_worktree
    git fetch origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
    remote_commit="$(git rev-parse "refs/remotes/origin/$BRANCH^{commit}")"
    if [[ "$remote_commit" != "$EXPECTED_COMMIT_SHA" ]]; then
        echo "Refusing deployment: origin/$BRANCH is $remote_commit, expected $EXPECTED_COMMIT_SHA." >&2
        return 1
    fi
    git switch --force-create "$BRANCH" "origin/$BRANCH"
    checked_out_commit="$(git rev-parse HEAD)"
    if [[ "$checked_out_commit" != "$EXPECTED_COMMIT_SHA" ]]; then
        echo "Refusing deployment: checkout is $checked_out_commit, expected $EXPECTED_COMMIT_SHA." >&2
        return 1
    fi
    ensure_clean_worktree
    verify_runtime_release
    ensure_internal_token
    ensure_sandbox_token

    if [[ ! -f "$COMPOSE_FILE" ]]; then
        echo "Missing $APP_DIR/$COMPOSE_FILE. Deploy is stopped before any traffic switch." >&2
        exit 2
    fi

    if [[ -f "docker-compose.yml" ]]; then
        echo "Ensuring primary infrastructure (redis, db) is running..."
        # A stale Compose client can wait forever even after both containers
        # report Running. Infrastructure is verified again by /ready, so this
        # best-effort wake-up must never block the blue-green target build.
        if command -v timeout >/dev/null 2>&1; then
            timeout 45s docker compose up -d db redis || \
                echo "Primary infrastructure wake-up timed out; continuing to target readiness checks."
        else
            docker compose up -d db redis || true
        fi
    fi

    # The controller is a separate, Docker-socket-backed runtime. Build it only
    # in a separately qualified release; a web-only rollout must keep its image.
    if [[ "$REQUIRE_STAGED" == 1 ]]; then
        [[ "$RUN_MIGRATIONS" == 0 ]] || { echo "Staged releases cannot run migrations." >&2; return 1; }
        staged_image="$(python3 "$APP_DIR/scripts/verify_staged_release.py" \
            --directory "$STATE_DIR/qualified" --sha "$EXPECTED_COMMIT_SHA" --target "$target")" || return 1
        local schema_hash
        schema_hash="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["schema_sha256"])' \
            "$STATE_DIR/qualified/$EXPECTED_COMMIT_SHA.json")" || return 1
        lifecycle_mark "$EXPECTED_COMMIT_SHA" READY_FOR_PRODUCTION --image "$staged_image" \
            --schema-hash "$schema_hash" || return 1
        LIFECYCLE_STARTED=1
        LIFECYCLE_SHA="$EXPECTED_COMMIT_SHA"
        previous_image="$(docker inspect --format '{{.Image}}' "boostudy_web_$target")"
        [[ "$previous_image" =~ ^sha256:[0-9a-f]{64}$ ]] || return 1
        docker tag "$previous_image" "boostudy-web-reserve:${previous_image#sha256:}"
        docker tag "$staged_image" "boostudy-$target_service"
    else
        compose build "$target_service"
    fi
    run_expand_only_migrations "$target"
    if [[ "$REQUIRE_STAGED" == 1 ]]; then
        compose up -d --no-build --pull never "$target_service"
    else
        compose up -d "$target_service"
    fi
    ensure_production_runtime_network "$target"
    wait_ready "$target"
    write_prepared_state "$current" "$target" "$checked_out_commit"
    if [[ "$REQUIRE_STAGED" == 1 ]]; then
        [[ "$PREPARED_WEB_IMAGE" == "$staged_image" ]] || { echo "Staged image mismatch." >&2; return 1; }
        marker="$(mktemp "$STATE_DIR/.prepared-staged.XXXXXX")"
        printf '%s\n%s\n%s\n' "$checked_out_commit" "$staged_image" "$target" > "$marker"
        chmod 0600 "$marker"
        mv -f "$marker" "$PREPARED_STAGED_FILE"
    else
        rm -f "$PREPARED_STAGED_FILE"
    fi
    echo "Prepared $target for commit $checked_out_commit; traffic remains on $current."
}

promote_prepared() {
    local current current_port target_service remote_commit checked_out_commit web_image sandbox_image
    local staged_values=()
    if [[ ! "$EXPECTED_COMMIT_SHA" =~ ^[0-9a-f]{40}$ ]]; then
        echo "Promotion requires EXPECTED_COMMIT_SHA with the exact 40-character release commit." >&2
        return 2
    fi
    ensure_clean_worktree
    load_prepared_state
    load_prepared_background_state
    if [[ "$PREPARED_COMMIT" != "$EXPECTED_COMMIT_SHA" ]]; then
        echo "Prepared release is $PREPARED_COMMIT, expected $EXPECTED_COMMIT_SHA." >&2
        return 1
    fi
    checked_out_commit="$(git rev-parse HEAD)"
    if [[ "$checked_out_commit" != "$EXPECTED_COMMIT_SHA" ]]; then
        echo "Refusing promotion: checkout is $checked_out_commit, expected $EXPECTED_COMMIT_SHA." >&2
        return 1
    fi
    git fetch origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
    remote_commit="$(git rev-parse "refs/remotes/origin/$BRANCH^{commit}")"
    if [[ "$remote_commit" != "$EXPECTED_COMMIT_SHA" ]]; then
        echo "Refusing promotion: origin/$BRANCH is $remote_commit, expected $EXPECTED_COMMIT_SHA." >&2
        return 1
    fi
    current="$(active_color)"
    if [[ "$current" != "$PREPARED_CURRENT" ||
        "$(opposite_color "$current")" != "$PREPARED_TARGET" ]]; then
        echo "Active slot changed after prepare; refusing promotion." >&2
        return 1
    fi
    verify_singleton_runtime
    verify_prepared_runtime_unchanged
    current_port="$(port_for_color "$current")"
    if ! grep -Fxq "proxy_pass http://127.0.0.1:${current_port};" "$NGINX_UPSTREAM_FILE"; then
        echo "Nginx upstream does not match the recorded active slot; refusing promotion." >&2
        return 1
    fi
    target_service="$(service_for_color "$PREPARED_TARGET")"
    web_image="$(image_id_for_service "$target_service")"
    if [[ "$REQUIRE_STAGED" == 1 || -f "$PREPARED_STAGED_FILE" ]]; then
        [[ -f "$PREPARED_STAGED_FILE" ]] || { echo "Staged preparation is missing." >&2; return 1; }
        mapfile -t staged_values < "$PREPARED_STAGED_FILE"
        if [[ "${#staged_values[@]}" != 3 || "${staged_values[0]}" != "$EXPECTED_COMMIT_SHA" ||
            "${staged_values[1]}" != "$web_image" || "${staged_values[2]}" != "$PREPARED_TARGET" ]]; then
            echo "Staged preparation identity changed." >&2
            return 1
        fi
        verify_public_sandbox || return 1
        python3 "$APP_DIR/scripts/verify_staged_release.py" --directory "$STATE_DIR/qualified" \
            --sha "$EXPECTED_COMMIT_SHA" --target "$PREPARED_TARGET" --expected-image "$web_image" >/dev/null || return 1
        verify_no_active_lessons || return 1
    fi
    sandbox_image="$(docker image inspect --format '{{.Id}}' "$SANDBOX_IMAGE_TAG")"
    if [[ "$web_image" != "$PREPARED_WEB_IMAGE" ||
        "$sandbox_image" != "$PREPARED_SANDBOX_IMAGE" ]]; then
        echo "Prepared image identity changed; refusing promotion." >&2
        return 1
    fi
    wait_ready "$PREPARED_TARGET"
    lifecycle_mark "$EXPECTED_COMMIT_SHA" DEPLOYING || return 1
    LIFECYCLE_STARTED=1
    LIFECYCLE_SHA="$EXPECTED_COMMIT_SHA"
    if [[ "$BACKGROUND_RELEASE_REQUIRED" == "1" ]]; then
        verify_background_rehearsal_quiescent boostudy-a01-worker-celery-worker-1
        save_last_background_transition
        save_last_poller_transition
        save_pending_poller_transition
        if ! apply_background_image "$PREPARED_BACKGROUND_TAG" "$PREPARED_BACKGROUND_ID" promote; then
            echo "Background rollout failed before traffic switch; restoring previous Worker/Beat." >&2
            restore_prepared_background || true
            return 1
        fi
        if [[ "$PREPARED_POLLER_CHANGED" == 1 ]] && ! switch_prepared_poller candidate "$PREPARED_POLLER_FILE"; then
            echo "Telegram poller rollout failed before traffic switch; restoring Worker/Beat." >&2
            restore_prepared_background || true
            return 1
        fi
    fi
    if ! verify_singleton_runtime || ! wait_ready "$PREPARED_TARGET"; then
        echo "Post-background release readiness failed; restoring previous Web and Worker/Beat." >&2
        write_nginx_upstream "$current" || true
        restore_prepared_background || true
        return 1
    fi
    if ! write_nginx_upstream "$PREPARED_TARGET"; then
        restore_prepared_background || true
        return 1
    fi
    local active_response_file
    active_response_file="$(mktemp /tmp/boostudy-active-ready.XXXXXX)"
    if ! verify_active_https_readiness "$active_response_file"; then
        rm -f "$active_response_file"
        echo "Restoring previous $current upstream after the HTTPS smoke failure." >&2
        write_nginx_upstream "$current" || true
        restore_prepared_background || true
        return 1
    fi
    rm -f "$active_response_file"
    write_deployment_manifest promoted
    rm -f "$PREPARED_FILE"
    rm -f "$PREPARED_RUNTIME_FILE"
    rm -f "$PREPARED_STAGED_FILE"
}

finish_deploy() {
    local current current_service active_response_file
    current="$PREPARED_CURRENT"
    current_service="$(service_for_color "$current")"

    echo "Letting old $current connections drain/reconnect for ${DRAIN_SECONDS}s"
    sleep "$DRAIN_SECONDS"
    if ! verify_singleton_runtime || ! wait_ready "$PREPARED_TARGET"; then
        echo "Safety-window runtime check failed; restoring previous Web and Worker/Beat." >&2
        write_nginx_upstream "$current" || true
        restore_prepared_background || true
        return 1
    fi
    active_response_file="$(mktemp /tmp/boostudy-active-ready.XXXXXX)"
    if ! verify_active_https_readiness "$active_response_file"; then
        rm -f "$active_response_file"
        echo "Restoring previous $current upstream after the safety-window smoke failure." >&2
        write_nginx_upstream "$current" || true
        restore_prepared_background || true
        return 1
    fi
    rm -f "$active_response_file"
    if [[ "$STOP_OLD_AFTER_DRAIN" == "1" ]]; then
        compose stop "$current_service" || true
        echo "Stopped old $current service"
    else
        echo "Keeping old $current service running for fast rollback"
    fi
    echo "Automatic image pruning is disabled; retain images and artifacts for rollback."
    write_deployment_manifest complete
    if [[ "$PREPARED_POLLER_CHANGED" == 1 ]]; then
        rm -f "$PENDING_POLLER_FILE"
    fi
    lifecycle_mark "$PREPARED_COMMIT" ACTIVE
    echo "Deploy complete: $PREPARED_TARGET is active"
}

deploy() {
    prepare_deploy
    smoke_prepared
    promote_prepared
    finish_deploy
}

write_background_rehearsal_manifest() {
    local status="$1" initial_runtime="$2" restored_runtime="$3" tmp manifest_id
    mkdir -p "$DEPLOYMENT_MANIFEST_DIR"
    chmod 0700 "$DEPLOYMENT_MANIFEST_DIR"
    manifest_id="background-rehearsal-$(date -u +%Y%m%dT%H%M%SZ)-${EXPECTED_COMMIT_SHA:0:12}"
    tmp="$(mktemp "$DEPLOYMENT_MANIFEST_DIR/.background-rehearsal.XXXXXX")"
    REHEARSAL_MANIFEST_ID="$manifest_id" \
    REHEARSAL_STATUS="$status" \
    REHEARSAL_COMMIT="$EXPECTED_COMMIT_SHA" \
    REHEARSAL_CANDIDATE_TAG="$PREPARED_BACKGROUND_TAG" \
    REHEARSAL_CANDIDATE_ID="$PREPARED_BACKGROUND_ID" \
    REHEARSAL_BASE_TAG="$PREPARED_BACKGROUND_BASE_TAG" \
    REHEARSAL_BASE_ID="$PREPARED_BACKGROUND_BASE_ID" \
    REHEARSAL_POLLER_ID="$PREPARED_POLLER_ID" \
    REHEARSAL_POLLER_IMAGE_ID="$PREPARED_POLLER_IMAGE_ID" \
    REHEARSAL_ACTIVE_COLOR="$(active_color)" \
    REHEARSAL_UPSTREAM_SHA256="$(sha256sum "$NGINX_UPSTREAM_FILE" | cut -d' ' -f1)" \
    REHEARSAL_INITIAL_RUNTIME="$initial_runtime" \
    REHEARSAL_RESTORED_RUNTIME="$restored_runtime" \
    python3 - "$tmp" <<'PY'
import json,os,sys
from datetime import datetime,timezone
manifest={
    "schema_version":1,
    "rehearsal_id":os.environ["REHEARSAL_MANIFEST_ID"],
    "status":os.environ["REHEARSAL_STATUS"],
    "created_at_utc":datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "release_commit":os.environ["REHEARSAL_COMMIT"],
    "candidate_worker_beat_image":os.environ["REHEARSAL_CANDIDATE_TAG"],
    "candidate_worker_beat_image_id":os.environ["REHEARSAL_CANDIDATE_ID"],
    "restored_worker_beat_image":os.environ["REHEARSAL_BASE_TAG"],
    "restored_worker_beat_image_id":os.environ["REHEARSAL_BASE_ID"],
    "telegram_poller_container_id":os.environ["REHEARSAL_POLLER_ID"],
    "telegram_poller_image_id":os.environ["REHEARSAL_POLLER_IMAGE_ID"],
    "active_web_color_unchanged":os.environ["REHEARSAL_ACTIVE_COLOR"],
    "nginx_upstream_sha256_unchanged":os.environ["REHEARSAL_UPSTREAM_SHA256"],
    "initial_runtime":json.loads(os.environ["REHEARSAL_INITIAL_RUNTIME"]),
    "restored_runtime":json.loads(os.environ["REHEARSAL_RESTORED_RUNTIME"]),
    "migrations_run":False,
    "traffic_switched":False,
}
with open(sys.argv[1],"w",encoding="utf-8") as stream:
    json.dump(manifest,stream,ensure_ascii=False,indent=2,sort_keys=True)
    stream.write("\n")
PY
    chmod 0600 "$tmp"
    mv -f "$tmp" "$DEPLOYMENT_MANIFEST_DIR/$manifest_id.json"
    echo "Background rollout rehearsal: $status ($DEPLOYMENT_MANIFEST_DIR/$manifest_id.json)"
}

background_self_check() {
    local active initial_upstream initial_runtime restored_runtime response_file rehearsal_status
    if [[ ! "$EXPECTED_COMMIT_SHA" =~ ^[0-9a-f]{40}$ ||
        ! "$BRANCH" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$ ]]; then
        echo "Background rehearsal requires a full --sha and a validated --branch." >&2
        return 2
    fi
    active="$(active_color)"
    verify_singleton_runtime
    wait_ready "$active"
    response_file="$(mktemp /tmp/boostudy-background-rehearsal-ready.XXXXXX)"
    if ! verify_active_https_readiness "$response_file"; then
        rm -f "$response_file"
        return 1
    fi
    rm -f "$response_file"
    ensure_clean_worktree
    git fetch origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH"
    if [[ "$(git rev-parse "refs/remotes/origin/$BRANCH^{commit}")" != "$EXPECTED_COMMIT_SHA" ]]; then
        echo "Refusing rehearsal: origin/$BRANCH does not point to the requested source commit." >&2
        return 1
    fi
    git switch --force-create "$BRANCH" "origin/$BRANCH"
    ensure_clean_worktree
    verify_runtime_release
    if [[ "$BACKGROUND_RELEASE_REQUIRED" != "1" ]]; then
        echo "The requested release has no coordinated background runtime changes to rehearse." >&2
        return 2
    fi
    # This rehearsal exercises Worker/Beat without connecting a second poller.
    PREPARED_POLLER_CHANGED=0
    PREPARED_COMMIT="$EXPECTED_COMMIT_SHA"
    verify_background_rehearsal_quiescent boostudy-a01-worker-celery-worker-1

    initial_upstream="$(sha256sum "$NGINX_UPSTREAM_FILE" | cut -d' ' -f1)"
    initial_runtime="$(runtime_snapshot_json)"
    response_file="$(mktemp /tmp/boostudy-background-rehearsal-ready.XXXXXX)"
    if ! apply_background_image "$PREPARED_BACKGROUND_TAG" "$PREPARED_BACKGROUND_ID" rehearsal ||
        ! verify_singleton_runtime || ! wait_ready "$active" ||
        ! verify_active_https_readiness "$response_file"; then
        echo "Candidate Worker/Beat rehearsal failed; restoring the previous image without switching Web traffic." >&2
        restore_prepared_background || true
        restored_runtime="$(runtime_snapshot_json)"
        rm -f "$response_file"
        write_background_rehearsal_manifest candidate_failed_restored "$initial_runtime" "$restored_runtime"
        return 1
    fi
    if ! apply_background_image "$PREPARED_BACKGROUND_BASE_TAG" "$PREPARED_BACKGROUND_BASE_ID"; then
        echo "CRITICAL: candidate Worker/Beat passed but the previous image did not restore." >&2
        rm -f "$response_file"
        return 1
    fi
    rm -f "$response_file"

    restored_runtime="$(runtime_snapshot_json)"
    rehearsal_status="$(python3 - "$initial_runtime" "$restored_runtime" "$PREPARED_BACKGROUND_BASE_ID" \
        "$PREPARED_BACKGROUND_BASE_TAG" "$PREPARED_POLLER_ID" "$PREPARED_POLLER_IMAGE_ID" <<'PY'
import json,sys
before=json.loads(sys.argv[1])
after=json.loads(sys.argv[2])
base_id,base_tag,poller_id,poller_image=sys.argv[3:]
for name in ("boostudy-db-1","boostudy-redis-1","boostudy-telegram-poller-1"):
    if before[name] != after[name]:
        raise SystemExit("state changed outside the Worker/Beat rehearsal")
for name in ("boostudy-a01-worker-celery-worker-1","boostudy-celery-beat-1"):
    if after[name]["image_id"] != base_id or after[name]["image"] != base_tag or after[name]["state"] != "running":
        raise SystemExit("the original Worker/Beat image did not restore")
    if after[name]["container_id"] == before[name]["container_id"]:
        raise SystemExit("Compose did not exercise a real Worker/Beat recreation")
if after["boostudy-telegram-poller-1"]["container_id"] != poller_id or \
   after["boostudy-telegram-poller-1"]["image_id"] != poller_image:
    raise SystemExit("the production Poller changed during rehearsal")
print("PASS")
PY
    )" || true
    if [[ "$rehearsal_status" != "PASS" || "$(active_color)" != "$active" ||
        "$(sha256sum "$NGINX_UPSTREAM_FILE" | cut -d' ' -f1)" != "$initial_upstream" ]]; then
        echo "Background image restored, but the post-rehearsal state check failed." >&2
        write_background_rehearsal_manifest restored_state_check_failed "$initial_runtime" "$restored_runtime"
        return 1
    fi
    verify_singleton_runtime
    wait_ready "$active"
    response_file="$(mktemp /tmp/boostudy-background-rehearsal-ready.XXXXXX)"
    if ! verify_active_https_readiness "$response_file"; then
        rm -f "$response_file"
        write_background_rehearsal_manifest restored_state_check_failed "$initial_runtime" "$restored_runtime"
        return 1
    fi
    rm -f "$response_file"
    write_background_rehearsal_manifest passed "$initial_runtime" "$restored_runtime"
}

promote() {
    load_prepared_state
    smoke_prepared
    promote_prepared
    finish_deploy
}

rollback() {
    local current previous current_port current_slot previous_slot current_image previous_image current_revision code response_file
    local background_rollback=0 poller_rollback=0 worker_image_id beat_image_id previous_background_id current_background_tag
    current="$(active_color)"
    previous="$(opposite_color "$current")"
    echo "Rollback from $current to $previous"
    verify_singleton_runtime
    current_port="$(port_for_color "$current")"
    if ! grep -Fxq "proxy_pass http://127.0.0.1:${current_port};" "$NGINX_UPSTREAM_FILE"; then
        echo "Nginx upstream does not match the recorded active slot; refusing rollback." >&2
        return 1
    fi
    current_slot="$(verify_slot_container "$current")"
    current_image="${current_slot#*|}"
    current_image="${current_image%%|*}"
    current_revision="${current_slot##*|}"
    previous_slot="$(verify_slot_container "$previous")"
    previous_image="${previous_slot#*|}"
    previous_image="${previous_image%%|*}"
    wait_ready "$current"
    wait_ready "$previous"
    verify_slot_container "$current" "$current_image" >/dev/null
    verify_slot_container "$previous" "$previous_image" >/dev/null
    load_last_background_transition || return 1
    if [[ "$BACKGROUND_RELEASE_REQUIRED" == "1" && "$PREPARED_COMMIT" == "$current_revision" ]]; then
        worker_image_id="$(docker inspect --format '{{.Image}}' boostudy-a01-worker-celery-worker-1)"
        beat_image_id="$(docker inspect --format '{{.Image}}' boostudy-celery-beat-1)"
        previous_background_id="$(docker image inspect --format '{{.Id}}' "$PREPARED_BACKGROUND_BASE_TAG" 2>/dev/null || true)"
        if [[ "$worker_image_id" != "$PREPARED_BACKGROUND_ID" ||
            "$beat_image_id" != "$PREPARED_BACKGROUND_ID" ||
            "$previous_background_id" != "$PREPARED_BACKGROUND_BASE_ID" ]]; then
            echo "Background runtime no longer matches the recorded bundle; refusing coordinated rollback." >&2
            return 1
        fi
        if [[ "$PREPARED_POLLER_CHANGED" == 1 ]]; then
            python3 "$APP_DIR/scripts/telegram_poller_transition.py" verify --state "$LAST_POLLER_FILE" \
                --sha "$PREPARED_COMMIT" --direction candidate >/dev/null || return 1
            poller_rollback=1
        else
            verify_prepared_poller_unchanged || return 1
        fi
        background_rollback=1
    else
        BACKGROUND_RELEASE_REQUIRED=0
    fi
    if [[ "$background_rollback" == 1 ]]; then
        verify_background_rehearsal_quiescent boostudy-a01-worker-celery-worker-1 || return 1
    fi
    if ! write_nginx_upstream "$previous"; then
        return 1
    fi
    response_file="$(mktemp /tmp/boostudy-rollback-ready.XXXXXX)"
    code="$(curl -sS -o "$response_file" -w '%{http_code}' --max-time 10 \
        --resolve boostudy.ru:443:127.0.0.1 "https://boostudy.ru/ready" || true)"
    if [[ "$code" != "200" ]]; then
        echo "Post-rollback Nginx readiness failed with HTTP ${code:-ERR}; restoring $current." >&2
        sed -n '1,8p' "$response_file" >&2
        rm -f "$response_file"
        write_nginx_upstream "$current" || true
        return 1
    fi
    rm -f "$response_file"
    if [[ "$background_rollback" == "1" ]]; then
        current_background_tag="$PREPARED_BACKGROUND_TAG"
        if [[ "$poller_rollback" == 1 ]] && ! switch_prepared_poller base "$LAST_POLLER_FILE"; then
            echo "Telegram poller rollback failed; restoring the current Web slot." >&2
            write_nginx_upstream "$current" || true
            return 1
        fi
        if ! apply_background_image "$PREPARED_BACKGROUND_BASE_TAG" "$PREPARED_BACKGROUND_BASE_ID"; then
            echo "Background rollback failed; restoring the previous active Web slot and Worker/Beat image." >&2
            write_nginx_upstream "$current" || true
            if ! apply_background_image "$current_background_tag" "$PREPARED_BACKGROUND_ID"; then
                echo "CRITICAL: could not restore the coordinated production bundle." >&2
            fi
            if [[ "$poller_rollback" == 1 ]] && ! switch_prepared_poller candidate "$LAST_POLLER_FILE"; then
                echo "CRITICAL: could not restore the current Telegram poller." >&2
            fi
            return 1
        fi
        rm -f "$LAST_BACKGROUND_FILE"
        if [[ "$poller_rollback" == 1 ]]; then
            rm -f "$LAST_POLLER_FILE"
        fi
    fi
    echo "Rollback complete: $previous is active"
    if [[ -f "$STATE_DIR/lifecycle/$current_revision.json" ]]; then
        lifecycle_mark "$current_revision" ROLLED_BACK ||
            echo "Rollback succeeded, but the lifecycle record requires review." >&2
    fi
}

recover_pending_poller_transition() {
    local values=() commit previous previous_image target target_image current response port
    [[ -f "$PENDING_POLLER_FILE" ]] || return 0
    [[ "$(stat -c '%u %a' "$PENDING_POLLER_FILE")" == "0 600" && ! -L "$PENDING_POLLER_FILE" ]] || return 1
    mapfile -t values < "$PENDING_POLLER_FILE"
    if [[ "${#values[@]}" != 5 || ! "${values[0]}" =~ ^[0-9a-f]{40}$ ||
        ! "${values[1]}" =~ ^(blue|green)$ || ! "${values[2]}" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "${values[3]}" =~ ^(blue|green)$ || ! "${values[4]}" =~ ^sha256:[0-9a-f]{64}$ ||
        "${values[1]}" == "${values[3]}" ]]; then
        echo "The pending poller transition is invalid; refusing further releases." >&2
        return 1
    fi
    commit="${values[0]}"; previous="${values[1]}"; previous_image="${values[2]}"
    target="${values[3]}"; target_image="${values[4]}"
    load_last_background_transition || return 1
    [[ "$PREPARED_COMMIT" == "$commit" && "$PREPARED_POLLER_CHANGED" == 1 ]] || return 1
    current="$(active_color)"
    [[ "$current" == "$previous" || "$current" == "$target" ]] || return 1
    verify_slot_container "$previous" "$previous_image" >/dev/null || return 1
    wait_ready "$previous" || return 1
    port="$(port_for_color "$target")"
    if [[ "$current" == "$target" ]] &&
        grep -Fxq "proxy_pass http://127.0.0.1:$port;" "$NGINX_UPSTREAM_FILE" &&
        verify_slot_container "$target" "$target_image" >/dev/null &&
        verify_background_runtime_image "$PREPARED_BACKGROUND_ID" &&
        python3 "$APP_DIR/scripts/telegram_poller_transition.py" verify --state "$LAST_POLLER_FILE" \
            --sha "$commit" --direction candidate >/dev/null; then
        response="$(mktemp "$STATE_DIR/.pending-ready.XXXXXX")"
        if verify_active_https_readiness "$response"; then
            rm -f "$response" "$PENDING_POLLER_FILE"
            echo "Recovered the completed coordinated release."
            return 0
        fi
        rm -f "$response"
    fi
    verify_background_rehearsal_quiescent boostudy-a01-worker-celery-worker-1 || return 1
    if [[ "$current" == "$target" ]]; then
        verify_slot_container "$target" "$target_image" >/dev/null || return 1
    fi
    write_nginx_upstream "$previous" || return 1
    response="$(mktemp "$STATE_DIR/.pending-ready.XXXXXX")"
    if ! verify_active_https_readiness "$response"; then
        rm -f "$response"
        [[ "$current" != "$target" ]] || write_nginx_upstream "$target" || true
        return 1
    fi
    rm -f "$response"
    switch_prepared_poller base "$LAST_POLLER_FILE" || return 1
    apply_background_image "$PREPARED_BACKGROUND_BASE_TAG" "$PREPARED_BACKGROUND_BASE_ID" || return 1
    rm -f "$LAST_BACKGROUND_FILE" "$LAST_POLLER_FILE" "$PENDING_POLLER_FILE"
    echo "Restored the previous coordinated release after an interrupted transition."
}

status() {
    local current port
    current="$(active_color)"
    port="$(port_for_color "$current")"
    echo "Active color: $current"
    echo "Active URL: http://127.0.0.1:$port/ready"
    compose ps
}

case "$operation" in
    self-check)
        deployment_manifest_self_check
        ;;
    status)
        status
        ;;
    prepare|promote|deploy|rollback|background-self-check)
        acquire_release_lock
        trap lifecycle_exit EXIT
        recover_pending_poller_transition
        case "$operation" in
            prepare) prepare_deploy ;;
            promote) promote ;;
            background-self-check) background_self_check ;;
            deploy)
                deploy
                if [[ -n "$MATH_IMPORT_FIRST6_SHA256" ]]; then
                    echo "Importing validated EGE mathematics foundation as drafts"
                    bash "$APP_DIR/scripts/import_ege_profile_math_drafts.sh" \
                        "$MATH_IMPORT_FIRST6_SHA256" \
                        "$MATH_IMPORT_ARTICLES_07_12_SHA256"
                fi
                ;;
            rollback) rollback ;;
        esac
        ;;
    *) echo "Usage: $0 [prepare|promote|deploy|rollback|status]" >&2; exit 2 ;;
esac
