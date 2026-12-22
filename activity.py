"""Read only the child-owned, visible conversation and execution events."""
import json
import re
from collections import deque
from functools import lru_cache
from pathlib import Path

_MAX_LINE = 2 * 1024 * 1024
_MAX_EVENTS = 160


def clean(text, limit=3500):
    if not isinstance(text, str):
        return ""
    text = re.sub(r"(?i)(?:sk-[a-z0-9_-]{15,}|gAAAAA[\w=-]{40,}|bearer\s+\S+|"
                  r"(?:api[_-]?key|password|secret|token)\s*[:=]\s*\S+|"
                  r"127\.0\.0\.1:\d+/\S*#\S+)", "[已隐藏]", text)
    return text.strip()[:limit] + ("…" if len(text) > limit else "")


def visible_text(parts):
    if isinstance(parts, str):
        return clean(parts)
    if not isinstance(parts, list):
        return ""
    return clean("\n".join(p["text"] for p in parts if isinstance(p, dict)
                           and p.get("type") in ("input_text", "output_text", "text", "Text")
                           and isinstance(p.get("text"), str)))


def session_log(home, row):
    key = row["id"]
    path = Path(row["rollout_path"].removeprefix("\\\\?\\")).resolve(strict=True)
    if not path.is_relative_to(home / "sessions") or path.suffix != ".jsonl":
        raise ValueError("Invalid session path")
    if not path.stem.endswith(key):
        # Resumed threads can have a second UUID after the thread ID.
        if not re.search(r"(?:^|-)" + re.escape(key) + r"_[0-9a-fA-F-]{36}$", path.stem):
            raise ValueError("Unrecognized session name")
        with path.open("rb") as stream:
            header = json.loads(stream.readline(_MAX_LINE))
        if header.get("type") != "session_meta" or header["payload"].get("id") != key:
            raise ValueError("Session ID mismatch")
    return path


def brief(text, final=False):
    """Extract a short clause from a visible progress update or result."""
    text = clean(text, 600)
    text = re.sub(r"\[([^\]\n]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[\x60*#]+", "", text)
    compact = re.sub(r"(?:Ctrl|Alt|Shift|Cmd)(?:\s*\+\s*[A-Za-z0-9]+)+\s*", "", text, flags=re.I)
    if len(re.findall(r"[\u4e00-\u9fff]", compact)) > 6:
        text = re.sub(r"(?<=[\u4e00-\u9fff]) +(?=[\u4e00-\u9fff])", "", compact)
    clauses = [s.strip(" \t-•") for s in re.split(r"[。！？；，\n]|(?<=[.!?])\s+", text)]
    clauses = [s for s in clauses if len(s) >= 3 and not s.startswith(("<", "Message Type:"))]
    if not clauses:
        return ""
    chosen = clauses[0]
    if not final:
        chosen = next((s for s in clauses if re.match(r"^(?:我)?(?:正在|现在在|接下来|下一步)", s)), chosen)
    chosen = re.sub(r"^我(?:正在|在)", "正在", chosen)
    chosen = re.sub(r"^我已(?:经)?", "已", chosen)
    chosen = re.sub(r"^我(?:负责|会)", "", chosen)
    chosen = re.sub(r"\s+", " ", chosen).strip()
    if re.search(r"(?i)password|token\s*[:=]|secret|密码|密钥|\[已隐藏\]|https?://|[a-z]:[\\/]|[a-z0-9_-]{30,}", chosen):
        return ""
    return chosen[:56] + ("…" if len(chosen) > 56 else "")


def _events(log, agent_id, agent_path):
    # A fork contains copies of its parent's history, sometimes with extra
    # session_meta records. Count raw lines just as the rollout ordinal does.
    with log.open("rb") as stream:
        head = json.loads(stream.readline(_MAX_LINE))
        meta = head["payload"]
        if head["type"] != "session_meta" or meta.get("id") != agent_id:
            return
        ordinal = meta.get("subagent_history_start_ordinal")
        has_boundary = isinstance(ordinal, int) and ordinal > 0
        active = False
        for index, line in enumerate(stream, 1):
            if has_boundary and index < ordinal:
                continue
            if len(line) > _MAX_LINE or not line.endswith(b"\n"):
                continue
            if not any(key in line[:150] for key in (b'"event_msg"', b'"response_item"')):
                continue
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            p = record.get("payload", {})
            if not isinstance(p, dict) or p.get("thread_id", agent_id) != agent_id:
                continue
            kind = p.get("type")
            if has_boundary or (kind == "agent_message" and agent_path and p.get("recipient") == agent_path):
                active = True
            if active or p.get("thread_id") == agent_id:
                yield record.get("timestamp"), record["type"], p


def _operation(item):
    kind = item.get("type")
    if kind == "CommandExecution":
        cmd = item.get("command", [])
        if isinstance(cmd, list):
            cmd = cmd[-1] if len(cmd) >= 3 and cmd[-2] in ("-Command", "-c", "-lc") else " ".join(map(str, cmd))
        code = item.get("exit_code")
        title = "命令执行" if code is None else f"命令执行 · 退出码 {code}"
        return title, clean(cmd, 1200)
    if kind == "FileChange":
        files = item.get("changes") or {}
        return "文件修改", clean("\n".join(str(path) for path in files), 1200)
    if kind == "SubAgentActivity":
        return "代理协作", clean(item.get("agent_path"))
    if kind in ("McpToolCall", "WebSearch", "DynamicToolCall"):
        return "工具调用", clean(item.get("tool") or item.get("query") or kind)
    return None


@lru_cache(maxsize=12)
def _timeline(log, agent_id, agent_path, version):
    events = deque(maxlen=_MAX_EVENTS)
    prompt, total, pending = "", 0, {}
    def add(kind, label, text="", status=""):
        nonlocal total
        total += 1
        events.append(dict(kind=kind, label=label, text=text, time=ts, status=status))

    for ts, source, p in _events(log, agent_id, agent_path):
        kind = p.get("type")
        if source == "response_item":
            if kind == "agent_message" and p.get("recipient") == agent_path:
                body = visible_text(p.get("content"))
                new = body.startswith("Message Type: NEW_TASK")
                text = body.partition("Payload:")[2].strip() if body.startswith("Message Type:") else body
                if new and not prompt:
                    prompt = text
                else:
                    add("message", "任务指令" if new else "收到协作消息", text or "正文未公开")
            elif kind == "message" and p.get("role") in ("user", "assistant"):
                text = visible_text(p.get("content"))
                if not text or text.startswith(("<environment_context>", "<permissions instructions>", "<subagent_notification>")):
                    continue
                if p["role"] == "user":
                    add("message", "用户消息", text)
                elif p.get("phase") in (None, "commentary", "final_answer"):
                    add("reply", "最终回复" if p.get("phase") == "final_answer" else "代理回复", text)
            elif kind in ("function_call", "custom_tool_call"):
                pending[p.get("call_id")] = clean(p.get("name"), 70)
            elif kind in ("function_call_output", "custom_tool_call_output"):
                pending.pop(p.get("call_id"), None)
        elif kind == "item_completed":
            item = p.get("item") or {}
            operation = _operation(item)
            if operation:
                failed = item.get("status") in ("failed", "declined") or item.get("exit_code") not in (0, None)
                add("tool", *operation, "error" if failed else "done")
        elif kind == "task_started":
            pending.clear()
            add("event", "开始执行")
        elif kind in ("task_complete", "turn_aborted", "error"):
            pending.clear()
            if kind == "task_complete":
                reply = clean(p.get("last_agent_message"))
                if reply and (not events or events[-1]["text"] != reply):
                    add("reply", "最终回复", reply)
            add("event", {"task_complete":"本轮完成", "turn_aborted":"执行中止", "error":"执行异常"}[kind])
    for tool in pending.values():
        add("tool", "等待工具结果", tool, "running")
    # Bound the payload even if many tools returned long commands.
    budget = 52000
    while events and sum(len(e["text"]) for e in events) > budget:
        events.popleft()
    summary = ""
    if not prompt:
        try:
            notes = Path(__file__).with_name(".assignments.json")
            summary = clean(json.loads(notes.read_text(encoding="utf-8")).get(agent_id))
        except (OSError, ValueError, AttributeError):
            pass
    return {"id": agent_id, "events": list(events), "prompt": prompt,
            "summary": summary, "omitted": total-len(events)}


def agent_activity(home, row):
    key = row["id"]
    blank = {"id": key, "events": [], "prompt": "", "omitted": 0}
    try:
        path = session_log(home, row)
        info = path.stat()
        return _timeline(path, key, row["agent_path"], (info.st_ino, info.st_size, info.st_mtime_ns))
    except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError):
        return blank
