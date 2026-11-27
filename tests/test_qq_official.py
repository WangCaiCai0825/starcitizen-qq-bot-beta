def test_onebot_message_translated_for_official_bot():
    from nonebot.adapters.onebot.v11 import Message, MessageSegment
    from nonebot.adapters.qq import Message as QQMessage

    from src.plugins.sc_core import to_qq_message

    msg = MessageSegment.reply(1) + MessageSegment.at(2) + "你好" + MessageSegment.image(b"PNGDATA")
    out = to_qq_message(msg)
    assert isinstance(out, QQMessage)
    assert [s.type for s in out] == ["text", "file_image"]
    assert out[1].data["content"] == b"PNGDATA"
    assert to_qq_message("纯文字") == "纯文字"
    assert to_qq_message(Message(MessageSegment.image("https://x/y.png")))[0].type == "image"


def test_official_group_ids_map_to_real_groups():
    from scdata.brand import is_fleet_group, real_group_id

    assert real_group_id("0000000000000000000000000000aaa1") == 100000001
    assert is_fleet_group("0000000000000000000000000000AAA1") and not is_fleet_group("DEADBEEF")
    assert real_group_id(100000002) == 100000002


async def test_same_image_to_same_group_uploads_once(monkeypatch):
    from types import SimpleNamespace

    from src.plugins import sc_core

    calls = []

    async def fake_upload(self, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(file_info=f"info{len(calls)}", ttl=3600)

    sc_core._upload_cache.clear()
    upload = sc_core._cached_upload(fake_upload, "group_openid", "group")
    a = await upload(None, group_openid="G1", file_type=1, file_data=b"IMG")
    b = await upload(None, group_openid="G1", file_type=1, file_data=b"IMG")
    c = await upload(None, group_openid="G2", file_type=1, file_data=b"IMG")  # 换个群要重新传
    d = await upload(None, group_openid="G1", file_type=1, file_data=b"OTHER")
    assert a is b and a.file_info == "info1" and c.file_info == "info2" and d.file_info == "info3"
    assert len(calls) == 3


def qq_group_event(text: str, member: str = "0000000000000000000000000000BBB1", role: str = "member",
                   group: str = "0000000000000000000000000000AAA1"):
    from nonebot.adapters.qq import GroupAtMessageCreateEvent

    return GroupAtMessageCreateEvent.model_validate({
        "__type__": "GROUP_AT_MESSAGE_CREATE", "event_id": "e1", "id": "m1", "content": text,
        "timestamp": "2026-11-04T10:00:00+08:00", "group_id": group, "group_openid": group,
        "author": {"id": member, "bot": False, "member_openid": member, "member_role": role},
    })


def test_who_reads_official_events():
    from src.plugins.sc_core import who

    me = qq_group_event("/集结", role="owner")
    assert who.group_id(me) == 100000001 and who.user_id(me) == "20000001" and who.role(me) == "owner"
    stranger = qq_group_event("你好", member="ABCDEF0123456789")
    assert who.user_id(stranger) == "ABCDEF0123456789" and who.qq_number(stranger) is None
    assert who.user_name(stranger) == "群友6789" and who.is_official(stranger)
    unknown_group = qq_group_event("你好", group="FFFF")
    assert who.group_id(unknown_group) is None


async def test_official_captain_hands_over_by_roster_number(app, monkeypatch, tmp_path):
    from nonebot.adapters.onebot.v11 import Message, MessageSegment
    from nonebot.adapters.qq import Bot
    from nonebot.adapters.qq.config import BotInfo

    from scdata.beacons import BeaconRequest, BeaconStore, Member
    from src.plugins import sc_core, sc_fleet

    captain = Member("OPENID-CAPTAIN", "原队长")
    successor = Member("OPENID-SUCCESSOR", "接任者")
    other = Member("OPENID-OTHER", "第三名")
    event = qq_group_event(" /集结队长退出并移交 2", member=captain.user_id)
    store = BeaconStore(tmp_path / "official-beacon.db")
    monkeypatch.setattr(sc_core.config, "sc_official_primary", True)
    monkeypatch.setattr(sc_fleet, "_store", store)

    async def render(beacon, notice=None):
        return beacon.creator.user_id.encode()

    monkeypatch.setattr(sc_fleet, "beacon_card", render)
    try:
        beacon = store.create("100000001", captain, BeaconRequest("采矿", 4, ""))
        beacon = store.join(beacon, successor).beacon
        store.join(beacon, other)
        async with app.test_matcher(sc_fleet.transfer_cmd) as ctx:
            bot = ctx.create_bot(base=Bot, bot_info=BotInfo(id="test", secret=""))
            ctx.receive_event(bot, event)
            ctx.should_call_send(event, Message(MessageSegment.image(successor.user_id.encode())))
        updated = store.get(beacon.id)
        assert updated.is_active and updated.creator == successor
        assert updated.everyone == [successor, other]
    finally:
        store.close()




def test_fit_replies_only_trims_for_official_bot():
    from nonebot.matcher import current_event

    from src.plugins.sc_query.common import fit_replies

    parts = [f"p{i}" for i in range(7)]
    token = current_event.set(qq_group_event("/维克洛"))
    try:
        trimmed = fit_replies(parts, "按分类看")
    finally:
        current_event.reset(token)
    assert trimmed[:4] == parts[:4] and len(trimmed) == 5 and "还有 3 张" in trimmed[4] and "按分类看" in trimmed[4]
    assert fit_replies(parts) == parts  # 不是官方机器人（没有当前事件）时原样发


def test_pick_base_model_over_its_variants():
    from dataclasses import dataclass

    from scdata.search import Match, pick

    @dataclass(frozen=True)
    class Ref:
        zh: str
        name: str
        variant: str | None = None

    base = Ref("埃斯佩里亚 徘徊者", "Prowler")
    variants = [Ref("埃斯佩里亚 徘徊者 多功能", "Prowler Utility"), Ref("埃斯佩里亚 徘徊者 多功能 维克洛工作特别版", "Prowler Utility Wikelo")]
    assert pick([Match(base, 96), Match(variants[0], 93), Match(variants[1], 92)]) == base
    # 名字互不包含（同级的不同船）时照样让人选
    a, b = Ref("武藏 货轮 A", "Hull A"), Ref("武藏 货轮 B", "Hull B")
    assert pick([Match(a, 96), Match(b, 96)]) is None
    # 同名的基础款和带后缀的变体同分：选基础款
    plain, bis = Ref("德雷克 黑弯刀", "Cutlass Black"), Ref("德雷克 黑弯刀", "Cutlass Black", "BIS2950")
    assert pick([Match(plain, 100), Match(bis, 100)]) == plain


def test_choice_from_official_list_answered_by_plain_number():
    from nonebot.adapters.onebot.v11 import GroupMessageEvent, Message
    from nonebot.adapters.onebot.v11.event import Sender

    from src.plugins.sc_query import common

    def napcat(text, user=20000001, group=100000001):
        return GroupMessageEvent(time=0, self_id=999, post_type="message", sub_type="normal", user_id=user,
                                 message_type="group", message_id=1, message=Message(text), original_message=Message(text),
                                 raw_message=text, font=0, sender=Sender(user_id=user), to_me=False, group_id=group)

    common._pending.clear()
    # 舰团长（对照表里登记过）在官方机器人那边查出候选：按人记
    common._pending[common._owner_key(qq_group_event("/船 徘徊"))] = common._Pending(["a", "b"], None, 1e18)
    assert common._choice_of(napcat("2"))[2] == 1  # 直接发「2」，小号就能接着回答
    assert common._choice_of(napcat("2", user=123)) is None  # 别人发的数字不算
    assert common._choice_of(napcat("9")) is None  # 超出范围
    # 认不出 QQ 号的人：挂在群名下，群里谁发序号都行
    common._pending.clear()
    common._pending[common._owner_key(qq_group_event("/船 徘徊", member="ABCDEF0123456789"))] = common._Pending(["a"], None, 1e18)
    assert common._choice_of(napcat("1", user=555)) is not None
    assert common._choice_of(napcat("1", group=100000002)) is None  # 别的群不算
    assert common._ats_someone_else(napcat("[CQ:at,qq=20000003] 1"))
    common._pending.clear()
