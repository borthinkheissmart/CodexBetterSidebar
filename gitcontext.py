"""Resolve the native Git panel's repository from host-owned thread metadata."""
from __future__ import annotations

from contextlib import closing
from functools import lru_cache
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit
from urllib.request import url2pathname

from activity import session_log
from files import _plain
from gitdata import _repos

_LOOKBACK = 8 * 1024 * 1024
_LINE = 2 * 1024 * 1024


def _empty(warning, code="pending"):
    return dict(selected="", reason="", warning=warning, code=code)


def _outside(*, linked=False):
    if linked:
        return _empty("项目路径经过目录链接，超出了 Git 面板可读取的范围。请从可信工作区内的实际项目目录打开对话。", "outside")
    return _empty("项目在 Git 面板的可信工作区外。请核对插件工作区设置，并从可信项目目录打开对话。", "outside")


def _no_repo():
    return _empty("当前项目没有可用的 Git 仓库。请核对项目目录和 .git 文件夹。", "no_repo")


def _ambiguous():
    return _empty("本轮操作涉及多个项目，暂时无法确定唯一仓库。", "ambiguous")


def _path(value, base=None):
    if not isinstance(value, str) or not value or len(value) > 4096:
        raise ValueError
    if value.lower().startswith("file:"):
        uri = urlsplit(value)
        if uri.netloc.lower() not in ("", "localhost") or uri.query or uri.fragment:
            raise ValueError
        value = url2pathname(uri.path)
    value = value.removeprefix("\\\\?\\")
    path = Path(value)
    if (not value or "\0" in value or value.startswith(("\\\\", "//")) or
            ".." in path.parts or path.drive.startswith("\\\\")):
        raise ValueError
    if not path.is_absolute():
        if base is None or path.anchor:
            raise ValueError
        path = base / path
    return path


def _match(directory, root, names) -> str | None:
    """Return the repo key, '' for no repo, or None at a trust boundary."""
    if not directory.is_relative_to(root):
        return None
    current = root
    match = names.get(root, "")
    for part in directory.relative_to(root).parts:
        current /= part
        if part.lower() == ".git":
            return ""
        if not _plain(current, True):
            # Inspect only the link itself. Never resolve a junction's target.
            return None if current.is_symlink() or current.is_junction() else ""
        if current in names:
            match = names[current]
        elif (current / ".git").exists():
            return ""
    return match


@lru_cache(maxsize=32)
def _recent_dirs(log, key, root, version):
    # Cache only the operation directories. Re-check the repository allowlist
    # and links on each poll, even if the thread log has not changed.
    size = version[-1]
    with log.open("rb") as stream:
        header = json.loads(stream.readline(_LINE))
        if header["type"] != "session_meta" or header["payload"]["id"] != key:
            raise ValueError
        first = stream.tell()
        if size < first:
            raise ValueError
        start = max(first, size - _LOOKBACK)
        stream.seek(start)
        rows = stream.read(size - start).split(b"\n")
    # Ignore an incomplete append and a possible fragment at the tail boundary.
    rows.pop()
    if start > first and rows:
        rows.pop(0)
    directories, turn = set(), None
    for line in reversed(rows):
        if b'"item_completed"' not in line[:512]:
            continue
        if len(line) > _LINE:
            # Don't silently fall back to an older project if a newer operation
            # was too large to identify safely.
            if b'"FileChange"' in line[:1024] or b'"CommandExecution"' in line[:1024]:
                raise ValueError
            continue
        try:
            event = json.loads(line)
            payload = event["payload"]
            item = payload["item"]
            if (event["type"] != "event_msg" or payload["type"] != "item_completed"
                    or payload.get("thread_id") != key or not isinstance(item, dict)):
                continue
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue
        # A fork can include the parent's complete history. Only explicitly
        # attributed events from the latest relevant turn are evidence.
        if directories and payload.get("turn_id") != turn:
            break
        if item.get("status") not in ("completed", "success", "succeeded"):
            continue
        if item.get("type") == "CommandExecution" and item.get("exit_code") == 0:
            cwd = _path(item.get("cwd"), root)
            if cwd == root:
                continue
            directories.add(cwd)
        elif item.get("type") == "FileChange" and isinstance(item.get("changes"), dict):
            for name in item["changes"]:
                directories.add(_path(name, root).parent)
        else:
            continue
        turn = payload.get("turn_id")
        if len(directories) > 128:
            raise ValueError
        if directories and not turn:
            break
    return frozenset(directories)


def resolve_git(workspace: Path, thread_id) -> dict:
    """Return a repository key only when the current chat identifies one."""
    if not isinstance(thread_id, str) or not thread_id or len(thread_id) > 128:
        return _empty("尚未收到当前对话标识，请在本地对话中打开 Git。")
    try:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
        uri = (home / "state_5.sqlite").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=.5)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("""
                SELECT id, cwd, rollout_path FROM threads
                 WHERE id=? AND archived=0 AND thread_source IN ('user','subagent')
            """, (thread_id,)).fetchone()
        if not row:
            return _empty("当前对话尚未写入本地索引，正在等待同步。")
        root = workspace.resolve(strict=True)
        cwd = _path(row["cwd"])
        if not cwd.is_relative_to(root):
            return _outside()
        names = {path: name for name, path in _repos(root).items()}
        selected = _match(cwd, root, names)
        if selected is None:
            return _outside(linked=True)
        if selected:
            return dict(selected=selected, reason="当前对话目录", warning="")
        if cwd != root or (root / ".git").exists():
            return _no_repo()
        if not row["rollout_path"]:
            return _empty("正在等待当前对话中的仓库操作。") if names else _no_repo()
        log = session_log(home, row)
        info = log.stat()
        directories = _recent_dirs(log, thread_id, root, (info.st_ino, info.st_mtime_ns, info.st_size))
        if not directories:
            if not names:
                return _no_repo()
            return _empty("当前对话在共享目录中，操作项目文件后会自动识别仓库。")
        # Classify external paths lexically. Never resolve, stat or inspect Git
        # metadata for a project outside the configured workspace.
        outside = {d for d in directories if not d.is_relative_to(root)}
        matches = {_match(directory, root, names) for directory in directories - outside}
        if outside:
            nearest = min(outside, key=lambda d: len(d.parts))
            if matches <= {None} and all(d.is_relative_to(nearest) for d in outside):
                return _outside()
            return _ambiguous()
        if len(matches) != 1:
            return _ambiguous()
        selected = matches.pop()
        if selected is None:
            return _outside(linked=True)
        if not selected:
            projects = {d.relative_to(root).parts[:1] for d in directories}
            return _ambiguous() if len(projects) > 1 else _no_repo()
        return dict(selected=selected, reason="本对话最近操作的仓库", warning="")
    except (sqlite3.Error, OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError):
        return _empty("无法核实当前对话的 Git 仓库，正在等待同步。")
