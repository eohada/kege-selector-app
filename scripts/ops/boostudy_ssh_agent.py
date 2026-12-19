#!/usr/bin/python3
"""Start the operator's SSH agent without replacing a live socket."""

import os
import socket
import stat
import sys
from pathlib import Path


def prepare_socket(path: Path) -> None:
    parent = path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise RuntimeError("SSH directory must be owned by the operator and private")

    try:
        original = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(original.st_mode) or original.st_uid != os.getuid():
        raise RuntimeError("Refusing to replace a non-socket or another user's socket")

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(1)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            pass
        except FileNotFoundError:
            return
        else:
            raise RuntimeError("An SSH agent is already listening on the socket")

    try:
        current = path.lstat()
    except FileNotFoundError:
        return
    if (current.st_dev, current.st_ino) != (original.st_dev, original.st_ino):
        raise RuntimeError("SSH agent socket changed while checking it")
    path.unlink()


def main() -> int:
    path = Path.home() / ".ssh" / "boostudy-agent.sock"
    try:
        prepare_socket(path)
        os.execv("/usr/bin/ssh-agent", ["ssh-agent", "-D", "-a", str(path)])
    except (OSError, RuntimeError) as error:
        print(f"Cannot start BooStudy SSH agent: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
