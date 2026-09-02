import logging
import asyncio
import base64
import os
import random
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image

from nonebot import on_notice
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupDecreaseNoticeEvent,
    GroupIncreaseNoticeEvent,
    Message,
    MessageSegment,
)

logger = logging.getLogger("nonebot.plugin.member_notice")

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

member_handler = on_notice(priority=1, block=False)


async def _member_profile(bot: Bot, event) -> tuple[str, str]:
    """Resolve the display name and avatar used by the welcome message."""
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
        # A member who has just left may no longer be queryable.  The QQ
        # avatar endpoint still gives us a useful fallback in that case.
        logger.debug("无法读取群成员资料: group=%s user=%s", event.group_id, user_id, exc_info=True)

    avatar = ""
    try:
        result = await bot.call_api("get_avatar", user_id=user_id)
        avatar = result["message"]
    except Exception:
        logger.debug("无法获取头像: group=%s user=%s", event.group_id, user_id, exc_info=True)
        avatar = f"https://q1.qlogo.cn/g?b=qq&nk={user_id}&s=640"
    return name, avatar


def _build_message(
    event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent,
    name: str,
    avatar: str,
    meme: bytes | None = None,
    notice_text: str | None = None,
) -> Message:
    user_id = str(event.user_id)
    text = notice_text if notice_text is not None else _member_notice_text(event)

    # Do not construct CQ codes inside a plain string.  Gensokyo 010 treats
    # those as literal text on this outbound path; native segments preserve
    # the virtual/OpenID user id and let the adapter perform the conversion.
    # A notice Meme is the only image source for this notification.  If the
    # dedicated gallery is empty, keep the message as @ + text instead of
    # silently substituting the member avatar.
    segments = []
    if meme:
        segments.append(MessageSegment.image(file=meme))
    segments.append(MessageSegment.at(user_id=user_id))
    segments.append(MessageSegment.text(text))
    return Message(segments)


def _member_notice_text(
    event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent,
) -> str:
    is_increase = isinstance(event, GroupIncreaseNoticeEvent) or getattr(
        event, "notice_type", ""
    ) == "group_increase"
    choices = WELCOME_TEXTS if is_increase else LEAVE_TEXTS
    return " " + random.choice(choices)


def _markdown_escape(text: str) -> str:
    for char in r"\`*_{}[]()#+-.!|>":
        text = text.replace(char, f"\\{char}")
    return text


def _build_markdown_segment(content: str) -> MessageSegment:
    return MessageSegment(
        type="markdown",
        data={"data": {"markdown": {"content": content}}},
    )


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
    """Build the Gensokyo 010 Markdown welcome message."""

    user_id = str(event.user_id)
    content = f"[CQ:at,qq={user_id}]\n"
    if image_url:
        # Gensokyo 010's Markdown image renderer expects the size suffix;
        # without it the client falls back to displaying only the alt text.
        content += f"![欢迎表情包 {image_size}]({image_url})\n\n"
    content += f"> {_markdown_escape(notice_text.strip())}"

    # 模拟按钮样式（Gensokyo OneBot v11 不支持真正的内联键盘按钮，
    # 使用 Markdown 文本模拟灰色线框按钮外观）
    is_increase = isinstance(event, GroupIncreaseNoticeEvent) or getattr(
        event, "notice_type", ""
    ) == "group_increase"
    button_label = "关闭入群通知" if is_increase else "关闭退群通知"
    # 使用 box-drawing 字符模拟线框按钮
    border_top = "┌" + "─" * (len(button_label) + 2) + "┐"
    border_mid = "│ " + button_label + " │"
    border_bot = "" + "─" * (len(button_label) + 2) + "┘"
    content += f"\n\n`{border_top}`\n`{border_mid}`\n`{border_bot}`"
    content += f"\n\n> 管理员/群主发送「关闭入群通知」或「关闭退群通知」可开关本群通知"

    return Message(_build_markdown_segment(content))


def _build_gif_markdown_message(
    event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent,
    notice_text: str,
    image_bytes: bytes,
) -> Message:
    """Keep GIF animation while retaining the Markdown notice segment."""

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


@member_handler.handle()
async def handle_member_notice(
    bot: Bot,
    event: GroupIncreaseNoticeEvent | GroupDecreaseNoticeEvent,
):
    name, avatar = await _member_profile(bot, event)
    is_increase = isinstance(event, GroupIncreaseNoticeEvent) or getattr(
        event, "notice_type", ""
    ) == "group_increase"
    notice_text = _member_notice_text(event)
    meme = await (_random_welcome_meme() if is_increase else _random_leave_meme())
    image_url = ""
    image_size = "#320px #320px"
    # Markdown cards render GIFs as a static first-frame preview.  Keep the
    # GIF as a native image segment, while the text/mention remains Markdown.
    if meme and not _is_gif(meme):
        image_size = _markdown_image_size(meme)
        image_url = await _upload_welcome_image(meme) or ""

    if meme and _is_gif(meme):
        message = _build_gif_markdown_message(event, notice_text, meme)
    elif image_url:
        message = _build_markdown_message(
            event,
            notice_text,
            image_url,
            image_size,
        )
    else:
        message = _build_message(
            event,
            name,
            avatar,
            meme,
            notice_text,
        )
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
