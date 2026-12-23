import os
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from agent_limit import KEY, MAX_VALUE, read_limit, save_limit, read_settings, save_settings
from delegation import _v2_block, _v3_block
import panels


class AgentLimit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch("agent_limit.os.environ", dict(os.environ, CODEX_HOME=tmp.name)))
        self.path = Path(tmp.name) / "config.toml"
        self.rules = self.path.with_name("AGENTS.md")
        self.defaults = self.path.with_name("better-sidebar-default.json")

    def save(self, expected, value):
        # Exercise the low-level TOML editor independently of the panel API.
        self.assertEqual(save_limit({"expected": expected, "value": value}), {"value": value})
        self.assertEqual(read_limit(), {"value": value})

    def request(self, default, remember=None):
        state = read_settings()
        args = dict(expected=state["value"], value=10,
                    expectedDefault=state["default"], default=default)
        if remember is not None:
            args.update(remember=remember, preference=state["preference"])
        return args

    def save_default(self, default, remember=None):
        args = self.request(default, remember)
        result = panels.call("set_agent_limit", args)["_meta"]["sidebar"]["value"]
        self.assertEqual(result, read_settings())
        self.assertEqual(result["default"], default)
        self.assertEqual(result["value"], 10)
        self.assertEqual(read_limit(), {"value": 10})
        return result

    def test_default_and_reset(self):
        self.assertEqual(read_limit(), {"value": None})
        self.assertFalse(self.path.exists())
        self.save(None, 6)
        self.save(6, None)
        self.assertNotIn(KEY, self.path.read_text())

    def test_global_default_persists_independently_of_config_and_instructions(self):
        self.assertEqual(read_settings(), {"value": None, "default": 5,
                                          "preference": {"file": "AGENTS.md", "value": None}})
        self.assertFalse(self.defaults.exists())
        self.save_default(3)
        self.assertTrue(self.defaults.is_file())
        fixed = self.path.read_bytes()
        for default in (10, 1, 5):
            self.save_default(default)
            self.assertEqual(self.path.read_bytes(), fixed)
            self.assertFalse(self.rules.exists())

    def test_legacy_five_migrates_to_default_five_and_fixed_ten_on_save(self):
        raw = f"[agents]\r\n{KEY} = 5  # keep\r\nmax_depth = 2\r\n"
        self.path.write_bytes(raw.encode())
        original = "原有规则\r\n\r\n".encode()
        old = original + _v2_block(5, "\r\n").encode()
        self.rules.write_bytes(old)
        self.assertEqual(read_settings(), {"value": 5, "default": 5,
                                          "preference": {"file": "AGENTS.md", "value": 5}})
        self.assertEqual(self.rules.read_bytes(), old)
        self.assertEqual(self.path.read_bytes(), raw.encode())
        for default in (5, 3, 10, 1):
            result = self.save_default(default, remember=True)
            self.assertEqual(result["preference"]["value"], default)
            self.assertEqual(self.path.read_bytes(), raw.replace("= 5 ", "= 10 ").encode())
            rules = self.rules.read_bytes()
            self.assertTrue(rules.startswith(original))
            self.assertIn(b"v4 default=", rules)
            self.assertIn("全局并发上限为 10 个子代理".encode(), rules)
            self.assertIn(f"默认最多同时使用 {default} 个子代理".encode(), rules)

    def test_remember_and_update_without_leaking_user_instructions(self):
        original = "PRIVATE\r\n只看当前项目".encode()
        self.rules.write_bytes(original)
        for value, remember in [(5, True), (8, True), (8, False), (6, True), (2, False)]:
            result = self.save_default(value, remember)
            self.assertNotIn("PRIVATE", str(result))
            self.assertEqual(result["preference"]["value"], value if remember else None)
            if remember:
                self.assertIn(f"默认最多同时使用 {value} 个子代理", self.rules.read_text(encoding="utf8"))
            else:
                self.assertEqual(self.rules.read_bytes(), original)
                self.assertTrue(self.defaults.is_file())

    def test_legacy_or_invalid_panel_requests_cannot_change_the_cap_or_default(self):
        args = self.request(7, remember=True)
        old = dict(expected=None, value=5)
        for invalid in (old, old | {"remember": True, "preference": args["preference"]},
                        {k: v for k, v in args.items() if k != "expectedDefault"},
                        {k: v for k, v in args.items() if k != "default"}):
            result = panels.call("set_agent_limit", invalid)["_meta"]["sidebar"]["value"]
            self.assertIn("error", result)
        for key in ("default", "expectedDefault", "value"):
            for bad in (None, True, False, 0, -1, 3.5, "5", 11, [], {}):
                with self.subTest(key=key, bad=bad):
                    self.assertIn("error", save_settings(args | {key: bad}))
        for value in (1, 5, 9, 10.0):
            self.assertIn("error", save_settings(args | {"value": value}))
        for invalid in ({"remember": "true"}, {"preference": {"file": "../outside", "value": None}},
                        {"instructions": "untrusted"}, {"preference": {"file": "AGENTS.md", "value": 3}}):
            self.assertIn("error", save_settings(args | invalid))
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_stale_default_rejected_even_when_cap_and_guidance_are_unchanged(self):
        self.save_default(3)
        pending = self.request(9)
        saved = self.save_default(7)
        self.assertEqual(saved["value"], pending["expected"])
        raw = self.defaults.read_bytes()
        self.assertIn("error", save_settings(pending))
        self.assertEqual(self.defaults.read_bytes(), raw)
        self.assertEqual(read_settings(), saved)

    def test_stale_editor_cannot_reenable_memory_after_opt_out(self):
        self.save_default(4, remember=True)
        pending = self.request(6, remember=True)
        saved = self.save_default(4, remember=False)
        self.assertIn("error", save_settings(pending))
        self.assertEqual(read_settings(), saved)
        self.assertEqual(self.rules.read_bytes(), b"")

    def test_concurrent_default_edit_during_save_is_preserved(self):
        self.save_default(3)
        request = self.request(5, remember=True)
        with patch("agent_limit.os.fsync", side_effect=lambda _: self.defaults.write_bytes(b'{"default":7}')):
            self.assertIn("error", save_settings(request))
        self.assertEqual(read_settings()["default"], 7)
        self.assertFalse(self.rules.exists())

    def fail_default_commit(self, external_edit=None):
        request = self.request(3, remember=True)
        replace = os.replace

        def reject_default(src, dst):
            if Path(dst) == self.defaults:
                self.assertEqual(read_limit(), {"value": 10})
                if external_edit is not None:
                    self.path.write_bytes(external_edit)
                raise PermissionError
            return replace(src, dst)

        with patch("agent_limit.os.replace", side_effect=reject_default) as attempts:
            self.assertIn("error", save_settings(request))
        self.assertIn(self.defaults, [Path(call.args[1]) for call in attempts.call_args_list])
        self.assertFalse(self.defaults.exists())
        self.assertFalse(self.rules.exists())

    def test_failed_default_commit_preserves_legacy_config(self):
        for original in (None, b"", f"[agents]\r\n{KEY} = 5  # keep\r\n".encode(),
                         f"[agents]\n{KEY} = 10  # keep\n".encode()):
            with self.subTest(original=original):
                if original is not None:
                    self.path.write_bytes(original)
                self.fail_default_commit()
                if original is None:
                    self.assertFalse(self.path.exists())
                else:
                    self.assertEqual(self.path.read_bytes(), original)

    def test_failed_default_commit_preserves_external_config_edits(self):
        # Another editor can change unrelated settings while keeping the same cap.
        edited = f"[agents]\n{KEY} = 10\nmax_depth = 4\n".encode()
        for original in (None, f"[agents]\n{KEY} = 5\n".encode()):
            with self.subTest(original=original):
                if original is not None:
                    self.path.write_bytes(original)
                self.fail_default_commit(external_edit=edited)
                self.assertEqual(self.path.read_bytes(), edited)

    def test_invalid_default_file_is_not_overwritten_or_exposed(self):
        request = self.request(5, remember=True)
        for raw in (b"PRIVATE", b'{"default": true}', b'{"default":11}',
                    b'{"default": 2, "PRIVATE": 1}', b" " * 129):
            self.defaults.write_bytes(raw)
            for result in (read_settings(), save_settings(request)):
                self.assertIn("error", result)
                self.assertNotIn("PRIVATE", str(result))
            self.assertEqual(self.defaults.read_bytes(), raw)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.rules.exists())

    def test_preference_partial_failure(self):
        args = self.request(7, remember=True)
        with patch("agent_limit.os.replace", side_effect=PermissionError):
            self.assertIn("error", save_settings(args))
        self.assertEqual(list(self.path.parent.iterdir()), [])
        with patch("agent_limit.set_preference", return_value={"error": "读写受限"}):
            result = save_settings(args)
        self.assertEqual(result["value"], 10)
        self.assertEqual(result["default"], 7)
        self.assertTrue(result["warning"])
        self.assertEqual(read_settings()["default"], 7)
        self.assertEqual(read_limit(), {"value": 10})
        self.assertFalse(self.rules.exists())

    def test_explicit_remember_upgrades_legacy_even_with_same_cap(self):
        self.save(None, 10)
        config = self.path.read_bytes()
        for template in (_v2_block(10, "\n"), _v3_block(5, "\n")):
            with self.subTest(header=template.splitlines()[0]):
                self.rules.write_bytes(template.encode())
                state = read_settings()
                self.assertEqual(state, {"value": 10, "default": 5,
                                         "preference": {"file": "AGENTS.md", "value": 5}})
                self.assertEqual(self.save_default(5), state)
                self.assertEqual(self.rules.read_bytes(), template.encode())
                self.assertEqual(self.save_default(5, remember=True), state)
                self.assertEqual(self.path.read_bytes(), config)
                self.assertIn(b"v4 default=5", self.rules.read_bytes())
                self.assertIn(b"delegation_plan", self.rules.read_bytes())

    def test_configuration_drift_does_not_replace_the_default_or_trigger_a_write(self):
        state = self.save_default(8, remember=True)
        original = self.path.read_bytes()
        instructions = self.rules.read_bytes()
        stale = self.request(3, remember=True)
        self.path.write_bytes(original.replace(b"= 10", b"= 5"))
        with patch.object(panels, "get_thread", return_value={"nodes": []}):
            for _ in range(2):
                result = panels.call("show_agents", {"kind": "sessions"})
                current = result["_meta"]["sidebar"]["value"]["agentLimit"]
                self.assertEqual(current, {**state, "value": 5})
        self.assertIn("error", save_settings(stale))
        self.assertEqual(read_settings(), current)
        self.assertEqual(self.save_default(8, remember=True), state)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(self.rules.read_bytes(), instructions)

    def test_update_preserves_format_and_skips_unrelated_matches(self):
        for key in (KEY, "max_threads"):
            raw = (f'\ufeffdescription = """\r\n{key} = 5\r\n"""\r\n[other]\r\n{key} = 5\r\n'
                   f'[agents] # 注释\r\n  {key}  = 5  # 用户设置\r\nmax_depth = 2\r\n')
            self.path.write_bytes(raw.encode())
            self.save(5, 9)
            self.assertEqual(self.path.read_bytes(), raw.replace("= 5  #", "= 9  #").encode())
            self.save(9, None)
            self.assertIn("# 用户设置".encode(), self.path.read_bytes())

    def test_insert_and_dotted_keys(self):
        for raw in ("[agents] # test\r\nmax_depth=1\r\n", "agents.max_depth = 1\n",
                    "[agents.worker]\nname='sample'\n", "agents.max_threads = 4"):
            self.path.write_bytes(raw.encode())
            self.save(4 if "max_threads" in raw else None, 2)
            if "\r" in raw:
                self.assertNotIn(b"\n", self.path.read_bytes().replace(b"\r\n", b""))
            self.save(2, None)
            if "max_threads" not in raw:
                self.assertEqual(tomllib.loads(self.path.read_text()), tomllib.loads(raw))

    def test_stale_invalid_and_unsafe_writes(self):
        raw = b"[agents]\nmax_threads = 5\n"
        self.path.write_bytes(raw)
        for bad in (True, False, 0, -1, 1.1, "2", MAX_VALUE + 1, [], {}):
            self.assertIn("error", save_limit({"expected": 5, "value": bad}))
        for args in ({}, {"value": 2}, {"expected": 5, "value": 2, "path": "elsewhere"},
                     {"expected": 3, "value": 7}):
            self.assertIn("error", save_limit(args))
        with patch("agent_limit.os.replace", side_effect=PermissionError):
            self.assertIn("error", save_limit({"expected": 5, "value": 2}))
        self.assertEqual(self.path.read_bytes(), raw)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_invalid_config_does_not_break_agent_tree_or_leak_contents(self):
        for raw in ("private='secret", f"[agents]\nmax_threads=2\n{KEY}=5\n", "[agents]\nmax_threads=false"):
            self.path.write_bytes(raw.encode())
            with patch.object(panels, "get_thread", return_value={"nodes": []}):
                data = panels.call("show_agents", {"kind": "sessions"})["_meta"]["sidebar"]["value"]
            self.assertIn("error", data["agentLimit"])
            self.assertNotIn("secret", str(data))
            self.assertIn("error", save_limit({"expected": None, "value": 2}))
            self.assertEqual(raw.encode(), self.path.read_bytes())
