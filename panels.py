"""Native Codex thread launchers and a read-only Git check over MCP stdio."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys

from agent_limit import MAX_AGENTS, MAX_VALUE, read_settings, save_settings
from gitcontext import resolve_git
from gitdata import change_counts, get_git, get_diff, git_summary
from sessions import get_thread
from gitops import operate
import planner

ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent
MIME = "text/html;profile=mcp-app"
VERSION = "2.4.0"
VIEWS = {
    "show_agents": ("子代理", "agents", ("sessions",), "查看本地工作区的子代理分工和状态"),
    "show_git": ("Git", "git", ("git", "diff"), "跟随当前对话查看 Git 变更、差异与提交图"),
}
PLAN_USAGE = (
    "主代理自行完成简单或串行任务。复杂任务可并行或人数难判断时，先用 delegation_plan 查询当前对话的分工建议。"
    "只传评估值，按建议选择够用的最少人数，优先复用、精简上下文和回报。用户本轮明确要求优先。"
)
GIT_USAGE = (
    "修改项目代码、审查差异或处理版本管理时，优先用 git_context 只读检查当前对话的仓库。"
    "修改前注意已有改动，修改后核对本次差异。普通问答无需调用。"
    "未匹配或与任务目录不符时，在目标项目目录只读核对 Git 状态，不猜测其他仓库。"
    "仅在用户明确授权的范围内执行 Git 写操作。"
)


def uri(name):
    # The launcher catalog and thread workers can be different generations.
    # Keep this address fixed and use view_revision() for content updates.
    return f"ui://better-sidebar/{name}.html"


def view_revision():
    digest = hashlib.sha256()
    for file in ("index.html", "style.css", "panel.js", "app.js", "features.js", "icon.svg"):
        digest.update((ROOT / file).read_bytes())
    return digest.hexdigest()[:16]


def icon(name):
    shape = ('<path d="M16 9v7M8 22v-6h16v6" stroke="#87baff" stroke-width="2.5" fill="none"/>'
             '<g fill="#87baff"><rect x="11" y="4" width="10" height="8" rx="2"/>'
             '<rect x="3" y="20" width="10" height="8" rx="2"/>'
             '<rect x="19" y="20" width="10" height="8" rx="2"/></g>')
    svg = (ROOT / "icon.svg").read_bytes() if name == "show_git" else (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">' + shape + '</svg>').encode()
    return 'data:image/svg+xml;base64,' + base64.b64encode(svg).decode()


def descriptor(name):
    title, _, kinds, description = VIEWS[name]
    fields = ({"agent": {"type": "string"}, "before": {"type": "integer", "minimum": 1}} if name == "show_agents"
              else {key: {"type": "string"} for key in ("id", "path", "scope")})
    return {
        "name": name, "title": title, "description": description,
        "icons": [{"src": icon(name), "mimeType": "image/svg+xml"}],
        "annotations": {"title": title, "readOnlyHint": True, "destructiveHint": False,
                        "openWorldHint": False, "idempotentHint": True},
        "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
            "kind": {"type": "string", "enum": [*kinds, "view"]},
            **fields}},
        "_meta": {"ui": {"resourceUri": uri(name), "visibility": ["app"]},
                  "openai/outputTemplate": uri(name), "openai/widgetAccessible": True,
                  "openai/visibility": "private",
                  "openai/ui": {"entrypoints": [{"type": "thread"}]}},
    }


def write_descriptor():
    return {"name":"git_action","title":"确认 Git 操作",
            "description":"仅供 Git 卡片预览并确认用户选择的操作。",
            "annotations":{"readOnlyHint":False,"destructiveHint":True,
                           "openWorldHint":True,"idempotentHint":False},
            "inputSchema":{"type":"object","additionalProperties":False,
                           "properties":{key:{"type":"string"} for key in
                                         ("action","repo","path","message","ticket","scope")}},
            "_meta":{"ui":{"visibility":["app"]},"openai/visibility":"private",
                     "openai/widgetAccessible":True}}


def git_context_descriptor():
    # No app entry point or widget context. Only this small read is model-facing.
    return {"name": "git_context", "title": "检查当前对话的 Git 状态",
            "description": GIT_USAGE + "返回仓库名、分支、变更计数和建议，不返回文件内容。",
            "annotations": {"readOnlyHint": True, "destructiveHint": False,
                            "openWorldHint": False, "idempotentHint": True},
            "inputSchema": {"type": "object", "additionalProperties": False, "properties": {}}}


def plan_descriptor():
    return {"name": "delegation_plan", "title": "评估当前任务的子代理数量",
            "description": PLAN_USAGE + "仅读取设置并缓存本轮数字和分类供侧栏显示，不启动或中断代理。",
            "annotations": {"readOnlyHint": True, "destructiveHint": False,
                            "openWorldHint": False, "idempotentHint": True},
            "inputSchema": {"type": "object", "additionalProperties": False,
                            "required": ["parallel_tasks", "effort", "overlap"],
                            "properties": {
                                "parallel_tasks": {"type": "integer", "minimum": 1, "maximum": 100,
                                    "description": "当前阶段可同时做的独立工作项总数，含主代理的一项。串行填 1。"},
                                "effort": {"type": "string", "enum": list(planner.EFFORT),
                                    "description": "每项工作量，琐碎工作 small，独立功能 medium，复杂模块 large。"},
                                "overlap": {"type": "string", "enum": list(planner.OVERLAP),
                                    "description": "重复读取、交接和写入冲突的程度，共用大量上下文或同时修改同处为 high。"}}}}


def choice_descriptor():
    return {"name": "set_delegation", "title": "保存本对话的分工模式和上限",
            "description": "仅供子代理卡片保存用户选择的当前对话偏好。",
            "annotations": {"readOnlyHint": False, "destructiveHint": False,
                            "openWorldHint": False, "idempotentHint": True},
            "inputSchema": {"type": "object", "additionalProperties": False,
                            "required": ["thread", "mode", "limit"],
                            "properties": {"thread": {"type": "string", "maxLength": 256},
                                           "mode": {"type": "string", "enum": list(planner.MODES)},
                                           "limit": {"type": ["integer", "null"], "minimum": 1, "maximum": MAX_AGENTS}}},
            "_meta": {"ui": {"visibility": ["app"]}, "openai/visibility": "private",
                      "openai/widgetAccessible": True}}


def _guidance(summary):
    if not summary["selected"]:
        return {
            "outside": "面板不会读取范围外的仓库，也不会改用其他项目。",
            "no_repo": "可以继续处理项目文件。只有明确需要版本管理并获得授权后才建仓。",
            "ambiguous": "在目标仓库目录单独执行一次只读检查，面板会自动重新匹配。",
        }.get(summary.get("code"), "先确认任务所在目录。普通问答无需使用 Git。")
    if summary["conflicts"]:
        return "存在合并冲突，先核对冲突文件，暂缓提交和推送。"
    if summary["branch"] == "HEAD":
        return "当前为分离 HEAD，提交前先确认目标分支。"
    if summary["staged"]:
        return "已有暂存内容，提交前核对完整暂存区，避免混入无关修改。"
    if summary["unstaged"] or summary["untracked"]:
        return "已有改动，编辑前先核对差异，保留其他人的工作。"
    if summary["behind"]:
        return "分支落后于上游，集成前先核对分支差异。"
    if summary["ahead"]:
        return "存在未推送提交，仅在明确授权后推送。"
    return "工作区干净。改代码后核对差异，普通问答无需使用 Git。"


def _binding(meta):
    thread = meta.get("threadId") if isinstance(meta, dict) else None
    if not isinstance(thread, str) or len(thread) > 256:
        thread = ""
    match = resolve_git(WORKSPACE, thread)
    # This is a stale-view guard, not an authority to select a repository.
    # Resolve again on every read, action preview and final confirmation.
    identity = json.dumps([thread, str(WORKSPACE), match["selected"]]).encode()
    return dict(match, binding="thread", scope=hashlib.sha256(identity).hexdigest())


def _require_current(match, args, key):
    if (not match["selected"] or args.get("scope") != match["scope"]
            or (key and args.get(key) != match["selected"])):
        raise ValueError("当前对话或仓库已变化，请刷新后重新预览。")


def _git_view(match):
    selected = match["selected"]
    if not selected:
        return dict(match, repos=[], actions=False, branch="", head="", ahead=0, behind=0,
                    files=[], commits=[], guidance=_guidance(match))
    data = get_git(WORKSPACE, selected)
    counts = change_counts(f["status"] for f in data["files"])
    data.update(match, repos=[selected], actions=True, guidance=_guidance(dict(data, **counts)))
    return data


def _agent_git(meta):
    match = _binding(meta)
    selected = match["selected"]
    result = dict(selected=selected, reason=match["reason"] if selected else match["warning"])
    if selected:
        result.update(git_summary(WORKSPACE, selected))
    else:
        result["code"] = match.get("code", "pending")
    result["guidance"] = _guidance(result)
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}]}


def limit_descriptor():
    number = {"type": ["integer", "null"], "minimum": 1, "maximum": MAX_VALUE}
    quantity = {"type": "integer", "minimum": 1, "maximum": MAX_AGENTS}
    return {"name": "set_agent_limit", "title": "保存子代理全局默认数量",
            "description": "保存用户选择的默认数量和可选分工偏好。并发上限固定为 10。",
            "annotations": {"readOnlyHint": False, "destructiveHint": True,
                            "openWorldHint": False, "idempotentHint": False},
            "inputSchema": {"type": "object", "additionalProperties": False,
                            "required": ["value", "expected", "default", "expectedDefault"],
                            "properties": {"value": {"type":"integer","enum":[MAX_AGENTS]}, "expected": number,
                                           "default": quantity, "expectedDefault": quantity,
                                           "remember": {"type": "boolean"},
                                           "preference": {"type": "object", "additionalProperties": False,
                                                          "required": ["file", "value"],
                                                          "properties": {"file": {"type": "string", "enum": [
                                                              "AGENTS.md", "AGENTS.override.md"]}, "value": number}}}},
            "_meta": {"ui": {"visibility": ["app"]}, "openai/visibility": "private",
                      "openai/widgetAccessible": True}}


def resource(name):
    def read(filename):
        return (ROOT / filename).read_text(encoding="utf-8")
    title, tab, _, _ = VIEWS[name]
    page = read("index.html").replace("<body>", f'<body data-panel="{tab}" data-build="{view_revision()}">')
    page = page.replace("<title>Better Sidebar</title>", f"<title>{title}</title>")
    page = page.replace('href="icon.svg"', 'href="' + icon(name) + '"')
    page = page.replace('src="icon.svg"', 'src="' + icon(name) + '"')
    page = page.replace('<link rel="stylesheet" href="style.css">', '<style>' + read("style.css") + '</style>')
    page = page.replace('<script defer src="app.js"></script>', '')
    page = page.replace('<script defer src="features.js"></script>', '')
    page = page.replace('</body>', '<script>' + read('panel.js') + '\n' + read('app.js') + '\n' + read('features.js') + '</script></body>')
    return {"uri": uri(name), "mimeType": MIME, "text": page,
            "_meta": {"ui": {"prefersBorder": False, "csp": {"connectDomains": [], "resourceDomains": []}}}}


def call(name, args, meta=None):
    if name in ("delegation_plan", "set_delegation"):
        thread = meta.get("threadId") if isinstance(meta, dict) else None
        tree = get_thread(thread) if isinstance(thread, str) and 0 < len(thread) <= 256 else {}
        settings = read_settings()
        if name == "delegation_plan":
            advice = planner.plan(tree, settings, args)
            return {"content": [{"type": "text", "text": json.dumps(advice, ensure_ascii=False)}]}
        value = planner.save_choice(tree, settings, args)
        return {"content": [{"type": "text", "text": "分工偏好"}], "_meta": {"sidebar": {"value": value}}}
    if name == "git_context":
        if args:
            raise ValueError
        return _agent_git(meta)
    if name == "set_agent_limit":
        return {"content": [{"type": "text", "text": "子代理上限"}],
                "_meta": {"sidebar": {"value": save_settings(args)}}}
    if name == "git_action":
        try:
            match = _binding(meta)
            _require_current(match, args, None if "ticket" in args else "repo")
            data = operate(WORKSPACE, args, match["scope"])
        except ValueError as error:
            data = {"error":str(error)}
        return {"content":[{"type":"text","text":"Git"}],"_meta":{"sidebar":{"value":data}}}
    kinds = VIEWS[name][2]
    kind = args.get("kind", kinds[0])
    selected = args.get("id", "")
    path = args.get("path", "")
    if kind == "view":
        # The update payload is exclusively the same local static resource.
        # Never interpolate thread, repository or request data into this HTML.
        return {"content": [], "_meta": {"sidebarView": resource(name)}}
    if kind not in kinds or not all(isinstance(v, str) and len(v) <= 4096 for v in (selected, path)):
        raise ValueError
    if kind == "sessions":
        # Only the host identifies the enclosing chat. A widget may request
        # details by child ID, subject to membership in this exact thread.
        agent = args.get("agent", "")
        if not isinstance(agent, str) or len(agent) > 128:
            raise ValueError
        before = args.get("before")
        if before is not None and (type(before) is not int or before < 1 or not agent):
            raise ValueError
        data = get_thread((meta or {}).get("threadId"), agent, **({"before": before} if before else {}))
        if not before:
            data["agentLimit"] = read_settings()
            data["delegation"] = planner.panel_state(data, data["agentLimit"])
        if "kind" not in args:
            # Old embedded cards know only five labels. Keep their dots readable.
            for node in data["nodes"]:
                node["status"] = {
                    "tool":"running", "editing":"running", "working":"running", "collab":"running",
                    "input":"waiting", "pending":"waiting", "stale":"unknown",
                    "stopped":"error", "unavailable":"error",
                }.get(node["status"], node["status"])
    elif kind == "git":
        # Ignore a cached picker ID from earlier versions of the native panel.
        data = _git_view(_binding(meta))
    else:
        match = _binding(meta)
        _require_current(match, args, "id")
        data = get_diff(WORKSPACE, match["selected"], path)
    return {"content": [{"type": "text", "text": VIEWS[name][0]}],
            "_meta": {"sidebar": {"kind": kind, "value": data, "revision": view_revision()}}}


def dispatch(method, params):
    if method == "initialize":
        version = params.get("protocolVersion")
        return {"protocolVersion": version if version in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25") else "2025-11-25",
                "serverInfo": {"name": "better-sidebar", "version": VERSION},
                "instructions": PLAN_USAGE + GIT_USAGE,
                "capabilities": {"tools": {}, "resources": {}}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [descriptor(name) for name in VIEWS]+[
            write_descriptor(), limit_descriptor(), git_context_descriptor(), plan_descriptor(), choice_descriptor()]}
    if method == "resources/list":
        return {"resources": [{"uri": uri(name), "name": values[0], "mimeType": MIME}
                              for name, values in VIEWS.items()]}
    if method == "resources/templates/list":
        return {"resourceTemplates": []}
    if method == "resources/read":
        requested = params["uri"]
        name = next(n for n in VIEWS if requested in (uri(n), f"ui://better-sidebar/v2.1.0/{n}.html"))
        return {"contents": [dict(resource(name), uri=requested)]}
    if method == "tools/call":
        try:
            return call(params["name"], params.get("arguments") or {}, params.get("_meta"))
        except (ValueError, OSError, RuntimeError):
            return {"isError": True, "content": [{"type": "text", "text": "无法读取所选数据"}]}
    raise NotImplementedError


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Better Sidebar MCP server")
    parser.add_argument("--workspace", type=Path, default=WORKSPACE,
                        help="Git repository or parent directory of trusted repositories")
    WORKSPACE = parser.parse_args().workspace.resolve()
    for line in sys.stdin.buffer:
        msg = {}
        try:
            msg = json.loads(line)
            if "id" not in msg:
                continue
            reply = {"result": dispatch(msg["method"], msg.get("params", {}))}
        except NotImplementedError:
            reply = {"error": {"code": -32601, "message": "Method not found"}}
        except Exception:
            reply = {"error": {"code": -32602, "message": "Invalid request"}}
        print(json.dumps({"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None, **reply}), flush=True)
