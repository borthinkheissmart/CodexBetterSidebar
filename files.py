"""Read-only working-tree previews for ordinary files in a Git index."""

import codecs
import os
from pathlib import Path
import re
import stat
import subprocess


MAX_BYTES = 128 * 1024
_PRIVATE = re.compile(
    r"(^|[._-])(env|secrets?|credentials?|passwords?|passwd|tokens?|private[-_]?key|"
    r"access|auth|id_rsa|id_dsa|id_ecdsa|id_ed25519|netrc|npmrc|pypirc|git|aws|ssh|gnupg|"
    r"kube|keychain|keystore)([._-]|$)|\.(key|pem|pfx|p12|jks|kdbx|gpg|asc)$",
    re.IGNORECASE,
)


def _safe_name(path: str) -> bool:
    if not isinstance(path, str) or any(ord(c) < 32 or c in "\\:" for c in path):
        return False
    return all(
        part and not part.endswith((".", " ")) and not _PRIVATE.search(part)
        and not Path(part).is_reserved()
        for part in path.split("/")
    )


def _plain(path: Path, directory: bool) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return False
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    if directory:
        return stat.S_ISDIR(info.st_mode)
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _repo(workspace: Path, selected: str) -> Path:
    root = Path(workspace).resolve()
    if not _safe_name(selected) or "/" in selected:
        raise ValueError("仓库名无效")
    repo = root if selected == root.name else root / selected
    if not _plain(repo, True) or not (_plain(repo / ".git", True) or _plain(repo / ".git", False)):
        raise ValueError("仓库不可用")
    return repo


def _tracked(repo: Path) -> set[str]:
    # Use the index mode to exclude submodules, symlinks and unmerged entries.
    try:
        data = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "ls-files", "--stage", "-z"],
            cwd=repo, env={k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            check=True, timeout=8, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("无法读取 Git 文件列表") from exc
    files = set()
    for entry in data.split(b"\0"):
        meta, _, raw = entry.partition(b"\t")
        if meta.startswith((b"100644 ", b"100755 ")) and meta.endswith(b" 0"):
            try:
                name = raw.decode("utf-8")
            except UnicodeDecodeError:
                continue
            if _safe_name(name):
                files.add(name)
    return files


def _available(repo: Path, name: str, checked: set[Path]) -> bool:
    # Check each ancestor from the top down before following its children.
    parent = repo
    parts = name.split("/")
    for part in parts[:-1]:
        parent /= part
        if parent not in checked:
            if not _plain(parent, True):
                return False
            checked.add(parent)
    return _plain(parent / parts[-1], False)


def list_files(workspace: Path, selected: str) -> list[str]:
    repo = _repo(workspace, selected)
    checked = set()
    return sorted((p for p in _tracked(repo) if _available(repo, p, checked)), key=str.casefold)


def read_file(workspace: Path, selected: str, path: str) -> str:
    repo = _repo(workspace, selected)
    if not _safe_name(path) or path not in _tracked(repo) or not _available(repo, path, set()):
        raise ValueError("文件不可预览")
    try:
        with (repo / path).open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
    except OSError as exc:
        raise ValueError("无法读取文件") from exc
    more = len(data) > MAX_BYTES
    if b"\0" in data:
        raise ValueError("不支持预览二进制文件")
    try:
        text = codecs.getincrementaldecoder("utf-8-sig")().decode(data[:MAX_BYTES], final=not more)
    except UnicodeDecodeError as exc:
        raise ValueError("仅支持 UTF-8 文本预览") from exc
    return text + ("\n\n… 仅显示前 128 KiB" if more else "")
