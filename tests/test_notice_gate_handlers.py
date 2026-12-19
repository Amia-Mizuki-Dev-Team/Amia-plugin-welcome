"""Handler-level offline tests: state gate on the send path, interaction
callback handling, and text toggle commands. Uses the same importlib
standalone-loading pattern as test_release010_message.py; no running
nonebot instance is required (handlers are plain async functions)."""
from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest import mock

from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message


MODULE_PATH = Path(__file__).resolve().parents[1] / "__init__.py"
SPEC = importlib.util.spec_from_file_location("amia_welcome_notice_gate", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("unable to load welcome plugin")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class _MockBot:
    """Records calls; emulates the OneBot v11 adapter surface the handlers use."""

    def __init__(self, member_info=None, fail_member_query=False):
        self.member_info = member_info if member_info is not None else {}
        self.fail_member_query = fail_member_query
        self.member_calls = []
        self.call_api_calls = []
        self.sent = []

    async def get_group_member_info(self, **kwargs):
        self.member_calls.append(kwargs)
        if self.fail_member_query:
            raise RuntimeError("member query failed")
        return self.member_info

    async def call_api(self, api, **kwargs):
        self.call_api_calls.append((api, kwargs))
        return {"message": "https://q1.qlogo.cn/avatar-fallback"}

    async def send_group_msg(self, **kwargs):
        self.sent.append(kwargs)


def _interaction_event(button_data, group_id=888001, user_id=999001):
    return SimpleNamespace(
        notice_type="interaction",
        group_id=group_id,
        user_id=user_id,
        data={"id": "btn-1", "data": {"resolved": {"button_data": button_data}}},
    )


def _group_message_event(text: str, role="admin", group_id=234567) -> GroupMessageEvent:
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
        sender={"role": role},
        group_id=group_id,
    )


class _StateFileTestCase(unittest.TestCase):
    """Redirects the state file and meme gallery into a temp directory."""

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
        # 每用例新建事件循环（asyncio.run）：模块级 Lock 一旦在有排队 waiter 时
        # 绑定过某个 loop，后续用例跨 loop acquire 会抛 RuntimeError。生产部署
        # 只有一个宿主 loop，这里逐用例重建锁即可隔离该测试基建差异。
        MODULE._notice_state_lock = asyncio.Lock()

    def tearDown(self) -> None:
        (
            MODULE.WELCOME_NOTICE_STATE_FILE,
            MODULE.WELCOME_MEME_DIR,
            MODULE.LEAVE_MEME_DIR,
            MODULE._notice_state_lock,
        ) = self._originals
        self._tmp.cleanup()


class RobustnessTests(_StateFileTestCase):
    def test_notice_enabled_in_state_treats_malformed_entries_as_enabled(self) -> None:
        # 表驱动：任何结构异常/非布尔值都按默认开启处理
        cases = [
            ({}, "missing-group"),
            ({"g": "on"}, "g"),              # 群状态不是 dict
            ({"g": {"welcome": "false"}}, "g"),  # 字符串不是布尔
            ({"g": {"welcome": 0}}, "g"),    # 整数不是布尔（不用真值判断）
            ({"g": {"welcome": None}}, "g"),
            ({"g": {"leave": True}}, "g"),   # kind 键缺失
        ]
        for state, group_id in cases:
            with self.subTest(state=state, group=group_id):
                self.assertTrue(MODULE._notice_enabled_in_state(state, group_id, "welcome"))
        # 正常布尔值按存储值返回
        self.assertFalse(
            MODULE._notice_enabled_in_state({"g": {"welcome": False}}, "g", "welcome")
        )
        self.assertTrue(
            MODULE._notice_enabled_in_state({"g": {"welcome": True}}, "g", "welcome")
        )

    def test_extract_button_action_rejects_malformed_nested_structures(self) -> None:
        cases = [
            ["not", "a", "dict"],          # 顶层是列表
            "interaction-string",
            42,
            {"data": None},
            {"data": "not-a-dict"},
            {"data": {"resolved": None}},
            {"data": {"resolved": "not-a-dict"}},
            {"data": {"resolved": {}}},                      # 缺 button_data
            {"data": {"resolved": {"button_data": None}}},   # 空值
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.assertIsNone(MODULE._extract_button_action(payload))

    def test_save_notice_state_write_failure_does_not_raise(self) -> None:
        # 父路径被一个同名普通文件占用 → mkdir 抛 OSError → 必须被吞掉
        blocker = Path(self._tmp.name) / "blocker"
        blocker.write_text("i-am-a-file", encoding="utf-8")
        MODULE.WELCOME_NOTICE_STATE_FILE = blocker / "notice_state.json"
        try:
            asyncio.run(MODULE._set_notice_enabled("g-write-fail", "welcome", False))
        except OSError as exc:
            self.fail(f"write failure leaked an exception: {exc!r}")
        # 写失败 → 状态未持久化 → 查询仍按默认开启
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled("g-write-fail", "welcome")))

    def test_save_notice_state_leaves_no_tmp_file_behind(self) -> None:
        asyncio.run(MODULE._set_notice_enabled("g-tmp", "welcome", False))
        leftovers = list(Path(self._tmp.name).glob("*.tmp"))
        self.assertEqual(leftovers, [])

    def test_set_notice_enabled_serializes_concurrent_read_modify_write(self) -> None:
        # Lock 修复回归守卫：读-改-写整体串行，并发更新不得互相覆盖（后写丢先写）
        groups = [f"g{i}" for i in range(8)]

        async def _run_all() -> None:
            await asyncio.gather(
                *(MODULE._set_notice_enabled(g, "welcome", False) for g in groups)
            )

        asyncio.run(_run_all())
        raw = json.loads(MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(sorted(raw), sorted(groups))
        for group in groups:
            self.assertEqual(raw[group], {"welcome": False})
        self.assertEqual(list(Path(self._tmp.name).glob("*.tmp")), [])

    def test_write_failure_after_tmp_creation_leaves_no_residue(self) -> None:
        # 唯一临时文件名修复的清理分支：os.replace 失败后 tmp 必须被回收
        state_path = Path(self._tmp.name) / "notice_state.json"
        with mock.patch.object(
            MODULE.os, "replace", side_effect=OSError("replace failed")
        ):
            asyncio.run(MODULE._set_notice_enabled("g-tmpfail", "welcome", False))
        self.assertEqual(list(Path(self._tmp.name).glob("*.tmp")), [])
        self.assertFalse(state_path.exists())

    def test_corrupted_state_blocks_write_other_groups_bytes_unchanged(self) -> None:
        # M1：读失败绝不折成 {} 回写——损坏文件上并发写，其他群状态字节原样保留
        MODULE.WELCOME_NOTICE_STATE_FILE.write_text(
            '{"999": {"welcome": false, "leave": false} BROKEN', encoding="utf-8"
        )
        before = MODULE.WELCOME_NOTICE_STATE_FILE.read_bytes()

        async def _concurrent_writes() -> None:
            await asyncio.gather(
                MODULE._set_notice_enabled(999, "welcome", True),
                MODULE._set_notice_enabled(888, "leave", False),
            )

        asyncio.run(_concurrent_writes())
        self.assertEqual(MODULE.WELCOME_NOTICE_STATE_FILE.read_bytes(), before)
        # 只读路径仍按默认回退（发送闸门不受损坏影响）
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(888, "welcome")))

    def test_non_dict_state_file_blocks_write(self) -> None:
        # JSON 合法但不是对象：写路径同样拒绝落盘
        MODULE.WELCOME_NOTICE_STATE_FILE.write_text("[1, 2]", encoding="utf-8")
        before = MODULE.WELCOME_NOTICE_STATE_FILE.read_bytes()
        asyncio.run(MODULE._set_notice_enabled(777, "welcome", False))
        self.assertEqual(MODULE.WELCOME_NOTICE_STATE_FILE.read_bytes(), before)

    def test_missing_file_first_write_still_creates_state(self) -> None:
        # FileNotFoundError 是合法空状态（新群默认全开），写路径正常建文件
        asyncio.run(MODULE._set_notice_enabled("fresh-g", "welcome", False))
        raw = json.loads(MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(raw, {"fresh-g": {"welcome": False}})

    def test_button_unavailable_state_replies_hint(self) -> None:
        MODULE.WELCOME_NOTICE_STATE_FILE.write_text("{broken", encoding="utf-8")
        bot = _MockBot(member_info={"role": "admin"})
        asyncio.run(
            MODULE.handle_interaction_notice(
                bot, _interaction_event(MODULE.TOGGLE_BUTTON_WELCOME_DATA)
            )
        )
        self.assertEqual(len(bot.sent), 1)
        self.assertIn("暂不可用", bot.sent[0]["message"].extract_plain_text())

    def test_command_unavailable_state_replies_hint(self) -> None:
        MODULE.WELCOME_NOTICE_STATE_FILE.write_text("{broken", encoding="utf-8")
        bot = _MockBot()
        asyncio.run(
            MODULE.handle_toggle_command(
                bot, _group_message_event("welcome 关 入群欢迎", group_id=234580)
            )
        )
        self.assertEqual(len(bot.sent), 1)
        text = bot.sent[0]["message"].extract_plain_text()
        self.assertIn("暂不可用", text)
        self.assertIn("重试", text)
        self.assertEqual(
            MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"), "{broken"
        )


class MemberNoticeGateTests(_StateFileTestCase):
    def test_gate_skips_send_and_profile_when_notice_disabled(self) -> None:
        asyncio.run(MODULE._set_notice_enabled(777001, "welcome", False))
        bot = _MockBot()
        event = SimpleNamespace(
            notice_type="group_increase", group_id=777001, user_id="user-gate"
        )
        asyncio.run(MODULE.handle_member_notice(bot, event))
        # 关闸后不得发送，也不得触发资料/头像查询（闸门在全部发送逻辑之前）
        self.assertEqual(bot.sent, [])
        self.assertEqual(bot.member_calls, [])
        self.assertEqual(bot.call_api_calls, [])

    def test_gate_sends_markdown_with_keyboard_when_enabled(self) -> None:
        bot = _MockBot()
        event = SimpleNamespace(
            notice_type="group_increase", group_id=777002, user_id="user-gate2"
        )
        asyncio.run(MODULE.handle_member_notice(bot, event))
        self.assertEqual(len(bot.sent), 1)
        # 修复⑤守卫：资料解析不应再触发 get_avatar/call_api 兜底头像查询
        self.assertEqual(bot.call_api_calls, [])
        message = bot.sent[0]["message"]
        self.assertIsInstance(message, Message)
        inner = message[0].data["data"]
        self.assertIn("markdown", inner)
        button = inner["keyboard"]["content"]["rows"][0]["buttons"][0]
        self.assertEqual(button["action"]["data"], MODULE.CLOSE_BUTTON_WELCOME_DATA)

    def test_gate_is_independent_per_kind(self) -> None:
        # 关闭退群不影响入群：退群事件被拦截、入群事件照发
        asyncio.run(MODULE._set_notice_enabled(777003, "leave", False))
        bot = _MockBot()
        asyncio.run(
            MODULE.handle_member_notice(
                bot,
                SimpleNamespace(
                    notice_type="group_decrease", group_id=777003, user_id="u1"
                ),
            )
        )
        self.assertEqual(bot.sent, [])
        asyncio.run(
            MODULE.handle_member_notice(
                bot,
                SimpleNamespace(
                    notice_type="group_increase", group_id=777003, user_id="u2"
                ),
            )
        )
        self.assertEqual(len(bot.sent), 1)


class InteractionRuleTests(unittest.TestCase):
    """表驱动：_is_interaction_notice 仅放行 interaction + (缺失|create) sub_type。"""

    def test_rule_accepts_only_interaction_notices_with_missing_or_create_sub_type(self) -> None:
        cases = [
            (SimpleNamespace(notice_type="interaction"), True),  # 桥接端缺失 sub_type → 放行
            (SimpleNamespace(notice_type="interaction", sub_type=None), True),
            (SimpleNamespace(notice_type="interaction", sub_type="create"), True),
            (SimpleNamespace(notice_type="interaction", sub_type="resolve"), False),
            (SimpleNamespace(notice_type="interaction", sub_type="ack"), False),
            (SimpleNamespace(notice_type="interaction", sub_type=""), False),
            (SimpleNamespace(notice_type="group_increase", sub_type="create"), False),
            (SimpleNamespace(notice_type="group_increase"), False),
            (SimpleNamespace(), False),  # 无 notice_type 属性
        ]
        for event, expected in cases:
            with self.subTest(
                notice_type=getattr(event, "notice_type", "<missing>"),
                sub_type=getattr(event, "sub_type", "<missing>"),
            ):
                self.assertEqual(MODULE._is_interaction_notice(event), expected)


class InteractionHandlerTests(_StateFileTestCase):
    def test_admin_callback_closes_notice_and_replies_card(self) -> None:
        bot = _MockBot(member_info={"role": "admin"})
        asyncio.run(
            MODULE.handle_interaction_notice(
                bot, _interaction_event(MODULE.CLOSE_BUTTON_WELCOME_DATA)
            )
        )
        self.assertFalse(asyncio.run(MODULE._is_notice_enabled(888001, "welcome")))
        self.assertEqual(len(bot.sent), 1)
        # M2：成功回包=重发最新状态卡，逐功能状态与按钮 label 同步刷新
        inner = bot.sent[0]["message"][0].data["data"]
        self.assertIn("入群欢迎：已关闭", inner["markdown"]["content"])
        buttons = inner["keyboard"]["content"]["rows"][0]["buttons"]
        self.assertEqual(
            [b["render_data"]["label"] for b in buttons],
            ["开启入群欢迎", "关闭退群提示"],
        )

    def test_non_admin_callback_is_rejected_with_text_reply(self) -> None:
        bot = _MockBot(member_info={"role": "member"})
        asyncio.run(
            MODULE.handle_interaction_notice(
                bot, _interaction_event(MODULE.CLOSE_BUTTON_LEAVE_DATA)
            )
        )
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(888001, "leave")))
        # 拒绝路径必须有文本回退提示（UX 审计 A5），且不得改状态
        self.assertEqual(len(bot.sent), 1)
        self.assertIn("仅群主或管理员", bot.sent[0]["message"].extract_plain_text())
        self.assertIn("退群", bot.sent[0]["message"].extract_plain_text())

    def test_admin_check_fails_closed_on_query_error(self) -> None:
        # m2：按钮入口查询异常改 fail-closed——拒绝操作并回权限说明+下一步
        bot = _MockBot(fail_member_query=True)
        asyncio.run(
            MODULE.handle_interaction_notice(
                bot, _interaction_event(MODULE.CLOSE_BUTTON_WELCOME_DATA)
            )
        )
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(888001, "welcome")))
        self.assertEqual(len(bot.sent), 1)
        text = bot.sent[0]["message"].extract_plain_text()
        self.assertIn("仅群主或管理员", text)
        self.assertIn("联系", text)

    def test_callback_is_idempotent_when_already_disabled(self) -> None:
        asyncio.run(MODULE._set_notice_enabled(888002, "welcome", False))
        bot = _MockBot(member_info={"role": "owner"})
        asyncio.run(
            MODULE.handle_interaction_notice(
                bot, _interaction_event(MODULE.CLOSE_BUTTON_WELCOME_DATA, group_id=888002)
            )
        )
        self.assertEqual(len(bot.sent), 1)
        self.assertIn("已经关闭，不用重复", bot.sent[0]["message"].extract_plain_text())
        # 幂等：状态文件内容保持原样，未被改写
        raw = json.loads(MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(raw, {"888002": {"welcome": False}})

    def test_unrelated_button_data_is_silently_ignored(self) -> None:
        bot = _MockBot(member_info={"role": "admin"})
        asyncio.run(MODULE.handle_interaction_notice(bot, _interaction_event("other:plugin:do")))
        self.assertEqual(bot.sent, [])
        self.assertEqual(bot.member_calls, [])

    def test_callback_missing_group_or_user_is_ignored(self) -> None:
        bot = _MockBot(member_info={"role": "admin"})
        event = _interaction_event(MODULE.CLOSE_BUTTON_WELCOME_DATA)
        event.group_id = None
        asyncio.run(MODULE.handle_interaction_notice(bot, event))
        no_user = _interaction_event(MODULE.CLOSE_BUTTON_WELCOME_DATA)
        no_user.user_id = None
        asyncio.run(MODULE.handle_interaction_notice(bot, no_user))
        self.assertEqual(bot.sent, [])
        self.assertEqual(asyncio.run(MODULE._is_notice_enabled(888001, "welcome")), True)


class ToggleCommandHandlerTests(_StateFileTestCase):
    def test_admin_can_disable_then_reenable_with_reply(self) -> None:
        bot = _MockBot()
        asyncio.run(MODULE.handle_toggle_command(bot, _group_message_event("关闭入群通知")))
        self.assertFalse(asyncio.run(MODULE._is_notice_enabled(234567, "welcome")))
        self.assertIn("已关闭", bot.sent[-1]["message"].extract_plain_text())

        asyncio.run(MODULE.handle_toggle_command(bot, _group_message_event("开启入群通知")))
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(234567, "welcome")))
        self.assertIn("已开启", bot.sent[-1]["message"].extract_plain_text())

    def test_non_admin_command_is_rejected_with_reply(self) -> None:
        bot = _MockBot()
        asyncio.run(
            MODULE.handle_toggle_command(bot, _group_message_event("关闭入群通知", role="member"))
        )
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(234567, "welcome")))
        # 拒绝不静默：给出权限说明与下一步（找管理员执行）
        self.assertEqual(len(bot.sent), 1)
        text = bot.sent[0]["message"].extract_plain_text()
        self.assertIn("仅群主或管理员", text)
        self.assertIn("联系", text)

    def test_command_role_falls_back_to_member_info(self) -> None:
        # sender.role 缺失时回退 get_group_member_info
        bot = _MockBot(member_info={"role": "owner"})
        event = _group_message_event("关闭退群通知", role="unknown", group_id=234501)
        asyncio.run(MODULE.handle_toggle_command(bot, event))
        self.assertFalse(asyncio.run(MODULE._is_notice_enabled(234501, "leave")))
        # 回退查询仍拿不到角色 → 拒绝并回文本（独立群号，避免前一子用例的状态干扰）
        bot2 = _MockBot(fail_member_query=True)
        asyncio.run(
            MODULE.handle_toggle_command(
                bot2, _group_message_event("关闭退群通知", role="unknown", group_id=234502)
            )
        )
        self.assertTrue(asyncio.run(MODULE._is_notice_enabled(234502, "leave")))
        self.assertEqual(len(bot2.sent), 1)
        self.assertIn("仅群主或管理员", bot2.sent[0]["message"].extract_plain_text())

    def test_command_is_idempotent_when_state_already_matches(self) -> None:
        asyncio.run(MODULE._set_notice_enabled(234567, "welcome", False))
        bot = _MockBot()
        asyncio.run(MODULE.handle_toggle_command(bot, _group_message_event("关闭入群通知")))
        self.assertEqual(len(bot.sent), 1)
        self.assertIn("已经关闭，不用重复设置", bot.sent[0]["message"].extract_plain_text())
        raw = json.loads(MODULE.WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
        self.assertEqual(raw, {"234567": {"welcome": False}})

    def test_toggle_rule_rejects_embedded_and_fragmented_text(self) -> None:
        cases = [
            "请关闭入群通知",        # 嵌入在更长文本中
            "关闭入群通知谢谢",      # 带尾随文字
            "关闭 入群通知",         # 中间夹空格
            " ",                     # 纯空白
            "关闭退群通知。",        # 带句号
        ]
        for text in cases:
            with self.subTest(text=text):
                self.assertFalse(MODULE._is_toggle_command_rule(_group_message_event(text)))
        # 换行/首尾空白被 strip 后仍命中
        self.assertTrue(MODULE._is_toggle_command_rule(_group_message_event("\n开启入群通知\n")))


if __name__ == "__main__":
    unittest.main()
