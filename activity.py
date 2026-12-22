"""Read only the child-owned, visible conversation and execution events."""
import json
import re
from collections import defaultdict, deque
from datetime import datetime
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


def visible_text(parts, limit=3500):
    if isinstance(parts, str):
        return clean(parts, limit)
    if not isinstance(parts, list):
        return ""
    return clean("\n".join(p["text"] for p in parts if isinstance(p, dict)
                           and p.get("type") in ("input_text", "output_text", "text", "Text")
                           and isinstance(p.get("text"), str)), limit)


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
    clauses = [s for s in clauses if len(s) >= 3 and not s.startswith(("<", "Message Type:"))
               and s not in ("处理工具结果", "处理结果", "更新进度", "调用工具", "开始执行",
                             "正在处理", "本轮完成", "已完成", "已收到", "明白了", "运行中")]
    if not clauses:
        return ""
    chosen = clauses[0]
    # A file-only lead such as "已完成 effects.js，包含…" hides the actual deliverable.
    if (final and len(clauses) > 1 and
            re.fullmatch(r"(?:我)?已(?:经)?(?:完成|修改|更新|新增|实现)\s*[\w.+-]+\.\w+", chosen) and
            re.match(r"^(?:包含|包括|支持|实现|新增|修复|提供|完成).{2,}", clauses[1])):
        chosen = clauses[1]
    if not final:
        chosen = next((s for s in clauses if re.match(r"^(?:我)?(?:正在|现在在|接下来|下一步)", s)), chosen)
    chosen = re.sub(r"^我(?:正在|在)", "正在", chosen)
    chosen = re.sub(r"^我已(?:经)?", "已", chosen)
    chosen = re.sub(r"^我(?:负责|会)", "", chosen)
    chosen = re.sub(r"\s+", " ", chosen).strip()
    if re.search(r"(?i)password|token\s*[:=]|secret|密码|密钥|\[已隐藏\]|https?://|[a-z]:[\\/]|[a-z0-9_-]{30,}", chosen):
        return ""
    return chosen[:56] + ("…" if len(chosen) > 56 else "")


def _events(log, agent_id, agent_path, *, root=False, collaboration_only=False):
    # A fork contains copies of its parent's history, sometimes with extra
    # session_meta records. Count raw lines just as the rollout ordinal does.
    with log.open("rb") as stream:
        head = json.loads(stream.readline(_MAX_LINE))
        meta = head["payload"]
        if head["type"] != "session_meta" or meta.get("id") != agent_id:
            return
        ordinal = meta.get("subagent_history_start_ordinal")
        has_boundary = isinstance(ordinal, int) and ordinal > 0
        active = root
        for index, line in enumerate(stream, 1):
            if has_boundary and index < ordinal:
                continue
            if len(line) > _MAX_LINE or not line.endswith(b"\n"):
                continue
            if not any(key in line[:150] for key in (b'"event_msg"', b'"response_item"')):
                continue
            if collaboration_only and not any(k in line for k in
                    (b'"SubAgentActivity"', b'"collaboration"', b'"agent_message"')):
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


def _stamp(ts):
    try:
        return datetime.fromisoformat(ts).timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _delivery(p, calls):
    # Only public collaboration message fields, confirmed by a matching
    # delivery event. Never expose raw arguments or tool responses.
    if p.get("type") == "function_call" and p.get("namespace") == "collaboration":
        call_id = p.get("call_id")
        if not call_id or p.get("name") not in ("spawn_agent", "followup_task", "send_message"):
            return
        try:
            args = json.loads(p.get("arguments") or "{}")
        except (TypeError, ValueError, RecursionError):
            return
        if isinstance(args, dict) and p.get("status") in (None, "completed"):
            calls[call_id] = (p["name"], clean(args.get("message"), 32000))
    elif p.get("type") == "item_completed":
        item = p.get("item") or {}
        if item.get("type") == "SubAgentActivity" and item.get("agent_thread_id"):
            name, text = calls.pop(item.get("id"), ("", ""))
            expected = "started" if name == "spawn_agent" else "interacted"
            if text and item.get("kind") == expected:
                return item["agent_thread_id"], name, text


@lru_cache(maxsize=16)
def _sent(log, sender, path, root, recipient, version):
    calls, messages = {}, []
    for ts, _, p in _events(log, sender, path, root=root, collaboration_only=True):
        delivery = _delivery(p, calls)
        if delivery and delivery[0] == recipient:
            messages.append((_stamp(ts), delivery[1], delivery[2]))
    return messages


def _version(path):
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns


@lru_cache(maxsize=12)
def _timeline(log, agent_id, agent_path, version):
    events = deque(maxlen=_MAX_EVENTS)
    prompt, total, pending = "", 0, {}
    chat, calls = [], {}
    last_reply = ""
    def say(kind, text, **meta):
        chat.append(dict(kind=kind, text=text, time=ts, **meta))

    def add(kind, label, text="", status=""):
        nonlocal total
        total += 1
        events.append(dict(kind=kind, label=label, text=text, time=ts, status=status))

    for ts, source, p in _events(log, agent_id, agent_path):
        kind = p.get("type")
        delivery = _delivery(p, calls)
        if delivery:
            target, method, text = delivery
            say("reply", text, target=target, method=method)
        if source == "response_item":
            if kind == "agent_message" and p.get("recipient") == agent_path:
                body = visible_text(p.get("content"), 32000)
                new = body.startswith("Message Type: NEW_TASK")
                text = body.partition("Payload:")[2].strip() if body.startswith("Message Type:") else body
                say("message", text, author=p.get("author"), task=new)
                if new and not prompt:
                    prompt = text[:3500]
                elif text and text != "[已隐藏]":
                    add("message", "任务指令" if new else "收到协作消息", text[:3500])
            elif kind == "message" and p.get("role") in ("user", "assistant"):
                text = visible_text(p.get("content"), 32000)
                if not text or text.startswith(("<environment_context>", "<permissions instructions>", "<subagent_notification>")):
                    continue
                if p["role"] == "user":
                    say("message", text, label="你")
                    add("message", "用户消息", text[:3500])
                elif p.get("phase") in (None, "commentary", "final_answer"):
                    if not (chat and chat[-1].get("item") and chat[-1]["text"] == text):
                        say("reply", text)
                    last_reply = text
                    add("reply", "最终回复" if p.get("phase") == "final_answer" else "代理回复", text[:3500])
            elif kind in ("function_call", "custom_tool_call"):
                pending[p.get("call_id")] = clean(p.get("name"), 70)
            elif kind in ("function_call_output", "custom_tool_call_output"):
                pending.pop(p.get("call_id"), None)
        elif kind == "item_completed":
            item = p.get("item") or {}
            if item.get("type") == "AgentMessage" and item.get("phase") in (None, "commentary", "final_answer"):
                text = visible_text(item.get("content"), 32000)
                if text and text != last_reply:
                    say("reply", text, item=True)
                    last_reply = text
            operation = _operation(item)
            if operation:
                failed = item.get("status") in ("failed", "declined") or item.get("exit_code") not in (0, None)
                add("tool", *operation, "error" if failed else "done")
        elif kind == "task_started":
            last_reply = ""
            pending.clear()
            add("event", "开始执行")
        elif kind in ("task_complete", "turn_aborted", "error"):
            pending.clear()
            if kind == "task_complete":
                reply = clean(p.get("last_agent_message"), 32000)
                if reply and reply != last_reply:
                    say("reply", reply)
                if reply and (not events or events[-1]["text"] != reply[:3500]):
                    add("reply", "最终回复", reply[:3500])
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
            "summary": summary, "omitted": total-len(events)}, chat


def _conversation(home, row, members, chat, summary):
    # Only look up correspondents already authorized by get_thread. Repeated
    # task names are not identities. Ambiguous paths cannot supply messages.
    paths = defaultdict(list)
    for key, peer in members.items():
        paths[peer["agent_path"] or "/root"].append(key)

    def name(key):
        peer = members[key]
        if peer["thread_source"] == "user":
            return "主代理"
        return clean(peer["agent_nickname"], 60) or "子代理"

    inbox = {}
    def incoming(sender, event):
        if sender not in inbox:
            peer = members[sender]
            try:
                path = session_log(home, peer)
                inbox[sender] = list(_sent(path, sender, peer["agent_path"],
                    peer["thread_source"] == "user", row["id"], _version(path)))
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                inbox[sender] = []
        received = _stamp(event["time"])
        if received is None:
            return None
        messages = inbox[sender]
        # A delivery event can be recorded slightly after the receiving thread.
        for index, (sent, method, text) in enumerate(messages):
            if sent is not None and -2 <= received-sent <= 120:
                if event["task"] != (method != "send_message"):
                    continue
                messages.pop(index)
                return method, text

    result = []
    for event in chat:
        text, label = event["text"], event.get("label")
        if "author" in event:
            keys = paths.get(event["author"], [])
            peer = keys[0] if len(keys) == 1 else None
            label = name(peer) if peer else "协作代理"
            matched = incoming(peer, event) if peer else None
            if matched:
                method, original = matched
                if text in ("", "[已隐藏]"):
                    text = original
                label += {"spawn_agent":" · 分派任务", "followup_task":" · 追加任务"}.get(method, "")
            elif event["task"]:
                label += " · 任务"
            if text in ("", "[已隐藏]") and summary and event["task"]:
                text, label, summary = summary, "任务摘要", ""
        elif event["kind"] == "reply":
            label = name(row["id"])
            if "target" in event:
                if event["target"] not in members:
                    continue
                label += " → " + name(event["target"])
        unavailable = text in ("", "[已隐藏]")
        result.append(dict(kind=event["kind"], time=event["time"], label=label,
                           text="" if unavailable else text, unavailable=unavailable))
    if summary and not any("author" in e and e["task"] for e in chat):
        result.insert(0, dict(kind="message", label="任务摘要", text=summary, time=None))
    return result


def agent_activity(home, row, members=None, before=None):
    key = row["id"]
    blank = {"id": key, "events": [], "prompt": "", "omitted": 0}
    try:
        path = session_log(home, row)
        data, chat = _timeline(path, key, row["agent_path"], _version(path))
        messages = _conversation(home, row, members or {key: row}, chat, data["summary"])
        end = len(messages) if before is None else min(before, len(messages))
        # Folded receipts should not displace the last readable reply. Keep a
        # separate bound on metadata for very long-running agents.
        start, budget, visible = end, 48000, 0
        while start and visible < 60 and end-start < 240 and len(messages[start-1]["text"]) <= budget:
            start -= 1
            if not messages[start].get("unavailable"):
                visible += 1
            budget -= len(messages[start]["text"])
        return dict(data, chat=messages[start:end], earlier=start, chatTotal=len(messages))
    except (OSError, ValueError, AttributeError, KeyError, TypeError, RecursionError):
        return blank
