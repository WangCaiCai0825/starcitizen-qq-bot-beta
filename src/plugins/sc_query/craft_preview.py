"""制造清单、按材料槽调整的成品预览。群内的临时试算按群和发言人隔离。"""

import re
import time
from dataclasses import dataclass

from nonebot import logger, on_command, on_message
from nonebot.adapters import Event, Message
from nonebot.adapters.onebot.v11 import Message as ImageMessage, MessageSegment
from nonebot.matcher import Matcher
from nonebot.params import Command, CommandArg
from nonebot.rule import Rule

from scdata import DataSourceError, get_service
from scdata.aliases import Aliases
from scdata.card_builder import _kook_panel
from scdata.craft_preview import (
    CraftInputError, Recipe, SLOT_NAMES, apply_qualities, craft_context, lookup_recipe,
    parse_channel, parse_count, selected_slots, split_quality_query,
)
from scdata.panels import official_query_text
from scdata.production_data import load_catalog
from scdata.search import NameIndex, pick

from .common import guard, offer_choices


@dataclass(frozen=True)
class BlueprintChoice:
    uuid: str
    en: str
    zh: str | None

    @property
    def label(self):
        return f"{self.zh}（{self.en}）" if self.zh and self.zh != self.en else self.en


@dataclass
class Preview:
    recipe: Recipe
    count: int
    values: tuple[int, ...]
    expires: float


_sessions: dict[str, Preview] = {}
_indexes = {}


def _catalog_matches(catalog, query, zh):
    version = catalog["version"]
    channel = "PTU" if "-PTU." in version.upper() else "LIVE"
    cached = _indexes.get(channel)
    if not cached or cached[0] is not catalog:
        index = NameIndex()
        for uid, bp in catalog["blueprints"].items():
            name = bp.get("output_name")
            if name:
                item = BlueprintChoice(uid, name, zh(name))
                index.add(item, [name, item.zh, bp.get("output_class"), bp.get("key")])
        _indexes[channel] = catalog, index
    else:
        index = cached[1]
    return index.search(query)


def _active(event):
    key = event.get_session_id()
    session = _sessions.get(key)
    if session and session.expires <= time.monotonic():
        _sessions.pop(key, None)
        return None
    return session


async def _labels(svc):
    try:
        return (await svc.localization()).zh_for_en
    except DataSourceError:
        return lambda _: None


def _has_current_version(svc, session):
    channel = "PTU" if "-PTU." in session.recipe.version.upper() else "LIVE"
    catalog = load_catalog(svc, channel)
    return catalog is None or catalog["version"] == session.recipe.version


async def _show(event, recipe, count, tuning, previous, zh):
    try:
        slots = selected_slots(recipe.bp)
        values = apply_qualities(slots, tuning, previous, zh) if slots or tuning else ()
        panel = craft_context(recipe, count, values, zh)
    except CraftInputError as e:
        return str(e)
    now = time.monotonic()
    for key in [k for k, sess in _sessions.items() if sess.expires <= now]:
        del _sessions[key]
    _sessions[event.get_session_id()] = Preview(recipe, count, values, now + 600)
    try:
        return ImageMessage(MessageSegment.image(await _kook_panel(panel)))
    except Exception as exc:
        logger.warning("制造卡片渲染失败，改发文字 ({})", type(exc).__name__)
        return official_query_text(panel) + "\n" + panel["source"]


async def _request(matcher, event, raw, *, quality):
    try:
        text, channel = parse_channel(raw)
        name, tuning = split_quality_query(text) if quality else (text, "")
        name, count = parse_count(name)
    except CraftInputError as exc:
        await matcher.finish(str(exc))
    svc = get_service()
    zh = await _labels(svc)
    if not name and quality:
        session = _active(event)
        if session and (not channel or f"-{channel}." in session.recipe.version.upper()):
            if not _has_current_version(svc, session):
                await matcher.finish("本机蓝图已更新，请重新发 /制造 物品名，以新版配方继续预览。")
            await matcher.finish(await _show(event, session.recipe, session.count, tuning, session.values, zh))
        await matcher.finish("请先发 /制造 FR-66，或直接发 /品质预览 FR-66 500 500 1000。")
    if not name:
        await matcher.finish("用法：/制造 <物品> [件数]，例如 /制造 FR-66 3件。")
    channel = channel or "LIVE"
    catalog = load_catalog(svc, channel)
    if catalog:
        matches = _catalog_matches(catalog, Aliases.resolve(svc.aliases.items, name), zh)
    elif channel == "LIVE":
        matches = await guard(matcher, svc.find_items(name))
    else:
        await matcher.finish("PTU 制造数据尚未同步，可到 SCMDB 制造页切换 PTU 查看：https://scmdb.net/?page=fab")
    if not matches:
        await matcher.finish(f"{channel} 制造资料中未找到「{name}」。可试用英文名或型号。")

    async def reply(ref):
        bp = catalog["blueprints"][ref.uuid] if catalog else None
        recipe = await lookup_recipe(svc, ref, channel, catalog, bp)
        if not recipe:
            return f"{channel} 尚未收录「{ref.label}」的同版本配方。"
        return await _show(event, recipe, count, tuning, (), zh)

    chosen = pick(matches)
    if chosen is not None:
        await matcher.finish(await guard(matcher, reply(chosen)))
    await offer_choices(matcher, event, "请选择要制造的物品", [m.item for m in matches], reply)


async def craft_lookup(event: Event, matcher: Matcher, command: tuple[str, ...] = Command(), args: Message = CommandArg()):
    if command in {("制造",), ("合成",)}:
        await _request(matcher, event, args.extract_plain_text().strip(), quality=False)


quality_cmd = on_command("品质预览", priority=10, block=True)


@quality_cmd.handle()
async def _quality(event: Event, args: Message = CommandArg()):
    await _request(quality_cmd, event, args.extract_plain_text().strip(), quality=True)


async def _is_adjustment(event: Event) -> bool:
    # Pure numbers remain available to the existing candidate-list handler.
    if event.get_type() != "message" or not (session := _active(event)):
        return False
    text = event.get_plaintext().strip().casefold()
    slots = selected_slots(session.recipe.bp)
    names = [s.get("name") or "" for s in slots]
    labels = [label.casefold() for en in names for label in (SLOT_NAMES.get(en), en) if label]
    return any(re.match(re.escape(label) + r"\s*[=：:]?\s*q?[+-]?\d", text) for label in labels) or bool(
        re.match(r"(?:槽|#)\d+\s*[=:：]", text)
    )


adjustment_cmd = on_message(rule=Rule(_is_adjustment), priority=7, block=True)


@adjustment_cmd.handle()
async def _adjust(event: Event):
    session = _active(event)
    if session:
        if not _has_current_version(get_service(), session):
            await adjustment_cmd.finish("本机蓝图已更新，请重新发 /制造 物品名，以新版配方继续预览。")
        await adjustment_cmd.finish(await _show(event, session.recipe, session.count, event.get_plaintext().strip(),
                                               session.values, await _labels(get_service())))
