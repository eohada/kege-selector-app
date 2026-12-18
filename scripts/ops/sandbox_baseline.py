#!/usr/bin/env python3
"""Prepare and activate an isolated Sandbox without changing production data."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit, urlunsplit

import sandbox_refresh_rehearsal as rehearsal


ROOT = Path("/opt/boostudy/.deploy/sandbox-baseline")
SECRETS = Path("/etc/boostudy-redis")
COMPOSE = Path("/opt/boostudy-infra/ops/compose/production/docker-compose.sandbox-baseline.yml")
NGINX = Path("/etc/nginx/sites-available/boostudy-alias.conf")
STAGE = "boostudy_sandbox_stage_ra092"
LEGACY = "boostudy_sandbox_legacy_ra092"
OLD_WEB = "boostudy-web_sandbox-1"
OLD_WORKER = "boostudy-sandbox-celery-worker-1"
ROLE = "boostudy_sandbox_runtime"
IMAGE_ENV = SECRETS / "oristera-sandbox-images.env"
WEB_ENV = SECRETS / "oristera-sandbox-web.env"
PY_ENV = SECRETS / "oristera-sandbox-python.env"
LIVEKIT = SECRETS / "oristera-sandbox-livekit.yaml"
REDIS_CONF = SECRETS / "oristera-sandbox-redis.conf"
REDIS_DATA = Path("/opt/boostudy/sandbox-redis-ra092")
LOCK = Path("/run/lock/boostudy-release.lock")
STATE = ROOT / "state.json"
SHA = re.compile(r"[0-9a-f]{40}")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
MEDIA_PORTS = ("17881/tcp", "3479/udp", "50100:50130/udp", "30101:30160/udp")
FIREWALL_COMMENT = "ORISTERA Sandbox baseline"


class Failure(Exception):
    pass


def run(args, data=None, timeout=180, check=True):
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise Failure("command-failed-" + args[0])
    return result


def out(args, **kwargs):
    return run(args, **kwargs).stdout.decode().strip()


def inspect(name):
    return json.loads(out(["docker", "inspect", name]))[0]


def private(path, data):
    fd, temp = tempfile.mkstemp(prefix=".oristera-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data.encode() if isinstance(data, str) else data)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def save(state):
    private(STATE, json.dumps(state, sort_keys=True, indent=2) + "\n")


def load():
    if STATE.is_symlink() or not STATE.is_file() or STATE.stat().st_mode & 0o077:
        raise Failure("unprotected-state")
    return json.loads(STATE.read_text())


def check_host():
    if (os.geteuid() != 0 or out(["hostname", "-f"]) != "prod-01.boostudy.ru"
            or "194.190.70.135" not in out(["hostname", "-I"]).split()):
        raise Failure("unexpected-host")


def sql(db, statement):
    data = statement.encode() if isinstance(statement, str) else statement
    result = run(["docker", "exec", "-i", "boostudy-db-1", "sh", "-c",
                  'exec psql -XAt -U "$POSTGRES_USER" -d "$1" -v ON_ERROR_STOP=1 -v VERBOSITY=verbose',
                  "sh", db], data=data, timeout=300, check=False)
    if result.returncode:
        code = re.search(rb"ERROR:\s+([0-9A-Z]{5}):", result.stderr)
        kind = next((name for name in (b"does not exist", b"duplicate key", b"null value",
                    b"invalid input", b"permission denied", b"syntax error")
                     if name in result.stderr.lower()), b"unknown")
        raise Failure("sql-" + (code.group(1).decode() if code else "unknown") + "-"
                      + kind.decode().replace(" ", "-"))
    return result.stdout.decode().strip()


def database_oid(name):
    value = sql("postgres", "SELECT oid FROM pg_database WHERE datname=" + rehearsal.literal(name))
    return int(value) if value.isdigit() else None


def compose(*args):
    for line in IMAGE_ENV.read_text().splitlines():
        _, value = line.split("=", 1)
        match = re.fullmatch(r"oristera-sandbox-locked-[a-z_]+:([0-9a-f]{64})", value)
        if not match or out(["docker", "image", "inspect", "--format", "{{.Id}}", value]) != "sha256:" + match.group(1):
            raise Failure("image-pin-changed")
    return out(["docker", "compose", "--project-name", "oristera-sandbox", "--env-file", str(IMAGE_ENV),
                "-f", str(COMPOSE), *args], timeout=300)


def pin_images(state):
    images = state["images"]
    python_image = images["SANDBOX_PYTHON_IMAGE"]
    if run(["docker", "image", "inspect", python_image], check=False).returncode:
        candidate = "boostudy-python-sandbox-controller:2026-12-a01-v1"
        script = ("import hashlib,pathlib;print(hashlib.sha256(pathlib.Path("
                  "'/opt/boostudy-python-sandbox/python_sandbox_service.py').read_bytes()).hexdigest())")
        running = out(["docker", "exec", "boostudy-python-task-sandbox-a01-1", "python", "-B", "-c", script])
        available = out(["docker", "run", "--rm", "--network", "none", "--read-only", "--cap-drop", "ALL",
                         "--memory", "256m", "--entrypoint", "python", candidate, "-B", "-c", script])
        if not re.fullmatch(r"[0-9a-f]{64}", running) or running != available:
            raise Failure("controller-source-mismatch")
        images["SANDBOX_PYTHON_IMAGE"] = out(["docker", "image", "inspect", "--format", "{{.Id}}", candidate])
    lines = []
    for key, image in images.items():
        if not IMAGE.fullmatch(image):
            raise Failure("invalid-image")
        tag = "oristera-sandbox-locked-" + key.removeprefix("SANDBOX_").removesuffix("_IMAGE").lower() + ":" + image[7:]
        existing = run(["docker", "image", "inspect", "--format", "{{.Id}}", tag], check=False)
        if existing.returncode:
            run(["docker", "tag", image, tag])
        elif existing.stdout.decode().strip() != image:
            raise Failure("image-tag-conflict")
        lines.append(key + "=" + tag + "\n")
    private(IMAGE_ENV, "".join(lines))


def normalized(data):
    return re.sub(rb"(?m)^\\(?:un)?restrict [^\r\n]*[\r\n]*", b"", data)


def dump_sandbox():
    return run(["docker", "exec", "-e",
                "PGOPTIONS=-c default_transaction_read_only=on -c timezone=UTC -c lock_timeout=3000",
                "boostudy-db-1", "sh", "-c",
                'exec pg_dump -U "$POSTGRES_USER" -d boostudy_sandbox --data-only '
                '--no-owner --no-acl --exclude-table=alembic_version'], timeout=180).stdout


def source_schema():
    return run(["docker", "exec", "-e",
                "PGOPTIONS=-c default_transaction_read_only=on -c lock_timeout=3000",
                "boostudy-db-1", "sh", "-c",
                'exec pg_dump -U "$POSTGRES_USER" -d boostudy_prod --schema-only '
                '--no-owner --no-acl --lock-wait-timeout=3s'], timeout=90).stdout


def digest(data):
    return hashlib.sha256(normalized(data)).hexdigest()


def without_sequence_sets(data):
    """Keep COPY payloads intact while omitting obsolete source sequences."""
    result = []
    copying = False
    for line in data.splitlines(keepends=True):
        if copying:
            result.append(line)
            if line.rstrip(b"\r\n") == b"\\.":
                copying = False
        elif line.startswith(b"COPY ") and line.rstrip().endswith(b" FROM stdin;"):
            result.append(line)
            copying = True
        elif not line.startswith(b"SELECT pg_catalog.setval("):
            result.append(line)
    if copying:
        raise Failure("incomplete-copy")
    return b"".join(result)


def scrub_external_links(db):
    if db not in {STAGE, "boostudy_sandbox"}:
        raise Failure("unexpected-scrub-database")
    sql(db, "BEGIN; SET LOCAL lock_timeout='3s'; "
        'UPDATE "Users" SET telegram_link=NULL, telegram_id=NULL, telegram_chat_id=NULL, '
        'tg_auth_key=NULL, tg_id=NULL, schedule_ics_token=NULL '
        'WHERE telegram_link IS NOT NULL OR telegram_id IS NOT NULL OR telegram_chat_id IS NOT NULL '
        'OR tg_auth_key IS NOT NULL OR tg_id IS NOT NULL OR schedule_ics_token IS NOT NULL; '
        'UPDATE "UserProfiles" SET telegram_id=NULL, telegram_chat_id=NULL, telegram_username=NULL, '
        'telegram_link_token=NULL, telegram_link_token_expires=NULL, telegram_link_code=NULL, '
        'telegram_link_code_expires=NULL WHERE telegram_id IS NOT NULL OR telegram_chat_id IS NOT NULL '
        'OR telegram_username IS NOT NULL OR telegram_link_token IS NOT NULL '
        'OR telegram_link_token_expires IS NOT NULL OR telegram_link_code IS NOT NULL '
        'OR telegram_link_code_expires IS NOT NULL; COMMIT;')


def configure(state):
    if any(path.exists() for path in (IMAGE_ENV, WEB_ENV, PY_ENV, LIVEKIT)):
        raise Failure("configuration-already-exists")
    original = inspect(OLD_WEB)
    env = dict(item.split("=", 1) for item in original["Config"]["Env"] if "=" in item)
    db, redis = urlsplit(env["DATABASE_URL"]), urlsplit(env["REDIS_URL"])
    if (db.hostname != "db" or db.path != "/boostudy_sandbox" or db.username != ROLE
            or redis.hostname != "redis-sandbox" or redis.path != "/0"):
        raise Failure("unexpected-sandbox-credentials")
    color = Path("/opt/boostudy/.deploy/active_color").read_text().strip()
    if color not in {"blue", "green"}:
        raise Failure("unexpected-production-slot")
    other = "green" if color == "blue" else "blue"
    web = inspect("boostudy_web_" + color)
    standby = inspect("boostudy_web_" + other)
    worker = inspect("boostudy-a01-worker-celery-worker-1")
    for candidate in (web, standby):
        labels = candidate["Config"].get("Labels") or {}
        revision = labels.get("org.opencontainers.image.revision", "")
        if not SHA.fullmatch(revision):
            raise Failure("unqualified-web")
        record = json.loads((Path("/opt/boostudy/.deploy/qualified") / (revision + ".json")).read_text())
        if (record.get("status") != "PASS" or record.get("web_image_id") != candidate["Image"]
                or record.get("board_worker_image_id") != worker["Image"]):
            raise Failure("unqualified-runtime")
    controller = inspect("boostudy-python-task-sandbox-a01-1")["Image"]
    livekit = inspect("boostudy_livekit")["Image"]
    images = {"SANDBOX_WEB_IMAGE": web["Image"], "SANDBOX_STANDBY_IMAGE": standby["Image"],
              "SANDBOX_WORKER_IMAGE": worker["Image"], "SANDBOX_PYTHON_IMAGE": controller,
              "SANDBOX_LIVEKIT_IMAGE": livekit}
    if not all(IMAGE.fullmatch(value) for value in images.values()):
        raise Failure("invalid-image")
    key, secret, python_token = "os" + secrets.token_hex(12), secrets.token_hex(32), secrets.token_hex(32)
    db_url = urlunsplit((db.scheme, db.netloc.rsplit("@", 1)[0] + "@sandbox-db:5432", db.path, "", ""))
    redis_url = env["REDIS_URL"]
    settings = {
        "ENVIRONMENT": "sandbox", "IS_SANDBOX": "true", "APP_URL": "https://sandbox.boostudy.ru",
        "SECRET_KEY": secrets.token_hex(32), "BOT_INTERNAL_TOKEN": secrets.token_hex(32),
        "CROSS_ENV_LOGIN_SECRET": secrets.token_hex(32), "SANDBOX_ADMIN_TOKEN": secrets.token_hex(32),
        "DATABASE_URL": db_url, "REDIS_URL": redis_url, "SOCKETIO_MESSAGE_QUEUE": redis_url,
        "CELERY_BROKER_URL": redis_url, "CELERY_RESULT_BACKEND": redis_url,
        "A05_BOARD_PERSIST_BROKER_URL": redis_url, "A05_BOARD_PERSIST_USE_CELERY": "1",
        "PYTHON_TASK_SANDBOX_URL": "http://python-task-sandbox-a01:8777",
        "PYTHON_TASK_SANDBOX_TOKEN": python_token, "LIVEKIT_MODE": "enabled",
        "LIVEKIT_URL": "wss://sandbox.boostudy.ru/__oristera-livekit",
        "LIVEKIT_API_KEY": key, "LIVEKIT_API_SECRET": secret, "TELEGRAM_DELIVERY_DISABLED": "1",
        "TELEGRAM_BOT_USERNAME": "oristera_staging_placeholder_bot",
        "TELEGRAM_BOT_TOKEN": "000000000:STAGING_ONLY_NO_DELIVERY",
        "TELEGRAM_DEADLINE_REMINDERS_DISABLED": "1", "TELEGRAM_LESSON_REMINDERS_DISABLED": "1",
        "BOOSTUDY_SKIP_DATABASE_BOOTSTRAP": "1",
        "AUTO_DB_SCHEMA_SYNC": "0", "EVENTLET_NO_GREENDNS": "yes", "PYTHONDONTWRITEBYTECODE": "1",
        "SQLITE_DB_PATH": "/tmp/unused.db", "ORISTERA_SANDBOX_BASELINE": "1",
        "ORISTERA_QUALIFICATION_PEER": "oristera-sandbox-standby",
    }
    if any("\n" in value or "\r" in value for value in settings.values()):
        raise Failure("invalid-environment")
    live_config = {
        "port": 7880, "bind_addresses": ["0.0.0.0"],
        "rtc": {"tcp_port": 17881, "port_range_start": 50100, "port_range_end": 50130,
                "use_external_ip": True},
        "turn": {"enabled": True, "domain": "sandbox.boostudy.ru", "tls_port": 0, "udp_port": 3479,
                 "relay_range_start": 30101, "relay_range_end": 30160, "external_tls": False},
        "keys": {key: secret}, "logging": {"level": "warn"},
    }
    state["images"] = images
    pin_images(state)
    private(WEB_ENV, "".join(k + "=" + v + "\n" for k, v in settings.items()))
    private(PY_ENV, "PYTHON_TASK_SANDBOX_HOST=0.0.0.0\nPYTHON_TASK_SANDBOX_PORT=8777\n"
            "PYTHON_TASK_SANDBOX_IMAGE=boostudy-python-task-sandbox:2026-12-a04-v1\n"
            "PYTHON_TASK_SANDBOX_TOKEN=" + python_token + "\n")
    private(LIVEKIT, json.dumps(live_config))
    compose("config", "--quiet")


def configure_redis(state):
    if state.get("phase") not in {"recovered", "prepared"} or state.get("warm"):
        raise Failure("unexpected-redis-phase")
    if "SANDBOX_REDIS_IMAGE" in state["images"] or REDIS_CONF.exists() or REDIS_DATA.exists():
        raise Failure("redis-configuration-already-exists")
    image = inspect("boostudy-redis-sandbox-1")["Image"]
    if not IMAGE.fullmatch(image):
        raise Failure("invalid-redis-image")
    identity = out(["docker", "run", "--rm", "--network", "none", "--entrypoint", "id", image, "redis"])
    if not identity.startswith("uid=999(redis) gid=1000(redis)"):
        raise Failure("unexpected-redis-user")
    original = WEB_ENV.read_text()
    entries = dict(line.split("=", 1) for line in original.splitlines())
    old = urlsplit(entries["REDIS_URL"])
    if old.hostname != "redis-sandbox" or old.path != "/0":
        raise Failure("unexpected-redis-endpoint")
    password = secrets.token_hex(32)
    for key, index in (("REDIS_URL", 0), ("SOCKETIO_MESSAGE_QUEUE", 0), ("CELERY_BROKER_URL", 1),
                       ("CELERY_RESULT_BACKEND", 2), ("A05_BOARD_PERSIST_BROKER_URL", 1)):
        entries[key] = "redis://:" + password + "@redis-sandbox-ra092:6379/" + str(index)
    private(ROOT / "web-before-redis.env", original)
    REDIS_DATA.mkdir(mode=0o700)
    os.chown(REDIS_DATA, 999, 1000)
    private(REDIS_CONF, "bind 0.0.0.0\nprotected-mode yes\nport 6379\ndir /data\n"
            "requirepass " + password + "\nappendonly yes\nappendfsync everysec\nsave \"\"\n"
            "maxmemory 128mb\nmaxmemory-policy noeviction\n")
    os.chown(REDIS_CONF, 999, 1000)
    REDIS_CONF.chmod(0o400)
    private(WEB_ENV, "".join(key + "=" + value + "\n" for key, value in entries.items()))
    state["images"]["SANDBOX_REDIS_IMAGE"] = image
    pin_images(state)
    compose("config", "--quiet")
    save(state)


def redis_ready():
    values = dict(line.split("=", 1) for line in WEB_ENV.read_text().splitlines())
    password = urlsplit(values["REDIS_URL"]).password or ""
    if not re.fullmatch(r"[0-9a-f]{64}", password):
        raise Failure("unexpected-redis-credential")
    result = run(["docker", "exec", "-i", "oristera-sandbox-redis", "redis-cli"],
                 data=("AUTH " + password + "\nPING\n").encode(), check=False, timeout=5)
    return result.returncode == 0 and result.stdout.rstrip().endswith(b"PONG")


def create_stage(state):
    if database_oid(STAGE) or database_oid(LEGACY):
        raise Failure("reserved-database-name-in-use")
    old, prod = rehearsal.column_map("boostudy_sandbox"), rehearsal.column_map("boostudy_prod")
    if any(rehearsal.PROTECTED.search(table) for table, _ in old):
        raise Failure("protected-source-present")
    tables = {table for table, _ in old if table != "alembic_version"}
    if not tables <= {table for table, _ in prod}:
        raise Failure("unknown-source-table")
    if set(old) - set(prod) != {("UserProfiles", "discord_id"), ("UserProfiles", "telegram_username")}:
        raise Failure("unreviewed-removed-column")
    for key in old.keys() & prod.keys():
        if old[key]["udt_name"] != prod[key]["udt_name"] and (
                old[key]["udt_name"], prod[key]["udt_name"]) != ("timestamptz", "timestamp"):
            raise Failure("unreviewed-type-change")
    revision = rehearsal.source("boostudy_prod", "SELECT version_num FROM alembic_version")
    if not re.fullmatch(r"[A-Za-z0-9_]+", revision):
        raise Failure("invalid-revision")
    schema, data = source_schema(), dump_sandbox()
    if len(schema) > 32 * 1024**2 or len(data) > 128 * 1024**2:
        raise Failure("oversized-snapshot")
    before = rehearsal.counts(tables, lambda q: rehearsal.source("boostudy_sandbox", q))
    state["phase"] = "creating-stage"
    state["stage_valid"] = False
    state["source_oid"] = database_oid("boostudy_sandbox")
    save(state)
    sql("postgres", "CREATE DATABASE " + STAGE + ";")
    state["stage_oid"] = database_oid(STAGE)
    save(state)
    sql("postgres", "REVOKE ALL ON DATABASE " + STAGE + " FROM PUBLIC; GRANT CONNECT ON DATABASE "
        + STAGE + " TO " + ROLE + ";")
    sql(STAGE, schema)
    sql(STAGE, "INSERT INTO alembic_version(version_num) VALUES (" + rehearsal.literal(revision) + "); "
        'ALTER TABLE "UserProfiles" ADD COLUMN discord_id varchar, ADD COLUMN telegram_username varchar; '
        'ALTER TABLE "StudentTaskSeen" ALTER COLUMN last_seen_at SET DEFAULT TIMESTAMP \'1970-01-01\';')
    sql(STAGE, b"SET session_replication_role=replica; SET timezone='UTC';\n" + without_sequence_sets(data)
        + b"\nSET session_replication_role=origin;\n")
    scrub_external_links(STAGE)
    sql(STAGE, 'UPDATE "StudentTaskSeen" SET last_seen_at=created_at; '
        'ALTER TABLE "StudentTaskSeen" ALTER COLUMN last_seen_at DROP DEFAULT;')
    query = lambda q: sql(STAGE, q)
    rehearsal.align_sequences(query)
    after = rehearsal.counts(tables, query)
    if before != after or digest(data) != digest(dump_sandbox()):
        raise Failure("source-changed-during-copy")
    fk_count = rehearsal.validate_foreign_keys(query, batch_size=32)
    sql(STAGE, "GRANT USAGE ON SCHEMA public TO " + ROLE + "; "
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO " + ROLE + "; "
        "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO " + ROLE + "; "
        "REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM " + ROLE + "; "
        "DO $$ DECLARE obj record; BEGIN FOR obj IN SELECT c.relname,c.relkind FROM pg_class c "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' "
        "AND c.relkind IN ('r','p','S') AND c.relname ~* '(tutor|^ailab|^ai_lab)' LOOP "
        "EXECUTE format('REVOKE ALL ON %s %I FROM PUBLIC, " + ROLE + "', "
        "CASE WHEN obj.relkind='S' THEN 'SEQUENCE' ELSE 'TABLE' END,obj.relname); END LOOP; END $$;")
    denied = query("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                   "WHERE n.nspname='public' AND c.relkind IN ('r','p') "
                   "AND c.relname ~* '(tutor|^ailab|^ai_lab)' AND has_table_privilege('"
                   + ROLE + "',c.oid,'SELECT,INSERT,UPDATE,DELETE')")
    if denied != "0":
        raise Failure("protected-tables-accessible")
    state.update(phase="prepared", stage_valid=True, source_digest=digest(data), schema_digest=digest(schema),
                 tables=len(before), rows=sum(before.values()), foreign_keys=fk_count, revision=revision)
    save(state)


def drop_stage(state):
    oid = database_oid(STAGE)
    if oid is None:
        return
    if oid != state.get("stage_oid"):
        raise Failure("stage-identity-changed")
    state["stage_valid"] = False
    save(state)
    sql("postgres", "DROP DATABASE " + STAGE + ";")
    state.pop("stage_oid", None)
    save(state)


def sandbox_idle(worker=OLD_WORKER):
    active = rehearsal.source("boostudy_sandbox", active_lessons_query())
    if active != "0":
        raise Failure("sandbox-has-active-lessons")
    script = """import os,logging
logging.disable(logging.CRITICAL)
import redis
from celery_app import celery
celery.conf.update(broker_url=os.environ['CELERY_BROKER_URL'],
                   result_backend=os.environ['CELERY_RESULT_BACKEND'])
c=celery.control.inspect(timeout=4)
for method in (c.active,c.reserved,c.scheduled):
    replies=method()
    assert replies and len(replies)==1 and not any(replies.values())
r=redis.Redis.from_url(os.environ['CELERY_BROKER_URL'])
for k in r.scan_iter(match='celery*'):
    if r.type(k)==b'list': assert r.llen(k)==0
assert r.hlen('unacked')==0
leases=redis.Redis.from_url(os.environ['REDIS_URL'])
assert not any(True for _ in leases.scan_iter(match='*lease*'))
"""
    run(["docker", "exec", "-i", worker, "python", "-B", "-"], data=script.encode(), timeout=45)


def active_lessons_query():
    return ('SELECT count(*) FROM "Lessons" WHERE status IN (\'in_progress\',\'started\') '
            "AND (lesson_date IS NULL OR lesson_date + coalesce(duration,180) * interval '1 minute' "
            ">= now() - interval '2 hours')")


def close_firewall(state):
    for port in state.get("firewall_ports", []):
        run(["ufw", "--force", "delete", "allow", port], check=False)
    state["firewall_ports"] = []
    state["warm"] = False
    save(state)


def stop_new():
    compose("--profile", "standby", "stop", "--timeout", "120", "web", "worker", "standby")
    compose("stop", "--timeout", "15", "db-proxy", "python", "livekit", "redis")


def warm(state):
    if state.get("phase") != "prepared" or state.get("warm"):
        raise Failure("unexpected-warm-phase")
    available = re.search(r"(?m)^MemAvailable:\s+(\d+) kB$", Path("/proc/meminfo").read_text())
    if not available or int(available.group(1)) < 4 * 1024 * 1024 or os.getloadavg()[0] >= 4:
        raise Failure("insufficient-headroom")
    status = out(["ufw", "status"])
    if not status.startswith("Status: active"):
        raise Failure("firewall-inactive")
    if any(port in status for port in MEDIA_PORTS):
        raise Failure("media-firewall-rule-already-exists")
    state["firewall_ports"] = []
    save(state)
    try:
        for port in MEDIA_PORTS:
            run(["ufw", "allow", port, "comment", FIREWALL_COMMENT])
            state["firewall_ports"].append(port)
            save(state)
        compose("up", "-d", "--no-build", "--pull", "never", "db-proxy", "python", "livekit", "redis")
        for _ in range(30):
            probe = ("import urllib.request; "
                     "assert urllib.request.urlopen('http://127.0.0.1:17880',timeout=3).status==200")
            python_probe = ("import urllib.request; "
                            "assert urllib.request.urlopen('http://127.0.0.1:8777/health',timeout=3).status==200")
            media = run(["python3", "-c", probe], check=False, timeout=5)
            controller = run(["docker", "exec", "oristera-sandbox-python", "python", "-B", "-c", python_probe],
                             check=False, timeout=8)
            if not media.returncode and not controller.returncode and redis_ready():
                state["warm"] = True
                save(state)
                return
            time.sleep(2)
        raise Failure("sandbox-services-not-ready")
    except BaseException:
        try:
            compose("stop", "--timeout", "15", "db-proxy", "python", "livekit", "redis")
        finally:
            close_firewall(state)
        raise


def refresh_proxy(state):
    if state.get("phase") != "prepared" or not state.get("warm"):
        raise Failure("unexpected-proxy-phase")
    for name in ("oristera-sandbox-web", "oristera-sandbox-worker", "oristera-sandbox-standby"):
        found = run(["docker", "inspect", "--format", "{{.State.Status}}", name], check=False)
        if not found.returncode and found.stdout.strip() == b"running":
            raise Failure("sandbox-runtime-already-running")
    compose("up", "-d", "--no-build", "--pull", "never", "--no-deps", "--force-recreate", "db-proxy")
    state["preflight"] = False
    save(state)


def stop_old(state):
    sandbox_idle()
    state["old_policies"] = {name: inspect(name)["HostConfig"]["RestartPolicy"]["Name"]
                             for name in (OLD_WEB, OLD_WORKER)}
    state["phase"] = "stopping-old"
    save(state)
    for name in (OLD_WEB, OLD_WORKER):
        run(["docker", "update", "--restart=no", name])
    run(["docker", "stop", "--time", "120", OLD_WEB, OLD_WORKER], timeout=150)
    if rehearsal.source("boostudy_sandbox", active_lessons_query()) != "0":
        raise Failure("sandbox-activity-during-stop")
    if sql("postgres", "SELECT count(*) FROM pg_stat_activity WHERE datname='boostudy_sandbox' "
           "AND backend_type='client backend' AND pid<>pg_backend_pid()") != "0":
        raise Failure("sandbox-connections-remain")
    state["phase"] = "old-stopped"
    save(state)


def preflight(state):
    if state.get("phase") != "prepared" or not state.get("warm") or not state.get("stage_valid", True):
        raise Failure("unexpected-preflight-phase")
    if database_oid(STAGE) != state.get("stage_oid"):
        raise Failure("stage-identity-changed")
    values = WEB_ENV.read_text().splitlines()
    changed = []
    for line in values:
        key, value = line.split("=", 1)
        if key == "DATABASE_URL":
            url = urlsplit(value)
            if url.hostname != "sandbox-db" or url.path != "/boostudy_sandbox":
                raise Failure("unexpected-sandbox-credentials")
            value = urlunsplit((url.scheme, url.netloc, "/" + STAGE, "", ""))
        changed.append(key + "=" + value + "\n")
    name = "oristera-sandbox-preflight-" + secrets.token_hex(8)
    with tempfile.TemporaryDirectory(prefix="oristera-preflight-", dir="/run") as tmp:
        env = Path(tmp) / "web.env"
        private(env, "".join(changed))
        try:
            run(["docker", "run", "-d", "--name", name, "--label", "org.oristera.sandbox-preflight=1",
                 "--network", "boostudy_sandbox_runtime", "--read-only", "--cap-drop", "ALL",
                 "--security-opt", "no-new-privileges:true", "--memory", "1g", "--memory-swap", "1g",
                 "--cpus", "1", "--pids-limit", "128", "--tmpfs", "/tmp:size=64m,nosuid",
                 "--tmpfs", "/app/instance:size=16m,nosuid", "--tmpfs", "/app/logs:size=32m,nosuid",
                 "--tmpfs", "/app/uploads:size=16m,nosuid", "--tmpfs", "/app/app/static/uploads:size=16m,nosuid",
                 "--env-file", str(env), state["images"]["SANDBOX_WEB_IMAGE"],
                 "gunicorn", "wsgi:app", "--worker-class", "eventlet", "--workers", "1",
                 "--bind", "0.0.0.0:9000", "--timeout", "180"])
            ready(name)
            probe = """import os,logging
logging.disable(logging.CRITICAL)
from wsgi import app
from app.models import db
from sqlalchemy import text
from app.python_sandbox_client import run_python_raw
from celery_app import celery
import psycopg2
with app.app_context():
    assert db.session.execute(text('SELECT current_database(), current_user')).one() == ('boostudy_sandbox_stage_ra092','boostudy_sandbox_runtime')
    assert not db.session.execute(text("SELECT has_database_privilege(current_user,'boostudy_prod','CONNECT')")).scalar()
    try:
        unexpected=psycopg2.connect(os.environ['DATABASE_URL'].rsplit('/',1)[0]+'/postgres',connect_timeout=3)
    except psycopg2.OperationalError:
        pass
    else:
        unexpected.close()
        raise RuntimeError('Sandbox proxy accepted an unrelated database')
    celery.loader.import_default_modules()
    assert 'app.tasks.whiteboard_persistence.persist_cached_board_snapshot_task' in celery.tasks
    result=run_python_raw('print(42)',stdin='',timeout_seconds=2)
    assert result.get('ok') and result.get('stdout','').strip()=='42'
"""
            run(["docker", "exec", "-i", name, "python", "-B", "-"], data=probe.encode(), timeout=90)
            worker_probe = """import logging
logging.disable(logging.CRITICAL)
from wsgi import app
from celery_app import celery
celery.loader.import_default_modules()
assert 'app.tasks.whiteboard_persistence.persist_cached_board_snapshot_task' in celery.tasks
assert 'app.tasks.code_check.check_code_task' in celery.tasks
"""
            run(["docker", "run", "--rm", "-i", "--network", "boostudy_sandbox_runtime", "--read-only",
                 "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--memory", "1g",
                 "--memory-swap", "1g", "--cpus", "1", "--pids-limit", "128",
                 "--tmpfs", "/tmp:size=64m,nosuid", "--tmpfs", "/app/instance:size=16m,nosuid",
                 "--tmpfs", "/app/logs:size=32m,nosuid", "--tmpfs", "/app/uploads:size=16m,nosuid",
                 "--tmpfs", "/app/app/static/uploads:size=16m,nosuid", "--env-file", str(env),
                 state["images"]["SANDBOX_WORKER_IMAGE"], "python", "-B", "-"],
                data=worker_probe.encode(), timeout=90)
            state["preflight"] = True
            save(state)
        finally:
            owner = run(["docker", "inspect", "--format", '{{index .Config.Labels "org.oristera.sandbox-preflight"}}',
                         name], check=False)
            if not owner.returncode and owner.stdout.strip() == b"1":
                run(["docker", "rm", "-f", "-v", name])


def restore_old(state):
    for name, policy in state.get("old_policies", {}).items():
        run(["docker", "update", "--restart=" + policy, name])
        run(["docker", "start", name])


def switch_databases(state):
    if database_oid("boostudy_sandbox") != state["source_oid"] or database_oid(STAGE) != state["stage_oid"]:
        raise Failure("database-identity-changed")
    state["phase"] = "renaming"
    save(state)
    sql("postgres", "BEGIN; ALTER DATABASE boostudy_sandbox RENAME TO " + LEGACY
        + "; ALTER DATABASE " + STAGE + " RENAME TO boostudy_sandbox; "
        "REVOKE CONNECT ON DATABASE " + LEGACY + " FROM PUBLIC, " + ROLE + "; COMMIT;")
    state["phase"] = "databases-switched"
    save(state)


def restore_databases(state):
    if database_oid("boostudy_sandbox") == state.get("stage_oid") and database_oid(LEGACY) == state.get("source_oid"):
        sql("postgres", "BEGIN; ALTER DATABASE boostudy_sandbox RENAME TO " + STAGE
            + "; ALTER DATABASE " + LEGACY + " RENAME TO boostudy_sandbox; "
            "GRANT CONNECT ON DATABASE boostudy_sandbox TO " + ROLE + "; COMMIT;")
        state["stage_valid"] = False
        save(state)


def smoke_failure(report):
    error = report.get("error_type", "check-failed")
    if not isinstance(error, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,60}", error):
        error = "check-failed"
    failed = sorted(name for name, check in report.get("checks", {}).items()
                    if re.fullmatch(r"[a-z_]{1,60}", name) and isinstance(check, dict) and check.get("pass") is False)
    frames = report.get("frames", [])
    lines = [str(frame["line"]) for frame in frames[-2:]
             if isinstance(frame, dict) and isinstance(frame.get("line"), int)]
    detail = report.get("probe_detail", "")
    detail = detail if isinstance(detail, str) and re.fullmatch(r"[a-z0-9-]{1,100}", detail) else ""
    return ("sandbox-smoke-" + error + ("-" + ",".join(failed) if failed else "")
            + ("-" + detail if detail else "") + ("-line-" + "-".join(lines) if lines else ""))


def ready(name):
    check = ("import json,urllib.request; "
             "r=urllib.request.urlopen('http://127.0.0.1:9000/ready',timeout=15); "
             "assert r.status==200 and all(json.load(r)['checks'].values())")
    for _ in range(60):
        if run(["docker", "exec", name, "python", "-B", "-c", check], check=False, timeout=25).returncode == 0:
            return
        if inspect(name)["State"]["Status"] != "running":
            logs = run(["docker", "logs", "--tail", "250", name], check=False)
            output = (logs.stdout + logs.stderr).decode("utf-8", "replace")
            errors = re.findall(r"(?m)^\s*([A-Za-z_][\w.]*(?:Error|Exception)):", output)
            frames = re.findall(r'File "(/app/[^"]+)", line (\d+), in (\w+)', output)
            location = (Path(frames[-1][0]).name + "-" + frames[-1][1]) if frames else "unknown"
            raise Failure("web-" + (errors[-1] if errors else "exited") + "-" + location)
        time.sleep(2)
    raise Failure("web-not-ready")


def worker_ready():
    probe = """import os,logging,runpy
logging.disable(logging.CRITICAL)
from celery_app import celery
expected=runpy.run_path('/oristera/sandbox_worker.py')['TASKS']
reply=celery.control.inspect(timeout=3).registered()
assert reply and len(reply)==1
actual={name for names in reply.values() for name in names if name.startswith('app.')}
assert actual==expected
"""
    for _ in range(30):
        state = inspect("oristera-sandbox-worker")
        if state["RestartCount"] or state["State"]["Status"] != "running":
            raise Failure("sandbox-worker-restarted")
        result = run(["docker", "exec", "-i", "oristera-sandbox-worker", "python", "-B", "-"],
                     data=probe.encode(), check=False, timeout=15)
        if result.returncode == 0:
            return
        time.sleep(2)
    raise Failure("sandbox-worker-not-ready")


def nginx_candidate(original, port):
    pattern = r"(?ms)(^server\s*\{[^{}]*?server_name sandbox\.boostudy\.ru;.*?^\})"
    found = list(re.finditer(pattern, original))
    if len(found) != 1:
        raise Failure("unexpected-nginx-vhost")
    block = found[0].group()
    if block.count("proxy_pass http://127.0.0.1:9000;") != 1 or "/__oristera-livekit/" in block:
        raise Failure("unexpected-nginx-upstream")
    block = block.replace("proxy_pass http://127.0.0.1:9000;", f"proxy_pass http://127.0.0.1:{port};")
    block = block.replace("    location / {", """    location ^~ /__oristera-livekit/ {
        proxy_pass http://127.0.0.1:17880/;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_read_timeout 3600s;
    }

    location / {""", 1)
    block = block.replace("        proxy_http_version 1.1;", "        proxy_http_version 1.1;", 1)
    block = block.replace("        proxy_set_header X-Forwarded-Proto $scheme;",
                          '        proxy_set_header X-Forwarded-Proto $scheme;\n'
                          '        proxy_set_header Upgrade $http_upgrade;\n'
                          '        proxy_set_header Connection "upgrade";\n'
                          '        proxy_read_timeout 3600s;')
    return original[:found[0].start()] + block + original[found[0].end():]


def write_nginx(content):
    mode = NGINX.stat().st_mode & 0o777
    original = NGINX.read_bytes()

    def replace(data):
        fd, temp = tempfile.mkstemp(prefix=".oristera-", dir=NGINX.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data.encode() if isinstance(data, str) else data)
            os.chmod(temp, mode)
            os.replace(temp, NGINX)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    replace(content)
    try:
        run(["nginx", "-t"])
        run(["systemctl", "reload", "nginx"])
    except Exception:
        replace(original)
        run(["nginx", "-t"])
        run(["systemctl", "reload", "nginx"])
        raise


def activate(state):
    if (state.get("phase") != "prepared" or not state.get("warm") or not state.get("preflight")
            or database_oid(STAGE) != state.get("stage_oid")):
        raise Failure("stage-not-prepared")
    original = NGINX.read_text()
    candidate = nginx_candidate(original, 19000)
    private(ROOT / "nginx-original.conf", original)
    private(ROOT / "nginx-candidate.conf", candidate)
    compose("config", "--quiet")
    try:
        stop_old(state)
        if digest(dump_sandbox()) != state["source_digest"] or digest(source_schema()) != state["schema_digest"]:
            drop_stage(state)
            create_stage(state)
        switch_databases(state)
        compose("--profile", "standby", "up", "-d", "--no-build", "--pull", "never")
        ready("oristera-sandbox-web")
        ready("oristera-sandbox-standby")
        worker_ready()
        smoke = Path(__file__).with_name("sandbox_product_smoke.py").read_bytes()
        result = run(["docker", "exec", "-i", "oristera-sandbox-web", "python", "-B", "-", "--inside-board"],
                     data=smoke, timeout=240, check=False)
        lines = [line.removeprefix(b"ORISTERA_QA_RESULT ") for line in result.stdout.splitlines()
                 if line.startswith(b"ORISTERA_QA_RESULT ")]
        if len(lines) != 1:
            raise Failure("sandbox-smoke-no-result")
        report = json.loads(lines[0])
        if result.returncode or report.get("status") != "PASS" or report.get("cleanup") != "revoked":
            raise Failure(smoke_failure(report))
        state["phase"] = "publishing"
        save(state)
        write_nginx(candidate)
        state["phase"] = "live"
        state["smoke"] = report
        save(state)
    except BaseException:
        if state.get("phase") not in {"publishing", "live"} and state.get("old_policies"):
            stop_new()
            restore_databases(state)
            restore_old(state)
            close_firewall(state)
            state["phase"] = "recovered"
            save(state)
        raise


def recover(state):
    phase = state.get("phase")
    if phase in {"publishing", "live", "live-on-standby"}:
        if database_oid("boostudy_sandbox") != state.get("stage_oid"):
            raise Failure("live-database-identity-changed")
        ready("oristera-sandbox-web")
        ready("oristera-sandbox-standby")
        if phase == "publishing":
            original = (ROOT / "nginx-original.conf").read_text()
            candidate = (ROOT / "nginx-candidate.conf").read_text()
            if NGINX.read_text() not in {original, candidate}:
                raise Failure("nginx-configuration-changed")
            write_nginx(candidate)
            state["phase"] = "live"
            save(state)
        return
    if phase not in {"stopping-old", "old-stopped", "creating-stage", "prepared",
                     "renaming", "databases-switched", "recovered"}:
        raise Failure("unexpected-recovery-phase")
    if state.get("old_policies"):
        if NGINX.read_text() != (ROOT / "nginx-original.conf").read_text():
            raise Failure("possible-public-writes")
        stop_new()
        restore_databases(state)
        if database_oid("boostudy_sandbox") != state.get("source_oid"):
            raise Failure("original-database-identity-changed")
        restore_old(state)
        close_firewall(state)
        state["phase"] = "recovered"
        save(state)


def rearm(state):
    if (state.get("phase") != "recovered" or database_oid("boostudy_sandbox") != state.get("source_oid")
            or database_oid(STAGE) != state.get("stage_oid") or database_oid(LEGACY)):
        raise Failure("recovered-identity-changed")
    if NGINX.read_text() != (ROOT / "nginx-original.conf").read_text():
        raise Failure("nginx-configuration-changed")
    for name in (OLD_WEB, OLD_WORKER):
        if inspect(name)["State"]["Status"] != "running":
            raise Failure("original-runtime-not-running")
    rebuild = state.get("stage_valid", False) is not True or bool(state.get("old_policies"))
    state.pop("old_policies", None)
    state["warm"] = False
    state["preflight"] = False
    if rebuild:
        drop_stage(state)
        state["phase"] = "configured"
        save(state)
        create_stage(state)
    else:
        state["phase"] = "prepared"
    save(state)


def rollback(state):
    if state.get("phase") != "live" or "active_port" in state:
        raise Failure("rollback-requires-live-state")
    ready("oristera-sandbox-standby")
    current = NGINX.read_text()
    candidate = (ROOT / "nginx-candidate.conf").read_text()
    if current != candidate or current.count("proxy_pass http://127.0.0.1:19000;") != 1:
        raise Failure("nginx-configuration-changed")
    write_nginx(current.replace("proxy_pass http://127.0.0.1:19000;",
                                "proxy_pass http://127.0.0.1:19001;"))
    state["phase"] = "live-on-standby"
    save(state)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("configure", "configure-redis", "pin", "prepare", "warm", "refresh-proxy", "preflight", "activate", "rollback", "recover", "rearm", "scrub-links", "status"))
    args = parser.parse_args()
    check_host()
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if ROOT.is_symlink() or ROOT.stat().st_uid != 0 or ROOT.stat().st_mode & 0o077:
        raise Failure("unprotected-state-directory")
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "configure":
            if STATE.exists():
                raise Failure("state-already-exists")
            state = {"phase": "configuring"}
            configure(state)
            state["phase"] = "configured"
            save(state)
        else:
            state = load()
            if args.action == "configure-redis":
                configure_redis(state)
            elif args.action == "pin":
                if state["phase"] not in {"configured", "prepared"} or state.get("warm"):
                    raise Failure("unexpected-pin-phase")
                pin_images(state)
                compose("config", "--quiet")
                save(state)
            elif args.action == "prepare":
                if state["phase"] == "creating-stage" and state.get("stage_oid"):
                    drop_stage(state)
                    state["phase"] = "configured"
                    save(state)
                if state["phase"] != "configured":
                    raise Failure("unexpected-phase")
                create_stage(state)
            elif args.action == "activate":
                activate(state)
            elif args.action == "warm":
                warm(state)
            elif args.action == "refresh-proxy":
                refresh_proxy(state)
            elif args.action == "preflight":
                preflight(state)
            elif args.action == "rollback":
                rollback(state)
            elif args.action == "recover":
                recover(state)
            elif args.action == "rearm":
                rearm(state)
            elif args.action == "scrub-links":
                if (state["phase"] not in {"live", "live-on-standby"}
                        or database_oid("boostudy_sandbox") != state.get("stage_oid")
                        or rehearsal.source("boostudy_sandbox", active_lessons_query()) != "0"):
                    raise Failure("unexpected-live-database-or-active-lessons")
                scrub_external_links("boostudy_sandbox")
        print(json.dumps({key: state[key] for key in ("phase", "tables", "rows", "foreign_keys", "revision")
                          if key in state}, sort_keys=True))


if __name__ == "__main__":
    def interrupt(*_):
        raise Failure("interrupted")

    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, interrupt)
    try:
        main()
    except Exception as error:
        reason = str(error) if isinstance(error, Failure) else type(error).__name__
        print(json.dumps({"status": "FAIL", "reason": reason}), file=sys.stderr)
        raise SystemExit(1) from None
