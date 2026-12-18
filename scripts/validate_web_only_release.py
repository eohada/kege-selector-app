#!/usr/bin/env python3
"""Validate an explicitly reviewed, migration-free Web-only release contract."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess


MANIFEST = "ops/compose/production/web-only-release.json"
SHA = re.compile(r"[0-9a-f]{40}")
HASH = re.compile(r"[0-9a-f]{64}")
WEB_PATH = re.compile(r"app/(?:routes|api)/[A-Za-z0-9_/-]+\.py")
TEST_PATH = re.compile(r"tests/qualification/[A-Za-z0-9_]+\.py")


class ContractError(ValueError):
    pass


def git(repo, *args):
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
    if result.returncode:
        raise ContractError("The release source could not be verified.")
    return result.stdout


def blob(repo, sha, path):
    tree = git(repo, "ls-tree", sha, "--", path).decode().strip()
    if not re.fullmatch(r"100(?:644|755) blob [0-9a-f]{40}\t" + re.escape(path), tree):
        raise ContractError("A release contract file is not a regular Git blob.")
    return git(repo, "show", sha + ":" + path)


def validate(repo, base, sha):
    if not SHA.fullmatch(base) or not SHA.fullmatch(sha):
        raise ContractError("A full base and release revision are required.")
    changes = {}
    for line in git(repo, "diff", "--name-status", "--no-renames", base, sha).decode().splitlines():
        status, path = line.split("\t", 1)
        changes[path] = status
    if MANIFEST not in changes:
        return None
    if changes[MANIFEST] not in {"A", "M"}:
        raise ContractError("The Web release manifest was removed.")
    try:
        manifest = json.loads(blob(repo, sha, MANIFEST))
        files = manifest["web_only_files"]
        test = manifest["qualification"]
        if (set(manifest) != {"schema_version", "base_revision", "web_only_files", "qualification", "qualification_sha256"}
                or manifest["schema_version"] != 1 or manifest["base_revision"] != base
                or not isinstance(files, dict) or not files or not TEST_PATH.fullmatch(test)
                or not HASH.fullmatch(manifest["qualification_sha256"])):
            raise ContractError("The Web release manifest is invalid.")
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        raise ContractError("The Web release manifest is invalid.") from error
    web_changes = {path for path in changes if path.startswith(("app/", "core/", "migrations/"))}
    if set(files) != web_changes:
        raise ContractError("The manifest does not cover every application change.")
    for path, digest in files.items():
        if (changes[path] not in {"A", "M"} or not WEB_PATH.fullmatch(path)
                or ".." in path.split("/") or re.search(r"tutor|ai_?lab", path, re.I)
                or not isinstance(digest, str) or not HASH.fullmatch(digest)
                or hashlib.sha256(blob(repo, sha, path)).hexdigest() != digest):
            raise ContractError("A Web-only file is outside the permitted contract.")
    for path, status in changes.items():
        if path in files or path == MANIFEST:
            continue
        if status not in {"A", "M"} or not (
            TEST_PATH.fullmatch(path) or path.startswith(("templates/", "static/", "docs/"))
        ):
            raise ContractError("The Web-only release contains another runtime change.")
    if hashlib.sha256(blob(repo, sha, test)).hexdigest() != manifest["qualification_sha256"]:
        raise ContractError("The Web qualification test differs from the manifest.")
    return manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args()
    try:
        result = validate(args.repo, args.base, args.sha)
        print(json.dumps(result, sort_keys=True))
    except (ValueError, OSError, TypeError) as error:
        raise SystemExit("Web-only release rejected. " + str(error))


if __name__ == "__main__":
    main()
