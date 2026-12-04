"""Create environment-specific remote-admin tokens in a private file."""

from __future__ import annotations

import argparse
import os
import secrets
import stat
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New private output file; it must not already exist")
    args = parser.parse_args()

    output = args.output.expanduser().resolve()
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if stat.S_IMODE(output.parent.stat().st_mode) & 0o077:
        parser.error("the output directory must be private (mode 700 or stricter)")
    tokens = {
        "PRODUCTION_ADMIN_TOKEN": secrets.token_urlsafe(48),
        "SANDBOX_ADMIN_TOKEN": secrets.token_urlsafe(48),
        "ADMIN_ADMIN_TOKEN": secrets.token_urlsafe(48),
    }
    content = "".join(f"{name}={value}\n" for name, value in tokens.items())
    fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except Exception:
        output.unlink(missing_ok=True)
        raise
    print(f"Токены созданы в файле с правами 600: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
