#!/usr/bin/env bash
set -euo pipefail
umask 077

[[ $# == 1 && "$1" =~ ^[0-9a-f]{40}$ ]] || { echo 'A full source revision is required.' >&2; exit 2; }
sha="$1"
[[ "$(id -u)" == 0 && "$(hostname -f)" == prod-01.boostudy.ru ]] &&
    hostname -I | grep -qw 194.190.70.135 || { echo 'Unexpected host.' >&2; exit 1; }
repo="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
[[ "$(git -C "$repo" rev-parse HEAD)" == "$sha" && -z "$(git -C "$repo" status --porcelain)" ]] || exit 1
base=boostudy-web_sandbox:r-a09.2-f7-privileges-20261214
base_id=sha256:f6e67c71746b4281cbb4f64c8e568c2c94efadde58e3068d61ede489291bb5be
image="boostudy-sandbox-web:r-a09.2-${sha:0:12}"
web=boostudy-web_sandbox-1
override=/opt/boostudy/.deploy/sandbox-web-image.yml
directory=/opt/boostudy-infra/deploy/migration
worker_override=/opt/boostudy/.deploy/sandbox-worker-image.yml
[[ "$(docker image inspect --format '{{.Id}}' "$base")" == "$base_id" ]] || exit 1
context="$(mktemp -d /var/tmp/oristera-sandbox-web-build.XXXXXXXX)"
trap 'rm -rf -- "$context"' EXIT
git -C "$repo" archive "$sha" ops/compose/production/Dockerfile.sandbox-web-compat \
    ops/patches/sandbox-profile-compat.patch | tar -xf - -C "$context"
if ! docker image inspect "$image" >/dev/null 2>&1; then
    docker build --network=none --pull=false --build-arg "BASE_IMAGE=$base" \
        --build-arg "BASE_IMAGE_ID=$base_id" --build-arg "SOURCE_REVISION=$sha" \
        --tag "$image" -f "$context/ops/compose/production/Dockerfile.sandbox-web-compat" "$context/ops" \
        >/dev/null 2>&1 || { echo 'Sandbox candidate build failed.' >&2; exit 1; }
fi
[[ "$(docker image inspect --format '{{index .Config.Labels "io.oristera.sandbox-web.patch-revision"}}' "$image")" == "$sha" &&
   "$(docker image inspect --format '{{index .Config.Labels "io.oristera.sandbox-web.base-image-id"}}' "$image")" == "$base_id" ]] || exit 1
image_id="$(docker image inspect --format '{{.Id}}' "$image")"
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    --entrypoint python "$image" -B -c '
from flask import Flask, url_for
from app.auth.routes import auth_bp
app = Flask("sandbox-profile-qualification")
app.register_blueprint(auth_bp)
with app.test_request_context():
    assert url_for("auth.user_profile") == "/user/profile"
' >/dev/null 2>&1 || { echo 'Sandbox route qualification failed.' >&2; exit 1; }

exec 9>>/run/lock/boostudy-release.lock
flock -n 9 || { echo 'A release operation holds the lock.' >&2; exit 1; }
[[ ! -e "$override" && "$(docker inspect --format '{{.Image}}' "$web")" == "$base_id" &&
   "$(docker inspect --format '{{.Config.Image}}' "$web")" == "$base" ]] || {
    echo 'The live Sandbox Web differs from the reviewed baseline.' >&2; exit 1;
}
for file in docker-compose.web-hosted.yml docker-compose.admin-sandbox-r-a092.yml; do
    cmp -s "$directory/$file" "$repo/ops/compose/production/$file" || {
        echo 'Installed Sandbox Compose differs from the reviewed source.' >&2; exit 1;
    }
done
[[ -f "$worker_override" ]] || exit 1
compose=(docker compose --project-name boostudy --env-file /opt/boostudy/.env
    -f "$directory/docker-compose.web-hosted.yml" -f "$directory/docker-compose.admin-sandbox-r-a092.yml"
    -f "$worker_override")
snapshot() {
    docker inspect --format '{{.Id}} {{.Image}} {{.State.Status}}' \
        boostudy-db-1 boostudy-redis-1 boostudy-redis-sandbox-1 boostudy-sandbox-celery-worker-1 \
        boostudy-a01-worker-celery-worker-1 boostudy-celery-beat-1 boostudy-telegram-poller-1 \
        boostudy_web_blue boostudy_web_green | sha256sum | cut -d' ' -f1
}
before="$(snapshot)"
started=0
complete=0
cleanup() {
    if [[ "$started" == 1 && "$complete" != 1 ]]; then
        rm -f -- "$override"
        "${compose[@]}" up --no-deps --force-recreate --pull never --no-build -d web_sandbox >/dev/null 2>&1 ||
            echo 'CRITICAL: could not restore Sandbox Web.' >&2
    fi
    rm -rf -- "$context"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf 'services:\n  web_sandbox:\n    image: %s\n' "$image" > "$override"
"${compose[@]}" -f "$override" config --quiet >/dev/null 2>&1
started=1
"${compose[@]}" -f "$override" up --no-deps --force-recreate --pull never --no-build -d web_sandbox >/dev/null 2>&1
for attempt in $(seq 1 60); do
    if [[ "$(docker inspect --format '{{.Image}}' "$web")" == "$image_id" ]] &&
        docker exec "$web" python -B -c '
import json, urllib.request
with urllib.request.urlopen("http://127.0.0.1:9000/ready", timeout=12) as response:
    data = json.load(response)
    assert response.status == 200 and all(data["checks"].values())
with urllib.request.urlopen("http://127.0.0.1:9000/login", timeout=12) as response:
    assert response.status == 200
' >/dev/null 2>&1; then
        [[ "$(snapshot)" == "$before" ]] || { echo 'Unrelated runtime changed.' >&2; exit 1; }
        complete=1
        echo 'Sandbox Web compatibility rollout: PASS'
        exit 0
    fi
    sleep 2
done
echo 'Sandbox Web failed readiness; restoring the previous image.' >&2
exit 1
