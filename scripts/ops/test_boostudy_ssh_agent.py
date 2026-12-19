import os
import socket
import tempfile
import unittest
from pathlib import Path

from boostudy_ssh_agent import prepare_socket


class PrepareSocketTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "agent.sock"

    def test_missing_and_stale_socket(self):
        prepare_socket(self.path)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(self.path))
        prepare_socket(self.path)
        self.assertFalse(self.path.exists())

    def test_live_socket_is_preserved(self):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(self.path))
            listener.listen(1)
            with self.assertRaisesRegex(RuntimeError, "already listening"):
                prepare_socket(self.path)
            self.assertTrue(self.path.exists())

    def test_regular_file_and_symlink_are_preserved(self):
        self.path.write_text("not a socket", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "non-socket"):
            prepare_socket(self.path)
        self.path.unlink()
        self.path.symlink_to("missing")
        with self.assertRaisesRegex(RuntimeError, "non-socket"):
            prepare_socket(self.path)
        self.assertTrue(self.path.is_symlink())

    def test_public_directory_is_rejected(self):
        os.chmod(self.directory.name, 0o755)
        with self.assertRaisesRegex(RuntimeError, "private"):
            prepare_socket(self.path)


if __name__ == "__main__":
    unittest.main()
