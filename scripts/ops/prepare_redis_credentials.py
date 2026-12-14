#!/usr/bin/env python3
"""Create separated Admin/Sandbox Redis credentials without printing secrets."""

from __future__ import annotations

import argparse
import hashlib
import os
import secrets
import stat
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit


PROFILES = {
    "admin": ("admin", "redis-admin"),
    "sandbox": ("sandbox", "redis-sandbox"),
}


def _read_env(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.lstrip().startswith("#"):
            continue
        key, separator, value = line.partition("=")
        if not separator or key in values:
            raise ValueError(f"invalid or duplicate setting in {path.name}")
        values[key] = value
    return values


def _write_secure(path: Path, payload: bytes, mode: int, uid: int, gid: int) -> None:
    if path.is_symlink():
        raise ValueError(f"refusing symlink at {path.name}")
    temporary = path.with_name(path.name + ".new")
    if temporary.exists() or temporary.is_symlink():
        raise ValueError(f"temporary path already exists for {path.name}")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.chown(temporary, uid, gid)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
        os.chown(path, uid, gid)
        os.chmod(path, mode)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def prepare(
    root: Path,
    *,
    owner_uid: int = 0,
    owner_gid: int = 0,
) -> None:
    if root.is_symlink():
        raise ValueError("credential directory must not be a symlink")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chown(root, owner_uid, owner_gid)
    os.chmod(root, 0o700)

    for profile, (username, host) in PROFILES.items():
        env_path = root / f"{profile}.env"
        password_path = root / f"{profile}-password"
        acl_path = root / f"{profile}-users.acl"
        for path in (env_path, password_path, acl_path):
            if path.is_symlink():
                raise ValueError(f"refusing symlink at {path.name}")
            if path.exists() and not path.is_file():
                raise ValueError(f"expected regular file at {path.name}")
        existing = (env_path.exists(), password_path.exists())
        if existing[0] != existing[1]:
            raise ValueError(f"incomplete existing credential pair for {profile}")
        if existing[0]:
            values = _read_env(env_path)
            password = password_path.read_text(encoding="ascii")
            parsed = urlsplit(values.get("REDIS_URL", ""))
            if (
                not password
                or parsed.username != username
                or unquote(parsed.password or "") != password
                or parsed.hostname != host
                or parsed.port != 6379
                or parsed.path != "/0"
            ):
                raise ValueError(f"existing credentials do not match for {profile}")
        else:
            password = secrets.token_urlsafe(48)

        encoded_password = quote(password, safe="-_")
        redis_url = f"redis://{username}:{encoded_password}@{host}:6379/0"
        env = (
            f"REDIS_URL={redis_url}\n"
            f"CELERY_BROKER_URL={redis_url}\n"
            f"CELERY_RESULT_BACKEND={redis_url}\n"
        ).encode("ascii")
        acl_hash = hashlib.sha256(password.encode("ascii")).hexdigest()
        acl = f"user default on nopass -@all +ping\nuser {username} on #{acl_hash} ~* &* +@all\n".encode("ascii")

        if not existing[0]:
            _write_secure(password_path, password.encode("ascii"), 0o600, owner_uid, owner_gid)
        else:
            os.chown(password_path, owner_uid, owner_gid)
            os.chmod(password_path, 0o600)
        _write_secure(env_path, env, 0o600, owner_uid, owner_gid)
        _write_secure(acl_path, acl, 0o644, owner_uid, owner_gid)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/etc/boostudy-redis"))
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("must run as root")
    try:
        prepare(args.root)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print("Admin/Sandbox Redis credentials prepared; secret values were not printed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
