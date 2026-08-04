from __future__ import annotations

import asyncio
import importlib.util
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
import unittest

from PIL import Image


MODULE_PATH = Path(__file__).resolve().parents[1] / "__init__.py"
SPEC = importlib.util.spec_from_file_location("amia_welcome_release010", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("unable to load welcome plugin")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class Release010WelcomeTests(unittest.TestCase):
    def test_member_cq_preserves_virtual_string_id(self) -> None:
        event = SimpleNamespace(group_id="group-r010", user_id="user-openid-r010")
        value = MODULE._member_cq(event, "add")
        self.assertEqual(value, "[CQ:member,type=add,group_id=group-r010,user_id=user-openid-r010]")

    def test_outbound_message_uses_native_segments_for_virtual_ids(self) -> None:
        event = SimpleNamespace(
            notice_type="group_increase",
            group_id="group-r010",
            user_id="user-openid-r010",
        )
        message = MODULE._build_message(
            event,
            "测试成员",
            "https://example.test/avatar.png",
        )
        self.assertEqual([segment.type for segment in message], ["at", "text"])
        self.assertEqual(message[0].data["qq"], "user-openid-r010")
        self.assertNotIn("[CQ:", message.extract_plain_text())
        self.assertNotIn("主人", message.extract_plain_text())

    def test_new_member_message_uses_random_meme_before_native_mention(self) -> None:
        event = SimpleNamespace(
            notice_type="group_increase",
            group_id="group-r010",
            user_id="user-openid-r010",
        )
        message = MODULE._build_message(
            event,
            "测试成员",
            "https://example.test/avatar.png",
            meme=b"fake-image",
        )

        self.assertEqual([segment.type for segment in message], ["image", "at", "text"])
        self.assertEqual(message[1].data["qq"], "user-openid-r010")
        self.assertNotIn("主人", message.extract_plain_text())

    def test_markdown_message_contains_image_and_at_payload(self) -> None:
        event = SimpleNamespace(
            notice_type="group_increase",
            group_id="group-r010",
            user_id="user-openid-r010",
        )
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

    def test_markdown_image_size_preserves_aspect_ratio(self) -> None:
        buffer = BytesIO()
        Image.new("RGB", (1600, 800), "white").save(buffer, format="PNG")

        self.assertEqual(MODULE._markdown_image_size(buffer.getvalue()), "#320px #160px")

    def test_gif_keeps_native_image_and_markdown_notice(self) -> None:
        self.assertTrue(MODULE._is_gif(b"GIF89a-rest-of-animation"))
        self.assertFalse(MODULE._is_gif(b"RIFF-webp-image"))

        event = SimpleNamespace(
            notice_type="group_increase",
            group_id="group-r010",
            user_id="user-openid-r010",
        )
        message = MODULE._build_gif_markdown_message(
            event,
            "检测到高能反应！",
            b"GIF89a-rest-of-animation",
        )
        self.assertEqual([segment.type for segment in message], ["image", "markdown"])
        content = message[1].data["data"]["markdown"]["content"]
        self.assertIn("[CQ:at,qq=user-openid-r010]", content)
        self.assertIn("检测到高能反应", content)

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
