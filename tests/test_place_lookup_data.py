"""地点同名、含糊的设施与公开数据源冲突不能被消歧为肯定的游戏事实。"""

from uuid import UUID
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scdata.localization import Localization
from scdata.place_directory import DirectoryPlace, directory_places
from scdata.place_lookup import build_index, find_hits, service_values
from scdata import place_lookup
from scdata.cache import FileCache, TTLCache
from scdata.errors import DataSourceError


STATION = "ARC-L1 Wide Forest Station"
DATES = {"wiki": 1796000000, "uex": 1796000010}


def wiki(n, name, *, system="Stanton", kind="Manmade_VisibleOnInteraction", classification="Manmade",
         amenities=(), parent=None):
    uid = str(UUID(int=n))
    return {
        "id": uid, "name": name, "zh": "", "description": "", "description_zh": "",
        "type": kind, "classification": classification, "system": f"{system} System",
        "parent_id": "", "path": [f"{system} System", system, *([parent] if parent else [])],
        "amenities": list(amenities), "version": "4.10.3-LIVE.13165946",
        "source_url": f"https://api.star-citizen.wiki/locations/{uid}",
        "updated_at": "2026-11-13T10:40:19+00:00", "hide_in_world": False,
        "hide_in_starmap": False, "block_travel": False,
    }


def uex(n, name, *, resource="space_stations", system="Stanton", facilities=None, nickname="", parents=()):
    return DirectoryPlace(resource=resource, id=n, name=name, nickname=nickname, path=(system, *parents),
                          facilities=facilities or {}, live=True, decommissioned=False,
                          source_url=f"https://api.uexcorp.space/2.0/{resource}")


def index(wiki_rows=(), uex_rows=()):
    return build_index(list(wiki_rows), list(uex_rows), Localization.empty(), DATES)


@pytest.mark.parametrize("query,expected", [
    ("空间站", ""), ("所有空间站", ""), ("斯坦顿空间站", "Stanton"), ("派罗星系 空间站", "Pyro"),
    ("尼克斯空间站", "Nyx"), ("Nyx 空间站列表", "Nyx"), ("空间站 派罗", "Pyro"),
    ("人民服务站", None), ("死局空间站", None), ("弧光l1", None),
])
def test_station_directory_words_do_not_intercept_station_names(query, expected):
    assert place_lookup.station_directory_query(query) == expected


async def test_station_directory_is_scoped_and_refuses_an_incomplete_inventory(monkeypatch):
    game = [wiki(100, "Checkmate", system="Pyro"), wiki(101, "Stanton Gateway", system="Nyx")]
    directory = [uex(100, "Checkmate Station", system="Pyro", nickname="Checkmate"),
                 uex(101, "Stanton Gateway (Nyx)", system="Nyx")]
    store = index(game, directory)
    monkeypatch.setattr(place_lookup, "_index", AsyncMock(return_value=store))
    assert [h.name for h in await place_lookup.search_places(None, "派罗空间站")] == ["Checkmate"]
    assert len(await place_lookup.search_places(None, "空间站")) == 2
    store.partial = True
    with pytest.raises(DataSourceError, match="完整名录"):
        await place_lookup.search_places(None, "尼克斯空间站")


def test_closed_station_does_not_advertise_placeholder_services():
    station = "PYAM-FARSTAT-2-0"
    game = wiki(102, station, system="Pyro", kind="Manmade", amenities=("Refinery", "Clinic"))
    game["description"] = "ATTENTION: This station is no longer in service."
    hit, = index([game], [uex(103, station, system="Pyro", facilities={"has_refinery": True})]).hits
    verdict = service_values(hit)
    assert "停运" in verdict["矿石精炼"] and not any(v.startswith("有") for v in verdict.values())


def test_station_refinery_summary_alone_cannot_confirm_ore_processing():
    name = "People's Service Station Delta"
    hit, = index([wiki(110, name, system="Nyx", kind="Manmade")],
                 [uex(110, name, system="Nyx", facilities={"has_refinery": True})]).hits
    assert service_values(hit)["矿石精炼"].startswith("待核实")


def test_arc_l1_commodity_trading_is_distinct_from_cargo_center_and_freight_elevator():
    atlas = wiki(1, STATION, amenities=("Commodity Trading - Freight Elevator", "Refinery"))
    station = uex(1, STATION, nickname="ARC-L1", facilities={
        "has_refinery": True, "has_trade_terminal": True, "has_cargo_center": False,
        "has_loading_dock": False, "has_freight_elevator": False,
    })
    catalog = index([atlas], [station])
    [match] = find_hits(catalog, "弧L1")
    assert len(catalog.hits) == 1
    values = service_values(match)
    assert "有" in values["商品交易"] and "有" in values["矿石精炼"]
    assert "无" in values["货运中心"]
    assert any(term in values["货运电梯"] for term in ("冲突", "分歧", "不一致", "待核实", "待确认"))


def test_wiki_only_empty_amenities_are_unknown_and_not_proven_absent():
    catalog = index([wiki(2, "Silent Site")])
    [match] = find_hits(catalog, "Silent Site")
    for answer in service_values(match).values():
        assert any(term in answer for term in ("未", "未知", "待确认", "待核实", "暂无"))


def test_arc_l1_local_terminal_and_game_record_agree_while_uex_summary_says_no():
    # 缩减自 LIVE 星图、UEX 站点表及 id_space_station=1 的实际终端记录。
    places = directory_places({
        "space_stations": [{"id": 1, "name": STATION, "nickname": "ARC-L1",
                            "star_system_name": "Stanton", "has_freight_elevator": 0}],
        "terminals": [{"id": 1, "name": "Admin - ARC-L1", "type": "commodity",
                       "star_system_name": "Stanton", "id_space_station": 1, "space_station_name": STATION,
                       "is_available_live": 1, "has_freight_elevator": 1}],
    })
    catalog = index([wiki(1, STATION, amenities=["Commodity Trading - Freight Elevator"])], places)
    [matched] = find_hits(catalog, "弧L1")
    answer = service_values(matched)["货运电梯"]
    assert answer.startswith("有") and all(text in answer for text in ("游戏", "终端", "标为无"))

    [uex_only] = find_hits(index([], places), "弧L1")
    assert service_values(uex_only)["货运电梯"].startswith("待核实")


def test_commodity_loading_dock_does_not_imply_freight_elevator_or_cargo_center():
    catalog = index([wiki(3, "Surface Depot", amenities=["Commodity Trading - Loading Dock"])])
    [match] = find_hits(catalog, "Surface Depot")
    values = service_values(match)
    assert "有" in values["商品交易"] and "有" in values["装卸码头"]
    assert "有" not in values.get("货运电梯", "")
    assert "有" not in values.get("货运中心", "")


def test_asteroid_and_terminal_do_not_receive_station_shorthand_or_its_facilities():
    asteroid = wiki(4, "ARC-L1 Asteroid Cluster", kind="Asteroid", classification="Asteroid")
    station = uex(5, STATION, nickname="ARC-L1")
    terminal = uex(6, "ARC-L1 Wide Forest Station Shop", resource="terminals",
                   facilities={"has_shops": True}, parents=(STATION,))
    catalog = index([asteroid], [station, terminal])
    assert len(catalog.hits) == 3
    assert [match.name for match in find_hits(catalog, "弧L1")] == [STATION]
    [rock] = find_hits(catalog, asteroid["name"])
    assert "有" not in service_values(rock).get("商店", "")


def test_same_name_and_type_in_two_systems_return_two_independent_hits():
    name = "Quiet Station"
    catalog = index([wiki(7, name), wiki(8, name, system="Pyro")], [
        uex(9, name, facilities={"has_refinery": True}),
        uex(10, name, system="Pyro", facilities={"has_refinery": False}),
    ])
    matches = find_hits(catalog, name)
    assert len(matches) == len(catalog.hits) == 2
    assert len({r.label for r in matches}) == 2
    verdicts = [service_values(r)["矿石精炼"] for r in matches]
    assert sum("有" in v for v in verdicts) == 1 and sum("无" in v for v in verdicts) == 1


def test_a_location_and_its_same_named_terminal_cannot_merge():
    name = "Anvil Depot"
    catalog = index([wiki(11, name, kind="LandingZone", classification="LandingZone")], [
        uex(12, name, resource="terminals", facilities={"has_refinery": True}, parents=(name,)),
    ])
    matches = find_hits(catalog, name)
    assert len(matches) == len(catalog.hits) == 2
    assert sum("有" in service_values(r).get("矿石精炼", "") for r in matches) == 1


def test_same_name_on_different_planets_cannot_share_facilities():
    name = "Depot One"
    catalog = index([wiki(13, name, kind="Outpost", parent="Hurston")], [
        uex(14, name, resource="outposts", facilities={"has_refinery": True}, parents=("ArcCorp",)),
    ])
    matches = find_hits(catalog, name)
    assert len(matches) == 2
    assert sum("有" in service_values(r).get("矿石精炼", "") for r in matches) == 1


def test_same_planet_different_moons_do_not_merge():
    w = wiki(40, "Ore Depot", kind="Outpost", parent="Crusader")
    w["path"].append("Daymar")
    u = uex(40, "Ore Depot", resource="outposts", parents=("Crusader", "Yela"))
    assert len(index([w], [u]).hits) == 2


def test_station_name_variant_and_star_system_qualifier():
    game = wiki(41, "Checkmate", system="Pyro")
    station = uex(41, "Checkmate Station", system="Pyro", nickname="Checkmate")
    shop = uex(42, "Weapons Shop - Checkmate", resource="terminals", system="Pyro")
    result = find_hits(index([game], [station, shop]), "Pyro Checkmate")
    assert len(result) == 1 and result[0].wiki and result[0].uex == station


async def test_offline_refresh_keeps_previous_data_and_partial_miss_is_reported(tmp_path, monkeypatch):
    svc = SimpleNamespace(client=object(), memo=TTLCache(), files=FileCache(tmp_path),
                          settings=SimpleNamespace(static_ttl=timedelta(days=1), uex_token=None),
                          localization=AsyncMock(return_value=Localization.empty()))
    game = wiki(43, "Quiet Outpost", kind="Outpost")
    monkeypatch.setattr(place_lookup, "fetch_wiki_directory", AsyncMock(return_value=[game]))
    before = await place_lookup._snapshot(svc, "wiki")
    unavailable = AsyncMock(side_effect=DataSourceError("源", "离线测试"))
    monkeypatch.setattr(place_lookup, "fetch_wiki_directory", unavailable)
    monkeypatch.setattr(place_lookup, "fetch_directory", unavailable)
    assert await place_lookup._snapshot(svc, "wiki", force=True) == before
    [match] = await place_lookup.search_places(svc, "Quiet Outpost")
    assert match.wiki["id"] == game["id"]
    with pytest.raises(DataSourceError, match="另一个数据源"):
        await place_lookup.search_places(svc, "Missing")
