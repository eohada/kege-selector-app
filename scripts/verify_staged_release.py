#!/usr/bin/env python3
"""Verify a root-owned Sandbox qualification before using its exact image."""
import argparse
import json
import os
import re
import stat
import subprocess
from pathlib import Path

from qualify_staged_release import QualificationError, schema_dump, schema_hash, source_sql

REQUIRED_CHECKS = {
    "ready", "synthetic_product_smoke", "external_network_isolated",
    "schema_unchanged", "protected_runtime_denied",
}


def read_attestation(directory, sha, target, owner=0):
    if not re.fullmatch(r"[0-9a-f]{40}", sha) or target not in {"blue", "green"}:
        raise ValueError("Invalid release identity")
    directory = Path(directory)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o077:
        raise ValueError("Unprotected qualification directory")
    fd = os.open(directory / (sha + ".json"), os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o077:
            raise ValueError("Unprotected qualification")
        if info.st_size > 16384:
            raise ValueError("Oversized qualification")
        result = json.load(stream)
    if not isinstance(result, dict):
        raise ValueError("Invalid qualification")
    if (result.get("schema_version") != 1 or result.get("status") != "PASS"
            or result.get("source_revision") != sha or result.get("target_color") != target
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", result.get("web_image_id", ""))
            or not re.fullmatch(r"[0-9a-f]{64}", result.get("schema_sha256", ""))
            or not re.fullmatch(r"[A-Za-z0-9_]+", result.get("schema_revision", ""))
            or any(result.get("checks", {}).get(key) is not True for key in REQUIRED_CHECKS)):
        raise ValueError("Invalid qualification")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--expected-image")
    args = parser.parse_args()
    try:
        result = read_attestation(args.directory, args.sha, args.target)
        image = result["web_image_id"]
        if args.expected_image and image != args.expected_image:
            raise ValueError("Prepared image differs from the qualification")
        output = subprocess.run(
            ["docker", "image", "inspect", "--format",
             '{{.Id}}|{{index .Config.Labels "org.opencontainers.image.revision"}}', image],
            check=True, capture_output=True, text=True, timeout=15,
        ).stdout.strip()
        if output != image + "|" + args.sha:
            raise ValueError("Image provenance differs from the qualification")
        if (source_sql("SELECT version_num FROM alembic_version ORDER BY version_num") != result["schema_revision"]
                or schema_hash(schema_dump()) != result["schema_sha256"]):
            raise ValueError("Production schema changed after qualification")
    except (OSError, ValueError, TypeError, subprocess.SubprocessError, QualificationError):
        raise SystemExit("Staged release qualification failed.")
    print(image)


if __name__ == "__main__":
    main()
