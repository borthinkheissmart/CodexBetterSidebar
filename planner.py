"""Local delegation advice shared by the chat tool and the native panel."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from agent_limit import MAX_AGENTS, _home
from sessions import _ACTIVE

MODES = ("save", "balanced", "speed")
EFFORT = ("small", "medium", "large")
OVERLAP = ("low", "medium", "high")
_MODE_NAMES = dict(save="节省", balanced="均衡", speed="性能")
_INVALID = "无法读取本对话的分工偏好，已暂停推荐。请重新保存设置。"


def _valid_tasks(args):
    return (isinstance(args, dict) and set(args) == {"parallel_tasks", "effort", "overlap"}
            and type(args["parallel_tasks"]) is int and 1 <= args["parallel_tasks"] <= 100
            and args["effort"] in EFFORT and args["overlap"] in OVERLAP)


def _valid_choice(choice):
    return (isinstance(choice, dict) and set(choice) == {"mode", "limit"} and choice["mode"] in MODES
            and (choice["limit"] is None or type(choice["limit"]) is int and 1 <= choice["limit"] <= MAX_AGENTS))


def recommend(tasks, mode, maximum):
    """One independent workstream stays with the parent. No token forecasts."""
    if not _valid_tasks(tasks) or mode not in MODES or type(maximum) is not int or not 1 <= maximum <= MAX_AGENTS:
        raise ValueError
    work = tasks["parallel_tasks"]
    effort, overlap = tasks["effort"], tasks["overlap"]
    if work == 1:
        return dict(count=0, parallelism="低", reason="当前只有一项独立工作，主代理直接处理。")
    if overlap == "high":
        return dict(count=0, parallelism="低", reason="任务依赖紧密，先由主代理处理共同部分，再评估剩余工作。")
    if effort == "small":
        return dict(count=0, parallelism="低", reason="工作量小，分派和汇总可能比直接完成更慢。")

    cap = {"save": 1, "balanced": 2, "speed": 4}[mode] if effort == "medium" else (
        2 if mode == "save" else MAX_AGENTS)
    count = min(work - 1, cap, maximum)
    if overlap == "medium" and mode != "speed":
        count //= 2
        reason = "部分工作重叠，减少并发以免重复读取和返工。"
    else:
        reason = f"{work} 项工作可并行，主代理负责其中一项"
        if count < work - 1:
            reason += "，其余分批完成"
        reason += "。"
    return dict(count=count, parallelism="高" if count >= 2 and overlap == "low" else "中" if count else "低",
                reason=reason)


def _key(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


def _path(thread, suffix):
    # A model cannot supply a path or choose a thread. Only the host's thread
    # key is used, and only its digest appears on disk.
    if not isinstance(thread, str) or not thread or len(thread) > 256:
        raise ValueError
    home = _home()
    folder = home / "better-sidebar-delegation"
    if not home.is_absolute() or any(p.is_symlink() or p.is_junction() for p in (home, folder)):
        raise ValueError
    path = folder / (_key(thread) + suffix)
    if path.is_symlink() or path.is_junction():
        raise ValueError
    return path


def _load(path):
    try:
        with path.open("rb") as src:
            data = src.read(1025)
    except FileNotFoundError:
        return None
    if len(data) > 1024:
        raise ValueError
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError
    return value


def _store(path, data):
    path.parent.mkdir(exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(json.dumps(data, separators=(",", ":")).encode())
            tmp.close()
            os.replace(tmp.name, path)
        finally:
            tmp.close()
            Path(tmp.name).unlink(missing_ok=True)


def _choice(thread, settings):
    choice = _load(_path(thread, ".json"))
    saved = choice is not None
    if not saved:
        choice = dict(mode="balanced", limit=None)
    if not _valid_choice(choice):
        raise ValueError
    maximum = choice["limit"] or settings.get("default", 5)
    if type(maximum) is not int or not 1 <= maximum <= MAX_AGENTS:
        raise ValueError
    return dict(choice, max=maximum, saved=saved, count=None, reason="", parallelism="")


def panel_state(tree, settings):
    thread, turn = tree.get("selected"), tree.get("turnKey")
    if not thread:
        return None
    try:
        state = _choice(thread, settings)
    except (OSError, ValueError, RecursionError):
        return dict(mode="balanced", limit=None, saved=False, max=settings.get("default", 5),
                    count=None, parallelism="", reason=_INVALID, error=_INVALID)
    if turn:
        try:
            memo = _load(_path(thread, ".plan"))
            if memo and memo.get("turn") == _key(turn) and _valid_tasks(memo.get("tasks")):
                state.update(recommend(memo["tasks"], state["mode"], state["max"]))
        except (OSError, ValueError, RecursionError):
            pass  # A missing or damaged display cache must not change settings.
    return state


def save_choice(tree, settings, args):
    thread = tree.get("selected")
    if not thread or not isinstance(args, dict) or args.get("thread") != thread:
        return {"error": "对话已切换，请在当前对话中重新设置。"}
    choice = {k: v for k, v in args.items() if k != "thread"}
    if not _valid_choice(choice):
        return {"error": "请选择分工模式，并将上限设为 1 到 10 或跟随默认。"}
    try:
        _store(_path(thread, ".json"), choice)
    except (OSError, ValueError):
        return {"error": "无法保存当前对话的分工偏好，请检查本地目录权限。"}
    return panel_state(tree, settings)


def plan(tree, settings, tasks):
    """Input and cache contain only counts and enums, never a task transcript."""
    if not _valid_tasks(tasks):
        raise ValueError
    thread, turn = tree.get("selected"), tree.get("turnKey")
    if not thread:
        return {"error": "当前对话尚未同步。请按本轮要求保守分工，避免重复派发。"}
    try:
        state = _choice(thread, settings)
    except (OSError, ValueError, RecursionError):
        return {"error": _INVALID}
    if settings.get("error") and not state["limit"]:
        return {"error": "无法确认全局分工设置。请遵守用户明确指定的上限。"}
    mode, maximum = state["mode"], state["max"]
    result = recommend(tasks, mode, maximum)
    active = sum(1 for n in tree["nodes"] if n.get("parent") and n.get("status") in _ACTIVE)
    result.update(mode=_MODE_NAMES[mode], max=maximum, active=active,
                  additional=max(0, result["count"] - active),
                  guidance="count 为建议并发子代理总数，additional 为可再分派数。优先复用，精简交接和回报，避免重复工作。以用户本轮要求和可用名额为准。")
    if turn:
        # Different MCP workers may serve the chat and its card. Keep a single
        # replaceable memo per chat and ignore it as soon as the turn changes.
        try:
            _store(_path(thread, ".plan"), dict(turn=_key(turn), tasks=tasks))
        except (OSError, ValueError):
            result["notice"] = "建议仅在本次调用可见。"
    return result
