from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from prepare_redis_volumes import prepare_path


class RedisVolumePreparationTests(unittest.TestCase):
    def test_initializes_only_empty_volume_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "volume"
            path.mkdir(mode=0o755)
            with patch("prepare_redis_volumes.os.chown") as chown:
                state = prepare_path(path, os.getuid() + 1, os.getgid() + 1)
            chown.assert_called_once_with(path, os.getuid() + 1, os.getgid() + 1)
            self.assertEqual(state, "initialized")
            self.assertEqual(path.stat().st_mode & 0o777, 0o750)

    def test_verifies_owned_volume_without_changing_contents(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "volume"
            path.mkdir()
            file = path / "appendonly.aof"
            file.write_text("existing data", encoding="ascii")
            state = prepare_path(path, os.getuid(), os.getgid())
            self.assertEqual(state, "verified")
            self.assertEqual(file.read_text(encoding="ascii"), "existing data")

    def test_refuses_unowned_non_empty_volume(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "volume"
            path.mkdir()
            (path / "existing-data").write_text("preserve", encoding="ascii")
            with self.assertRaises(ValueError):
                prepare_path(path, os.getuid() + 1, os.getgid() + 1)

    def test_refuses_symlinked_volume_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            target = base / "real"
            target.mkdir()
            link = base / "link"
            link.symlink_to(target, target_is_directory=True)
            with self.assertRaises(ValueError):
                prepare_path(link, os.getuid(), os.getgid())


if __name__ == "__main__":
    unittest.main()
