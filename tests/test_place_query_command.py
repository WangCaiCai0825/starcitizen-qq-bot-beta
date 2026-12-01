from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from test_plugins import group_message


@pytest.mark.parametrize("text,expected", [
    ("弧L1有没有货运精炼？", ("弧L1", ("货运中心", "货运电梯", "商品交易", "矿石精炼"))),
    ("ARC-L1 Wide Forest Station 货运电梯", ("ARC-L1 Wide Forest Station", ("货运电梯",))),
    ("Area18 有医院和租船吗", ("Area18", ("医疗诊所", "飞船租赁"))),
    ("弧L1 有租车和租载具吗", ("弧L1", ("载具租赁",))),
    ("Pyro Checkmate", ("Pyro Checkmate", ())),
    ("斯坦顿 18区 的地点介绍", ("斯坦顿 18区", ())),
    ("货运中心", ("货运中心", ())),
    ("弧L1 有没有电影院", ("弧L1", ("电影院",))),
])
def test_parse_place_query(text, expected):
    from src.plugins.sc_query.place_lookup import parse_place_query
    assert parse_place_query(text) == expected


@pytest.fixture
def place_data(monkeypatch):
    from src.plugins.sc_query import common, place_lookup as plugin

    common._pending.clear()
    svc = object()
    monkeypatch.setattr(plugin, "get_service", lambda: svc)
    hits = [SimpleNamespace(key=str(i), title="弧L1", name="ARC-L1", kind="空间站",
                            location="斯坦顿", label=f"测试地点 {i}") for i in range(10)]
    info = SimpleNamespace(intro="测试简介", services={"货运中心": "未确认", "矿石精炼": "有"},
                           sources=(("测试来源", "https://example.test/arc"),), updated="测试日期")
    monkeypatch.setattr(plugin, "search_places", AsyncMock(return_value=hits[:1]))
    monkeypatch.setattr(plugin, "describe_place", AsyncMock(return_value=info))
    monkeypatch.setattr(plugin, "_kook_panel", AsyncMock(return_value=b"place card"))
    yield plugin, svc, hits, info
    common._pending.clear()


async def test_place_command_image_and_source(app, place_data):
    plugin, svc, hits, info = place_data
    msg = Message(MessageSegment.image(b"place card")) + MessageSegment.text(info.sources[0][1])
    async with app.test_matcher(plugin.place_lookup_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/查地点 弧L1有没有货运精炼")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, msg, result=None)
        ctx.should_finished(plugin.place_lookup_cmd)
    plugin.search_places.assert_awaited_once_with(svc, "弧L1")
    plugin.describe_place.assert_awaited_once_with(svc, hits[0])
    sections = plugin._kook_panel.await_args.args[0]["sections"]
    assert sections[0]["paragraphs"] == ["货运中心　未确认", "货运电梯　暂无可核实的资料",
                                         "商品交易　暂无可核实的资料", "矿石精炼　有"]
    assert sections[1]["paragraphs"] == ["测试简介"]


async def test_place_render_failure_still_returns_facilities_and_link(app, place_data):
    plugin, _, hits, info = place_data
    info.services["商品交易"] = "有"
    panel, text = plugin._content(hits[0], info, ())
    assert panel["sections"][0]["paragraphs"] == ["货运中心　未确认", "货运电梯　暂无可核实的资料",
                                               "商品交易　有", "矿石精炼　有"]
    plugin._kook_panel.side_effect = RuntimeError("renderer offline")
    async with app.test_matcher(plugin.place_lookup_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/查地点 弧L1")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, text + "\n" + info.sources[0][1], result=None)
        ctx.should_finished(plugin.place_lookup_cmd)


def test_vehicle_rental_does_not_confirm_spaceship_rental_lists(place_data):
    plugin, _, hits, info = place_data
    for evidence, expected in [("有（游戏数据）", "能租载具，具体飞船型号需查租赁清单"), ("资料未注明", "暂无可核实的资料")]:
        info.services["载具租赁"] = evidence
        panel, _ = plugin._content(hits[0], info, ("载具租赁", "飞船租赁"))
        assert panel["sections"][0]["paragraphs"] == [f"载具租赁　{evidence}", f"飞船租赁　{expected}"]


@pytest.mark.parametrize("suffix,offset", [("", 0), (" 第2页", 8)])
async def test_ambiguous_place_keeps_question_for_the_requester(app, place_data, monkeypatch, suffix, offset):
    from src.plugins.sc_query import common
    plugin, svc, hits, info = place_data
    plugin.search_places.return_value = hits
    say = AsyncMock(return_value="选择地点")
    monkeypatch.setattr(common, "say", say)
    msg = Message(MessageSegment.image(b"place card")) + MessageSegment.text(info.sources[0][1])
    async with app.test_matcher([plugin.place_lookup_cmd, common.choice_matcher]) as ctx:
        bot = ctx.create_bot(base=Bot)
        query = group_message("/查地点 弧L1 有没有精炼" + suffix)
        ctx.receive_event(bot, query)
        ctx.should_call_send(query, "选择地点", result=None)

        other = group_message("2", user_id=10002, message_id=2)
        ctx.receive_event(bot, other)
        ctx.should_not_pass_rule(common.choice_matcher)

        choice = group_message("2", message_id=3)
        ctx.receive_event(bot, choice)
        ctx.should_call_send(choice, msg, result=None)
        ctx.should_finished(common.choice_matcher)
    assert f"第 {1 + offset // 8}/2 页" in say.await_args.args[1]
    assert say.await_args.kwargs["items"] == [hit.label for hit in hits[offset:offset + 8]]
    plugin.describe_place.assert_awaited_once_with(svc, hits[offset + 1])
    assert plugin._kook_panel.await_args.args[0]["sections"][0]["paragraphs"] == ["矿石精炼　有"]


async def test_unknown_place_is_distinct_from_feed_failure(app, place_data):
    plugin, _, _, _ = place_data
    plugin.search_places.return_value = []
    async with app.test_matcher(plugin.place_lookup_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/查地点 xyz")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "地点目录里未找到「xyz」。可以试试完整的中文名、英文名或地点代号。", result=None)
        ctx.should_finished(plugin.place_lookup_cmd)
    plugin.describe_place.assert_not_awaited()


@pytest.mark.parametrize("text,expected", [
    ("/查地点 弧L1 第0页", "页码请填写有效的正整数，例如 /查地点 弧L1 第2页。"),
    ("/查地点 弧L1 第3页", "「弧L1」共 10 个匹配地点，只有 2 页。"),
    ("/查地点", None),
])
async def test_invalid_page_or_empty_query(app, place_data, text, expected):
    plugin, _, hits, _ = place_data
    plugin.search_places.return_value = hits
    async with app.test_matcher(plugin.place_lookup_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message(text)
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, expected or plugin.USAGE, result=None)
        ctx.should_finished(plugin.place_lookup_cmd)
    plugin.describe_place.assert_not_awaited()


async def test_place_source_failure(app, place_data, monkeypatch):
    from scdata.errors import DataSourceError
    from src.plugins.sc_query import common

    plugin, _, _, _ = place_data
    plugin.search_places.side_effect = DataSourceError("地点目录", "两个来源均暂不可用")
    say = AsyncMock(return_value="查询失败")
    monkeypatch.setattr(common, "say", say)
    async with app.test_matcher(plugin.place_lookup_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message("/查地点 弧L1")
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, "查询失败", result=None)
        ctx.should_finished(plugin.place_lookup_cmd)
    assert "两个来源均暂不可用" in say.await_args.kwargs["fallback"]
