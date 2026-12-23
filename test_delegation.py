from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from delegation import _legacy_block, _v2_block, _v3_block, read_preference, set_preference


V1 = (
    "<!-- CodexBetterSidebar:delegation v1 limit=10 -->\n"
    "主代理请按需委派子代理。用户选择的每个对话并发上限为 10 个子代理，主代理不占名额。"
    "遵守实际权限、可用名额和用户在当前对话指定的更低上限。优先复用有相关上下文的空闲子代理。"
    "按互不冲突的独立工作项分工，独立任务充足且并行能提效时优先用足名额，简单任务无需凑数。\n"
    "<!-- /CodexBetterSidebar:delegation -->\n"
)
V2 = (
    "<!-- CodexBetterSidebar:delegation v2 limit=10 -->\n"
    "主代理请按需委派子代理。每个对话的全局并发上限为 10 个子代理，主代理不占名额。"
    "默认最多同时使用 5 个子代理。用户可以为当前对话或本次任务调高或调低分工数量，本次任务的明确要求优先。"
    "始终遵守全局上限、实际权限和可用名额。优先复用有相关上下文的空闲子代理。"
    "按互不冲突的独立工作项分工，独立任务充足且并行能提效时优先用足所选名额，简单任务无需凑数。\n"
    "<!-- /CodexBetterSidebar:delegation -->\n"
)
V3 = (
    "<!-- CodexBetterSidebar:delegation v3 default=5 -->\n"
    "主代理请按需委派子代理。每个对话的全局并发上限为 10 个子代理，主代理不占名额。"
    "未单独指定时，默认最多同时使用 5 个子代理。用户可以为当前对话或本次任务调高或调低分工数量，本次任务的明确要求优先。"
    "始终遵守全局上限、实际权限和可用名额。优先复用有相关上下文的空闲子代理。"
    "按互不冲突的独立工作项分工，独立任务充足且并行能提效时优先用足所选名额，简单任务无需凑数。\n"
    "<!-- /CodexBetterSidebar:delegation -->\n"
)


class Delegation(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.base = self.home / "AGENTS.md"
        self.override = self.home / "AGENTS.override.md"

    def change(self, value, target="AGENTS.md"):
        result = set_preference(self.home, read_preference(self.home), value)
        self.assertEqual(result, {"file": target, "value": value})
        self.assertEqual(result, read_preference(self.home))
        return result

    def test_optional_and_reversible(self):
        self.change(None)
        self.assertFalse(self.base.exists())
        for original in ("", "原来的规则", "\ufeff中文\r\n第二行\r\n", "abc\n\n"):
            self.base.write_bytes(original.encode())
            self.change(5)
            self.change(9)
            content = self.base.read_bytes()
            self.assertTrue(content.startswith(original.encode()))
            self.assertIn("9 个子代理".encode(), content)
            self.assertNotIn(b"default=5 ", content)
            self.assertEqual(content.count("主代理不占名额".encode()), 1)
            if "\r" in original:
                self.assertNotIn(b"\n", content.replace(b"\r\n", b""))
            self.change(None)
            self.assertEqual(self.base.read_bytes(), original.encode())

    def test_global_default_changes_independently_of_fixed_cap(self):
        for default in range(1, 11):
            self.change(default)
            text = self.base.read_text(encoding="utf8")
            self.assertIn(f"v4 default={default} ", text)
            self.assertIn("全局并发上限为 10 个子代理", text)
            self.assertIn(f"默认最多同时使用 {default} 个子代理", text)
            self.assertIn("当前对话或本次任务", text)
            self.assertIn("实际权限和可用名额", text)

    def test_smart_delegation_defaults_to_balanced_and_allows_solo_work(self):
        self.change(5)
        text = self.base.read_text(encoding="utf8")
        for expected in ("主代理独立完成", "better_sidebar", "delegation_plan", "默认均衡模式",
                         "手动分工", "总 Token", "节省模式", "性能模式", "最少人数",
                         "优先复用", "必要上下文", "简短汇报", "明确要求优先"):
            self.assertIn(expected, text)
        self.assertNotIn("优先用足", text)

    def test_legacy_requires_explicit_save_and_can_be_removed(self):
        original = "\ufeff原有规则\r\n".encode()
        for template, default in ((V1, 10), (V2, 5), (V3, 5), (_legacy_block(13, "\n"), 10),
                                  (_legacy_block(2, "\n"), 2), (_v2_block(21, "\n"), 5),
                                  (_v2_block(3, "\n"), 3), (_v2_block(5, "\n"), 5),
                                  (_v3_block(1, "\n"), 1), (_v3_block(10, "\n"), 10)):
            with self.subTest(header=template.splitlines()[0]):
                old = original + b"\r\n" + template.replace("\n", "\r\n").encode()
                self.base.write_bytes(old)
                self.assertEqual(read_preference(self.home), {"file": "AGENTS.md", "value": default})
                self.assertEqual(self.base.read_bytes(), old)
                self.change(default)
                updated = self.base.read_bytes()
                self.assertIn(f"v4 default={default} ".encode(), updated)
                self.assertIn(b"delegation_plan", updated)
                self.assertNotIn("优先用足".encode(), updated)
                self.assertNotIn(b"limit=", updated)
                self.assertNotIn(b"\n", updated.replace(b"\r\n", b""))
                with patch("delegation.os.replace", side_effect=AssertionError("duplicate write")):
                    self.change(default)
                self.change(None)
                self.assertEqual(self.base.read_bytes(), original)
                self.base.write_bytes(old)
                self.change(None)
                self.assertEqual(self.base.read_bytes(), original)

    def test_modified_legacy_template_is_never_migrated(self):
        for changed in (V1.replace("主代理请", "主代理务必"), V1.replace("v1", "v2"), V1 * 2,
                        V2.replace("使用 5", "使用 7"), V2.replace("limit=", "default="), V1 + V2,
                        V3.replace("优先用足", "尽量少用"), V3.replace("v3", "v4"), V3 * 2,
                        V3.replace("default=5", "default=6"), _v3_block(11, "\n"),
                        _legacy_block(2**53, "\n"), _v2_block(2**53, "\n")):
            self.base.write_bytes(changed.encode())
            self.assertIn("error", read_preference(self.home))
            expected = {"file": "AGENTS.md", "value": 10}
            self.assertIn("error", set_preference(self.home, expected, 10))
            self.assertEqual(self.base.read_bytes(), changed.encode())

    def test_override_and_stale_editor(self):
        self.override.write_bytes(b" \r\n")
        old = self.change(4)
        base = self.base.read_bytes()
        self.override.write_bytes(b"override")
        self.assertIn("error", set_preference(self.home, old, 8))
        old = self.change(4, self.override.name)
        self.change(7, self.override.name)
        self.assertIn("error", set_preference(self.home, old, 2))
        self.change(None, self.override.name)
        self.assertEqual(self.override.read_bytes(), b"override")
        self.assertEqual(self.base.read_bytes(), base)

    def test_user_notes_added_outside_the_block_survive_updates(self):
        self.base.write_bytes(b"before")
        self.change(5)
        self.base.write_bytes(self.base.read_bytes() + b"after\n")
        self.change(7)
        self.change(None)
        self.assertEqual(self.base.read_bytes(), b"before\nafter\n")

    def test_edited_or_duplicated_instructions_and_bad_encoding_are_not_overwritten(self):
        old = self.change(4)
        original = self.base.read_bytes()
        for bad in (original * 2, original[:-10], original.replace(b" 4 ", b" 6 "),
                    original.replace(b" 10 ", b" 5 "),
                    original.replace(b"default=4", b"default=11").replace(b" 4 ", b" 11 "),
                    original.replace(b" 4 ", b" PRIVATE "), b"\xffPRIVATE"):
            self.base.write_bytes(bad)
            for result in (read_preference(self.home), set_preference(self.home, old, None)):
                self.assertIn("error", result)
                self.assertNotIn("PRIVATE", str(result))
            self.assertEqual(self.base.read_bytes(), bad)

    def test_reject_invalid_input_and_oversized_data(self):
        old = read_preference(self.home)
        for value in (True, False, -1, 0, "3", 1.1, 11, 2**53, []):
            self.assertIn("error", set_preference(self.home, old, value))
        self.assertIn("error", set_preference(self.home, dict(old, file="other.md"), 2))
        self.assertEqual(list(self.home.iterdir()), [])
        self.base.write_bytes(b"x" * 32768)
        self.assertIn("error", set_preference(self.home, old, 3))
        self.assertEqual(self.base.stat().st_size, 32768)

    def test_concurrent_edit_and_interrupted_write(self):
        old = self.change(2)
        with patch("delegation.os.fsync", side_effect=lambda _: self.base.write_bytes(b"new")):
            self.assertIn("error", set_preference(self.home, old, 6))
        with patch("delegation.os.replace", side_effect=PermissionError):
            self.assertIn("error", set_preference(self.home, read_preference(self.home), 6))
        self.assertEqual(self.base.read_bytes(), b"new")
        self.assertEqual(list(self.home.iterdir()), [self.base])

    def test_links_refused(self):
        old = self.change(4)
        original = self.base.read_bytes()
        lstat = Path.lstat
        for mode, count in ((stat.S_IFREG, 2), (stat.S_IFLNK, 1)):
            linked = SimpleNamespace(st_mode=mode, st_nlink=count)
            with patch.object(Path, "lstat", lambda p: linked if p == self.base else lstat(p)):
                self.assertIn("error", read_preference(self.home))
                self.assertIn("error", set_preference(self.home, old, 7))
        self.assertEqual(self.base.read_bytes(), original)
