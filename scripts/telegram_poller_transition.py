#!/usr/bin/env python3
"""Prepare and switch one Telegram poller without ever starting a second one."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import tempfile
import time


ROOT = Path("/opt/boostudy-release")
COMPOSE = Path("/opt/boostudy-infra/deploy/migration/docker-compose.background.hosted.yml")
STATE_DIR = Path("/opt/boostudy/.deploy")
STATE_OWNER = 0
CONTAINER = "boostudy-telegram-poller-1"
PROJECT = "boostudy"
SHA = re.compile(r"[0-9a-f]{40}")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
TAG = re.compile(r"boostudy-telegram-poller:[A-Za-z0-9._-]+")
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")


class TransitionError(Exception):
    pass


def command(args, *, timeout=60, check=True, data=None):
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    if check and result.returncode:
        raise TransitionError("A required command failed.")
    return result


def output(args, **kwargs):
    return command(args, **kwargs).stdout.decode().strip()


def docker(*args, **kwargs):
    return output(["docker", *args], **kwargs)


def normalized(data):
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def container():
    result = command(["docker", "inspect", "--format",
                      "{{.Id}}|{{.Image}}|{{.Config.Image}}|{{.State.Status}}", CONTAINER], check=False)
    if result.returncode:
        return None
    fields = result.stdout.decode().strip().split("|")
    if len(fields) != 4 or not CONTAINER_ID.fullmatch(fields[0]) or not IMAGE.fullmatch(fields[1]):
        raise TransitionError("The poller identity is invalid.")
    return dict(zip(("id", "image", "tag", "status"), fields))


def running_pollers():
    return docker("ps", "--filter", "label=com.docker.compose.service=telegram-poller",
                  "--format", "{{.Names}}").splitlines()


def verify_singleton(expected_image=None):
    current = container()
    if not current or current["status"] != "running" or running_pollers() != [CONTAINER]:
        raise TransitionError("The poller is not the sole running instance.")
    if expected_image and current["image"] != expected_image:
        raise TransitionError("The running poller image is unexpected.")
    command(["docker", "exec", CONTAINER, "sh", "-c",
             'test "${TELEGRAM_POLLING_DROP_PENDING_UPDATES:-}" = false && '
             'test "${TELEGRAM_INLINE_DISPATCHER_ENABLED:-}" = false'])
    return current


def image_info(tag):
    if not TAG.fullmatch(tag):
        raise TransitionError("Invalid poller image tag.")
    info = json.loads(docker("image", "inspect", tag))[0]
    return info


def runtime_signature():
    current = json.loads(docker("inspect", CONTAINER))[0]
    config = current["Config"]
    host = current["HostConfig"]
    signature = {
        "environment": sorted(config.get("Env") or []),
        "config": {key: config.get(key) for key in
                   ("Cmd", "Entrypoint", "User", "WorkingDir", "Healthcheck")},
        "host": {key: host.get(key) for key in
                 ("NetworkMode", "RestartPolicy", "Memory", "MemorySwap", "NanoCpus", "PidsLimit",
                  "CapAdd", "CapDrop", "SecurityOpt", "ReadonlyRootfs", "Privileged")},
        "mounts": sorted((m["Type"], m.get("Source"), m["Destination"], m["RW"]) for m in current["Mounts"]),
        "networks": sorted(current["NetworkSettings"]["Networks"]),
    }
    return hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()


def verify_compose_runtime(current):
    settings = json.loads(output(["docker", "compose", "--project-name", PROJECT,
                                  "--project-directory", str(COMPOSE.parent), "-f", str(COMPOSE),
                                  "config", "--format", "json"]))
    service = settings["services"]["telegram-poller"]
    allowed = {"command", "container_name", "cpus", "entrypoint", "environment", "image", "mem_limit",
               "memswap_limit", "networks", "pids_limit", "restart", "stop_grace_period"}
    if set(service) - allowed:
        raise TransitionError("The poller Compose definition contains unqualified settings.")
    actual = json.loads(docker("inspect", CONTAINER))[0]
    image = image_info(current["tag"])
    def environment(values):
        return dict(item.split("=", 1) for item in values if "=" in item)
    expected_env = environment(image["Config"].get("Env") or [])
    expected_env.update(service.get("environment") or {})
    host = actual["HostConfig"]
    networks = {settings["networks"][key]["name"] for key in service.get("networks", {})}
    if (expected_env != environment(actual["Config"].get("Env") or [])
            or service.get("command") != actual["Config"].get("Cmd")
            or service.get("entrypoint") != actual["Config"].get("Entrypoint")
            or service.get("container_name") != CONTAINER
            or service.get("restart") != host["RestartPolicy"]["Name"]
            or int(service.get("mem_limit", 0)) != host["Memory"]
            or int(service.get("memswap_limit", 0)) != host["MemorySwap"]
            or int(float(service.get("cpus", 0)) * 1_000_000_000) != host["NanoCpus"]
            or int(service.get("pids_limit", 0)) != host["PidsLimit"]
            or actual["Mounts"] or networks != set(actual["NetworkSettings"]["Networks"])):
        raise TransitionError("The poller Compose definition differs from the running configuration.")


def image_source_hash(image):
    return docker("run", "--rm", "--network", "none", "--read-only", "--entrypoint", "python3", image,
                  "-c", "import hashlib; print(hashlib.sha256(open('/app/app/telegram/polling.py','rb').read()"
                  ".replace(b'\\r\\n',b'\\n')).hexdigest())")


def running_source_hash():
    return docker("exec", CONTAINER, "python", "-c",
                  "import hashlib; print(hashlib.sha256(open('/app/app/telegram/polling.py','rb').read()"
                  ".replace(b'\\r\\n',b'\\n')).hexdigest())")


def verify_images(state):
    base = image_info(state["base_tag"])
    candidate = image_info(state["candidate_tag"])
    labels = candidate["Config"].get("Labels") or {}
    if (base["Id"] != state["base_image"] or candidate["Id"] != state["candidate_image"]
            or labels.get("org.opencontainers.image.revision") != state["source_revision"]
            or labels.get("org.opencontainers.image.base.id") != state["base_image"]
            or labels.get("org.oristera.runtime.component") != "telegram-poller"):
        raise TransitionError("Poller image provenance changed.")
    base_layers = base["RootFS"]["Layers"]
    if (candidate["RootFS"]["Layers"][:len(base_layers)] != base_layers
            or len(candidate["RootFS"]["Layers"]) != len(base_layers) + 1):
        raise TransitionError("The candidate does not preserve the poller base.")
    for key in ("Env", "Entrypoint", "Cmd", "User", "WorkingDir", "Healthcheck", "Volumes", "StopSignal"):
        if base["Config"].get(key) != candidate["Config"].get(key):
            raise TransitionError("The poller image runtime configuration changed.")
    if image_source_hash(state["candidate_image"]) != state["source_sha256"]:
        raise TransitionError("The candidate poller source differs from the release.")


def write_state(path, state):
    path = Path(path)
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != STATE_OWNER or parent.st_mode & 0o022:
        raise TransitionError("The poller state directory is not protected.")
    fd, temporary = tempfile.mkstemp(prefix=".poller-transition-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(state, stream, sort_keys=True)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_state(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != STATE_OWNER or info.st_mode & 0o077 or info.st_size > 8192:
            raise TransitionError("The poller state is not protected.")
        state = json.load(stream)
    if (not isinstance(state, dict) or state.get("schema_version") != 1
            or not SHA.fullmatch(state.get("source_revision", ""))
            or not CONTAINER_ID.fullmatch(state.get("base_container_id", ""))
            or not IMAGE.fullmatch(state.get("base_image", ""))
            or not IMAGE.fullmatch(state.get("candidate_image", ""))
            or not TAG.fullmatch(state.get("base_tag", ""))
            or not TAG.fullmatch(state.get("candidate_tag", ""))
            or state.get("base_image") == state.get("candidate_image")
            or not re.fullmatch(r"[0-9a-f]{64}", state.get("runtime_sha256", ""))
            or not re.fullmatch(r"[0-9a-f]{64}", state.get("source_sha256", ""))):
        raise TransitionError("The poller state is invalid.")
    return state


def prepare(sha, path):
    if not SHA.fullmatch(sha) or output(["git", "-C", str(ROOT), "rev-parse", "HEAD"]) != sha:
        raise TransitionError("The source checkout does not match the release.")
    source_path = "app/telegram/polling.py"
    command(["git", "-C", str(ROOT), "diff", "--quiet", sha, "--", source_path])
    source = command(["git", "-C", str(ROOT), "show", sha + ":" + source_path]).stdout
    source_hash = normalized(source)
    current = verify_singleton()
    if running_source_hash() == source_hash:
        Path(path).unlink(missing_ok=True)
        return "UNCHANGED"
    verify_compose_runtime(current)
    base = image_info(current["tag"])
    if base["Id"] != current["image"]:
        raise TransitionError("The running poller tag no longer identifies its image.")
    revision = (base["Config"].get("Labels") or {}).get("org.opencontainers.image.revision", "")
    if not SHA.fullmatch(revision):
        raise TransitionError("The running poller has no source revision.")
    tag = "boostudy-telegram-poller:r-a09.2-" + sha[:12]
    exists = command(["docker", "image", "inspect", tag], check=False).returncode == 0
    if not exists:
        command(["bash", str(ROOT / "scripts/build_telegram_poller_image.sh"), current["tag"], revision,
                 str(ROOT), sha, tag], timeout=1800)
    state = {"schema_version": 1, "source_revision": sha, "base_container_id": current["id"],
             "base_image": current["image"], "base_tag": current["tag"],
             "candidate_tag": tag, "candidate_image": image_info(tag)["Id"], "source_sha256": source_hash,
             "runtime_sha256": runtime_signature()}
    verify_images(state)
    command(["docker", "run", "--rm", "--network", "none", "--read-only", "--tmpfs", "/tmp:size=32m",
             "--tmpfs", "/app/logs:size=32m", "--tmpfs", "/app/instance:size=32m",
             "--tmpfs", "/app/uploads:size=32m", "--memory", "1g", "--cpus", "1", "--pids-limit", "128",
             "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--entrypoint", "python",
             "-e", "ENVIRONMENT=local", "-e", "BOOSTUDY_SKIP_DATABASE_BOOTSTRAP=1",
             "-e", "AUTO_DB_SCHEMA_SYNC=0", "-e", "SECRET_KEY=qualification-only",
             "-e", "DATABASE_URL=sqlite:////tmp/qualification.db",
             "-e", "TELEGRAM_BOT_TOKEN=000000000:STAGING_ONLY_NO_DELIVERY",
             "-e", "TELEGRAM_POLLING_DROP_PENDING_UPDATES=false",
             "-e", "TELEGRAM_INLINE_DISPATCHER_ENABLED=false", state["candidate_image"], "-c",
             "from app.telegram.polling import _drop_pending_updates, _inline_dispatcher_enabled; "
             "assert not _drop_pending_updates() and not _inline_dispatcher_enabled()"], timeout=180)
    write_state(path, state)
    return "PREPARED"


def wait_ready(image, runtime_sha256):
    for _ in range(45):
        current = verify_singleton(image)
        if runtime_signature() != runtime_sha256:
            raise TransitionError("The recreated poller configuration differs from the original.")
        logs = command(["docker", "logs", "--tail", "500", CONTAINER], check=False)
        data = logs.stdout + logs.stderr
        if b"Telegram polling conflict" in data:
            raise TransitionError("A Telegram polling conflict was detected.")
        if b"Application started" in data:
            return current
        time.sleep(2)
    raise TransitionError("The poller did not report startup.")


def replace(target_tag, target_image, allowed_images, runtime_sha256):
    current = container()
    names = running_pollers()
    if any(name != CONTAINER for name in names) or (current and current["image"] not in allowed_images):
        raise TransitionError("An unexpected poller prevents replacement.")
    if current and current["status"] == "running" and current["image"] == target_image:
        verified = verify_singleton(target_image)
        if runtime_signature() != runtime_sha256:
            raise TransitionError("The running poller configuration differs from the original.")
        return verified
    if current and current["status"] == "running":
        verify_compose_runtime(current)
    if current and current["status"] == "running":
        command(["docker", "stop", "--time", "30", CONTAINER], timeout=45)
    if running_pollers():
        raise TransitionError("A poller is still running; replacement was refused.")
    fd, override = tempfile.mkstemp(prefix=".poller-compose-", suffix=".json", dir=STATE_DIR)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump({"services": {"telegram-poller": {"image": target_tag}}}, stream)
        command(["docker", "compose", "--project-name", PROJECT, "--project-directory", str(COMPOSE.parent),
                 "-f", str(COMPOSE), "-f", override, "up", "--no-deps", "--force-recreate",
                 "--pull", "never", "-d", "telegram-poller"], timeout=180)
        return wait_ready(target_image, runtime_sha256)
    finally:
        os.unlink(override)


def switch(path, direction):
    state = read_state(path)
    verify_images(state)
    targets = {"base": (state["base_tag"], state["base_image"]),
               "candidate": (state["candidate_tag"], state["candidate_image"])}
    target = targets[direction]
    fallback = targets["candidate" if direction == "base" else "base"]
    allowed = {state["base_image"], state["candidate_image"]}
    try:
        return replace(*target, allowed, state["runtime_sha256"])["id"]
    except (TransitionError, OSError, subprocess.SubprocessError):
        try:
            replace(*fallback, allowed, state["runtime_sha256"])
        except (TransitionError, OSError, subprocess.SubprocessError):
            raise TransitionError("Poller recovery requires the saved transition state.")
        raise TransitionError("Poller replacement failed and the previous image was restored.")


def main():
    if os.geteuid() != 0:
        raise SystemExit("Root access is required.")
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("prepare", "switch", "verify", "identity"))
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--sha")
    parser.add_argument("--direction", choices=("base", "candidate"))
    args = parser.parse_args()
    def interrupt(signum, frame):
        raise TransitionError("Poller transition interrupted.")
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    try:
        if args.operation == "prepare":
            if not args.sha:
                raise TransitionError("A release revision is required.")
            print(prepare(args.sha, args.state))
        elif args.operation == "identity":
            print(read_state(args.state)["source_revision"])
        else:
            if not args.direction:
                raise TransitionError("A transition direction is required.")
            if args.operation == "switch":
                if args.sha and read_state(args.state)["source_revision"] != args.sha:
                    raise TransitionError("The poller state belongs to another release.")
                print(switch(args.state, args.direction))
            else:
                state = read_state(args.state)
                if args.sha and state["source_revision"] != args.sha:
                    raise TransitionError("The poller state belongs to another release.")
                verify_images(state)
                print(verify_singleton(state[args.direction + "_image"])["id"])
    except (TransitionError, OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        message = str(error) if isinstance(error, TransitionError) else "Poller transition failed."
        raise SystemExit(message)


if __name__ == "__main__":
    main()
