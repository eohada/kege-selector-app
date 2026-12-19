import shutil
import subprocess
import time

import pytest

from scripts.ops import rotate_sandbox_redis_credentials as rotation


@pytest.mark.skipif(not shutil.which("redis-server") or not shutil.which("redis-cli"),
                    reason="Redis tools are unavailable")
def test_acl_rotation_retires_old_password(tmp_path, monkeypatch):
    acl = tmp_path / "users.acl"
    socket = tmp_path / "redis.sock"
    old, new = "synthetic-old-password", "synthetic-new-password"
    acl.write_text(rotation.acl_text(old), encoding="ascii")
    server = subprocess.Popen(
        ["redis-server", "--port", "0", "--unixsocket", str(socket), "--aclfile", str(acl),
         "--save", "", "--appendonly", "no"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            if socket.exists():
                break
            time.sleep(0.1)
        assert socket.exists()
        original_run = rotation.run

        def local_redis(args, **kwargs):
            assert args == ["docker", "exec", "-i", rotation.REDIS, "redis-cli", "--raw"]
            return original_run(["redis-cli", "-s", str(socket), "--raw"], **kwargs)

        monkeypatch.setattr(rotation, "run", local_redis)
        monkeypatch.setattr(rotation, "ACL", acl)
        assert rotation.redis_command(old, "PING") == ["OK", "PONG"]
        rotation.write_mounted_acl(rotation.acl_text(old, new))
        rotation.load_acl(old)
        assert rotation.redis_command(new, "PING") == ["OK", "PONG"]
        rotation.write_mounted_acl(rotation.acl_text(new))
        rotation.load_acl(new)
        assert rotation.redis_command(old, "PING")[0:1] != ["OK"]
        assert rotation.redis_command(new, "PING") == ["OK", "PONG"]
    finally:
        server.terminate()
        server.wait(timeout=10)
