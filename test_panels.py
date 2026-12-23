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
from gitdata import _git, _status, change_counts

class Panels(unittest.TestCase):
    def test_git_advice_reflects_live_state(self):
        for statuses, branch, ahead, behind, advice in (
                ([], "main", 0, 0, "工作区干净"),
                ([" M", "??"], "main", 0, 0, "核对差异"),
                (["MM"], "main", 0, 0, "暂存区"),
                (["UU", "A "], "main", 1, 0, "合并冲突"),
                ([], "HEAD", 0, 0, "分离 HEAD"),
                ([], "main", 1, 2, "落后"),
                ([], "main", 2, 0, "未推送")):
            with self.subTest(statuses=statuses, advice=advice):
                state = dict(selected="demo", branch=branch, ahead=ahead, behind=behind,
                             **change_counts(statuses))
                self.assertIn(advice, panels._guidance(state))
        self.assertEqual(change_counts(["UU", "MM", "??", "A ", " D"]),
                         dict(conflicts=1, staged=2, unstaged=2, untracked=1))

    def test_unmatched_git_reasons_reach_panel_and_agent_without_reading_a_repository(self):
        for code, hint in (("outside", "范围外"), ("no_repo", "授权"),
                           ("ambiguous", "目标仓库"), ("pending", "任务所在目录")):
            match = dict(selected="", reason="", warning="正在核对目录", code=code)
            with self.subTest(code=code), patch.object(panels, "resolve_git", return_value=match), \
                    patch.object(panels, "get_git", side_effect=AssertionError), \
                    patch.object(panels, "git_summary", side_effect=AssertionError):
                meta = {"threadId": "chat"}
                view = panels.call("show_git", {"kind": "git"}, meta)["_meta"]["sidebar"]["value"]
                agent = json.loads(panels.call("git_context", {}, meta)["content"][0]["text"])
                self.assertEqual(view["code"], code)
                self.assertEqual(agent["code"], code)
                self.assertEqual(view["warning"], agent["reason"])
                self.assertEqual(view["guidance"], agent["guidance"])
                self.assertIn(hint, agent["guidance"])
                self.assertFalse(view["actions"] or view["selected"] or view["repos"] or view["files"] or view["commits"])

    def test_launcher_compatible_with_running_workers_and_cached_tabs(self):
        listing = panels.dispatch('resources/list', {})['resources']
        for name in ('show_agents','show_git'):
            stable = f'ui://better-sidebar/{name}.html'
            cached = f'ui://better-sidebar/v2.1.0/{name}.html'
            meta = panels.descriptor(name)['_meta']
            self.assertEqual(meta['ui']['resourceUri'], stable)
            self.assertEqual(meta['openai/outputTemplate'], stable)
            self.assertIn(stable,[r['uri'] for r in listing])
            for address in (stable,cached):
                view = panels.dispatch('resources/read', {'uri':address})['contents'][0]
                self.assertEqual(view['uri'],address)
                self.assertIn('Better Sidebar · '+panels.VERSION+'</span>',view['text'])
                self.assertIn("version:'"+panels.VERSION+"'",view['text'])

    def test_resources(self):
        for name, (title, tab, _, _) in panels.VIEWS.items():
            tool = panels.descriptor(name)
            self.assertEqual(tool["_meta"]["openai/ui"]["entrypoints"], [{"type":"thread"}])
            self.assertEqual(tool["title"], title)
            html = panels.resource(name)["text"]
            self.assertIn(f'data-panel="{tab}"', html)
            self.assertIn(f'data-build="{panels.view_revision()}"',html)
            self.assertIn("ui/initialize", html)
            self.assertNotIn("ui/update-model-context", html)
            self.assertNotIn('src="app.js"', html)
            self.assertNotIn('href="style.css"', html)
            self.assertNotIn('127.0.0.1', html)

    def test_old_and_new_views(self):
        with patch.object(panels,'get_thread', side_effect=lambda *_: {'nodes':[{'status':'working'}]}):
            old=panels.call('show_agents',{})['_meta']['sidebar']
            new=panels.call('show_agents',{'kind':'sessions'})['_meta']['sidebar']
            self.assertEqual(old['value']['nodes'][0]['status'],'running')
            self.assertEqual(new['value']['nodes'][0]['status'],'working')
            view=panels.call('show_agents',{'kind':'view','agent':'UNTRUSTED'})['_meta']['sidebarView']
            self.assertIn(new['revision'],view['text'])
            self.assertNotIn('UNTRUSTED',view['text'])
            self.assertEqual(view,panels.resource('show_agents'))
            legacy='ui://better-sidebar/show_agents.html'
            self.assertEqual(panels.dispatch('resources/read',{'uri':legacy})['contents'][0]['uri'],legacy)

    def test_stdio(self):
        calls = [
            ("initialize", {"protocolVersion":"2025-11-25"}),
            ("tools/list", {}),
            ("tools/call", {"name":"show_agents", "arguments":{}}),
            ("tools/call", {"name":"show_git", "arguments":{}}),
            ("tools/call", {"name":"show_agents","arguments":{"kind":"diff"}}),
        ]
        data = ''.join(json.dumps(dict(id=i, jsonrpc="2.0", method=m, params=p))+'\n'
                       for i,(m,p) in enumerate(calls))
        raw = subprocess.check_output([sys.executable, "-B", str(Path(panels.__file__))],
                                       input=data.encode(), timeout=30)
        results = [json.loads(line)["result"] for line in raw.splitlines()]
        tools = {t["name"]: t for t in results[1]["tools"]}
        self.assertEqual(set(tools), {"show_agents", "show_git", "git_action", "set_agent_limit", "git_context",
                                      "delegation_plan", "set_delegation"})
        self.assertIn("delegation_plan", results[0]["instructions"])
        self.assertNotIn("_meta", tools["delegation_plan"])
        self.assertIn("git_context", results[0]["instructions"])
        self.assertTrue(tools["git_context"]["annotations"]["readOnlyHint"])
        self.assertNotIn("_meta", tools["git_context"])
        self.assertFalse(tools["git_context"]["inputSchema"]["properties"])
        for name in ("git_action", "set_agent_limit", "set_delegation"):
            self.assertFalse(tools[name]["annotations"]["readOnlyHint"])
            self.assertNotIn("openai/ui", tools[name]["_meta"])
            self.assertEqual(tools[name]["_meta"]["ui"]["visibility"], ["app"])
        self.assertIn("nodes", results[2]["_meta"]["sidebar"]["value"])
        self.assertIn("commits", results[3]["_meta"]["sidebar"]["value"])
        self.assertTrue(results[4]["isError"])


class BoundGit(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = home / "work"
        self.a, self.b = self.root / "first", self.root / "second"
        self.enterContext(patch("gitcontext.os.environ", dict(os.environ, CODEX_HOME=str(home))))
        self.enterContext(patch.object(panels, "WORKSPACE", self.root))
        self.db = sqlite3.connect(home / "state_5.sqlite")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE threads (id, cwd, rollout_path, thread_source, archived)")
        for repo in (self.a, self.b):
            repo.mkdir(parents=True)
            _git(repo, "init", "-q", "-b", "main")
            (repo / "note.txt").write_text("private-content-" + repo.name, encoding="utf-8")
        for thread, repo in (("one", self.a), ("two", self.b), ("three", self.b)):
            self.db.execute("INSERT INTO threads VALUES (?, ?, '', 'user', 0)", (thread, str(repo)))
        self.db.commit()

    @staticmethod
    def request(name, thread="two", **args):
        return panels.dispatch("tools/call", {"name": name, "arguments": args, "_meta": {"threadId": thread}})

    def view(self, thread="two", **args):
        return self.request("show_git", thread, kind="git", **args)["_meta"]["sidebar"]["value"]

    def action(self, thread="two", **args):
        return self.request("git_action", thread, **args)["_meta"]["sidebar"]["value"]

    def test_native_git_follows_host_not_cached_picker(self):
        data = self.view(id="first")
        self.assertEqual(data["binding"], "thread")
        self.assertEqual(data["selected"], "second")
        self.assertEqual(data["repos"], ["second"])
        self.assertNotIn("first", str(data))
        self.assertEqual(self.view("one")["selected"], "first")
        for thread in ("", None, "missing"):
            with patch.object(panels, "get_git", side_effect=AssertionError("unexpected fallback")):
                empty = self.view(thread, id="first")
                self.assertFalse(empty["actions"] or empty["selected"] or empty["repos"] or empty["files"])
                self.assertTrue(empty["warning"])

    def test_agent_summary_shares_binding_but_excludes_content_and_history(self):
        with patch("gitdata._history", side_effect=AssertionError), patch("gitdata._regular", side_effect=AssertionError):
            response = self.request("git_context")
            status = json.loads(response["content"][0]["text"])
        self.assertEqual(status["selected"], "second")
        self.assertEqual(status["untracked"], 1)
        self.assertEqual(status["guidance"], self.view()["guidance"])
        for text in ("first", "note.txt", "private-content", str(self.root), "scope"):
            self.assertNotIn(text, str(response))
        self.assertTrue(self.request("git_context", repo="first")["isError"])
        self.assertFalse(json.loads(self.request("git_context", None)["content"][0]["text"])["selected"])
        self.assertEqual(_status(self.b)[1]["note.txt"], "??")

    def test_diff_requires_current_chat_and_repository(self):
        scope = self.view()["scope"]
        def diff(thread, repo, stamp):
            return self.request("show_git", thread, kind="diff", id=repo, path="note.txt", scope=stamp)
        self.assertEqual(diff("two", "second", scope)["_meta"]["sidebar"]["value"], "+private-content-second")
        for thread, repo, stamp in (("two", "first", scope), ("one", "first", scope),
                                    ("three", "second", scope), ("two", "second", "")):
            self.assertTrue(diff(thread, repo, stamp)["isError"])

    def test_ticket_cannot_follow_a_changed_chat_or_repository(self):
        scope = self.view()["scope"]
        args = dict(action="stage", repo="second", path="note.txt")
        self.assertIn("error", self.action(**args))
        self.assertIn("error", self.action(scope=scope, **dict(args, repo="first")))
        ticket = self.action(scope=scope, **args)["ticket"]
        other = self.view("three")["scope"]
        self.assertIn("error", self.action("three", scope=other, ticket=ticket))
        self.db.execute("UPDATE threads SET cwd=? WHERE id='two'", (str(self.a),))
        self.db.commit()
        self.assertIn("error", self.action(scope=scope, ticket=ticket))
        self.assertIn("error", self.action(scope=self.view()["scope"], ticket=ticket))
        for repo in (self.a, self.b):
            self.assertEqual(_status(repo)[1]["note.txt"], "??")

    def test_confirmed_operation_only_stages_current_repository_once(self):
        scope = self.view()["scope"]
        preview = self.action(scope=scope, action="stage", repo="second", path="note.txt")
        self.assertIn("second", preview["description"])
        self.assertIn("message", self.action(scope=scope, ticket=preview["ticket"]))
        self.assertIn("error", self.action(scope=scope, ticket=preview["ticket"]))
        self.assertEqual(_status(self.a)[1]["note.txt"], "??")
        self.assertEqual(_status(self.b)[1]["note.txt"], "A ")
        agent = json.loads(self.request("git_context")["content"][0]["text"])
        self.assertEqual(agent["staged"], 1)
        self.assertEqual(agent["untracked"], 0)
