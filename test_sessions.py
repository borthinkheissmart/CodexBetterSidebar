"""Synthetic fixtures only. Tests never open a real user's session logs."""

import json
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from sessions import get_sessions, get_thread
from panels import dispatch


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home)))
        self.workspace = self.home / "project"
        self.workspace.mkdir()
        (self.home / "sessions").mkdir()
        self.db = sqlite3.connect(self.home / "state_5.sqlite")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE threads (id, cwd, rollout_path, created_at, updated_at, name,
                agent_nickname, agent_role, agent_path, thread_source, tokens_used, archived);
            CREATE TABLE thread_spawn_edges (parent_thread_id, child_thread_id);
        """)
        self.now = int(time.time())

    def log(self, key):
        return self.home / "sessions" / (key + ".jsonl")

    def add(self, key, parent="", cwd=None, source="", updated=None, archived=0, title="Example"):
        self.db.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
            key, str(cwd or self.workspace), str(self.log(key)), self.now - 45,
            updated or self.now, title, "Euler", None, "/root/" + key,
            source or ("subagent" if parent else "user"), 123, archived,
        ))
        if parent:
            self.db.execute("INSERT INTO thread_spawn_edges VALUES (?,?)", (parent, key))
        self.db.commit()

    def append(self, key, kind, tool="", end="\n"):
        entry = {
            "type": "response_item" if tool else "event_msg",
            "payload": {"type": kind, "name": tool, "arguments": "PRIVATE"},
        }
        with self.log(key).open("a", encoding="utf8") as f:
            f.write(json.dumps(entry) + end)

    def start(self, key, **payload):
        with self.log(key).open("a", encoding="utf8") as f:
            f.write(json.dumps(dict(type="event_msg", payload=dict(type="task_started", **payload)))+"\n")

    def tokens(self, **values):
        self.db.executemany("UPDATE threads SET tokens_used=? WHERE id=?",
                            [(value, key) for key, value in values.items()])
        self.db.commit()

    def test_turn_usage_never_counts_history_when_opened_mid_task(self):
        self.add("root")
        self.add("child", "root")
        self.add("nested", "child")
        self.tokens(root=800000, child=700000, nested=98000)
        self.start("root", turn_id="turn-1", started_at=self.now)
        first = get_thread("root")
        self.assertEqual(first["turnKey"], "turn-1")
        self.assertEqual(first["tokens"], 1598000)
        self.assertEqual(first["usage"], dict(main=0, agents=0, total=0, partial=True))
        self.tokens(root=800080, child=700020, nested=98010)
        expected = dict(main=80, agents=30, total=110, partial=True)
        self.assertEqual(get_thread("root")["usage"], expected)
        self.assertEqual(get_thread("root")["usage"], expected)
        self.assertEqual(first["usage"]["total"], 0)

    def test_turn_usage_rebases_reused_children_keeps_completion_and_late_counts(self):
        self.add("root")
        self.add("old", "root")
        self.start("root", turn_id="earlier")
        self.append("root", "task_complete")
        self.assertIsNone(get_thread("root")["usage"])
        self.start("root", turn_id="new")
        self.tokens(root=133, old=130)
        self.assertEqual(get_thread("root")["usage"], dict(main=10, agents=7, total=17, partial=False))
        self.append("root", "task_complete")
        self.tokens(root=140)
        self.assertEqual(get_thread("root")["usage"]["total"], 24)
        self.tokens(old=132)
        self.assertEqual(get_thread("root")["usage"]["total"], 26)
        self.start("root", turn_id="later")
        self.tokens(root=142, old=134)
        self.assertEqual(get_thread("root")["usage"], dict(main=2, agents=2, total=4, partial=False))

    def test_turn_usage_conservative_for_late_index_entries_and_counter_regressions(self):
        self.add("root")
        self.assertIsNone(get_thread("root")["usage"])
        self.start("root", started_at=self.now)
        self.add("new", "root")
        self.tokens(new=0)
        self.assertFalse(get_thread("root")["usage"]["partial"])
        self.tokens(root=150, new=20)
        self.assertEqual(get_thread("root")["usage"]["total"], 47)
        self.tokens(root=120, new=None)
        self.assertEqual(get_thread("root")["usage"], dict(main=27, agents=20, total=47, partial=True))
        self.tokens(root=160, new=25)
        self.add("late", "root")
        self.tokens(late=500000)
        self.assertEqual(get_thread("root")["usage"]["total"], 62)
        self.tokens(late=500001)
        self.assertEqual(get_thread("root")["usage"]["total"], 63)

    def test_turn_usage_isolation_and_unobserved_boundary(self):
        self.add("root")
        self.add("other")
        self.start("root", turn_id="a")
        self.start("other", turn_id="a")
        get_thread("root")
        get_thread("other")
        self.tokens(root=200, other=124)
        self.assertEqual(get_thread("other")["usage"]["total"], 1)
        self.assertEqual(get_thread("root")["usage"]["total"], 77)
        self.append("root", "task_complete")
        self.start("root", turn_id="b")
        self.tokens(root=999)
        self.assertEqual(get_thread("root")["usage"], dict(main=0, agents=0, total=0, partial=True))
        self.append("root", "task_complete")
        get_thread("root")
        self.start("root", turn_id="skipped")
        self.append("root", "task_complete")
        self.start("root", turn_id="last")
        self.tokens(root=2000)
        self.assertEqual(get_thread("root")["usage"], dict(main=0, agents=0, total=0, partial=True))

    def test_turn_key_uses_only_current_root_task_metadata(self):
        self.add("root")
        self.add("child", "root")
        self.start("child", turn_id="child-turn")
        self.start("root", thread_id="other", turn_id="other-turn")
        self.assertEqual(get_thread("root")["turnKey"], "")
        self.start("root", started_at=self.now)
        self.assertEqual(get_thread("root")["turnKey"], str(self.now))
        self.start("root", turn_id="new-task", started_at=self.now)
        self.append("root", "task_complete")
        self.assertEqual(get_thread("root")["turnKey"], "new-task")
        self.start("root")
        self.assertEqual(get_thread("root")["turnKey"], "")

    def test_turn_usage_keeps_baseline_across_temporary_log_outage(self):
        self.add("root")
        get_thread("root")
        self.start("root", turn_id="running")
        self.tokens(root=130)
        self.assertEqual(get_thread("root")["usage"]["main"], 7)
        with patch("sessions.session_log", side_effect=FileNotFoundError):
            self.tokens(root=150)
            self.assertIsNone(get_thread("root")["usage"])
        self.tokens(root=160)
        self.assertEqual(get_thread("root")["usage"], dict(main=37, agents=0, total=37, partial=True))

    def test_tree_and_switch(self):
        self.add("parent", updated=self.now - 40)
        self.add("agent", "parent", cwd=self.workspace / "src")
        self.add("nested", "agent")
        self.add("other", updated=self.now - 5)
        self.add("outside", "parent", cwd=self.home / "project2")
        self.add("hidden", source="guardian_review")
        self.add("archived", archived=1)
        self.add("orphan", "outside")
        self.append("parent", "function_call", "wait_agent")
        self.append("agent", "task_complete")
        self.append("nested", "turn_aborted")
        result = get_sessions(self.workspace)
        self.assertEqual([x["id"] for x in result["sessions"]], ["parent", "other"])
        self.assertEqual([(n["parent"], n["status"]) for n in result["nodes"]],
                         [("", "waiting"), ("parent", "done"), ("agent", "stopped")])
        self.assertEqual(result["tokens"], 369)
        self.assertNotIn("PRIVATE", str(result))
        self.assertEqual(get_sessions(self.workspace, "other")["selected"], "other")
        self.assertNotIn("outside", str(get_sessions(self.workspace, "outside")))

    def test_incremental_tail_and_partial_line(self):
        self.add("root")
        self.append("root", "task_started")
        self.append("root", "task_complete", end="")
        status = lambda: get_sessions(self.workspace)["nodes"][0]["status"]
        self.assertEqual(status(), "running")
        with self.log("root").open("a") as f:
            f.write("\nbad line\n")
        self.assertEqual(status(), "done")
        self.log("root").write_bytes(b"")
        self.assertEqual(status(), "pending")

    def test_stale_and_private_labels(self):
        self.add("root", updated=self.now - 3600, title="password PRIVATE")
        self.append("root", "task_started")
        result = get_sessions(self.workspace)
        self.assertEqual(result["nodes"][0]["status"], "stale")
        self.assertNotIn("PRIVATE", str(result))

    def test_attachment_does_not_hide_start_of_turn(self):
        self.add("root")
        self.append("root", "task_started")
        with self.log("root").open("a") as stream:
            stream.write(json.dumps({"type":"response_item", "payload":{
                "type":"message","role":"user","content":"x" * 3000000}})+"\n")
        self.assertEqual(get_thread("root")["nodes"][0]["status"], "running")

    def test_resumed_session_and_state_transitions(self):
        self.add("root")
        path = self.log("rollout-root_00000000-0000-4000-8000-000000000001")
        self.db.execute("UPDATE threads SET rollout_path=?", (str(path),))
        self.db.commit()
        def state():
            return get_thread("root")["nodes"][0]["status"]
        self.assertEqual(state(), "pending")
        def write(kind, **payload):
            with path.open("a") as stream:
                stream.write(json.dumps({"type":kind, "payload":payload})+"\n")
        write("session_meta", id="other")
        self.assertEqual(state(), "unavailable")
        path.write_text("")
        write("session_meta", id="root")
        for tool, status in (("wait_agent","waiting"), ("request_user_input_async","input"),
                            ("apply_patch","editing"), ("send_message","collab"), ("exec","tool")):
            write("response_item", type="function_call", name=tool, call_id=tool)
            self.assertEqual(state(), status)
        for tool in ("exec","apply_patch","send_message","request_user_input_async"):
            write("response_item", type="function_call_output", call_id=tool, output="a"*40000)
        self.assertEqual(state(), "waiting")
        write("response_item", type="function_call_output", call_id="wait_agent")
        self.assertEqual(state(), "working")
        write("event_msg", type="error")
        self.assertEqual(state(), "error")

    def test_node_brief_is_scoped_and_tracks_the_current_turn(self):
        self.add("parent")
        self.add("child", "parent")
        def log(source, **p):
            with self.log("child").open("a") as f:
                f.write(json.dumps({"type":source,"payload":p})+"\n")
        def brief():
            values = get_thread("parent")["nodes"]
            self.assertEqual(values[0]["brief"], "")
            return values[1]["brief"]
        log("session_meta", id="child", subagent_history_start_ordinal=2)
        log("response_item",type="message",role="assistant",content="PRIVATE inherited")
        log("response_item",type="reasoning",content="PRIVATE")
        log("response_item",type="message",role="assistant",thread_id="other",content="PRIVATE")
        log("response_item",type="message",role="assistant",content="token=PRIVATE")
        self.assertEqual(brief(), "")
        log("response_item",type="message",role="assistant",phase="commentary",
            content="列表点击已接好。我正在补分页和悬停样式，并检查关闭效果。")
        self.assertEqual(brief(), "正在补分页和悬停样式")
        log("event_msg", type="task_complete", last_agent_message="已完成悬停高亮。还未安装。")
        self.assertEqual(brief(), "已完成悬停高亮")
        log("event_msg", type="task_started")
        self.assertEqual(brief(), "")

    def test_encrypted_assignment_keeps_useful_work_separate_from_status(self):
        self.add("root")
        self.add("animation", "root")
        def log(source, **p):
            with self.log("animation").open("a", encoding="utf8") as f:
                f.write(json.dumps({"type":source, "payload":p})+"\n")
        def card():
            node = get_thread("root")["nodes"][1]
            self.assertNotIn("PRIVATE", str(node))
            return node
        log("session_meta", id="animation", subagent_history_start_ordinal=2)
        log("event_msg", type="item_completed", item=dict(type="FileChange",changes={"PRIVATE.py":{}}))
        log("event_msg", type="task_started")
        log("response_item", type="agent_message", recipient="/root/animation",
            content=[dict(type="input_text",text="Message Type: NEW_TASK\nPayload:\n"),
                     dict(type="encrypted_content",encrypted_content="PRIVATE")])
        log("event_msg", type="item_completed", thread_id="other",
            item=dict(type="AgentMessage", content="PRIVATE from another thread"))
        log("event_msg", type="item_completed", item=dict(type="Reasoning", summary_text="PRIVATE"))
        self.assertEqual(card()["brief"], "")
        log("event_msg", type="item_completed", item=dict(type="CommandExecution",
            command=["pwsh","-Command","Get-ChildItem -Path PRIVATE"],exit_code=0))
        self.assertEqual(card()["brief"], "已查看项目目录")
        log("event_msg", type="item_completed", item=dict(type="FileChange",status="completed",
            changes={r"D:\PRIVATE\motion.js":dict(type="add",content="PRIVATE"*6000)}))
        log("event_msg", type="item_completed", item=dict(type="CommandExecution",
            command=["cat","PRIVATE"],exit_code=0,aggregated_output="PRIVATE"))
        log("response_item", type="function_call_output", output="PRIVATE")
        node = card()
        self.assertEqual((node["status"],node["activity"]), ("working","处理工具结果"))
        self.assertEqual(node["work"], "已新增 motion.js")
        self.assertEqual(node["brief"], node["work"])
        self.assertEqual(get_sessions(self.workspace)["nodes"][1]["brief"],node["brief"])
        log("event_msg", type="item_completed", item=dict(type="AgentMessage",phase="commentary",
            content=[dict(type="Text",text="我正在调整移动动画。")]))
        log("response_item", type="message", role="assistant", content="处理工具结果")
        log("response_item", type="function_call_output", output="PRIVATE")
        self.assertEqual(card()["brief"],"正在调整移动动画")
        log("event_msg", type="task_complete",
            last_agent_message="已完成 [motion.js](D:/PRIVATE/motion.js)，包含移动和转向动画。")
        self.assertEqual(card()["brief"],"包含移动和转向动画")
        log("event_msg", type="task_started")
        self.assertEqual((card()["brief"],card()["work"]), ("",""))

    def test_work_ignores_failed_events_and_private_paths(self):
        self.add("root")
        self.add("child","root")
        def item(**data):
            with self.log("child").open("a",encoding="utf8") as f:
                f.write(json.dumps(dict(type="event_msg",payload=dict(type="item_completed",item=data)))+"\n")
            return get_thread("root")["nodes"][1]["brief"]
        self.log("child").write_text(json.dumps(dict(type="session_meta",
            payload=dict(id="child",subagent_history_start_ordinal=1)))+"\n",encoding="utf8")
        self.assertEqual(item(type="CommandExecution",command=["pytest"],exit_code=1),"")
        self.assertEqual(item(type="FileChange",status="failed",changes={"PRIVATE.txt":{}}),"")
        self.assertEqual(item(type="AgentMessage",phase="analysis",content="PRIVATE"),"")
        self.assertEqual(item(type="CommandExecution",command=["node","--test","PRIVATE"],exit_code=0),
                         "已运行测试")
        for path in (".env", "D:/PRIVATE/secret.pem", "keys/token.json", "auth/PRIVATE.txt"):
            self.assertEqual(item(type="FileChange",changes={path:dict(type="update")}),"已修改 1 个文件")
        self.assertEqual(item(type="FileChange",changes={"PRIVATE.txt":{},"PRIVATE.env":{}}),"已修改 2 个文件")

    def test_unavailable(self):
        self.assertFalse(get_sessions(self.workspace)["nodes"])
        with patch.dict(os.environ, CODEX_HOME=str(self.workspace)):
            self.assertIn("warning", get_sessions(self.workspace))
            self.assertFalse((self.workspace / "state_5.sqlite").exists())

    def test_simultaneous_panels(self):
        from concurrent.futures import ThreadPoolExecutor
        self.add("A", updated=self.now - 100)
        self.add("B", cwd=self.home / "another")
        self.add("a", "A")
        self.add("aa", "a")
        self.add("b", "B")
        def check(key):
            other = "B" if key=="A" else "A"
            data = dispatch("tools/call", {"name":"show_agents",
                "_meta":{"threadId":key}, "arguments":{"id":other,"agent":other.lower()}})
            value = data["_meta"]["sidebar"]["value"]
            self.assertNotIn("sessions", value)
            self.assertNotIn("detail", value)
            self.assertEqual(value["selected"], key)
            self.assertEqual({n["id"] for n in value["nodes"]},
                             {"A","a","aa"} if key=="A" else {"B","b"})
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(check, ["A","B"]*10))
        for key in ("", None, "missing"):
            self.assertFalse(get_thread(key)["nodes"])
        self.assertFalse(get_thread("B",workspace=self.workspace)["nodes"])

    def test_activity_scope_and_live_updates(self):
        self.add("parent")
        self.add("child", "parent")
        def log(typ, **p):
            with self.log("child").open("a", encoding="utf8") as f:
                f.write(json.dumps({"type":typ,"payload":p})+"\n")
        log("session_meta",id="child",subagent_history_start_ordinal=2)
        log("response_item",type="message",role="user",content="PRIVATE inherited")
        log("response_item",type="agent_message",recipient="/root/child",
            content=[{"type":"input_text","text":"Message Type: NEW_TASK\nPayload:\nBuild tests"},
                     {"type":"encrypted_content","encrypted_content":"PRIVATE"}])
        log("response_item",type="message",role="developer",content="PRIVATE")
        log("response_item",type="reasoning",content="PRIVATE")
        log("event_msg",type="item_completed",thread_id="another",
            item={"type":"FileChange","changes":{"PRIVATE":{}}})
        log("event_msg",type="item_completed",thread_id="child",
            item={"type":"CommandExecution","command":["python","-V"],"exit_code":0})
        value=get_thread("parent","child")["detail"]
        self.assertNotIn("PRIVATE", str(value))
        self.assertEqual(value["prompt"], "Build tests")
        self.assertEqual(value["events"][0]["text"], "python -V")
        log("response_item",type="message",role="assistant",phase="final_answer",
            content="Result token=PRIVATE")
        data=get_thread("parent","child")["detail"]
        self.assertEqual(data["events"][-1]["text"], "Result [已隐藏]")
        self.assertNotIn("detail", get_thread("parent","other"))

    def test_chat_delivery_and_private_boundaries(self):
        self.add("parent")
        self.add("child", "parent")
        self.add("other")
        def write(key, source, **payload):
            with self.log(key).open("a", encoding="utf8") as f:
                f.write(json.dumps(dict(type=source, payload=payload,
                    timestamp="2026-12-22T10:00:00Z"))+"\n")
        def send(key, target, cid, message, method="send_message"):
            write(key, "response_item", type="function_call", name=method,
                  namespace="collaboration", call_id=cid,
                  arguments=json.dumps(dict(message=message, extra="PRIVATE")))
            write(key, "event_msg", type="item_completed", thread_id=key,
                  item=dict(type="SubAgentActivity", id=cid, agent_thread_id=target,
                            kind="started" if method=="spawn_agent" else "interacted"))
        write("parent", "session_meta", id="parent")
        send("parent", "other", "x", "PRIVATE", "spawn_agent")
        send("parent", "child", "y", "Build the tests", "spawn_agent")
        write("child", "session_meta", id="child", subagent_history_start_ordinal=2)
        write("child", "response_item", type="message", role="user", content="PRIVATE")
        write("child", "response_item", type="agent_message", author="/root/parent",
              recipient="/root/child", content="Message Type: NEW_TASK\nPayload:\n")
        send("child", "other", "z", "PRIVATE")
        send("child", "parent", "a", "Almost done")
        send("child", "parent", "b", "gAAAAA"+"a"*200)
        write("child", "event_msg", type="item_completed", item=dict(type="AgentMessage",
              content=[dict(type="Text",text="Done")],phase="final_answer"))
        write("child", "response_item", type="message", role="assistant", content="Done")
        write("child", "event_msg", type="task_complete", last_agent_message="Done")
        chat = get_thread("parent", "child")["detail"]["chat"]
        self.assertEqual([m["text"] for m in chat if not m["unavailable"]],
                         ["Build the tests", "Almost done", "Done"])
        self.assertEqual(len(chat),4)
        self.assertIn("主代理",chat[0]["label"])
        self.assertIn("→ 主代理",chat[1]["label"])
        self.assertNotIn("PRIVATE", str(chat))
        self.assertNotIn("gAAAAA", str(chat))

    def test_encrypted_receipts_do_not_displace_last_reply(self):
        self.add("parent")
        self.add("child", "parent")
        with self.log("child").open("w", encoding="utf8") as f:
            def log(source, **p):
                f.write(json.dumps(dict(type=source,payload=p))+"\n")
            log("session_meta", id="child", subagent_history_start_ordinal=1)
            log("response_item", type="message", role="assistant", content="Readable")
            for _ in range(80):
                log("response_item", type="agent_message", recipient="/root/child",
                    content=[dict(type="input_text",text="Message Type: MESSAGE\nPayload:\n"),
                             dict(type="encrypted_content",encrypted_content="PRIVATE")])
        data = get_thread("parent","child")["detail"]
        self.assertEqual(data["earlier"], 0)
        self.assertEqual(data["chat"][0]["text"], "Readable")
        self.assertEqual(len(data["chat"]), 81)
        self.assertTrue(all(m["unavailable"] and not m["text"] for m in data["chat"][1:]))
        self.assertNotIn("正文未公开", str(data))
        self.assertNotIn("PRIVATE", str(data))
        self.assertEqual(len(data["events"]), 1)

    def test_chat_pages_survive_command_flood(self):
        self.add("parent")
        self.add("child", "parent")
        with self.log("child").open("w", encoding="utf8") as f:
            def log(source, **p):
                f.write(json.dumps(dict(type=source,payload=p))+"\n")
            log("session_meta", id="child", subagent_history_start_ordinal=1)
            for n in range(65):
                log("response_item", type="message", role="assistant", content=str(n))
            for _ in range(180):
                log("event_msg", type="item_completed", item=dict(type="CommandExecution",
                    command=["echo", "COMMAND"]))
        page = get_thread("parent","child")["detail"]
        self.assertEqual(page["earlier"],5)
        self.assertNotIn("COMMAND",str(page["chat"]))
        older = dispatch("tools/call", {"name":"show_agents", "_meta":{"threadId":"parent"},
                "arguments":{"kind":"sessions","agent":"child","before":5}})
        previous = older["_meta"]["sidebar"]["value"]["detail"]
        self.assertEqual(previous["earlier"],0)
        self.assertEqual([e["text"] for e in previous["chat"]+page["chat"]],
                         [str(i) for i in range(65)])


if __name__ == "__main__":
    unittest.main()
