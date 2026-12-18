#!/usr/bin/env python3
"""Qualify one migration-free release on an isolated, synthetic Sandbox.

The production database is read only for a schema dump and its actual revision.
No application data, credentials, or external network access enter the Sandbox.
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import secrets
import signal
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from runtime_task_contract import ContractError, check_bidirectional_compatibility, export_contract
from release_lifecycle import Lifecycle
from validate_web_only_release import MANIFEST as WEB_ONLY_MANIFEST, validate as validate_web_only


CHECKOUT = Path("/opt/boostudy-release")
STATE = Path("/opt/boostudy/.deploy")
LOCK = Path("/run/lock/boostudy-release.lock")
DATABASE = "boostudy-db-1"
BASE_CHECKS = ("ready", "synthetic_product_smoke", "external_network_isolated",
               "schema_unchanged", "protected_runtime_denied")
CHECKS = (*BASE_CHECKS, "board_worker_persistence")
METADATA_SCRIPTS = {
    "scripts/build_celery_worker_overlay.sh", "scripts/deploy_blue_green.sh",
    "scripts/telegram_poller_transition.py", "scripts/qualify_staged_release.py",
    "scripts/verify_staged_release.py", "scripts/boostudy_release_async.sh",
    "scripts/ops/sandbox_product_smoke.py", "scripts/validate_web_only_release.py",
    "scripts/release_lifecycle.py",
}


class QualificationError(Exception):
    pass


def run(args, *, data=None, timeout=60, check=True):
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    if check and result.returncode:
        command = " ".join(args[:2]) if args[0] == "docker" else args[0]
        raise QualificationError("A required command failed: " + command + ".")
    return result


def output(args, **kwargs):
    return run(args, **kwargs).stdout.decode("utf-8").strip()


def docker(*args, **kwargs):
    return output(["docker", *args], **kwargs)


def source_sql(sql):
    return docker("exec", "-e", "PGOPTIONS=-c default_transaction_read_only=on -c lock_timeout=3000 -c statement_timeout=30000",
                  DATABASE, "sh", "-c",
                  'exec psql -XAt -U "$POSTGRES_USER" -d boostudy_prod -v ON_ERROR_STOP=1 -c "$1"', "sh", sql)


def schema_dump():
    return run(["docker", "exec", "-e",
                "PGOPTIONS=-c default_transaction_read_only=on -c lock_timeout=3000 -c statement_timeout=30000",
                DATABASE, "sh", "-c",
                'exec pg_dump -U "$POSTGRES_USER" -d boostudy_prod --schema-only --no-owner --no-acl --lock-wait-timeout=3s'],
               timeout=90).stdout


def schema_hash(dump):
    # Recent pg_dump releases generate random psql restriction keys.
    normalized = re.sub(rb"(?m)^\\(?:un)?restrict [^\r\n]*[\r\n]*", b"", dump)
    return hashlib.sha256(normalized).hexdigest()


def write_private(path, contents):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(contents)


def inspect_image(image):
    return docker("image", "inspect", "--format", '{{.Id}}|{{index .Config.Labels "org.opencontainers.image.revision"}}', image)


def metadata_overlay(sha, work, web_contract=None):
    """Reuse a qualified base for reviewed source changes without changing its dependencies."""
    color = (STATE / "active_color").read_text().strip()
    if color not in {"blue", "green"}:
        raise QualificationError("Unknown active slot.")
    identity = docker("inspect", "--format",
                      '{{.Image}}|{{index .Config.Labels "org.opencontainers.image.revision"}}',
                      "boostudy_web_" + color).split("|")
    if len(identity) != 2 or not re.fullmatch(r"sha256:[0-9a-f]{64}", identity[0]) or not re.fullmatch(r"[0-9a-f]{40}", identity[1]):
        raise QualificationError("The active image identity is invalid.")
    base_image, base_sha = identity
    git = ["git", "-C", str(CHECKOUT)]
    changes = output([*git, "diff", "--name-status", "--no-renames", base_sha, sha]).splitlines()
    paths = []
    for change in changes:
        fields = change.split("\t")
        if len(fields) != 2 or fields[0] not in {"A", "M"}:
            return None
        path = fields[1]
        if web_contract and path.startswith("docs/"):
            continue
        allowed_web = web_contract and (
            path in web_contract["web_only_files"] or path == WEB_ONLY_MANIFEST
            or path == web_contract["qualification"] or path.startswith(("templates/", "static/"))
        )
        allowed_metadata = not web_contract and (
            path in METADATA_SCRIPTS or path.startswith("tests/")
        )
        if (not (allowed_web or allowed_metadata) or not re.fullmatch(r"[A-Za-z0-9._/-]+", path)
                or ".." in path.split("/")):
            return None
        tree = output([*git, "ls-tree", sha, "--", path])
        if not re.fullmatch(r"100(?:644|755) blob [0-9a-f]{40}\t" + re.escape(path), tree):
            raise QualificationError("A metadata overlay contains a non-regular file.")
        paths.append(path)
    if not paths or len(paths) > 100:
        return None
    record = STATE / "qualified" / (base_sha + ".json")
    try:
        directory = record.parent.lstat()
        if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != 0 or directory.st_mode & 0o077:
            return None
        fd = os.open(record, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd) as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
                return None
            attestation = json.load(stream)
        if (attestation.get("schema_version") != 1 or attestation.get("status") != "PASS"
                or not all(attestation.get("checks", {}).get(key) is True for key in BASE_CHECKS)
                or attestation.get("source_revision") != base_sha
                or attestation.get("web_image_id") != base_image or attestation.get("target_color") != color):
            return None
    except (OSError, ValueError, TypeError):
        return None
    base_tag = "boostudy-web-reserve:" + base_image.split(":")[1]
    existing = run(["docker", "image", "inspect", "--format", "{{.Id}}", base_tag], check=False)
    if existing.returncode == 0:
        if existing.stdout.decode().strip() != base_image:
            raise QualificationError("The reserved base image tag changed.")
    else:
        docker("tag", base_image, base_tag)
    context = work / "metadata-overlay"
    context.mkdir(mode=0o700)
    lines = ["FROM " + base_tag, "ARG SOURCE_REVISION",
             "LABEL org.opencontainers.image.revision=$SOURCE_REVISION"]
    for path in paths:
        destination = context / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(work / "source" / path, destination)
        lines.append("COPY " + json.dumps([path, "/app/" + path]))
    (context / "Dockerfile").write_text("\n".join(lines) + "\n")
    temporary_tag = "boostudy-metadata-overlay:" + sha[:12] + "-" + secrets.token_hex(8)
    if run(["docker", "image", "inspect", temporary_tag], check=False).returncode == 0:
        raise QualificationError("The temporary image tag already exists.")
    try:
        run(["docker", "build", "--network", "none", "--pull=false", "--build-arg", "SOURCE_REVISION=" + sha,
             "--tag", temporary_tag, str(context)], timeout=300)
        image = docker("image", "inspect", "--format", "{{.Id}}", temporary_tag)
        if inspect_image(image) != image + "|" + sha:
            raise QualificationError("The metadata overlay has unexpected provenance.")
        base_info = json.loads(docker("image", "inspect", base_image))[0]
        image_info = json.loads(docker("image", "inspect", image))[0]
        base_layers = base_info["RootFS"]["Layers"]
        layers = image_info["RootFS"]["Layers"]
        if layers[:len(base_layers)] != base_layers or len(layers) <= len(base_layers):
            raise QualificationError("The metadata overlay did not preserve the qualified base.")
        for key in ("Env", "Entrypoint", "Cmd", "User", "WorkingDir", "Healthcheck", "Volumes", "StopSignal"):
            if base_info["Config"].get(key) != image_info["Config"].get(key):
                raise QualificationError("The metadata overlay changed runtime configuration.")
        for path in paths:
            expected = hashlib.sha256((work / "source" / path).read_bytes()).hexdigest()
            actual = docker("run", "--rm", "--network", "none", "--read-only", "--memory", "128m",
                            "--pids-limit", "32", "--entrypoint", "sha256sum", image, "/app/" + path).split()[0]
            if actual != expected:
                raise QualificationError("A metadata overlay file differs from its source.")
        docker("tag", image, "boostudy-staged-web:" + sha)
        return image
    finally:
        run(["docker", "image", "rm", temporary_tag], check=False)


def check_host():
    if os.geteuid() != 0 or output(["hostname", "-f"]) != "prod-01.boostudy.ru":
        raise QualificationError("Unexpected host or user.")
    if "194.190.70.135" not in output(["hostname", "-I"]).split():
        raise QualificationError("Unexpected host address.")
    memory = Path("/proc/meminfo").read_text()
    available = re.search(r"(?m)^MemAvailable:\s+(\d+) kB$", memory)
    if not available or int(available.group(1)) < 4 * 1024 * 1024 or os.getloadavg()[0] >= 4:
        raise QualificationError("Insufficient host headroom for an isolated qualification.")
    if source_sql('SELECT count(*) FROM "Lessons" WHERE status IN (\'in_progress\',\'started\')') != "0":
        raise QualificationError("An active lesson prevents qualification.")


def export_source(sha, branch, destination):
    git = ["git", "-C", str(CHECKOUT)]
    run([*git, "fetch", "--no-tags", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"], timeout=120)
    if output([*git, "rev-parse", f"refs/remotes/origin/{branch}^{{commit}}"]) != sha:
        raise QualificationError("The branch does not identify the requested commit.")
    active = (STATE / "active_color").read_text().strip()
    if active not in {"blue", "green"}:
        raise QualificationError("Unknown active slot.")
    active_image = docker("inspect", "--format", '{{index .Config.Labels "org.opencontainers.image.revision"}}',
                          "boostudy_web_" + active)
    if not re.fullmatch(r"[0-9a-f]{40}", active_image):
        raise QualificationError("Unknown active source revision.")
    changes = output([*git, "diff", "--no-renames", "--name-only", active_image, sha]).splitlines()
    if any(path.startswith(("migrations/", "app/ai_lab/")) or path == "core/db_models.py"
           or re.search(r"tutor.?core|tutor_core", path, re.I) for path in changes):
        raise QualificationError("This qualification cannot change migrations or protected code.")
    destination.mkdir(mode=0o700)
    archive = subprocess.Popen([*git, "archive", "--format=tar", sha], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        extraction = subprocess.run(["tar", "-x", "-C", str(destination)], stdin=archive.stdout,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    finally:
        archive.stdout.close()
    if archive.wait(timeout=30) or extraction.returncode:
        raise QualificationError("Could not export the requested source.")
    return ("green" if active == "blue" else "blue"), active_image


def qualify_web_contract(source):
    worker = docker("inspect", "--format", "{{.Image}}", "boostudy-a01-worker-celery-worker-1")
    poller = docker("inspect", "--format", "{{.Image}}", "boostudy-telegram-poller-1")
    if not all(re.fullmatch(r"sha256:[0-9a-f]{64}", image) for image in (worker, poller)):
        raise QualificationError("The live background image identity is invalid.")
    script = (Path(__file__).parent / "runtime_task_contract.py").read_bytes()
    result = run(["docker", "run", "--rm", "-i", "--network", "none", "--read-only", "--memory", "1g",
                  "--cpus", "1", "--pids-limit", "128", "--entrypoint", "python", worker,
                  "-", "--source-root", "/app"], data=script, timeout=180)
    try:
        check_bidirectional_compatibility(export_contract(source), json.loads(result.stdout))
    except (ContractError, ValueError, TypeError) as error:
        raise QualificationError("Web and live Worker task contracts differ.") from error
    return {"worker_image_id": worker, "poller_image_id": poller}


def build_image(sha, color, work, web_contract=None):
    candidate = "boostudy-staged-web:" + sha
    existing = run(["docker", "image", "inspect", "--format", "{{.Id}}", candidate], check=False)
    if existing.returncode == 0:
        image = existing.stdout.decode().strip()
        if re.fullmatch(r"sha256:[0-9a-f]{64}", image) and inspect_image(image) == image + "|" + sha:
            return image
        raise QualificationError("The existing staged image has unexpected provenance.")
    incremental = metadata_overlay(sha, work, web_contract)
    if incremental:
        return incremental
    source = work / "source"
    write_private(source / ".env.web_runtime", "")
    build_env = work / "build.env"
    write_private(build_env, "EXPECTED_COMMIT_SHA=" + sha + "\nSECRET_KEY=qualification-only\n"
                  "DATABASE_URL=postgresql://unused@localhost/unused\nBOT_INTERNAL_TOKEN=qualification-only\n"
                  "PYTHON_TASK_SANDBOX_TOKEN=qualification-only\n")
    # Compose's default image name is project-service, with service web_<color>.
    tag = "boostudy-web_" + color
    old = docker("image", "inspect", "--format", "{{.Id}}", tag)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", old):
        raise QualificationError("The existing slot image cannot be preserved.")
    docker("tag", old, "boostudy-web-reserve:" + old.split(":")[1])
    slot_image = docker("inspect", "--format", "{{.Image}}", "boostudy_web_" + color)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", slot_image):
        raise QualificationError("The previous slot cannot be preserved.")
    docker("tag", slot_image, "boostudy-web-reserve:" + slot_image.split(":")[1])
    try:
        run(["docker", "compose", "--project-name", "boostudy", "--project-directory", str(source),
             "--env-file", str(build_env), "-f", str(source / "docker-compose.bluegreen.yml"),
             "build", "web_" + color], timeout=1800)
        identity = inspect_image(tag)
        image, _, revision = identity.partition("|")
        if revision != sha or not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
            raise QualificationError("Built image provenance is invalid.")
        docker("tag", image, "boostudy-staged-web:" + sha)
        return image
    finally:
        docker("tag", old, tag)


def web_failure(name):
    state = run(["docker", "inspect", "--format", "{{.State.Status}}|{{.State.ExitCode}}|{{.State.OOMKilled}}", name],
                check=False).stdout.decode("utf-8", "replace").strip()
    logs = run(["docker", "logs", "--tail", "300", name], check=False)
    observed = (logs.stdout + logs.stderr).decode("utf-8", "replace")
    known = ("ModuleNotFoundError", "ImportError", "OperationalError", "PermissionError", "FileNotFoundError",
             "RuntimeError", "ValueError", "KeyError", "ReadOnly", "Worker failed to boot")
    errors = [name for name in known if name in observed]
    safe_state = state if re.fullmatch(r"[a-z]+\|[0-9]+\|(true|false)", state) else "unknown"
    return "Isolated Web did not become ready. State " + safe_state + ". Errors " + ",".join(errors) + "."


def isolated_test(image, revision, dump, work, run_id, web_contract=None, on_testing=None):
    network = "oristera-stage-" + run_id
    names = {kind: network + "-" + kind for kind in ("db", "redis", "web", "peer", "worker")}
    label = "org.oristera.qualification=" + run_id
    password = secrets.token_hex(32)
    db_env, web_env = work / "db.env", work / "web.env"
    write_private(db_env, "POSTGRES_PASSWORD=" + password + "\nPOSTGRES_DB=boostudy_sandbox\n")
    write_private(web_env, "\n".join((
        "ENVIRONMENT=sandbox", "APP_URL=https://sandbox.boostudy.ru",
        "SECRET_KEY=" + secrets.token_hex(32), "BOT_INTERNAL_TOKEN=" + secrets.token_hex(32),
        "PYTHON_TASK_SANDBOX_TOKEN=" + secrets.token_hex(32),
        "TELEGRAM_BOT_USERNAME=oristera_staging_placeholder_bot",
        "TELEGRAM_BOT_TOKEN=000000000:STAGING_ONLY_NO_DELIVERY",
        "DATABASE_URL=postgresql://boostudy_sandbox_runtime:" + password + "@" + names["db"] + "/boostudy_sandbox",
        "REDIS_URL=redis://" + names["redis"] + ":6379/0",
        "SOCKETIO_MESSAGE_QUEUE=redis://" + names["redis"] + ":6379/0",
        "CELERY_BROKER_URL=redis://" + names["redis"] + ":6379/1",
        "CELERY_RESULT_BACKEND=redis://" + names["redis"] + ":6379/2",
        "A05_BOARD_PERSIST_BROKER_URL=redis://" + names["redis"] + ":6379/1",
        "ORISTERA_QUALIFICATION_PEER=" + names["peer"],
        "BOOSTUDY_SKIP_DATABASE_BOOTSTRAP=1", "AUTO_DB_SCHEMA_SYNC=0", "TELEGRAM_DELIVERY_DISABLED=1",
        "SQLITE_DB_PATH=/tmp/unused.db", "ORISTERA_QUALIFICATION=1",
        "TELEGRAM_POLLING_DROP_PENDING_UPDATES=false", "EVENTLET_NO_GREENDNS=yes", "",
    )))
    created_network = False
    created = []
    try:
        created_network = True
        docker("network", "create", "--internal", "--label", label, network)
        if docker("network", "inspect", "--format", "{{.Internal}}", network) != "true":
            raise QualificationError("The staging network is not isolated.")
        pg_image = docker("inspect", "--format", "{{.Image}}", DATABASE)
        common = ("--network", network, "--label", label, "--memory-swap", "1g", "--pids-limit", "128")
        created.append(names["db"])
        docker("run", "-d", "--name", names["db"], *common, "--memory", "1g", "--cpus", "1",
               "--tmpfs", "/var/lib/postgresql/data:rw,nosuid,size=768m", "--env-file", str(db_env), pg_image)
        for _ in range(60):
            if run(["docker", "exec", names["db"], "pg_isready", "-U", "postgres", "-d", "boostudy_sandbox"],
                   check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            raise QualificationError("The isolated database did not start.")
        def sql(statement, database="boostudy_sandbox"):
            data = statement.encode() if isinstance(statement, str) else statement
            return docker("exec", "-i", names["db"], "psql", "-XAt", "-U", "postgres", "-d", database,
                          "-v", "ON_ERROR_STOP=1", data=data, timeout=120)
        sql(dump)
        sql("CREATE ROLE boostudy_sandbox_runtime LOGIN PASSWORD '" + password + "'; "
            "GRANT USAGE ON SCHEMA public TO boostudy_sandbox_runtime; "
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO boostudy_sandbox_runtime; "
            "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO boostudy_sandbox_runtime; "
            "REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM boostudy_sandbox_runtime; "
            "INSERT INTO alembic_version(version_num) VALUES ('" + revision + "'); "
            "DO $$ DECLARE obj record; BEGIN FOR obj IN SELECT c.relname,c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' "
            "AND c.relkind IN ('r','p','S') AND c.relname ~* '(tutor|^ailab|^ai_lab)' LOOP "
            "EXECUTE format('REVOKE ALL ON %s %I FROM PUBLIC, boostudy_sandbox_runtime', "
            "CASE WHEN obj.relkind='S' THEN 'SEQUENCE' ELSE 'TABLE' END, obj.relname); END LOOP; END $$;")
        sql("CREATE DATABASE boostudy_prod;", "postgres")
        sql("CREATE DATABASE boostudy_admin;", "postgres")
        sql("REVOKE CONNECT ON DATABASE boostudy_prod FROM PUBLIC;", "postgres")
        sql("REVOKE CONNECT ON DATABASE boostudy_admin FROM PUBLIC;", "postgres")
        denied = sql("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                     "WHERE n.nspname='public' AND c.relkind IN ('r','p') "
                     "AND c.relname ~* '(tutor|^ailab|^ai_lab)' "
                     "AND has_table_privilege('boostudy_sandbox_runtime', c.oid, 'SELECT,INSERT,UPDATE,DELETE');")
        if denied != "0":
            raise QualificationError("Protected tables are accessible to the staging runtime.")
        redis_image = docker("inspect", "--format", "{{.Image}}", "boostudy-redis-1")
        created.append(names["redis"])
        docker("run", "-d", "--name", names["redis"], "--network", network, "--label", label,
               "--memory", "128m", "--memory-swap", "128m", "--cpus", "0.25", "--pids-limit", "64",
               "--read-only", "--tmpfs", "/data:size=16m", redis_image, "redis-server",
               "--save", "", "--appendonly", "no", "--maxmemory", "64mb", "--maxmemory-policy", "noeviction")
        created.append(names["web"])
        docker("run", "-d", "--name", names["web"], "--network", network, "--label", label,
               "--memory", "1g", "--memory-swap", "1g", "--cpus", "1", "--pids-limit", "128",
               "--read-only", "--tmpfs", "/tmp:size=64m", "--tmpfs", "/app/logs:size=32m",
               "--tmpfs", "/app/uploads:size=64m", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges:true", "--env-file", str(web_env), image,
               "gunicorn", "wsgi:app", "--worker-class", "eventlet", "--workers", "1",
               "--bind", "127.0.0.1:9000", "--timeout", "180")
        for name in (names["db"], names["redis"], names["web"]):
            networks = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", name))
            if set(networks) != {network}:
                raise QualificationError("A staging container has an unexpected network.")
        ready = ("import json,urllib.request; "
                 "r=urllib.request.urlopen('http://127.0.0.1:9000/ready',timeout=15); "
                 "d=json.load(r); assert r.status==200 and all(d['checks'].values()); "
                 "assert urllib.request.urlopen('http://127.0.0.1:9000/health',timeout=10).status==200")
        for _ in range(40):
            if run(["docker", "exec", names["web"], "python", "-B", "-c", ready], check=False, timeout=25).returncode == 0:
                break
            state = docker("inspect", "--format", "{{.State.Status}}", names["web"])
            if state != "running":
                raise QualificationError(web_failure(names["web"]))
            time.sleep(2)
        else:
            raise QualificationError(web_failure(names["web"]))
        created.append(names["peer"])
        docker("run", "-d", "--name", names["peer"], "--network", network, "--label", label,
               "--memory", "1g", "--memory-swap", "1g", "--cpus", "1", "--pids-limit", "128",
               "--read-only", "--tmpfs", "/tmp:size=64m", "--tmpfs", "/app/logs:size=32m",
               "--tmpfs", "/app/uploads:size=64m", "--cap-drop", "ALL",
               "--security-opt", "no-new-privileges:true", "--env-file", str(web_env), image,
               "gunicorn", "wsgi:app", "--worker-class", "eventlet", "--workers", "1",
               "--bind", "0.0.0.0:9000", "--timeout", "180")
        networks = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", names["peer"]))
        if set(networks) != {network}:
            raise QualificationError("The staging Web peer has an unexpected network.")
        for _ in range(40):
            if run(["docker", "exec", names["peer"], "python", "-B", "-c", ready], check=False, timeout=25).returncode == 0:
                break
            if docker("inspect", "--format", "{{.State.Status}}", names["peer"]) != "running":
                raise QualificationError(web_failure(names["peer"]))
            time.sleep(2)
        else:
            raise QualificationError(web_failure(names["peer"]))
        worker_image = docker("inspect", "--format", "{{.Image}}", "boostudy-a01-worker-celery-worker-1")
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", worker_image):
            raise QualificationError("The live Worker image identity is invalid.")
        created.append(names["worker"])
        docker("run", "-d", "--name", names["worker"], "--network", network, "--label", label,
               "--memory", "1536m", "--memory-swap", "1536m", "--cpus", "1", "--pids-limit", "128",
               "--read-only", "--tmpfs", "/tmp:size=64m", "--tmpfs", "/app/logs:size=32m",
               "--tmpfs", "/app/uploads:size=32m", "--tmpfs", "/app/instance:size=32m",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
               "--env-file", str(web_env), worker_image, "celery", "-A", "celery_app.celery",
               "worker", "--loglevel=INFO", "--concurrency=1", "--pool=solo",
               "--without-gossip", "--without-mingle", "--without-heartbeat")
        networks = json.loads(docker("inspect", "--format", "{{json .NetworkSettings.Networks}}", names["worker"]))
        if set(networks) != {network}:
            raise QualificationError("The staging Worker has an unexpected network.")
        for _ in range(90):
            logs = run(["docker", "logs", "--tail", "300", names["worker"]], check=False)
            if b"ready." in logs.stdout + logs.stderr:
                break
            if docker("inspect", "--format", "{{.State.Status}}", names["worker"]) != "running":
                raise QualificationError("The isolated Worker did not start.")
            time.sleep(2)
        else:
            raise QualificationError("The isolated Worker did not become ready.")
        if on_testing:
            on_testing()
        smoke = Path(__file__).parent / "ops/sandbox_product_smoke.py"
        result = run(["docker", "exec", "-i", names["web"], "python", "-B", "-", "--inside-board"],
                     data=smoke.read_bytes(), timeout=600, check=False)
        lines = [line.removeprefix(b"ORISTERA_QA_RESULT ") for line in result.stdout.splitlines()
                 if line.startswith(b"ORISTERA_QA_RESULT ")]
        if len(lines) != 1:
            raise QualificationError("Synthetic product smoke returned no result.")
        smoke_result = json.loads(lines[0])
        if result.returncode or smoke_result.get("status") != "PASS" or smoke_result.get("cleanup") != "revoked":
            failed = [key for key, value in smoke_result.get("checks", {}).items()
                      if re.fullmatch(r"[a-z_]+", key) and value.get("pass") is False]
            error = smoke_result.get("error_type", "")
            error = error if re.fullmatch(r"[A-Za-z]+", error) else "none"
            frames = smoke_result.get("frames", [])
            location = ",".join(str(item["line"]) for item in frames
                                if isinstance(item.get("line"), int))
            raise QualificationError("Synthetic smoke failed. Checks " + ",".join(failed)
                                     + ". Error " + error + ". Lines " + location + ".")
        if smoke_result.get("checks", {}).get("realtime_worker_persistence", {}).get("pass") is not True:
            raise QualificationError("The realtime persistence probe did not pass.")
        logs = run(["docker", "logs", "--tail", "500", names["worker"]], check=False)
        task = b"app.tasks.whiteboard_persistence.persist_cached_board_snapshot_task["
        if not any(task in line and b"succeeded" in line for line in (logs.stdout + logs.stderr).splitlines()):
            raise QualificationError("The isolated Worker did not complete the whiteboard task.")
        if docker("inspect", "--format", "{{.Image}}", "boostudy-a01-worker-celery-worker-1") != worker_image:
            raise QualificationError("The live Worker changed during qualification.")
        if web_contract:
            test = work / "source" / web_contract["qualification"]
            result = run(["docker", "exec", "-i", names["web"], "python", "-B", "-"],
                         data=test.read_bytes(), timeout=300, check=False)
            if result.returncode or b"ORISTERA_RELEASE_QA_PASS" not in result.stdout.splitlines():
                raise QualificationError("The Web-only qualification test failed.")
        return worker_image
    finally:
        cleanup_failed = False
        for name in reversed(created):
            owner = run(["docker", "inspect", "--format", '{{index .Config.Labels "org.oristera.qualification"}}', name],
                        check=False).stdout.decode().strip()
            if owner == run_id:
                cleanup_failed |= run(["docker", "rm", "-f", "-v", name], check=False).returncode != 0
            elif owner:
                cleanup_failed = True
        if created_network:
            owner = run(["docker", "network", "inspect", "--format", '{{index .Labels "org.oristera.qualification"}}', network],
                        check=False).stdout.decode().strip()
            if owner == run_id:
                cleanup_failed |= run(["docker", "network", "rm", network], check=False).returncode != 0
            elif owner:
                cleanup_failed = True
        if cleanup_failed:
            raise QualificationError("Staging cleanup failed.")


def main():
    def interrupt(signum, frame):
        raise QualificationError("Qualification interrupted.")

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("--branch", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.sha) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", args.branch):
        raise SystemExit("Invalid release identity.")
    phase = "host preflight"
    lifecycle = None
    try:
        check_host()
        with LOCK.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with tempfile.TemporaryDirectory(prefix="oristera-stage-", dir="/var/tmp") as tmp:
                work = Path(tmp)
                phase = "source validation"
                color, base_revision = export_source(args.sha, args.branch, work / "source")
                candidate_lifecycle = Lifecycle(owner=0)
                candidate_lifecycle.update(args.sha, "begin", branch=args.branch)
                lifecycle = candidate_lifecycle
                web_contract = validate_web_only(CHECKOUT, base_revision, args.sha)
                background = qualify_web_contract(work / "source") if web_contract else None
                phase = "production schema snapshot"
                revision = source_sql("SELECT version_num FROM alembic_version ORDER BY version_num")
                if not re.fullmatch(r"[A-Za-z0-9_]+", revision):
                    raise QualificationError("The production migration revision is ambiguous.")
                dump = schema_dump()
                if not dump or len(dump) > 32 * 1024 * 1024:
                    raise QualificationError("Unexpected schema snapshot size.")
                fingerprint = schema_hash(dump)
                phase = "image build"
                image = build_image(args.sha, color, work, web_contract)
                lifecycle.update(args.sha, "BUILT", image=image)
                lifecycle.update(args.sha, "STAGING")
                phase = "isolated product checks"
                check_host()
                worker_image = isolated_test(image, revision, dump, work, secrets.token_hex(8), web_contract,
                                             on_testing=lambda: lifecycle.update(args.sha, "TESTING"))
                if web_contract and qualify_web_contract(work / "source") != background:
                    raise QualificationError("The background runtime changed during qualification.")
                phase = "schema consistency"
                if source_sql("SELECT version_num FROM alembic_version ORDER BY version_num") != revision or schema_hash(schema_dump()) != fingerprint:
                    raise QualificationError("The production schema changed during qualification.")
                phase = "attestation"
                directory = STATE / "qualified"
                directory.mkdir(mode=0o700, exist_ok=True)
                info = directory.lstat()
                if not directory.is_dir() or directory.is_symlink() or info.st_uid != 0 or info.st_mode & 0o077:
                    raise QualificationError("The qualification directory is not protected.")
                record = {"schema_version": 1, "status": "PASS", "source_revision": args.sha,
                          "target_color": color, "web_image_id": image, "schema_revision": revision,
                          "schema_sha256": fingerprint, "qualified_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                          "board_worker_image_id": worker_image,
                          "checks": dict.fromkeys(CHECKS, True)}
                if web_contract:
                    record["web_only"] = {"base_revision": base_revision, **background,
                                          "qualification_sha256": web_contract["qualification_sha256"]}
                fd, temporary = tempfile.mkstemp(prefix=".qualification-", dir=directory)
                try:
                    with os.fdopen(fd, "w") as stream:
                        json.dump(record, stream, indent=2)
                        stream.write("\n")
                    os.replace(temporary, directory / (args.sha + ".json"))
                finally:
                    if os.path.exists(temporary):
                        os.unlink(temporary)
                lifecycle.update(args.sha, "READY_FOR_ACCEPTANCE", schema=revision, schema_hash=fingerprint)
                print(json.dumps({"status": "PASS", "source_revision": args.sha, "target_color": color,
                                  "web_image_id": image, "schema_revision": revision}))
    except (QualificationError, OSError, ValueError, subprocess.SubprocessError) as error:
        if lifecycle:
            try:
                lifecycle.update(args.sha, "FAILED", reason=phase.replace(" ", "-"))
            except (OSError, ValueError):
                pass
        detail = " " + str(error) if isinstance(error, QualificationError) else ""
        raise SystemExit("Qualification failed during " + phase + "." + detail + " No traffic was switched.")


if __name__ == "__main__":
    main()
