from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from prepare_environment_storage import ensure_empty_upload_root, tree_manifest


class EnvironmentStorageTests(unittest.TestCase):
    def test_manifest_tracks_content_without_exposing_file_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "nested").mkdir()
            (root / "nested" / "asset.bin").write_bytes(b"first")
            first = tree_manifest(root)
            (root / "nested" / "asset.bin").write_bytes(b"second")
            second = tree_manifest(root)
            self.assertNotEqual(first[0], second[0])
            self.assertEqual(second[1:], (1, 6))

    def test_empty_upload_root_is_created_and_existing_data_is_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "uploads"
            self.assertEqual(ensure_empty_upload_root(root, os.getuid(), os.getgid()), "created")
            self.assertEqual(root.stat().st_mode & 0o777, 0o750)
            file = root / "preserve.txt"
            file.write_text("keep", encoding="ascii")
            with self.assertRaises(ValueError):
                ensure_empty_upload_root(root, os.getuid(), os.getgid())
            self.assertEqual(file.read_text(encoding="ascii"), "keep")

    def test_manifest_refuses_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "target"
            target.write_text("content", encoding="ascii")
            (root / "link").symlink_to(target)
            with self.assertRaises(ValueError):
                tree_manifest(root)


if __name__ == "__main__":
    unittest.main()
