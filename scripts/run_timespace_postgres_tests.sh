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
pg_bindir="$(pg_config --bindir)"
timespace_pg_root="$(mktemp -d /tmp/boostudy-timespace-pg.XXXXXX)"
timespace_socket_dir="$timespace_pg_root/socket"
timespace_pg_started=0

cleanup() {
  if [[ "$timespace_pg_started" == 1 ]]; then
    "$pg_bindir/pg_ctl" -D "$timespace_pg_root/data" -m fast -w stop >/dev/null 2>&1 || true
  fi
  rmdir "$timespace_socket_dir" 2>/dev/null || true
  find "$timespace_pg_root" -depth -type f -delete
  find "$timespace_pg_root" -depth -type d -empty -delete
}
trap cleanup EXIT INT TERM

mkdir -m 700 "$timespace_socket_dir"
"$pg_bindir/initdb" -D "$timespace_pg_root/data" -U postgres \
  --auth-local=trust --auth-host=reject --no-locale --encoding=UTF8 >/dev/null
"$pg_bindir/pg_ctl" -D "$timespace_pg_root/data" \
  -l "$timespace_pg_root/postgres.log" \
  -o "-h '' -p 54329 -k $timespace_socket_dir" -w start >/dev/null
timespace_pg_started=1
"$pg_bindir/createdb" -h "$timespace_socket_dir" -p 54329 -U postgres boostudy_test

cd "$repo_dir"
export DATABASE_URL="postgresql://postgres@/boostudy_test?host=$timespace_socket_dir&port=54329"
export BOOSTUDY_ALLOW_TEST_POSTGRES=1
export BOOSTUDY_SKIP_DATABASE_BOOTSTRAP=1
export BOOSTUDY_BACKGROUND_WORKERS_ENABLED=0
export DISABLE_BACKGROUND_WORKERS=1

# The repository's historical chain has a pre-existing fresh-install failure
# (theory migration references ExamCourses before it exists). Build the current
# non-TimeSpace model baseline in this disposable database, stamp its known
# parent revision, then exercise only the new additive migration.
"$python_bin" - <<'PY'
from app import create_app, db

app = create_app()
with app.app_context():
    baseline_tables = [table for table in db.metadata.sorted_tables if not table.name.startswith("timespace_")]
    db.metadata.create_all(bind=db.engine, tables=baseline_tables)
PY
FLASK_APP='app:create_app' "$python_bin" -m flask db stamp 20261205_admin_support_core -d migrations
FLASK_APP='app:create_app' "$python_bin" -m flask db upgrade head -d migrations
FLASK_APP='app:create_app' "$python_bin" -m flask db upgrade head -d migrations

"$python_bin" -m pytest -q tests/v2/test_postgresql_concurrency_sprint2_3_1.py
"$python_bin" -m pytest -q tests/v2/test_timespace_postgresql.py

export ENVIRONMENT=local
export SECRET_KEY=isolated-timespace-postgres-test-only
export QA_TEACHER_PASSWORD="$("$python_bin" -c 'import secrets; print(secrets.token_urlsafe(24))')"
export QA_STUDENT_PASSWORD="$("$python_bin" -c 'import secrets; print(secrets.token_urlsafe(24))')"
"$python_bin" scripts/manage_qa_accounts.py init --env qa --json >/dev/null
"$python_bin" - <<'PY'
from app import create_app
from app.models import Lesson, PersonalCalendar, PersonalEvent, ReminderSchedule, User

app = create_app()
with app.app_context():
    teacher = User.query.filter_by(username="qa_accept_teacher").one()
    users = User.query.filter(User.username.in_(
        ["qa_accept_teacher", "qa_accept_student", *[f"qa_accept_pool_{i:02d}" for i in range(1, 16)]]
    )).count()
    lessons = Lesson.query.filter_by(teacher_id=teacher.id).count()
    calendars = PersonalCalendar.query.filter(PersonalCalendar.owner_user_id.in_([teacher.id])).count()
    events = PersonalEvent.query.filter_by(owner_user_id=teacher.id).count()
    reminders = ReminderSchedule.query.filter_by(owner_user_id=teacher.id).count()
    assert users == 17, f"Expected 17 QA users, got {users}"
    assert lessons == 115, f"Expected 115 QA lessons, got {lessons}"
    assert calendars >= 1 and events >= 1 and reminders >= 1
    print(f"QA seed smoke passed: {users} users, {lessons} lessons, {calendars} calendars, {events} events, {reminders} reminders")
PY
