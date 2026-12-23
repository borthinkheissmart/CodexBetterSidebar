"""Behaviour across independent chat and card MCP calls, using synthetic data."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import panels
import planner


def work(n=5, effort="medium", overlap="low"):
    return dict(parallel_tasks=n, effort=effort, overlap=overlap)


class Planner(unittest.TestCase):
    def test_independent_stdio_workers_share_settings_and_expire_old_suggestions(self):
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        (home / "sessions").mkdir()
        log = home / "sessions" / "rollout-example.jsonl"
        db = sqlite3.connect(home / "state_5.sqlite")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE threads (id, cwd, rollout_path, created_at, updated_at, name,
                agent_nickname, agent_role, agent_path, thread_source, tokens_used, archived);
            CREATE TABLE thread_spawn_edges (parent_thread_id, child_thread_id);
        """)
        db.execute("INSERT INTO threads VALUES ('example', ?, ?, 1, 1, 'PRIVATE', '', '', '', 'user', 99, 0)",
                   (str(home), str(log)))
        db.commit()

        def start(turn):
            with log.open("a", encoding="utf8") as out:
                out.write(json.dumps(dict(type="event_msg", payload=dict(type="task_started", turn_id=turn))) + "\n")

        def worker(tool, **args):
            msg = dict(id=1, jsonrpc="2.0", method="tools/call",
                       params=dict(name=tool, arguments=args, _meta={"threadId": "example"}))
            out = subprocess.check_output([sys.executable, "-B", str(Path(panels.__file__))],
                                          input=(json.dumps(msg) + "\n").encode(), timeout=15,
                                          env=dict(os.environ, CODEX_HOME=str(home)))
            result = json.loads(out)["result"]
            if tool == "delegation_plan":
                self.assertNotIn("PRIVATE", str(result))
                return json.loads(result["content"][0]["text"])
            return result["_meta"]["sidebar"]["value"]

        start("alpha")
        self.assertTrue(worker("set_delegation", thread="example", mode="speed", limit=8)["saved"])
        self.assertEqual(worker("delegation_plan", **work(12, "large"))["count"], 8)
        state = worker("show_agents", kind="sessions")["delegation"]
        self.assertEqual((state["mode"], state["max"], state["count"]), ("speed", 8, 8))
        start("beta")
        self.assertIsNone(worker("show_agents", kind="sessions")["delegation"]["count"])

    def test_modes_and_parent_work(self):
        for mode, medium, large in (("save", 1, 2), ("balanced", 2, 5), ("speed", 4, 5)):
            for inputs, expected in ((work(1), 0), (work(6, "small"), 0),
                                     (work(6, "large", "high"), 0), (work(2), 1),
                                     (work(8), medium), (work(8, "large"), large)):
                with self.subTest(mode=mode, inputs=inputs):
                    self.assertEqual(planner.recommend(inputs, mode, 5)["count"], expected)
        self.assertEqual(planner.recommend(work(6, overlap="medium"), "balanced", 5)["count"], 1)
        self.assertEqual(planner.recommend(work(11, "large"), "balanced", 10)["count"], 10)
        self.assertEqual(planner.recommend(work(11, "large"), "speed", 1)["count"], 1)

    def test_all_valid_modes_respect_capacity_and_independent_work(self):
        for n in range(1, 15):
            for effort in planner.EFFORT:
                for overlap in planner.OVERLAP:
                    for limit in range(1, 11):
                        counts = [planner.recommend(work(n, effort, overlap), mode, limit)["count"]
                                  for mode in planner.MODES]
                        self.assertEqual(sorted(counts), counts)
                        self.assertTrue(0 <= counts[0] <= counts[-1] <= min(limit, n - 1))


class ChatPlanner(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home)))
        self.turn = "turn-1"
        self.nodes = [dict(id="private", parent="", status="running", task="PRIVATE")]
        self.enterContext(patch.object(panels, "get_thread", side_effect=lambda thread, *args, **kwargs:
                                      dict(selected=thread, turnKey=self.turn, nodes=self.nodes)))
        self.settings = dict(value=10, default=5)
        self.enterContext(patch.object(panels, "read_settings", return_value=self.settings))

    def request(self, name, args, thread="chat-one"):
        result = panels.dispatch("tools/call", {"name": name, "arguments": args, "_meta": {"threadId": thread}})
        if result.get("isError"):
            return result
        if name == "delegation_plan":
            return json.loads(result["content"][0]["text"])
        return result["_meta"]["sidebar"]["value"]

    def view(self, thread="chat-one"):
        return self.request("show_agents", {"kind": "sessions"}, thread)["delegation"]

    def save(self, mode="balanced", limit=None, thread="chat-one", **extra):
        return self.request("set_delegation", dict(thread=thread, mode=mode, limit=limit, **extra))

    def test_balanced_by_default_private_and_isolated(self):
        state = self.view()
        self.assertFalse(state["saved"])
        self.assertEqual((state["mode"], state["max"], state["count"]), ("balanced", 5, None))
        self.assertEqual(list(self.home.iterdir()), [])
        advice = self.request("delegation_plan", work())
        self.assertEqual((advice["mode"], advice["count"], advice["additional"]), ("均衡", 2, 2))
        self.assertEqual(self.view()["count"], 2)
        self.assertIsNone(self.view("chat-two")["count"])
        files = list(self.home.rglob("*.*"))
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].suffix, ".plan")
        for secret in ("PRIVATE", "chat-one", "turn-1", "private"):
            self.assertNotIn(secret, str(advice) + files[0].name + files[0].read_text())
        self.turn = "turn-2"
        self.assertIsNone(self.view()["count"])

    def test_settings_recalculate_this_turn_but_only_in_this_chat(self):
        self.request("delegation_plan", work(12, "large"))
        self.assertEqual(self.save("save", 10)["count"], 2)
        self.assertEqual(self.save("speed", 10)["count"], 10)
        self.settings["default"] = 2
        self.assertEqual(self.view()["max"], 10)
        self.assertEqual(self.view("chat-two")["max"], 2)
        self.assertEqual(self.view("chat-two")["mode"], "balanced")
        self.assertEqual(self.request("delegation_plan", work(12, "large"))["count"], 10)
        self.assertEqual(self.save()["count"], 2)
        self.settings["default"] = 4
        self.assertEqual(self.view()["count"], 4)

    def test_busy_and_waiting_already_occupy_places(self):
        self.nodes += [dict(parent="private", status=s) for s in ("tool", "waiting", "done", "stopped")]
        self.assertEqual(self.request("delegation_plan", work())["additional"], 0)
        self.assertEqual(self.request("delegation_plan", work(5, "large"))["additional"], 2)
        self.assertEqual(self.request("delegation_plan", work(1))["additional"], 0)

    def test_malformed_requests_and_wrong_chat_never_write(self):
        for choice in (dict(mode="unknown"), dict(limit=0), dict(limit=11), dict(limit=False),
                       dict(thread="chat-two"), dict(path="elsewhere")):
            self.assertIn("error", self.save(**choice))
        for query in (work(0), work(True), work(101), work(4, "bad"), work(2, "small", ["a"]),
                      dict(work(), thread="chat-two"), dict(work(), prompt="PRIVATE")):
            self.assertTrue(self.request("delegation_plan", query)["isError"])
        self.assertIn("error", self.request("delegation_plan", work(), None))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_bad_cache_and_write_failure_leave_preferences_intact(self):
        self.save("save", 3)
        self.request("delegation_plan", work())
        next(self.home.rglob("*.plan")).write_bytes(b"{")
        self.assertIsNone(self.view()["count"])
        with patch("planner.os.replace", side_effect=PermissionError):
            self.assertIn("error", self.save("speed", 10))
            self.assertEqual(self.request("delegation_plan", work())["count"], 1)
        self.assertEqual(self.view()["limit"], 3)
        next(self.home.rglob("*.json")).write_bytes(b"bad-pref")
        self.assertIn("error", self.request("delegation_plan", work()))
        self.assertIn("error", self.view())
        self.assertTrue(self.save()["saved"])

    def test_without_a_turn_id_no_recommendation_carries_over(self):
        self.turn = ""
        self.assertEqual(self.request("delegation_plan", work())["count"], 2)
        self.assertIsNone(self.view()["count"])
        self.assertEqual(list(self.home.iterdir()), [])
