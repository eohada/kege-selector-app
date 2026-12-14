from __future__ import annotations

import hashlib
import os
import stat
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from prepare_redis_credentials import prepare


class RedisCredentialPreparationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "redis-credentials"
        self.uid = os.getuid()
        self.gid = os.getgid()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def prepare(self) -> None:
        prepare(
            self.root,
            owner_uid=self.uid,
            owner_gid=self.gid,
        )

    def test_creates_separate_hashed_credentials_with_restricted_modes(self) -> None:
        self.prepare()
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
        for profile, username, host in (
            ("admin", "admin", "redis-admin"),
            ("sandbox", "sandbox", "redis-sandbox"),
        ):
            env = (self.root / f"{profile}.env").read_text(encoding="ascii")
            password = (self.root / f"{profile}-password").read_text(encoding="ascii")
            acl = (self.root / f"{profile}-users.acl").read_text(encoding="ascii")
            parsed = urlsplit(env.splitlines()[0].split("=", 1)[1])
            self.assertEqual(parsed.username, username)
            self.assertEqual(parsed.hostname, host)
            self.assertEqual(parsed.password, password)
            self.assertIn(f"#{hashlib.sha256(password.encode()).hexdigest()}", acl)
            self.assertNotIn(password, acl)
            self.assertEqual(stat.S_IMODE((self.root / f"{profile}.env").stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((self.root / f"{profile}-password").stat().st_mode), 0o600)
            self.assertEqual((self.root / f"{profile}-password").stat().st_uid, self.uid)
            self.assertEqual((self.root / f"{profile}-password").stat().st_gid, self.gid)
            self.assertIn("user default on nopass -@all +ping", acl)
        self.assertNotEqual(
            (self.root / "admin-password").read_bytes(),
            (self.root / "sandbox-password").read_bytes(),
        )

    def test_is_idempotent_and_refuses_mismatched_existing_secret(self) -> None:
        self.prepare()
        before = (self.root / "admin-password").read_bytes()
        self.prepare()
        self.assertEqual((self.root / "admin-password").read_bytes(), before)
        (self.root / "admin.env").write_text("REDIS_URL=redis://admin:wrong@redis-admin:6379/0\n")
        with self.assertRaises(ValueError):
            self.prepare()

    def test_refuses_symlinked_credential_files(self) -> None:
        self.root.mkdir(mode=0o700)
        target = self.root / "outside"
        target.write_text("do not modify\n", encoding="ascii")
        (self.root / "admin-password").symlink_to(target)
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(target.read_text(encoding="ascii"), "do not modify\n")


if __name__ == "__main__":
    unittest.main()
