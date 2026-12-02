"""QQ群任务、蓝图奖励与阵营声望查询。"""

import asyncio
import re
from collections import Counter

from nonebot import on_command
from nonebot.adapters import Event, Message
from nonebot.params import CommandArg

from scdata import get_service
from scdata.card_builder import _kook_panel
from scdata.mission_lookup import Choice, PAGE_SIZE, get_book, parse_rep

from .cards import panel_image
from .common import _owner_key, offer_choices

mission_cmd = on_command("查任务", priority=10, block=True)
rep_cmd = on_command("查声望", priority=10, block=True)
MISSION_USAGE = "用法：/查任务 任务名、发布方或星系，如 /查任务 派罗 蓝图。按奖励反查可发 /查任务 蓝图 Omnisky III。"
REP_USAGE = "用法：/查声望 阵营，可加当前和目标等级或声望点数，如 /查声望 InterSec 当前2200 目标5800。"


def parse_request(text):
    query = " ".join(text.split())
    channels = re.findall(r"(?i)(?<!\S)(LIVE|PTU)(?!\S)", query)
    if len(set(c.upper() for c in channels)) > 1:
        raise ValueError("请一次选择一个版本，LIVE 或 PTU。")
    query = re.sub(r"(?i)(?<!\S)(LIVE|PTU)(?!\S)", " ", query).strip()
    page = 1
    page_arg = re.search(r"(?:^|\s+)第\s*(\d+)\s*页$", query)
    if page_arg:
        if len(page_arg[1]) > 6 or int(page_arg[1]) < 1:
            raise ValueError("页码请使用从 1 开始的正整数。")
        page = int(page_arg[1])
        query = query[:page_arg.start()].strip()
    return channels[0].upper() if channels else "LIVE", query, page


async def _query(matcher, event, text, reputation=False):
    try:
        channel, query, page = parse_request(text)
    except ValueError as exc:
        await matcher.finish(str(exc))
    if not query:
        await matcher.finish(REP_USAGE if reputation else MISSION_USAGE)
    book = await asyncio.to_thread(get_book, get_service(), channel)
    if book is None:
        await matcher.finish(f"{channel} 尚无可核验的本地任务和声望数据。可在 SCMDB 任务页切换对应版本：https://scmdb.net/")
    faction, current, target = parse_rep(query) if reputation else ("","","")
    rows = book.factions_matching(faction) if reputation and faction else ([] if reputation else book.match(query))
    if not rows:
        await matcher.finish(f"在 {book.version} 已收录的数据中没有匹配「{query}」。\n" +
                             (REP_USAGE if reputation else MISSION_USAGE))

    async def reply(choice):
        if choice.kind == "faction":
            context = book.reputation_panel(choice.key, current, target)
        elif choice.kind == "blueprint":
            context = book.blueprint_panel(choice.key)
        else:
            context = book.mission_panel(choice.key)
        return await panel_image(_kook_panel(context), "声望" if reputation else "任务")

    page_count = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE
    if page > page_count:
        await matcher.finish(f"共有 {page_count} 页，当前请求第 {page} 页。")
    if len(rows) == 1:
        await matcher.finish(await reply(rows[0]))
    selected = rows[(page - 1)*PAGE_SIZE:page*PAGE_SIZE]
    labels = Counter(r.label for r in selected)
    choices = [Choice(row.kind,row.key,row.label + " · " + (book.missions[row.key].get("debug_name") or row.key))
               if labels[row.label]>1 and row.kind=="mission" else row for row in selected]
    cmd = "/查声望" if reputation else "/查任务"
    tip = f"{book.version} · 共 {len(rows)} 条 · 第 {page}/{page_count} 页"
    if page < page_count:
        tip += f"\n下页发 {cmd} {channel} {query} 第{page+1}页"
    await offer_choices(matcher,event,tip,choices,reply,owner_key=_owner_key(event))


@mission_cmd.handle()
async def _missions(event: Event, args: Message = CommandArg()):
    await _query(mission_cmd,event,args.extract_plain_text())


@rep_cmd.handle()
async def _rep(event: Event, args: Message = CommandArg()):
    await _query(rep_cmd,event,args.extract_plain_text(),reputation=True)
