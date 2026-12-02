from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from test_plugins import group_message, qq_private_message

import scdata
from scdata import ItemRef, VehicleRef
from scdata.search import Match


GALAXY = VehicleRef("rsi-galaxy", "Galaxy", "RSI Galaxy", "RSI_Galaxy", "银河")
CARGO = VehicleRef("rsi-galaxy-temp-cargo", "Galaxy", "RSI Galaxy", "RSI_Galaxy_TEMP_Cargo", "银河", "TEMP Cargo")
MEDICAL = VehicleRef("rsi-galaxy-temp-medical", "Galaxy", "RSI Galaxy", "RSI_Galaxy_TEMP_Medical", "银河", "TEMP Medical")
ITEM = ItemRef("Mining Module", "采矿模块")


def image(data):
    return Message(MessageSegment.image(data))


@pytest.fixture
def module_service(monkeypatch):
    from src.plugins.sc_query import cards

    async def vehicles(query):
        if query == CARGO.class_name:
            return [Match(CARGO, 99.5)]
        if query.casefold() in {"galaxy", "rsi galaxy", "银河", "rsi_galaxy", "rsi-galaxy"}:
            return [Match(GALAXY, 100.0), Match(CARGO, 99.5), Match(MEDICAL, 99.5)]
        return []

    svc = SimpleNamespace(find_vehicles=AsyncMock(side_effect=vehicles), find_items=AsyncMock(return_value=[Match(ITEM, 100)]))
    monkeypatch.setattr(scdata, "_service", svc)
    monkeypatch.setattr(cards, "ship_detail_cards", AsyncMock(side_effect=lambda svc, ref, story: [b"combat", ref.slug.encode()]))
    monkeypatch.setattr(cards, "item_card", AsyncMock(return_value=b"item"))
    return svc


@pytest.mark.parametrize("query", [
    "/船 银河", "/船 银河模块", "/物品 银河模块", "/item RSI Galaxy modules", "银河模块", "请问银河有哪些模块？",
    "/船 RSI_Galaxy_TEMP_Cargo",
])
async def test_ship_module_entry_points_send_full_ship_card(app, module_service, query):
    from src.plugins.sc_query import lookups, natural

    matcher = (lookups.ship_cmd if query.startswith("/船") else
               lookups.item_cmd if query.startswith("/") else natural.module_matcher)
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message(query)
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, image(b"combat"), result=None)
        selected = CARGO if query.endswith(CARGO.class_name) else GALAXY
        ctx.should_call_send(event, image(selected.slug.encode()), result=None)
        ctx.should_finished(matcher)
    module_service.find_vehicles.assert_awaited_once()
    module_service.find_items.assert_not_awaited()


@pytest.mark.parametrize("query,term", [
    ("/物品 采矿模块", "采矿模块"), ("/蓝图 银河模块", "银河模块"),
])
async def test_normal_item_and_blueprint_lookups_keep_their_target(app, module_service, query, term):
    from src.plugins.sc_query.lookups import item_cmd

    async with app.test_matcher(item_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message(query)
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, image(b"item"), result=None)
        ctx.should_finished(item_cmd)
    module_service.find_items.assert_awaited_once_with(term)
    module_service.find_vehicles.assert_not_awaited()


async def test_bare_modules_only_match_a_registered_ship(app, module_service):
    from src.plugins.sc_query.natural import module_matcher

    async with app.test_matcher(module_matcher) as ctx:
        bot = ctx.create_bot(base=Bot)
        for i, text in enumerate(["我觉得银河模块挺有意思", "采矿模块", "星图模块", "/船 银河模块"], 1):
            ctx.receive_event(bot, group_message(text, message_id=i))
    module_service.find_vehicles.assert_not_awaited()


@pytest.mark.parametrize("query", ["/物品 银河模块", "银河有哪些模块？"])
async def test_official_qq_module_query(app, monkeypatch, module_service, query):
    from nonebot.adapters.qq import Bot as QQBot
    from nonebot.adapters.qq.config import BotInfo
    from src.plugins import sc_core
    from src.plugins.sc_query import lookups, natural

    monkeypatch.setattr(sc_core.config, "sc_official_primary", True)
    matcher = lookups.item_cmd if query.startswith("/") else natural.module_matcher
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=QQBot, bot_info=BotInfo(id="test", secret=""))
        event = qq_private_message(query)
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, image(b"combat"), result=None)
        ctx.should_call_send(event, image(b"rsi-galaxy"), result=None)
        ctx.should_finished(matcher)
    module_service.find_items.assert_not_awaited()
