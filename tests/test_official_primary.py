"""官方机器人为主（sc_official_primary）：群里的功能交给官方机器人，小号只留做不到的和 DeepSeek 相关的。"""

import pytest
from nonebot.adapters.onebot.v11 import Bot as OneBot
from nonebot.adapters.qq import Bot as QQBot
from nonebot.adapters.qq import GroupAtMessageCreateEvent, GroupMemberAddEvent


@pytest.fixture
def primary(monkeypatch: pytest.MonkeyPatch):
    from src.plugins import sc_core

    monkeypatch.setattr(sc_core.config, "sc_official_primary", True)


class FakeOneBot(OneBot):
    def __init__(self, fail: bool = False):  # noqa: D107 不连真的 NapCat
        self.sent: list = []
        self.fail = fail

    async def send_group_msg(self, **kwargs):
        if self.fail:
            raise RuntimeError("offline")
        self.sent.append(kwargs)


class FakeQQBot(QQBot):
    def __init__(self, fail: bool = False):  # noqa: D107
        self.sent: list = []
        self.fail = fail

    async def send_to_group(self, **kwargs):
        if self.fail:
            raise RuntimeError("code=40034105, message=主动消息失败, 无权限")
        self.sent.append(kwargs)


def test_routing_by_bot(primary):
    from src.plugins.sc_core import handled_by
    from src.plugins.sc_fleet import admin_list, beacon_cmd
    from src.plugins.sc_query.help import help_cmd
    from src.plugins.sc_social import meme, welcome

    napcat, official = FakeOneBot(), FakeQQBot()
    for m in (help_cmd, beacon_cmd, meme):  # 群里的普通功能：小号不管，官方机器人管
        assert not handled_by(napcat, m) and handled_by(official, m)
    for m in (admin_list, welcome):  # 舰团长私聊管理、进群欢迎兜底：小号照常
        assert handled_by(napcat, m)


def test_routing_off_means_everyone_handles_everything():
    from src.plugins.sc_core import handled_by
    from src.plugins.sc_query.help import help_cmd

    assert handled_by(FakeOneBot(), help_cmd) and handled_by(FakeQQBot(), help_cmd)




async def test_push_tries_official_first_then_napcat(primary, monkeypatch: pytest.MonkeyPatch):
    import nonebot

    from scdata import brand
    from src.plugins import sc_core

    group = 100000001
    assert brand.official_group_openid(group)
    napcat, official = FakeOneBot(), FakeQQBot(fail=True)
    monkeypatch.setattr(nonebot, "get_bots", lambda: {"n": napcat, "q": official})
    assert await sc_core.send_to_group(group, "hi")
    assert napcat.sent == [{"group_id": group, "message": "hi"}]  # 官方机器人没有主动消息权限，小号补发

    napcat2, official2 = FakeOneBot(), FakeQQBot()
    monkeypatch.setattr(nonebot, "get_bots", lambda: {"n": napcat2, "q": official2})
    assert await sc_core.send_to_group(group, "hi")
    assert len(official2.sent) == 1 and napcat2.sent == []  # 官方机器人发得出去就不用小号


async def test_group_member_join_is_silent_by_default(primary):
    from scdata import brand
    from src.plugins import sc_social

    bot = FakeQQBot()
    for group_openid in (*brand.official_groups(), "UNKNOWN_GROUP"):
        event = GroupMemberAddEvent.model_validate({
            "timestamp": "2026-11-27T12:00:00+08:00",
            "group_openid": group_openid,
            "member_openid": "NEW_MEMBER",
            "event_id": "JOIN",
        })
        await sc_social._official_welcome(bot, event)
    assert bot.sent == []


async def test_welcome_official_first_napcat_backs_off(primary, monkeypatch: pytest.MonkeyPatch, welcome_enabled):
    from types import SimpleNamespace as NS

    from scdata import brand
    from src.plugins import sc_social

    async def say_card(mood, title, lines=None, items=None, hint=None) -> bytes:
        return b"card"

    async def napcat_online() -> bool:
        return True

    monkeypatch.setattr(sc_social, "say_card", say_card)
    monkeypatch.setattr(sc_social, "napcat_online", napcat_online)
    monkeypatch.setattr(sc_social, "OFFICIAL_WAIT_SECONDS", 0)
    sc_social._official_sent.clear()
    group = 100000002
    openid = brand.official_group_openid(group)
    assert not await sc_social.official_did("welcome", group)  # 官方机器人还没发，小号要补

    official = FakeQQBot()
    await sc_social._official_member_card("welcome", "welcome", official, NS(group_openid=openid, event_id="E1"))
    assert len(official.sent) == 1  # 小号在线也是官方机器人先发
    assert await sc_social.official_did("welcome", group)  # 小号看到官方机器人发过了，不再发
    assert not await sc_social.official_did("farewell", group)

    sc_social._official_sent.clear()
    await sc_social._official_member_card("farewell", "o7", FakeQQBot(fail=True), NS(group_openid=openid, event_id="E2"))
    assert not await sc_social.official_did("farewell", group)  # 官方机器人发不出去，小号补上


def test_meme_rule_accepts_at_message_to_official_bot():
    import asyncio

    from src.plugins.sc_social import _is_keyword

    event = GroupAtMessageCreateEvent.model_validate({
        "__type__": "GROUP_AT_MESSAGE_CREATE", "id": "m1", "content": " o7 ", "timestamp": "2026-11-19T00:00:00+08:00",
        "author": {"id": "u", "bot": False, "member_openid": "U1", "member_role": "member"},
        "group_id": "G1", "group_openid": "G1",
    })
    assert asyncio.run(_is_keyword(event))


def test_choice_hint_follows_mode(primary):
    from src.plugins.sc_query.common import choice_hint

    assert "@守岸人" in choice_hint()
