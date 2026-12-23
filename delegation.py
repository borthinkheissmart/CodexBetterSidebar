"""Manage one optional, reversible paragraph of user-level Codex instructions."""
import os
from pathlib import Path
import re
import stat


MAX_AGENTS = 10
_SIZE = 32 * 1024
_TAG = "CodexBetterSidebar:delegation"
_START = re.compile(rf"(?m)^<!-- {_TAG} v([1234]) (?:limit|default)=([1-9][0-9]{{0,15}}) -->(\r?\n)")
_CONFLICT = "分工偏好已变化，请刷新后重试。"
_EDITED = "分工偏好段已被编辑或重复，已保留原文，请检查用户指令文件。"


class _Invalid(Exception):
    pass


def _valid(number):
    return number is None or (type(number) is int and 1 <= number <= MAX_AGENTS)


def _legacy_block(value, nl):
    # Only exact, unedited v1 paragraphs can be migrated or removed.
    return nl.join((
        f"<!-- {_TAG} v1 limit={value} -->",
        f"主代理请按需委派子代理。用户选择的每个对话并发上限为 {value} 个子代理，主代理不占名额。"
        "遵守实际权限、可用名额和用户在当前对话指定的更低上限。优先复用有相关上下文的空闲子代理。"
        "按互不冲突的独立工作项分工，独立任务充足且并行能提效时优先用足名额，简单任务无需凑数。",
        f"<!-- /{_TAG} -->", "",
    ))


def _v2_block(value, nl):
    return nl.join((
        f"<!-- {_TAG} v2 limit={value} -->",
        f"主代理请按需委派子代理。每个对话的全局并发上限为 {value} 个子代理，主代理不占名额。"
        f"默认最多同时使用 {min(5, value)} 个子代理。用户可以为当前对话或本次任务调高或调低分工数量，本次任务的明确要求优先。"
        "始终遵守全局上限、实际权限和可用名额。优先复用有相关上下文的空闲子代理。"
        "按互不冲突的独立工作项分工，独立任务充足且并行能提效时优先用足所选名额，简单任务无需凑数。",
        f"<!-- /{_TAG} -->", "",
    ))


def _v3_block(value, nl):
    return nl.join((
        f"<!-- {_TAG} v3 default={value} -->",
        f"主代理请按需委派子代理。每个对话的全局并发上限为 {MAX_AGENTS} 个子代理，主代理不占名额。"
        f"未单独指定时，默认最多同时使用 {value} 个子代理。用户可以为当前对话或本次任务调高或调低分工数量，本次任务的明确要求优先。"
        "始终遵守全局上限、实际权限和可用名额。优先复用有相关上下文的空闲子代理。"
        "按互不冲突的独立工作项分工，独立任务充足且并行能提效时优先用足所选名额，简单任务无需凑数。",
        f"<!-- /{_TAG} -->", "",
    ))


def _block(value, nl):
    return nl.join((
        f"<!-- {_TAG} v4 default={value} -->",
        f"主代理按需分工。每个对话的全局并发上限为 {MAX_AGENTS} 个子代理，主代理不占名额。"
        f"默认最多同时使用 {value} 个子代理。用户对当前对话或本次任务的明确要求优先，始终遵守全局上限、实际权限和可用名额。",
        "简单或必须串行的任务由主代理独立完成。复杂任务可并行或难以判断人数时，先调用 better_sidebar 的 delegation_plan "
        "获取本对话的上限、模式和建议人数。工具不可用时按已知偏好判断。"
        "默认均衡模式争取在总 Token 用量与手动分工相近时缩短耗时，节省模式优先降低用量，性能模式优先缩短耗时。",
        "只拆分互不冲突的独立工作，选择能提效的最少人数，按进展调整。优先复用合适的空闲子代理，"
        "只传必要上下文，要求简短汇报，避免重复调查和修改。",
        f"<!-- /{_TAG} -->", "",
    ))


def _read(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return ""
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise _Invalid("用户指令文件是链接或特殊文件，无法安全修改。")
    with path.open("rb") as source:
        raw = source.read(_SIZE + 1)
    if len(raw) > _SIZE:
        raise _Invalid("用户指令文件超过 32 KiB，无法安全添加分工偏好。")
    return raw.decode("utf-8")


def _load(home):
    if not home.is_absolute() or home.is_symlink() or home.is_junction():
        raise _Invalid("无法安全访问 Codex 用户目录。")
    path = home / "AGENTS.override.md"
    text = _read(path)
    if not text.removeprefix("\ufeff").strip():
        path = home / "AGENTS.md"
        text = _read(path)
    body = text.removeprefix("\ufeff")
    value = None
    block = ""
    if _TAG in body:
        match = _START.search(body)
        if not match or body.count(_TAG) != 2:
            raise _Invalid(_EDITED)
        version, number, nl = match.groups()
        # Older blocks encoded the hard cap. Verify the original template and
        # expose its effective default without rewriting it during a read.
        raw = int(number)
        if raw >= 2**53:
            raise _Invalid(_EDITED)
        if version == "1":
            block, value = _legacy_block(raw, nl), min(MAX_AGENTS, raw)
        elif version == "2":
            block, value = _v2_block(raw, nl), min(5, raw)
        elif version == "3":
            block, value = _v3_block(raw, nl), raw
        else:
            block, value = _block(raw, nl), raw
        if not _valid(value) or not body.startswith(block, match.start()):
            raise _Invalid(_EDITED)
    return path, text, block, {"file": path.name, "value": value}


def read_preference(home: Path):
    try:
        return _load(home)[-1]
    except _Invalid as exc:
        return {"error": str(exc)}
    except (OSError, ValueError):
        return {"error": "无法读取用户指令文件，请检查访问权限及 UTF-8 编码。"}


def set_preference(home: Path, expected: dict, value):
    if not isinstance(expected, dict) or not _valid(expected.get("value")) or not _valid(value):
        return {"error": "分工偏好参数无效。"}
    try:
        path, text, block, current = snapshot = _load(home)
        if current != expected:
            return {"error": _CONFLICT}
        nl = "\r\n" if "\r\n" in (block or text) else "\n"
        replacement = _block(value, nl) if value is not None else ""
        if replacement == block:
            return current
        if block:
            if value is None:
                # Remove our separator too, preserving any pre-existing final newline.
                before, _, after = text.partition(block)
                before = before.removesuffix(nl)
                if before.removeprefix("\ufeff") and after and not before.endswith("\n"):
                    before += nl
                updated = before + after
            else:
                updated = text.replace(block, replacement, 1)
        else:
            updated = text + (nl if text.removeprefix("\ufeff") else "") + replacement
        data = updated.encode("utf-8")
        if len(data) > _SIZE:
            raise _Invalid("添加分工偏好会使用户指令超过 32 KiB，请先精简原文。")
        home.mkdir(parents=True, exist_ok=True)
        tmp = home / ".better-sidebar-delegation.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_EXCL | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if _load(home) != snapshot:
                raise _Invalid(_CONFLICT)
            os.replace(tmp, path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return {"file": path.name, "value": value}
    except _Invalid as exc:
        return {"error": str(exc)}
    except (OSError, ValueError):
        return {"error": "暂时无法保存分工偏好，请检查用户指令文件并刷新重试。"}
