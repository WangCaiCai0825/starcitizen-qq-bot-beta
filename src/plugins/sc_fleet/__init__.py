import re
import time

from nonebot import get_bots, get_driver, get_plugin_config, logger, on_command, require
from nonebot.adapters import Event
from nonebot.adapters import Message as BaseMessage
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from nonebot.exception import FinishedException
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata
from nonebot.rule import Rule

require("nonebot_plugin_apscheduler")
from nonebot_plugin_apscheduler import scheduler  # noqa: E402

from scdata import brand  # noqa: E402
from scdata import formatters as fmt  # noqa: E402
from scdata.card_builder import beacon_card, beacon_list_card, say_card  # noqa: E402
from scdata.beacons import Beacon, BeaconError, BeaconStore, Member, parse_request, parse_start, when_text  # noqa: E402

from src.plugins.sc_core import send_to_group  # noqa: E402
from src.plugins.sc_core import who  # noqa: E402

from .config import Config  # noqa: E402

USAGE = """【舰队集结】
/集结 <类型> [人数] [时间] [说明]　发起集结
　例：/集结 采矿 3 今晚21:00 Daymar 缺两个打手
　类型：采矿 打捞 运货 护航 战斗 赏金 医疗 探索（其他写法记为「其他」）
　时间可写 21:00、今晚9点、明天晚上8点半或30分钟后。开始前 10 分钟在群内提醒
/集结　查看本群进行中的集结
/集结名单 [#集结编号]　查看最新名单，1 号是队长，2 号起是正式队员
/集结队长退出并移交 2　当前队长退出，由名单上 2 号队员接任
　多个集结时指定活动，例如 /集结队长退出并移交 #12 2
/加入 [编号]　报名（满员时在群内提醒，之后报名的进候补，有人退出自动转正）
/退出 [编号]　取消报名
/结束 [编号]　现任队长或群管理可手动结束集结
已约时间的集结在开始 5 小时后自动解散，不发群通知；未约时间的集结由队长或群管理结束
群里只有一个集结时可以不写编号"""

__plugin_meta__ = PluginMetadata(
    name="舰队集结",
    description="在群里发起采矿、护航、运货、战斗等组队集结，可约开始时间；群友报名，满员后排候补",
    usage=USAGE,
    config=Config,
)

config = get_plugin_config(Config)
_store: BeaconStore | None = None


def get_store() -> BeaconStore:
    global _store
    if _store is None:
        _store = BeaconStore(config.sc_beacon_db)
    return _store


@get_driver().on_startup
@scheduler.scheduled_job("interval", minutes=1, id="sc_beacon_expiry")
async def _expire_due() -> None:
    """启动时补清离线期间到期的集结，此后定期清理；不依赖 QQ 连接。"""
    get_store().expire_due()


@get_driver().on_shutdown
async def _close_store() -> None:
    global _store
    if _store is not None:
        _store.close()
        _store = None


def _member(event: Event) -> Member:
    return Member(who.user_id(event), who.user_name(event))


async def _is_group(event: Event) -> bool:
    return who.is_group(event)


def _group(event: Event) -> str:
    """集结按真实群号存（两个机器人看到的是同一份）；官方机器人所在的群没登记时报错。"""
    group = who.group_id(event)
    if group is None:
        raise BeaconError("请先在 data/social.local.yaml 的 official_groups 中登记这个官方群，再使用集结命令")
    return str(group)


def _parse_id(text: str) -> int | None:
    """「12」「#12」→ 12；空字符串 → None；其他内容报错。"""
    text = text.strip()
    if not text:
        return None
    if m := re.fullmatch(r"#?(\d{1,9})", text):
        return int(m.group(1))
    raise BeaconError("集结编号应写成数字，例如 12 或 #12")


async def _card(beacon: Beacon, notice: str | None = None) -> Message:
    """集结卡片图片；渲染失败时退回文字版，不耽误报名。"""
    try:
        return Message(MessageSegment.image(await beacon_card(beacon, notice)))
    except Exception:
        logger.exception(f"集结 #{beacon.id} 卡片渲染失败")
        return Message(MessageSegment.text((f"{notice}\n" if notice else "") + fmt.beacon_card(beacon)))


async def _say(mood: str, title: str, lines: list[str] | None = None, fallback: str | None = None) -> Message:
    """守岸人表情回复；渲染失败时退回文字。"""
    try:
        return Message(MessageSegment.image(await say_card(mood, title, lines)))
    except Exception:
        logger.exception(f"集结回复卡片渲染失败：{title}")
        return Message(MessageSegment.text(fallback or "\n".join([title, *(lines or [])])))


async def _list_card(beacons: list[Beacon]) -> Message | str:
    if not beacons:
        return await _say(
            "think",
            "本群现在没有进行中的集结",
            ["发起：/集结 <类型> [人数] [说明]", "例：/集结 采矿 3 Daymar 缺两个打手"],
            fallback=fmt.beacon_list(beacons),
        )
    try:
        return Message(MessageSegment.image(await beacon_list_card(beacons)))
    except Exception:
        logger.exception("集结列表卡片渲染失败")
        return fmt.beacon_list(beacons)


def _at(members: list[Member]) -> Message:
    message = Message()
    for m in members:
        if m.user_id.isdigit():
            message += MessageSegment.at(m.user_id)
    return message


async def _mention_all(beacon: Beacon) -> Message:
    names = "、".join(fmt.beacon_roster(beacon))
    quota = f"{len(beacon.members)}/{beacon.size}" if beacon.size else f"{len(beacon.members)} 人"
    start = f"{when_text(beacon.start_at)} 出发" if beacon.start_at else "出发！"
    message = await _say(
        "smug",
        f"集结 #{beacon.id} 人齐了，{start}",
        [f"{beacon.kind}{' · ' + beacon.note if beacon.note else ''} · {quota}", f"队员：{names}",
         "再报名的会进候补"],
        fallback=fmt.beacon_card(beacon) + "\n人齐了！",
    )
    return message + _at(beacon.everyone)


_in_group = Rule(_is_group)
beacon_cmd = on_command("集结", aliases={"求援", "组队"}, rule=_in_group, priority=10, block=True)
roster_cmd = on_command("集结名单", aliases={("集结", "名单")}, rule=_in_group, priority=10, block=True)
transfer_cmd = on_command("集结队长退出并移交", aliases={("集结", "队长退出并移交")}, rule=_in_group, priority=10, block=True)
join_cmd = on_command("加入", aliases={"报名"}, rule=_in_group, priority=10, block=True)
leave_cmd = on_command("退出", aliases={"取消报名"}, rule=_in_group, priority=10, block=True)
close_cmd = on_command("结束", aliases={"结束集结", "取消集结", "关闭集结"}, rule=_in_group, priority=10, block=True)


@beacon_cmd.handle()
async def _beacon(event: Event, args: BaseMessage = CommandArg()) -> None:
    text = args.extract_plain_text().strip()
    store = get_store()
    try:
        group = _group(event)
        if not text:
            await beacon_cmd.finish(await _list_card(store.active_in_group(group)))
        if text in ("帮助", "help", "?", "？"):
            await beacon_cmd.finish(USAGE)
        message_id = getattr(event, "id", None) if who.is_official(event) else None
        beacon = store.create(group, _member(event), parse_request(text), source_message_id=message_id)
    except BeaconError as e:
        await beacon_cmd.finish(str(e))
    notice = f"⏰ {when_text(beacon.start_at)} 开始，开始前 10 分钟在群内提醒" if beacon.start_at and not beacon.reminded else None
    await beacon_cmd.finish(await _card(beacon, notice))


@roster_cmd.handle()
async def _roster(event: Event, args: BaseMessage = CommandArg()) -> None:
    try:
        beacon = get_store().resolve(_group(event), _parse_id(args.extract_plain_text()))
    except BeaconError as e:
        await roster_cmd.finish(str(e))
    await roster_cmd.finish(await _card(beacon))


@transfer_cmd.handle()
async def _transfer(event: Event, args: BaseMessage = CommandArg()) -> None:
    text = args.extract_plain_text().strip()
    match = re.fullmatch(r"(?:#([0-9]{1,9})\s+)?([0-9]{1,9})", text)
    if not match:
        await transfer_cmd.finish("请先用 /集结名单 查看队员编号，再发 /集结队长退出并移交 2。多个集结时用 /集结队长退出并移交 #12 2。")
    beacon_id = int(match[1]) if match[1] else None
    store = get_store()
    try:
        beacon = store.resolve(_group(event), beacon_id)
        result = store.transfer_and_leave(beacon, who.user_id(event), int(match[2]))
    except BeaconError as e:
        await transfer_cmd.finish(str(e))
    notice = f"{beacon.creator.name} 已退出，{result.beacon.creator.name} 接任队长"
    if result.promoted:
        notice += f"，候补的 {result.promoted.name} 转正"
    await transfer_cmd.finish(await _card(result.beacon, notice))


@join_cmd.handle()
async def _join(event: Event, args: BaseMessage = CommandArg()) -> None:
    store = get_store()
    member = _member(event)
    try:
        beacon = store.resolve(_group(event), _parse_id(args.extract_plain_text()))
        result = store.join(beacon, member)
    except BeaconError as e:
        await join_cmd.finish(await _say("angry", str(e)))
    beacon = result.beacon
    if result.just_filled:
        await join_cmd.finish(await _mention_all(beacon))
    if result.waitlisted:
        pos = beacon.waiting_position(member.user_id)
        await join_cmd.finish(await _card(beacon, f"🕒 已经满员，{member.name} 进了候补（第 {pos} 位），有人退出会自动转正"))
    await join_cmd.finish(await _card(beacon, f"✅ {member.name} 加入了集结"))


@leave_cmd.handle()
async def _leave(event: Event, args: BaseMessage = CommandArg()) -> None:
    store = get_store()
    member = _member(event)
    try:
        beacon = store.resolve(_group(event), _parse_id(args.extract_plain_text()))
        if member.user_id == beacon.creator.user_id:
            raise BeaconError("队长可用 /集结名单 查看队员，再用 /集结队长退出并移交 指定队员编号后退出")
        result = store.leave(beacon, member.user_id)
    except BeaconError as e:
        await leave_cmd.finish(await _say("angry", str(e)))
    if result.promoted is None:
        await leave_cmd.finish(await _card(result.beacon, f"{member.name} 退出了集结"))
    # 候补第一位转正：@ 他一下
    notice = f"{member.name} 退出了，候补的 {result.promoted.name} 转正"
    await leave_cmd.finish(await _card(result.beacon, notice) + _at([result.promoted]))


@close_cmd.handle()
async def _close(event: Event, args: BaseMessage = CommandArg()) -> None:
    store = get_store()
    actor_id = who.user_id(event)
    is_manager = who.role(event) in ("owner", "admin") or actor_id == str(config.sc_companion_owner)
    try:
        beacon = store.resolve(_group(event), _parse_id(args.extract_plain_text()))
        store.close_beacon(beacon, actor_id=None if is_manager else actor_id)
    except BeaconError as e:
        await close_cmd.finish(await _say("angry", str(e)))
    await close_cmd.finish(await _say("smug", f"集结 #{beacon.id}（{beacon.kind}）已结束", ["辛苦了，下次再一起出发"]))


@scheduler.scheduled_job("interval", minutes=1, id="sc_beacon_reminders")
async def _remind() -> None:
    """已约时间的集结在开始前 10 分钟向群内发送提醒。"""
    if not get_bots():
        return
    for beacon in get_store().due_reminders():
        try:
            # 定时任务没有当前事件，按集结所在的群决定卡片署名
            token = brand.fleet_context.set(brand.is_fleet_group(beacon.group_id))
            try:
                minutes = max(0, round(((beacon.start_at or 0) - time.time()) / 60))
                card = await _card(beacon, f"⏰ 集结 #{beacon.id}（{beacon.kind}）{minutes} 分钟后开始，准备上号")
            finally:
                brand.fleet_context.reset(token)
            await send_to_group(int(beacon.group_id), card + _at(beacon.everyone))
        except Exception as e:  # 一个群提醒失败不影响其他集结
            logger.warning(f"集结 #{beacon.id} 开始提醒发送失败：{e}")


# ---------- 私聊管理：只有守岸人的主人（SC_COMPANION_OWNER）能用 ----------

ADMIN_USAGE = """【集结管理（私聊）】
/集结　全部群进行中的集结
/集结 <编号>　看某个集结的详情
/结束 <编号>　结束集结（会在群里通知）；/结束 全部　结束所有集结
/改时间 <编号> <时间>　例：/改时间 3 明天晚上8点；写「取消」去掉时间
/移出 <编号> <名字或QQ>　把人移出集结（候补会自动转正）
/清空集结 确认　删除全部集结记录（包括已经结束的）"""


async def _is_admin_chat(event: Event) -> bool:
    return who.is_private(event) and bool(config.sc_companion_owner) and who.user_id(event) == str(config.sc_companion_owner)


_admin = Rule(_is_admin_chat)
# 比群里的同名指令（10）先处理；只接主人的私聊
admin_list = on_command("集结", aliases={"求援", "组队"}, rule=_admin, priority=5, block=True)
admin_close = on_command("结束", aliases={"结束集结", "取消集结", "关闭集结"}, rule=_admin, priority=5, block=True)
admin_time = on_command("改时间", aliases={"改集结时间"}, rule=_admin, priority=5, block=True)
admin_kick = on_command("移出", aliases={"踢出"}, rule=_admin, priority=5, block=True)
admin_wipe = on_command("清空集结", rule=_admin, priority=5, block=True)

from src.plugins.sc_core import keep_on_napcat  # noqa: E402

keep_on_napcat(admin_list, admin_close, admin_time, admin_kick, admin_wipe)  # 舰团长私聊小号管理集结


async def _group_names() -> dict[str, str]:
    """群号 → 群名（问 NapCat 小号；小号不在时只显示群号）。"""
    napcat = next((b for b in get_bots().values() if isinstance(b, Bot)), None)
    if napcat is None:
        return {}
    try:
        return {str(g["group_id"]): str(g.get("group_name") or g["group_id"]) for g in await napcat.get_group_list()}
    except Exception:  # 拿不到群名就只显示群号
        return {}


async def _tell_group(beacon: Beacon, message: Message) -> None:
    """私聊里改了集结，在集结所在的群里说一声（小号不在时用官方机器人）。"""
    if not await send_to_group(int(beacon.group_id), message):
        logger.warning(f"集结 #{beacon.id} 群通知发送失败")


async def _group_card(beacon: Beacon, notice: str) -> Message:
    """按集结所在的群决定卡片署名（私聊里没有群事件）。"""
    token = brand.fleet_context.set(brand.is_fleet_group(beacon.group_id))
    try:
        return await _card(beacon, notice)
    finally:
        brand.fleet_context.reset(token)


def _id_and_rest(text: str) -> tuple[int, str]:
    parts = text.split(maxsplit=1)
    beacon_id = _parse_id(parts[0]) if parts else None
    if beacon_id is None:
        raise BeaconError("要写集结编号，例如 /改时间 3 今晚9点")
    return beacon_id, parts[1].strip() if len(parts) > 1 else ""


@admin_list.handle()
async def _admin_list(args: BaseMessage = CommandArg()) -> None:
    text = args.extract_plain_text().strip()
    store = get_store()
    if text in ("帮助", "help", "?", "？"):
        await admin_list.finish(ADMIN_USAGE)
    if text and text not in ("全部", "列表"):
        try:
            beacon = store.active(_parse_id(text) or 0)
        except BeaconError as e:
            await admin_list.finish(str(e))
        group = (await _group_names()).get(beacon.group_id, beacon.group_id)
        await admin_list.finish(await _group_card(beacon, f"所在群：{group}"))
    beacons = store.all_active()
    if not beacons:
        await admin_list.finish("现在没有进行中的集结\n\n" + ADMIN_USAGE)
    try:
        await admin_list.finish(Message(MessageSegment.image(await beacon_list_card(beacons, await _group_names()))))
    except FinishedException:
        raise
    except Exception:
        logger.exception("集结管理列表渲染失败")
        await admin_list.finish(fmt.beacon_list(beacons))


@admin_close.handle()
async def _admin_close(args: BaseMessage = CommandArg()) -> None:
    text = args.extract_plain_text().strip()
    store = get_store()
    try:
        targets = store.all_active() if text == "全部" else [store.active(_parse_id(text) or 0)] if text else []
    except BeaconError as e:
        await admin_close.finish(str(e))
    if not targets:
        await admin_close.finish("写要结束的集结编号，例如 /结束 3；全部结束发 /结束 全部")
    ended = []
    for beacon in targets:
        try:
            store.close_beacon(beacon)
        except BeaconError as e:
            if text != "全部":
                await admin_close.finish(str(e))
            continue  # 前一个群发送通知期间，此集结可能已到期。
        ended.append(f"#{beacon.id}")
        await _tell_group(beacon, await _say("sleepy", f"集结 #{beacon.id}（{beacon.kind}）已由管理员结束", ["下次再一起出发"]))
    if not ended:
        await admin_close.finish("现在没有进行中的集结")
    await admin_close.finish(f"结束了 {len(ended)} 个集结：" + "、".join(ended))


@admin_time.handle()
async def _admin_time(args: BaseMessage = CommandArg()) -> None:
    store = get_store()
    try:
        beacon_id, rest = _id_and_rest(args.extract_plain_text())
        beacon = store.active(beacon_id)
        if rest in ("取消", "无", "不定"):
            start_at = None
        else:
            start_at, _ = parse_start(rest)
            if start_at is None:
                raise BeaconError("没看懂时间，可以写 21:00、今晚9点、明天晚上8点半、30分钟后")
        beacon = store.set_start(beacon, start_at)
    except BeaconError as e:
        await admin_time.finish(str(e))
    when = f"改成 {when_text(start_at)}" if start_at else "取消了，人齐就出发"
    await _tell_group(beacon, await _group_card(beacon, f"⏰ 集结 #{beacon.id} 的开始时间{when}") + _at(beacon.everyone))
    await admin_time.finish(f"集结 #{beacon.id} 的开始时间{when}，已经在群里通知队员")


@admin_kick.handle()
async def _admin_kick(args: BaseMessage = CommandArg()) -> None:
    store = get_store()
    try:
        beacon_id, who = _id_and_rest(args.extract_plain_text())
        beacon = store.active(beacon_id)
        person = store.find_person(beacon, who)
        result = store.leave(beacon, person.user_id)
    except BeaconError as e:
        await admin_kick.finish(str(e))
    notice = f"{person.name} 被管理员移出了集结"
    message = await _group_card(result.beacon, notice + (f"，候补的 {result.promoted.name} 转正" if result.promoted else ""))
    await _tell_group(result.beacon, message + (_at([result.promoted]) if result.promoted else Message()))
    await admin_kick.finish(f"已把 {person.name} 移出集结 #{beacon.id}" + (f"，{result.promoted.name} 从候补转正" if result.promoted else ""))


@admin_wipe.handle()
async def _admin_wipe(args: BaseMessage = CommandArg()) -> None:
    if args.extract_plain_text().strip() != "确认":
        await admin_wipe.finish("会删除全部集结记录（包括已经结束的），确定的话发：/清空集结 确认")
    await admin_wipe.finish(f"删掉了 {get_store().delete_all()} 个集结记录")
