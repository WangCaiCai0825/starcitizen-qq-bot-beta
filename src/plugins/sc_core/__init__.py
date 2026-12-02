import asyncio
import json
import time
from pathlib import Path
from datetime import datetime, timezone

from nonebot import get_driver, get_plugin_config, logger, require
from nonebot.plugin import PluginMetadata

require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

from scdata import SCService, Settings, get_service, init_service  # noqa: E402
from scdata.card_builder import card_cache, prerender_all  # noqa: E402
from scdata.renderer import close_renderer  # noqa: E402
from scdata.production_data import refresh_catalogs  # noqa: E402

from .config import Config  # noqa: E402

from nonebot.matcher import current_event  # noqa: E402

from scdata import brand  # noqa: E402


def _current_group() -> int | None:
    """当前处理的事件来自哪个群（私聊、定时任务返回 None）。"""
    try:
        return getattr(current_event.get(), "group_id", None)
    except LookupError:
        return None


# 卡片署名按群区分：舰队群署舰队名，其他群只署舰载 AI
brand.group_resolver = _current_group

__plugin_meta__ = PluginMetadata(
    name="星际公民数据核心",
    description="管理数据源客户端、缓存和每日数据刷新，供其他星际公民插件使用",
    usage="无指令",
    config=Config,
)

config = get_plugin_config(Config)
driver = get_driver()


# ---------- 发送超时不算失败 ----------
# QQ 上传图片慢时，NapCat 会先报「sendMsg Timeout」，但消息通常过一会儿还是发出去了。
# 当成失败的话，群友会以为卡了再发一次，结果同一张图出现两遍；这里只记警告，不抛错、不重发。

from nonebot.adapters.onebot.v11 import Bot as _OneBot  # noqa: E402
from nonebot.adapters.onebot.v11.exception import ActionFailed  # noqa: E402

_original_send = _OneBot.send


def is_send_timeout(error: ActionFailed) -> bool:
    text = str(error)
    return "Timeout" in text and "sendMsg" in text


async def _send_tolerating_timeout(self, event, message, **kwargs):
    try:
        return await _original_send(self, event, message, **kwargs)
    except ActionFailed as e:
        if not is_send_timeout(e):
            raise
        logger.warning("QQ 发送超时（消息通常稍后仍会送达，不重发）")
        return None


if not getattr(_OneBot.send, "_tolerates_timeout", False):
    _send_tolerating_timeout._tolerates_timeout = True
    _OneBot.send = _send_tolerating_timeout


# ---------- QQ 官方机器人：把 OneBot 格式的消息翻译过去 ----------
# 各个功能都是按 NapCat（OneBot V11）写的：图片是 base64 字节、有 @ 和引用回复。
# 官方机器人发送前在这里转换：文字照发，图片走官方的上传接口，它做不到的（@、引用、语音、表情）去掉。

import base64  # noqa: E402

from nonebot.adapters.onebot.v11 import Message as _OBMessage  # noqa: E402
from nonebot.adapters.onebot.v11 import MessageSegment as _OBSegment  # noqa: E402
from nonebot.adapters.qq import Bot as _QQBot  # noqa: E402
from nonebot.adapters.qq import Message as _QQMessage  # noqa: E402
from nonebot.adapters.qq import MessageSegment as _QQSegment  # noqa: E402


def to_qq_message(message):
    """OneBot 的消息 → 官方机器人的消息；本来就是官方格式或纯文字的原样返回。"""
    if isinstance(message, _OBSegment):
        message = _OBMessage(message)
    if not isinstance(message, _OBMessage):
        return message
    out = _QQMessage()
    for seg in message:
        if seg.type == "text":
            out += _QQSegment.text(seg.data.get("text", ""))
        elif seg.type == "image":
            file = seg.data.get("file")
            if isinstance(file, bytes):
                out += _QQSegment.file_image(file)
            elif isinstance(file, str) and file.startswith("base64://"):
                out += _QQSegment.file_image(base64.b64decode(file.removeprefix("base64://")))
            elif isinstance(file, str) and file.startswith(("http://", "https://")):
                out += _QQSegment.image(file)
        # at / reply / record / face 这类官方机器人发不了，直接略过
    return out


_original_qq_send = _QQBot.send


async def _qq_send(self, event, message, **kwargs):
    return await _original_qq_send(self, event, to_qq_message(message), **kwargs)


if not getattr(_QQBot.send, "_translates_onebot", False):
    _qq_send._translates_onebot = True
    _QQBot.send = _qq_send


# ---------- 官方机器人为主：哪个机器人处理哪些功能 ----------
# 打开 sc_official_primary 后，小号收到的消息和通知默认都不处理（不回复、不发言，降低被风控的概率），
# 只有登记在 NAPCAT_KEEPS 里的照常处理；登记在 OFFICIAL_SKIPS 里的官方机器人不处理（DeepSeek 相关）。

from nonebot.exception import IgnoredException  # noqa: E402
from nonebot.message import run_preprocessor  # noqa: E402

NAPCAT_KEEPS: set[type] = set()
OFFICIAL_SKIPS: set[type] = set()


def keep_on_napcat(*matchers: type, official: bool = True) -> None:
    """官方机器人为主时这些功能小号也照常处理；official=False 表示官方机器人不处理（只在小号上）。"""
    NAPCAT_KEEPS.update(matchers)
    if not official:
        OFFICIAL_SKIPS.update(matchers)


def official_primary() -> bool:
    return bool(config.sc_official_primary)


def handled_by(bot, matcher_class: type) -> bool:
    """这个机器人在官方机器人为主模式下处理不处理这个功能。"""
    if not official_primary():
        return True
    if isinstance(bot, _OneBot):
        return matcher_class in NAPCAT_KEEPS
    if isinstance(bot, _QQBot):
        return matcher_class not in OFFICIAL_SKIPS
    return True


@run_preprocessor
async def _route_by_bot(bot, matcher) -> None:
    if not handled_by(bot, type(matcher)):
        raise IgnoredException("官方机器人为主：这个功能不由这个机器人处理")


# 官方机器人发图要先把整张图上传到 QQ 服务器（几百 KB，要好几秒），上传结果 file_info 在有效期（ttl）内可以重复用。
# 船、物品这类卡片一天内是同一张图：同一张图发到同一个群时直接用上次的 file_info，省掉上传。
import hashlib  # noqa: E402

_upload_cache: dict[tuple[str, str, int, str], tuple[float, object]] = {}


def _cached_upload(original, target_key: str, kind: str):
    async def upload(self, **kwargs):
        data = kwargs.get("file_data")
        if data is None:
            return await original(self, **kwargs)
        raw = data if isinstance(data, bytes) else str(data).encode()
        key = (kind, str(kwargs.get(target_key)), int(kwargs.get("file_type") or 0), hashlib.sha1(raw).hexdigest())
        now = time.time()
        if (hit := _upload_cache.get(key)) and hit[0] > now:
            return hit[1]
        started = time.monotonic()
        result = await original(self, **kwargs)
        logger.info(f"官方机器人上传图片 {len(raw) // 1024} KB，用了 {time.monotonic() - started:.1f} 秒")
        ttl = getattr(result, "ttl", None) or 0
        if getattr(result, "file_info", None) and ttl > 120:
            _upload_cache[key] = (now + ttl - 60, result)
            # 过期的顺手清掉，免得越攒越多
            for k in [k for k, (expiry, _) in _upload_cache.items() if expiry <= now]:
                del _upload_cache[k]
        return result

    upload._cached = True
    return upload


if not getattr(_QQBot.post_group_files, "_cached", False):
    _QQBot.post_group_files = _cached_upload(_QQBot.post_group_files, "group_openid", "group")
    _QQBot.post_c2c_files = _cached_upload(_QQBot.post_c2c_files, "openid", "c2c")
_background: set[asyncio.Task] = set()


@driver.on_startup
async def _start() -> None:
    service = init_service(
        Settings(
            cache_dir=config.sc_cache_dir,
            alias_file=config.sc_alias_file,
            uex_token=config.sc_uex_token or None,
            http_proxy=config.sc_http_proxy or None,
            show_links=config.sc_show_links,
        )
    )
    # 后台预热索引、补齐当天的预生成图片，不阻塞机器人启动
    task = asyncio.create_task(_warm_and_prerender(service))
    _background.add(task)
    task.add_done_callback(_background.discard)
    logger.info("星际公民数据服务已启动，正在后台加载索引")


async def _warm_and_prerender(service: SCService) -> None:
    await service.warm_up()
    if service.database() is None:
        logger.info("首次运行，正在建立本地游戏数据库（全部飞船和物品，约需几分钟）")
    if await service.ensure_database():
        card_cache(service).invalidate()
    await _prerender(service)


async def _prerender(service: SCService) -> None:
    started = time.monotonic()
    logger.info("开始预生成今天的船卡片和清单图片")
    try:
        await prerender_all(service)
    except Exception as e:  # 预生成失败不影响正常查询，查询时会按需生成
        logger.opt(exception=e).error("图片预生成中断")
        return
    logger.info(f"图片预生成完成，用时 {time.monotonic() - started:.0f} 秒")


@driver.on_shutdown
async def _stop() -> None:
    await get_service().close()
    await close_renderer()


@scheduler.scheduled_job("cron", hour=5, minute=17, id="sc_refresh_static")
async def _refresh() -> None:
    logger.info("开始每日刷新星际公民基础数据")
    service = get_service()
    await service.rebuild_database()
    await service.refresh_static()
    # 价格等缓存也一起清掉，让新一天的图片用最新数据生成
    service.memo.clear()
    card_cache(service).invalidate()
    await _prerender(service)


@scheduler.scheduled_job("cron", minute="17,47", id="sc_production_sync", max_instances=1, coalesce=True,
                         next_run_time=datetime.now(timezone.utc), misfire_grace_time=300)
async def _production_sync() -> None:
    try:
        await refresh_catalogs(get_service())
    except Exception as exc:
        logger.warning("制造与任务数据更新中断，下次继续使用已验证的数据重试：{}", str(exc)[:200])


# ---------- 给自动看护（watchdog.py）报平安 ----------

HEALTH_FILE = Path("data/health.json")


@scheduler.scheduled_job("interval", minutes=1, id="sc_health")
async def _report_health() -> None:
    """每分钟写一次：机器人还活着、QQ 连着没有、小号在不在线。看护程序据此判断要不要重启。"""
    from nonebot import get_bots

    # 只看 NapCat 小号（OneBot V11）；官方机器人连着不代表小号在线
    bots = [b for b in get_bots().values() if isinstance(b, _OneBot)]
    online = False
    for bot in bots:
        try:
            status = await bot.call_api("get_status")
            online = bool(status.get("online")) or online
        except Exception:  # 调不通就当不在线
            pass
    HEALTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    HEALTH_FILE.write_text(json.dumps({"at": time.time(), "connected": bool(bots), "online": online}), encoding="utf-8")


# ---------- 主动给群发消息：先用 NapCat 小号，小号不在时用官方机器人 ----------


async def send_to_group(group: int, message) -> bool:
    """推送、提醒这类主动消息：NapCat 小号在线就用小号发；小号掉线或被封时改用官方机器人
    （官方机器人主动发群消息有每天的条数上限，发不出去时记日志）。返回发出去没有。"""
    from nonebot import get_bots

    from scdata.brand import official_group_openid

    bots = list(get_bots().values())
    napcat = next((b for b in bots if isinstance(b, _OneBot)), None)
    official = next((b for b in bots if isinstance(b, _QQBot)), None)
    openid = official_group_openid(group)

    async def by_napcat() -> bool:
        if napcat is None:
            return False
        try:
            await napcat.send_group_msg(group_id=int(group), message=message)
            return True
        except Exception as e:
            logger.warning(f"NapCat 给群 {group} 发消息失败：{e}")
            return False

    async def by_official() -> bool:
        if official is None or openid is None:
            return False
        try:
            await official.send_to_group(group_openid=openid, message=to_qq_message(message))
            return True
        except Exception as e:
            # 40034105 = 没有主动发群消息的权限（开放平台没开通），这是常态，不算异常
            log = logger.info if "40034105" in str(e) else logger.warning
            log(f"官方机器人给群 {group} 主动发消息失败：{e}")
            return False

    # 官方机器人为主时先让官方机器人发，发不出去（没有主动消息权限）再用小号
    order = (by_official, by_napcat) if official_primary() else (by_napcat, by_official)
    for send in order:
        if await send():
            return True
    return False
