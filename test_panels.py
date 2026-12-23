import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import panels

class Panels(unittest.TestCase):
    def test_launcher_compatible_with_running_workers_and_cached_tabs(self):
        listing = panels.dispatch('resources/list', {})['resources']
        for name in ('show_agents','show_git'):
            stable = f'ui://better-sidebar/{name}.html'
            cached = f'ui://better-sidebar/v2.1.0/{name}.html'
            meta = panels.descriptor(name)['_meta']
            self.assertEqual(meta['ui']['resourceUri'], stable)
            self.assertEqual(meta['openai/outputTemplate'], stable)
            self.assertIn(stable,[r['uri'] for r in listing])
            for address in (stable,cached):
                view = panels.dispatch('resources/read', {'uri':address})['contents'][0]
                self.assertEqual(view['uri'],address)
                self.assertIn('Better Sidebar · '+panels.VERSION+'</span>',view['text'])
                self.assertIn("version:'"+panels.VERSION+"'",view['text'])

    def test_resources(self):
        for name, (title, tab, _, _) in panels.VIEWS.items():
            tool = panels.descriptor(name)
            self.assertEqual(tool["_meta"]["openai/ui"]["entrypoints"], [{"type":"thread"}])
            self.assertEqual(tool["title"], title)
            html = panels.resource(name)["text"]
            self.assertIn(f'data-panel="{tab}"', html)
            self.assertIn(f'data-build="{panels.view_revision()}"',html)
            self.assertIn("ui/initialize", html)
            self.assertNotIn("ui/update-model-context", html)
            self.assertNotIn('src="app.js"', html)
            self.assertNotIn('href="style.css"', html)
            self.assertNotIn('127.0.0.1', html)

    def test_old_and_new_views(self):
        with patch.object(panels,'get_thread', side_effect=lambda *_: {'nodes':[{'status':'working'}]}):
            old=panels.call('show_agents',{})['_meta']['sidebar']
            new=panels.call('show_agents',{'kind':'sessions'})['_meta']['sidebar']
            self.assertEqual(old['value']['nodes'][0]['status'],'running')
            self.assertEqual(new['value']['nodes'][0]['status'],'working')
            view=panels.call('show_agents',{'kind':'view','agent':'UNTRUSTED'})['_meta']['sidebarView']
            self.assertIn(new['revision'],view['text'])
            self.assertNotIn('UNTRUSTED',view['text'])
            self.assertEqual(view,panels.resource('show_agents'))
            legacy='ui://better-sidebar/show_agents.html'
            self.assertEqual(panels.dispatch('resources/read',{'uri':legacy})['contents'][0]['uri'],legacy)

    def test_stdio(self):
        calls = [
            ("initialize", {"protocolVersion":"2025-11-25"}),
            ("tools/list", {}),
            ("tools/call", {"name":"show_agents", "arguments":{}}),
            ("tools/call", {"name":"show_git", "arguments":{}}),
            ("tools/call", {"name":"show_agents","arguments":{"kind":"diff"}}),
        ]
        data = ''.join(json.dumps(dict(id=i, jsonrpc="2.0", method=m, params=p))+'\n'
                       for i,(m,p) in enumerate(calls))
        raw = subprocess.check_output([sys.executable, "-B", str(Path(panels.__file__))],
                                       input=data.encode(), timeout=30)
        results = [json.loads(line)["result"] for line in raw.splitlines()]
        tools = {t["name"]: t for t in results[1]["tools"]}
        self.assertEqual(set(tools), {"show_agents", "show_git", "git_action", "set_agent_limit"})
        for name in ("git_action", "set_agent_limit"):
            self.assertFalse(tools[name]["annotations"]["readOnlyHint"])
            self.assertNotIn("openai/ui", tools[name]["_meta"])
            self.assertEqual(tools[name]["_meta"]["ui"]["visibility"], ["app"])
        self.assertIn("nodes", results[2]["_meta"]["sidebar"]["value"])
        self.assertIn("commits", results[3]["_meta"]["sidebar"]["value"])
        self.assertTrue(results[4]["isError"])
