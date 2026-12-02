from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment

from scdata.craft_preview import (
    Recipe, CraftInputError, apply_qualities, craft_context, modifier_at, parse_count, selected_slots,
)
from test_plugins import group_message


VERSION = "4.10.3-LIVE.13165946"


def slot(name, mineral, field, prop, top, **amount):
    return dict(name=name, initial_quality=500, slider_min=0, slider_max=1000,
                input=dict(name=mineral, min_quality=1, **amount),
                modifiers=[dict(property_key=field, label=prop, value_range_type="linear",
                                value_segments=[dict(quality_min=500, quality_max=1000,
                                                     modifier_at_start=1, modifier_at_end=top)])])


@pytest.fixture
def recipe():
    slots = [slot("Shell", "Stileron", "health_maxhealth", "Integrity", 1.2, quantity_scu=0.15),
             slot("Field Array", "Stileron", "shield_maxhealth", "Max. Shield Strength", 1.1, quantity_scu=0.24),
             slot("Frequency Controller", "Feynmaline", "shield_maxhealth", "Max. Shield Strength", 1.1, quantity=20)]
    bp = dict(uuid="bp", game_version=VERSION, output_name="FR-66", output_item_uuid="item",
              aspects={"aspects": slots}, craft_time_seconds=660)
    item = dict(uuid="item", version=VERSION, shield={"max_health": 3168}, durability={"health": 270})
    return Recipe(bp, item, VERSION, "Wiki")


def rows(panel, title):
    return [[c["v"] for c in row] for section in panel["sections"] if section["title"] == title for row in section["rows"]]


def test_slot_quality_and_batch_materials(recipe):
    slots = selected_slots(recipe.bp)
    values = apply_qualities(slots, "外壳500 阵列500 控制器1000")
    ctx = craft_context(recipe, 3, values)
    assert ["护盾容量", "+10%", "3168", "3484.8"] in rows(ctx, "成品属性预览")
    assert rows(ctx, "3 件用料合计") == [["Stileron", "1.17 SCU"], ["Feynmaline", "60 个"]]
    changed = apply_qualities(slots, "阵列1000", values)
    assert ["护盾容量", "+21%", "3168", "3833.28"] in rows(craft_context(recipe, 1, changed), "成品属性预览")
    assert modifier_at(slots[0]["modifiers"][0], 55) is None
    with pytest.raises(CraftInputError):
        apply_qualities(slots, "1 2 0")
    with pytest.raises(CraftInputError):
        apply_qualities(slots, "阵列600 阵列700")
    with pytest.raises(CraftInputError):
        parse_count("FR-66 0件")
    recipe.item["version"] = "5.0.0-PTU.0"
    assert ["护盾容量", "+10%", "未收录", "—"] in rows(craft_context(recipe, 1, values), "成品属性预览")


async def test_alias_entry_point_and_scoped_followup(app, monkeypatch, recipe):
    from src.plugins.sc_query import craft_preview as cmd, lookups

    db = SimpleNamespace(items_by_name=lambda _: [recipe.item])
    svc = SimpleNamespace(database=lambda: db, aliases=SimpleNamespace(items={}),
                          localization=AsyncMock(return_value=SimpleNamespace(zh_for_en=lambda _: None)))
    monkeypatch.setattr(cmd, "get_service", lambda: svc)
    monkeypatch.setattr(cmd, "load_catalog", lambda _, channel: {"version": VERSION, "blueprints": {"bp": recipe.bp}})
    render = AsyncMock(return_value=b"preview")
    monkeypatch.setattr(cmd, "_kook_panel", render)
    monkeypatch.setattr(cmd, "_sessions", {})
    image = Message(MessageSegment.image(b"preview"))

    for matcher, text in [(lookups.item_cmd, "/制造 FR-66 3件"), (cmd.adjustment_cmd, "控制器1000"),
                          (cmd.quality_cmd, "/品质预览 槽2=1000"), (cmd.quality_cmd, "/品质预览 FR-66 500 500 1000")]:
        async with app.test_matcher(matcher) as ctx:
            bot = ctx.create_bot(base=Bot)
            event = group_message(text)
            ctx.receive_event(bot, event)
            if matcher is cmd.adjustment_cmd:
                ctx.should_pass_rule()
            ctx.should_call_send(event, image, result=None)
            ctx.should_finished(matcher)
    panels = [c.args[0] for c in render.await_args_list]
    assert "3 件" in panels[0]["title"]
    assert rows(panels[1], "成品属性预览")[-1][-1] == "3484.8"
    assert rows(panels[2], "成品属性预览")[-1][-1] == "3833.28"
    assert rows(panels[3], "成品属性预览")[-1][-1] == "3484.8"
    assert await cmd._is_adjustment(group_message("控制器800"))
    assert not await cmd._is_adjustment(group_message("控制器800",user_id=10002))
    assert not await cmd._is_adjustment(group_message("1"))


async def test_ptu_never_consults_live_catalogue(app, monkeypatch):
    from src.plugins.sc_query import craft_preview as cmd

    fake = SimpleNamespace(localization=AsyncMock(return_value=SimpleNamespace(zh_for_en=lambda _: None)))
    monkeypatch.setattr(cmd, "get_service", lambda: fake)
    def catalog(_, channel):
        assert channel == "PTU"
        return None
    monkeypatch.setattr(cmd, "load_catalog", catalog)
    async with app.test_matcher(cmd.quality_cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        ev = group_message("/品质预览 PTU FR-66 500 500 500")
        ctx.receive_event(bot, ev)
        ctx.should_call_send(ev, "PTU 制造数据尚未同步，可到 SCMDB 制造页切换 PTU 查看：https://scmdb.net/?page=fab", result=None)
        ctx.should_finished(cmd.quality_cmd)
