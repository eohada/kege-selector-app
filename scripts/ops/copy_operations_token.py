#!/usr/bin/env python3
"""Copy the encrypted owner Operations token to a Wayland clipboard once."""

import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile


KEYS = Path.home() / ".local/share/boostudy-backup-keys/r-a09.1-20261212"
TOKEN = Path.home() / ".local/share/oristera-ops/operations-api-token-20261215.asc.gpg"


def main() -> int:
    if sys.argv[1:] != ["--in-scope"]:
        env = os.environ.copy()
        if not env.get("WAYLAND_DISPLAY"):
            runtime = Path("/run/user") / str(os.getuid())
            sockets = [p for p in runtime.glob("wayland-*") if stat.S_ISSOCK(p.stat().st_mode)]
            if len(sockets) != 1:
                raise RuntimeError("Wayland session is ambiguous")
            env["XDG_RUNTIME_DIR"] = str(runtime)
            env["WAYLAND_DISPLAY"] = sockets[0].name
        return subprocess.call([
            "systemd-run", "--user", "--scope", "--property=MemoryMax=512M",
            "--property=MemorySwapMax=0", "--", sys.executable, str(Path(__file__).resolve()), "--in-scope",
        ], env=env)
    relative = next((line.split(":", 2)[2].strip() for line in
                     Path("/proc/self/cgroup").read_text().splitlines() if line.startswith("0::")), None)
    if not relative:
        raise RuntimeError("memory isolation unavailable")
    group = Path("/sys/fs/cgroup") / relative.lstrip("/")
    if (group / "memory.swap.max").read_text().strip() != "0" or not (group / "memory.max").read_text().strip().isdigit():
        raise RuntimeError("memory isolation unavailable")
    if not shutil.which("wl-copy") or not os.environ.get("WAYLAND_DISPLAY"):
        raise RuntimeError("Wayland clipboard unavailable")
    for path in (KEYS / "private-key.asc", KEYS / "passphrase.txt", TOKEN):
        if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
            raise RuntimeError("unsafe local file permissions")
    with tempfile.TemporaryDirectory(prefix="oristera-ops-", dir="/dev/shm") as home:
        env = {**os.environ, "GNUPGHOME": home}
        try:
            subprocess.run(["gpg", "--batch", "--import", str(KEYS / "private-key.asc")], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
            decrypt = subprocess.Popen([
                "gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase-file",
                str(KEYS / "passphrase.txt"), "--decrypt", str(TOKEN),
            ], env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            try:
                copied = subprocess.run(["wl-copy", "--paste-once", "--type", "text/plain"],
                                        stdin=decrypt.stdout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            finally:
                decrypt.stdout.close()
            if decrypt.wait() or copied.returncode:
                raise RuntimeError("clipboard transfer failed")
        finally:
            subprocess.run(["gpgconf", "--kill", "gpg-agent"], env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    print("Токен скопирован для однократной вставки.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError):
        print("Не удалось подготовить безопасную вставку токена.", file=sys.stderr)
        raise SystemExit(1) from None
