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
from scdata.card_cache import CardCache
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

    def __post_init__(self):
        self.card_cache = CardCache(self.settings.cache_dir / "cards")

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
        if "<p>未查询到该玩家，请检查输入的ID</p>" in html:
            return b"CITIZEN_NOT_FOUND"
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
                story = "+背景" if "<h2>背景</h2>" in html else ""
                return f"DETAIL{part}:{name}{story}".encode()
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


@pytest.mark.parametrize(("command", "matcher_name", "card_name", "source_error"), [
    ("/wb", "wb_cmd", "warbond_card", True),
    ("/wbccu", "wbccu_cmd", "wbccu_card", True),
    ("/更新", "news_cmd", "news_card", True),
    ("/ccu", "ccu_cmd", "ccu_card", False),
    ("/船厂", "maker_cmd", "manufacturer_card", False),
])
async def test_store_and_news_report_failure(app: App, monkeypatch, command, matcher_name, card_name, source_error):
    from unittest.mock import AsyncMock

    from nonebot.adapters.qq import Bot as QQBot
    from nonebot.adapters.qq.config import BotInfo
    from scdata import DataSourceError
    from src.plugins.sc_query import news
    from src.plugins.sc_query.cards import RENDER_FAILED

    matcher = getattr(news, matcher_name)
    failure = DataSourceError("RSI 官网", "网络错误") if source_error else RuntimeError("renderer closed")
    monkeypatch.setattr(news, card_name, AsyncMock(side_effect=failure))
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=QQBot, bot_info=BotInfo(id="test", secret=""))
        event = qq_private_message(command)
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, say("shock", "查询失败了") if source_error else RENDER_FAILED, result=None)
        ctx.should_finished(matcher)


@pytest.mark.parametrize("command", ["/补丁总结", "/官网新闻"])
async def test_local_brief_query_shares_card_and_sends_caption(app: App, fake_service, monkeypatch, command):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from src.plugins.sc_query import news

    note = SimpleNamespace(id="new", title="Example", url="https://robertsspaceindustries.com/example")
    is_patch = command == "/补丁总结"
    matcher = news.summary_cmd if is_patch else news.article_cmd
    monkeypatch.setattr(fake_service, "patch_notes" if is_patch else "commlinks", AsyncMock(return_value=[note]), raising=False)
    monkeypatch.setattr(news.patch_summary, "load_cache", lambda: {})
    monkeypatch.setattr(news.config, "sc_patch_summary", False)
    brief = AsyncMock(return_value="标题\n正文\n" + note.url)
    monkeypatch.setattr(news.news_briefs, "patch_brief" if is_patch else "commlink_brief", brief)
    monkeypatch.setattr(news, "official_brief_card", AsyncMock(return_value=b"new card"))
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message(command)
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, Message(MessageSegment.image(b"new card")) + MessageSegment.text("标题 正文"), result=None)
        ctx.should_finished(matcher)
    brief.assert_awaited_once_with(fake_service, note)


def expect_full_ship(ctx, event, name):
    for content in (f"DETAIL1:{name}", f"DETAIL2:{name}+背景"):
        ctx.should_call_send(event, Message(MessageSegment.image(content.encode())), result=None)


async def test_ship_unique_match_replies_detail(app: App):
    from src.plugins.sc_query.lookups import ship_cmd

    async with app.test_matcher(ship_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/船 黑弯刀")
        ctx.receive_event(bot, event)
        expect_full_ship(ctx, event, "黑弯刀")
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
        expect_full_ship(ctx, reply, "红弯刀")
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
        expect_full_ship(ctx, again, "黑弯刀")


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


@pytest.mark.parametrize("command", [
    "/船", "/船 黑弯刀 背景", "/船 黑弯刀 详细", "/船 890 Jump 详细 背景",
    "/船 Carrack 故事", "/船 Carrack 介绍", "/船 Carrack　详情", "/船 Carrack 全部", "/ship Carrack DETAIL",
])
async def test_ship_no_name_or_retired_option_shows_usage(app: App, fake_service, monkeypatch, command):
    from unittest.mock import AsyncMock

    from src.plugins.sc_query.lookups import ship_cmd

    lookup = AsyncMock()
    monkeypatch.setattr(fake_service, "find_vehicles", lookup)
    async with app.test_matcher(ship_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message(command)
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, say("think", "用法：/船 <船名>"), result=None)
        ctx.should_finished(ship_cmd)
    lookup.assert_not_awaited()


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


async def test_official_private_ship_sends_two_pages(app: App, fake_service, monkeypatch):
    from unittest.mock import AsyncMock

    from nonebot.adapters.qq import Bot as QQBot
    from nonebot.adapters.qq.config import BotInfo
    from src.plugins import sc_core
    from src.plugins.sc_query.lookups import ship_cmd

    lookup = AsyncMock(return_value=[Match(BLACK, 100)])
    monkeypatch.setattr(fake_service, "find_vehicles", lookup)
    monkeypatch.setattr(sc_core.config, "sc_official_primary", True)
    async with app.test_matcher(ship_cmd) as ctx:
        bot = ctx.create_bot(base=QQBot, bot_info=BotInfo(id="test", secret=""))
        event = qq_private_message("/船 Cutlass Black")
        ctx.receive_event(bot, event)
        expect_full_ship(ctx, event, "黑弯刀")
        ctx.should_finished(ship_cmd)
    lookup.assert_awaited_once_with("Cutlass Black")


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


async def test_citizen_card_and_missing_player_card(app: App):
    from src.plugins.sc_query.rsi import citizen_cmd

    async with app.test_matcher(citizen_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        found = group_message("/玩家 Blackshore-tuner")
        ctx.receive_event(bot, found)
        ctx.should_call_send(found, Message(MessageSegment.image(b"CITIZEN")), result=None)

        for message_id, command in enumerate(("/玩家 ExampleCitizen", "/玩家", "/玩家 错误 ID"), start=2):
            missing = group_message(command, message_id=message_id)
            ctx.receive_event(bot, missing)
            ctx.should_call_send(missing, Message(MessageSegment.image(b"CITIZEN_NOT_FOUND")), result=None)


def qq_private_message(content: str):
    from nonebot.adapters.qq import C2CMessageCreateEvent

    return C2CMessageCreateEvent.model_validate({
        "__type__": "C2C_MESSAGE_CREATE", "id": "test-message", "event_id": "test-event",
        "timestamp": "2026-11-27T15:00:00+08:00", "content": content,
        "author": {"id": "test-user", "user_openid": "test-user"},
    })


@pytest.mark.parametrize("render_fails", [False, True])
async def test_official_missing_citizen_replies_once(app, monkeypatch, render_fails):
    from unittest.mock import AsyncMock

    from nonebot.adapters.qq import Bot as QQBot
    from nonebot.adapters.qq.config import BotInfo

    from src.plugins import sc_core
    from src.plugins.sc_query import rsi

    monkeypatch.setattr(sc_core.config, "sc_official_primary", True)
    if render_fails:
        monkeypatch.setattr(rsi, "citizen_not_found_card", AsyncMock(side_effect=RuntimeError("render failed")))
    event = qq_private_message("/玩家 arnotts")
    async with app.test_matcher(rsi.citizen_cmd) as ctx:
        bot = ctx.create_bot(base=QQBot, bot_info=BotInfo(id="test", secret=""))
        ctx.receive_event(bot, event)
        expected = "未查询到该玩家，请检查输入的ID" if render_fails else Message(MessageSegment.image(b"CITIZEN_NOT_FOUND"))
        ctx.should_call_send(event, expected)


@pytest.mark.parametrize("show_links", [False, True])
async def test_official_private_citizen_lookup_returns_the_exact_profile_entry(app, fake_service, monkeypatch, show_links):
    from unittest.mock import AsyncMock

    from nonebot.adapters.qq import Bot as QQBot
    from nonebot.adapters.qq.config import BotInfo

    from scdata.sources.rsi_web import CitizenAccessDenied
    from src.plugins import sc_core
    from src.plugins.sc_query import rsi

    handle = "Test_Pilot"
    url = "https://robertsspaceindustries.com/citizens/Test_Pilot"
    reason = "RSI 官网限制了机器人访问，暂时无法确认这名玩家的档案。"
    lookup = AsyncMock(side_effect=CitizenAccessDenied("RSI 官网", "HTTP 403"))
    render = AsyncMock(return_value=b"official-entry")
    monkeypatch.setattr(fake_service, "citizen", lookup)
    monkeypatch.setattr(fake_service, "settings", Settings(show_links=show_links))
    monkeypatch.setattr(rsi, "citizen_link_card", render)
    monkeypatch.setattr(sc_core.config, "sc_official_primary", True)
    event = qq_private_message("/玩家 Test_Pilot")
    async with app.test_matcher(rsi.citizen_cmd) as ctx:
        bot = ctx.create_bot(base=QQBot, bot_info=BotInfo(id="test", secret=""))
        ctx.receive_event(bot, event)
        expected = f"{reason}\n玩家 {handle} 的官网入口\n{url}" if show_links else Message(MessageSegment.image(b"official-entry"))
        ctx.should_call_send(event, expected)
    lookup.assert_awaited_once_with(handle)
    if show_links:
        render.assert_not_awaited()
    else:
        render.assert_awaited_once_with(handle, url, reason)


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


async def test_org_outage_without_snapshot_offers_requested_official_page(app, fake_service, monkeypatch):
    from unittest.mock import AsyncMock

    from scdata.errors import DataSourceError
    from src.plugins.sc_query import rsi

    monkeypatch.setattr(fake_service, "org", AsyncMock(side_effect=DataSourceError("RSI 官网", "网络错误")))
    render = AsyncMock(return_value=b"ORG_ENTRY")
    monkeypatch.setattr(rsi, "org_link_card", render)
    event = group_message("/舰队 test")
    async with app.test_matcher(rsi.org_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, Message(MessageSegment.image(b"ORG_ENTRY")), result=None)
        ctx.should_finished(rsi.org_cmd)
    render.assert_awaited_once_with("TEST", "https://robertsspaceindustries.com/en/orgs/TEST",
                                    "暂时无法读取 RSI 舰队档案（网络错误）。")


async def test_org_without_sid_shows_home_fleet_with_welcome(app: App):
    from src.plugins.sc_query.rsi import org_cmd

    async with app.test_matcher(org_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/舰队")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, Message(MessageSegment.image(b"ORG+WELCOME")), result=None)
        ctx.should_finished(org_cmd)
