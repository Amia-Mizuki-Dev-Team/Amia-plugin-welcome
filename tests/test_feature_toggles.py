"""分功能开关矩阵测试：welcome 命令族解析、管理员逐功能开/关、非管理员拒绝、
SU 不受限、旧全群布尔键迁移（读旧写新）、关后发送点静默、设置卡与切换按钮、
状态持久化重载。沿用 importlib 独立加载模式，无需运行中的 nonebot 实例。"""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "__init__.py"
SPEC = importlib.util.spec_from_file_location("amia_welcome_feature_toggles", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("unable to load welcome plugin")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message  # noqa: E402


class _MockBot:
    def __init__(self, member_info=None):
        self.member_info = member_info or {}
        self.member_calls = []
        self.sent = []

    async def get_group_member_info(self, **kwargs):
        self.member_calls.append(kwargs)
        return self.member_info

    async def send_group_msg(self, **kwargs):
        self.sent.append(kwargs)


def _group_message_event(text: str, role="admin", group_id=333001, user_id=123456):
    return GroupMessageEvent(
        time=0,
        self_id=10000,
        post_type="message",
        sub_type="normal",
        user_id=user_id,
        message_type="group",
        message_id=1,
        message=Message(text),
        raw_message=text,
        font=0,
        sender={"role": role},
        group_id=group_id,
    )


def _interaction_event(button_data, group_id=333002, user_id=123456):
    return SimpleNamespace(
        notice_type="interaction",
        group_id=group_id,
        user_id=user_id,
        data={"id": "btn-1", "data": {"resolved": {"button_data": button_data}}},
    )


def _as_admin_superuser(user_id="123456"):
    return mock.patch.object(
        MODULE,
        "get_driver",
        lambda: SimpleNamespace(config=SimpleNamespace(superusers={user_id})),
    )


class _StateFileTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self._originals = (
            MODULE.WELCOME_NOTICE_STATE_FILE,
            MODULE.WELCOME_MEME_DIR,
            MODULE.LEAVE_MEME_DIR,
            MODULE._notice_state_lock,
        )
        MODULE.WELCOME_NOTICE_STATE_FILE = Path(self._tmp.name) / "notice_state.json"
        MODULE.WELCOME_MEME_DIR = Path(self._tmp.name) / "welcome_memes"
        MODULE.LEAVE_MEME_DIR = Path(self._tmp.name) / "leave_memes"
        # 同 test_notice_gate_handlers：逐用例重建锁，避免模块级 Lock 绑定
        # 上一个 asyncio.run 的 loop 后跨用例报错。
        MODULE._notice_state_lock = asyncio.Lock()

    def tearDown(self) -> None:
        (
            MODULE.WELCOME_NOTICE_STATE_FILE,
            MODULE.WELCOME_MEME_DIR,
            MODULE.LEAVE_MEME_DIR,
            MODULE._notice_state_lock,
        ) = self._originals
        self._tmp.cleanup()


class WelcomeCommandParseTests(unittest.TestCase):
    def test_parses_settings_and_state_commands(self) -> None:
        cases = [
            ("welcome 设置", ("settings",)),
            ("Welcome  设置  ", ("settings",)),          # 大小写不敏感、多空格
            ("welcome设置", ("settings",)),              # 前缀后无空格
            ("welcome 开 入群欢迎", ("set", "welcome", True)),
            ("welcome 关 入群欢迎", ("set", "welcome", False)),
            ("welcome 开 退群提示", ("set", "leave", True)),
            ("welcome 关 退群提示", ("set", "leave", False)),
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(MODULE._parse_welcome_command(text), expected)

    def test_does_not_hijack_ordinary_chat(self) -> None:
        cases = [
            "welcome",                    # 裸前缀不得命中（普通聊天词）
            "welcome back",               # 英文寒暄
            "欢迎大家",
            "welcome 设置 多余",           # 参数多余
            "welcome 开 入群通知",         # 旧全句别名不在新命令族
            "welcome 打开 入群欢迎",       # 状态词必须是 开/关
            "welcome 开",                  # 缺功能名
            "",
            "先welcome 设置一下",          # 前缀不在开头
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertIsNone(MODULE._parse_welcome_command(text))

    def test_rule_matches_family_but_not_chat(self) -> None:
        self.assertTrue(
            MODULE._is_toggle_command_rule(_group_message_event("welcome 设置"))
        )
        self.assertTrue(
            MODULE._is_toggle_command_rule(_group_message_event("welcome 关 退群提示"))
        )
        self.assertFalse(
            MODULE._is_toggle_command_rule(_group_message_event("welcome to the group"))
        )
        self.assertFalse(MODULE._is_toggle_command_rule(_group_message_event("欢迎欢迎")))


class TextToggleMatrixTests(_StateFileTestCase):
    def test_admin_can_toggle_each_feature_independently(self) -> None:
        bot = _MockBot()
        for text, kind, expected in [
            ("welcome 关 入群欢迎", "welcome", False),
            ("welcome 关 退群提示", "leave", False),
            ("welcome 开 入群欢迎", "welcome", True),
        ]:
            with self.subTest(text=text):
                asyncio.run(MODULE.handle_toggle_command(bot, _group_message_event(text)))
                self.assertEqual(
                    asyncio.run(MODULE._is_notice_enabled(333001, kind)), expected
                )
                self.assertIn("已" + ("开启" if expected else "关闭"),
                              bot.sent[-1]["message"].extract_plain_text())
        # 退群提示保持关闭：逐功能互不影响
        self.assertFalse(asyncio.run(MODULE._is_notice_enabled(333001, "leave")))
        # 持久化重载：直接读状态文件核对
        raw = json.loads(MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(raw, {"333001": {"welcome": True, "leave": False}})

    def test_idempotent_reply_does_not_rewrite(self) -> None:
        asyncio.run(MODULE._set_notice_enabled(333003, "welcome", False))
        bot = _MockBot()
        asyncio.run(
            MODULE.handle_toggle_command(bot, _group_message_event("welcome 关 入群欢迎", group_id=333003))
        )
        self.assertIn("已经关闭，不用重复设置", bot.sent[0]["message"].extract_plain_text())
        raw = json.loads(MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(raw, {"333003": {"welcome": False}})

    def test_command_success_reply_carries_next_step(self) -> None:
        # 开关交互文案=直陈结果+下一步：成功回包必须带反向 welcome 命令
        bot = _MockBot()
        asyncio.run(
            MODULE.handle_toggle_command(
                bot, _group_message_event("welcome 关 入群欢迎", group_id=333013)
            )
        )
        text = bot.sent[0]["message"].extract_plain_text()
        self.assertIn("已关闭本群入群欢迎", text)
        self.assertIn("发送「welcome 开 入群欢迎」可重新开启", text)
        asyncio.run(
            MODULE.handle_toggle_command(
                bot, _group_message_event("welcome 开 入群欢迎", group_id=333013)
            )
        )
        text = bot.sent[-1]["message"].extract_plain_text()
        self.assertIn("已开启本群入群欢迎", text)
        self.assertIn("发送「welcome 关 入群欢迎」可重新关闭", text)

    def test_non_admin_rejected_with_next_step(self) -> None:
        bot = _MockBot()
        asyncio.run(
            MODULE.handle_toggle_command(bot, _group_message_event("welcome 关 入群欢迎", role="member"))
        )
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(333001, "welcome")))
        text = bot.sent[0]["message"].extract_plain_text()
        self.assertIn("仅群主或管理员", text)
        self.assertIn("联系", text)
        bot2 = _MockBot()
        asyncio.run(
            MODULE.handle_toggle_command(bot2, _group_message_event("welcome 设置", role="member"))
        )
        self.assertEqual(len(bot2.sent), 1)
        self.assertIn("仅群主或管理员", bot2.sent[0]["message"].extract_plain_text())

    def test_superuser_bypasses_group_role(self) -> None:
        with _as_admin_superuser():
            bot = _MockBot()  # member_info 为空 dict：普通成员查询拿不到管理员角色
            asyncio.run(
                MODULE.handle_toggle_command(
                    bot, _group_message_event("welcome 关 入群欢迎", role="member")
                )
            )
            self.assertFalse(asyncio.run(MODULE._is_notice_enabled(333001, "welcome")))
            self.assertIn("已关闭", bot.sent[0]["message"].extract_plain_text())


class SettingsCardTests(_StateFileTestCase):
    def _settings_message(self, group_id=333004, pre=None):
        for kind, value in (pre or {}).items():
            asyncio.run(MODULE._set_notice_enabled(group_id, kind, value))
        bot = _MockBot()
        asyncio.run(
            MODULE.handle_toggle_command(
                bot, _group_message_event("welcome 设置", group_id=group_id)
            )
        )
        self.assertEqual(len(bot.sent), 1)
        message = bot.sent[0]["message"]
        self.assertIsInstance(message, Message)
        return message[0].data["data"]

    def test_card_lists_states_and_toggle_buttons(self) -> None:
        inner = self._settings_message(pre={"leave": False})
        markdown = inner["markdown"]["content"]
        self.assertIn("入群欢迎：已开启", markdown)
        self.assertIn("退群提示：已关闭", markdown)
        buttons = inner["keyboard"]["content"]["rows"][0]["buttons"]
        self.assertEqual(len(buttons), 2)
        labels = [b["render_data"]["label"] for b in buttons]
        # label 动词开头、≤10 字符，且展示的是点击后的动作
        self.assertEqual(labels, ["关闭入群欢迎", "开启退群提示"])
        for button in buttons:
            self.assertLessEqual(len(button["render_data"]["label"]), 10)
            self.assertEqual(button["action"]["type"], 1)
            self.assertEqual(button["action"]["permission"]["type"], 1)
            self.assertTrue(button["action"]["data"].startswith("amia_welcome:toggle:"))
        datas = [b["action"]["data"] for b in buttons]
        self.assertEqual(datas, [MODULE.TOGGLE_BUTTON_WELCOME_DATA, MODULE.TOGGLE_BUTTON_LEAVE_DATA])

    def test_card_to_new_group_defaults_all_enabled(self) -> None:
        inner = self._settings_message(group_id=333999, pre={})
        self.assertIn("入群欢迎：已开启", inner["markdown"]["content"])
        self.assertIn("退群提示：已开启", inner["markdown"]["content"])


class InteractionToggleTests(_StateFileTestCase):
    def test_settings_button_flips_state_and_resends_card(self) -> None:
        asyncio.run(MODULE._set_notice_enabled(333005, "welcome", False))
        bot = _MockBot(member_info={"role": "owner"})
        asyncio.run(
            MODULE.handle_interaction_notice(
                bot, _interaction_event(MODULE.TOGGLE_BUTTON_WELCOME_DATA, group_id=333005)
            )
        )
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(333005, "welcome")))
        # M2：回包是新卡，label 与最新 state 一致（已开启 → 提供「关闭」动作）
        inner = bot.sent[0]["message"][0].data["data"]
        self.assertIn("入群欢迎：已开启", inner["markdown"]["content"])
        buttons = inner["keyboard"]["content"]["rows"][0]["buttons"]
        self.assertEqual(
            [b["render_data"]["label"] for b in buttons],
            ["关闭入群欢迎", "关闭退群提示"],
        )

    def test_concurrent_double_click_flips_are_serialized(self) -> None:
        # m1：读-算-写整体持锁——同刻双点击顺序翻转（开→关→开），不丢翻转
        async def _click_twice():
            bots = [_MockBot(member_info={"role": "admin"}) for _ in range(2)]
            await asyncio.gather(
                *(
                    MODULE.handle_interaction_notice(
                        bot,
                        _interaction_event(
                            MODULE.TOGGLE_BUTTON_WELCOME_DATA, group_id=333015
                        ),
                    )
                    for bot in bots
                )
            )
            return bots

        bots = asyncio.run(_click_twice())
        # 两次 flip 都生效：最终回到开启（丢失任一次则为关闭）
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(333015, "welcome")))
        raw = json.loads(MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(raw, {"333015": {"welcome": True}})
        for bot in bots:
            self.assertEqual(len(bot.sent), 1)

    def test_close_button_still_forces_off(self) -> None:
        bot = _MockBot(member_info={"role": "admin"})
        asyncio.run(
            MODULE.handle_interaction_notice(
                bot, _interaction_event(MODULE.CLOSE_BUTTON_LEAVE_DATA, group_id=333006)
            )
        )
        self.assertFalse(asyncio.run(MODULE._is_notice_enabled(333006, "leave")))
        # 通知卡关闭钮成功路径同样回包最新状态卡（M2）
        inner = bot.sent[0]["message"][0].data["data"]
        self.assertIn("退群提示：已关闭", inner["markdown"]["content"])
        buttons = inner["keyboard"]["content"]["rows"][0]["buttons"]
        self.assertEqual(
            [b["render_data"]["label"] for b in buttons],
            ["关闭入群欢迎", "开启退群提示"],
        )

    def test_toggle_button_non_admin_rejected(self) -> None:
        bot = _MockBot(member_info={"role": "member"})
        asyncio.run(
            MODULE.handle_interaction_notice(
                bot, _interaction_event(MODULE.TOGGLE_BUTTON_LEAVE_DATA, group_id=333007)
            )
        )
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(333007, "leave")))
        self.assertIn("仅群主或管理员", bot.sent[0]["message"].extract_plain_text())

    def test_toggle_button_superuser_allowed(self) -> None:
        with _as_admin_superuser("123456"):
            bot = _MockBot()
            asyncio.run(
                MODULE.handle_interaction_notice(
                    bot,
                    _interaction_event(
                        MODULE.TOGGLE_BUTTON_WELCOME_DATA, group_id=333008, user_id=123456
                    ),
                )
            )
            self.assertFalse(asyncio.run(MODULE._is_notice_enabled(333008, "welcome")))
            # SU 走短路，不再发起成员角色查询
            self.assertEqual(bot.member_calls, [])


class LegacyMigrationTests(_StateFileTestCase):
    def test_legacy_group_bool_read_as_all_features(self) -> None:
        cases = [
            ({"g": False}, "welcome", False),
            ({"g": False}, "leave", False),
            ({"g": True}, "welcome", True),
            ({"g": True}, "leave", True),
            ({"g": "on"}, "welcome", True),        # 非布尔杂值仍按默认开启
            ({}, "welcome", True),                 # 未迁移群=默认全开
        ]
        for state, kind, expected in cases:
            with self.subTest(state=state, kind=kind):
                self.assertEqual(
                    MODULE._notice_enabled_in_state(state, "g", kind), expected
                )

    def test_write_expands_legacy_bool_to_feature_keys(self) -> None:
        MODULE.WELCOME_NOTICE_STATE_FILE.write_text(
            json.dumps({"333010": False, "333011": True}), encoding="utf-8"
        )
        asyncio.run(MODULE._set_notice_enabled(333010, "welcome", True))
        raw = json.loads(MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
        # 读旧写新：旧整群 False 展开为两键，被触碰的 welcome 变 True，leave 保持 False
        self.assertEqual(raw["333010"], {"welcome": True, "leave": False})
        # 未触碰的群保持旧格式（惰性迁移，不做全量重写）
        self.assertEqual(raw["333011"], True)
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(333011, "welcome")))
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(333011, "leave")))

    def test_legacy_disabled_group_silent_at_send_point(self) -> None:
        MODULE.WELCOME_NOTICE_STATE_FILE.write_text(
            json.dumps({"333012": False}), encoding="utf-8"
        )
        bot = _MockBot()
        for notice_type in ("group_increase", "group_decrease"):
            with self.subTest(notice_type=notice_type):
                asyncio.run(
                    MODULE.handle_member_notice(
                        bot,
                        SimpleNamespace(
                            notice_type=notice_type,
                            group_id=333012,
                            user_id="u-legacy",
                        ),
                    )
                )
        # 关后静默：不发送、不查询资料、不回执
        self.assertEqual(bot.sent, [])


if __name__ == "__main__":
    unittest.main()
