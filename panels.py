"""Two native Codex thread launchers, served over MCP stdio (no HTTP)."""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys

from agent_limit import MAX_AGENTS, MAX_VALUE, read_settings, save_settings
from gitdata import get_git, get_diff
from sessions import get_thread
from gitops import operate

ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent
MIME = "text/html;profile=mcp-app"
VERSION = "2.3.0"
VIEWS = {
    "show_agents": ("子代理", "agents", ("sessions",), "查看本地工作区的子代理分工和状态"),
    "show_git": ("Git", "git", ("git", "diff"), "查看本地 Git 变更、差异与提交图"),
}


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
              else {"id": {"type": "string"}, "path": {"type": "string"}})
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
                                         ("action","repo","path","message","ticket")}},
            "_meta":{"ui":{"visibility":["app"]},"openai/visibility":"private",
                     "openai/widgetAccessible":True}}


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
    if name == "set_agent_limit":
        return {"content": [{"type": "text", "text": "子代理上限"}],
                "_meta": {"sidebar": {"value": save_settings(args)}}}
    if name == "git_action":
        try:
            data = operate(WORKSPACE,args,(meta or {}).get("threadId"))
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
        if "kind" not in args:
            # Old embedded cards know only five labels. Keep their dots readable.
            for node in data["nodes"]:
                node["status"] = {
                    "tool":"running", "editing":"running", "working":"running", "collab":"running",
                    "input":"waiting", "pending":"waiting", "stale":"unknown",
                    "stopped":"error", "unavailable":"error",
                }.get(node["status"], node["status"])
    elif kind == "git":
        data = get_git(WORKSPACE, selected)
        data["actions"] = True
    else:
        data = get_diff(WORKSPACE, selected, path)
    return {"content": [{"type": "text", "text": VIEWS[name][0]}],
            "_meta": {"sidebar": {"kind": kind, "value": data, "revision": view_revision()}}}


def dispatch(method, params):
    if method == "initialize":
        version = params.get("protocolVersion")
        return {"protocolVersion": version if version in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25") else "2025-11-25",
                "serverInfo": {"name": "better-sidebar", "version": VERSION},
                "capabilities": {"tools": {}, "resources": {}}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [descriptor(name) for name in VIEWS]+[write_descriptor(), limit_descriptor()]}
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
