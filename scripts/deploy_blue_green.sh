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
STATE_DIR="${STATE_DIR:-/opt/boostudy/.deploy}"
ACTIVE_FILE="${ACTIVE_FILE:-$STATE_DIR/active_color}"
RELEASE_LOCK_FILE="${RELEASE_LOCK_FILE:-/run/lock/boostudy-release.lock}"
NGINX_UPSTREAM_FILE="${NGINX_UPSTREAM_FILE:-/etc/nginx/snippets/boostudy-active-upstream.conf}"
NGINX_TEST_CMD="${NGINX_TEST_CMD:-nginx -t}"
NGINX_RELOAD_CMD="${NGINX_RELOAD_CMD:-nginx -s reload}"
BLUE_PORT="${BLUE_PORT:-8001}"
GREEN_PORT="${GREEN_PORT:-8002}"
DRAIN_SECONDS="${DRAIN_SECONDS:-90}"
STOP_OLD_AFTER_DRAIN="${STOP_OLD_AFTER_DRAIN:-0}"
PRUNE_IMAGES_AFTER_DEPLOY="${PRUNE_IMAGES_AFTER_DEPLOY:-0}"
RUN_MIGRATIONS="${RUN_MIGRATIONS:-0}"
EXPECTED_COMMIT_SHA="${EXPECTED_COMMIT_SHA:-}"
PREPARED_FILE="${PREPARED_FILE:-$STATE_DIR/prepared_release}"
PREPARED_RUNTIME_FILE="${PREPARED_RUNTIME_FILE:-$STATE_DIR/prepared_runtime_snapshot}"
DEPLOYMENT_MANIFEST_DIR="${DEPLOYMENT_MANIFEST_DIR:-$STATE_DIR/manifests}"
SANDBOX_IMAGE_TAG="${SANDBOX_IMAGE_TAG:-boostudy-python-sandbox-controller:2026-12-a01-v1}"
PREPARED_COMMIT=""
PREPARED_CURRENT=""
PREPARED_TARGET=""
PREPARED_WEB_IMAGE=""
PREPARED_SANDBOX_IMAGE=""
DEPLOYMENT_ID=""
MATH_IMPORT_FIRST6_SHA256="${MATH_IMPORT_FIRST6_SHA256:-}"
MATH_IMPORT_ARTICLES_07_12_SHA256="${MATH_IMPORT_ARTICLES_07_12_SHA256:-}"
operation="${1:-deploy}"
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

verify_web_only_release() {
    local active_service active_container active_revision changed_files runtime_changes
    active_service="$(service_for_color "$(active_color)")"
    active_container="$(compose ps -q "$active_service")"
    if [[ -z "$active_container" ]]; then
        echo "Cannot verify the active web source revision; refusing a web-only release." >&2
        return 1
    fi
    active_revision="$(docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$active_container")"
    if [[ ! "$active_revision" =~ ^[0-9a-f]{40}$ ]]; then
        echo "Active web image has no verified source revision; refusing a web-only release." >&2
        return 1
    fi
    if ! git cat-file -e "$active_revision^{commit}" 2>/dev/null; then
        echo "Active web revision is not present in the release checkout history; refusing a web-only release." >&2
        return 1
    fi
    changed_files="$(git diff --name-only "$active_revision" HEAD)"
    runtime_changes="$(printf '%s\n' "$changed_files" | grep -E '^(app/|core/|migrations/|celery_app\.py$|wsgi\.py$|config\.py$|requirements[^/]*\.txt$|Dockerfile[^/]*$|docker-compose[^/]*\.ya?ml$|pyproject\.toml$|setup\.py$|alembic\.ini$)' || true)"
    if [[ -n "$runtime_changes" ]]; then
        local unqualified_runtime_changes
        unqualified_runtime_changes="$(printf '%s\n' "$runtime_changes" | grep -Ev '^app/utils/schema_contract\.py$' || true)"
        if [[ -n "$unqualified_runtime_changes" ]]; then
            echo "Release changes application/background runtime but no verified coordinated worker, Beat and poller transition is configured." >&2
            printf '%s\n' "$unqualified_runtime_changes" >&2
            echo "Traffic was not switched; do not bypass the single-worker/single-Beat/single-poller gate." >&2
            return 1
        fi
        echo "Allowing the audited web-only schema-readiness cache change; task, payload, migration and background runtime paths are unchanged."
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
        instance_ids="$(docker ps --filter "label=com.docker.compose.service=$service" --format '{{.ID}}')"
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
    local check_dir original_path manifest created_at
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
    case "$check_dir" in
        "$STATE_DIR"/.manifest-self-check.*) rm -rf -- "$check_dir" ;;
        *) echo "Refusing to remove unexpected manifest self-check path." >&2; return 1 ;;
    esac
    echo "Deployment manifest self-check: PASS"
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
    local color="$1"
    local migration_log
    local migration_url
    local target_service
    if [[ "$RUN_MIGRATIONS" != "1" ]]; then
        echo "Skipping migrations because RUN_MIGRATIONS=$RUN_MIGRATIONS"
        return 0
    fi
    migration_url="$(grep '^DATABASE_MIGRATION_URL=' "$ENV_FILE" | tail -n 1 | cut -d= -f2-)"
    migration_url="${migration_url#\"}"
    migration_url="${migration_url%\"}"
    migration_url="${migration_url#\'}"
    migration_url="${migration_url%\'}"
    if [[ -z "$migration_url" ]]; then
        echo "Migration was requested, but the root-only migration URL is missing." >&2
        return 1
    fi
    target_service="$(service_for_color "$color")"
    echo "Running expand-only migrations on $color"
    migration_log="$(mktemp /tmp/boostudy-migrations-${color}.XXXXXX)"
    if ! DATABASE_URL="$migration_url" compose run --rm -e DATABASE_URL "$target_service" flask db upgrade -d /app/migrations >"$migration_log" 2>&1; then
        sed -E 's#(postgres(ql)?(\+[^:/]+)?://)[^@[:space:]]+@#\1[REDACTED]@#g' "$migration_log" >&2
        rm -f "$migration_log"
        echo "Migration failed. Traffic was not switched; automatic revision stamping is disabled." >&2
        return 1
    fi
    sed -E 's#(postgres(ql)?(\+[^:/]+)?://)[^@[:space:]]+@#\1[REDACTED]@#g' "$migration_log"
    rm -f "$migration_log"

    if ! compose run --rm "$(service_for_color "$color")" flask db current -d /app/migrations; then
        echo "Migration state cannot be read after upgrade. Traffic was not switched." >&2
        return 1
    fi
    if ! compose run --rm "$(service_for_color "$color")" flask schema-audit; then
        echo "Schema audit failed after migrations. Traffic was not switched." >&2
        return 1
    fi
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
    local remote_commit checked_out_commit
    if [[ ! "$EXPECTED_COMMIT_SHA" =~ ^[0-9a-f]{40}$ ]]; then
        echo "Deploy requires EXPECTED_COMMIT_SHA with the exact 40-character release commit." >&2
        return 2
    fi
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
    verify_web_only_release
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
    compose build "$target_service"
    run_expand_only_migrations "$target"
    compose up -d "$target_service"
    ensure_production_runtime_network "$target"
    wait_ready "$target"
    write_prepared_state "$current" "$target" "$checked_out_commit"
    echo "Prepared $target for commit $checked_out_commit; traffic remains on $current."
}

promote_prepared() {
    local current current_port target_service remote_commit checked_out_commit web_image sandbox_image
    if [[ ! "$EXPECTED_COMMIT_SHA" =~ ^[0-9a-f]{40}$ ]]; then
        echo "Promotion requires EXPECTED_COMMIT_SHA with the exact 40-character release commit." >&2
        return 2
    fi
    ensure_clean_worktree
    load_prepared_state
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
    sandbox_image="$(docker image inspect --format '{{.Id}}' "$SANDBOX_IMAGE_TAG")"
    if [[ "$web_image" != "$PREPARED_WEB_IMAGE" ||
        "$sandbox_image" != "$PREPARED_SANDBOX_IMAGE" ]]; then
        echo "Prepared image identity changed; refusing promotion." >&2
        return 1
    fi
    wait_ready "$PREPARED_TARGET"
    write_nginx_upstream "$PREPARED_TARGET"
    local active_response_file
    active_response_file="$(mktemp /tmp/boostudy-active-ready.XXXXXX)"
    if ! verify_active_https_readiness "$active_response_file"; then
        rm -f "$active_response_file"
        echo "Restoring previous $current upstream after the HTTPS smoke failure." >&2
        write_nginx_upstream "$current"
        return 1
    fi
    rm -f "$active_response_file"
    write_deployment_manifest promoted
    rm -f "$PREPARED_FILE"
    rm -f "$PREPARED_RUNTIME_FILE"
}

finish_deploy() {
    local current current_service active_response_file
    current="$PREPARED_CURRENT"
    current_service="$(service_for_color "$current")"

    echo "Letting old $current connections drain/reconnect for ${DRAIN_SECONDS}s"
    sleep "$DRAIN_SECONDS"
    verify_singleton_runtime
    wait_ready "$PREPARED_TARGET"
    active_response_file="$(mktemp /tmp/boostudy-active-ready.XXXXXX)"
    if ! verify_active_https_readiness "$active_response_file"; then
        rm -f "$active_response_file"
        echo "Restoring previous $current upstream after the safety-window smoke failure." >&2
        write_nginx_upstream "$current"
        return 1
    fi
    rm -f "$active_response_file"
    if [[ "$STOP_OLD_AFTER_DRAIN" == "1" ]]; then
        compose stop "$current_service" || true
        echo "Stopped old $current service"
    else
        echo "Keeping old $current service running for fast rollback"
    fi
    if [[ "$PRUNE_IMAGES_AFTER_DEPLOY" == "1" ]]; then
        docker image prune -f || true
    else
        echo "Skipping image prune; keep old images for rollback"
    fi
    write_deployment_manifest complete
    echo "Deploy complete: $PREPARED_TARGET is active"
}

deploy() {
    prepare_deploy
    smoke_prepared
    promote_prepared
    finish_deploy
}

promote() {
    load_prepared_state
    smoke_prepared
    promote_prepared
    finish_deploy
}

rollback() {
    local current previous current_port current_slot previous_slot current_image previous_image code response_file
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
    previous_slot="$(verify_slot_container "$previous")"
    previous_image="${previous_slot#*|}"
    previous_image="${previous_image%%|*}"
    wait_ready "$current"
    wait_ready "$previous"
    verify_slot_container "$current" "$current_image" >/dev/null
    verify_slot_container "$previous" "$previous_image" >/dev/null
    write_nginx_upstream "$previous"
    response_file="$(mktemp /tmp/boostudy-rollback-ready.XXXXXX)"
    code="$(curl -sS -o "$response_file" -w '%{http_code}' --max-time 10 \
        --resolve boostudy.ru:443:127.0.0.1 "https://boostudy.ru/ready" || true)"
    if [[ "$code" != "200" ]]; then
        echo "Post-rollback Nginx readiness failed with HTTP ${code:-ERR}; restoring $current." >&2
        sed -n '1,8p' "$response_file" >&2
        rm -f "$response_file"
        write_nginx_upstream "$current"
        return 1
    fi
    rm -f "$response_file"
    echo "Rollback complete: $previous is active"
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
    prepare|promote|deploy|rollback)
        acquire_release_lock
        case "$operation" in
            prepare) prepare_deploy ;;
            promote) promote ;;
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
