from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from test_plugins import group_message

from scdata.mining_lookup import extract_place_query, mining_result, parse_query


def occurrence(name, system, low, high, group="SpaceShip_Mineables"):
    return {"name": name, "display_name": name, "system": system + " System", "parent_name": "Parent",
            "entries": [{"group_name": group, "resource_kind": "mineable", "quality_min": low, "quality_max": high}]}


@pytest.fixture
def catalog():
    places = [occurrence("Daymar", "Stanton", 245, 1000), occurrence("Low Rock", "Stanton", 400, 800),
              occurrence("Unknown Rock", "Pyro", None, None), occurrence("Valid Rock", "Pyro", 600, 920)]
    return {"version": "4.10.3-LIVE.13165946", "resources": {
        "raw": {"name": "Quantainium (Raw)", "key": "Raw_Quantainium", "kind": "mineable", "locations": places},
        "goods": {"name": "Quantainium", "key": "Quantanium", "kind": None, "locations": []},
        "gem": {"name": "Aphorite", "kind": "mineable",
                "locations": [occurrence("Daymar", "Stanton", 201, 1000, "FPS_Mineables")]}}}


def entries(card):
    return "".join(card["sections"][0]["paragraphs"])


def test_ore_filters_channel_system_quality_and_excludes_unknown(catalog):
    result = mining_result(catalog, parse_query("量子矿 斯坦顿 Q900"))
    assert "LIVE.13165946" in result["caption"]
    assert "戴玛尔" in entries(result) and "船采 Q245–1000" in entries(result)
    assert "Low Rock" not in entries(result) and "派罗" not in entries(result)
    unknown = mining_result(catalog, parse_query("Quantainium Pyro"))
    assert "品质范围未收录" in entries(unknown)
    filtered = mining_result(catalog, parse_query("Quantainium Pyro Q901"))
    assert "Valid Rock" in entries(filtered) and "Unknown Rock" not in entries(filtered)
    assert "PTU" in mining_result(None, parse_query("PTU Quantainium"))


def test_location_reverse_preserves_channel_and_shows_different_methods(catalog):
    text = extract_place_query("LIVE 戴马尔 矿产 Q900")
    result = mining_result(catalog, parse_query(text, by_place=True), by_place=True)
    assert "Aphorite" in entries(result) and "手采 Q201–1000" in entries(result)
    assert "量子矿" in entries(result)
    assert extract_place_query("弧L1 有没有矿石精炼") is None
    assert extract_place_query("戴玛尔的矿产") == "戴玛尔"
    assert extract_place_query("Daymar 矿产 第2页") == "Daymar 第2页"


@pytest.mark.parametrize("text", ["量子矿 Q1001", "量子矿 Q-2", "量子矿 Q900 Q999", "量子矿 第0页", "量子矿 PTU LIVE", ""])
def test_rejects_invalid_filter_inputs(text):
    with pytest.raises(ValueError):
        parse_query(text)


def test_paging_preserves_all_results(catalog):
    deposit = catalog["resources"]["raw"]
    deposit["locations"] = [occurrence(f"Rock {n}", "Stanton", 0, 1000) for n in range(15)]
    first = mining_result(catalog, parse_query("量子矿"))
    second = mining_result(catalog, parse_query("量子矿 第2页"))
    assert len(first["sections"][0]["paragraphs"]) == 8
    assert len(second["sections"][0]["paragraphs"]) == 7
    assert not set(first["sections"][0]["paragraphs"]) & set(second["sections"][0]["paragraphs"])
    with pytest.raises(ValueError):
        mining_result(catalog, parse_query("量子矿 第3页"))


@pytest.mark.parametrize("place", [True, False])
async def test_routes_mining_messages_to_correct_matcher(app, monkeypatch, place):
    from src.plugins.sc_query import mining_lookup, place_lookup

    plugin = place_lookup if place else mining_lookup
    cmd = plugin.place_lookup_cmd if place else plugin.mining_cmd
    answer = Message(MessageSegment.image(b"mining"))
    render = AsyncMock(return_value=answer)
    monkeypatch.setattr(plugin, "mining_card", render)
    content = "/查地点 PTU 戴玛尔 矿产" if place else "/查矿 量子矿 斯坦顿 Q900"
    async with app.test_matcher(cmd) as ctx:
        bot = ctx.create_bot(base=Bot)
        event = group_message(content)
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, answer, result=None)
        ctx.should_finished(cmd)
    if place:
        render.assert_awaited_once_with("PTU 戴玛尔", by_place=True)
    else:
        render.assert_awaited_once_with("量子矿 斯坦顿 Q900")


async def test_mining_card_reads_requested_channel_and_handles_render_errors(monkeypatch, catalog):
    from scdata import production_data
    from src.plugins.sc_query import mining_lookup

    svc = SimpleNamespace(localization=AsyncMock(return_value=None))
    lookup = Mock(side_effect=lambda _, channel: catalog if channel == "LIVE" else None)
    monkeypatch.setattr(production_data, "load_catalog", lookup)
    monkeypatch.setattr(mining_lookup, "get_service", lambda: svc)
    monkeypatch.setattr(mining_lookup, "_kook_panel", AsyncMock(side_effect=RuntimeError("offline")))
    result = await mining_lookup.mining_card("量子矿 Q900")
    assert "Q245–1000" in result and "Star Citizen Wiki" in result and catalog["version"] in result
    result = await mining_lookup.mining_card("量子矿 PTU")
    assert "PTU" in result and "尚未就绪" in result and catalog["version"] not in result
    lookup.assert_called_with(svc, "PTU")
