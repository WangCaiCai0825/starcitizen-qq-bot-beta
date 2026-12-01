"""用 nonebug 模拟多个群友使用集结指令。"""

import sqlite3
import time
from contextlib import closing
from unittest.mock import AsyncMock

import pytest
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.event import Sender
from nonebug import App

from scdata import formatters as fmt
from scdata.beacons import Beacon, BeaconRequest, BeaconStore, Member


def beacon_image(b: Beacon, notice: str | None = None) -> Message:
    """假渲染：把集结的编号、人数、状态和提示写进图片字节，方便断言。"""
    data = f"BEACON#{b.id}:{len(b.members)}/{b.size}:{b.status}:{notice or ''}"
    return Message(MessageSegment.image(data.encode()))


def say(mood: str, title: str) -> Message:
    return Message(MessageSegment.image(f"SAY:{mood}:{title}".encode()))


@pytest.fixture(autouse=True)
def fake_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.plugins import sc_fleet

    async def card(b: Beacon, notice: str | None = None) -> bytes:
        return f"BEACON#{b.id}:{len(b.members)}/{b.size}:{b.status}:{notice or ''}".encode()

    async def listing(beacons: list[Beacon], group_names=None) -> bytes:
        return ("LIST:" + ",".join(str(b.id) for b in beacons)).encode()

    async def say_card(mood, title, lines=None, items=None, hint=None) -> bytes:
        return f"SAY:{mood}:{title}".encode()

    monkeypatch.setattr(sc_fleet, "beacon_card", card)
    monkeypatch.setattr(sc_fleet, "beacon_list_card", listing)
    monkeypatch.setattr(sc_fleet, "say_card", say_card)


@pytest.fixture(autouse=True)
def store(monkeypatch: pytest.MonkeyPatch, tmp_path) -> BeaconStore:
    from src.plugins import sc_fleet

    s = BeaconStore(tmp_path / "fleet.db")
    monkeypatch.setattr(sc_fleet, "_store", s)
    yield s
    s.close()


def msg(text: str, user_id: int, name: str, role: str = "member", message_id: int = 1) -> GroupMessageEvent:
    return GroupMessageEvent(
        time=int(time.time()),
        self_id=123456,
        post_type="message",
        sub_type="normal",
        user_id=user_id,
        message_type="group",
        group_id=20001,
        message_id=message_id,
        message=Message(text),
        original_message=Message(text),
        raw_message=text,
        font=0,
        sender=Sender(user_id=user_id, nickname=name, card=name, role=role),
        to_me=False,
    )


async def test_full_flow_mentions_everyone(app: App, store: BeaconStore, monkeypatch: pytest.MonkeyPatch):
    from scdata import beacons
    from src.plugins.sc_fleet import beacon_cmd, join_cmd

    now = 1_800_000_000.0
    monkeypatch.setattr(beacons.time, "time", lambda: now)
    captain = Member("10001", "舰长")
    card = Beacon(1, "20001", "采矿", 2, "Daymar", captain, now, "open")
    full = Beacon(**{**card.__dict__, "status": "full", "members": [Member("10002", "小明"), Member("10003", "小红")]})

    async with app.test_matcher([beacon_cmd, join_cmd]) as ctx:
        bot = ctx.create_bot(base=Bot)
        create = msg("/集结 采矿 2 Daymar", 10001, "舰长")
        ctx.receive_event(bot, create)
        ctx.should_call_send(create, beacon_image(card), result=None)

        join1 = msg("/加入", 10002, "小明", message_id=2)
        ctx.receive_event(bot, join1)
        joined = Beacon(**{**card.__dict__, "members": [Member("10002", "小明")]})
        ctx.should_call_send(join1, beacon_image(joined, "✅ 小明 加入了集结"), result=None)

        join2 = msg("/加入 1", 10003, "小红", message_id=3)
        ctx.receive_event(bot, join2)
        expected = (
            say("smug", "集结 #1 人齐了，出发！")
            + MessageSegment.at("10001")
            + MessageSegment.at("10002")
            + MessageSegment.at("10003")
        )
        ctx.should_call_send(join2, expected, result=None)


async def test_only_creator_or_admin_can_close(app: App, store: BeaconStore):
    from scdata.beacons import BeaconRequest
    from src.plugins.sc_fleet import close_cmd

    store.create("20001", Member("10001", "舰长"), BeaconRequest("护航", None, ""))

    async with app.test_matcher(close_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        stranger = msg("/结束", 10002, "小明")
        ctx.receive_event(bot, stranger)
        ctx.should_call_send(stranger, say("angry", "只有现任队长或群管理可以结束集结"), result=None)

        admin = msg("/结束 #1", 10009, "群管理", role="admin", message_id=2)
        ctx.receive_event(bot, admin)
        ctx.should_call_send(admin, say("smug", "集结 #1（护航）已结束"), result=None)
    assert store.get(1).status == "closed"


async def test_list_when_empty(app: App):
    from src.plugins.sc_fleet import beacon_cmd

    async with app.test_matcher(beacon_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = msg("/集结", 10001, "舰长")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, say("think", "本群现在没有进行中的集结"), result=None)


async def test_captain_handoff_command_and_permissions(app: App, store: BeaconStore):
    from src.plugins.sc_fleet import beacon_cmd, close_cmd, roster_cmd, transfer_cmd

    beacon = store.create("20001", Member("10001", "原队长"), BeaconRequest("采矿", 6, "Daymar"))
    for i, name in enumerate(("小明", "小红", "小张", "小林"), 2):
        beacon = store.join(beacon, Member(str(10000 + i), name)).beacon
    new_captain = beacon.members[0]
    updated = Beacon(**{**beacon.__dict__, "creator": new_captain, "members": beacon.members[1:]})

    async with app.test_matcher([beacon_cmd, roster_cmd, transfer_cmd, close_cmd]) as ctx:
        bot = ctx.create_bot(base=Bot)
        roster = msg("/集结名单", 10001, "原队长")
        ctx.receive_event(bot, roster)
        ctx.should_call_send(roster, beacon_image(beacon), result=None)
        handoff = msg("/集结队长退出并移交 2", 10001, "原队长", message_id=2)
        ctx.receive_event(bot, handoff)
        ctx.should_call_send(handoff, beacon_image(updated, "原队长 已退出，小明 接任队长"), result=None)
        old_close = msg("/结束", 10001, "原队长", message_id=3)
        ctx.receive_event(bot, old_close)
        ctx.should_call_send(old_close, say("angry", "只有现任队长或群管理可以结束集结"), result=None)
        view = msg("/集结 名单 #1", 10002, "小明", message_id=4)
        ctx.receive_event(bot, view)
        ctx.should_call_send(view, beacon_image(updated), result=None)
        new_close = msg("/结束", 10002, "小明", message_id=5)
        ctx.receive_event(bot, new_close)
        ctx.should_call_send(new_close, say("smug", "集结 #1（采矿）已结束"), result=None)
    assert store.get(beacon.id).status == "closed"
    assert store.get(beacon.id).everyone == [new_captain, *beacon.members[1:]]


async def test_transfer_uses_explicit_rally_number(app: App, store: BeaconStore):
    from src.plugins.sc_fleet import beacon_cmd, transfer_cmd

    captain = Member("10001", "原队长")
    other = store.create("20001", captain, BeaconRequest("采矿", 3, ""))
    selected = store.create("20001", captain, BeaconRequest("护航", 1, ""))
    selected = store.join(selected, Member("10002", "小明")).beacon
    selected = store.join(selected, Member("10003", "小红")).beacon
    expected = Beacon(**{**selected.__dict__, "creator": selected.members[0],
                         "members": selected.waitlist, "waitlist": []})
    async with app.test_matcher([beacon_cmd, transfer_cmd]) as ctx:
        bot = ctx.create_bot(base=Bot)
        handoff = msg("/集结 队长退出并移交 #2 2", 10001, "原队长")
        ctx.receive_event(bot, handoff)
        ctx.should_call_send(handoff, beacon_image(expected, "原队长 已退出，小明 接任队长，候补的 小红 转正"), result=None)
    assert store.get(other.id) == other
    assert store.get(selected.id) == expected


async def test_transfer_requires_valid_target_and_current_captain(app: App, store: BeaconStore):
    from src.plugins.sc_fleet import beacon_cmd, transfer_cmd

    beacon = store.create("20001", Member("10001", "舰长"), BeaconRequest("护航", 5, ""))
    beacon = store.join(beacon, Member("10002", "小明")).beacon
    async with app.test_matcher([beacon_cmd, transfer_cmd]) as ctx:
        bot = ctx.create_bot(base=Bot)
        invalid = msg("/集结队长退出并移交", 10001, "舰长")
        ctx.receive_event(bot, invalid)
        ctx.should_call_send(invalid, "请先用 /集结名单 查看队员编号，再发 /集结队长退出并移交 2。多个集结时用 /集结队长退出并移交 #12 2。", result=None)
        other_admin = msg("/集结队长退出并移交 2", 10009, "群管理", role="admin", message_id=2)
        ctx.receive_event(bot, other_admin)
        ctx.should_call_send(other_admin, "只有现任队长可以移交集结", result=None)
    assert store.active_in_group("20001") == [beacon]


async def test_list_and_leave_reply_with_cards(app: App, store: BeaconStore):
    from scdata.beacons import BeaconRequest
    from src.plugins.sc_fleet import beacon_cmd, leave_cmd

    beacon = store.create("20001", Member("10001", "舰长"), BeaconRequest("护航", 3, ""))
    store.join(beacon, Member("10002", "小明"))

    async with app.test_matcher([beacon_cmd, leave_cmd]) as ctx:
        bot = ctx.create_bot(base=Bot)
        listing = msg("/集结", 10001, "舰长")
        ctx.receive_event(bot, listing)
        ctx.should_call_send(listing, Message(MessageSegment.image(b"LIST:1")), result=None)

        leave = msg("/退出", 10002, "小明", message_id=2)
        ctx.receive_event(bot, leave)
        left = Beacon(**{**store.get(1).__dict__, "members": []})
        ctx.should_call_send(leave, beacon_image(left, "小明 退出了集结"), result=None)


async def test_render_failure_falls_back_to_text(app: App, store: BeaconStore, monkeypatch: pytest.MonkeyPatch):
    from scdata import beacons
    from src.plugins import sc_fleet
    from src.plugins.sc_fleet import beacon_cmd

    async def broken(*_args, **_kwargs) -> bytes:
        raise RuntimeError("浏览器没启动")

    now = 1_800_000_000.0
    monkeypatch.setattr(beacons.time, "time", lambda: now)
    monkeypatch.setattr(sc_fleet, "beacon_card", broken)
    async with app.test_matcher(beacon_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = msg("/集结 护航", 10001, "舰长")
        ctx.receive_event(bot, event)
        beacon = Beacon(1, "20001", "护航", None, "", Member("10001", "舰长"), now, "open")
        ctx.should_call_send(event, Message(MessageSegment.text(fmt.beacon_card(beacon))), result=None)


async def test_bad_id(app: App):
    from src.plugins.sc_fleet import join_cmd

    async with app.test_matcher(join_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = msg("/加入 abc", 10001, "舰长")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, say("angry", "集结编号应写成数字，例如 12 或 #12"), result=None)


async def test_waitlist_and_promotion_mentions(app: App, store: BeaconStore):
    from scdata.beacons import BeaconRequest
    from src.plugins.sc_fleet import join_cmd, leave_cmd

    beacon = store.create("20001", Member("10001", "舰长"), BeaconRequest("护航", 1, ""))
    store.join(beacon, Member("10002", "小明"))

    async with app.test_matcher([join_cmd, leave_cmd]) as ctx:
        bot = ctx.create_bot(base=Bot)
        late = msg("/加入", 10003, "小红")
        ctx.receive_event(bot, late)
        waiting = store.get(1)
        ctx.should_call_send(
            late, beacon_image(waiting, "🕒 已经满员，小红 进了候补（第 1 位），有人退出会自动转正"), result=None
        )

        leave = msg("/退出", 10002, "小明", message_id=2)
        ctx.receive_event(bot, leave)
        promoted = Beacon(**{**waiting.__dict__, "members": [Member("10003", "小红")], "waitlist": []})
        ctx.should_call_send(
            leave, beacon_image(promoted, "小明 退出了，候补的 小红 转正") + MessageSegment.at("10003"), result=None
        )
    assert [m.name for m in store.get(1).members] == ["小红"]


async def test_start_reminder_mentions_team(store: BeaconStore, monkeypatch: pytest.MonkeyPatch):
    from scdata.beacons import BeaconRequest
    from src.plugins import sc_fleet

    start = time.time() + 300
    b = store.create("20001", Member("10001", "舰长"), BeaconRequest("采矿", 3, "", start_at=start), now=start - 3600)
    store.join(b, Member("10002", "小明"))
    sent = []

    class FakeBot(Bot):
        def __init__(self):
            pass

        async def send_group_msg(self, **kwargs):
            sent.append(kwargs)

    import nonebot

    fake = FakeBot()
    monkeypatch.setattr(sc_fleet, "get_bots", lambda: {"x": fake})
    monkeypatch.setattr(nonebot, "get_bots", lambda: {"x": fake})
    await sc_fleet._remind()
    [call] = sent
    ats = [s.data["qq"] for s in call["message"] if s.type == "at"]
    assert call["group_id"] == 20001 and ats == ["10001", "10002"]
    import base64

    card = base64.b64decode(call["message"][0].data["file"].removeprefix("base64://")).decode()
    assert "5 分钟后开始" in card
    sent.clear()
    await sc_fleet._remind()
    assert sent == []  # 只提醒一次


async def test_disconnect_does_not_consume_due_reminder(store: BeaconStore, monkeypatch: pytest.MonkeyPatch):
    from src.plugins import sc_fleet

    start = time.time() + 300
    b = store.create("20001", Member("10001", "舰长"), BeaconRequest("采矿", 3, "", start_at=start), now=start - 3600)
    send = AsyncMock(return_value=True)
    bots = {}
    monkeypatch.setattr(sc_fleet, "get_bots", lambda: bots)
    monkeypatch.setattr(sc_fleet, "send_to_group", send)
    await sc_fleet._remind()
    assert not store.get(b.id).reminded
    bots["online"] = object()
    await sc_fleet._remind()
    await sc_fleet._remind()
    send.assert_awaited_once()


async def test_scheduled_expiry_is_silent(store: BeaconStore, tmp_path, monkeypatch: pytest.MonkeyPatch):
    from src.plugins import sc_fleet

    start = 1_800_000_000.0
    now = start - 3600
    monkeypatch.setattr(time, "time", lambda: now)
    captain = Member("10001", "舰长")
    beacon = store.create("20001", captain, BeaconRequest("采矿", 2, "", start_at=start))
    send = AsyncMock()
    monkeypatch.setattr(sc_fleet, "send_to_group", send)
    job = sc_fleet.scheduler.get_job("sc_beacon_expiry")
    now = start + 5 * 3600
    await job.func()
    with closing(sqlite3.connect(tmp_path / "fleet.db")) as db:
        assert db.execute("SELECT status FROM beacons WHERE id = ?", (beacon.id,)).fetchone() == ("expired",)
    await sc_fleet._remind()
    await job.func()
    send.assert_not_called()


def private(text: str, user_id: int = 777):
    from nonebot.adapters.onebot.v11 import PrivateMessageEvent

    return PrivateMessageEvent(
        time=int(time.time()), self_id=123456, post_type="message", message_type="private", sub_type="friend",
        message_id=1, user_id=user_id, message=Message(text), original_message=Message(text), raw_message=text,
        font=0, sender=Sender(user_id=user_id, nickname="舰团长"), to_me=True,
    )


@pytest.fixture
def owner(monkeypatch: pytest.MonkeyPatch):
    from src.plugins import sc_fleet

    monkeypatch.setattr(sc_fleet.config, "sc_companion_owner", 777)


async def test_owner_manages_rallies_in_private(app: App, store: BeaconStore, owner):
    from scdata.beacons import BeaconRequest
    from src.plugins.sc_fleet import admin_close, admin_kick, admin_list, admin_time

    b = store.create("20001", Member("10001", "舰长"), BeaconRequest("采矿", 1, ""))
    store.join(b, Member("10002", "小明"))
    store.join(store.get(1), Member("10003", "小红"))
    async with app.test_matcher([admin_list, admin_close, admin_kick, admin_time]) as ctx:
        bot = ctx.create_bot(base=Bot)
        listing = private("/集结")
        ctx.receive_event(bot, listing)
        ctx.should_call_api("get_group_list", {}, result=[{"group_id": 20001, "group_name": "黑海岸"}])
        ctx.should_call_send(listing, Message(MessageSegment.image(b"LIST:1")), result=None)

        kick = private("/移出 1 小明")
        ctx.receive_event(bot, kick)
        ctx.should_call_api("send_group_msg", {"group_id": 20001, "message": beacon_image(
            Beacon(**{**store.get(1).__dict__, "members": [Member("10003", "小红")], "waitlist": []}),
            "小明 被管理员移出了集结，候补的 小红 转正") + MessageSegment.at("10003")}, result=None)
        ctx.should_call_send(kick, "已把 小明 移出集结 #1，小红 从候补转正", result=None)

        retime = private("/改时间 1 取消")
        ctx.receive_event(bot, retime)
        ctx.should_call_api("send_group_msg", {"group_id": 20001, "message": beacon_image(
            store.get(1), "⏰ 集结 #1 的开始时间取消了，人齐就出发") + MessageSegment.at("10001") + MessageSegment.at("10003")},
            result=None)
        ctx.should_call_send(retime, "集结 #1 的开始时间取消了，人齐就出发，已经在群里通知队员", result=None)

        close = private("/结束 全部")
        ctx.receive_event(bot, close)
        ctx.should_call_api("send_group_msg", {"group_id": 20001, "message": say("sleepy", "集结 #1（采矿）已由管理员结束")},
                            result=None)
        ctx.should_call_send(close, "结束了 1 个集结：#1", result=None)
    assert store.get(1).status == "closed"


async def test_others_cannot_manage_in_private(app: App, store: BeaconStore, owner):
    from src.plugins.sc_fleet import admin_close

    async with app.test_matcher(admin_close) as ctx:
        bot = ctx.create_bot(base=Bot)
        ctx.receive_event(bot, private("/结束 全部", user_id=10002))
        ctx.should_not_pass_rule(admin_close)


def test_store_find_person_and_wipe(store: BeaconStore):
    from scdata.beacons import BeaconError, BeaconRequest

    b = store.create("g", Member("1", "舰长"), BeaconRequest("采矿", None, ""))
    b = store.join(b, Member("2", "小明同学")).beacon
    b = store.join(b, Member("3", "小明")).beacon
    assert store.find_person(b, "小明").user_id == "3"  # 全名优先
    assert store.find_person(b, "同学").user_id == "2" and store.find_person(b, "@2").user_id == "2"
    with pytest.raises(BeaconError, match="没有"):
        store.find_person(b, "小红")
    assert store.delete_all() == 1 and store.all_active() == []
