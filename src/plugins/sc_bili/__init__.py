"""你的 B 站账号发了新视频，就把分享图推送到群里（舰队群和大群）。

每隔几分钟（SC_BILI_PUSH_MINUTES，默认 5）看一次 UID 为 SC_BILI_PUSH_UID 的 UP 主最新投稿。
第一次运行时只把现有的视频记下来、不推送，之后发布的新视频才推。推过的记在 data/bili_push.json，重启不会重复推。
"""

import json
from pathlib import Path
from typing import Any

from nonebot import get_bots, get_driver, get_plugin_config, logger, on_command, require
from nonebot.adapters import Event
from nonebot.adapters import Message as BaseMessage
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment, PrivateMessageEvent
from nonebot.params import CommandArg
from nonebot.rule import Rule

require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

from scdata import DataSourceError, get_service  # noqa: E402
from scdata.brand import is_fleet_group  # noqa: E402
from scdata.card_builder import bili_card  # noqa: E402

from scdata.bilibili import BiliClient  # noqa: E402

_bili: BiliClient | None = None


def get_bili() -> BiliClient:
    global _bili
    if _bili is None:
        _bili = BiliClient()
    return _bili


@get_driver().on_shutdown
async def _close_bili() -> None:
    if _bili is not None:
        await _bili.close()
from .config import Config  # noqa: E402

config = get_plugin_config(Config)
STATE_FILE = Path("data/bili_push.json")
# 记住最近推过 / 见过的这么多个视频就够了
KEEP = 50


def load_state(path: Path | None = None) -> dict[str, Any]:
    path = path or STATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_state(state: dict[str, Any], path: Path | None = None) -> None:
    path = path or STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def new_videos(state: dict[str, Any], uid: int, latest: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """这次拿到的视频里哪些是新的（从旧到新）；顺便更新 state。换了 UID 或第一次运行时只记录、不推送。"""
    seen = set(state.get("seen") or [])
    fresh = [v for v in latest if v["bvid"] not in seen]
    first_time = state.get("uid") != uid
    state["uid"] = uid
    state["seen"] = ([v["bvid"] for v in latest] + [b for b in state.get("seen") or [] if b not in {v["bvid"] for v in latest}])[:KEEP]
    return [] if first_time else list(reversed(fresh))


def push_uid() -> int:
    """要盯的 B 站 UID：私聊「/B站推送 UID」设的优先，其次是 .env.dev 里的 SC_BILI_PUSH_UID。"""
    return int(load_state().get("push_uid") or config.sc_bili_push_uid or 0)


def push_comment(group_id: int) -> str:
    # 舰队群里是舰团长；大群里大家都是公民，不提舰队
    return "舰团长发新视频啦，快去看看～" if is_fleet_group(group_id) else "新视频更新啦，快去看看～"


async def _push(bot: Bot, bvid: str) -> None:
    try:
        video = await get_bili().video(bvid, record=False)
    except DataSourceError as e:
        logger.warning(f"新视频 {bvid} 的详情拿不到：{e}")
        return
    for group in config.sc_bili_push_groups:
        try:
            card = await bili_card(get_service(), video, push_comment(group))
            message: Message | str = Message(MessageSegment.image(card))
        except Exception:  # 分享图画不出来就发文字加链接
            logger.exception(f"新视频分享图生成失败：{bvid}")
            message = f"{push_comment(group)}\n《{video.get('title')}》\n{video.get('url')}"
        from src.plugins.sc_core import send_to_group

        if not await send_to_group(group, message):
            logger.warning(f"新视频推送到群 {group} 失败")
    logger.info(f"推送了新视频《{video.get('title')}》（{bvid}）")


async def check_uploads() -> int:
    """看一次有没有新视频，有就推送；返回推了几个。"""
    uid = push_uid()
    if not uid:
        return 0
    bots = list(get_bots().values())
    if not bots:
        return 0  # 两个机器人都没连上时先不看，免得新视频被记成「见过」却没推出去
    try:
        latest = await get_bili().uploads(uid)
    except DataSourceError as e:
        logger.info(f"查看 B 站新视频失败：{e}")
        return 0
    state = load_state()
    fresh = new_videos(state, uid, latest)
    save_state(state)
    for v in fresh:
        await _push(bots[0], v["bvid"])
    return len(fresh)


@scheduler.scheduled_job("interval", minutes=max(1, config.sc_bili_push_minutes), id="sc_bili_push")
async def _check() -> None:
    await check_uploads()


# ---------- 私聊设置：只有守岸人的主人能用 ----------


async def _is_owner(event: Event) -> bool:
    from src.plugins.sc_core import who

    return who.is_private(event) and bool(config.sc_companion_owner) and who.user_id(event) == str(config.sc_companion_owner)


push_cmd = on_command("B站推送", aliases={"b站推送", "视频推送"}, rule=Rule(_is_owner), priority=5, block=True)

from src.plugins.sc_core import keep_on_napcat  # noqa: E402

keep_on_napcat(push_cmd)  # 舰团长私聊小号管理推送


@push_cmd.handle()
async def _push_cmd(args: BaseMessage = CommandArg()) -> None:
    text = args.extract_plain_text().strip().removeprefix("UID").removeprefix("uid").strip()
    state = load_state()
    if text in ("关", "关闭", "停", "0"):
        state["push_uid"] = 0
        save_state(state)
        await push_cmd.finish("新视频推送关掉了")
    if text.isdigit():
        state["push_uid"] = int(text)
        save_state(state)
        await check_uploads()  # 先把现有的视频记下来，之后发的才推
        await push_cmd.finish(f"好，之后 UID {text} 一发新视频，我就推到群里（每 {config.sc_bili_push_minutes} 分钟看一次）")
    uid = push_uid()
    await push_cmd.finish((f"现在盯着 UID {uid}" if uid else "还没设置要盯的 B 站账号")
                          + "\n设置：/B站推送 <UID>　关闭：/B站推送 关")
