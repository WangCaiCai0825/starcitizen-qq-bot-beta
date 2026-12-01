"""群聊社交：新人进群欢迎、退群 o7、群友发梗词时回表情（文案见 data/social.local.yaml）。"""

import asyncio
import random
import re
import time
from pathlib import Path
from typing import Any

import yaml
from nonebot import logger, on_command, on_message, on_notice
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupDecreaseNoticeEvent,
    GroupIncreaseNoticeEvent,
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebot.adapters import Event
from nonebot.exception import FinishedException
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule

from scdata.brand import ASSETS, SOCIAL_FILE
from scdata.brand import is_fleet_group as brand_is_fleet
from scdata.card_builder import say_card
from src.plugins.sc_core import keep_on_napcat, who

from .failover import handling_members, is_target_group

__plugin_meta__ = PluginMetadata(
    name="群聊社交",
    description="新人进群欢迎、退群告别、梗词表情回复",
    usage="自动触发，文案在 data/social.local.yaml 里修改",
)


def load_config(path: Path = SOCIAL_FILE) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        logger.warning(f"社交功能配置读取失败，先不启用：{e}")
        return {}


config = load_config()


def _normalize(text: str) -> str:
    """只认整条消息就是这个词：去掉空白和标点，不区分大小写。"""
    return re.sub(r"[\s\W_]+", "", text).casefold()


def _keyword_table(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    table = {}
    for reply in ((cfg.get("keywords") or {}).get("replies")) or []:
        for word in reply.get("words") or []:
            if key := _normalize(str(word)):
                table[key] = reply
    return table


keywords = _keyword_table(config)


def sticker_path(name: str) -> Path | None:
    path = ASSETS / f"sticker_{name}.jpg"
    return path if path.exists() else None


def meme_stickers(cfg: dict[str, Any] | None = None) -> dict[str, list[str]]:
    """热梗表情：{第一个触发词: [表情图名字, ...]}，守岸人对话里也能发。"""
    table = {}
    for reply in (((cfg or config).get("keywords") or {}).get("replies")) or []:
        words, stickers = reply.get("words") or [], reply.get("stickers") or []
        if words and stickers:
            table[str(words[0])] = [str(x) for x in stickers]
    return table


# (群, 群友, 表情) → 上次回复的时间：按人冷却，大家接龙 o7 一人一张，同一个人连发才不回
_last_reply: dict[tuple[int, int, str], float] = {}


async def _card(mood: str, title: str, lines: list[str]) -> Message:
    """守岸人表情卡片；渲染失败时退回文字。"""
    try:
        return Message(MessageSegment.image(await say_card(mood, title, lines)))
    except Exception:
        logger.exception(f"社交卡片渲染失败：{title}")
        return Message(MessageSegment.text("\n".join([title, *lines])))


async def _member_name(bot: Bot, group_id: int, user_id: int) -> str:
    try:
        info = await bot.get_group_member_info(group_id=group_id, user_id=user_id, no_cache=True)
        return info.get("card") or info.get("nickname") or str(user_id)
    except Exception:
        return str(user_id)


async def _stranger_name(bot: Bot, user_id: int) -> str:
    try:
        info = await bot.get_stranger_info(user_id=user_id)
        return info.get("nickname") or str(user_id)
    except Exception:
        return str(user_id)


# 没配置时的默认文案：舰队群说「舰队」，其他群说「群聊」
_DEFAULTS = {
    ("welcome", "fleet"): ("欢迎 {name} 加入舰队！", []),
    ("welcome", "group"): ("欢迎 {name} 加入{group}！", []),
    ("farewell", "fleet"): ("o7，{name} 离开了舰队", []),
    ("farewell", "group"): ("o7，{name} 离开了群聊", []),
}


def is_fleet_group(group_id: int) -> bool:
    return int(group_id) in {int(g) for g in config.get("fleet_groups") or []} or brand_is_fleet(group_id)


def titles(group_id: int, role: str | None = None) -> dict[str, str]:
    """对群友的称呼：{title} 是对这个人，{everyone} 是对大家（舰队群群主说话时是「舰团长」）。"""
    cfg = config.get("titles") or {}
    if not is_fleet_group(group_id):
        title = str(cfg.get("group") or "公民")
        return {"title": title, "everyone": f"各位{title}"}
    if role == "owner":
        owner = str(cfg.get("fleet_owner") or "舰团长")
        return {"title": owner, "everyone": owner}
    title = str(cfg.get("fleet") or "舰队成员")
    return {"title": title, "everyone": f"各位{title}"}


def _text(kind: str, group_id: int, *, takeover: bool = False) -> tuple[str, list[str]] | None:
    """某个群的欢迎 / 告别文案（标题模板、各行模板）；关掉了返回 None。"""
    cfg = config.get(kind) or {}
    if not takeover and not cfg.get("enabled", True):
        return None
    which = "fleet" if is_fleet_group(group_id) else "group"
    section = cfg.get(which) or {}
    # 个别群的专用文案优先（data/social.local.yaml 的 groups）
    groups = config.get("groups") or {}
    group = groups.get(int(group_id)) or groups.get(str(group_id)) or {}
    section = group.get(kind) or section
    default_title, default_lines = _DEFAULTS[(kind, which)]
    lines = [str(x) for x in section.get("lines") or default_lines]
    if kind == "welcome" and (server_id := (group.get("kook") or {}).get("server_id")):
        lines.append(f"群 KOOK 语音服务器号：{server_id}")
    return str(section.get("title") or default_title), lines


async def _group_name(bot: Bot, group_id: int) -> str:
    try:
        info = await bot.get_group_info(group_id=group_id)
        return info.get("group_name") or "本群"
    except Exception:
        return "本群"


def _fill(template: str, **values: str) -> str:
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        # 文案里写了不认识的占位符，原样发出去，别让整条消息失败
        return template


# ---------- 进群欢迎 ----------

welcome = on_notice(priority=10, block=False)


@welcome.handle()
async def _welcome(bot: Bot, event: GroupIncreaseNoticeEvent) -> None:
    text = _text("welcome", event.group_id)
    if text is None or event.user_id == event.self_id:
        await welcome.finish()
    if await official_did("welcome", event.group_id):
        await welcome.finish()  # 官方机器人已经欢迎过了
    name = await _member_name(bot, event.group_id, event.user_id)
    group = await _group_name(bot, event.group_id) if "{group}" in "".join([text[0], *text[1]]) else ""
    who = titles(event.group_id)
    title = _fill(text[0], name=name, group=group, **who)
    lines = [_fill(x, name=name, group=group, **who) for x in text[1]]
    await welcome.finish(MessageSegment.at(event.user_id) + await _card("welcome", title, lines))


# ---------- 退群告别 ----------

farewell = on_notice(priority=10, block=False)


@farewell.handle()
async def _farewell(bot: Bot, event: GroupDecreaseNoticeEvent) -> None:
    text = _text("farewell", event.group_id)
    if text is None or event.user_id == event.self_id:
        await farewell.finish()
    if await official_did("farewell", event.group_id):
        await farewell.finish()
    # 人已经不在群里了，查不到群名片，用 QQ 昵称
    name = await _stranger_name(bot, event.user_id)
    group = await _group_name(bot, event.group_id) if "{group}" in "".join([text[0], *text[1]]) else ""
    who = titles(event.group_id)
    title = _fill(text[0], name=name, group=group, **who)
    lines = [_fill(x, name=name, group=group, **who) for x in text[1]]
    await farewell.finish(await _card("o7", title, lines))


# ---------- 官方机器人的进群欢迎 / 退群告别 ----------
# 官方机器人订阅了群成员事件（.env.dev 的 QQ_BOTS 里 intent 写了 group_members）才收得到。
# 官方机器人为主（sc_official_primary）时：官方机器人先发；小号等几秒，官方机器人没发出去才由小号补上。
# 不是官方机器人为主时反过来：小号在线就小号发（能 @ 新人、知道群名片），小号不在线官方机器人补上。
# 两种情况都不会发两遍。官方机器人拿不到新人的 QQ 昵称，文案里的 {name} 用「新公民」/「新舰队成员」代替。

OFFICIAL_WAIT_SECONDS = 8.0
_official_sent: dict[tuple[str, int], float] = {}


async def official_did(kind: str, group_id: int) -> bool:
    """官方机器人为主时，小号先等一会儿，看官方机器人有没有已经在这个群发过欢迎 / 告别。"""
    import asyncio

    from src.plugins.sc_core import official_primary

    if not official_primary():
        return False
    await asyncio.sleep(OFFICIAL_WAIT_SECONDS)
    return time.monotonic() - _official_sent.get((kind, int(group_id)), float("-inf")) < 60


async def napcat_online() -> bool:
    """NapCat 小号现在连着并且在线（被踢下线、被风控时算不在线）。"""
    import asyncio

    from nonebot import get_bots

    napcat = next((b for b in get_bots().values() if isinstance(b, Bot)), None)
    if napcat is None:
        return False
    try:
        status = await asyncio.wait_for(napcat.get_status(), timeout=5)
    except Exception:
        return False
    return bool((status or {}).get("online"))


def official_texts(kind: str, group_id: int | None, *, takeover: bool = False,
                   member_name: str | None = None) -> tuple[str, list[str]] | None:
    """官方机器人用的欢迎 / 告别文案（已经填好称呼）；这个群关掉了返回 None。"""
    text = _text(kind, group_id or 0, takeover=takeover)
    if text is None:
        return None
    who = titles(group_id or 0)
    name = member_name or (("新" if kind == "welcome" else "一位") + who["title"])
    title = "欢迎加入本群！" if takeover and kind == "welcome" and not member_name else text[0]
    group = "本群"  # 官方机器人查不到群名；配了专用文案的群一般不用 {group}
    return _fill(title, name=name, group=group, **who), [_fill(x, name=name, group=group, **who) for x in text[1]]


# QQ 重新推送同一成员事件时，已经尝试发送的通知不再发第二遍。
_takeover_events: dict[tuple, None] = {}
_join_names: dict[tuple[str, str, str], tuple[float, str]] = {}
_APPLICATION_MAX_AGE = 24 * 3600
_lookup_blocked_until = 0.0


async def _welcome_name(bot, event) -> str | None:
    global _lookup_blocked_until
    joined_at = event.timestamp.timestamp()
    key = (getattr(bot, "self_id", ""), event.group_openid, event.member_openid)
    application = _join_names.get(key)
    if application and application[0] <= joined_at + 1:
        del _join_names[key]
        if application[0] >= max(joined_at, time.time()) - _APPLICATION_MAX_AGE:
            return application[1]
    if time.monotonic() < _lookup_blocked_until:
        return None
    try:
        member = await asyncio.wait_for(
            bot.get_group_member(group_openid=event.group_openid, member_openid=event.member_openid), timeout=3,
        )
    except Exception as exc:
        if getattr(exc, "code", None) == 11253:
            _lookup_blocked_until = time.monotonic() + 600
        return None
    name = getattr(member, "username", None)
    if getattr(member, "member_openid", None) == event.member_openid and isinstance(name, str):
        return " ".join(name.split()) or None
    return None


async def _official_member_card(kind: str, mood: str, bot: Any, event: Any) -> None:
    from scdata.brand import real_group_id

    from src.plugins.sc_core import official_primary, to_qq_message

    group_id = real_group_id(event.group_openid)
    takeover = handling_members(bot, event.group_openid)
    if not takeover and not official_primary() and group_id is not None and await napcat_online():
        return  # 小号在线，小号那边会发
    if takeover:
        identity = event.event_id or (event.member_openid, event.timestamp)
        key = (event.group_openid, kind, identity)
        if key in _takeover_events:
            return
        _takeover_events[key] = None
        if len(_takeover_events) > 4096:
            del _takeover_events[next(iter(_takeover_events))]
    name = await _welcome_name(bot, event) if takeover and kind == "welcome" else None
    text = official_texts(kind, group_id, takeover=takeover, member_name=name)
    if text is None:
        if kind == "welcome":
            _join_names.pop((getattr(bot, "self_id", ""), event.group_openid, getattr(event, "member_openid", "")), None)
        return
    message = to_qq_message(await _card(mood, *text))
    if takeover:
        # 渲染需要时间，正式版此时可能已经上线。进退群事件使用主动群消息。
        if handling_members(bot, event.group_openid):
            try:
                await bot.send_to_group(group_openid=event.group_openid, message=message)
            except Exception as exc:
                logger.warning("备份机器人群成员通知发送失败（{}）", type(exc).__name__)
        return
    try:  # 先按事件被动回复（不占主动消息额度），不行再主动发
        await bot.send_to_group(group_openid=event.group_openid, message=message, event_id=event.event_id)
    except Exception as e:
        logger.info(f"官方机器人被动回复{kind}失败：{e}，改成主动消息")
        try:
            await bot.send_to_group(group_openid=event.group_openid, message=message)
        except Exception as e2:
            logger.info(f"官方机器人发{kind}失败：{e2}（官方机器人为主时由小号补发）")
            return
    if group_id is not None:
        _official_sent[(kind, group_id)] = time.monotonic()


try:
    from nonebot.adapters.qq import Bot as QQBot
    from nonebot.adapters.qq import GroupMemberAddEvent as QQMemberAdd
    from nonebot.adapters.qq import GroupMemberRemoveEvent as QQMemberRemove
except ImportError:  # 没装官方机器人适配器
    QQBot = None

if QQBot is not None:
    from nonebot.adapters.qq import GroupJoinRequestEvent

    join_requests = on_notice(priority=10, block=False)

    @join_requests.handle()
    async def _remember_join_request(bot: QQBot, event: GroupJoinRequestEvent) -> None:
        """匹配同一群、同一成员的申请与入群通知。只暂存昵称，不处理审批。"""
        if not is_target_group(bot, event.group_openid) or event.bot:
            return
        stamp = event.apply_at.timestamp()
        name = " ".join(event.username.split())
        oldest = time.time() - _APPLICATION_MAX_AGE
        if not name or stamp < oldest:
            return
        for key in [key for key, entry in _join_names.items() if entry[0] < oldest]:
            del _join_names[key]
        key = (bot.self_id, event.group_openid, event.member_openid)
        previous = _join_names.get(key)
        if previous and previous[0] > stamp:
            return
        _join_names.pop(key, None)
        _join_names[key] = (stamp, name)
        if len(_join_names) > 512:
            del _join_names[next(iter(_join_names))]

    official_welcome = on_notice(priority=10, block=False)
    official_farewell = on_notice(priority=10, block=False)

    @official_welcome.handle()
    async def _official_welcome(bot: QQBot, event: QQMemberAdd) -> None:
        await _official_member_card("welcome", "welcome", bot, event)

    @official_farewell.handle()
    async def _official_farewell(bot: QQBot, event: QQMemberRemove) -> None:
        await _official_member_card("farewell", "o7", bot, event)


keep_on_napcat(welcome, farewell)  # 官方机器人发不出去时由小号补发


# ---------- 梗词表情 ----------


def _match_keyword(event: Event) -> dict[str, Any] | None:
    return keywords.get(_normalize(event.get_plaintext()))


async def _is_keyword(event: Event) -> bool:
    # 小号能看到群里所有消息；官方机器人只收得到 @ 它的（@守岸人 o7 也会回表情）
    return who.is_group(event) and event.get_type() == "message" and _match_keyword(event) is not None


meme = on_message(rule=Rule(_is_keyword), priority=30, block=True)


@meme.handle()
async def _meme(event: Event) -> None:
    reply = _match_keyword(event)
    if reply is None:
        await meme.finish()
    stickers = [str(x) for x in reply.get("stickers") or []]
    group = who.group_id(event) or 0
    key = (group, who.user_id(event), str(reply.get("mood") or (stickers[0] if stickers else "")))
    cooldown = float(((config.get("keywords") or {}).get("cooldown_seconds")) or 60)
    now = time.monotonic()
    if now - _last_reply.get(key, -cooldown) < cooldown:
        await meme.finish()
    _last_reply[key] = now
    if stickers:
        # 热梗表情图上自带文字，像群友一样直接发图
        path = sticker_path(random.choice(stickers))
        if path is None:
            logger.warning(f"找不到表情图：{stickers}")
            await meme.finish()
        await meme.finish(MessageSegment.image(path.read_bytes()))
    names = titles(group, who.role(event))
    title = _fill(str(reply.get("title") or ""), **names)
    lines = [_fill(str(x), **names) for x in reply.get("lines") or []]
    await meme.finish(await _card(str(reply.get("mood") or "think"), title, lines))


# ---------- /kook：KOOK 语音服务器信息（data/social.local.yaml 的 kook） ----------

kook_cmd = on_command("kook", aliases={"KOOK", "Kook", "开黑", "语音"}, priority=10, block=True)


def kook_config(group_id: int | None = None) -> dict[str, Any]:
    """个别群可以在 groups 下单独写 kook，没写的用总的。"""
    base = dict(config.get("kook") or {})
    group = ((config.get("groups") or {}).get(group_id) or (config.get("groups") or {}).get(str(group_id)) or {}) if group_id else {}
    return {**base, **(group.get("kook") or {})}


@kook_cmd.handle()
async def _kook(event: Event) -> None:
    from scdata.card_builder import kook_card
    from src.plugins.sc_core import who

    cfg = kook_config(who.group_id(event))
    if not cfg.get("server_id") and not cfg.get("invite"):
        await kook_cmd.finish("还没有配置 KOOK 服务器（data/social.local.yaml 的 kook）")
    try:
        await kook_cmd.finish(Message(MessageSegment.image(await kook_card(cfg))))
    except FinishedException:
        raise
    except Exception:
        logger.exception("KOOK 卡片渲染失败")
        lines = [f"【{cfg.get('name') or 'KOOK 语音'}】", f"服务器号 / 邀请码：{cfg.get('server_id')}"]
        if cfg.get("invite"):
            lines.append(f"邀请链接：{cfg['invite']}")
        await kook_cmd.finish("\n".join(lines))
