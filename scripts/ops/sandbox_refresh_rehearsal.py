#!/usr/bin/env python3
"""Rehearse a Sandbox schema refresh without changing any existing database."""
import fcntl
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


PROTECTED = re.compile(r"tutor|^ailab|^ai_lab", re.I)
PHASE = "initialization"


class RehearsalError(Exception):
    pass


def command(args, data=None, timeout=120):
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    if result.returncode:
        relation = re.search(rb'relation "([A-Za-z0-9_.]+)" does not exist', result.stderr)
        if relation:
            raise RehearsalError("missing-relation-" + relation.group(1).decode())
        code = re.search(rb"ERROR:\s+([0-9A-Z]{5})(?::|\s|$)", result.stderr)
        raise RehearsalError(code.group(1).decode() if code else "command-failed")
    return result.stdout


def text(args, **kwargs):
    return command(args, **kwargs).decode().strip()


def source(db, sql):
    return text(["docker", "exec", "-e",
                 "PGOPTIONS=-c default_transaction_read_only=on -c lock_timeout=3000 -c statement_timeout=30000",
                 "boostudy-db-1", "sh", "-c",
                 'exec psql -XAt -U "$POSTGRES_USER" -d "$1" -v ON_ERROR_STOP=1 -c "$2"',
                 "sh", db, sql])


def ident(value):
    return '"' + value.replace('"', '""') + '"'


def literal(value):
    return "'" + value.replace("'", "''") + "'"


def column_map(db):
    sql = """SELECT coalesce(json_agg(row_to_json(c)), '[]') FROM
        (SELECT table_name,column_name,udt_name,is_nullable,column_default
         FROM information_schema.columns WHERE table_schema='public') c"""
    return {(r["table_name"], r["column_name"]): r for r in json.loads(source(db, sql))}


def counts(tables, query):
    parts = ["SELECT " + literal(t) + " AS name, count(*) AS n FROM public." + ident(t)
             for t in sorted(tables)]
    return json.loads(query("SELECT coalesce(json_object_agg(name,n),'{}') FROM (" +
                            " UNION ALL ".join(parts) + ") q"))


def validate_foreign_keys(query, batch_size=1):
    sql = """SELECT coalesce(json_agg(row_to_json(x)), '[]') FROM (
        SELECT n.nspname AS sn,r.relname AS st,fn.nspname AS rn,fr.relname AS rt,
          c.confmatchtype AS match,
          (SELECT json_agg(json_build_array(a.attname,b.attname) ORDER BY i.ord)
           FROM unnest(c.conkey,c.confkey) WITH ORDINALITY AS i(a,b,ord)
           JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=i.a
           JOIN pg_attribute b ON b.attrelid=c.confrelid AND b.attnum=i.b) AS cols
        FROM pg_constraint c JOIN pg_class r ON r.oid=c.conrelid
        JOIN pg_namespace n ON n.oid=r.relnamespace
        JOIN pg_class fr ON fr.oid=c.confrelid JOIN pg_namespace fn ON fn.oid=fr.relnamespace
        WHERE c.contype='f' AND n.nspname='public') x"""
    constraints = json.loads(query(sql))
    checks = []
    for constraint in constraints:
        cols = constraint["cols"]
        if not cols or constraint["match"] not in {"s", "f"}:
            raise RehearsalError("unsupported-foreign-key")
        src = ident(constraint["sn"]) + "." + ident(constraint["st"])
        ref = ident(constraint["rn"]) + "." + ident(constraint["rt"])
        present = " AND ".join("s." + ident(a) + " IS NOT NULL" for a, _ in cols)
        same = " AND ".join("r." + ident(b) + "=s." + ident(a) for a, b in cols)
        invalid = "((" + present + ") AND NOT EXISTS (SELECT 1 FROM " + ref + " r WHERE " + same + "))"
        if constraint["match"] == "f":
            any_present = " OR ".join("s." + ident(a) + " IS NOT NULL" for a, _ in cols)
            invalid += " OR ((" + any_present + ") AND NOT (" + present + "))"
        checks.append("SELECT count(*) AS n FROM " + src + " s WHERE " + invalid)
    for offset in range(0, len(checks), batch_size):
        batch = checks[offset:offset + batch_size]
        if query("SELECT coalesce(sum(n),0) FROM (" + " UNION ALL ".join(batch) + ") q") != "0":
            raise RehearsalError("foreign-key-mismatch")
    return len(constraints)


def align_sequences(query):
    query("""DO $$ DECLARE obj record; BEGIN
        FOR obj IN SELECT sn.nspname AS ss, s.relname AS sn, tn.nspname AS ts,
            t.relname AS tn, a.attname AS col
        FROM pg_class s JOIN pg_namespace sn ON sn.oid=s.relnamespace
        JOIN pg_depend d ON d.objid=s.oid AND d.deptype IN ('a','i')
        JOIN pg_class t ON t.oid=d.refobjid JOIN pg_namespace tn ON tn.oid=t.relnamespace
        JOIN pg_attribute a ON a.attrelid=t.oid AND a.attnum=d.refobjsubid
        WHERE s.relkind='S' AND sn.nspname='public' AND t.relname !~* '(tutor|^ailab|^ai_lab)'
        LOOP
          EXECUTE format('SELECT setval(%L::regclass, greatest(coalesce((SELECT max(%I) FROM %I.%I),0), '
            '(SELECT last_value FROM %I.%I)), true)', format('%I.%I',obj.ss,obj.sn),
            obj.col,obj.ts,obj.tn,obj.ss,obj.sn);
        END LOOP;
        END $$;""")


def application_test(qualify, name, network, label, work, execute):
    runtime_password = secrets.token_hex(32)
    execute("CREATE ROLE boostudy_sandbox_runtime LOGIN PASSWORD " + literal(runtime_password) + "; "
            "GRANT USAGE ON SCHEMA public TO boostudy_sandbox_runtime; "
            "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO boostudy_sandbox_runtime; "
            "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO boostudy_sandbox_runtime; "
            "REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM boostudy_sandbox_runtime; "
            "DO $$ DECLARE obj record; BEGIN FOR obj IN SELECT c.relname,c.relkind FROM pg_class c "
            "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' "
            "AND c.relkind IN ('r','p','S') AND c.relname ~* '(tutor|^ailab|^ai_lab)' LOOP "
            "EXECUTE format('REVOKE ALL ON %s %I FROM PUBLIC, boostudy_sandbox_runtime', "
            "CASE WHEN obj.relkind='S' THEN 'SEQUENCE' ELSE 'TABLE' END,obj.relname); END LOOP; END $$;")
    for db in ("boostudy_prod", "boostudy_admin"):
        command(["docker", "exec", "-i", name, "psql", "-XAt", "-U", "postgres", "-d", "postgres",
                 "-v", "ON_ERROR_STOP=1"], data=("CREATE DATABASE " + db + ";\n").encode())
        command(["docker", "exec", "-i", name, "psql", "-XAt", "-U", "postgres", "-d", "postgres",
                 "-v", "ON_ERROR_STOP=1"], data=("REVOKE CONNECT ON DATABASE " + db + " FROM PUBLIC;\n").encode())
    prefix = name.removesuffix("-db")
    redis, web, peer, worker = (prefix + "-" + suffix for suffix in ("redis", "web", "peer", "worker"))
    env = work / "application.env"
    qualify.write_private(env, "\n".join((
        "ENVIRONMENT=sandbox", "APP_URL=https://sandbox.boostudy.ru", "ORISTERA_QUALIFICATION=1",
        "SECRET_KEY=" + secrets.token_hex(32), "BOT_INTERNAL_TOKEN=" + secrets.token_hex(32),
        "PYTHON_TASK_SANDBOX_TOKEN=" + secrets.token_hex(32), "TELEGRAM_DELIVERY_DISABLED=1",
        "TELEGRAM_BOT_USERNAME=oristera_staging_placeholder_bot",
        "TELEGRAM_BOT_TOKEN=000000000:STAGING_ONLY_NO_DELIVERY", "BOOSTUDY_SKIP_DATABASE_BOOTSTRAP=1",
        "AUTO_DB_SCHEMA_SYNC=0", "EVENTLET_NO_GREENDNS=yes", "SQLITE_DB_PATH=/tmp/unused.db",
        "DATABASE_URL=postgresql://boostudy_sandbox_runtime:" + runtime_password + "@" + name + "/boostudy_sandbox",
        "REDIS_URL=redis://" + redis + ":6379/0", "SOCKETIO_MESSAGE_QUEUE=redis://" + redis + ":6379/0",
        "CELERY_BROKER_URL=redis://" + redis + ":6379/1", "CELERY_RESULT_BACKEND=redis://" + redis + ":6379/2",
        "A05_BOARD_PERSIST_BROKER_URL=redis://" + redis + ":6379/1",
        "ORISTERA_QUALIFICATION_PEER=" + peer, "",
    )))
    color = (qualify.STATE / "active_color").read_text().strip()
    if color not in {"blue", "green"}:
        raise RehearsalError("invalid-active-slot")
    images = [qualify.docker("inspect", "--format", "{{.Image}}", item) for item in
              ("boostudy-redis-1", "boostudy_web_" + color, "boostudy-a01-worker-celery-worker-1")]
    if not all(re.fullmatch(r"sha256:[0-9a-f]{64}", image) for image in images):
        raise RehearsalError("invalid-runtime-image")
    common = ["--network", network, "--label", label, "--pids-limit", "128"]
    try:
        command(["docker", "run", "-d", "--name", redis, *common, "--memory", "128m", "--memory-swap", "128m", "--cpus", "0.25",
                 "--read-only", "--tmpfs", "/data:size=16m", images[0], "redis-server",
                 "--save", "", "--appendonly", "no", "--maxmemory", "64mb", "--maxmemory-policy", "noeviction"])
        for container in (web, peer):
            command(["docker", "run", "-d", "--name", container, *common, "--memory", "1g", "--memory-swap", "1g", "--cpus", "1",
                     "--read-only", "--tmpfs", "/tmp:size=64m", "--tmpfs", "/app/logs:size=32m",
                     "--tmpfs", "/app/uploads:size=64m", "--cap-drop", "ALL",
                     "--security-opt", "no-new-privileges:true", "--env-file", str(env), images[1],
                     "gunicorn", "wsgi:app", "--worker-class", "eventlet", "--workers", "1",
                     "--bind", "0.0.0.0:9000", "--timeout", "180"])
        command(["docker", "run", "-d", "--name", worker, *common, "--memory", "1536m", "--memory-swap", "1536m", "--cpus", "1",
                 "--read-only", "--tmpfs", "/tmp:size=64m", "--tmpfs", "/app/logs:size=32m",
                 "--tmpfs", "/app/uploads:size=32m", "--tmpfs", "/app/instance:size=32m",
                 "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--env-file", str(env),
                 images[2], "celery", "-A", "celery_app.celery", "worker", "--loglevel=INFO", "--concurrency=1", "--pool=solo",
                 "--without-gossip", "--without-mingle", "--without-heartbeat"])
        ready = ("import urllib.request,json; d=json.load(urllib.request.urlopen('http://127.0.0.1:9000/ready',"
                 "timeout=5)); assert all(d['checks'].values())")
        for container in (web, peer):
            for _ in range(60):
                result = subprocess.run(["docker", "exec", container, "python", "-B", "-c", ready], capture_output=True)
                if result.returncode == 0:
                    break
                state = text(["docker", "inspect", "--format", "{{.State.Status}}", container])
                if state != "running":
                    raise RehearsalError("candidate-web-stopped")
                time.sleep(2)
            else:
                raise RehearsalError("candidate-web-not-ready")
        for _ in range(90):
            logs = subprocess.run(["docker", "logs", "--tail", "300", worker], capture_output=True)
            if b"ready." in logs.stdout + logs.stderr:
                break
            time.sleep(2)
        else:
            raise RehearsalError("candidate-worker-not-ready")
        smoke = Path("/opt/boostudy-release/scripts/ops/sandbox_product_smoke.py").read_bytes()
        result = subprocess.run(["docker", "exec", "-i", web, "python", "-B", "-", "--inside-board"],
                                input=smoke, capture_output=True, timeout=600)
        lines = [line.removeprefix(b"ORISTERA_QA_RESULT ") for line in result.stdout.splitlines()
                 if line.startswith(b"ORISTERA_QA_RESULT ")]
        if len(lines) != 1:
            raise RehearsalError("candidate-product-smoke-no-result")
        report = json.loads(lines[0])
        if result.returncode or report.get("status") != "PASS":
            failed = [key for key, value in report.get("checks", {}).items()
                      if re.fullmatch(r"[a-z_]+", key) and value.get("pass") is False]
            error = report.get("error_type", "")
            error = error if re.fullmatch(r"[A-Za-z]+", error) else "unknown"
            frames = ",".join(str(item["line"]) for item in report.get("frames", [])
                              if isinstance(item.get("line"), int))
            raise RehearsalError("candidate-smoke-" + error + "-" + ",".join(failed) + "-lines-" + frames)
        if report.get("checks", {}).get("realtime_worker_persistence", {}).get("pass") is not True:
            raise RehearsalError("candidate-product-smoke-failed")
        return True
    finally:
        for container in (worker, peer, web, redis):
            owner = subprocess.run(["docker", "inspect", "--format",
                                    '{{index .Config.Labels "org.oristera.sandbox-rehearsal"}}', container],
                                   capture_output=True, text=True)
            if owner.returncode == 0 and owner.stdout.strip() == label.split("=", 1)[1]:
                command(["docker", "rm", "-f", "-v", container])


def main():
    global PHASE
    sys.path.insert(0, "/opt/boostudy-release/scripts")
    import qualify_staged_release as qualify

    def interrupt(*_):
        raise RehearsalError("interrupted")

    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, interrupt)
    qualify.check_host()
    run_id = secrets.token_hex(8)
    name = "oristera-stage-" + run_id + "-db"
    network = "oristera-sandbox-rehearsal-" + run_id
    label = "org.oristera.sandbox-rehearsal=" + run_id
    created = False
    with qualify.LOCK.open("a") as lock, tempfile.TemporaryDirectory(prefix="oristera-sandbox-", dir="/run") as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        qualify.check_host()
        try:
            PHASE = "schema-and-source-check"
            old, prod = column_map("boostudy_sandbox"), column_map("boostudy_prod")
            if any(PROTECTED.search(t) for t, _ in old):
                raise RehearsalError("protected-source-present")
            old_tables = {t for t, _ in old if t != "alembic_version"}
            if not old_tables <= {t for t, _ in prod}:
                raise RehearsalError("unknown-source-table")
            removed = set(old) - set(prod)
            if removed != {("UserProfiles", "discord_id"), ("UserProfiles", "telegram_username")}:
                raise RehearsalError("unreviewed-removed-column")
            for key in old.keys() & prod.keys():
                if old[key]["udt_name"] != prod[key]["udt_name"] and (
                    old[key]["udt_name"], prod[key]["udt_name"]
                ) != ("timestamptz", "timestamp"):
                    raise RehearsalError("unreviewed-type-change")
            revision = qualify.source_sql("SELECT version_num FROM alembic_version")
            if not re.fullmatch(r"[a-zA-Z0-9_]+", revision):
                raise RehearsalError("invalid-revision")
            schema = qualify.schema_dump()
            before = counts(old_tables, lambda sql: source("boostudy_sandbox", sql))
            dump = command(["docker", "exec", "-e",
                            "PGOPTIONS=-c default_transaction_read_only=on -c timezone=UTC -c lock_timeout=3000",
                            "boostudy-db-1", "sh", "-c",
                            'exec pg_dump -U "$POSTGRES_USER" -d boostudy_sandbox --data-only '
                            '--format=custom --no-owner --no-acl --exclude-table=alembic_version'],
                           timeout=180)
            if len(dump) > 128 * 1024 * 1024:
                raise RehearsalError("source-too-large")
            password = secrets.token_hex(32)
            env = Path(tmp) / "postgres.env"
            qualify.write_private(env, "POSTGRES_PASSWORD=" + password + "\nPOSTGRES_DB=boostudy_sandbox\n")
            image = text(["docker", "inspect", "--format", "{{.Image}}", "boostudy-db-1"])
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
                raise RehearsalError("invalid-image")
            PHASE = "isolated-database"
            created = True
            command(["docker", "network", "create", "--internal", "--label", label, network])
            command(["docker", "run", "-d", "--name", name, "--network", network, "--label", label,
                     "--memory", "1536m", "--memory-swap", "1536m", "--cpus", "1",
                     "--pids-limit", "128", "--tmpfs", "/var/lib/postgresql/data:rw,nosuid,size=768m",
                     "--env-file", str(env), image])
            for _ in range(60):
                ready = subprocess.run(["docker", "exec", name, "pg_isready", "-U", "postgres",
                                        "-d", "boostudy_sandbox"], capture_output=True)
                if ready.returncode == 0:
                    break
                time.sleep(1)
            else:
                raise RehearsalError("database-not-ready")

            def execute(sql):
                data = sql.encode() if isinstance(sql, str) else sql
                return command(["docker", "exec", "-i", name, "psql", "-XAt", "-U", "postgres",
                                "-d", "boostudy_sandbox", "-v", "ON_ERROR_STOP=1",
                                "-v", "VERBOSITY=verbose"], data=data, timeout=240).decode().strip()

            PHASE = "schema-clone"
            execute(schema)
            execute("INSERT INTO alembic_version(version_num) VALUES (" + literal(revision) + "); "
                    'ALTER TABLE "UserProfiles" ADD COLUMN discord_id varchar, ADD COLUMN telegram_username varchar; '
                    'ALTER TABLE "StudentTaskSeen" ALTER COLUMN last_seen_at SET DEFAULT TIMESTAMP \'1970-01-01\';')
            PHASE = "sandbox-data-copy"
            toc = command(["docker", "exec", "-i", name, "pg_restore", "--list"], data=dump)
            toc = b"".join(line for line in toc.splitlines(keepends=True) if b" SEQUENCE SET " not in line)
            command(["docker", "exec", "-i", name, "sh", "-c",
                     "umask 077; cat > /tmp/oristera-restore.list"], data=toc)
            restored = command(["docker", "exec", "-i", name, "pg_restore", "--data-only",
                                "--no-owner", "--no-acl", "--use-list=/tmp/oristera-restore.list",
                                "--file=-"], data=dump, timeout=180)
            if len(restored) > 256 * 1024 * 1024:
                raise RehearsalError("expanded-source-too-large")
            execute(b"SET session_replication_role=replica; SET timezone='UTC';\n" + restored +
                    b"\nSET session_replication_role=origin;\n")
            execute('UPDATE "StudentTaskSeen" SET last_seen_at=created_at; '
                    'ALTER TABLE "StudentTaskSeen" ALTER COLUMN last_seen_at DROP DEFAULT;')
            align_sequences(execute)
            PHASE = "integrity-check"
            after = counts(old_tables, execute)
            if before != after:
                raise RehearsalError("row-count-mismatch")
            fk_count = validate_foreign_keys(execute)
            protected_rows = execute("""SELECT coalesce(sum(n_live_tup),0) FROM pg_stat_user_tables
                WHERE relname ~* '(tutor|^ailab|^ai_lab)'""")
            if protected_rows != "0":
                raise RehearsalError("protected-data-present")
            if execute("SELECT version_num FROM alembic_version") != revision:
                raise RehearsalError("revision-mismatch")
            PHASE = "candidate-application"
            application_test(qualify, name, network, label, Path(tmp), execute)
            print(json.dumps({"status": "PASS", "sandbox_tables": len(before),
                              "sandbox_rows": sum(before.values()), "foreign_keys_checked": fk_count,
                              "candidate_application_smoke": True, "protected_data_copied": False,
                              "existing_databases_changed": False}))
        finally:
            if created:
                owner = subprocess.run(["docker", "inspect", "--format",
                                        '{{index .Config.Labels "org.oristera.sandbox-rehearsal"}}', name],
                                       capture_output=True, text=True)
                if owner.returncode == 0 and owner.stdout.strip() == run_id:
                    command(["docker", "rm", "-f", "-v", name])
                owner = subprocess.run(["docker", "network", "inspect", "--format",
                                        '{{index .Labels "org.oristera.sandbox-rehearsal"}}', network],
                                       capture_output=True, text=True)
                if owner.returncode == 0 and owner.stdout.strip() == run_id:
                    command(["docker", "network", "rm", network])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        detail = str(error) if isinstance(error, RehearsalError) else type(error).__name__
        print(json.dumps({"status": "FAIL", "phase": PHASE, "reason": detail}))
        raise SystemExit(1) from None
