import logging
import asyncio
import base64
import json
import os
import random
import uuid
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image

from nonebot import get_driver, on_message, on_notice
from nonebot.adapters import Event
from nonebot.plugin import PluginMetadata
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupDecreaseNoticeEvent,
    GroupIncreaseNoticeEvent,
    GroupMessageEvent,
    Message,
    MessageSegment,
)

logger = logging.getLogger("nonebot.plugin.member_notice")

# Phase B 显式遥测（Amia-plugin-Summary 设计 B6 统一代码段）：只 require 人人都
# 依赖的 amia_core，不新增对 Summary 的 require 边；三档加载与 maimaidx 仓同构，
# 离线单测里三档全失败时 core 为 None，上报自然 no-op。
try:
    from nonebot import require

    core = require("amia_core")
except Exception:  # noqa: BLE001 - 任何加载失败都只是「没有遥测」
    try:
        from src.plugins import amia_core as core  # type: ignore[no-redef]
    except Exception:  # noqa: BLE001
        try:
            import amia_core as core  # type: ignore[no-redef]
        except Exception:  # noqa: BLE001
            core = None  # type: ignore[assignment]

SU_PLUGIN_ID = "Amia-plugin-welcome"
"""上报归属插件 id = nonebot 目录插件名（与 hook 路线口径同键，su 总览可对齐）。"""


async def _su_record(
    feature: str,
    *,
    delta: int = 1,
    trigger_user: object = None,
    trigger_group: object = None,
) -> None:
    """登记一次遥测计数；Provider 缺失/异常一律静默降级，绝不影响通知业务。"""
    try:
        if core is None:
            return
        provider = core.registry.get_stats_provider("summary")
        if provider is None:
            return
        await core.call_provider_safe(
            provider.record,
            feature=feature,
            plugin=SU_PLUGIN_ID,
            delta=delta,
            source="explicit",
            trigger_user=None if trigger_user is None else str(trigger_user),
            trigger_group=None if trigger_group is None else str(trigger_group),
        )
    except Exception as exc:  # noqa: BLE001 - 遥测失败绝不冒泡进业务
        logger.debug("[su] 遥测上报失败（忽略）: feature=%r err=%r", feature, exc)


# Plan06 变更A/B6：本仓原无 __plugin_meta__，新增并按批次表登记 4 个文本开关命令
# （TOGGLE_COMMANDS，__init__.py:68-73 实扫；按钮关闭走 notice 回调不属命令面）。
__plugin_meta__ = PluginMetadata(
    name="群成员进出通知",
    description="入群欢迎与退群提醒，按功能粒度开关，支持设置卡按钮与文本命令",
    usage="welcome 设置 / welcome 开|关 入群欢迎|退群提示 / 开启入群通知 / 关闭入群通知 / 开启退群通知 / 关闭退群通知",
    type="application",
    supported_adapters={"~onebot.v11"},
    extra={
        "menu_meta": {
            "family": "amia",
            "group": "群管理",
            "order": 60,
        },
        "menu_data": [
            {
                "func": "群成员通知开关",
                "trigger_method": "指令",
                "trigger_condition": "welcome 设置 / welcome 开|关 入群欢迎|退群提示 / 开启入群通知 / 关闭入群通知 / 开启退群通知 / 关闭退群通知",
                "brief_des": "按功能开关本群的入群欢迎与退群提示",
                "detail_des": "「welcome 设置」打开状态卡，每个功能一枚切换按钮；「welcome 开|关 功能名」直接切换；旧四条全句命令与通知卡片上的关闭按钮继续生效。仅群主/管理员（SU 除外）可操作",
                "human": "发「welcome 设置」开切换卡，「welcome 关 入群欢迎」直切",
                "emoji": "📣"
            },
        ],
    },
)

WELCOME_MEME_DIR = Path(
    os.getenv(
        "WELCOME_MEME_DIR",
        str(Path(__file__).resolve().parent / "welcome_memes"),
    )
).expanduser()
LEAVE_MEME_DIR = Path(
    os.getenv(
        "LEAVE_MEME_DIR",
        str(Path(__file__).resolve().parent / "leave_memes"),
    )
).expanduser()
WELCOME_MEME_SUFFIXES = {".webp", ".gif", ".jpg", ".jpeg", ".png"}
WELCOME_IMAGE_UPLOAD_URL = os.getenv(
    "GENSOKYO_IMAGE_UPLOAD_URL",
    "http://127.0.0.1:15630/uploadpicv2",
).strip()
# 群级通知开关状态文件（JSON：{"<str(group_id)>": {"welcome": true, "leave": true}}）
WELCOME_NOTICE_STATE_FILE = Path(
    os.getenv(
        "WELCOME_NOTICE_STATE_FILE",
        str(Path(__file__).resolve().parent / "notice_state.json"),
    )
).expanduser()

# ================= ⌨️ 内联键盘按钮与开关命令 =================

# 官方群聊回调按钮：点击后经 Gensokyo 桥接为 notice_type="interaction" 的
# notice 事件，按钮 data 原样出现在 data["data"]["resolved"]["button_data"]。
CLOSE_BUTTON_WELCOME_ID = "close-welcome-notice"
CLOSE_BUTTON_LEAVE_ID = "close-leave-notice"
CLOSE_BUTTON_WELCOME_DATA = "amia_welcome:close:welcome"
CLOSE_BUTTON_LEAVE_DATA = "amia_welcome:close:leave"
# 设置卡上的切换按钮（与通知卡上的单向关闭按钮区分）
TOGGLE_BUTTON_WELCOME_ID = "toggle-welcome-feature"
TOGGLE_BUTTON_LEAVE_ID = "toggle-leave-feature"
TOGGLE_BUTTON_WELCOME_DATA = "amia_welcome:toggle:welcome"
TOGGLE_BUTTON_LEAVE_DATA = "amia_welcome:toggle:leave"
NOTICE_KIND_WELCOME = "welcome"
NOTICE_KIND_LEAVE = "leave"
# 全部功能种类（本插件的通知类型仅此两种；新增功能键时同步此表与标签）
NOTICE_KINDS = (NOTICE_KIND_WELCOME, NOTICE_KIND_LEAVE)
NOTICE_KIND_LABELS = {
    NOTICE_KIND_WELCOME: "入群欢迎",
    NOTICE_KIND_LEAVE: "退群提示",
}
# 按钮 data → (功能键, 动作)：close=置关（通知卡按钮），toggle=切换（设置卡按钮）
BUTTON_DATA_TO_ACTION = {
    CLOSE_BUTTON_WELCOME_DATA: (NOTICE_KIND_WELCOME, "close"),
    CLOSE_BUTTON_LEAVE_DATA: (NOTICE_KIND_LEAVE, "close"),
    TOGGLE_BUTTON_WELCOME_DATA: (NOTICE_KIND_WELCOME, "toggle"),
    TOGGLE_BUTTON_LEAVE_DATA: (NOTICE_KIND_LEAVE, "toggle"),
}

# 文本命令 → (通知类型, 目标状态)（旧全句命令，保持兼容）
TOGGLE_COMMANDS = {
    "关闭入群通知": (NOTICE_KIND_WELCOME, False),
    "关闭退群通知": (NOTICE_KIND_LEAVE, False),
    "开启入群通知": (NOTICE_KIND_WELCOME, True),
    "开启退群通知": (NOTICE_KIND_LEAVE, True),
}

# 新命令族：welcome 设置 / welcome 开|关 <功能名>
WELCOME_COMMAND_PREFIX = "welcome"
WELCOME_STATE_WORDS = {"开": True, "关": False}
WELCOME_FEATURE_ALIASES = {
    "入群欢迎": NOTICE_KIND_WELCOME,
    "退群提示": NOTICE_KIND_LEAVE,
}

# ================= ⚙️ 随机文案 =================

WELCOME_TEXTS = [
    "呀，又有新朋友来啦！欢迎加入，先找个舒服的位置坐下吧♪",
    "欢迎欢迎！这里没有那么多拘束，想聊天的时候就大胆发言吧☆",
    "检测到新的气息！看来群里又要热闹一点了呢。欢迎你♪",
    "啊，你来啦！瑞希已经记住你了，之后也要好好相处哦~",
    "欢迎加入这个小天地！如果觉得无聊，随时来找大家聊天吧。",
    "新朋友到站！请收下欢迎，今天也一起开心地玩吧✨",
    "哼哼，终于等到你了。欢迎进群，可不要一声不吭地溜走哦？",
    "欢迎光临！这里有很多有趣的事情，慢慢发现就好啦♪",
    "好耶，人数增加！欢迎你，希望这里能成为你喜欢的地方。",
    "新的相遇发生了呢。欢迎加入，之后请多多关照啦☆",
    "欢迎来到这里！不用紧张，大家都是很友善的……大概？",
    "捕捉到新成员！瑞希先送上一份欢迎，之后也要常来哦。",
]

LEAVE_TEXTS = [
    "啊……有人离开了呢。虽然有点寂寞，但还是祝你一路顺风吧♪",
    "欸？要离开了吗？希望下次见面的时候，我们还能继续聊天哦~",
    "少了一位朋友呢……留下来的大家，也要替他好好开心下去哦☆",
    "悄悄离开了吗？再见啦，什么时候想回来都可以哦。",
    "哎呀，这就走了吗？瑞希会记得这次相遇的，拜拜♪",
    "相遇和离别都是很平常的事呢。谢谢你来过，祝你接下来也顺利。",
    "检测到成员离开。路上小心，别忘了偶尔回来看看大家哦。",
    "今天先告别啦。希望你在别的地方，也能遇到让你开心的人☆",
    "群里少了一道声音呢……不过没关系，我们下次再见。",
    "再见啦！如果只是暂时离开，就把这里当成随时可以回来的地方吧♪",
    "离别的时间到了呢。谢谢你的陪伴，之后也要过得开心哦。",
    "欸嘿，先送你到这里。哪天再次相遇时，可要记得和瑞希打招呼哦~",
]


def _is_increase_notice(event: Event) -> bool:
    """按适配器事件类型或 notice_type 判断是否为入群通知。"""
    return isinstance(event, GroupIncreaseNoticeEvent) or getattr(
        event, "notice_type", ""
    ) == "group_increase"


def _is_interaction_notice(event: Event) -> bool:
    """匹配 Gensokyo 桥接的按钮回调 notice（未知类型落泛型事件，属性可读）。

    官方 interaction 事件的 sub_type 为 "create"（用户点击）；resolve/ack 等
    其他生命周期事件按 sub_type 过滤。桥接端缺失 sub_type 字段时保持放行，
    避免漏掉真实回调——按钮归属已由 _extract_button_action 严格过滤。
    """
    if getattr(event, "notice_type", "") != "interaction":
        return False
    sub_type = getattr(event, "sub_type", None)
    return sub_type is None or sub_type == "create"


def _is_toggle_command_text(text: str) -> str | None:
    """命中开关命令时返回规范化文本，否则返回 None。"""
    normalized = text.strip()
    return normalized if normalized in TOGGLE_COMMANDS else None


def _parse_welcome_command(text: str) -> tuple | None:
    """解析 welcome 命令族；非本族文本返回 None（不得劫持普通聊天）。

    返回形态：("settings",) / ("set", kind, enabled)。裸 "welcome" 或
    无法识别的参数组合一律不命中，避免 block=True 误吞群聊消息。
    """
    normalized = text.strip()
    if not normalized.lower().startswith(WELCOME_COMMAND_PREFIX):
        return None
    parts = normalized[len(WELCOME_COMMAND_PREFIX):].split()
    if parts == ["设置"]:
        return ("settings",)
    if len(parts) == 2 and parts[0] in WELCOME_STATE_WORDS:
        kind = WELCOME_FEATURE_ALIASES.get(parts[1])
        if kind is not None:
            return ("set", kind, WELCOME_STATE_WORDS[parts[0]])
    return None


def _is_toggle_command_rule(event: Event) -> bool:
    if not isinstance(event, GroupMessageEvent):
        return False
    text = event.get_plaintext()
    return _is_toggle_command_text(text) is not None or (
        _parse_welcome_command(text) is not None
    )


member_handler = on_notice(priority=1, block=False)
interaction_handler = on_notice(rule=_is_interaction_notice, priority=1, block=False)
toggle_handler = on_message(rule=_is_toggle_command_rule, priority=2, block=True)


async def _member_profile(bot: Bot, event) -> str:
    """Resolve the display name used by the welcome message."""
    # Release010 may expose a virtual/open-platform user id.  It is not safe
    # to coerce that identifier to an integer before calling the adapter.
    user_id = str(event.user_id)
    name = str(user_id)
    try:
        info = await bot.get_group_member_info(
            group_id=event.group_id,
            user_id=user_id,
            no_cache=False,
        )
        # Gensokyo 010 may return a generic group card (for example
        # ``主人``) even when the actual nickname is available.  Prefer the
        # nickname so the welcome text does not repeat a misleading role.
        name = info.get("nickname") or info.get("card") or name
    except Exception:
        # A member who has just left may no longer be queryable; fall back
        # to the raw user id as the display name.
        logger.debug("无法读取群成员资料: group=%s user=%s", event.group_id, user_id, exc_info=True)
    return name


def _member_notice_text(
    event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent,
) -> str:
    is_increase = _is_increase_notice(event)
    choices = WELCOME_TEXTS if is_increase else LEAVE_TEXTS
    return " " + random.choice(choices)


def _build_close_button(is_increase: bool) -> dict:
    """构造官方群聊回调按钮（label ≤10 字符，modal.content ≤40 字符）。"""
    if is_increase:
        button_id = CLOSE_BUTTON_WELCOME_ID
        label = "关闭入群通知"
        button_data = CLOSE_BUTTON_WELCOME_DATA
        modal_content = "确定关闭本群入群通知吗？"
    else:
        button_id = CLOSE_BUTTON_LEAVE_ID
        label = "关闭退群通知"
        button_data = CLOSE_BUTTON_LEAVE_DATA
        modal_content = "确定关闭本群退群通知吗？"
    return {
        "id": button_id,
        "render_data": {"label": label, "visited_label": "已关闭", "style": 0},
        "action": {
            "type": 1,  # 回调按钮，点击后桥接为 interaction notice
            "permission": {"type": 1},  # 仅群主/管理员可点（官方客户端强制执行）
            "data": button_data,
            "modal": {"content": modal_content},
        },
    }


def _build_keyboard(is_increase: bool) -> dict:
    return {"rows": [{"buttons": [_build_close_button(is_increase)]}]}


def _build_toggle_button(kind: str, enabled: bool) -> dict:
    """构造设置卡的切换按钮：label 为点击后执行的动作（动词开头，≤10 字符）。"""
    label = NOTICE_KIND_LABELS[kind]
    if kind == NOTICE_KIND_WELCOME:
        button_id = TOGGLE_BUTTON_WELCOME_ID
        button_data = TOGGLE_BUTTON_WELCOME_DATA
    else:
        button_id = TOGGLE_BUTTON_LEAVE_ID
        button_data = TOGGLE_BUTTON_LEAVE_DATA
    return {
        "id": button_id,
        "render_data": {"label": f"{'关闭' if enabled else '开启'}{label}", "style": 0},
        "action": {
            "type": 1,  # 回调按钮，点击后桥接为 interaction notice
            "permission": {"type": 1},  # 仅群主/管理员可点（官方客户端强制执行）
            "data": button_data,
            "modal": {"content": f"确定{'关闭' if enabled else '开启'}本群{label}吗？"},
        },
    }


def _build_settings_keyboard(state: dict, group_id) -> dict:
    buttons = [
        _build_toggle_button(
            kind, _notice_enabled_in_state(state, group_id, kind)
        )
        for kind in NOTICE_KINDS
    ]
    return {"rows": [{"buttons": buttons}]}


def _build_settings_message(state: dict, group_id) -> Message:
    """状态卡：逐功能列出当前开关 + 每功能一枚切换按钮，文案平实。"""
    lines = ["本群通知开关", ""]
    for kind in NOTICE_KINDS:
        enabled = _notice_enabled_in_state(state, group_id, kind)
        lines.append(f"- {NOTICE_KIND_LABELS[kind]}：{'已开启' if enabled else '已关闭'}")
    lines.append("")
    lines.append("点击按钮即切换当前状态，也可发送：")
    lines.append("welcome 开/关 入群欢迎；welcome 开/关 退群提示")
    return Message(
        _build_markdown_segment("\n".join(lines), _build_settings_keyboard(state, group_id))
    )


def _markdown_escape(text: str) -> str:
    for char in r"\`*_{}[]()#+-.!|>":
        text = text.replace(char, f"\\{char}")
    return text


def _build_markdown_segment(content: str, keyboard: dict | None = None) -> MessageSegment:
    # 键盘必须与 markdown 嵌在同一个段内：data.data 同时含 markdown 与 keyboard
    inner: dict = {"markdown": {"content": content}}
    if keyboard is not None:
        inner["keyboard"] = {"content": keyboard}
    return MessageSegment(type="markdown", data={"data": inner})


def _markdown_image_size(image_bytes: bytes) -> str:
    """Fit an image into the QQ card without changing its aspect ratio."""

    max_width, max_height = 320, 400
    try:
        with Image.open(BytesIO(image_bytes)) as image:
            source_width, source_height = image.size
        if source_width <= 0 or source_height <= 0:
            raise ValueError("invalid image dimensions")
        scale = min(
            max_width / source_width,
            max_height / source_height,
            1.0,
        )
        width = max(1, round(source_width * scale))
        height = max(1, round(source_height * scale))
        return f"#{width}px #{height}px"
    except Exception:
        # The upload endpoint has already accepted the bytes, but if the
        # local decoder cannot inspect them, use a square fallback rather
        # than applying the old portrait ratio to every image.
        return "#320px #320px"


def _is_gif(image_bytes: bytes) -> bool:
    return image_bytes[:6] in (b"GIF87a", b"GIF89a")


def _build_markdown_message(
    event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent,
    notice_text: str,
    image_url: str = "",
    image_size: str = "#320px #320px",
) -> Message:
    """Build the Gensokyo 010 Markdown notice message with inline keyboard."""

    user_id = str(event.user_id)
    content = f"[CQ:at,qq={user_id}]\n"
    if image_url:
        # Gensokyo 010's Markdown image renderer expects the size suffix;
        # without it the client falls back to displaying only the alt text.
        content += f"![欢迎表情包 {image_size}]({image_url})\n\n"
    content += f"> {_markdown_escape(notice_text.strip())}"
    content += "\n\n> 群主/管理员点击下方按钮，就能关掉这类通知"

    return Message(
        _build_markdown_segment(content, _build_keyboard(_is_increase_notice(event)))
    )


def _build_native_image_message(
    event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent,
    notice_text: str,
    image_bytes: bytes,
) -> Message:
    """Keep GIF animation (or an upload fallback) as a native image segment."""

    markdown = _build_markdown_message(event, notice_text)
    return Message([MessageSegment.image(file=image_bytes), *markdown])


async def _upload_welcome_image(image_bytes: bytes) -> str | None:
    """Upload a local welcome image so Markdown can reference a URL."""

    if not image_bytes or not WELCOME_IMAGE_UPLOAD_URL:
        return None
    try:
        encoded = base64.b64encode(image_bytes).decode("ascii")
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                WELCOME_IMAGE_UPLOAD_URL,
                data={"base64Image": encoded},
            )
        response.raise_for_status()
        payload = response.json()
        image_url = payload.get("url") if isinstance(payload, dict) else None
        if isinstance(image_url, str) and image_url.startswith(("http://", "https://")):
            return image_url
    except (httpx.HTTPError, ValueError):
        logger.debug("入群表情包 Markdown 上传失败", exc_info=True)
    return None


def _member_cq(event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent, member_type: str) -> str:
    """Build a member CQ segment without assuming numeric platform IDs."""

    return f"[CQ:member,type={member_type},group_id={event.group_id},user_id={str(event.user_id)}]"


def _notice_meme_files(directory: Path) -> list[Path]:
    """Find notice images in one dedicated gallery."""

    if not directory.is_dir():
        return []
    try:
        return [
            path
            for path in directory.rglob("*")
            if path.is_file()
            and path.suffix.lower() in WELCOME_MEME_SUFFIXES
            and path.stat().st_size > 0
        ]
    except OSError:
        logger.debug("无法读取入群表情包目录", exc_info=True)
    return []


async def _random_notice_meme(directory: Path) -> bytes | None:
    """Return one random notice image, or ``None`` when empty."""

    files = _notice_meme_files(directory)
    random.shuffle(files)
    for path in files[:5]:
        try:
            image = await asyncio.to_thread(path.read_bytes)
            if image:
                return image
        except OSError:
            logger.debug("无法读取成员通知表情包文件", exc_info=True)
    return None


def _welcome_meme_files() -> list[Path]:
    return _notice_meme_files(WELCOME_MEME_DIR)


async def _random_welcome_meme() -> bytes | None:
    return await _random_notice_meme(WELCOME_MEME_DIR)


async def _random_leave_meme() -> bytes | None:
    return await _random_notice_meme(LEAVE_MEME_DIR)


# ================= 🗂️ 群级通知开关状态 =================


def _notice_enabled_in_state(
    state: dict,
    group_id,
    kind: str,
) -> bool:
    """状态查询的纯逻辑：缺失的群/键一律视为开启（默认发送）。

    旧 schema 兼容：群值为整群布尔（全群一刀切）时按整群开/关读取；
    写路径（_set_notice_enabled）会把旧值展开为分功能键（读旧写新）。
    """
    group_state = state.get(str(group_id))
    if isinstance(group_state, bool):
        return group_state
    if not isinstance(group_state, dict):
        return True
    value = group_state.get(kind)
    if not isinstance(value, bool):
        return True
    return value


def _read_notice_state_sync(strict: bool):
    """状态文件同步读。strict（写路径）下任何损坏/IO 失败返回 None。

    FileNotFoundError 是合法空状态：两条路径都按 {} 继续（新群默认全开）。
    """
    try:
        raw = json.loads(WELCOME_NOTICE_STATE_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        if strict:
            # M1：写路径绝不能把读失败折成 {} 再回写，否则整表其他群的开关被清零
            logger.exception("通知开关状态文件读取失败，拒绝本次落盘")
            return None
        logger.warning("通知开关状态文件读取失败，按默认开启处理", exc_info=True)
        return {}
    if not isinstance(raw, dict):
        if strict:
            logger.error("通知开关状态文件格式异常，拒绝本次落盘")
            return None
        logger.warning("通知开关状态文件格式异常，按默认开启处理")
        return {}
    return raw


async def _load_notice_state() -> dict:
    """只读路径（发送闸门/设置卡）：文件缺失/损坏按默认（全部开启）处理。"""

    try:
        return await asyncio.to_thread(_read_notice_state_sync, False)
    except Exception:
        logger.warning("通知开关状态加载失败", exc_info=True)
        return {}


async def _load_notice_state_strict() -> dict | None:
    """写路径专用：None=状态暂不可用，调用方必须放弃本次落盘并回用户提示。"""

    try:
        return await asyncio.to_thread(_read_notice_state_sync, True)
    except Exception:
        logger.exception("通知开关状态加载失败（写路径）")
        return None


async def _save_notice_state(state: dict) -> bool:
    """原子写盘：先写临时文件再 os.replace；失败只记日志不抛出，返回是否落盘。"""

    def _write() -> bool:
        # 唯一临时文件名：并发写盘时不会互相顶掉固定的 .tmp 文件
        #（Windows 上两个进程同时占用同名临时文件会抛 PermissionError）。
        temp_path = WELCOME_NOTICE_STATE_FILE.with_name(
            f"{WELCOME_NOTICE_STATE_FILE.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
        )
        try:
            WELCOME_NOTICE_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            temp_path.write_text(
                json.dumps(state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temp_path, WELCOME_NOTICE_STATE_FILE)
        except OSError:
            logger.warning("通知开关状态写入失败", exc_info=True)
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass
            return False
        return True

    return await asyncio.to_thread(_write)


async def _is_notice_enabled(group_id, kind: str) -> bool:
    state = await _load_notice_state()
    return _notice_enabled_in_state(state, group_id, kind)


# 串行化开关状态的读-改-写：load→modify→save 跨 await，必须整体加锁，
# 否则并发更新会互相覆盖（后写丢先写）。单事件循环内复用同一把锁。
# 跨进程仅有原子 replace 保证单文件不坏，不做进程间锁：部署为单进程宿主，
# 多进程并写属部署红线之外的已登记接受项。
_notice_state_lock = asyncio.Lock()

# 状态读写失败时的统一回执（直陈+下一步；文案 register=平实）
_STATE_UNAVAILABLE_REPLY = (
    "通知开关状态暂不可用（状态文件读写失败），本次未修改，请稍后重试"
)


async def _mutate_notice_enabled(
    group_id, kind: str, action: str
) -> tuple[str, bool] | None:
    """读-算-写整体持锁（m1）：同刻双点击各自基于最新状态翻转，不丢翻转。

    action："on"/"off" 置值（幂等），"flip" 按当前值取反（设置卡按钮）。
    返回 (verdict, 新状态)：verdict="updated" 已落盘、"already" 已是目标值
    （不写盘）；None=状态暂不可用（M1：读失败或写盘失败，本次未改动文件），
    调用方须以 _STATE_UNAVAILABLE_REPLY 回执，绝不落半成品状态。
    """
    async with _notice_state_lock:
        state = await _load_notice_state_strict()
        if state is None:
            return None
        key = str(group_id)
        enabled = _notice_enabled_in_state(state, key, kind)
        new_enabled = (not enabled) if action == "flip" else (action == "on")
        if new_enabled == enabled:
            return ("already", enabled)
        group_state = state.get(key)
        if isinstance(group_state, bool):
            # 读旧写新：旧「整群一个布尔」在首次写入时展开为全部功能键，
            # 未触碰的功能保持旧整群值，不改变其现有行为。
            group_state = {k: group_state for k in NOTICE_KINDS}
        elif not isinstance(group_state, dict):
            group_state = {}
        state[key] = group_state
        group_state[kind] = new_enabled
        if not await _save_notice_state(state):
            return None
        return ("updated", new_enabled)


async def _set_notice_enabled(group_id, kind: str, enabled: bool) -> None:
    """置值便捷入口（内部/测试 setup 用）；幂等与不可用语义见 _mutate 原语。"""
    await _mutate_notice_enabled(group_id, kind, "on" if enabled else "off")


# ================= 🎛️ 按钮回调与文本命令辅助 =================


def _extract_button_action(data_dict) -> tuple[str, str] | None:
    """从 interaction notice 的 data 字段提取 (功能键, 动作)。

    动作：close=通知卡关闭钮（置关），toggle=设置卡切换钮。
    非本插件按钮或结构异常的 payload 一律返回 None。
    """
    if not isinstance(data_dict, dict):
        return None
    inner = data_dict.get("data")
    if not isinstance(inner, dict):
        return None
    resolved = inner.get("resolved")
    if not isinstance(resolved, dict):
        return None
    button_data = resolved.get("button_data")
    if not isinstance(button_data, str):
        return None
    action = BUTTON_DATA_TO_ACTION.get(button_data)
    if action is None:
        return None
    return action


def _is_superuser(user_id) -> bool:
    """SU 判定：读取 nonebot 驱动配置的 superusers。

    无运行中 driver（如离线单测直接调 handler）时按非 SU 处理，
    与现有角色校验路径自然合流。
    """
    try:
        superusers = get_driver().config.superusers
    except Exception:
        return False
    return str(user_id) in {str(item) for item in superusers}


async def _interaction_admin_allowed(bot: Bot, group_id, user_id) -> bool:
    """按钮回调的管理员双保险校验（SU 不受限）。

    官方客户端已按 permission.type=1 强制拦截非管理员点击，这里再校验一次；
    m2：查询异常按 fail-closed 拒绝本次操作（与文本命令入口同语义：
    拒操作 + 人话回执 + 下一步），角色明确为其他值时同样拒绝。
    """
    if _is_superuser(user_id):
        return True
    try:
        info = await bot.get_group_member_info(
            group_id=group_id,
            user_id=str(user_id),
            no_cache=False,
        )
    except Exception:
        logger.warning("按钮回调管理员校验查询失败，按非管理员拒绝", exc_info=True)
        return False
    role = info.get("role") if isinstance(info, dict) else None
    if role in {"owner", "admin"}:
        return True
    logger.info("按钮回调角色校验未通过: group=%s user=%s role=%r", group_id, user_id, role)
    return False


async def _resolve_sender_role(bot: Bot, event: GroupMessageEvent) -> str | None:
    """解析消息发送者的群角色。

    官方事件的 sender.role 来自 author.member_role，当前即真实数据；
    缺失或未知时回退 get_group_member_info（其 role 字段同样按真实数据对待）。
    """
    role = getattr(event.sender, "role", None)
    if role in {"owner", "admin", "member"}:
        return role
    try:
        info = await bot.get_group_member_info(
            group_id=event.group_id,
            user_id=str(event.user_id),
            no_cache=False,
        )
    except Exception:
        logger.debug("无法读取发送者角色", exc_info=True)
        return None
    role = info.get("role") if isinstance(info, dict) else None
    return role if isinstance(role, str) and role else None


async def _safe_send_toggle_reply(bot: Bot, group_id, text: str | Message) -> None:
    """best-effort 发送开关确认消息（文本或已构造的 Message）；失败只记日志。"""
    try:
        await bot.send_group_msg(
            group_id=group_id,
            message=Message([MessageSegment.text(text)])
            if isinstance(text, str)
            else text,
        )
    except Exception:
        # 回退文本是用户可见反馈，发送失败即功能失效，必须 warning 而非 debug
        logger.warning("通知开关确认消息发送失败", exc_info=True)


@member_handler.handle()
async def handle_member_notice(
    bot: Bot,
    event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent,
):
    is_increase = _is_increase_notice(event)
    kind = NOTICE_KIND_WELCOME if is_increase else NOTICE_KIND_LEAVE
    # 群级开关在读取资料/表情包之前检查，关闭时直接跳过全部发送逻辑
    # （此处静默即「关闭通知」的语义本身：新成员入群不应收到任何提示）
    if not await _is_notice_enabled(event.group_id, kind):
        logger.info(
            "群 %s 已关闭%s通知，跳过发送",
            event.group_id,
            "入群" if is_increase else "退群",
        )
        return
    name = await _member_profile(bot, event)
    notice_text = _member_notice_text(event)
    meme = await (_random_welcome_meme() if is_increase else _random_leave_meme())
    image_url = ""
    image_size = "#320px #320px"
    # Markdown cards render GIFs as a static first-frame preview.  Keep the
    # GIF as a native image segment, while the text/mention remains Markdown.
    if meme and not _is_gif(meme):
        image_size = _markdown_image_size(meme)
        image_url = await _upload_welcome_image(meme) or ""

    # 三路统一携带内联键盘：GIF 或上传失败走原生图片段 + Markdown 段，
    # 其余情况走纯 Markdown 卡片（图片 URL 内嵌）。
    if meme and not image_url:
        message = _build_native_image_message(event, notice_text, meme)
    else:
        message = _build_markdown_message(event, notice_text, image_url, image_size)
    await bot.send_group_msg(
        group_id=event.group_id,
        message=message,
    )
    logger.info(
        "已发送成员变动消息: group=%s user=%s type=%s name=%s",
        event.group_id,
        event.user_id,
        "add" if isinstance(event, GroupIncreaseNoticeEvent) else "remove",
        name,
    )
    await _su_record(
        # feature 名与本仓功能标签单一真源一致（NOTICE_KIND_LABELS），避免统计口径漂移。
        NOTICE_KIND_LABELS[NOTICE_KIND_WELCOME if is_increase else NOTICE_KIND_LEAVE],
        trigger_user=event.user_id,
        trigger_group=event.group_id,
    )


@interaction_handler.handle()
async def handle_interaction_notice(bot: Bot, event: Event):
    data = getattr(event, "data", None) or {}
    action = _extract_button_action(data if isinstance(data, dict) else None)
    if action is None:
        # 非本插件按钮的回调一律静默忽略：回发文本会干扰其他插件的交互
        return
    kind, button_action = action
    group_id = getattr(event, "group_id", None)
    user_id = getattr(event, "user_id", None)
    # interaction 回调可能额外携带 real_group_id（openid 空间），与成员事件的
    # group_id 不一定同 id 空间；关键日志同时记录，便于实机核对状态键一致性。
    real_group_id = getattr(event, "real_group_id", None) or "-"
    if group_id is None or user_id is None:
        # 缺少群标识则无法回发任何文本，只能静默丢弃并留 warning 日志
        logger.warning(
            "按钮回调缺少群/用户标识，忽略: group_id=%s real_group_id=%s user=%s data=%r",
            group_id,
            real_group_id,
            user_id,
            data,
        )
        return
    kind_label = NOTICE_KIND_LABELS[kind]
    if not await _interaction_admin_allowed(bot, group_id, user_id):
        # 拒绝路径不再静默：客户端因无 ack 会转圈，补一条文本回退提示作兜底反馈
        await _safe_send_toggle_reply(
            bot,
            group_id,
            f"仅群主或管理员可以修改本群{kind_label}开关，请联系群主或管理员操作",
        )
        return
    result = await _mutate_notice_enabled(
        group_id, kind, "off" if button_action == "close" else "flip"
    )
    if result is None:
        await _safe_send_toggle_reply(bot, group_id, _STATE_UNAVAILABLE_REPLY)
        return
    verdict, new_state = result
    if verdict == "already":
        # 幂等：已关闭时仅提示，不重复写状态
        await _safe_send_toggle_reply(
            bot, group_id, f"本群{kind_label}已经关闭，不用重复关闭"
        )
        return
    logger.info(
        "按钮回调已更新群通知开关: group=%s real_group_id=%s kind=%s enabled=%s action=%s user=%s",
        group_id,
        real_group_id,
        kind,
        new_state,
        button_action,
        user_id,
    )
    # 成功回包=重发一张最新状态卡（M2，取舍见下）：语义「以最新下发的卡为准」，
    # 旧卡按钮自然失效——再点按只会基于最新状态翻转或得到幂等提示，不会出现
    # 过期 label，因此不引入 visited_label 改旧卡按钮态（那需要 ack 链路与
    # 每卡状态维护，且旧卡本身仍可能展示过期开关）。
    state = await _load_notice_state()
    await _safe_send_toggle_reply(
        bot, group_id, _build_settings_message(state, group_id)
    )


@toggle_handler.handle()
async def handle_toggle_command(bot: Bot, event: GroupMessageEvent):
    text = event.get_plaintext()
    welcome_cmd = _parse_welcome_command(text)
    old_cmd = _is_toggle_command_text(text)
    if welcome_cmd is None and old_cmd is None:
        return
    if welcome_cmd and welcome_cmd[0] == "settings":
        kind, enabled = None, None
    elif welcome_cmd:
        _, kind, enabled = welcome_cmd
    else:
        kind, enabled = TOGGLE_COMMANDS[old_cmd]
    if not _is_superuser(event.user_id):
        role = await _resolve_sender_role(bot, event)
        if role not in {"owner", "admin"}:
            logger.info(
                "开关命令发送者非管理员，拒绝: group=%s user=%s role=%r",
                event.group_id,
                event.user_id,
                role,
            )
            # 拒绝不静默：直陈权限限制并给出下一步（找管理员执行本命令）
            await _safe_send_toggle_reply(
                bot,
                event.group_id,
                "仅群主或管理员可以修改本群通知开关，请联系群主或管理员执行该命令",
            )
            return
    if welcome_cmd and welcome_cmd[0] == "settings":
        state = await _load_notice_state()
        await _safe_send_toggle_reply(
            bot, event.group_id, _build_settings_message(state, event.group_id)
        )
        return
    kind_label = NOTICE_KIND_LABELS[kind]
    result = await _mutate_notice_enabled(
        event.group_id, kind, "on" if enabled else "off"
    )
    if result is None:
        await _safe_send_toggle_reply(bot, event.group_id, _STATE_UNAVAILABLE_REPLY)
        return
    verdict, current = result
    if verdict == "already":
        await _safe_send_toggle_reply(
            bot,
            event.group_id,
            f"本群{kind_label}{'已经开启' if current else '已经关闭'}，不用重复设置",
        )
        return
    logger.info(
        "已更新群通知开关: group=%s kind=%s enabled=%s user=%s",
        event.group_id,
        kind,
        enabled,
        event.user_id,
    )
    # 开关交互文案=直陈结果+下一步（与按钮回包同款措辞）
    await _safe_send_toggle_reply(
        bot,
        event.group_id,
        f"已{'开启' if enabled else '关闭'}本群{kind_label}，"
        f"发送「welcome {'关' if enabled else '开'} {kind_label}」"
        f"可重新{'关闭' if enabled else '开启'}",
    )
