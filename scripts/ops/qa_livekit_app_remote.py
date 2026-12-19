#!/usr/bin/env python3
"""Root-side isolated application stage for the LiveKit integration probe."""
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


def main():
    sys.path.insert(0, "/opt/boostudy-release/scripts")
    import qualify_staged_release as qualify

    def interrupt(*_):
        raise qualify.QualificationError("Integrated QA interrupted.")

    signal.signal(signal.SIGHUP, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    config = json.load(sys.stdin)
    key, secret, run_id = config["key"], config["secret"], config["run_id"]
    if not (re.fullmatch(r"oristera[0-9a-f]{16}", key) and re.fullmatch(r"[0-9a-f]{64}", secret)
            and re.fullmatch(r"[0-9a-f]{16}", run_id)):
        raise ValueError("Invalid isolated credentials.")
    qualify.check_host()
    original_write = qualify.write_private

    def write_private(path, data):
        if path.name == "web.env":
            data += ("LIVEKIT_MODE=enabled\nLIVEKIT_URL=ws://oristera-qa.invalid:7880\n"
                     "LIVEKIT_API_KEY=" + key + "\nLIVEKIT_API_SECRET=" + secret + "\n")
        original_write(path, data)

    qualify.write_private = write_private
    with qualify.LOCK.open("a") as lock, tempfile.TemporaryDirectory(prefix="oristera-integrated-qa-", dir="/var/tmp") as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        qualify.check_host()
        color = (qualify.STATE / "active_color").read_text().strip()
        if color not in {"blue", "green"}:
            raise ValueError("Invalid active slot.")
        image = qualify.docker("inspect", "--format", "{{.Image}}", "boostudy_web_" + color)
        revision = qualify.source_sql("SELECT version_num FROM alembic_version ORDER BY version_num")
        dump = qualify.schema_dump()
        fingerprint = qualify.schema_hash(dump)

        def test():
            name = "oristera-stage-" + run_id + "-web"
            child = subprocess.Popen(["docker", "exec", "-i", name, "python", "-B", "-"],
                                     stdin=subprocess.PIPE, stdout=sys.stdout.buffer, stderr=subprocess.DEVNULL)
            try:
                child.communicate(config["probe"].encode(), timeout=240)
                if child.returncode:
                    raise qualify.QualificationError("Integrated application probe failed.")
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()

        qualify.isolated_test(image, revision, dump, Path(tmp), run_id, on_testing=test)
        if qualify.schema_hash(qualify.schema_dump()) != fingerprint:
            raise qualify.QualificationError("Production schema changed.")
    print("ORISTERA_APP_COMPLETE", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("ORISTERA_APP_FAILED", flush=True)
        raise SystemExit(1) from None
