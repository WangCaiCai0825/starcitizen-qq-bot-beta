from nonebot import logger, on_command
from nonebot.adapters import Message
from nonebot.adapters.qq.exception import ActionFailed, ApiNotAvailable
from nonebot.params import CommandArg

from scdata import DataSourceError, get_service
from scdata.beacons import TZ
from scdata.card_builder import CITIZEN_NOT_FOUND, citizen_card, citizen_link_card, citizen_not_found_card, org_card, org_link_card
from scdata.formatters import organization
from scdata.sources.rsi_web import HANDLE_RE, SID_RE, CitizenAccessDenied, citizen_url, org_url

from .cards import panel_image, say
from .common import guard

citizen_cmd = on_command("玩家", aliases={"公民", "查人"}, priority=10, block=True)
org_cmd = on_command("舰队", aliases={"组织"}, priority=10, block=True)

# 「/舰队 SID 介绍」附上完整的介绍、历史、宣言和章程
_FULL_WORDS = ("介绍", "详细", "详情", "全部")


async def _send_citizen_entry(handle: str, error: DataSourceError, show_links: bool) -> None:
    url = citizen_url(handle)
    if isinstance(error, CitizenAccessDenied):
        reason = "RSI 官网限制了机器人访问，暂时无法确认这名玩家的档案。"
    else:
        reason = f"暂时无法读取 RSI 玩家档案（{error.detail or '官网未返回资料'}）。"
    text = f"{reason}\n玩家 {handle} 的官网入口\n{url}"
    if show_links:
        try:
            await citizen_cmd.send(text)
            return
        except (ActionFailed, ApiNotAvailable):
            logger.warning("QQ 未接受玩家官网文字链接，改发入口卡片")

    image = await panel_image(citizen_link_card(handle, url, reason), "玩家官网入口")
    if isinstance(image, Message):
        try:
            await citizen_cmd.send(image)
            return
        except (ActionFailed, ApiNotAvailable):
            logger.warning("QQ 未接受玩家官网入口卡片，改发文字指引")
    await citizen_cmd.send(f"{reason}\n请在浏览器打开 RSI 官网，在域名后输入 /citizens/{handle}")


@citizen_cmd.handle()
async def _citizen(args: Message = CommandArg()) -> None:
    handle = args.extract_plain_text().strip()
    if HANDLE_RE.fullmatch(handle):
        svc = get_service()
        try:
            citizen = await svc.citizen(handle)
        except DataSourceError as error:
            await _send_citizen_entry(handle, error, svc.settings.show_links)
            return
        if citizen is not None:
            await citizen_cmd.finish(await guard(citizen_cmd, panel_image(citizen_card(svc, citizen), f"玩家 {handle}")))

    try:
        reply = await panel_image(citizen_not_found_card(), "玩家未找到")
        if isinstance(reply, Message):
            await citizen_cmd.finish(reply)
    except (DataSourceError, ActionFailed, ApiNotAvailable) as error:
        logger.warning(f"玩家未找到提示卡不可用（{type(error).__name__}），改发文字")
    await citizen_cmd.finish(CITIZEN_NOT_FOUND)


def _org_options(text: str) -> tuple[str, bool]:
    head, _, last = text.rpartition(" ")
    if head and last in _FULL_WORDS:
        return head.strip(), True
    return text, False


# /舰队 后面什么都不写时，展示本舰队并附一句欢迎加入
HOME_FLEET_SID = "125848202"
HOME_FLEET_WELCOME = "欢迎加入黑海岸驻斯坦顿分部！在 RSI 官网搜索舰队 SID 125848202 即可申请加入。"


@org_cmd.handle()
async def _org(args: Message = CommandArg()) -> None:
    text = args.extract_plain_text().strip()
    notice = None
    if not text or text in _FULL_WORDS:
        sid, full, notice = HOME_FLEET_SID, bool(text), HOME_FLEET_WELCOME
    else:
        sid, full = _org_options(text)
    if not SID_RE.fullmatch(sid):
        await org_cmd.finish(
            await say(
                "think",
                "用法：/舰队 <舰队 SID> [介绍]",
                ["SID 是官网舰队页地址 /orgs/ 后面那一段，例如 /舰队 QUQU", "末尾加「介绍」会附上完整的介绍、历史、宣言和章程"],
            )
        )
    svc = get_service()
    sid = sid.upper()
    try:
        org = await svc.org(sid)
    except DataSourceError as error:
        reason = f"暂时无法读取 RSI 舰队档案（{error.detail or '官网未返回资料'}）。"
        logger.warning("舰队 {} 官网读取失败：{}", sid, error.detail)
        entry = await panel_image(org_link_card(sid, org_url(sid), reason), "舰队官网入口")
        if isinstance(entry, Message):
            try:
                await org_cmd.finish(entry)
            except (ActionFailed, ApiNotAvailable):
                logger.warning("QQ 未接受舰队官网入口卡，改发文字")
        await org_cmd.finish(f"{reason}\n可在 RSI 官网的「组织」页面搜索 SID：{sid}。")
    if org is None:
        await org_cmd.finish(
            await say("cry", f"官网上没有找到 SID 为「{sid.upper()}」的舰队", ["SID 是官网舰队页地址 /orgs/ 后面那一段"])
        )
    if org.cached_at is not None:
        stamp = org.cached_at.astimezone(TZ).strftime("%Y-%m-%d %H:%M")
        notice = f"官网暂时无法刷新，以下为 {stamp}（北京时间）保存的官网资料。" + (notice or "")
    image = await panel_image(org_card(svc, org, full, notice), f"舰队 {sid}")
    if isinstance(image, Message):
        try:
            await org_cmd.finish(image)
        except (ActionFailed, ApiNotAvailable):
            logger.warning("QQ 未接受舰队 {} 资料卡，改发文字", sid)
    summary = organization(org, show_links=False)
    await org_cmd.finish(f"{summary}\n{notice}" if notice else summary)
