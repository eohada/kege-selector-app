#!/usr/bin/env bash
set -euo pipefail
umask 077

[[ $# == 1 && "$1" =~ ^[0-9a-f]{40}$ ]] || { echo 'A full source revision is required.' >&2; exit 2; }
sha="$1"
[[ "$(id -u)" == 0 && "$(hostname -f)" == prod-01.boostudy.ru ]] &&
    hostname -I | grep -qw 194.190.70.135 || { echo 'Unexpected host.' >&2; exit 1; }
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
[[ "$(git -C "$repo" rev-parse HEAD)" == "$sha" && -z "$(git -C "$repo" status --porcelain)" ]] || exit 1
base=/opt/boostudy-infra/deploy/migration/docker-compose.admin-sandbox-r-a092.yml
override=/opt/boostudy/.deploy/sandbox-worker-image.yml
image="boostudy-sandbox-worker:r-a09.2-${sha:0:12}"
old_image=boostudy-sandbox-worker:r-a09.2-8d052433c5e9
old_id=sha256:083d8a7bfc28fae6b49182a34b7977de171c08785f495650d9decead120aec97
worker=boostudy-sandbox-celery-worker-1

exec 9>>/run/lock/boostudy-release.lock
flock -n 9 || { echo 'A release operation holds the lock.' >&2; exit 1; }
[[ -f "$override" && "$(docker inspect --format '{{.Image}}' "$worker")" == "$old_id" &&
    "$(docker inspect --format '{{.Config.Image}}' "$worker")" == "$old_image" ]] || {
    echo 'The current Sandbox worker differs from the reviewed baseline.' >&2; exit 1;
}
cmp -s "$override" <(printf 'services:\n  celery-worker-sandbox:\n    image: %s\n' "$old_image") || {
    echo 'The installed Sandbox override differs from the reviewed baseline.' >&2; exit 1;
}
cmp -s "$base" "$repo/ops/compose/production/docker-compose.admin-sandbox-r-a092.yml" || {
    echo 'The installed Sandbox Compose file differs from the reviewed source.' >&2; exit 1;
}
[[ "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")" == "$sha" ]] || exit 1
new_id="$(docker image inspect --format '{{.Id}}' "$image")"
[[ "$new_id" =~ ^sha256:[0-9a-f]{64}$ ]] || exit 1

inspect_worker() {
    docker exec -i "$worker" python - "$1" <<'PY'
import os
import sys
import redis
from app.sandbox_worker_entrypoint import configure_celery

for name in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_DEV_BOT_TOKEN", "MAIN_BOT_TOKEN",
             "BOT_TOKEN", "QA_BOT_TOKEN", "TELEGRAM_TESTERS_BOT_TOKEN"):
    if os.environ.get(name):
        raise SystemExit("Sandbox contains Telegram credentials")
if os.environ.get("TELEGRAM_DELIVERY_DISABLED") != "1":
    raise SystemExit("Sandbox Telegram delivery is not disabled")
app = configure_celery()
control = app.control.inspect(timeout=3)
for method in (control.active, control.reserved, control.scheduled):
    replies = method()
    if not replies or len(replies) != 1 or any(replies.values()):
        raise SystemExit("Sandbox worker is busy or unavailable")
registered = control.registered()
if not registered or len(registered) != 1:
    raise SystemExit("Sandbox worker registration is unavailable")
tasks = {name for names in registered.values() for name in names if name.startswith("app.")}
expected = {"app.tasks.code_check.check_code_task", "app.tasks.notifications.send_notification_task"}
expected.add("app.tasks.telegram_dispatch.telegram_notify_user_task")
if sys.argv[1] == "new":
    expected.update({
        "app.tasks.telegram_deadlines.telegram_deadline_reminders_task",
        "app.tasks.telegram_lesson_reminders.telegram_lesson_reminders_task",
        "app.tasks.telegram_homework_notes.telegram_homework_notes_task",
        "app.tasks.telegram_daily_digest.telegram_daily_digest_task",
    })
if tasks != expected:
    raise SystemExit("Sandbox worker task registration differs from the reviewed set")
broker = redis.Redis.from_url(os.environ["CELERY_BROKER_URL"])
for key in broker.scan_iter(match="celery*"):
    if broker.type(key) == b"list" and broker.llen(key):
        raise SystemExit("Sandbox queue is not empty")
print("Sandbox worker registration and queue: PASS")
PY
}
inspect_worker old

compose=(docker compose --project-name boostudy --env-file /opt/boostudy/.env -f "$base")
snapshot="$(mktemp -d /opt/boostudy/.deploy/sandbox-worker-rollback.XXXXXXXX)"
install -m 0600 "$override" "$snapshot/override.yml"
started=0
complete=0
cleanup() {
    if [[ "$complete" != 1 ]]; then
        install -m 0600 "$snapshot/override.yml" "$override"
        if [[ "$started" == 1 ]]; then
            "${compose[@]}" -f "$override" up --no-deps --force-recreate --pull never -d celery-worker-sandbox ||
                echo 'CRITICAL: could not restore the previous Sandbox worker.' >&2
        fi
    fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf 'services:\n  celery-worker-sandbox:\n    image: %s\n' "$image" > "$override"
"${compose[@]}" -f "$override" config --quiet
started=1
"${compose[@]}" -f "$override" up --no-deps --force-recreate --pull never -d celery-worker-sandbox
for attempt in $(seq 1 60); do
    state="$(docker inspect --format '{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}|{{.Image}}' "$worker")"
    if [[ "$(docker inspect --format '{{.RestartCount}}' "$worker")" != 0 ]]; then
        echo 'Sandbox worker restarted during startup; restoring its previous image.' >&2
        exit 1
    fi
    if [[ "$state" == "running|healthy|$new_id" ]]; then
        inspect_worker new
        complete=1
        echo 'Sandbox worker rollout: PASS'
        exit 0
    fi
    sleep 2
done
echo 'Sandbox worker failed readiness; restoring its previous image.' >&2
exit 1
