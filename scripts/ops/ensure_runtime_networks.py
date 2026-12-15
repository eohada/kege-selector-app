#!/usr/bin/env python3
"""Create or verify the private Docker networks used by each runtime."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Sequence


NETWORKS = (
    "boostudy_production_runtime",
    "boostudy_admin_runtime",
    "boostudy_sandbox_runtime",
    "boostudy_python_sandbox",
)
Runner = Callable[..., subprocess.CompletedProcess[str]]


def _inspect(name: str, run: Runner) -> bool:
    result = run(
        ["docker", "network", "inspect", "--format", "{{.Driver}}|{{.Internal}}", name],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return False
    driver, separator, internal = result.stdout.strip().partition("|")
    if not separator or driver != "bridge" or internal.lower() != "true":
        raise RuntimeError(f"network {name} exists but is not a private bridge network")
    return True


def ensure_network(name: str, run: Runner = subprocess.run) -> str:
    if name not in NETWORKS:
        raise ValueError(f"unsupported runtime network: {name}")
    if _inspect(name, run):
        return "verified"

    created = run(
        ["docker", "network", "create", "--driver", "bridge", "--internal", name],
        check=False,
        capture_output=True,
        text=True,
    )
    if created.returncode != 0 and not _inspect(name, run):
        raise RuntimeError(f"could not create private runtime network {name}")
    if not _inspect(name, run):
        raise RuntimeError(f"private runtime network {name} failed verification")
    return "created"


def main(argv: Sequence[str] | None = None) -> int:
    args = list(argv or sys.argv[1:])
    if args:
        print("usage: ensure_runtime_networks.py", file=sys.stderr)
        return 2
    try:
        for name in NETWORKS:
            state = ensure_network(name)
            print(f"{name}: {state}")
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"runtime network preparation failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
