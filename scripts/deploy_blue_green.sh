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
#
# Prepare builds and starts the inactive slot without changing traffic. Promote
# revalidates the prepared commit, image IDs, active slot, and readiness before
# switching traffic. Rollback never downgrades the database.

APP_DIR="${APP_DIR:-/opt/boostudy}"
BRANCH="${BRANCH:-}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.bluegreen.yml}"
STATE_DIR="${STATE_DIR:-$APP_DIR/.deploy}"
ACTIVE_FILE="${ACTIVE_FILE:-$STATE_DIR/active_color}"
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
SANDBOX_IMAGE_TAG="${SANDBOX_IMAGE_TAG:-boostudy-python-sandbox-controller:2026-12-a01-v1}"
PREPARED_COMMIT=""
PREPARED_CURRENT=""
PREPARED_TARGET=""
PREPARED_WEB_IMAGE=""
PREPARED_SANDBOX_IMAGE=""
# Celery belongs to the primary compose stack. Rebuilding it through the
# blue-green file could create duplicate workers and duplicate scheduled jobs.
UPDATE_CELERY="${UPDATE_CELERY:-0}"

MATH_IMPORT_FIRST6_SHA256=""
MATH_IMPORT_ARTICLES_07_12_SHA256=""
if [[ ! -t 0 ]]; then
    deploy_input="$(cat)"
    if [[ -n "$deploy_input" ]]; then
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

cd "$APP_DIR"
if [[ -z "$BRANCH" ]]; then
    BRANCH="$(git branch --show-current)"
    BRANCH="${BRANCH:-main}"
fi
mkdir -p "$STATE_DIR"

compose() {
    docker compose -f "$COMPOSE_FILE" "$@"
}

ensure_clean_worktree() {
    if ! git diff --quiet || ! git diff --cached --quiet || [[ -n "$(git ls-files --others --exclude-standard)" ]]; then
        echo "Deployment stopped: the server checkout contains local changes or untracked files." >&2
        echo "Commit them to the release branch or move them outside $APP_DIR, then run deploy again." >&2
        return 1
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
    tmp="$(mktemp "$STATE_DIR/.prepared-release.XXXXXX")"
    printf '%s\n%s\n%s\n%s\n%s\n' \
        "$commit" "$current" "$target" "$web_image" "$sandbox_image" > "$tmp"
    chmod 0600 "$tmp"
    mv -f "$tmp" "$PREPARED_FILE"
}

load_prepared_state() {
    local values=()
    if [[ ! -f "$PREPARED_FILE" ]]; then
        echo "No prepared release state found at $PREPARED_FILE." >&2
        return 1
    fi
    mapfile -t values < "$PREPARED_FILE"
    if [[ "${#values[@]}" -ne 5 ||
        ! "${values[0]}" =~ ^[0-9a-f]{40}$ ||
        ! "${values[1]}" =~ ^(blue|green)$ ||
        ! "${values[2]}" =~ ^(blue|green)$ ||
        ! "${values[3]}" =~ ^sha256:[0-9a-f]{64}$ ||
        ! "${values[4]}" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "Prepared release state is invalid." >&2
        return 1
    fi
    PREPARED_COMMIT="${values[0]}"
    PREPARED_CURRENT="${values[1]}"
    PREPARED_TARGET="${values[2]}"
    PREPARED_WEB_IMAGE="${values[3]}"
    PREPARED_SANDBOX_IMAGE="${values[4]}"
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
    migration_url="$(grep '^DATABASE_MIGRATION_URL=' "$APP_DIR/.env" | tail -n 1 | cut -d= -f2-)"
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
    local env_file="$APP_DIR/.env"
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
    local env_file="$APP_DIR/.env"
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

    # Keep the previous slot's controller and protocol intact during rollout.
    compose build python-task-sandbox-a01 "$target_service"
    run_expand_only_migrations "$target"
    compose up -d "$target_service"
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
    rm -f "$PREPARED_FILE"
}

finish_deploy() {
    local current current_service
    current="$PREPARED_CURRENT"
    current_service="$(service_for_color "$current")"

    if [[ "$UPDATE_CELERY" == "1" ]]; then
        echo "Celery update is intentionally managed by the primary compose stack." >&2
        echo "Use its dedicated release procedure after this web deployment." >&2
    fi

    echo "Letting old $current connections drain/reconnect for ${DRAIN_SECONDS}s"
    sleep "$DRAIN_SECONDS"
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
    echo "Deploy complete: $PREPARED_TARGET is active"
}

deploy() {
    prepare_deploy
    promote_prepared
    finish_deploy
}

promote() {
    load_prepared_state
    promote_prepared
    finish_deploy
}

rollback() {
    local current previous previous_service
    current="$(active_color)"
    previous="$(opposite_color "$current")"
    previous_service="$(service_for_color "$previous")"
    echo "Rollback from $current to $previous"
    compose up -d "$previous_service"
    wait_ready "$previous"
    write_nginx_upstream "$previous"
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

case "${1:-deploy}" in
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
    status) status ;;
    *) echo "Usage: $0 [prepare|promote|deploy|rollback|status]" >&2; exit 2 ;;
esac
