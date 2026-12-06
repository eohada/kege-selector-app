#!/usr/bin/env bash
set -euo pipefail

repo_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
python_bin="${BOOSTUDY_PYTHON:-$repo_dir/venv/bin/python}"
if [[ ! -x "$python_bin" ]]; then
  python_bin="$(command -v python3 || true)"
fi
if [[ -z "$python_bin" || ! -x "$python_bin" ]]; then
  echo "Set BOOSTUDY_PYTHON to the project's Python environment." >&2
  exit 2
fi
cd "$repo_dir"

# Fail-closed test context: the test app itself uses fresh in-memory SQLite DBs.
export DATABASE_URL='sqlite:///:memory:'
export BOOSTUDY_SKIP_DATABASE_BOOTSTRAP=1
export BOOSTUDY_BACKGROUND_WORKERS_ENABLED=0
export DISABLE_BACKGROUND_WORKERS=1

"$python_bin" -m pytest -q \
  tests/v2/test_timespace_foundation.py \
  tests/v2/test_timespace_reminders.py \
  tests/v2/test_lesson_lifecycle_and_balance.py

exec "$python_bin" -m pytest -q tests/v2/test_timezone_schedule_v2.py \
  -k 'lesson_time_uses_utc_storage_and_iana_display or manual_timezone_persists_in_user_and_profile or schedule_timezone_clean_extraction_and_test_layer'
