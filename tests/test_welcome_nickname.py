from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from nonebot.adapters.qq import Bot, GroupJoinRequestEvent, GroupMemberAddEvent, GroupMemberRemoveEvent
from nonebot.adapters.qq.exception import ActionFailed
from nonebot.adapters.qq.models.qq import GroupMemberInfo
from nonebot.drivers import Response


GROUP = "TEST_GROUP"
MEMBER = "TEST_MEMBER"
KOOK = "87654321"


def member_event(event_type=GroupMemberAddEvent):
    return event_type.model_validate({
        "group_openid": GROUP, "member_openid": MEMBER, "event_id": "event-1",
        "timestamp": datetime.now(timezone.utc),
    })


def join_request(nickname, *, group=GROUP, member=MEMBER, age=timedelta()):
    return GroupJoinRequestEvent.model_validate({
        "group_openid": group, "member_openid": member, "join_request_id": "request-1",
        "apply_at": datetime.now(timezone.utc) - age, "apply_source": "self_apply", "username": nickname,
    })


@pytest.fixture
def welcome_rig(monkeypatch):
    from scdata import brand
    from src.plugins import sc_core, sc_social

    bot = Mock(spec=Bot)
    bot.self_id = "TEST_BETA"
    bot.send_to_group = AsyncMock()
    bot.get_group_member = AsyncMock(return_value=GroupMemberInfo(member_openid=MEMBER, username="资料昵称", bot=False))
    card = AsyncMock(return_value="测试卡片")
    monkeypatch.setattr(sc_social, "_card", card)
    monkeypatch.setattr(sc_social, "_join_names", {})
    monkeypatch.setattr(sc_social, "_takeover_events", {})
    monkeypatch.setattr(sc_social, "_lookup_blocked_until", 0.0)
    monkeypatch.setattr(sc_social, "is_target_group", lambda b, g: b.self_id == bot.self_id and g == GROUP)
    monkeypatch.setattr(sc_social, "handling_members", lambda b, g: b.self_id == bot.self_id and g == GROUP)
    monkeypatch.setattr(sc_core.config, "sc_official_primary", True)
    monkeypatch.setattr(brand, "real_group_id", lambda group: 20001 if group == GROUP else None)
    monkeypatch.setitem(sc_social.config, "groups", {20001: {"kook": {"server_id": KOOK}}})
    return sc_social, bot, card


async def test_join_request_name_preferred_and_scoped(welcome_rig):
    social, bot, card = welcome_rig
    await social._remember_join_request(bot, join_request("申请昵称"))
    await social._remember_join_request(bot, join_request("其他成员", member="OTHER_MEMBER"))
    await social._remember_join_request(bot, join_request("其他群", group="OTHER_GROUP"))
    await social._remember_join_request(Mock(self_id="OTHER_BOT"), join_request("其他机器人"))
    event = member_event()
    await social._official_welcome(bot, event)
    await social._official_welcome(bot, event)
    bot.get_group_member.assert_not_awaited()
    bot.send_to_group.assert_awaited_once()
    card.assert_awaited_once()
    _, title, lines = card.await_args.args
    assert "申请昵称" in title and any(KOOK in line for line in lines)


@pytest.mark.parametrize("request_age", ["absent", "arrived_late", "waited_for_approval"])
async def test_missing_or_expired_request_uses_single_member_lookup(welcome_rig, monkeypatch, request_age):
    social, bot, card = welcome_rig
    event = member_event()
    if request_age == "arrived_late":
        await social._remember_join_request(bot, join_request("已过期", age=timedelta(hours=25)))
    elif request_age == "waited_for_approval":
        await social._remember_join_request(bot, join_request("初次申请时的昵称"))
        approved = datetime.now(timezone.utc) + timedelta(hours=25)
        monkeypatch.setattr(social.time, "time", approved.timestamp)
        event = event.model_copy(update={"timestamp": approved})
    await social._official_welcome(bot, event)
    bot.get_group_member.assert_awaited_once_with(group_openid=GROUP, member_openid=MEMBER)
    _, title, lines = card.await_args.args
    assert "资料昵称" in title and any(KOOK in line for line in lines)


@pytest.mark.parametrize("result", ["forbidden", "timeout", "wrong_member", "no_name"])
async def test_unavailable_or_mismatched_name_keeps_welcome_card(welcome_rig, result):
    social, bot, card = welcome_rig
    if result == "forbidden":
        bot.get_group_member.side_effect = ActionFailed(Response(403, content=b'{"code":11253}'))
    elif result == "timeout":
        bot.get_group_member.side_effect = TimeoutError()
    elif result == "wrong_member":
        bot.get_group_member.return_value = GroupMemberInfo(member_openid="OTHER_MEMBER", username="路人", bot=False)
    else:
        bot.get_group_member.return_value = GroupMemberInfo(member_openid=MEMBER, username=None, bot=False)
    await social._official_welcome(bot, member_event())
    _, title, lines = card.await_args.args
    assert title == "欢迎加入本群！" and any(KOOK in line for line in lines)
    bot.send_to_group.assert_awaited_once()


async def test_standby_and_farewell_do_not_query_nickname(welcome_rig, monkeypatch):
    social, bot, card = welcome_rig
    with monkeypatch.context() as m:
        m.setattr(social, "handling_members", lambda b, g: False)
        await social._official_welcome(bot, member_event())
        card.assert_not_awaited()
        bot.send_to_group.assert_not_awaited()
    await social._official_farewell(bot, member_event(GroupMemberRemoveEvent))
    bot.get_group_member.assert_not_awaited()
    card.assert_awaited_once()
    assert all(KOOK not in line for line in card.await_args.args[2])
    bot.send_to_group.assert_awaited_once()
