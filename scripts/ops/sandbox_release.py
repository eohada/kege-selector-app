#!/usr/bin/env python3
"""Stage and switch qualified Web images in the public Sandbox only."""
import argparse
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import sys
import tempfile
import time

import sandbox_baseline as b


SLOTS = {
    19000: ("web", "oristera-sandbox-web", "SANDBOX_WEB_IMAGE"),
    19001: ("standby", "oristera-sandbox-standby", "SANDBOX_STANDBY_IMAGE"),
}
QUALIFIED = Path("/opt/boostudy/.deploy/qualified")
EVIDENCE = b.ROOT / "qualified"
COMPATIBILITY = b.ROOT / "compatibility"
CHECKS = {"ready", "synthetic_product_smoke", "external_network_isolated", "schema_unchanged",
          "protected_runtime_denied", "board_worker_persistence"}
VHOST = re.compile(r"(?ms)^server\s*\{[^{}]*?server_name sandbox\.boostudy\.ru;.*?^\}")


def fail(reason):
    raise b.Failure(reason)


def private_record(directory, sha):
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        fail("unprotected-qualification-directory")
    fd = os.open(directory / (sha + ".json"), os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd) as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077 or info.st_size > 16384:
            fail("unprotected-qualification")
        return json.load(stream)


def revision(image):
    if not b.IMAGE.fullmatch(image):
        fail("invalid-image")
    result = b.out(["docker", "image", "inspect", "--format",
                    '{{.Id}}|{{index .Config.Labels "org.opencontainers.image.revision"}}', image])
    identity, _, sha = result.partition("|")
    if identity != image or not b.SHA.fullmatch(sha):
        fail("invalid-image-provenance")
    return sha


def historical_qualification(sha):
    if not b.SHA.fullmatch(sha):
        fail("invalid-revision")
    record = private_record(QUALIFIED, sha)
    image = record.get("web_image_id", "")
    if (record.get("schema_version") != 1 or record.get("status") != "PASS"
            or record.get("source_revision") != sha or any(record.get("checks", {}).get(k) is not True for k in CHECKS)
            or revision(image) != sha):
        fail("invalid-qualification")
    if b.inspect("oristera-sandbox-worker")["Image"] != record.get("board_worker_image_id"):
        fail("worker-qualification-changed")
    if b.sql("boostudy_sandbox", "SELECT version_num FROM alembic_version ORDER BY version_num") != record.get("schema_revision"):
        fail("schema-qualification-changed")
    return record


def qualify(sha):
    record = historical_qualification(sha)
    fingerprint = b.digest(b.source_schema())
    if record.get("schema_sha256") == fingerprint:
        return record
    if not (COMPATIBILITY / (sha + ".json")).exists():
        fail("sandbox-requalification-required")
    compatibility = private_record(COMPATIBILITY, sha)
    if (compatibility.get("status") != "PASS" or compatibility.get("scope") != "sandbox-only"
            or compatibility.get("source_revision") != sha
            or compatibility.get("web_image_id") != record.get("web_image_id")
            or compatibility.get("board_worker_image_id") != record.get("board_worker_image_id")
            or compatibility.get("schema_revision") != record.get("schema_revision")
            or compatibility.get("schema_sha256") != fingerprint
            or any(compatibility.get("checks", {}).get(k) is not True for k in CHECKS)):
        fail("schema-qualification-changed")
    return compatibility


def requalify(state, sha):
    current(state)
    if state.get("release_transition"):
        fail("release-transition-pending")
    record = historical_qualification(sha)
    images = {b.inspect(name)["Image"] for _, name, _ in SLOTS.values()}
    if record["web_image_id"] not in images:
        fail("sandbox-image-not-present")
    path = Path("/opt/boostudy-release/scripts/qualify_staged_release.py")
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("oristera_qualification", path)
    q = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(q)
    q.__file__ = str(Path(__file__).resolve().parents[1] / path.name)
    q.check_host()
    revision_now = q.source_sql("SELECT version_num FROM alembic_version ORDER BY version_num")
    dump = q.schema_dump()
    fingerprint = q.schema_hash(dump)
    if (revision_now != record["schema_revision"] or not dump or len(dump) > 32 * 1024 * 1024
            or fingerprint != b.digest(b.source_schema())):
        fail("unexpected-qualification-schema")
    with tempfile.TemporaryDirectory(prefix="oristera-sandbox-qualify-", dir="/var/tmp") as tmp:
        worker = q.isolated_test(record["web_image_id"], revision_now, dump, Path(tmp), secrets.token_hex(8))
    if (worker != record["board_worker_image_id"]
            or q.source_sql("SELECT version_num FROM alembic_version ORDER BY version_num") != revision_now
            or q.schema_hash(q.schema_dump()) != fingerprint):
        fail("qualification-input-changed")
    COMPATIBILITY.mkdir(mode=0o700, exist_ok=True)
    info = COMPATIBILITY.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        fail("unprotected-compatibility-directory")
    compatibility = {"status": "PASS", "source_revision": sha, "web_image_id": record["web_image_id"],
                     "board_worker_image_id": worker, "schema_revision": revision_now,
                     "schema_sha256": fingerprint, "checks": dict.fromkeys(CHECKS, True),
                     "qualified_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "scope": "sandbox-only"}
    b.private(COMPATIBILITY / (sha + ".json"), json.dumps(compatibility, sort_keys=True, indent=2) + "\n")


def block(text):
    matches = list(VHOST.finditer(text))
    if len(matches) != 1:
        fail("unexpected-sandbox-vhost")
    return matches[0].group()


def route(port):
    if port not in SLOTS:
        fail("invalid-slot")
    original = block((b.ROOT / "nginx-candidate.conf").read_text())
    marker = "proxy_pass http://127.0.0.1:19000;"
    if original.count(marker) != 1:
        fail("unexpected-sandbox-upstream")
    return original.replace(marker, f"proxy_pass http://127.0.0.1:{port};")


def switch(source, target):
    current = b.NGINX.read_text()
    if block(current) != route(source):
        fail("sandbox-route-changed")
    b.write_nginx(current.replace(route(source), route(target), 1))


def public_ready():
    for _ in range(20):
        response = b.run(["curl", "--noproxy", "*", "--silent", "--show-error", "--fail", "--max-time", "8", "--resolve",
                          "sandbox.boostudy.ru:443:127.0.0.1", "https://sandbox.boostudy.ru/ready"], check=False)
        try:
            checks = json.loads(response.stdout)["checks"] if not response.returncode else {}
            if checks and all(checks.values()):
                return
        except (ValueError, KeyError, TypeError):
            pass
        time.sleep(2)
    fail("public-sandbox-not-ready")


def current(state):
    if state.get("phase") != "live":
        fail("sandbox-not-live")
    port = state.get("active_port", 19000)
    if port not in SLOTS or block(b.NGINX.read_text()) != route(port):
        fail("sandbox-route-changed")
    if b.inspect(SLOTS[port][1])["Image"] != state["images"][SLOTS[port][2]]:
        fail("active-image-changed")
    return port


def replace_slot(state, port, image):
    service, name, key = SLOTS[port]
    if not b.IMAGE.fullmatch(image):
        fail("invalid-image")
    state["images"][key] = image
    b.pin_images(state)
    b.save(state)
    existing = b.run(["docker", "inspect", "--format", "{{.Image}}", name], check=False)
    if existing.returncode or existing.stdout.decode().strip() != image:
        b.compose("--profile", "standby", "up", "-d", "--no-deps", "--no-build", "--pull", "never",
                  "--force-recreate", service)
    b.ready(name)
    if b.inspect(name)["Image"] != image:
        fail("slot-image-changed")


def smoke(port, peer):
    source = Path(__file__).with_name("sandbox_product_smoke.py").read_bytes()
    result = b.run(["docker", "exec", "-i", "-e", "ORISTERA_QUALIFICATION_PEER=" + SLOTS[peer][1],
                    SLOTS[port][1], "python", "-B", "-", "--inside-board"], data=source, timeout=240, check=False)
    lines = [line.removeprefix(b"ORISTERA_QA_RESULT ") for line in result.stdout.splitlines()
             if line.startswith(b"ORISTERA_QA_RESULT ")]
    if len(lines) != 1:
        fail("sandbox-release-smoke-no-result")
    report = json.loads(lines[0])
    if result.returncode or report.get("status") != "PASS" or report.get("cleanup") != "revoked":
        fail(b.smoke_failure(report))


def evidence(sha, record, published=False):
    EVIDENCE.mkdir(mode=0o700, exist_ok=True)
    info = EVIDENCE.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
        fail("unprotected-sandbox-evidence")
    previous = {}
    if (EVIDENCE / (sha + ".json")).exists():
        previous = private_record(EVIDENCE, sha)
    data = {"status": "PASS", "source_revision": sha, "web_image_id": record["web_image_id"],
            "worker_image_id": record["board_worker_image_id"], "schema_revision": record["schema_revision"],
            "schema_sha256": record["schema_sha256"], "tested_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "published_at_utc": previous.get("published_at_utc")}
    if published:
        data["published_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    b.private(EVIDENCE / (sha + ".json"), json.dumps(data, sort_keys=True, indent=2) + "\n")


def restore_staged(state):
    transition = state["release_transition"]
    source, target = transition["from"], transition["to"]
    if current(state) != source:
        fail("active-slot-changed")
    replace_slot(state, target, transition["previous_image"])
    state.pop("release_transition")
    b.save(state)


def stage(state, sha):
    source = current(state)
    if state.get("release_transition"):
        fail("release-transition-pending")
    record = qualify(sha)
    target = next(port for port in SLOTS if port != source)
    if b.inspect(SLOTS[target][1])["Image"] != state["images"][SLOTS[target][2]]:
        fail("inactive-image-changed")
    b.sandbox_idle("oristera-sandbox-worker")
    state["active_port"] = source
    state["release_transition"] = {"phase": "staging", "from": source, "to": target, "sha": sha,
                                   "previous_image": state["images"][SLOTS[target][2]]}
    b.save(state)
    try:
        replace_slot(state, target, record["web_image_id"])
        b.worker_ready()
        smoke(target, source)
        qualify(sha)
        evidence(sha, record)
        state["release_transition"]["phase"] = "staged"
        b.save(state)
    except BaseException:
        restore_staged(state)
        raise


def finish(state, transition):
    target = transition["to"]
    sha = revision(b.inspect(SLOTS[target][1])["Image"])
    state["active_port"] = target
    state["last_release"] = {"source_revision": sha, "from": transition["from"], "to": target,
                             "at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if transition["kind"] == "publish":
        evidence(sha, qualify(sha), published=True)
    state.pop("release_transition", None)
    b.save(state)


def publish(state, rollback=False):
    source = current(state)
    pending = state.get("release_transition")
    if rollback:
        if pending:
            fail("release-transition-pending")
        target = next(port for port in SLOTS if port != source)
        sha = revision(b.inspect(SLOTS[target][1])["Image"])
        qualify(sha)
    else:
        if not pending or pending.get("phase") != "staged" or pending["from"] != source:
            fail("release-not-staged")
        target, sha = pending["to"], pending["sha"]
        record = qualify(sha)
        if b.inspect(SLOTS[target][1])["Image"] != record["web_image_id"]:
            fail("staged-image-changed")
        if private_record(EVIDENCE, sha).get("web_image_id") != record["web_image_id"]:
            fail("sandbox-evidence-changed")
    b.ready(SLOTS[target][1])
    b.worker_ready()
    b.sandbox_idle("oristera-sandbox-worker")
    transition = {"phase": "publishing", "kind": "rollback" if rollback else "publish",
                  "from": source, "to": target, "sha": sha}
    if pending:
        transition["staged"] = pending
    state["release_transition"] = transition
    b.save(state)
    switch(source, target)
    try:
        public_ready()
    except b.Failure:
        switch(target, source)
        public_ready()
        if pending:
            state["release_transition"] = pending
        else:
            state.pop("release_transition")
        b.save(state)
        raise
    finish(state, transition)


def recover(state):
    transition = state.get("release_transition")
    if not transition:
        return
    phase = transition.get("phase")
    if phase == "staging":
        restore_staged(state)
    elif phase == "publishing":
        source, target = transition["from"], transition["to"]
        actual = block(b.NGINX.read_text())
        if actual == route(target):
            b.ready(SLOTS[target][1])
            b.write_nginx(b.NGINX.read_text())
            public_ready()
            finish(state, transition)
        elif actual == route(source):
            b.ready(SLOTS[source][1])
            b.write_nginx(b.NGINX.read_text())
            if transition.get("staged"):
                state["release_transition"] = transition["staged"]
            else:
                state.pop("release_transition")
            b.save(state)
        else:
            fail("sandbox-route-changed")
    elif phase != "staged":
        fail("unknown-release-transition")


def ingress(state):
    port = current(state)
    if port != 19000 or state.get("release_transition"):
        fail("unexpected-ingress-phase")
    b.sandbox_idle("oristera-sandbox-worker")
    b.compose("config", "--quiet")
    b.compose("--profile", "standby", "up", "-d", "--no-deps", "--no-build", "--pull", "never", "web", "standby")
    for _, name, _ in SLOTS.values():
        b.ready(name)
        if b.inspect(name)["HostConfig"].get("PortBindings"):
            fail("sandbox-web-has-published-ports")
    b.compose("up", "-d", "--no-deps", "--no-build", "--pull", "never", "http-proxy")
    public_ready()
    state["ingress"] = "dual-network-fixed-target-proxy"
    state["active_port"] = port
    b.save(state)


def attest(state, sha):
    port = current(state)
    record = qualify(sha)
    if state["images"][SLOTS[port][2]] != record["web_image_id"]:
        fail("sandbox-release-not-active")
    peer = next(p for p in SLOTS if p != port)
    b.ready(SLOTS[peer][1])
    b.worker_ready()
    smoke(port, peer)
    public_ready()
    evidence(sha, record, published=True)


def verify(state, sha):
    record = qualify(sha)
    port = current(state)
    proof = private_record(EVIDENCE, sha)
    expected = {"status": "PASS", "source_revision": sha, "web_image_id": record["web_image_id"],
                "worker_image_id": record["board_worker_image_id"], "schema_revision": record["schema_revision"],
                "schema_sha256": record["schema_sha256"]}
    if (not proof.get("published_at_utc") or any(proof.get(key) != value for key, value in expected.items())
            or state["images"][SLOTS[port][2]] != record["web_image_id"]):
        fail("sandbox-release-not-published")
    b.ready(SLOTS[port][1])
    public_ready()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("ingress", "requalify", "attest", "stage", "publish", "rollback", "cancel", "recover", "verify", "status",
                                          "telegram-build", "telegram-qualify", "telegram-stage", "telegram-publish", "telegram-rollback",
                                          "telegram-recover", "telegram-verify", "telegram-transport"))
    parser.add_argument("--sha")
    parser.add_argument("--image")
    parser.add_argument("--rollback-image")
    parser.add_argument("--branch")
    parser.add_argument("--rollback-branch")
    args = parser.parse_args()
    b.check_host()
    with b.LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = b.load()
        transition = state.get("release_transition") or {}
        if args.action.startswith("telegram-"):
            if transition and transition.get("kind") != "telegram":
                fail("another-release-transition-pending")
            import sandbox_telegram_release as telegram
            driver = telegram.Sandbox(state, sys.modules[__name__])
            workflow = telegram.Workflow(state, driver)
            if args.action == "telegram-build":
                driver.build(args.sha or "", args.branch or "", args.rollback_branch or "")
            elif args.action == "telegram-qualify":
                if args.image or args.rollback_image:
                    fail("use-verified-telegram-build-record")
                driver.qualify_build(args.sha or "", args.branch or "", args.rollback_branch or "")
            elif args.action == "telegram-stage":
                workflow.stage(args.sha or "")
            elif args.action == "telegram-publish":
                workflow.publish()
            elif args.action == "telegram-rollback":
                workflow.rollback()
            elif args.action == "telegram-recover":
                workflow.recover()
            elif args.action == "telegram-verify":
                workflow.verify(args.sha or "")
            elif args.action == "telegram-transport":
                workflow.transport()
        elif args.action != "status" and (transition.get("kind") == "telegram" or state.get("telegram_release")):
            fail("telegram-release-managed-separately")
        elif args.action == "ingress":
            ingress(state)
        elif args.action == "requalify":
            requalify(state, args.sha or "")
        elif args.action == "attest":
            attest(state, args.sha or "")
        elif args.action == "stage":
            stage(state, args.sha or "")
        elif args.action in {"publish", "rollback"}:
            publish(state, rollback=args.action == "rollback")
        elif args.action == "cancel":
            if state.get("release_transition", {}).get("phase") != "staged":
                fail("no-staged-release")
            restore_staged(state)
        elif args.action == "recover":
            recover(state)
        elif args.action == "verify":
            verify(state, args.sha or "")
        print(json.dumps({"status": "PASS", "action": args.action,
                          "active_port": state.get("active_port", 19000),
                          "transition": (state.get("release_transition") or {}).get("phase")}, sort_keys=True))


if __name__ == "__main__":
    def interrupt(*_):
        raise b.Failure("interrupted")
    for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(sig, interrupt)
    try:
        main()
    except Exception as error:
        reason = str(error) if isinstance(error, b.Failure) else type(error).__name__
        print(json.dumps({"status": "FAIL", "reason": reason}), file=sys.stderr)
        raise SystemExit(1) from None
