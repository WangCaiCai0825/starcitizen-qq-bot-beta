"""官网舰船升级（/ccu 在售的船、/wbccu 打折的 WB 升级、/wb 整船 WB + WB 升级）和官方更新（/更新），
以及新补丁说明、新 Comm-Link 自动推送到群里。

/ccu 和 /更新 NapCat 小号和官方机器人都能用；推送先用 NapCat 小号，小号不在时改用官方机器人。
推过的记在 data/news_push.json；第一次运行时只把现有的记下来、不推，之后新出的才推。
"""

import asyncio
import json
from pathlib import Path
from typing import Any

from nonebot import get_bots, get_plugin_config, logger, on_command, require
from nonebot.adapters import Event
from nonebot.adapters import Message as BaseMessage
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from nonebot.params import CommandArg
from pydantic import BaseModel

require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

from scdata import DataSourceError, brand, get_service, patch_summary  # noqa: E402
from scdata.card_builder import (  # noqa: E402
    ccu_card,
    manufacturer_card,
    news_card,
    patch_summary_card,
    warbond_card,
    wbccu_card,
)

from .cards import panel_image  # noqa: E402
from .common import guard  # noqa: E402


class NewsConfig(BaseModel):
    # 新补丁说明、新 Comm-Link 自动推送到哪些群（空 = 不推送）
    sc_news_push_groups: list[int] = []
    sc_news_push_minutes: int = 10
    # 新补丁推送时附中文翻译总结：用本机 Ollama 的模型（不走 DeepSeek 这类收费接口）
    sc_patch_summary: bool = True
    sc_patch_summary_model: str = "gpt-oss:20b"
    sc_ollama_url: str = "http://127.0.0.1:11434"


config = get_plugin_config(NewsConfig)
STATE_FILE = Path("data/news_push.json")
KEEP = 80
# 一次最多推几条（攒了很多时只推最新的几条）
MAX_PER_PUSH = 3

ccu_cmd = on_command("ccu", aliases={"CCU", "升级", "升级包", "在售"}, priority=10, block=True)
maker_cmd = on_command("船厂", aliases={"厂商", "制造商", "船厂查询"}, priority=10, block=True)
wbccu_cmd = on_command("wbccu", aliases={"WBccu", "WBCCU", "打折升级", "wb升级", "WB升级"}, priority=10, block=True)
wb_cmd = on_command("wb", aliases={"WB", "Wb", "战争债券", "官网wb", "官网WB", "实时wb", "实时WB"}, priority=10, block=True)
news_cmd = on_command("更新", aliases={"补丁", "新闻", "官方新闻", "patch", "更新日志"}, priority=10, block=True)
summary_cmd = on_command("补丁总结", aliases={"补丁翻译", "更新总结", "补丁中文", "翻译补丁"}, priority=10, block=True)


@ccu_cmd.handle()
async def _ccu(args: BaseMessage = CommandArg()) -> None:
    result = await guard(ccu_cmd, ccu_card(get_service(), args.extract_plain_text()))
    if isinstance(result, str):
        await ccu_cmd.finish(result)

    async def ready() -> bytes:
        return result

    await ccu_cmd.finish(await panel_image(ready(), "舰船升级"))


@maker_cmd.handle()
async def _maker(args: BaseMessage = CommandArg()) -> None:
    result = await guard(maker_cmd, manufacturer_card(get_service(), args.extract_plain_text()))
    if isinstance(result, str):
        await maker_cmd.finish(result)

    async def ready() -> bytes:
        return result

    await maker_cmd.finish(await panel_image(ready(), "船厂"))


@wbccu_cmd.handle()
async def _wbccu() -> None:
    await wbccu_cmd.finish(await panel_image(wbccu_card(get_service()), "WB 升级"))


@wb_cmd.handle()
async def _wb() -> None:
    await wb_cmd.finish(await panel_image(warbond_card(get_service()), "官网 WB"))


@news_cmd.handle()
async def _news() -> None:
    await news_cmd.finish(await panel_image(news_card(get_service()), "官方更新"))


# ---------- 补丁说明的中文翻译总结 ----------

_summary_lock = asyncio.Lock()  # 推送和群友查询同时要总结时排队，同一篇只翻一次
_CHANNEL_NAME = {"LIVE": "正式服", "PTU": "测试服", "EPTU": "测试服（早期）", "Hotfix": "热修复"}
_CHANNEL_WORDS = {"正式服": "LIVE", "live": "LIVE", "测试服": "PTU", "ptu": "PTU", "eptu": "EPTU", "热修复": "Hotfix"}


async def summary_for(svc: Any, note: Any) -> "patch_summary.PatchSummary | None":
    """这篇补丁说明的中文总结：总结过的直接用，没有就现在让本机 AI 写（一两分钟）；做不出来返回 None。"""
    async with _summary_lock:
        cached = patch_summary.load_cache().get(str(note.id))
        if cached is not None or not config.sc_patch_summary:
            return cached
        try:
            text = await svc.patch_note_text(note)
        except DataSourceError as e:
            logger.info(f"拿不到补丁说明正文：{e}")
            return None
        summary = await patch_summary.summarize(text, ollama_url=config.sc_ollama_url, model=config.sc_patch_summary_model)
        if summary is not None:
            patch_summary.save_cached(str(note.id), summary)
        return summary


def pick_note(notes: list[Any], query: str) -> Any | None:
    """「/补丁总结 5.0」「/补丁总结 测试服」→ 最新的那篇；不写就是最新一篇。"""
    q = query.strip().casefold()
    if not q:
        return notes[0] if notes else None
    channel = _CHANNEL_WORDS.get(q)
    for n in notes:
        if channel and (n.channel or "").upper() == channel.upper():
            return n
        if not channel and ((n.version or "").startswith(q) or q in n.title.casefold()):
            return n
    return None


def links_text(notes: list[Any], links: list[Any]) -> str:
    """推送最后附的原文链接（小号发的文字消息里链接点得开）。"""
    lines = ["原文链接："]
    for n in notes:
        name = " ".join(x for x in ("补丁", n.version, _CHANNEL_NAME.get(n.channel or "", n.channel)) if x)
        lines.append(f"{name}：{n.url}")
    for link in links:
        lines.append(f"《{link.title}》：{link.url}")
    return "\n".join(lines)


@summary_cmd.handle()
async def _summary(event: Event, args: BaseMessage = CommandArg()) -> None:
    from src.plugins.sc_core import who

    svc = get_service()
    notes = await guard(summary_cmd, svc.patch_notes())
    note = pick_note(notes, args.extract_plain_text())
    if note is None:
        await summary_cmd.finish("没找到对应的补丁说明，发 /补丁总结 看最新一篇，或者 /补丁总结 5.0、/补丁总结 测试服")
    if patch_summary.load_cache().get(str(note.id)) is None:
        await summary_cmd.send(f"正在翻译总结《{note.title}》，大约要一两分钟……")
    summary = await summary_for(svc, note)
    if summary is None:
        await summary_cmd.finish("这次没总结出来（本机 AI 没开或者正忙），可以发 /更新 看补丁标题，稍后再试")

    async def ready() -> bytes:
        return await patch_summary_card(note, summary)

    card = await panel_image(ready(), "补丁总结")
    if who.is_official(event):
        await summary_cmd.finish(card)  # 官方机器人的消息里不能随便放链接，原文地址写在卡片底部
    await summary_cmd.send(card)
    await summary_cmd.finish(links_text([note], []))


# ---------- 自动推送 ----------


def load_state(path: Path | None = None) -> dict[str, Any]:
    try:
        data = json.loads((path or STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(state: dict[str, Any], path: Path | None = None) -> None:
    path = path or STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def fresh_items(state: dict[str, Any], key: str, items: list[Any]) -> list[Any]:
    """这次拿到的里面哪些是新的（按原顺序）；第一次见到这个 key 时只记录、不算新的。"""
    seen = set(state.get(key) or [])
    first = key not in state
    new = [i for i in items if i.id not in seen]
    state[key] = ([i.id for i in items] + [x for x in state.get(key) or [] if x not in {i.id for i in items}])[:KEEP]
    return [] if first else new


async def check_news() -> int:
    """看一次有没有新的补丁说明 / Comm-Link，有就推到群里；返回推了几条。"""
    if not config.sc_news_push_groups:
        return 0
    if not get_bots():
        return 0  # 两个机器人都没连上时先不看，免得新消息被记成「见过」却没推出去
    svc = get_service()
    try:
        notes, links = await svc.patch_notes(), await svc.commlinks()
    except DataSourceError as e:
        logger.info(f"查看官方更新失败：{e}")
        return 0
    state = load_state()
    new_notes, new_links = fresh_items(state, "patch_notes", notes), fresh_items(state, "commlinks", links)
    save_state(state)
    new_notes, new_links = new_notes[:MAX_PER_PUSH], new_links[: max(0, MAX_PER_PUSH - len(new_notes))]
    if not new_notes and not new_links:
        return 0
    # 新补丁先让本机 AI 写好中文总结（每篇一两分钟，只做一次，各个群共用）
    summaries = {n.id: await summary_for(svc, n) for n in new_notes}
    plain_notes = [n for n in new_notes if summaries.get(n.id) is None]
    title = "新补丁说明" if new_notes and not new_links else ("官方新闻" if not new_notes else "官方更新")
    from src.plugins.sc_core import send_to_group

    for group in config.sc_news_push_groups:
        token = brand.fleet_context.set(brand.is_fleet_group(group))
        messages: list[Message | str] = []
        try:
            for n in new_notes:  # 有总结的补丁：一篇一张中文总结卡片
                if summaries.get(n.id) is not None:
                    messages.append(Message(MessageSegment.image(await patch_summary_card(n, summaries[n.id]))))
            if plain_notes or new_links:  # 没总结出来的补丁和新闻：原来的更新卡片
                card = await news_card(svc, title=title, notes=plain_notes, links=new_links)
                messages.append(Message(MessageSegment.image(card)))
        except Exception:  # 卡片画不出来就只发文字（下面照样附链接）
            logger.exception("官方更新推送卡片生成失败")
            messages = [f"【{title}】\n" + "\n".join([n.title for n in new_notes] + [l.title for l in new_links])]
        finally:
            brand.fleet_context.reset(token)
        messages.append(links_text(new_notes, new_links))  # 最后附原文链接
        for message in messages:
            if not await send_to_group(group, message):
                logger.warning(f"官方更新推送到群 {group} 失败")
                break
    logger.info(f"推送了官方更新：补丁 {len(new_notes)} 条、新闻 {len(new_links)} 条")
    return len(new_notes) + len(new_links)


@scheduler.scheduled_job("interval", minutes=max(5, config.sc_news_push_minutes), id="sc_news_push")
async def _check() -> None:
    await check_news()
