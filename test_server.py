import http.client
import json
import threading
import unittest
from pathlib import Path
from server import Sidebar, ThreadingHTTPServer, HOST, ORIGIN


class SidebarTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Sidebar)
        self.server.key = "test"
        self.server.workspace = Path.cwd()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path, **headers):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            conn.request("GET", path, headers={"Host": HOST, **headers})
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def test_static_and_health(self):
        self.assertEqual(self.get("/")[0], 200)
        key = {"X-Sidebar": self.server.key, "Origin": ORIGIN}
        self.assertEqual(json.loads(self.get("/health", **key)[1])["workspace"], str(Path.cwd()))
        self.assertEqual(self.get("/.access", **key)[0], 404)
        self.assertEqual(self.get("/../server.py", **key)[0], 404)

    def test_access(self):
        for headers in ({}, {"X-Sidebar": "wrong"}, {"X-Sidebar": "test", "Host": "example.org"},
                        {"X-Sidebar": "test", "Origin": "https://example.org"},
                        {"X-Sidebar": "test", "Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.get("/api/sessions", **headers)[0], 403)
