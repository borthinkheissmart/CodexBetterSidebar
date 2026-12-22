import os
from pathlib import Path
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from files import MAX_BYTES, list_files, read_file


class FilePreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "sample"
        self.repo.mkdir()
        self.git("init", "-q")
        (self.repo / "src").mkdir()
        self.name = "src/测试 file.txt"
        self.file = self.repo / self.name
        self.file.write_bytes(b"before")
        self.git("add", "-f", "--", self.name)

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_tracked_working_copy(self):
        (self.repo / "untracked").write_bytes(b"skip")
        self.file.write_text("修改", encoding="utf-8-sig")
        self.assertEqual(list_files(self.repo, "sample"), [self.name])
        self.assertEqual(read_file(self.root, "sample", self.name), "修改")
        with self.assertRaises(ValueError):
            read_file(self.root, "sample", "untracked")

    def test_reject_sensitive_and_escape(self):
        names = [".env.dev", "credentials.json", "data.pem", ".npmrc", "id_rsa", ".access"]
        for name in names:
            (self.repo / name).write_bytes(b"skip")
        self.git("add", "-f", "--", *names)
        self.assertEqual(list_files(self.root, "sample"), [self.name])
        for name in names + ["../file", "..\\file", "/abs", "C:/abs", ".git/config",
                             "./" + self.name, self.name + ":stream", "", None]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                read_file(self.root, "sample", name)
        for name in ["..", "sample/src", "../sample", "sample\\..", "", None]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                list_files(self.root, name)

    def assert_inaccessible(self):
        self.assertEqual(list_files(self.root, "sample"), [])
        with self.assertRaises(ValueError):
            read_file(self.root, "sample", self.name)

    def simulate_link(self, target, **attrs):
        # Exercise the same lstat checks where sandbox/OS disallows creating links.
        original = Path.lstat
        def lstat(path):
            if path == target:
                return SimpleNamespace(**attrs)
            return original(path)
        with patch.object(Path, "lstat", lstat):
            self.assert_inaccessible()

    def test_hardlink(self):
        try:
            os.link(self.file, self.root / "outside")
        except PermissionError:
            self.simulate_link(self.file, st_mode=stat.S_IFREG, st_nlink=2)
        else:
            self.assert_inaccessible()

    def test_directory_link(self):
        folder = self.repo / "src"
        outside = self.root / "outside"
        folder.rename(outside)
        try:
            folder.symlink_to(outside, target_is_directory=True)
        except OSError:
            outside.rename(folder)
            self.simulate_link(folder, st_mode=stat.S_IFDIR,
                               st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        else:
            self.assert_inaccessible()

    def test_binary_and_truncated_utf8(self):
        for data in (b"a\x00b", b"\xff"):
            self.file.write_bytes(data)
            with self.assertRaises(ValueError):
                read_file(self.root, "sample", self.name)
        self.file.write_bytes(b"a" * (MAX_BYTES-1) + "截断".encode())
        text = read_file(self.root, "sample", self.name)
        self.assertIn("128 KiB", text)
        self.assertNotIn("\ufffd", text)


if __name__ == "__main__":
    unittest.main()
