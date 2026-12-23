"""Read local Codex thread metadata and a limited set of lifecycle events."""

import json
import os
import re
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from threading import Lock

from activity import brief, session_log, visible_text
from files import _safe_name


_LOCK = Lock()
_MAX_READ = 2 * 1024 * 1024
_LOOKBACK = 32 * 1024 * 1024
_TOOLS = {
    "spawn_agent": "分派任务", "send_message": "同步任务", "followup_task": "追加任务",
    "wait_agent": "等待子代理", "request_user_input_async": "等待输入",
    "exec": "调用工具", "apply_patch": "编辑文件", "exec_command": "运行命令",
    "js": "调用工具", "list_agents": "检查分工",
}
_EVENTS = {
    "task_started": ("running", "开始执行"),
    "task_complete": ("done", "本轮完成"),
    "turn_aborted": ("stopped", "已中止"),
    "error": ("error", "执行出错"),
}
_ACTIVE = {"running", "waiting", "input", "tool", "editing", "working", "collab"}
_TOOL_STATE = {"wait_agent": "waiting", "request_user_input_async": "input",
               "request_user_input": "input", "apply_patch": "editing",
               "spawn_agent": "collab", "send_message": "collab", "followup_task": "collab"}


def _label(value, fallback):
    label = " ".join((value or "").split())
    if not label or re.search(
        r"(?i)password|token\s*[:=]|api[_ -]?key|secret|密码|密钥|Bearer\s|sk-|[a-z0-9_-]{30,}",
        label,
    ):
        return fallback
    return label[:60]


def _file_work(changes):
    """Show the result of a confirmed edit, never the path or the patch."""
    if not isinstance(changes, dict) or not changes:
        return ""
    if len(changes) > 1:
        return f"已修改 {len(changes)} 个文件"
    path, change = next(iter(changes.items()))
    if not isinstance(path, str) or not isinstance(change, dict):
        return ""
    action = {"add":"新增", "delete":"删除", "update":"修改"}.get(str(change.get("type")), "修改")
    relative = re.sub(r"^(?:[A-Za-z]:)?/+", "", path.replace("\\", "/"))
    name = relative.rsplit("/", 1)[-1]
    if (not re.fullmatch(r"[\w][\w .+-]{0,55}", name) or
            not _safe_name(relative) or not _label(name, "")):
        name = "1 个文件"
    return f"已{action} {name}"


def _command_work(item):
    """Only map recognized operations to fixed labels. Don't copy user input."""
    if item.get("exit_code") != 0:
        return ""
    operations = item.get("parsed_cmd")
    for parsed in operations if isinstance(operations, list) else []:
        if isinstance(parsed, dict):
            label = {"list_files":"已查看项目目录", "read":"已查阅文件",
                     "search":"已搜索项目文件"}.get(str(parsed.get("type")))
            if label:
                return label
    cmd = item.get("command")
    if not isinstance(cmd, list) or not cmd or not all(isinstance(x,str) for x in cmd):
        return ""
    # A shell wrapper may be recorded as [pwsh, -Command, script] or [sh, -lc, script].
    if len(cmd) >= 3 and cmd[-2].lower() in ("-command", "-c", "-lc"):
        text = cmd[-1][:256]
    else:
        text = " ".join(cmd[:4])[:256]
    text = text.lstrip(" (\t").lower()
    for pattern, label in (
        (r"get-childitem|ls|dir", "已查看项目目录"),
        (r"get-content|cat|head|tail", "已查阅文件"),
        (r"rg|grep|select-string", "已搜索项目文件"),
        (r"git diff", "已核对代码改动"),
        (r"node --check|python3? -m py_compile", "已检查语法"),
        (r"(?:npm|pnpm|yarn|cargo|go) test|pytest|python3? -m (?:pytest|unittest)|node --test", "已运行测试"),
        (r"(?:npm run|pnpm|yarn|cargo|go) build", "已运行构建"),
    ):
        if re.match(r"(?:" + pattern + r")(?:\s|$)", text):
            return label
    return ""


def _path(value):
    p = Path(value.removeprefix("\\\\?\\"))
    if not p.is_absolute():
        raise ValueError("Not an absolute path")
    return p.resolve()


def _threads(home, workspace):
    db_path = home / "state_5.sqlite"
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=0.3)) as db:
        db.row_factory = sqlite3.Row
        # Never query the conversation preview, system prompt, or first user message.
        db.execute("BEGIN")
        rows = {}
        for row in db.execute("""
            SELECT id, cwd, rollout_path, created_at, updated_at, name, agent_nickname,
                   agent_role, agent_path, thread_source, tokens_used
              FROM threads WHERE archived = 0 AND thread_source IN ('user', 'subagent')
        """):
            try:
                if row["cwd"] and _path(row["cwd"]).is_relative_to(workspace):
                    rows[row["id"]] = row
            except (OSError, ValueError, RuntimeError):
                continue
        children = defaultdict(list)
        for parent, child in db.execute("SELECT parent_thread_id, child_thread_id FROM thread_spawn_edges"):
            if child in rows and parent in rows and rows[child]["thread_source"] == "subagent":
                children[parent].append(child)
    return rows, children


class _Tail:
    def __init__(self):
        self.offset = self.size = 0
        self.version = None
        self.status, self.activity = "pending", "等待活动记录"
        self.started = 0
        self.turn = self.previous_turn = None
        self.turn_key = ""
        self.completed = 0
        self.model = ""
        self.summary = ""
        self.file_work = ""
        self.command_work = ""
        self.owned = False
        self.verified = False
        self.pending = {}

    def consume(self, record, key, child_path):
        if not isinstance(record, dict):
            return
        payload = record.get("payload")
        if not isinstance(payload, dict):
            return
        kind = payload.get("type")
        if payload.get("thread_id", key) != key:
            return
        if child_path and self.verified and not self.owned:
            if kind == "agent_message" and payload.get("recipient") == child_path:
                self.owned = True
            elif payload.get("thread_id") != key:
                return
        summarize = bool(child_path and self.verified and
                         (self.owned or payload.get("thread_id") == key))
        if record.get("type") in ("turn_context", "token_usage_record"):
            if isinstance(payload.get("model"),str):
                self.model = _label(payload["model"],"")
            return
        if not isinstance(kind, str):
            return
        if record.get("type") == "event_msg" and kind in _EVENTS:
            self.status, self.activity = _EVENTS[kind]
            self.pending.clear()
            start = payload.get("started_at")
            if type(start) in (int, float) and start > 0:
                self.started = int(start)
            elif kind == "task_started":
                self.started = 0
            if kind == "task_started":
                self.summary = self.file_work = self.command_work = ""
                turn_id = payload.get("turn_id")
                if isinstance(turn_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", turn_id):
                    self.turn_key = marker = turn_id
                else:
                    # Separate legacy events even with second-resolution clocks.
                    # Never expose the file offset as a task identifier.
                    self.turn_key = str(start) if self.started else ""
                    marker = (self.started, self.offset)
                if marker != self.turn:
                    self.previous_turn, self.turn = self.turn, marker
            elif summarize and kind == "task_complete":
                self.summary = brief(payload.get("last_agent_message"), final=True) or self.summary
            end = payload.get("completed_at")
            self.completed = int(end) if isinstance(end,(float,int)) else 0
        elif record.get("type") == "event_msg" and kind == "item_completed" and summarize:
            item = payload.get("item")
            if not isinstance(item, dict):
                return
            if item.get("type") == "AgentMessage" and item.get("phase") in (None, "commentary", "final_answer"):
                self.summary = brief(visible_text(item.get("content")),
                                     item.get("phase") == "final_answer") or self.summary
            elif item.get("status") in (None, "completed", "success", "succeeded"):
                if item.get("type") == "FileChange":
                    self.file_work = _file_work(item.get("changes")) or self.file_work
                elif item.get("type") == "CommandExecution":
                    self.command_work = _command_work(item) or self.command_work
        elif record.get("type") == "response_item":
            if kind == "agent_message" and summarize and payload.get("recipient") == child_path:
                body = visible_text(payload.get("content"))
                if body.startswith(("Message Type: NEW_TASK", "Message Type: FOLLOWUP_TASK")):
                    self.summary = brief(body.partition("Payload:")[2]) or self.summary
            elif kind == "message" and payload.get("role") == "assistant" and payload.get("phase") in (None, "commentary", "final_answer"):
                if summarize:
                    self.summary = brief(visible_text(payload.get("content")),
                                         payload.get("phase") == "final_answer") or self.summary
                if not self.pending and self.status not in ("done", "stopped", "error"):
                    self.status, self.activity = "running", "更新进度"
            if kind in ("function_call", "custom_tool_call"):
                tool = str(payload.get("name"))
                self.pending[str(payload.get("call_id"))] = tool
            elif kind in ("function_call_output", "custom_tool_call_output"):
                self.pending.pop(str(payload.get("call_id")), None)
                self.status, self.activity = "working", "处理工具结果"
            if self.pending:
                tool = next(reversed(self.pending.values()))
                self.status = _TOOL_STATE.get(tool, "tool")
                self.activity = _TOOLS.get(tool, "调用工具")

    def update(self, path, key, child_path):
        stat = path.stat()
        size = stat.st_size
        version = (stat.st_ino, stat.st_mtime_ns, size)
        if self.version == version:
            return
        if self.version and (size <= self.size or self.version[0] != stat.st_ino):
            self.__init__()
        # Only child-owned visible messages and completed operation metadata
        # contribute to a brief. No tool arguments, reasoning, output or diffs.
        with path.open("rb") as stream:
            if child_path and not self.offset:
                first = stream.readline(_MAX_READ)
                if not first.endswith(b"\n"):
                    return
                header = json.loads(first)
                if header.get("type") == "session_meta":
                    meta = header["payload"]
                    if meta.get("id") != key:
                        raise ValueError("Session ID mismatch")
                    self.verified = True
                    ordinal = meta.get("subagent_history_start_ordinal")
                    if isinstance(ordinal, int) and ordinal > 0:
                        for _ in range(1, ordinal):
                            if not stream.readline().endswith(b"\n"):
                                return
                        self.owned = True
                        self.offset = stream.tell()
            # A screenshot can occupy several MiB after task_started. Read
            # bounded lines so that attachments don't displace lifecycle events.
            start = max(self.offset, size - _LOOKBACK)
            stream.seek(start)
            skip = start > self.offset
            while stream.tell() < size:
                line = stream.readline(min(_MAX_READ, size-stream.tell()))
                if not line:
                    break
                if not line.endswith(b"\n"):
                    skip = True
                    continue
                self.offset = stream.tell()
                if skip:
                    skip = False
                    continue
                if not any(k in line[:140] for k in (b'"event_msg"', b'"response_item"', b'"turn_context"', b'"token_usage_record"')):
                    continue
                # Patches and tool results can be large even for a short label.
                if len(line) > 32768 and not any(k in line[:512] for k in
                        (b'"function_call_output"', b'"custom_tool_call_output"', b'"task_complete"',
                         b'"FileChange"', b'"AgentMessage"', b'"CommandExecution"')):
                    continue
                try:
                    self.consume(json.loads(line), key, child_path)
                except (ValueError, RecursionError, OverflowError):
                    continue
        self.version, self.size = version, size


@lru_cache(maxsize=128)
def _tail(path, key, child_path):
    return _Tail()


class _TurnUsage:
    """Keep only a high-water counter per thread and the current turn's deltas."""
    def __init__(self):
        self.turn = self.usage = None
        self.finished = False
        self.high = {}

    def sample(self, root, rows, seen, tail):
        if tail is None and self.turn is not None:
            # A temporary log outage isn't an idle boundary or a fresh baseline.
            if self.usage:
                self.usage["partial"] = True
            return None
        counters = {key: rows[key]["tokens_used"] for key in seen
                    if type(rows[key]["tokens_used"]) is int and rows[key]["tokens_used"] >= 0}
        turn = tail.turn if tail else None
        active = tail is not None and tail.status in _ACTIVE
        if turn != self.turn:
            # Only bridge from a sampled idle state into the very next turn.
            # A gap or a switch between two busy turns has no reliable baseline.
            continuous = (turn is not None and self.finished and self.turn == tail.previous_turn
                          and root in self.high)
            self.usage = None
            if turn is not None and (active or continuous):
                self.usage = dict(main=0, agents=0, total=0, partial=not continuous)
            self.high = {k: v for k, v in self.high.items() if k in seen} if continuous else {}
        self.turn, self.finished = turn, not active
        if self.usage is None:
            self.high = counters
            return None
        if len(counters) != len(seen) or self.high.keys() - seen:
            self.usage["partial"] = True
        for key, value in counters.items():
            previous = self.high.get(key)
            if previous is None:
                # A newly indexed child can be a reused or forked thread.
                # Its first nonzero reading is not necessarily this turn's usage.
                if value:
                    self.usage["partial"] = True
                self.high[key] = value
            elif value < previous:
                # Ignore stale index snapshots; a later catch-up must not count twice.
                self.usage["partial"] = True
            else:
                self.usage["main" if key == root else "agents"] += value - previous
                self.high[key] = value
        self.usage["total"] = self.usage["main"] + self.usage["agents"]
        return dict(self.usage)


@lru_cache(maxsize=64)
def _meter(home, thread_id, workspace):
    return _TurnUsage()


def _node(row, parent, home):
    tail = None
    model, completed = "", 0
    path = row["agent_path"] or ""
    task = _label(path.rsplit("/", 1)[-1], "子任务") if parent else _label(row["name"], "会话 " + row["id"][-6:])
    status, activity, started = "unavailable", "未能读取活动记录", row["created_at"]
    summary = work = ""
    try:
        log = session_log(home, row)
        params = (log, row["id"], path if parent else "")
        tail = _tail(*params)
        tail.update(*params)
        status, activity = tail.status, tail.activity
        summary, model, completed = tail.summary, tail.model, tail.completed
        work = tail.file_work or tail.command_work
        started = max(started, tail.started)
    except FileNotFoundError:
        status, activity = "pending", "等待日志同步"
    except (ValueError, RuntimeError, OSError, TypeError, AttributeError, KeyError):
        pass
    if status in _ACTIVE and time.time() - row["updated_at"] > 1800:
        status, activity = "stale", "长时间无更新 · " + activity
    node = {
        "id": row["id"], "parent": parent,
        "name": _label(row["agent_nickname"], "子代理") if parent else "主代理",
        "role": _label(row["agent_role"], "subagent") if parent else "root",
        "path": _label(path, "/root" if not parent else ""), "task": task, "status": status,
        "updated": row["updated_at"], "started": started, "model":model, "completed":completed,
        "activity": activity, "brief": summary or work, "work": work, "tokens": row["tokens_used"] or 0,
    }
    return node, tail if status not in ("pending", "unavailable") else None


def get_thread(thread_id, agent_id="", *, workspace=None, before=None):
    """Resolve a single host-bound tree. Never infer a conversation by recency."""
    empty = {"selected": "", "nodes": [], "tokens": 0}
    if not isinstance(thread_id, str) or not thread_id:
        return dict(empty, warning="尚未收到当前对话标识，请在本地对话中重新打开子代理。")
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
        uri = (home / "state_5.sqlite").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=.5)) as db:
            db.row_factory = sqlite3.Row
            records = db.execute("""
                WITH RECURSIVE members(id, parent) AS (
                    SELECT id, '' FROM threads
                     WHERE id=? AND archived=0 AND thread_source IN ('user','subagent')
                    UNION
                    SELECT t.id, m.id FROM members m
                      JOIN thread_spawn_edges e ON e.parent_thread_id=m.id
                      JOIN threads t ON t.id=e.child_thread_id
                     WHERE t.archived=0 AND t.thread_source='subagent'
                )
                SELECT t.id, m.parent, t.cwd, t.rollout_path, t.created_at, t.updated_at,
                       t.name, t.agent_nickname, t.agent_role, t.agent_path, t.tokens_used, t.thread_source
                  FROM members m JOIN threads t ON t.id=m.id
                 ORDER BY t.created_at, t.id
            """, (thread_id,)).fetchall()
        rows, children = {}, defaultdict(list)
        for row in records:
            if workspace is not None and not _path(row["cwd"]).is_relative_to(workspace):
                continue
            rows[row["id"]] = row
            children[row["parent"]].append(row["id"])
        if thread_id not in rows:
            return dict(empty, warning="当前对话尚未写入本地索引，正在等待同步。")
        stack, seen, nodes = [(thread_id, "")], set(), []
        with _LOCK:
            while stack:
                key, parent = stack.pop()
                if key in seen:
                    continue
                seen.add(key)
                node, tail = _node(rows[key], parent, home)
                if key == thread_id:
                    main_tail = tail
                nodes.append(node)
                stack.extend((child, key) for child in reversed(children[key]))
            usage = _meter(home, thread_id, workspace).sample(thread_id, rows, seen, main_tail)
            turn_key = main_tail.turn_key if main_tail else ""
        value = dict(selected=thread_id, nodes=nodes, tokens=sum(n["tokens"] for n in nodes),
                     usage=usage, turnKey=turn_key)
        if agent_id in seen and agent_id != thread_id:
            from activity import agent_activity
            value["detail"] = agent_activity(home, rows[agent_id], {k:rows[k] for k in seen}, before)
        return value
    except (sqlite3.Error, ValueError, TypeError, OSError, RuntimeError):
        return dict(empty, warning="无法读取当前对话的本地记录。")


def get_sessions(workspace: Path, selected: str = "") -> dict:
    """Return non-archived conversation trees rooted within the workspace."""
    result = {"sessions": [], "selected": "", "nodes": [], "tokens": 0}
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
        rows, children = _threads(home, Path(workspace).resolve())
    except (sqlite3.Error, ValueError, OSError, RuntimeError):
        return dict(result, warning="无法读取本地 Codex 会话索引")

    trees = {}
    for root, row in rows.items():
        if row["thread_source"] != "user":
            continue
        tree = trees[root] = {}
        stack = [(root, "")]
        while stack:
            key, parent = stack.pop()
            if key in tree:
                continue
            tree[key] = parent
            stack.extend((child, key) for child in sorted(
                children[key], key=lambda k: rows[k]["created_at"], reverse=True))
        result["sessions"].append({
            "id": root, "title": _label(row["name"], "会话 " + root[-6:]),
            "updated": max(rows[key]["updated_at"] for key in tree),
        })
    result["sessions"].sort(key=lambda item: item["updated"], reverse=True)
    if not trees:
        return result
    if selected and selected not in trees:
        return dict(result, warning="找不到所选会话。")
    key = selected or result["sessions"][0]["id"]
    result["selected"] = key
    with _LOCK:
        nodes = [_node(rows[k], parent, home)[0] for k, parent in trees[key].items()]
    result["nodes"] = nodes
    result["tokens"] = sum(node["tokens"] for node in nodes)
    return result
