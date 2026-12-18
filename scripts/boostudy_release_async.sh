#!/usr/bin/env bash
set -euo pipefail
umask 077

readonly DEPLOY_COMMAND="/usr/local/sbin/boostudy-deploy-bluegreen"
readonly SYSTEMD_RUN="/usr/bin/systemd-run"
readonly SYSTEMCTL="/usr/bin/systemctl"

usage() {
    cat <<'EOF'
Usage:
  boostudy_release_async.sh start {prepare|promote|background-self-check} --sha FULL_SHA --branch BRANCH
  prepare, promote and deploy accept --require-staged for a qualified immutable Web image
  boostudy_release_async.sh start deploy --sha FULL_SHA [--branch BRANCH] [--run-migrations] \
    [--math-import-first6-sha SHA256 --math-import-articles-sha SHA256]
  boostudy_release_async.sh start {rollback|self-check}
  boostudy_release_async.sh status UNIT
  boostudy_release_async.sh wait UNIT

Release work runs as a transient system service and continues after the SSH
client disconnects. Use status or wait with the returned unit name to collect
its state and exact exit status.
EOF
}

admin() {
    if [[ "$(id -u)" -eq 0 ]]; then
        "$@"
    else
        sudo -n "$@"
    fi
}

valid_unit() {
    [[ "${1:-}" =~ ^boostudy-release-[0-9]{8}T[0-9]{6}Z-[0-9]+-(prepare|promote|deploy|rollback|self-check|background-self-check)\.service$ ]]
}

show_status() {
    local unit="$1"
    valid_unit "$unit" || { echo "Invalid release unit name." >&2; return 2; }
    admin "$SYSTEMCTL" show --no-pager \
        --property=Id --property=ActiveState --property=SubState \
        --property=Result --property=ExecMainCode --property=ExecMainStatus "$unit"
}

start_release() {
    local operation="${1:-}"
    shift || true
    case "$operation" in
        prepare|promote|deploy|rollback|self-check|background-self-check) ;;
        *) usage >&2; return 2 ;;
    esac

    local commit="" branch="" math_first6_sha="" math_articles_sha="" argument run_migrations=0 require_staged=0
    while [[ $# -gt 0 ]]; do
        argument="$1"
        case "$argument" in
            --sha)
                [[ $# -ge 2 && -z "$commit" ]] || { echo "--sha requires one value." >&2; return 2; }
                commit="$2"
                shift 2
                ;;
            --branch)
                [[ $# -ge 2 && -z "$branch" ]] || { echo "--branch requires one value." >&2; return 2; }
                branch="$2"
                shift 2
                ;;
            --run-migrations)
                [[ "$run_migrations" == "0" ]] || { echo "--run-migrations may be set once." >&2; return 2; }
                run_migrations=1
                shift
                ;;
            --require-staged)
                [[ "$require_staged" == 0 ]] || { echo "--require-staged may be set once." >&2; return 2; }
                require_staged=1
                shift
                ;;
            --math-import-first6-sha)
                [[ $# -ge 2 && -z "$math_first6_sha" ]] || { echo "--math-import-first6-sha requires one value." >&2; return 2; }
                math_first6_sha="$2"
                shift 2
                ;;
            --math-import-articles-sha)
                [[ $# -ge 2 && -z "$math_articles_sha" ]] || { echo "--math-import-articles-sha requires one value." >&2; return 2; }
                math_articles_sha="$2"
                shift 2
                ;;
            *) echo "Unknown option: $argument" >&2; return 2 ;;
        esac
    done

    if [[ "$operation" =~ ^(prepare|promote|deploy|background-self-check)$ ]]; then
        [[ "$commit" =~ ^[0-9a-f]{40}$ ]] || { echo "A full 40-character --sha is required." >&2; return 2; }
    elif [[ -n "$commit" ]]; then
        echo "--sha is only valid for prepare, promote, or deploy." >&2
        return 2
    fi
    if [[ -n "$branch" && ! "$branch" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$ ]]; then
        echo "Invalid branch name." >&2
        return 2
    fi
    if [[ -n "$branch" && ! "$operation" =~ ^(prepare|promote|deploy|background-self-check)$ ]]; then
        echo "--branch is only valid for source-based release operations." >&2
        return 2
    fi
    if [[ "$operation" == "background-self-check" && -z "$branch" ]]; then
        echo "background-self-check requires --branch." >&2
        return 2
    fi
    if [[ "$run_migrations" == "1" && "$operation" != "deploy" ]]; then
        echo "--run-migrations is allowed only with deploy so migration and promotion stay in one locked operation." >&2
        return 2
    fi
    if [[ "$require_staged" == 1 && ( ! "$operation" =~ ^(prepare|promote|deploy)$ || "$run_migrations" == 1 ) ]]; then
        echo "--require-staged is available for migration-free release operations only." >&2
        return 2
    fi
    if [[ -n "$math_first6_sha" || -n "$math_articles_sha" ]]; then
        if [[ "$operation" != "deploy" || ! "$math_first6_sha" =~ ^[a-f0-9]{64}$ ||
            ! "$math_articles_sha" =~ ^[a-f0-9]{64}$ ]]; then
            echo "Theory package import requires deploy and exactly two valid SHA-256 values." >&2
            return 2
        fi
    fi

    local timestamp unit
    timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
    unit="boostudy-release-${timestamp}-${BASHPID}-${operation}.service"

    local -a command=("$SYSTEMD_RUN" --system --quiet --no-block
        "--unit=$unit"
        "--description=BooStudy production release ($operation)"
        --property=Type=oneshot
        --property=RemainAfterExit=yes
        --property=TimeoutStartSec=infinity
        --property=RuntimeMaxSec=24h
        --property=StandardOutput=journal
        --property=StandardError=journal)
    if [[ -n "$commit" ]]; then
        command+=("--setenv=EXPECTED_COMMIT_SHA=$commit")
    fi
    if [[ -n "$branch" ]]; then
        command+=("--setenv=BRANCH=$branch")
    fi
    if [[ "$run_migrations" == "1" ]]; then
        command+=(--setenv=RUN_MIGRATIONS=1)
    fi
    if [[ "$require_staged" == 1 ]]; then
        command+=(--setenv=REQUIRE_STAGED=1)
    fi
    if [[ -n "$math_first6_sha" ]]; then
        command+=("--setenv=MATH_IMPORT_FIRST6_SHA256=$math_first6_sha")
        command+=("--setenv=MATH_IMPORT_ARTICLES_07_12_SHA256=$math_articles_sha")
    fi
    command+=("$DEPLOY_COMMAND" "$operation")

    admin "${command[@]}"
    printf 'Release unit started: %s\n' "$unit"
    printf 'Check status: sudo -n /usr/local/sbin/boostudy-release-async status %s\n' "$unit"
    printf 'Wait for exit: sudo -n /usr/local/sbin/boostudy-release-async wait %s\n' "$unit"
}

wait_release() {
    local unit="$1" state substate result status_output final_output
    valid_unit "$unit" || { echo "Invalid release unit name." >&2; return 2; }
    while true; do
        if ! status_output="$(admin "$SYSTEMCTL" show --no-pager \
            --property=ActiveState --property=SubState --property=Result "$unit")"; then
            echo "Release unit is not known to systemd: $unit" >&2
            return 2
        fi
        state="$(sed -n 's/^ActiveState=//p' <<<"$status_output")"
        substate="$(sed -n 's/^SubState=//p' <<<"$status_output")"
        result="$(sed -n 's/^Result=//p' <<<"$status_output")"
        if [[ -z "$state" || -z "$substate" || -z "$result" ]]; then
            echo "Could not read release unit state: $unit" >&2
            return 2
        fi
        if [[ "$state" == "failed" || "$state" == "inactive" ||
              ( "$state" == "active" && "$substate" == "exited" ) ]]; then
            break
        fi
        sleep 2
    done

    final_output="$(show_status "$unit")" || return 2
    printf '%s\n' "$final_output"
    local exit_status
    exit_status="$(sed -n 's/^ExecMainStatus=//p' <<<"$final_output")"
    if [[ "$result" != "success" || "$exit_status" != "0" ]]; then
        echo "Release operation failed; inspect the unit journal before retrying." >&2
        if [[ "$exit_status" =~ ^[0-9]+$ ]] &&
            (( exit_status > 0 && exit_status <= 255 )); then
            return "$exit_status"
        fi
        return 1
    fi
    echo "Release operation completed successfully."
}

main() {
    case "${1:-}" in
        start)
            shift || { usage >&2; return 2; }
            start_release "$@"
            ;;
        status)
            [[ $# -eq 2 ]] || { usage >&2; return 2; }
            show_status "$2"
            ;;
        wait)
            [[ $# -eq 2 ]] || { usage >&2; return 2; }
            wait_release "$2"
            ;;
        -h|--help)
            usage
            ;;
        *) usage >&2; return 2 ;;
    esac
}

main "$@"
