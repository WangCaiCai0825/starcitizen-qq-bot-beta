"""用 nonebug 模拟群消息，验证指令从解析到回复的完整流程（数据层用假服务代替）。"""

import time
from dataclasses import dataclass

import pytest
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.event import Sender
from nonebug import App

import scdata
from scdata import AnyRef, Settings, VehicleRef
from scdata import formatters as fmt
from scdata.localization import Localization
from scdata.search import Match
from scdata.sources.rsi_web import Citizen, MainOrg, Organization

BLACK = VehicleRef("drak-cutlass-black", "Cutlass Black", "Drake Cutlass Black", "DRAK_Cutlass_Black", "德雷克 黑弯刀")
RED = VehicleRef("drak-cutlass-red", "Cutlass Red", "Drake Cutlass Red", "DRAK_Cutlass_Red", "德雷克 红弯刀")
CITIZEN = Citizen(
    handle="Blackshore-Tuner", moniker="Blackshore-Tuner", record="#4033004", badge=None, enlisted="Oct 23, 2024",
    location="China, Zhejiang", fluency="Chinese", main_org=MainOrg("Blackshores Stanton Branch", "125848202", "调律者"),
    org_hidden=False, url="https://robertsspaceindustries.com/citizens/Blackshore-tuner",
)
ORG = Organization(
    sid="125848202", name="Blackshores Stanton Branch", members=50, model="Organization", commitment="Casual",
    primary_focus="Exploration", secondary_focus="Bounty Hunting", exclusive=False,
    url="https://robertsspaceindustries.com/orgs/125848202",
    sections={"description": ["黑海岸的故事。"], "manifesto": ["我们的宣言。"]},
)
DETAIL = {
    "name": "Cutlass Black",
    "game_name": "Drake Cutlass Black",
    "class_name": "DRAK_Cutlass_Black",
    "game_description": {"zh_CN": "定位：多用途\n德雷克宣称黑弯刀低成本易维护。"},
}


@dataclass
class FakeService:
    settings: Settings = Settings(show_links=False)

    async def find_vehicles(self, query: str):
        if query == "黑弯刀":
            return [Match(BLACK, 100.0)]
        if query == "弯刀":
            return [Match(BLACK, 95.0), Match(RED, 95.0)]
        return []

    async def find_any(self, query: str, kinds=("vehicle", "item", "commodity")):
        if query == "黑弯刀" and "vehicle" in kinds:
            return [Match(AnyRef("vehicle", BLACK), 100.0)]
        return []

    async def vehicle_detail(self, ref: VehicleRef):
        return {**DETAIL, "game_name": ref.game_name, "class_name": ref.class_name}

    async def localization(self):
        return Localization.empty()

    async def size_class_stats(self):
        return {}

    async def image_data_uri(self, url):
        return None

    async def citizen(self, handle: str):
        return CITIZEN if handle.casefold() == "blackshore-tuner" else None

    async def org(self, sid: str):
        return ORG if sid == "125848202" else None


class FakeRenderer:
    async def screenshot(self, html: str, **kwargs) -> bytes:
        if "星际公民舰队助手" in html:
            return b"HELP"
        if "公民档案" in html:
            return b"CITIZEN"
        if "星际公民 · 舰队" in html:
            return b"ORG" + (b"+FULL" if "<h2>宣言" in html else b"") + (b"+WELCOME" if "欢迎加入黑海岸驻斯坦顿分部" in html else b"")
        # 用标题区分是哪艘船的卡片
        name = "红弯刀" if "红弯刀" in html else "黑弯刀"
        for part, label in (("1", "1/2 战斗篇"), ("2", "2/2 系统篇")):
            if label in html:
                return f"DETAIL{part}:{name}".encode()
        return b"CARD:" + (name + ("+背景" if "<h2>背景</h2>" in html else "")).encode()


async def fake_say_card(mood, title, lines=None, items=None, hint=None) -> bytes:
    return f"SAY:{mood}:{title}:{len(items or [])}".encode()


def say(mood: str, title: str, items: int = 0) -> Message:
    """守岸人表情回复卡片（测试里用表情 + 标题代替图片内容）。"""
    return Message(MessageSegment.image(f"SAY:{mood}:{title}:{items}".encode()))


def card(name: str) -> Message:
    return Message(MessageSegment.image(b"CARD:" + name.encode()))


@pytest.fixture(autouse=True)
def fake_service(monkeypatch: pytest.MonkeyPatch, tmp_path) -> FakeService:
    from src.plugins.sc_query import common

    from scdata import card_builder
    from src.plugins.sc_query import cards as cards_module
    from src.plugins.sc_query import help as help_module

    common._pending.clear()
    # 缓存目录指向临时目录，测试不往项目的 data/cache 里写图
    service = FakeService(settings=Settings(show_links=False, cache_dir=tmp_path))
    monkeypatch.setattr(scdata, "_service", service)
    monkeypatch.setattr(card_builder, "get_renderer", lambda: FakeRenderer())
    monkeypatch.setattr(help_module, "get_renderer", lambda: FakeRenderer())
    monkeypatch.setattr(help_module, "_cached", {})
    monkeypatch.setattr(cards_module, "say_card", fake_say_card)
    return service


def group_message(text: str, user_id: int = 10001, message_id: int = 1) -> GroupMessageEvent:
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
        sender=Sender(user_id=user_id, nickname="测试舰长", card=""),
        to_me=False,
    )


async def test_help(app: App):
    from src.plugins.sc_query.help import help_cmd

    async with app.test_matcher(help_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/帮助")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, Message(MessageSegment.image(b"HELP")), result=None)
        ctx.should_finished(help_cmd)


async def test_ship_unique_match_replies_detail(app: App, fake_service: FakeService):
    from src.plugins.sc_query.lookups import ship_cmd

    async with app.test_matcher(ship_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/船 黑弯刀")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, card("黑弯刀"), result=None)
        ctx.should_finished(ship_cmd)


CANDIDATES = say("think", "找到多个与「弯刀」相关的舰船", items=2)


async def test_ship_candidates_then_choose(app: App):
    from src.plugins.sc_query.common import choice_matcher
    from src.plugins.sc_query.lookups import ship_cmd


    async with app.test_matcher([ship_cmd, choice_matcher]) as ctx:
        bot = ctx.create_bot(base=Bot)
        first = group_message("/船 弯刀")
        ctx.receive_event(bot, first)
        ctx.should_call_send(first, CANDIDATES, result=None)
        ctx.should_finished(ship_cmd)

        reply = group_message("2", message_id=2)
        ctx.receive_event(bot, reply)
        ctx.should_call_send(reply, card("红弯刀"), result=None)
        ctx.should_finished(choice_matcher)


async def test_other_messages_are_not_swallowed_after_candidates(app: App):
    """回归：列出候选后，同一个人发的其他指令必须照常处理，不能被「等待选择」吞掉。"""
    from src.plugins.sc_query.common import choice_matcher
    from src.plugins.sc_query.lookups import ship_cmd

    async with app.test_matcher([ship_cmd, choice_matcher]) as ctx:
        bot = ctx.create_bot(base=Bot)
        first = group_message("/船 弯刀")
        ctx.receive_event(bot, first)
        ctx.should_call_send(first, CANDIDATES, result=None)

        chat = group_message("今晚谁一起跑商", message_id=2)
        ctx.receive_event(bot, chat)
        ctx.should_not_pass_rule(choice_matcher)

        again = group_message("/船 黑弯刀", message_id=3)
        ctx.receive_event(bot, again)
        ctx.should_not_pass_rule(choice_matcher)
        ctx.should_call_send(again, card("黑弯刀"), result=None)


async def test_choice_only_for_same_member(app: App):
    from src.plugins.sc_query.common import choice_matcher
    from src.plugins.sc_query.lookups import ship_cmd

    async with app.test_matcher([ship_cmd, choice_matcher]) as ctx:
        bot = ctx.create_bot(base=Bot)
        first = group_message("/船 弯刀", user_id=10001)
        ctx.receive_event(bot, first)
        ctx.should_call_send(first, CANDIDATES, result=None)

        other = group_message("1", user_id=10002, message_id=2)
        ctx.receive_event(bot, other)
        ctx.should_not_pass_rule(choice_matcher)


async def test_ship_no_argument_shows_usage(app: App):
    from src.plugins.sc_query.lookups import ship_cmd

    async with app.test_matcher(ship_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/船")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, say("think", "用法：/船 <船名> [详细] [背景]，中英文都行"), result=None)
        ctx.should_finished(ship_cmd)


async def test_ship_not_found(app: App):
    from src.plugins.sc_query.lookups import ship_cmd

    async with app.test_matcher(ship_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/船 不存在的船")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, say("cry", "没有找到与「不存在的船」相关的舰船"), result=None)
        ctx.should_finished(ship_cmd)


async def test_natural_where_to_buy(app: App):
    from src.plugins.sc_query.natural import where_matcher

    async with app.test_matcher(where_matcher) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("请问黑弯刀在哪买？")
        ctx.receive_event(bot, event)
        # 自然语言问法直接回复舰船卡片（卡片上有购买 / 租赁地点）
        ctx.should_call_send(event, card("黑弯刀"), result=None)
        ctx.should_finished(where_matcher)


async def test_natural_ignores_unrelated_chat(app: App):
    from src.plugins.sc_query.natural import price_matcher, where_matcher

    async with app.test_matcher([where_matcher, price_matcher]) as ctx:
        bot = ctx.create_bot(base=Bot)
        for i, text in enumerate(["这个多少钱", "今晚在哪集合买菜", "/船 黑弯刀在哪买"], 1):
            event = group_message(text, message_id=i)
            ctx.receive_event(bot, event)


async def test_ship_with_story(app: App):
    from src.plugins.sc_query.lookups import ship_cmd

    async with app.test_matcher(ship_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/船 黑弯刀 背景")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, card("黑弯刀+背景"), result=None)
        ctx.should_finished(ship_cmd)


async def test_ship_detail_sends_two_images(app: App):
    from src.plugins.sc_query.lookups import ship_cmd

    async with app.test_matcher(ship_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/船 黑弯刀 详细")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, Message(MessageSegment.image("DETAIL1:黑弯刀".encode())), result=None)
        ctx.should_call_send(event, Message(MessageSegment.image("DETAIL2:黑弯刀".encode())), result=None)
        ctx.should_finished(ship_cmd)


def test_ship_options():
    from src.plugins.sc_query.lookups import _ship_options

    assert _ship_options("890 详细") == ("890", {"detail": True})
    assert _ship_options("890 Jump 详细 背景") == ("890 Jump", {"detail": True, "story": True})
    assert _ship_options("黑弯刀 背景 详情") == ("黑弯刀", {"story": True, "detail": True})
    assert _ship_options("详细") == ("详细", {})

    assert _ship_options("黑弯刀 背景") == ("黑弯刀", {"story": True})
    assert _ship_options("Cutlass Black 故事") == ("Cutlass Black", {"story": True})
    assert _ship_options("背景") == ("背景", {})
    assert _ship_options("Cutlass Black") == ("Cutlass Black", {})


async def test_category_command_looks_up_single_item(app: App, fake_service: FakeService, monkeypatch):
    from scdata import ItemRef
    from src.plugins.sc_query import catalog

    strife = ItemRef("Strife Mass Driver Cannon", "纷争 电磁炮")

    async def find_items_of_type(query, item_type):
        assert item_type == "WeaponGun"
        return [Match(strife, 95.0)] if query == "纷争" else []

    async def fake_item_image(ref):
        return f"卡片：{ref.zh}"

    fake_service.find_items_of_type = find_items_of_type
    monkeypatch.setattr(catalog, "item_image", fake_item_image)
    gun_cmd = catalog.category_cmds["WeaponGun"]

    async with app.test_matcher(gun_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/舰炮 纷争")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "卡片：纷争 电磁炮", result=None)
        ctx.should_finished(gun_cmd)

        miss = group_message("/炮 不存在", message_id=2)
        ctx.receive_event(bot, miss)
        ctx.should_call_send(miss, say("cry", "没有找到与「不存在」相关的机炮"), result=None)


async def test_citizen_card_and_handle_hint(app: App):
    from src.plugins.sc_query.rsi import HANDLE_HINT, citizen_cmd

    async with app.test_matcher(citizen_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        found = group_message("/玩家 Blackshore-tuner")
        ctx.receive_event(bot, found)
        ctx.should_call_send(found, Message(MessageSegment.image(b"CITIZEN")), result=None)

        # 填了 Windows 用户名这类不存在的名字时，提示要填的是官网用户名
        missing = group_message("/玩家 ExampleCitizen", message_id=2)
        ctx.receive_event(bot, missing)
        ctx.should_call_send(missing, say("cry", "官网上没有找到用户名为「ExampleCitizen」的公民"), result=None)


async def test_org_card_short_and_full(app: App):
    from src.plugins.sc_query.rsi import org_cmd

    async with app.test_matcher(org_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        short = group_message("/舰队 125848202")
        ctx.receive_event(bot, short)
        ctx.should_call_send(short, Message(MessageSegment.image(b"ORG")), result=None)

        full = group_message("/舰队 125848202 介绍", message_id=2)
        ctx.receive_event(bot, full)
        ctx.should_call_send(full, Message(MessageSegment.image(b"ORG+FULL")), result=None)


async def test_org_without_sid_shows_home_fleet_with_welcome(app: App):
    from src.plugins.sc_query.rsi import org_cmd

    async with app.test_matcher(org_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/舰队")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, Message(MessageSegment.image(b"ORG+WELCOME")), result=None)
        ctx.should_finished(org_cmd)
