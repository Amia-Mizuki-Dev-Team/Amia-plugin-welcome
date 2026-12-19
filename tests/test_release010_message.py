from __future__ import annotations

import asyncio
import importlib.util
import json
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message


MODULE_PATH = Path(__file__).resolve().parents[1] / "__init__.py"
SPEC = importlib.util.spec_from_file_location("amia_welcome_release010", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("unable to load welcome plugin")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _notice_event(notice_type: str = "group_increase") -> SimpleNamespace:
    return SimpleNamespace(
        notice_type=notice_type,
        group_id="group-r010",
        user_id="user-openid-r010",
    )


def _group_message_event(text: str) -> GroupMessageEvent:
    return GroupMessageEvent(
        time=0,
        self_id=10000,
        post_type="message",
        sub_type="normal",
        user_id=123456,
        message_type="group",
        message_id=1,
        message=Message(text),
        raw_message=text,
        font=0,
        sender={"role": "member"},
        group_id=234567,
    )


class Release010WelcomeTests(unittest.TestCase):
    def test_member_cq_preserves_virtual_string_id(self) -> None:
        event = SimpleNamespace(group_id="group-r010", user_id="user-openid-r010")
        value = MODULE._member_cq(event, "add")
        self.assertEqual(value, "[CQ:member,type=add,group_id=group-r010,user_id=user-openid-r010]")

    def test_markdown_message_contains_at_and_text(self) -> None:
        event = _notice_event()
        message = MODULE._build_markdown_message(event, " 欢迎加入本群")

        self.assertEqual([segment.type for segment in message], ["markdown"])
        content = message[0].data["data"]["markdown"]["content"]
        self.assertIn("[CQ:at,qq=user-openid-r010]", content)
        self.assertIn("欢迎加入本群", content)
        self.assertNotIn("主人", content)

    def test_markdown_message_contains_image_payload(self) -> None:
        event = _notice_event()
        message = MODULE._build_markdown_message(
            event,
            " 测试成员，欢迎加入",
            "https://example.test/welcome.webp",
        )

        self.assertEqual([segment.type for segment in message], ["markdown"])
        content = message[0].data["data"]["markdown"]["content"]
        self.assertIn("[CQ:at,qq=user-openid-r010]", content)
        self.assertIn("![欢迎表情包 #320px #320px](https://example.test/welcome.webp)", content)
        self.assertIn("测试成员", content)

    def test_markdown_message_embeds_keyboard_in_same_segment(self) -> None:
        event = _notice_event()
        message = MODULE._build_markdown_message(event, " 欢迎加入")

        self.assertEqual([segment.type for segment in message], ["markdown"])
        inner = message[0].data["data"]
        self.assertIn("markdown", inner)
        self.assertIn("keyboard", inner)
        content = inner["markdown"]["content"]
        self.assertNotIn("┌", content)  # 旧的文本模拟按钮已移除
        self.assertIn("> 群主/管理员点击下方按钮，就能关掉这类通知", content)
        button = inner["keyboard"]["content"]["rows"][0]["buttons"][0]
        self.assertEqual(button["action"]["data"], MODULE.CLOSE_BUTTON_WELCOME_DATA)

    def test_close_button_schema_matches_official_spec(self) -> None:
        cases = [
            (
                True,
                "close-welcome-notice",
                "关闭入群通知",
                "amia_welcome:close:welcome",
                "确定关闭本群入群通知吗？",
            ),
            (
                False,
                "close-leave-notice",
                "关闭退群通知",
                "amia_welcome:close:leave",
                "确定关闭本群退群通知吗？",
            ),
        ]
        for is_increase, button_id, label, button_data, modal_content in cases:
            button = MODULE._build_close_button(is_increase)
            self.assertEqual(button["id"], button_id)
            self.assertEqual(button["render_data"]["label"], label)
            self.assertEqual(button["render_data"]["visited_label"], "已关闭")
            self.assertEqual(button["render_data"]["style"], 0)
            # 官方限制：label ≤10 字符，modal.content ≤40 字符
            self.assertLessEqual(len(button["render_data"]["label"]), 10)
            self.assertLessEqual(len(button["action"]["modal"]["content"]), 40)
            action = button["action"]
            self.assertEqual(action["type"], 1)  # 回调按钮
            self.assertEqual(action["permission"]["type"], 1)  # 仅管理员/群主可点
            self.assertEqual(action["data"], button_data)
            self.assertEqual(action["modal"]["content"], modal_content)

    def test_keyboard_uses_single_row_button_hierarchy(self) -> None:
        keyboard = MODULE._build_keyboard(False)

        self.assertEqual(set(keyboard.keys()), {"rows"})
        self.assertEqual(len(keyboard["rows"]), 1)
        buttons = keyboard["rows"][0]["buttons"]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0]["id"], "close-leave-notice")

    def test_markdown_image_size_preserves_aspect_ratio(self) -> None:
        buffer = BytesIO()
        Image.new("RGB", (1600, 800), "white").save(buffer, format="PNG")

        self.assertEqual(MODULE._markdown_image_size(buffer.getvalue()), "#320px #160px")

    def test_gif_keeps_native_image_and_markdown_notice(self) -> None:
        self.assertTrue(MODULE._is_gif(b"GIF89a-rest-of-animation"))
        self.assertFalse(MODULE._is_gif(b"RIFF-webp-image"))

        event = _notice_event()
        message = MODULE._build_native_image_message(
            event,
            "检测到高能反应！",
            b"GIF89a-rest-of-animation",
        )
        self.assertEqual([segment.type for segment in message], ["image", "markdown"])
        content = message[1].data["data"]["markdown"]["content"]
        self.assertIn("[CQ:at,qq=user-openid-r010]", content)
        self.assertIn("检测到高能反应", content)
        self.assertIn("keyboard", message[1].data["data"])

    def test_upload_fallback_uses_native_image_and_markdown(self) -> None:
        event = _notice_event("group_decrease")
        message = MODULE._build_native_image_message(
            event,
            "一路顺风",
            b"static-png-bytes",
        )

        self.assertEqual([segment.type for segment in message], ["image", "markdown"])
        button = message[1].data["data"]["keyboard"]["content"]["rows"][0]["buttons"][0]
        self.assertEqual(button["action"]["data"], MODULE.CLOSE_BUTTON_LEAVE_DATA)

    def test_extract_button_action_parses_official_interaction(self) -> None:
        welcome_data = {
            "id": "interaction-1",
            "data": {
                "resolved": {
                    "button_data": "amia_welcome:close:welcome",
                }
            },
        }
        self.assertEqual(
            MODULE._extract_button_action(welcome_data),
            ("welcome", "close"),
        )
        leave_data = {"data": {"resolved": {"button_data": "amia_welcome:toggle:leave"}}}
        self.assertEqual(
            MODULE._extract_button_action(leave_data),
            ("leave", "toggle"),
        )

    def test_extract_button_action_ignores_unrelated_payloads(self) -> None:
        self.assertIsNone(MODULE._extract_button_action(None))
        self.assertIsNone(MODULE._extract_button_action({}))
        self.assertIsNone(MODULE._extract_button_action({"data": {}}))
        self.assertIsNone(
            MODULE._extract_button_action({"data": {"resolved": {"button_data": "other:plugin:action"}}})
        )
        self.assertIsNone(
            MODULE._extract_button_action({"data": {"resolved": {"button_data": 123}}})
        )

    def test_toggle_command_text_matches_exact_commands(self) -> None:
        self.assertEqual(MODULE._is_toggle_command_text("关闭入群通知"), "关闭入群通知")
        self.assertEqual(MODULE._is_toggle_command_text("  开启退群通知  "), "开启退群通知")
        self.assertEqual(MODULE._is_toggle_command_text("关闭退群通知"), "关闭退群通知")
        self.assertEqual(MODULE._is_toggle_command_text("开启入群通知"), "开启入群通知")
        self.assertIsNone(MODULE._is_toggle_command_text("关闭群通知"))
        self.assertIsNone(MODULE._is_toggle_command_text("关闭入群通知！"))
        self.assertIsNone(MODULE._is_toggle_command_text(""))

    def test_toggle_command_rule_requires_group_message(self) -> None:
        # 群消息且文本命中：通过
        self.assertTrue(MODULE._is_toggle_command_rule(_group_message_event("关闭入群通知")))
        self.assertTrue(MODULE._is_toggle_command_rule(_group_message_event(" 开启退群通知 ")))
        # 群消息但文本未命中：不通过
        self.assertFalse(MODULE._is_toggle_command_rule(_group_message_event("随便聊聊")))
        # 文本命中但不是群消息事件：不通过
        imposter = SimpleNamespace(get_plaintext=lambda: "关闭入群通知")
        self.assertFalse(MODULE._is_toggle_command_rule(imposter))

    def test_notice_state_defaults_toggle_and_round_trip(self) -> None:
        with TemporaryDirectory() as temp_dir:
            original_file = MODULE.WELCOME_NOTICE_STATE_FILE
            try:
                MODULE.WELCOME_NOTICE_STATE_FILE = Path(temp_dir) / "notice_state.json"
                # 默认（文件缺失）：全部视为开启
                self.assertTrue(asyncio.run(MODULE._is_notice_enabled("group-a", "welcome")))
                self.assertTrue(asyncio.run(MODULE._is_notice_enabled("group-a", "leave")))
                # 关闭后恢复，且不影响另一个 kind 和其他群
                asyncio.run(MODULE._set_notice_enabled("group-a", "welcome", False))
                self.assertFalse(asyncio.run(MODULE._is_notice_enabled("group-a", "welcome")))
                self.assertTrue(asyncio.run(MODULE._is_notice_enabled("group-a", "leave")))
                self.assertTrue(asyncio.run(MODULE._is_notice_enabled("group-b", "welcome")))
                # 整数群号统一按 str 键存储
                asyncio.run(MODULE._set_notice_enabled(12345, "leave", False))
                self.assertFalse(asyncio.run(MODULE._is_notice_enabled(12345, "leave")))
                raw = json.loads(MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
                self.assertEqual(
                    raw,
                    {"group-a": {"welcome": False}, "12345": {"leave": False}},
                )
                # 持久化 round-trip：重新开启
                asyncio.run(MODULE._set_notice_enabled("group-a", "welcome", True))
                self.assertTrue(asyncio.run(MODULE._is_notice_enabled("group-a", "welcome")))
            finally:
                MODULE.WELCOME_NOTICE_STATE_FILE = original_file

    def test_notice_state_tolerates_corrupted_file(self) -> None:
        with TemporaryDirectory() as temp_dir:
            original_file = MODULE.WELCOME_NOTICE_STATE_FILE
            try:
                MODULE.WELCOME_NOTICE_STATE_FILE = Path(temp_dir) / "notice_state.json"
                MODULE.WELCOME_NOTICE_STATE_FILE.write_text("{oops", encoding="utf-8")
                self.assertTrue(asyncio.run(MODULE._is_notice_enabled("group-c", "welcome")))
                # M1：写路径读失败不再折成 {} 回写「修复」坏文件——跳过落盘，
                # 原文件字节不动；只读路径继续按默认开启回退。
                asyncio.run(MODULE._set_notice_enabled("group-c", "leave", False))
                self.assertEqual(
                    MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"),
                    "{oops",
                )
                self.assertTrue(asyncio.run(MODULE._is_notice_enabled("group-c", "leave")))
            finally:
                MODULE.WELCOME_NOTICE_STATE_FILE = original_file

    def test_notice_state_ignores_non_dict_json(self) -> None:
        with TemporaryDirectory() as temp_dir:
            original_file = MODULE.WELCOME_NOTICE_STATE_FILE
            try:
                MODULE.WELCOME_NOTICE_STATE_FILE = Path(temp_dir) / "notice_state.json"
                MODULE.WELCOME_NOTICE_STATE_FILE.write_text("[1, 2, 3]", encoding="utf-8")
                self.assertTrue(asyncio.run(MODULE._is_notice_enabled("group-d", "welcome")))
            finally:
                MODULE.WELCOME_NOTICE_STATE_FILE = original_file

    def test_random_welcome_meme_reads_gallery_and_falls_back_when_empty(self) -> None:
        with TemporaryDirectory() as temp_dir:
            original_dir = MODULE.WELCOME_MEME_DIR
            try:
                MODULE.WELCOME_MEME_DIR = Path(temp_dir)
                self.assertIsNone(asyncio.run(MODULE._random_welcome_meme()))
                folder = Path(temp_dir) / "welcome"
                folder.mkdir()
                expected = b"fake-image"
                (folder / "welcome1.webp").write_bytes(expected)
                self.assertEqual(
                    asyncio.run(MODULE._random_welcome_meme()),
                    expected,
                )
            finally:
                MODULE.WELCOME_MEME_DIR = original_dir

    def test_random_leave_meme_uses_separate_gallery(self) -> None:
        with TemporaryDirectory() as temp_dir:
            original_dir = MODULE.LEAVE_MEME_DIR
            try:
                MODULE.LEAVE_MEME_DIR = Path(temp_dir)
                (Path(temp_dir) / "leave1.gif").write_bytes(b"leave-image")
                self.assertEqual(
                    asyncio.run(MODULE._random_leave_meme()),
                    b"leave-image",
                )
            finally:
                MODULE.LEAVE_MEME_DIR = original_dir


if __name__ == "__main__":
    unittest.main()
