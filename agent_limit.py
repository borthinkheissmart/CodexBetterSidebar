"""Keep the sidebar default independent from Codex's per-session capacity."""
import json
import os
from pathlib import Path
import re
import tomllib

from delegation import MAX_AGENTS, read_preference, set_preference


KEY = "max_concurrent_threads_per_session"
LEGACY = "max_threads"
MAX_VALUE = 2**53 - 1  # Integer precision of the embedded JavaScript view.
CONFLICT = "配置已在其他窗口更改，请关闭弹窗并刷新后再试。"


def valid(value):
    return value is None or (type(value) is int and 1 <= value <= MAX_VALUE)


def _home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _load():
    home = _home()
    path = home / "config.toml"
    if not home.is_absolute() or path.is_symlink():
        raise ValueError("请在 Codex 设置中管理此配置路径。")
    raw = _read_bytes(path)
    try:
        doc = tomllib.loads((raw or b"").decode("utf-8-sig"))
    except (ValueError, RecursionError, OverflowError):
        raise ValueError("无法解析 Codex 配置，请先检查 config.toml。") from None
    agents = doc.get("agents", {})
    if not isinstance(agents, dict) or (KEY in agents and LEGACY in agents):
        raise ValueError("子代理配置存在冲突，请检查 [agents]。")
    key = LEGACY if LEGACY in agents else KEY
    value = agents.get(key)
    if not valid(value):
        raise ValueError("子代理上限必须是面板可精确表示的正整数。")
    return path, raw, doc, key, value


def _read_bytes(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def read_limit():
    try:
        return {"value": _load()[-1]}
    except ValueError as error:
        return {"error": str(error)}
    except OSError:
        return {"error": "无法读取 Codex 用户配置，请检查文件权限。"}


DEFAULT_FILE = "better-sidebar-default.json"


def _quantity(value):
    return type(value) is int and 1 <= value <= MAX_AGENTS


def _read_default(home, preference):
    path = home / DEFAULT_FILE
    if path.is_symlink():
        raise ValueError
    try:
        with path.open("rb") as source:
            raw = source.read(129)
    except FileNotFoundError:
        return preference.get("value") or 5
    if len(raw) > 128:
        raise ValueError
    saved = json.loads(raw)
    if not isinstance(saved, dict) or set(saved) != {"default"} or not _quantity(saved["default"]):
        raise ValueError
    return saved["default"]


def read_settings():
    result = read_limit()
    if "value" in result:
        home = _home()
        preference = read_preference(home)
        result["preference"] = preference
        try:
            result["default"] = _read_default(home, preference)
        except (ValueError, OSError):
            result["error"] = "无法安全读取全局默认数量，请检查 " + DEFAULT_FILE + "。"
    return result


def save_settings(args):
    # Reject legacy requests that conflate the default and the hard cap.
    fields = {"expected", "value", "expectedDefault", "default"}
    if (not isinstance(args, dict) or set(args) not in (fields, fields | {"remember", "preference"})
            or not valid(args["expected"]) or not _quantity(args["value"]) or args["value"] != MAX_AGENTS
            or not _quantity(args["expectedDefault"]) or not _quantity(args["default"])):
        return {"error": "请刷新面板，默认数量应为 1 到 10 之间的整数。"}
    pref = args.get("preference")
    if "remember" in args and (
            type(args["remember"]) is not bool or not isinstance(pref, dict)
            or set(pref) != {"file", "value"} or pref["file"] not in ("AGENTS.md", "AGENTS.override.md")
            or (pref["value"] is not None and not _quantity(pref["value"]))):
        return {"error": "请重新打开分工设置。"}
    home = _home()
    if not home.is_absolute() or home.is_symlink() or home.is_junction():
        return {"error": "无法安全访问 Codex 用户目录。"}
    stage = home / ".better-sidebar-default.tmp"
    try:
        home.mkdir(parents=True, exist_ok=True)
        # Claim the staging file before comparing snapshots across MCP workers.
        fd = os.open(stage, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        return {"error": "另一个窗口正在保存，请刷新后重试。"}
    except OSError:
        return {"error": "无法创建默认数量设置文件。"}
    try:
        with os.fdopen(fd, "wb") as stream:
            current = read_settings()
            if "error" in current:
                return current
            if (current["default"] != args["expectedDefault"] or current["value"] != args["expected"]
                    or (pref is not None and current["preference"] != pref)):
                return {"error": CONFLICT}
            stream.write(json.dumps({"default": args["default"]}).encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        if read_settings() != current:
            return {"error": CONFLICT}
        # Keep the staging lock through both writes. A rejected default must
        # not leave a legacy installation with a silently raised cap.
        change = _apply_limit(args["expected"], MAX_AGENTS)
        try:
            if read_settings() != {**current, "value": MAX_AGENTS}:
                raise ValueError(CONFLICT)
            os.replace(stage, home / DEFAULT_FILE)
        except (OSError, ValueError):
            if change:
                path, before, after = change
                try:
                    _replace_config(path, after, before)
                except (OSError, ValueError):
                    return {"error": "保存失败，无法安全恢复原配置。请核对 config.toml 中的子代理上限。"}
            raise
        stage = None
        warning = None
        if pref is not None:
            target = args["default"] if args["remember"] else None
            guidance = set_preference(home, pref, target)
            if "error" in guidance:
                warning = "分工偏好未同步。" + guidance["error"]
        result = read_settings()
        if warning:
            result["warning"] = warning
        return result
    except ValueError as error:
        return {"error": str(error)}
    except OSError:
        return {"error": "未能保存全局默认数量，请刷新后检查当前配置。"}
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)


def _edit(raw, doc, key, value):
    # Verify every candidate against a full TOML parse. A matching line might
    # actually belong to a project profile, another table or a multiline string.
    text = raw.decode("utf-8-sig")
    newline = "\r\n" if "\r\n" in text else "\n"
    agents = doc.setdefault("agents", {})
    if key in agents:
        if value is None:
            del agents[key]
        else:
            agents[key] = value
        pattern = rf"""(?m)^[ \t]*(?:agents[ \t]*\.[ \t]*)?["']?{key}["']?[ \t]*=[ \t]*(?P<number>[+\w]+)[ \t]*(?=#|\r?$)"""
        candidates = (text[:m.start()] + text[m.end():] if value is None else
                      text[:m.start("number")] + str(value) + text[m.end("number"):]
                      for m in re.finditer(pattern, text))
    else:
        agents[key] = value
        setting = f"{key} = {value}"
        header = r"""(?m)^[ \t]*\[[ \t]*["']?agents["']?[ \t]*\][ \t]*(?:#[^\r\n]*)?(?=\r?$)"""
        candidates = [text[:m.end()] + newline + setting + text[m.end():] for m in re.finditer(header, text)]
        candidates.extend([text + newline + "[agents]" + newline + setting + newline,
                           "agents." + setting + newline + text])
    for candidate in candidates:
        try:
            parsed = tomllib.loads(candidate)
            if not agents and "agents" not in parsed:
                parsed["agents"] = {}
            if parsed == doc:
                return (b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b"") + candidate.encode()
        except tomllib.TOMLDecodeError:
            continue
    raise ValueError("无法安全修改当前 TOML 写法，已保留原配置。请在 Codex 设置中修改。")


def _replace_config(path, expected, replacement):
    # Compare the complete file, including during rollback. Never overwrite
    # another editor's changes or confuse a missing file with an empty one.
    if replacement is None:
        if path.is_symlink() or _read_bytes(path) != expected:
            raise ValueError(CONFLICT)
        path.unlink()
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(".better-sidebar-config.tmp")
    try:
        fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        raise ValueError("另一个窗口可能正在保存配置，请稍后刷新并重试。") from None
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(replacement)
            stream.flush()
            os.fsync(stream.fileno())
        if path.is_symlink() or _read_bytes(path) != expected:
            raise ValueError(CONFLICT)
        os.replace(tmp, path)
        tmp = None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _apply_limit(expected, value):
    path, raw, doc, key, current = _load()
    if current != expected:
        raise ValueError(CONFLICT)
    if value == current:
        return None
    updated = _edit(raw or b"", doc, key, value)
    _replace_config(path, raw, updated)
    return path, raw, updated


def save_limit(args):
    if not isinstance(args, dict) or set(args) != {"expected", "value"} or not all(map(valid, args.values())):
        return {"error": "请输入正整数，或选择使用默认值。"}
    try:
        _apply_limit(args["expected"], args["value"])
        return {"value": args["value"]}
    except ValueError as error:
        return {"error": str(error)}
    except OSError:
        return {"error": "无法保存 Codex 用户配置，请检查文件权限后重试。"}
