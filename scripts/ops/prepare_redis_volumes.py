#!/usr/bin/env python3
"""Create and safely prepare the dedicated Admin/Sandbox Redis volumes."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path


VOLUMES = ("boostudy_admin_redis_data", "boostudy_sandbox_redis_data")
REDIS_UID = 999
REDIS_GID = 1000
Runner = Callable[..., subprocess.CompletedProcess[str]]


def _run(command: list[str], run: Runner) -> subprocess.CompletedProcess[str]:
    result = run(command, check=False, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"Docker command failed: {command[1:3]}")
    return result


def prepare_path(path: Path, owner_uid: int = REDIS_UID, owner_gid: int = REDIS_GID) -> str:
    if path.is_symlink() or not path.is_dir():
        raise ValueError("Redis volume mountpoint must be a real directory")
    root_stat = path.stat(follow_symlinks=False)
    if root_stat.st_uid != owner_uid or root_stat.st_gid != owner_gid:
        if any(path.iterdir()):
            raise ValueError("refusing to change ownership of a non-empty Redis volume")
        os.chown(path, owner_uid, owner_gid)
        os.chmod(path, 0o750)
        return "initialized"

    for current, dirs, files in os.walk(path, followlinks=False):
        for name in (*dirs, *files):
            item = Path(current) / name
            item_stat = item.lstat()
            if stat.S_ISLNK(item_stat.st_mode):
                raise ValueError("refusing symlink inside a Redis volume")
            if item_stat.st_uid != owner_uid or item_stat.st_gid != owner_gid:
                raise ValueError("refusing Redis volume entries with unexpected ownership")
    os.chmod(path, 0o750)
    return "verified"


def ensure_volume(name: str, run: Runner = subprocess.run) -> str:
    if name not in VOLUMES:
        raise ValueError(f"unsupported Redis volume: {name}")

    root_result = _run(["docker", "info", "--format", "{{.DockerRootDir}}"], run)
    docker_root = Path(root_result.stdout.strip())
    expected = docker_root / "volumes" / name / "_data"
    inspect = run(
        ["docker", "volume", "inspect", "--format", "{{.Driver}}|{{.Mountpoint}}", name],
        check=False,
        capture_output=True,
        text=True,
    )
    created = False
    if inspect.returncode != 0:
        _run(["docker", "volume", "create", "--driver", "local", name], run)
        created = True
        inspect = _run(
            ["docker", "volume", "inspect", "--format", "{{.Driver}}|{{.Mountpoint}}", name],
            run,
        )

    driver, separator, raw_mountpoint = inspect.stdout.strip().partition("|")
    if not separator or driver != "local":
        raise ValueError(f"Redis volume {name} is not a local Docker volume")
    mountpoint = Path(raw_mountpoint)
    if mountpoint.resolve(strict=True) != expected.resolve(strict=True):
        raise ValueError(f"Redis volume {name} has an unexpected mountpoint")
    path_state = prepare_path(mountpoint)
    return "created" if created else path_state


def main(argv: Sequence[str] | None = None) -> int:
    if list(argv or sys.argv[1:]):
        print("usage: prepare_redis_volumes.py", file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("must run as root", file=sys.stderr)
        return 2
    try:
        for name in VOLUMES:
            print(f"{name}: {ensure_volume(name)}")
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Redis volume preparation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
