"""Synthetic thread indexes and event streams for native Git binding."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from gitcontext import resolve_git


class GitContextTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.enterContext(patch("gitcontext.os.environ", dict(os.environ, CODEX_HOME=str(self.home))))
        self.root = self.home / "workspace"
        self.first = self.root / "aaa"
        self.second = self.root / "中文 project"
        self.other = self.root / "nonrepo"
        self.other.mkdir(parents=True)
        for repo in (self.first, self.second):
            (repo / ".git").mkdir(parents=True)
            (repo / "src").mkdir()
        (self.home / "sessions").mkdir()
        self.db = sqlite3.connect(self.home / "state_5.sqlite")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE threads (id, cwd, rollout_path, thread_source, archived)")

    def thread(self, key, cwd=None, source="user", archived=0, header=None):
        log = self.home / "sessions" / f"rollout-{key}.jsonl"
        log.write_text(json.dumps({"type": "session_meta", "payload": {"id": header or key}}) + "\n")
        self.db.execute("INSERT INTO threads VALUES (?,?,?,?,?)",
                        (key, str(cwd or self.root), str(log), source, archived))
        self.db.commit()
        return log

    def operation(self, log, key="chat", turn="one", **item):
        event = {"type": "event_msg", "payload": {
            "type": "item_completed", "thread_id": key, "turn_id": turn,
            "item": {"status": "completed", **item},
        }}
        with log.open("a", encoding="utf8") as stream:
            stream.write(json.dumps(event) + "\n")

    def check(self, expected="", key="chat"):
        result = resolve_git(self.root, key)
        self.assertEqual(result["selected"], expected)
        self.assertEqual(bool(result["reason"]), bool(expected))
        self.assertEqual(bool(result["warning"]), not expected)
        self.assertNotIn(str(self.root), str(result))
        self.assertNotIn("PRIVATE", str(result))
        return result

    def test_direct_match_precedes_activity_and_nearest_repository_wins(self):
        (self.root / ".git").mkdir()
        log = self.thread("chat", self.second / "src")
        self.operation(log, type="FileChange", changes={"aaa/file.txt": {}})
        self.thread("child", self.first, "subagent")
        self.thread("parent")
        self.check(self.second.name)
        self.check(self.first.name, "child")
        self.check(self.root.name, "parent")

    def test_missing_outside_and_archived_threads_never_guess(self):
        self.thread("outside", self.home)
        self.thread("archive", self.second, archived=1)
        self.thread("review", self.first, source="guardian_review")
        self.thread("other", self.second)
        for key in (None, "", "unknown", "other' OR 1=1 --", "outside", "archive", "review", []):
            self.check(key=key)

    def test_external_cwd_and_shared_root_activity_explain_workspace_boundary_without_probing(self):
        outside = self.home / "PRIVATE"
        self.thread("elsewhere", outside)
        log = self.thread("chat")
        self.operation(log, type="CommandExecution", cwd=outside.as_uri(), exit_code=0)
        self.operation(log, type="FileChange", changes={str(outside / "src" / "test"): {}})
        stat = Path.stat

        def confined_stat(path, *args, **kwargs):
            self.assertFalse(path.is_relative_to(outside), "outside file access")
            return stat(path, *args, **kwargs)

        with patch.object(Path, "stat", confined_stat):
            for key in ("elsewhere", "chat"):
                result = self.check(key=key)
                self.assertEqual(result["code"], "outside")
                self.assertIn("项目在 Git 面板的可信工作区外", result["warning"])
                self.assertNotIn("没有可用", result["warning"])
            with patch("gitcontext._repos", return_value={}):
                self.assertEqual(self.check()["code"], "outside")

    def test_empty_states_distinguish_pending_no_repo_and_ambiguous(self):
        log = self.thread("chat")
        self.assertEqual(self.check()["code"], "pending")
        self.thread("direct", self.other)
        self.assertEqual(self.check(key="direct")["code"], "no_repo")
        with patch("gitcontext._repos", return_value={}):
            self.assertEqual(self.check()["code"], "no_repo")
        self.operation(log, type="CommandExecution", cwd=str(self.other), exit_code=0)
        result = self.check()
        self.assertEqual(result["code"], "no_repo")
        self.assertIn("没有可用的 Git 仓库", result["warning"])
        self.operation(log, type="CommandExecution", cwd=str(self.home / "PRIVATE"), exit_code=0)
        self.assertEqual(self.check()["code"], "ambiguous")
        self.operation(log, turn="new", type="FileChange",
                       changes={str(self.home / "PRIVATE1" / "x"): {}, str(self.home / "PRIVATE2" / "x"): {}})
        self.assertEqual(self.check()["code"], "ambiguous")
        self.operation(log, turn="next", type="FileChange",
                       changes={"nonrepo/x": {}, "second-nonrepo/x": {}})
        self.assertEqual(self.check()["code"], "ambiguous")

    def test_junction_is_outside_for_direct_and_shared_project_paths(self):
        link = self.root / "linked"
        self.thread("direct", link / "src")
        log = self.thread("chat")
        self.operation(log, type="FileChange", changes={"linked/src/test.txt": {}})
        with patch.object(Path, "is_junction", lambda p: p == link, create=True):
            for key in ("direct", "chat"):
                result = self.check(key=key)
                self.assertEqual(result["code"], "outside")
                self.assertIn("目录链接", result["warning"])
            self.operation(log, type="CommandExecution", cwd=str(self.home / "PRIVATE"), exit_code=0)
            self.assertEqual(self.check()["code"], "outside")
            self.operation(log, type="FileChange", changes={"aaa/file.txt": {}})
            self.assertEqual(self.check()["code"], "ambiguous")

    def test_single_repository_is_not_a_default_for_unrelated_projects(self):
        (self.first / ".git").rmdir()
        self.thread("unrelated", self.other)
        self.check(key="unrelated")
        log = self.thread("chat")
        self.check()
        self.operation(log, type="CommandExecution", exit_code=0, cwd=self.root.as_uri(),
                       command=["git", "-C", str(self.second), "status"], aggregated_output="PRIVATE")
        self.check()
        self.operation(log, type="FileChange", changes={"nonrepo/file.txt": {}})
        self.check()

    def test_shared_directory_uses_recent_owned_success_not_another_thread_or_failed_command(self):
        log = self.thread("chat")
        self.operation(log, key="parent", type="FileChange", changes={"aaa/x": {}})
        self.operation(log, key=None, type="CommandExecution", cwd=str(self.first), exit_code=0)
        self.operation(log, type="FileChange", changes={"aaa/x": {}}, status="failed")
        self.operation(log, type="CommandExecution", cwd=str(self.first), exit_code=1)
        self.check()
        self.operation(log, type="CommandExecution", cwd=(self.second / "src").as_uri(), exit_code=0)
        self.check(self.second.name)
        self.operation(log, turn="two", type="CommandExecution", cwd=str(self.root), exit_code=0)
        self.check(self.second.name)
        self.operation(log, turn="two", type="FileChange", changes={"aaa/src/file": {"diff": "PRIVATE"}})
        self.check(self.first.name)
        self.operation(log, turn="three", type="FileChange", changes={str(self.second / "new"): {}})
        self.check(self.second.name)

    def test_multiple_projects_in_one_turn_are_ambiguous(self):
        log = self.thread("chat")
        self.operation(log, type="FileChange", changes={"aaa/x": {}, str(self.second / "x"): {}})
        self.assertIn("多个", self.check()["warning"])
        self.operation(log, turn="two", type="CommandExecution", cwd=str(self.first), exit_code=0)
        self.operation(log, turn="two", type="CommandExecution", cwd=str(self.second), exit_code=0)
        self.check()
        self.operation(log, turn="three", type="CommandExecution", cwd=str(self.second), exit_code=0)
        self.check(self.second.name)

    def test_invalid_or_outside_evidence_cannot_revive_an_older_target(self):
        log = self.thread("chat")
        self.operation(log, type="FileChange", changes={"aaa/x": {}})
        self.check(self.first.name)
        for i, path in enumerate((str(self.home / "outside"), "../aaa", "file://remote/path", "aaa/.git")):
            self.operation(log, turn=str(i), type="CommandExecution", cwd=path, exit_code=0)
            self.check()

    def test_unverified_or_external_rollouts_are_ignored(self):
        log = self.thread("chat", header="not-chat")
        self.operation(log, type="FileChange", changes={"aaa/file.txt": {}})
        self.check()
        external = self.home / "chat.jsonl"
        external.write_text(log.read_text().replace("not-chat", "chat"))
        self.db.execute("UPDATE threads SET rollout_path=?", (str(external),))
        self.db.commit()
        self.check()

    def test_link_and_repository_checks_are_not_cached_with_the_log(self):
        log = self.thread("chat")
        self.operation(log, type="CommandExecution", cwd="aaa/src", exit_code=0)
        self.check(self.first.name)
        with patch("gitcontext._plain", side_effect=lambda p, directory: p != self.first / "src"):
            self.check()
        (self.first / "src" / ".git").write_text("gitdir: external")
        self.check()

    def test_bounded_scan_and_incomplete_writes(self):
        log = self.thread("chat")
        self.operation(log, type="FileChange", changes={"aaa/file.txt": {}})
        with log.open("ab") as stream:
            stream.write(b"x" * 2048 + b"\n")
        with patch("gitcontext._LOOKBACK", 1024):
            self.check()
            self.operation(log, type="FileChange", changes={str(self.second / "x"): {}})
            with log.open("ab") as stream:
                stream.write(b"bad line\n{")
            self.check(self.second.name)

    def test_oversized_new_operation_cannot_revive_an_older_project(self):
        log = self.thread("chat")
        self.operation(log, type="FileChange", changes={"aaa/file.txt": {}})
        self.operation(log, turn="two", type="CommandExecution", cwd=str(self.second),
                       exit_code=0, aggregated_output="x" * 2048)
        with patch("gitcontext._LINE", 1024):
            self.check()
