"""Loopback companion for the Codex sidebar. Run with Python 3.12."""
import argparse
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import threading
from time import monotonic
from urllib.parse import parse_qs, urlsplit
import urllib.request

HERE = Path(__file__).resolve().parent
PORT = 47831
HOST = f"127.0.0.1:{PORT}"
ORIGIN = f"http://{HOST}"
KEY = HERE / ".access"
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/features.js": ("features.js","text/javascript"),
          "/style.css": ("style.css", "text/css"), "/icon.svg": ("icon.svg", "image/svg+xml")}
locks = {key: threading.Lock() for key in ("sessions", "git", "files", "file", "diff")}


@lru_cache(maxsize=12)
def snapshot(kind, workspace, value, tick):
    if kind == "sessions":
        from sessions import get_sessions
        return get_sessions(workspace, value)
    if kind == "git":
        from gitdata import get_git
        return dict(get_git(workspace, value), actions=True)
    from files import list_files
    return list_files(workspace, value)


class Sidebar(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No session IDs or file paths in access logs.

    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def allowed(self):
        return (self.headers.get("Host") == HOST and
                self.headers.get("Origin", ORIGIN) == ORIGIN and
                self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin") and
                secrets.compare_digest(self.headers.get("X-Sidebar", "").encode(), self.server.key.encode()))

    def reply(self, body, status=200, mime=None):
        if not mime:
            mime = "application/json"
            body = json.dumps(body, ensure_ascii=True).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.reply({}, 403)
        url = urlsplit(self.path)
        if url.path in STATIC:
            name, mime = STATIC[url.path]
            return self.reply((HERE / name).read_bytes(), mime=mime)
        if not self.allowed():
            return self.reply({}, 403)
        if url.path == "/health":
            return self.reply({"workspace": str(self.server.workspace)})
        kind = url.path.removeprefix("/api/")
        if kind not in locks or len(url.query) > 6000:
            return self.reply({}, 404)
        query = parse_qs(url.query)
        value = query.get("id", [""])[0]
        path = query.get("path", [""])[0]
        workspace = self.server.workspace
        try:
            with locks[kind]:
                if kind == "sessions" and path:
                    from sessions import get_thread
                    result = dict(snapshot(kind, workspace, value, int(monotonic()/2)))
                    if result["selected"] == value:
                        before = int(query["before"][0]) if "before" in query else None
                        if before is not None and before < 1:
                            raise ValueError
                        result["detail"] = get_thread(value, path, workspace=workspace, before=before).get("detail")
                elif kind == "diff":
                    from gitdata import get_diff
                    result = get_diff(workspace, value, path)
                elif kind == "file":
                    from files import read_file
                    result = read_file(workspace, value, path)
                else:
                    result = snapshot(kind, workspace, value, int(monotonic() / (10 if kind == "files" else 2)))
        except ValueError:
            return self.reply({"error": "无法预览，文件可能已移动、受保护或为二进制格式。"}, 400)
        except Exception as error:
            print(kind, type(error).__name__, flush=True)
            return self.reply({"error": "无法读取本地数据，请检查仓库或会话是否可用。"}, 503)
        self.reply(result)

    def do_POST(self):
        if self.path == "/api/git-action":
            if not self.allowed() or self.headers.get("Origin") != ORIGIN or self.headers.get_content_type() != "application/json":
                return self.reply({},403)
            try:
                from gitops import operate
                size = int(self.headers.get("Content-Length","0"))
                if not 0 < size <= 16384:
                    return self.reply({},413)
                payload = json.loads(self.rfile.read(size))
                result = operate(self.server.workspace,payload,"local-web")
                if result.get("message"):
                    snapshot.cache_clear()
                return self.reply(result)
            except ValueError as error:
                return self.reply({"error":str(error)},400)
            except (OSError,RuntimeError):
                return self.reply({"error":"Git 操作失败，请检查仓库。"},500)
        if self.path != "/stop" or not self.allowed():
            return self.reply({}, 403)
        self.reply({"ok": True})
        self.server.shutdown()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", type=Path, default=HERE.parent)
    parser.add_argument("--stop", action="store_true")
    args = parser.parse_args()
    workspace = args.workspace.resolve(strict=True)
    if not KEY.exists():
        KEY.write_text(secrets.token_urlsafe(32), encoding="ascii")
    key = KEY.read_text(encoding="ascii").strip()
    if len(key) < 40:
        raise SystemExit("Invalid .access")
    if args.stop:
        req = urllib.request.Request(ORIGIN + "/stop", headers={"X-Sidebar": key}, method="POST")
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3):
            print("Stopped.")
        return
    def show_url():
        print("Codex Better Sidebar   |   Local URL (keep private)", flush=True)
        print(ORIGIN + "/#" + key, flush=True)

    class LocalServer(ThreadingHTTPServer):
        allow_reuse_address = False
    try:
        server = LocalServer(("127.0.0.1", PORT), Sidebar)
    except OSError:
        # Never send the private key to an unidentified process on this port.
        raise SystemExit("Port 47831 is busy. If Better Sidebar is already running, "
                         "use the existing tab or run Stop.cmd before restarting.")
    with server as httpd:
        show_url()
        httpd.key = key
        httpd.workspace = workspace
        print("Workspace:", workspace, "\nPress Ctrl+C to stop.", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
