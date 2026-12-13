#!/usr/bin/env bash
set -euo pipefail

domain="${EXTERNAL_PROBE_DOMAIN:-boostudy.ru}"
address="${EXTERNAL_PROBE_ADDRESS:-194.190.70.135}"
target="${EXTERNAL_PROBE_HOSTNAME:-prod-01.boostudy.ru}"

code="$(/usr/bin/curl \
  --silent \
  --show-error \
  --connect-timeout 5 \
  --max-time 10 \
  --resolve "${domain}:443:${address}" \
  --output /dev/null \
  --write-out '%{http_code}' \
  "https://${domain}/ready")"

if [[ "$code" != 200 ]]; then
  printf 'external_ready status=FAIL http=%s target=%s path=/ready\n' "$code" "$target"
  exit 1
fi

printf 'external_ready status=PASS http=200 target=%s path=/ready\n' "$target"
