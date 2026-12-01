"""Official QQ member notices during a confirmed primary outage in one bound group."""

import asyncio
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from nonebot import get_bots, get_driver, logger, require
from nonebot.adapters.qq import Bot
from nonebot.adapters.qq.exception import ActionFailed

require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

CONFIG = Path("data/failover-config.json")
PRESENCE = Path("data/primary-presence.json")
STATE = Path("data/failover-state.sqlite3")
ANNOUNCEMENT = "检测到守岸人号舰载AI下线，现启动备份：守岸人号舰载AI（Beta版）。大家有什么问题可以问我。"
STANDBY_ANNOUNCEMENT = "检测到守岸人号舰载AI上线，守岸人号舰载AI（Beta版）进入待机。但群成员仍可使用此Bot进行查询"
MAX_AGE = 60
CONFIRM_INTERVAL = 15
_monitor_task: asyncio.Task | None = None


async def _supervise_monitor() -> None:
    from scdata.primary_dashboard import INTERVAL, run_monitor

    while True:
        try:
            await run_monitor()
        except Exception as exc:
            logger.warning("后台观察器中断，将在 {} 秒后重启：{}", INTERVAL, type(exc).__name__)
        await asyncio.sleep(INTERVAL)


@get_driver().on_startup
async def _start_monitor() -> None:
    global _monitor_task
    if _binding():
        _monitor_task = asyncio.create_task(_supervise_monitor(), name="qq-primary-dashboard")


@get_driver().on_shutdown
async def _stop_monitor() -> None:
    global _monitor_task
    if _monitor_task is not None:
        _monitor_task.cancel()
        await asyncio.gather(_monitor_task, return_exceptions=True)
        _monitor_task = None


def _object(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _binding() -> tuple[str, str, str] | None:
    cfg = _object(CONFIG)
    app = str(cfg.get("beta_app_id") or "").strip()
    group = cfg.get("group_openid")
    name = cfg.get("primary_name")
    if (cfg.get("enabled", True) is True and app.isdecimal()
            and isinstance(group, str) and group.strip()
            and isinstance(name, str) and name.strip()):
        return app, group.strip(), name.strip()
    return None


def is_target_group(bot: Bot, group_openid: str) -> bool:
    binding = _binding()
    return bool(binding and isinstance(bot, Bot) and (bot.self_id, group_openid) == binding[:2])


def _sample(name: str, now: float) -> tuple[float, str]:
    data = _object(PRESENCE)
    stamp, status = data.get("observed_at"), data.get("status")
    if (data.get("primary_name") == name and type(stamp) in (float, int)
            and now - MAX_AGE <= stamp <= now):
        return float(stamp), status if status in ("online", "offline") else "unknown"
    return 0.0, "unknown"


def _observe(binding: tuple[str, str, str], now: float, reserve: bool) -> tuple[bool, str | None]:
    """Check the latest sample and optionally reserve the announcement before any network I/O."""
    stamp, status = _sample(binding[2], now)
    if not stamp and not STATE.exists():
        return False, None
    key = json.dumps(binding, ensure_ascii=False)
    try:
        with closing(sqlite3.connect(STATE, timeout=1)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS outages (
                binding TEXT PRIMARY KEY, last_sample REAL NOT NULL, first_offline REAL,
                claimed REAL, retry_after REAL NOT NULL)""")
            if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                db.execute("ALTER TABLE outages ADD COLUMN phase TEXT NOT NULL DEFAULT 'idle'")
                db.execute("""UPDATE outages SET phase='offline' WHERE claimed IS NOT NULL
                              OR retry_after>0 OR last_sample-first_offline>=?""", (CONFIRM_INTERVAL,))
                db.execute("PRAGMA user_version=1")
            row = db.execute("SELECT last_sample,first_offline,claimed,retry_after,phase FROM outages WHERE binding=?",
                             (key,)).fetchone()
            last, first, claimed, retry_after, phase = row or (0.0, None, None, 0.0, "idle")
            if status == "unknown" or stamp < last:
                first = None
            elif status == "online":
                first = None
                if phase == "offline":
                    phase, claimed, retry_after = "online", None, 0.0
            elif stamp > last and (first is None or stamp - last > MAX_AGE):
                first = stamp
            current = stamp >= last and status != "unknown"
            last = max(last, stamp)
            active = current and status == "offline" and first is not None and stamp - first >= CONFIRM_INTERVAL
            if active and phase != "offline":
                phase, claimed, retry_after = "offline", None, 0.0
            send = None
            if reserve and current and status == phase and claimed is None and now >= retry_after:
                if active or phase == "online":
                    send = phase
            if send:
                claimed = now
            values = (last, first, claimed, retry_after, phase)
            if row != values:
                db.execute("""INSERT OR REPLACE INTO outages
                              (binding,last_sample,first_offline,claimed,retry_after,phase)
                              VALUES(?,?,?,?,?,?)""", (key, *values))
            return active, send
    except sqlite3.Error as exc:
        logger.warning("备份状态无法保存，暂停接替：{}", type(exc).__name__)
        return False, None


def handling_members(bot: Bot, group_openid: str) -> bool:
    binding = _binding()
    if not binding or not isinstance(bot, Bot) or (getattr(bot, "self_id", None), group_openid) != binding[:2]:
        return False
    active, _ = _observe(binding, time.time(), reserve=False)
    return active


@scheduler.scheduled_job("interval", seconds=5, id="sc_primary_presence", max_instances=1, coalesce=True)
async def check_primary() -> None:
    binding = _binding()
    if not binding:
        return
    app, group, _ = binding
    bot = get_bots().get(app)
    if not isinstance(bot, Bot):
        return
    now = time.time()
    _, send = _observe(binding, now, reserve=True)
    if not send:
        return
    try:
        await bot.send_to_group(group_openid=group, message=STANDBY_ANNOUNCEMENT if send == "online" else ANNOUNCEMENT)
    except ActionFailed as exc:
        # An explicit permission denial or rate limit confirms no announcement was delivered.
        if exc.code in (40034100, 40034105, 40054002) or exc.status_code == 429:
            try:
                with closing(sqlite3.connect(STATE, timeout=1)) as db, db:
                    db.execute("UPDATE outages SET claimed=NULL, retry_after=? WHERE binding=? AND claimed=? AND phase=?",
                               (time.time() + 300, json.dumps(binding, ensure_ascii=False), now, send))
            except sqlite3.Error:
                logger.warning("无法记录备份公告重试时间")
            logger.warning("QQ群拒绝备份公告，五分钟后复查；错误码 {}", exc.code)
        else:
            logger.warning("备份公告未获成功确认，避免重复播报；错误码 {}", exc.code)
    except Exception as exc:
        # A timeout may happen after QQ accepted the message. Keep the durable reservation.
        logger.warning("备份公告发送结果未确认，避免重复播报：{}", type(exc).__name__)
    else:
        logger.info("QQ 已接受正式版上线待机公告" if send == "online" else "QQ 已接受正式版离线接替公告")
