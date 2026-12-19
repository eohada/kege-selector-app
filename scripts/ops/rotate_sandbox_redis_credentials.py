#!/usr/bin/env python3
"""Rotate only the isolated Sandbox Redis credential without exposing it."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from urllib.parse import quote
from urllib.request import urlopen


ROOT = Path("/etc/boostudy-redis")
WEB = "boostudy-web_sandbox-1"
WORKER = "boostudy-sandbox-celery-worker-1"
REDIS = "boostudy-redis-sandbox-1"
PASSWORD = ROOT / "sandbox-password"
ENV = ROOT / "sandbox.env"
ACL = ROOT / "sandbox-users.acl"
LOCK = "/run/lock/boostudy-release.lock"
COMPOSE = (
    "docker", "compose", "--project-name", "boostudy", "--env-file", "/opt/boostudy/.env",
    "-f", "/opt/boostudy-infra/deploy/migration/docker-compose.web-hosted.yml",
    "-f", "/opt/boostudy-infra/deploy/migration/docker-compose.admin-sandbox-r-a092.yml",
    "-f", "/opt/boostudy/.deploy/sandbox-worker-image.yml",
)


def run(args: tuple | list, *, data: str | None = None, timeout: int = 30) -> str:
    result = subprocess.run(args, input=data, text=True, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError("A protected operation failed")
    return result.stdout


def container(name: str) -> dict:
    return json.loads(run(["docker", "inspect", name]))[0]


def environment(password: str) -> str:
    url = f"redis://sandbox:{quote(password, safe='-_')}@redis-sandbox:6379/0"
    return "".join(f"{key}={url}\n" for key in ("REDIS_URL", "CELERY_BROKER_URL", "CELERY_RESULT_BACKEND"))


def acl_text(*passwords: str) -> str:
    hashes = " ".join("#" + hashlib.sha256(p.encode("ascii")).hexdigest() for p in passwords)
    return f"user default on nopass -@all +ping\nuser sandbox on {hashes} ~* &* +@all\n"


def redis_command(password: str, *commands: str) -> list[str]:
    # Credentials travel over stdin only. Never print the command or its output.
    output = run(["docker", "exec", "-i", REDIS, "redis-cli", "--raw"],
                 data="\n".join((f"AUTH sandbox {password}", *commands)) + "\n")
    return output.splitlines()


def load_acl(password: str) -> None:
    if redis_command(password, "ACL LOAD", "PING") != ["OK", "OK", "PONG"]:
        raise RuntimeError("Redis ACL reload failed")


def write_atomic(path: Path, text: str) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".rotation-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_mounted_acl(text: str) -> None:
    # The Redis container has a file bind mount, so preserve the inode.
    fd = os.open(ACL, os.O_WRONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "w", encoding="ascii") as stream:
        stream.write(text)
        stream.truncate()
        stream.flush()
        os.fsync(stream.fileno())


def recreate() -> None:
    run([*COMPOSE, "up", "--no-deps", "--force-recreate", "--pull", "never", "-d",
         "web_sandbox", "celery-worker-sandbox"], timeout=180)


def ready(web_id: str, worker_id: str, password: str) -> None:
    for _ in range(60):
        try:
            web, worker = container(WEB), container(WORKER)
            if web["Image"] != web_id or worker["Image"] != worker_id:
                raise ValueError("Unexpected image")
            for item in (web, worker):
                env = dict(x.split("=", 1) for x in item["Config"]["Env"] if "=" in x)
                expected = dict(line.split("=", 1) for line in environment(password).splitlines())
                if any(env.get(key) != value for key, value in expected.items()):
                    raise ValueError("Unexpected Redis configuration")
            with urlopen("http://127.0.0.1:9000/ready", timeout=5) as response:
                web_ready = response.status == 200
            if (web_ready and worker["State"]["Status"] == "running"
                    and worker["State"].get("Health", {}).get("Status") == "healthy"):
                return
        except (OSError, ValueError, RuntimeError):
            pass
        time.sleep(3)
    raise RuntimeError("Sandbox readiness did not recover")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker-image-id", required=True)
    args = parser.parse_args()
    if (os.geteuid() != 0 or run(["hostname", "-f"]).strip() != "prod-01.boostudy.ru"
            or "194.190.70.135" not in run(["hostname", "-I"]).split()
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", args.worker_image_id)):
        raise RuntimeError("Unexpected host or image")
    with open(LOCK, "a", encoding="ascii") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for path in (PASSWORD, ENV, ACL):
            if path.is_symlink() or not path.is_file() or path.stat().st_uid != 0:
                raise RuntimeError("Unexpected credential file")
        if any(path.stat().st_mode & 0o077 for path in (PASSWORD, ENV)):
            raise RuntimeError("Unexpected credential permissions")
        old = PASSWORD.read_text(encoding="ascii")
        if (not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", old)
                or ENV.read_text(encoding="ascii") != environment(old)
                or ACL.read_text(encoding="ascii") != acl_text(old)):
            raise RuntimeError("Existing Sandbox credentials do not match")
        web, worker, redis = container(WEB), container(WORKER), container(REDIS)
        if (web["Image"] != "sha256:f6e67c71746b4281cbb4f64c8e568c2c94efadde58e3068d61ede489291bb5be"
                or worker["Image"] != args.worker_image_id
                or worker["Config"]["Image"] != "boostudy-sandbox-worker:r-a09.2-011d6366fba9"
                or redis["Image"] != "sha256:8b81dd37ff027bec4e516d41acfbe9fe2460070dc6d4a4570a2ac5b9d59df065"
                or not any(m["Source"] == str(ACL) and m["Destination"] == "/usr/local/etc/redis/users.acl"
                           for m in redis["Mounts"])):
            raise RuntimeError("Unexpected Sandbox containers or ACL mount")
        expected = dict(line.split("=", 1) for line in environment(old).splitlines())
        for item in (web, worker):
            env = dict(x.split("=", 1) for x in item["Config"]["Env"] if "=" in x)
            if item["State"]["Status"] != "running" or any(env.get(k) != v for k, v in expected.items()):
                raise RuntimeError("Running Sandbox credentials differ")
        for name in (WEB, WORKER):
            run(["docker", "exec", name, "python", "-c",
                 "import ast,pathlib; t=ast.parse(pathlib.Path('/app/app/__init__.py').read_text()); "
                 "assert not any(isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) "
                 "and n.func.attr in {'debug','info','warning','error','exception'} "
                 "and any(isinstance(v,ast.Name) and v.id in {'redis_url','raw_url'} "
                 "for a in n.args for v in ast.walk(a)) for n in ast.walk(t))"])
        if redis_command(old, "PING") != ["OK", "PONG"]:
            raise RuntimeError("Current Redis authentication failed")
        # The worker must be idle before recreating it.
        run(["docker", "exec", WORKER, "python", "-c",
             "import logging; logging.disable(logging.CRITICAL); "
             "from app.sandbox_worker_entrypoint import configure_celery; "
             "a=configure_celery().control.inspect(timeout=3); "
             "r=[a.active(),a.reserved(),a.scheduled()]; "
             "assert all(x and len(x)==1 and not any(x.values()) for x in r); "
             "import os,redis; b=redis.Redis.from_url(os.environ['CELERY_BROKER_URL']); "
             "assert not any(b.type(k)==b'list' and b.llen(k) for k in b.scan_iter(match='celery*'))"], timeout=45)
        backup = Path(tempfile.mkdtemp(prefix="sandbox-rotation-", dir=ROOT))
        for path in (PASSWORD, ENV, ACL):
            target = backup / path.name
            shutil.copyfile(path, target)
            target.chmod(0o600)
        new = secrets.token_urlsafe(48)
        try:
            write_mounted_acl(acl_text(old, new))
            load_acl(old)
            write_atomic(ENV, environment(new))
            write_atomic(PASSWORD, new)
            recreate()
            ready(web["Image"], worker["Image"], new)
            if redis_command(new, "PING") != ["OK", "PONG"]:
                raise RuntimeError("New Redis authentication failed")
            write_mounted_acl(acl_text(new))
            load_acl(new)
            if redis_command(old, "PING")[0:1] == ["OK"]:
                raise RuntimeError("Retired credential is still accepted")
        except Exception:
            try:
                write_mounted_acl(acl_text(old, new))
                for candidate in (old, new):
                    try:
                        load_acl(candidate)
                        break
                    except Exception:
                        continue
                else:
                    raise RuntimeError("Cannot load recovery ACL")
                write_atomic(ENV, environment(old))
                write_atomic(PASSWORD, old)
                recreate()
                ready(web["Image"], worker["Image"], old)
                write_mounted_acl(acl_text(old))
                load_acl(old)
            except Exception:
                print("CRITICAL: Sandbox rotation recovery needs review; protected backup retained.")
                return 2
            print("Sandbox rotation failed; previous credentials and services restored.")
            return 1
        print("Sandbox Redis credential rotated and retired credential rejected; services ready.")
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("Sandbox rotation stopped before changing credentials; review protected state.")
        raise SystemExit(1)
