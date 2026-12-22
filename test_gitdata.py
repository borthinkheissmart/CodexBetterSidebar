"""Run from this folder with python -m unittest test_gitdata."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock
import stat

from gitdata import get_diff, get_git


@unittest.skipUnless(shutil.which("git"), "Git not installed")
class GitViewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "demo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=Test", "-c",
                        "user.email=test@example.org", "-c", "commit.gpgsign=false",
                        "-c", "core.autocrlf=false", "-c", "core.hooksPath=NUL", *args],
                       check=True, stdout=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_unborn_and_live_history(self):
        self.assertEqual(get_git(self.repo)["commits"], [])
        name = "中文 [1].txt"
        file = self.repo / name
        file.write_bytes(b"first\n")
        self.git("add", ".")
        self.assertIn("+first", get_diff(self.root, "demo", name))
        self.git("commit", "-qm", "one")
        file.write_bytes(b"first\nsecond\n")
        self.git("add", ".")
        self.git("commit", "-qm", "two")
        file.write_bytes(b"middle\n")
        self.git("add", ".")
        file.write_bytes(b"last\n")
        state = get_git(self.root)
        self.assertEqual(state["branch"], "main")
        self.assertEqual(state["files"], [
            dict(path=name, status="MM", added=2, deleted=3)])
        tip, parent = state["commits"]
        self.assertEqual(tip["parents"], [parent["id"]])
        self.assertEqual(state["head"], tip["id"])
        patch = get_diff(self.root, "demo", name)
        self.assertIn("+middle", patch)
        self.assertIn("+last", patch)

    def test_untracked_and_restrictions(self):
        (self.repo / "new").write_bytes(b"a\nb\n")
        (self.repo / "image").write_bytes(b"a\0")
        (self.repo / "large").write_bytes(b"a" * 300_000)
        self.assertEqual(get_diff(self.root, "", "new"), "+a\n+b")
        self.assertIn("二进制", get_diff(self.root, "", "image"))
        self.assertLess(len(get_diff(self.root, "", "large")), 100_000)
        for path in ("../new", ".git/config", ":/", "no", "*", "new:stream"):
            with self.assertRaises(ValueError):
                get_diff(self.root, "demo", path)
        self.assertRaises(ValueError, get_git, self.root, "../demo")
        self.assertEqual(get_git(self.root.parent / self.root.name / "demo")["repos"], ["demo"])
        other = self.root / "empty"
        other.mkdir()
        self.assertEqual(get_git(other)["repos"], [])

    def test_rejected_link_metadata(self):
        # Windows sandbox disallows creating links. Simulate link lstat metadata.
        link = self.repo / "link"
        link.write_text("private")
        real = Path.lstat
        for mode, count in ((stat.S_IFREG, 2), (stat.S_IFLNK, 1)):
            meta = Mock(st_mode=mode, st_nlink=count, st_file_attributes=0)
            with patch.object(Path, "lstat", lambda p: meta if p == link else real(p)):
                self.assertRaises(ValueError, get_diff, self.root, "demo", "link")

    def test_no_secret_reads(self):
        names = (".access", ".env", ".env.dev", "id_rsa", "credentials.json", "test.pem")
        for name in names:
            (self.repo / name).write_text("private")
        self.assertNotIn(".access", [f["path"] for f in get_git(self.repo)["files"]])
        for name in names:
            self.assertRaises(ValueError, get_diff, self.root, "demo", name)


if __name__ == "__main__":
    unittest.main()
