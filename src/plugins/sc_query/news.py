"""RSI 官方资料查询和 QQ 群补丁、商店、官网新闻播报。"""

import asyncio
import hashlib
from collections.abc import Awaitable
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

from nonebot import get_adapter, get_bots, get_plugin_config, logger, on_command, require
from nonebot.adapters import Message as BaseMessage
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.adapters.qq import Adapter as QQAdapter
from nonebot.adapters.qq import Bot as QQBot
from nonebot.adapters.qq import MessageSegment as QQSegment
from nonebot.adapters.qq.exception import ActionFailed, AuditException
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from pydantic import BaseModel

require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

from scdata import DataSourceError, brand, get_service, patch_summary  # noqa: E402
from scdata import news_briefs, store_alerts, subscriber_alerts, subscriber_cards  # noqa: E402
from scdata.subscriber_promotions import promotion_month  # noqa: E402
from scdata.alert_state import AlertState  # noqa: E402
from scdata.sources import spectrum_motd  # noqa: E402
from scdata.news_caption import brief_body, brief_caption  # noqa: E402
from scdata.card_builder import (  # noqa: E402
    ccu_card,
    manufacturer_card,
    news_card,
    official_brief_card,
    patch_summary_card,
    warbond_card,
    wbccu_card,
)

from .cards import panel_image  # noqa: E402
from .common import guard  # noqa: E402

STORE_URL = "https://robertsspaceindustries.com/pledge/"
COMM_LINK_URL = "https://robertsspaceindustries.com/comm-link"
PATCH_URL = "https://robertsspaceindustries.com/spectrum/community/SC/forum/190048"


class NewsConfig(BaseModel):
    # 官方机器人主动播报的群；与主机器人上下线及成员通知无关。
    sc_news_push_groups: list[int] = []
    sc_news_push_minutes: int = 10
    # 新补丁推送时附中文翻译总结：用本机 Ollama 的模型（不走 DeepSeek 这类收费接口）
    sc_patch_summary: bool = True
    sc_patch_summary_model: str = "gpt-oss:20b"
    sc_ollama_url: str = "http://127.0.0.1:11434"


config = get_plugin_config(NewsConfig)
STATE_FILE = Path("data/official_alerts.sqlite3")

ccu_cmd = on_command("ccu", aliases={"CCU", "升级", "升级包", "在售"}, priority=10, block=True)
maker_cmd = on_command("船厂", aliases={"厂商", "制造商", "船厂查询"}, priority=10, block=True)
wbccu_cmd = on_command("wbccu", aliases={"WBccu", "WBCCU", "打折升级", "wb升级", "WB升级"}, priority=10, block=True)
wb_cmd = on_command("wb", aliases={"WB", "Wb", "战争债券", "官网wb", "官网WB", "实时wb", "实时WB"}, priority=10, block=True)
news_cmd = on_command("更新", aliases={"补丁", "新闻", "官方新闻", "patch", "更新日志"}, priority=10, block=True)
article_cmd = on_command("官网新闻", priority=10, block=True)
summary_cmd = on_command("补丁总结", aliases={"补丁翻译", "更新总结", "补丁中文", "翻译补丁"}, priority=10, block=True)


async def _finish_card(matcher: type[Matcher], render: Awaitable[bytes | str], title: str) -> None:
    reply = await guard(matcher, panel_image(render, title))
    await matcher.finish(reply)


async def _finish_query(matcher: type[Matcher], render, urls: str) -> None:
    image, text = await guard(matcher, render)
    card = Message(MessageSegment.image(image)) if image is not None else text
    await _send_presented(matcher.send, card, text, urls)
    await matcher.finish()


@ccu_cmd.handle()
async def _ccu(args: BaseMessage = CommandArg()) -> None:
    await _finish_card(ccu_cmd, ccu_card(get_service(), args.extract_plain_text()), "舰船升级")


@maker_cmd.handle()
async def _maker(args: BaseMessage = CommandArg()) -> None:
    await _finish_card(maker_cmd, manufacturer_card(get_service(), args.extract_plain_text()), "船厂")


@wbccu_cmd.handle()
async def _wbccu() -> None:
    await _finish_query(wbccu_cmd, wbccu_card(get_service(), with_text=True), STORE_URL)


@wb_cmd.handle()
async def _wb() -> None:
    await _finish_query(wb_cmd, warbond_card(get_service(), with_text=True), STORE_URL)


@news_cmd.handle()
async def _news(args: BaseMessage = CommandArg()) -> None:
    if args.extract_plain_text().strip() == "资料":
        from scdata.card_builder import _kook_panel
        from scdata.production_data import catalog_meta, reference_versions
        svc = get_service()
        reference = reference_versions(svc)
        sections = []
        for channel in ("LIVE", "PTU"):
            meta = catalog_meta(svc, channel)
            lines = ["本机查询资料　" + (meta.get("version") or "尚无同版本数据"),
                     "SCMDB 网页资料　" + (reference.get(channel) or "暂未核验")]
            if meta.get("delta"):
                lines.append(meta["previous"] + " → " + meta["version"] + "　" + meta["delta"])
            sections.append(dict(kind="text", title=channel, paragraphs=lines))
        await _finish_card(news_cmd, _kook_panel(dict(title="任务、制造与矿产资料版本", sections=sections,
            source="Star Citizen Wiki · SCMDB 版本清单　scmdb.net")), "资料版本")
    await _finish_query(news_cmd, news_card(get_service(), with_text=True), PATCH_URL + "\n" + COMM_LINK_URL)


@article_cmd.handle()
async def _latest_article() -> None:
    svc = get_service()
    articles = await guard(article_cmd, svc.commlinks())
    if not articles:
        await article_cmd.finish("官网新闻列表暂时为空。")
    latest = articles[0]
    if promotion_month(latest):
        payload = await guard(article_cmd, subscriber_alerts.monthly_payload(AlertState(STATE_FILE), svc, latest))
        await _send_subscriber(article_cmd.send, payload)
    else:
        brief = await guard(article_cmd, news_briefs.commlink_brief(svc, latest))
        await _send_brief(article_cmd.send, brief)
    await article_cmd.finish()


# ---------- 补丁说明的中文翻译总结 ----------

_summary_lock = asyncio.Lock()  # 推送和群友查询同时要总结时排队，同一篇只翻一次
_CHANNEL_NAME = {"LIVE": "正式服", "PTU": "测试服", "EPTU": "测试服（早期）", "Hotfix": "热修复"}
_CHANNEL_WORDS = {"正式服": "LIVE", "live": "LIVE", "测试服": "PTU", "ptu": "PTU", "eptu": "EPTU", "热修复": "Hotfix"}


async def summary_for(svc: Any, note: Any) -> "patch_summary.PatchSummary | None":
    """核对补丁正文；只复用当前原文对应的总结。"""
    async with _summary_lock:
        cached = patch_summary.load_cache().get(str(note.id))
        if cached is None and not config.sc_patch_summary:
            return None
        try:
            text = await svc.patch_note_text(note)
        except DataSourceError as e:
            logger.info(f"拿不到补丁说明正文：{e}")
            return None
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if cached is not None and cached.source_digest == digest:
            return cached
        if not config.sc_patch_summary:
            return None
        summary = await patch_summary.summarize(text, ollama_url=config.sc_ollama_url, model=config.sc_patch_summary_model)
        if summary is not None:
            summary.source_digest = digest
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
async def _summary(args: BaseMessage = CommandArg()) -> None:
    svc = get_service()
    notes = await guard(summary_cmd, svc.patch_notes())
    note = pick_note(notes, args.extract_plain_text())
    if note is None:
        await summary_cmd.finish("没找到对应的补丁说明，发 /补丁总结 看最新一篇，或者 /补丁总结 5.0、/补丁总结 测试服")
    if config.sc_patch_summary and str(note.id) not in patch_summary.load_cache():
        await summary_cmd.send(f"正在翻译总结《{note.title}》，大约要一两分钟……")
    summary = await summary_for(svc, note)
    if summary is None:
        brief = await guard(summary_cmd, news_briefs.patch_brief(svc, note))
        await _send_brief(summary_cmd.send, brief)
        await summary_cmd.finish()
    await _finish_query(summary_cmd, patch_summary_card(note, summary, with_text=True), note.url)


# ---------- 自动播报 ----------


async def _check_feed(state, source, fetch_page, brief, groups, on_new=None, capture=None):
    items = {str(item.id): item for item in await fetch_page()}
    first_page_size = len(items)
    if not items:
        return "首页为空"
    new_ids = state.unseen(source, items)
    # 刚启动时只记录眼前的一页。断线期间如整页都是新文章，向前翻到上次见过的位置。
    page = 1
    while len(new_ids) == len(items):
        page += 1
        older = {str(item.id): item for item in await fetch_page(page)}
        older = {item_id: item for item_id, item in older.items() if item_id not in items}
        if not older:
            break
        unseen = set(state.unseen(source, older))
        for item_id, item in older.items():
            if item_id not in unseen:
                break
            items[item_id] = item
            new_ids.append(item_id)
        if len(unseen) < len(older):
            break
    handled = capture(state, source, items.values()) if capture else set()
    messages = {}
    for item_id in reversed(new_ids):
        if item_id in handled:
            continue
        try:
            messages[item_id] = await brief(items[item_id])
        except Exception as exc:
            logger.warning("资讯简报暂未生成：{} {} ({})", source, item_id, type(exc).__name__)
            # 同批次可能跨页。提前确认首页会让下次追赶错过更旧页的失败项。
            return "简报生成失败，保留下次重试"
    if state.observe_feed(source, items, groups, messages, handled=handled) and on_new:
        on_new()
    return f"首页 {first_page_size} 条"


async def _check_store(state, svc, groups):
    snapshot = await store_alerts.fetch_store_snapshot(svc)
    state.observe_store("wb", snapshot, groups,
                        lambda old, new: store_alerts.format_store_batches(store_alerts.compare_store(old, new)))
    ships = sum(offer["kind"] == "ship" for offer in snapshot.values())
    return f"整船 WB {ships} 个，WB CCU {len(snapshot) - ships} 个"


async def _check_motd(state, svc, groups):
    source = "spectrum_sc_testing_chat"
    history = await spectrum_motd.fetch_motd_history(svc.client)
    if not history:
        raise DataSourceError("SC Feed", "测试频道公告列表为空")
    revision = state.motd_revision(source)
    updates = history[-1:] if revision is None else [entry for entry in history if entry.updated_at > revision]
    queued = 0
    for entry in updates:
        lines = entry.text.splitlines()
        changes = state.motd_changes(source, entry.updated_at, lines)
        message = await news_briefs.motd_brief(changes, entry.url) if changes else ""
        added = state.observe_motd(source, entry.updated_at, lines, groups, message, expected_changes=changes)
        if changes and not added and (state.motd_revision(source) or 0) < entry.updated_at:
            raise DataSourceError("测试频道每日公告", "本次修订尚未入队，保留下次重试")
        queued += added
    return f"读取 {len(history)} 版，加入推送队列 {queued} 条"


_push_client: QQBot | None = None


def _official_bot():
    """群推送使用官方 HTTP 接口，接收事件的网关可以独立重连。"""
    global _push_client
    connected = next((b for b in get_bots().values() if isinstance(b, QQBot)), None)
    if connected is not None:
        return connected
    try:
        adapter = get_adapter(QQAdapter)
    except ValueError:
        return None
    accounts = adapter.qq_config.qq_bots
    if len(accounts) != 1:
        return None
    account = accounts[0]
    if _push_client is None or _push_client.adapter is not adapter or _push_client.bot_info is not account:
        _push_client = QQBot(adapter, account.id, account)
        logger.info("QQ 网关尚未就绪，待发资讯将通过本账号的官方 HTTP 接口投递")
    return _push_client


def _rejected_url(error: ActionFailed) -> bool:
    detail = "".join((error.message or "").casefold().split())
    has_url = any(term in detail for term in ("url", "域名", "链接", "link", "domain"))
    denied = any(term in detail for term in ("未报备", "未经报备", "未配置", "未备案", "不允许", "不在白名单",
                                             "notallowed", "notinwhitelist", "notregistered", "notpermitted"))
    return has_url and denied


def _rejected_media(error: ActionFailed) -> bool:
    detail = (error.message or "").lower()
    return error.status_code == 413 or (error.status_code == 400 and any(
        token in detail for token in ("图片", "富媒体", "file_info", "image", "media", "file type", "文件类型")
    ))


async def _send_presented(send, card: Message | str, fallback: str, urls: str, *,
                          blocked_links_note: str = "QQ 未许可原文链接，可在 RSI 官网按标题查找。"):
    """将图片与原文作为一条消息提交。超时或待审时交由原来的投递队列处理。"""
    if isinstance(card, Message):
        try:
            await send(card + MessageSegment.text(urls) if urls else card)
            return
        except ActionFailed as exc:
            if urls and _rejected_url(exc):
                try:
                    await send(card)
                    return
                except ActionFailed as image_error:
                    if not _rejected_media(image_error):
                        raise
                urls = ""
            elif not _rejected_media(exc):
                raise
        text = fallback
    else:
        text = card
    with_links = "\n".join(value for value in (text, urls) if value)
    try:
        await send(with_links)
    except ActionFailed as exc:
        if not urls or not _rejected_url(exc):
            raise
        body = "\n".join(line for line in text.splitlines() if "https://" not in line)
        await send(body + "\n" + blocked_links_note)


async def _send_brief(send, message):
    body = brief_body(message)
    try:
        card = Message(MessageSegment.image(await official_brief_card(message)))
    except Exception as exc:
        logger.warning("资讯卡片渲染失败，改发文字 ({})", type(exc).__name__)
        card = body
    else:
        card += MessageSegment.text(brief_caption(body))
    await _send_presented(send, card, body, "")


async def _send_subscriber(send, payload):
    image = await subscriber_cards.render_subscriber_card(payload)
    card = Message(MessageSegment.image(image)) + MessageSegment.text(subscriber_cards.subscriber_caption(payload))
    await _send_presented(send, card, subscriber_cards.subscriber_text(payload), "")


async def _deliver_one(bot, group, message):
    from src.plugins.sc_core import to_qq_message

    openid = brand.official_group_openid(group)
    if not openid:
        raise ValueError("目标群缺少官方机器人群标识")

    async def send(content):
        qq_message = QQSegment.text(content) if isinstance(content, str) else to_qq_message(content)
        return await bot.send_to_group(group_openid=openid, message=qq_message)

    payload = subscriber_alerts.unpack(message)
    if payload is None:
        await _send_brief(send, message)
        return
    # Keep the source data queued if the local renderer fails; QQ can retry the card.
    await _send_subscriber(send, payload)


async def deliver_alerts():
    groups = config.sc_news_push_groups
    bot = _official_bot()
    if not groups or bot is None:
        return 0
    state = AlertState(STATE_FILE)
    sent = 0
    for group in dict.fromkeys(groups):
        if not brand.official_group_openid(group):
            logger.warning("资讯播报缺少目标群映射：{}", group)
            continue
        for _ in range(3):
            delivery = state.claim(group)
            if delivery is None:
                break
            try:
                payload = subscriber_alerts.unpack(delivery.text)
                if payload and subscriber_alerts.expired(payload):
                    state.ack(delivery)
                    continue
                await _deliver_one(bot, group, delivery.text)
            except AuditException as exc:
                state.record_audit(delivery, str(exc.audit_id))
                logger.info("QQ 已受理资讯审核：群 {}，通知 {}", group, delivery.id)
                continue
            except ActionFailed as exc:
                logger.warning("QQ 未接受资讯：群 {}，通知 {}，错误码 {}", group, delivery.id, exc.code)
                # 单条正文不合规格时允许其他资讯先发；权限、限流和网络错误一起退避。
                content_error = exc.status_code == 400 and exc.code not in (40034100, 40034105, 40054002)
                state.retry(delivery, delay_seconds=3600 if content_error else 600, group_wide=not content_error)
                break
            except Exception as exc:
                logger.warning("资讯尚未取得 QQ 成功回执：群 {}，通知 {} ({})", group, delivery.id, type(exc).__name__)
                state.retry(delivery, delay_seconds=600)
                break
            if state.ack(delivery):
                sent += 1
                logger.info("QQ 已接受资讯播报：群 {}，通知 {}", group, delivery.id)
                if payload:
                    logger.info("QQ 已接受订阅卡片 {} {}", payload["kind"], payload.get("month") or "、".join(payload["ships"]))
            else:
                logger.warning("收到 QQ 回执时通知的发送权已过期：群 {}，通知 {}", group, delivery.id)
                break
    return sent


def _production_patch_check(svc):
    from scdata.production_data import flag_patch
    flag_patch(svc)
    job = scheduler.get_job("sc_production_sync")
    if job and scheduler.running:
        job.modify(next_run_time=datetime.now(timezone.utc))


async def check_news():
    groups = config.sc_news_push_groups
    if not groups:
        return
    svc = get_service()
    state = AlertState(STATE_FILE)
    tasks = {
        "补丁": _check_feed(state, "patches", svc.patch_notes, partial(news_briefs.patch_brief, svc), groups,
                          partial(_production_patch_check, svc), subscriber_alerts.capture_feed),
        "官网新闻": _check_feed(state, "commlinks", svc.commlinks, partial(news_briefs.commlink_brief, svc), groups,
                              capture=subscriber_alerts.capture_feed),
        "测试频道每日公告": _check_motd(state, svc, groups),
        "商店": _check_store(state, svc, groups),
    }
    results = await asyncio.gather(*tasks.values(), return_exceptions=True)
    reports = []
    for name, result in zip(tasks, results):
        if isinstance(result, Exception):
            logger.warning("本次{}检测失败，保留上次记录：{} ({})", name, type(result).__name__, str(result)[:160])
        else:
            reports.append(f"{name} {result}")
    if reports:
        logger.info("RSI 本轮检测：{}", "；".join(reports))


@scheduler.scheduled_job("interval", minutes=max(5, config.sc_news_push_minutes), id="sc_news_push",
                         next_run_time=datetime.now(timezone.utc), misfire_grace_time=300, max_instances=1, coalesce=True)
async def _check():
    await check_news()


@scheduler.scheduled_job("interval", minutes=1, id="sc_subscriber_updates", max_instances=1, coalesce=True,
                         next_run_time=datetime.now(timezone.utc), misfire_grace_time=300)
async def _prepare_subscriber_alerts():
    if config.sc_news_push_groups:
        await subscriber_alerts.check(AlertState(STATE_FILE), get_service(), config.sc_news_push_groups)


@scheduler.scheduled_job("interval", minutes=1, id="sc_news_delivery", max_instances=1, coalesce=True)
async def _send_pending():
    await deliver_alerts()
