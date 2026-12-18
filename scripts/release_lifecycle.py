#!/usr/bin/env python3
"""Private, durable release lifecycle for the canonical production workflow."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from datetime import datetime, timezone


DIRECTORY = Path("/opt/boostudy/.deploy/lifecycle")
SHA = re.compile(r"[0-9a-f]{40}")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}")
HASH = re.compile(r"[0-9a-f]{64}")
BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")
REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,119}")
NEXT = {
    "CREATED": {"BUILT", "FAILED"},
    "BUILT": {"STAGING", "FAILED"},
    "STAGING": {"TESTING", "FAILED"},
    "TESTING": {"READY_FOR_ACCEPTANCE", "FAILED"},
    "READY_FOR_ACCEPTANCE": {"ACCEPTED", "FAILED"},
    "ACCEPTED": {"READY_FOR_PRODUCTION", "FAILED"},
    "READY_FOR_PRODUCTION": {"DEPLOYING", "FAILED"},
    "DEPLOYING": {"ACTIVE", "FAILED", "ROLLED_BACK"},
    "ACTIVE": {"ROLLED_BACK"},
    "ROLLED_BACK": set(),
    "FAILED": set(),
}


class LifecycleError(ValueError):
    pass


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Lifecycle:
    def __init__(self, directory=DIRECTORY, owner=None):
        self.directory = Path(directory)
        self.owner = os.geteuid() if owner is None else owner

    def _directory(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != self.owner or info.st_mode & 0o077:
            raise LifecycleError("Unprotected lifecycle directory.")

    def _path(self, sha):
        if not SHA.fullmatch(sha):
            raise LifecycleError("Invalid release revision.")
        return self.directory / (sha + ".json")

    def _read(self, path):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return {"schema_version": 1, "attempts": []}
        with os.fdopen(fd, encoding="utf-8") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != self.owner or info.st_mode & 0o077 or info.st_size > 1048576:
                raise LifecycleError("Unprotected lifecycle record.")
            record = json.load(stream)
        if record.get("schema_version") != 1 or not isinstance(record.get("attempts"), list):
            raise LifecycleError("Invalid lifecycle record.")
        return record

    def _write(self, path, record):
        fd, temporary = tempfile.mkstemp(prefix=".lifecycle-", dir=self.directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(record, stream, indent=2, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            directory = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def update(self, sha, action, **evidence):
        self._directory()
        path = self._path(sha)
        lock_fd = os.open(self.directory / ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(lock_fd, "r+") as lock:
            info = os.fstat(lock.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != self.owner or info.st_mode & 0o077:
                raise LifecycleError("Unprotected lifecycle lock.")
            fcntl.flock(lock, fcntl.LOCK_EX)
            record = self._read(path)
            attempts = record["attempts"]
            if action == "begin":
                branch = evidence.get("branch", "")
                if not BRANCH.fullmatch(branch):
                    raise LifecycleError("Invalid release branch.")
                # The qualifier holds the global release lock, so an unfinished
                # qualification cannot still be running when a new one begins.
                if attempts and attempts[-1]["state"] in {"CREATED", "BUILT", "STAGING", "TESTING"}:
                    prior = attempts[-1]
                    prior["state"] = "FAILED"
                    prior["evidence"]["failure_reason"] = "qualification-interrupted"
                    prior["events"].append({"state": "FAILED", "at_utc": timestamp()})
                if attempts and attempts[-1]["state"] not in {"FAILED", "ROLLED_BACK", "READY_FOR_ACCEPTANCE"}:
                    raise LifecycleError("A release attempt is already in progress.")
                attempts.append({"state": "CREATED", "branch": branch, "evidence": {},
                                 "events": [{"state": "CREATED", "at_utc": timestamp()}]})
            else:
                if not attempts:
                    raise LifecycleError("Release lifecycle is missing.")
                attempt = attempts[-1]
                if action == "status":
                    return attempt
                target = "ACCEPTED" if action == "accept" else action
                if target == "READY_FOR_PRODUCTION" and attempt["state"] == target:
                    if all(evidence.get(key) == attempt["evidence"].get(key) for key in ("image", "schema_hash")):
                        return attempt
                    raise LifecycleError("The accepted image or schema changed.")
                if target not in NEXT.get(attempt["state"], set()):
                    raise LifecycleError("Release transition is not permitted.")
                saved = attempt["evidence"]
                if target == "BUILT":
                    if not IMAGE.fullmatch(evidence.get("image", "")):
                        raise LifecycleError("An immutable image is required.")
                    saved["image"] = evidence["image"]
                elif target == "READY_FOR_ACCEPTANCE":
                    if not HASH.fullmatch(evidence.get("schema_hash", "")) or not REFERENCE.fullmatch(evidence.get("schema", "")):
                        raise LifecycleError("A verified schema is required.")
                    saved.update(schema_hash=evidence["schema_hash"], schema=evidence["schema"])
                elif target == "ACCEPTED":
                    if action != "accept" or evidence.get("scope") not in {"infrastructure", "product"} or not REFERENCE.fullmatch(evidence.get("reference", "")):
                        raise LifecycleError("An explicit acceptance reference is required.")
                    saved.update(scope=evidence["scope"], reference=evidence["reference"])
                elif target == "READY_FOR_PRODUCTION":
                    if evidence.get("image") != saved.get("image") or evidence.get("schema_hash") != saved.get("schema_hash"):
                        raise LifecycleError("The accepted image or schema changed.")
                elif target == "FAILED":
                    if not REFERENCE.fullmatch(evidence.get("reason", "")):
                        raise LifecycleError("A failure reason is required.")
                    saved["failure_reason"] = evidence["reason"]
                attempt["state"] = target
                attempt["events"].append({"state": target, "at_utc": timestamp()})
            self._write(path, record)
            return attempts[-1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("action", choices=["begin", "status", "accept", *NEXT.keys()])
    for key in ("branch", "image", "schema", "schema-hash", "scope", "reference", "reason"):
        parser.add_argument("--" + key, default="")
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise SystemExit("Release lifecycle requires root.")
    try:
        result = Lifecycle(owner=0).update(args.sha, args.action, **{
            key: value for key, value in vars(args).items() if key not in {"sha", "action"}
        })
    except (OSError, ValueError, TypeError, KeyError):
        raise SystemExit("Release lifecycle transition failed.") from None
    print(result["state"])


if __name__ == "__main__":
    main()
