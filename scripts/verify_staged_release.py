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
from validate_web_only_release import validate as validate_web_only

REQUIRED_CHECKS = {
    "ready", "synthetic_product_smoke", "external_network_isolated",
    "schema_unchanged", "protected_runtime_denied", "board_worker_persistence",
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
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", result.get("board_worker_image_id", ""))
            or any(result.get("checks", {}).get(key) is not True for key in REQUIRED_CHECKS)):
        raise ValueError("Invalid qualification")
    if "web_only" in result:
        web = result["web_only"]
        if (not isinstance(web, dict) or not re.fullmatch(r"[0-9a-f]{40}", web.get("base_revision", ""))
                or not re.fullmatch(r"[0-9a-f]{64}", web.get("qualification_sha256", ""))
                or any(not re.fullmatch(r"sha256:[0-9a-f]{64}", web.get(key, ""))
                       for key in ("worker_image_id", "poller_image_id"))):
            raise ValueError("Invalid Web-only qualification")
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
        worker_image = subprocess.run(
            ["docker", "inspect", "--format", "{{.Image}}", "boostudy-a01-worker-celery-worker-1"],
            check=True, capture_output=True, text=True, timeout=15,
        ).stdout.strip()
        if worker_image != result["board_worker_image_id"]:
            raise ValueError("The Worker used for persistence qualification changed")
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
        active = "blue" if args.target == "green" else "green"
        active_revision = subprocess.run(
            ["docker", "inspect", "--format", '{{index .Config.Labels "org.opencontainers.image.revision"}}',
             "boostudy_web_" + active], check=True, capture_output=True, text=True, timeout=15,
        ).stdout.strip()
        contract = validate_web_only(Path(__file__).resolve().parents[1], active_revision, args.sha)
        if bool(contract) != ("web_only" in result):
            raise ValueError("Web-only qualification is missing or unexpected")
        if contract and result["web_only"]["qualification_sha256"] != contract["qualification_sha256"]:
            raise ValueError("Web-only qualification differs from the release contract")
        if "web_only" in result:
            web = result["web_only"]
            if web["base_revision"] != active_revision:
                raise ValueError("The live Web-only release base changed")
            for container, template, expected in (
                ("boostudy_web_" + active, '{{index .Config.Labels "org.opencontainers.image.revision"}}', web["base_revision"]),
                ("boostudy-a01-worker-celery-worker-1", "{{.Image}}", web["worker_image_id"]),
                ("boostudy-telegram-poller-1", "{{.Image}}", web["poller_image_id"]),
            ):
                actual = subprocess.run(["docker", "inspect", "--format", template, container],
                                        check=True, capture_output=True, text=True, timeout=15).stdout.strip()
                if actual != expected:
                    raise ValueError("The live Web-only release base changed")
    except (OSError, ValueError, TypeError, subprocess.SubprocessError, QualificationError):
        raise SystemExit("Staged release qualification failed.")
    print(image)


if __name__ == "__main__":
    main()
