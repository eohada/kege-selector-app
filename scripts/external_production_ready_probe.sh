#!/usr/bin/env bash
set -uo pipefail

production_domain="${EXTERNAL_PROBE_DOMAIN:-boostudy.ru}"
production_address="${EXTERNAL_PROBE_ADDRESS:-194.190.70.135}"
production_target="${EXTERNAL_PROBE_HOSTNAME:-prod-01.boostudy.ru}"
failed=0

probe() {
  local domain="$1" path="$2" expected="$3" target="$4" address="${5:-}" code
  local -a resolve=()
  if [[ -n "$address" ]]; then
    resolve=(--resolve "${domain}:443:${address}")
  fi
  code="$(/usr/bin/curl --silent --connect-timeout 2 --max-time 4 \
    "${resolve[@]}" --output /dev/null --write-out '%{http_code}' \
    "https://${domain}${path}" 2>/dev/null || true)"
  if [[ "$code" == "$expected" ]]; then
    printf 'external_probe status=PASS target=%s path=%s http=%s\n' "$target" "$path" "$code"
  else
    printf 'external_probe status=FAIL target=%s path=%s expected=%s http=%s\n' "$target" "$path" "$expected" "${code:-000}"
    failed=1
  fi
}

probe "$production_domain" /ready 200 "$production_target" "$production_address"
probe admin.boostudy.ru /ready 200 admin.boostudy.ru
probe sandbox.boostudy.ru /ready 200 sandbox.boostudy.ru
probe demo.boostudy.ru /ready 404 demo.boostudy.ru
probe livekit.boostudy.ru / 200 livekit.boostudy.ru

if (( failed )); then
  exit 1
fi
printf 'external_probe overall=PASS checks=5\n'
