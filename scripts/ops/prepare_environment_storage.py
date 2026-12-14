#!/usr/bin/env python3
"""Prepare private Admin/Sandbox upload roots without copying shared user files."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path


ROOT = Path("/opt/boostudy")
PROFILES = {
    "admin": {
        "container": "boostudy-web_admin-1",
        "uploads": ROOT / "admin-uploads",
        "static_uploads": ROOT / "admin-static-uploads",
    },
    "sandbox": {
        "container": "boostudy-web_sandbox-1",
        "uploads": ROOT / "sandbox-uploads",
        "static_uploads": ROOT / "sandbox-static-uploads",
    },
}
Runner = Callable[..., subprocess.CompletedProcess[str]]


def tree_manifest(root: Path) -> tuple[str, int, int]:
    if root.is_symlink() or not root.is_dir():
        raise ValueError("storage snapshot must be a real directory")
    digest = hashlib.sha256()
    file_count = 0
    total_bytes = 0
    for path in sorted(root.rglob("*")):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("refusing symlink in environment storage")
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update((b"D\0" if stat.S_ISDIR(info.st_mode) else b"F\0") + relative + b"\0")
        if stat.S_ISREG(info.st_mode):
            file_count += 1
            total_bytes += info.st_size
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
        elif not stat.S_ISDIR(info.st_mode):
            raise ValueError("unsupported file type in environment storage")
    return digest.hexdigest(), file_count, total_bytes


def ensure_empty_upload_root(path: Path, owner_uid: int = 0, owner_gid: int = 0) -> str:
    if path.is_symlink():
        raise ValueError(f"refusing symlink at {path.name}")
    if not path.exists():
        path.mkdir(mode=0o750, parents=False)
        os.chown(path, owner_uid, owner_gid)
        return "created"
    if not path.is_dir() or any(path.iterdir()):
        raise ValueError(f"refusing to replace non-empty upload root {path.name}")
    os.chown(path, owner_uid, owner_gid)
    os.chmod(path, 0o750)
    return "verified_empty"


def _run(command: list[str], run: Runner) -> subprocess.CompletedProcess[str]:
    result = run(command, check=False, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"storage preparation command failed: {command[:3]}")
    return result


def _has_container_layer_upload_changes(container: str, run: Runner) -> bool:
    result = _run(["docker", "diff", container], run)
    return any(
        line[1:].startswith("/app/app/static/uploads")
        for line in result.stdout.splitlines()
        if len(line) > 2
    )


def _set_private_modes(root: Path) -> None:
    for current, dirs, files in os.walk(root, topdown=False, followlinks=False):
        current_path = Path(current)
        os.chown(current_path, 0, 0)
        os.chmod(current_path, 0o750)
        for name in files:
            path = current_path / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("refusing non-regular environment upload file")
            os.chown(path, 0, 0)
            os.chmod(path, 0o640)


def prepare_profile(name: str, run: Runner = subprocess.run) -> dict[str, str | int]:
    if name not in PROFILES:
        raise ValueError(f"unsupported environment profile: {name}")
    profile = PROFILES[name]
    upload_state = ensure_empty_upload_root(profile["uploads"])
    container = str(profile["container"])
    if _has_container_layer_upload_changes(container, run):
        raise ValueError(f"{name} container has unpersisted static uploads; refusing migration")

    destination = Path(profile["static_uploads"])
    if destination.is_symlink():
        raise ValueError(f"refusing symlink at {destination.name}")
    temporary: Path | None = Path(tempfile.mkdtemp(prefix=f".r-a092-{name}-static-", dir=ROOT))
    try:
        _run(["docker", "cp", f"{container}:/app/app/static/uploads/.", str(temporary)], run)
        incoming = tree_manifest(temporary)
        if destination.exists():
            existing = tree_manifest(destination)
            if incoming[0] != existing[0]:
                raise ValueError(f"existing {name} static upload snapshot differs; preserving it")
            shutil.rmtree(temporary)
            temporary = None
            _set_private_modes(destination)
            state = "verified"
        else:
            _set_private_modes(temporary)
            os.replace(temporary, destination)
            temporary = None
            state = "created"
    finally:
        if temporary is not None and temporary.exists() and temporary.is_dir():
            shutil.rmtree(temporary)
    return {
        "profile": name,
        "uploads": upload_state,
        "static_uploads": state,
        "static_files": incoming[1],
        "static_bytes": incoming[2],
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = list(argv or sys.argv[1:])
    if args and args != ["admin", "sandbox"]:
        print("usage: prepare_environment_storage.py [admin sandbox]", file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("must run as root", file=sys.stderr)
        return 2
    try:
        for name in args or ("admin", "sandbox"):
            result = prepare_profile(name)
            print(
                f"{name}: uploads={result['uploads']} static={result['static_uploads']} "
                f"files={result['static_files']} bytes={result['static_bytes']}"
            )
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"environment storage preparation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
