#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 5 ]]; then
  echo "Usage: $0 <base-image> <base-revision> <base-source-root> <source-revision> <immutable-image-tag>" >&2
  exit 2
fi

base_image="$1"
expected_base_revision="$2"
source_root="$3"
source_revision="$4"
image_tag="$5"
dockerfile="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/ops/compose/production/telegram-poller.Dockerfile"

if [[ ! "$expected_base_revision" =~ ^[0-9a-f]{40}$ || ! "$source_revision" =~ ^[0-9a-f]{40}$ ]]; then
  echo "Build stopped: source revisions must be full 40-character Git hashes." >&2
  exit 2
fi
if [[ ! "$image_tag" =~ ^[a-zA-Z0-9._/-]+:[a-zA-Z0-9._-]+$ ]]; then
  echo "Build stopped: image tag is not a valid immutable local tag." >&2
  exit 2
fi
if [[ ! -f "$source_root/app/telegram/polling.py" || ! -f "$dockerfile" ]]; then
  echo "Build stopped: poller source or Dockerfile is missing." >&2
  exit 2
fi
if ! source_head="$(git -C "$source_root" rev-parse --verify HEAD 2>/dev/null)" || [[ "$source_head" != "$source_revision" ]]; then
  echo "Build stopped: source checkout HEAD does not match the declared source revision." >&2
  exit 1
fi
if ! git -C "$source_root" diff --quiet "$source_revision" -- app/telegram/polling.py; then
  echo "Build stopped: poller source has uncommitted changes and cannot be labeled with the declared revision." >&2
  exit 1
fi
committed_source_sha="$(git -C "$source_root" show "$source_revision:app/telegram/polling.py" | sha256sum | awk '{print $1}')"
source_sha="$(sha256sum "$source_root/app/telegram/polling.py" | awk '{print $1}')"
if [[ "$committed_source_sha" != "$source_sha" ]]; then
  echo "Build stopped: poller source checksum differs from the declared Git revision." >&2
  exit 1
fi
if docker image inspect "$image_tag" >/dev/null 2>&1; then
  echo "Build stopped: image tag already exists; tags are immutable in this workflow." >&2
  exit 1
fi

base_id="$(docker image inspect --format '{{.Id}}' "$base_image")"
base_revision="$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$base_image")"
if [[ "$base_revision" != "$expected_base_revision" ]]; then
  echo "Build stopped: base image revision does not match the approved release." >&2
  exit 1
fi

build_context="$(mktemp -d "${TMPDIR:-/tmp}/oristera-poller-build.XXXXXXXX")"
trap 'rm -rf -- "$build_context"' EXIT
install -d -m 0755 "$build_context/app/telegram"
install -m 0644 "$source_root/app/telegram/polling.py" "$build_context/app/telegram/polling.py"
docker build --network none --pull=false \
  --build-arg "BASE_IMAGE=$base_image" \
  --build-arg "BASE_IMAGE_ID=$base_id" \
  --build-arg "BASE_REVISION=$base_revision" \
  --build-arg "SOURCE_REVISION=$source_revision" \
  --file "$dockerfile" \
  --tag "$image_tag" \
  "$build_context"

built_revision="$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$image_tag")"
built_base_id="$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.base.id" }}' "$image_tag")"
if [[ "$built_revision" != "$source_revision" || "$built_base_id" != "$base_id" ]]; then
  echo "Build stopped: candidate image provenance labels do not match the verified inputs." >&2
  exit 1
fi

built_sha="$(docker run --rm --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=16m \
  --entrypoint python3 "$image_tag" -c 'import hashlib; print(hashlib.sha256(open("/app/app/telegram/polling.py", "rb").read()).hexdigest())')"
if [[ "$built_sha" != "$source_sha" ]]; then
  echo "Build stopped: candidate source checksum does not match the reviewed file." >&2
  exit 1
fi

docker run --rm --network none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=16m \
  --entrypoint python3 "$image_tag" -c 'import ast; from pathlib import Path; ast.parse(Path("/app/app/telegram/polling.py").read_text(encoding="utf-8"))'
printf 'Poller image verified: tag=%s revision=%s base_revision=%s source_sha256=%s image_id=%s\n' \
  "$image_tag" "$built_revision" "$base_revision" "$built_sha" \
  "$(docker image inspect --format '{{.Id}}' "$image_tag")"
