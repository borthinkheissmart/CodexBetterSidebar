"""Local read-only Git views for the sidebar. No shell, network or index refresh."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import threading
from files import _safe_name, _plain

_GIT = shutil.which("git")
_PREVIEW = 96 * 1024
_LIMIT = 8 * 1024 * 1024
_DIFF = ("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-renames",
         "--ignore-submodules=all")


def _repos(workspace: Path) -> dict[str, Path]:
    root = workspace.resolve(strict=True)
    repos = {}
    for path in (root, *sorted(root.iterdir())):
        marker = path / ".git"
        try:
            if not _plain(path, True) or not _plain(marker, True):
                continue
            if marker.is_dir() and marker.resolve(strict=True).parent == path:
                name = path.name or "."
                if name in repos:
                    name = f"./{name}"
                repos[name] = path
        except OSError:
            continue
    return repos


def _git(repo: Path, *args: str, limit: int = _LIMIT) -> bytes:
    if not _GIT:
        raise RuntimeError("未找到 Git")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")
    cmd = [_GIT, "--no-pager", "--no-optional-locks", "--literal-pathspecs",
           "-c", "core.fsmonitor=false", "-c", "core.hooksPath=NUL",
           "-c", "log.showSignature=false", "-c", "i18n.logOutputEncoding=UTF-8",
           "-C", str(repo), *args]
    with subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        timer = threading.Timer(8, proc.kill)
        timer.start()
        try:
            data = proc.stdout.read(limit + 1)
            if len(data) > limit:
                proc.kill()
                if limit == _PREVIEW:
                    return data
                raise RuntimeError("仓库变更过多，请缩小查看范围")
            if proc.wait():
                raise RuntimeError("Git 读取失败或超时")
            return data
        finally:
            timer.cancel()


def _status(repo: Path):
    records = _git(repo, "status", "--porcelain=v2", "-z", "--branch", "--no-renames",
                   "--untracked-files=all", "--ignore-submodules=all").decode("utf-8", "replace")
    fields, files = {}, {}
    for entry in records.split("\0"):
        if entry.startswith("# branch."):
            key, _, value = entry[9:].partition(" ")
            fields[key] = value
        elif entry.startswith("? ") and entry[2:].split("/")[-1].lower() != ".access":
            files[entry[2:]] = "??"
        elif entry.startswith(("1 ", "u ")):
            parts = entry.split(" ", 8 if entry[0] == "1" else 10)
            files[parts[-1]] = parts[1].replace(".", " ")
    return fields, files


def _regular(repo: Path, path: str) -> Path:
    parts = path.split("/")
    if not _safe_name(path) or any(part.lower() == ".access" for part in parts):
        raise ValueError("无效文件路径")
    target = repo
    for index, component in enumerate(parts):
        target /= component
        # Tracked deletions have no file on disk. Allow a missing path but
        # never follow links (including dangling links), junctions or hardlinks.
        if (target.exists() or target.is_symlink() or target.is_junction()) and not _plain(
                target, index < len(parts) - 1):
            raise ValueError("不支持链接文件")
    if not target.resolve().is_relative_to(repo) or (target.exists() and not target.is_file()):
        raise ValueError("不支持的文件路径")
    return target


def _history(repo: Path) -> list[dict]:
    raw = _git(repo, "log", "-z", "-40", "--topo-order", "--abbrev=7", "--no-notes",
               "--format=%h%x00%p%x00%ct%x00%an%x00%s")
    parts = iter(raw.decode("utf-8", "replace").split("\0"))
    return [dict(id=oid, parents=parents.split(), time=int(ts), author=author[:100],
                 subject=subject[:240])
            for oid, parents, ts, author, subject in zip(*[parts] * 5)]


def _branch(fields):
    ahead, behind = fields.get("ab", "+0 -0").split()
    return dict(branch="HEAD" if fields["head"] == "(detached)" else fields["head"],
                ahead=int(ahead), behind=abs(int(behind)))


def git_summary(workspace: Path, selected: str) -> dict:
    """A model-facing status check never needs log messages, diffs or file contents."""
    repo = _repos(workspace).get(selected)
    if not repo:
        raise ValueError("当前对话的仓库已不可用。")
    fields, files = _status(repo)
    return dict(selected=selected, **_branch(fields), **change_counts(files.values()))


def change_counts(statuses):
    counts = dict(staged=0, unstaged=0, untracked=0, conflicts=0)
    for xy in statuses:
        if xy in ("DD", "AU", "UD", "UA", "DU", "AA", "UU"):
            counts["conflicts"] += 1
        elif xy == "??":
            counts["untracked"] += 1
        else:
            counts["staged"] += int(xy[0] != " ")
            counts["unstaged"] += int(xy[1] != " ")
    return counts


def get_git(workspace: Path, selected: str = "") -> dict:
    repos = _repos(workspace)
    selected = selected or next(iter(repos), "")
    if selected and selected not in repos:
        raise ValueError("仓库不在工作区中")
    result = dict(repos=list(repos), selected=selected, branch="", head="", ahead=0,
                  behind=0, files=[], commits=[])
    if not selected:
        return result
    repo = repos[selected]
    fields, files = _status(repo)
    result.update(_branch(fields))
    if fields["oid"] != "(initial)":
        result["commits"] = _history(repo)
        result["head"] = result["commits"][0]["id"]
    counts = {name: dict(path=name, status=xy, added=0, deleted=0)
              for name, xy in files.items()}
    for side, options in enumerate((("--cached",), ())):
        if not any(xy[side] not in " ?" for xy in files.values()):
            continue
        raw = _git(repo, *_DIFF, "--numstat", "-z", *options)
        for row in raw.decode("utf-8", "replace").split("\0"):
            if not row:
                continue
            plus, minus, name = row.split("\t", 2)
            if name in counts and plus.isdigit() and minus.isdigit():
                counts[name]["added"] += int(plus)
                counts[name]["deleted"] += int(minus)
    # Bound I/O for projects with many untracked build artifacts.
    budget = 2 * 1024 * 1024
    for name, xy in files.items():
        if xy != "??":
            continue
        try:
            target = _regular(repo, name)
            size = target.stat().st_size
            if size > budget or size > 512 * 1024:
                continue
            with target.open("rb") as stream:
                raw = stream.read(size)
            budget -= size
            if b"\0" not in raw:
                counts[name]["added"] = len(raw.splitlines())
        except (ValueError, OSError):
            continue
    result["files"] = list(counts.values())
    return result


def get_diff(workspace: Path, selected: str, path: str) -> str:
    repos = _repos(workspace)
    repo = repos.get(selected or next(iter(repos), ""))
    if not repo:
        raise ValueError("仓库不在工作区中")
    xy = _status(repo)[1].get(path)
    if not xy:
        raise ValueError("文件不在当前变更列表")
    target = _regular(repo, path)
    if xy == "??":
        with target.open("rb") as stream:
            raw = stream.read(_PREVIEW + 1)
        if b"\0" in raw:
            return "二进制文件"
        lines = raw[:_PREVIEW].decode("utf-8", "replace").splitlines()
        text = "\n".join("+" + line for line in lines) or "空文件"
    else:
        sections = []
        for side, options, title in ((0, ("--cached",), "已暂存"), (1, (), "未暂存")):
            if xy[side] == " ":
                continue
            patch = _git(repo, *_DIFF, *options, "--", path, limit=_PREVIEW)
            if patch:
                sections.append(title + "\n" + patch.decode("utf-8", "replace"))
        text = "\n".join(sections) or "无可显示的文本差异"
        raw = text.encode("utf-8")
    return text[:_PREVIEW] + ("\n… 预览已截断" if len(raw) > _PREVIEW or len(text) > _PREVIEW else "")
