import json
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from scdata.cards import concept_card_context, render_ship_card
from scdata.service import VehicleRef
from scdata.ship_detail import render_ship_detail, ship_detail_context
from scdata.ship_modules import CATALOG, modules_for, module_query_ship


def test_mission_module_catalog_has_ship_specific_evidence():
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    registered = set()
    for entry in catalog["entries"]:
        assert entry["ships"] and entry["summary"] and entry["modules"] and entry["sources"]
        names = {name.strip().casefold() for name in entry["ships"]}
        assert not registered.intersection(names), entry["ships"]
        registered.update(names)
        for module in entry["modules"]:
            assert all(module.get(k) for k in ("name", "effect", "status"))
        for source in entry["sources"]:
            url = urlsplit(source["url"])
            assert url.scheme == "https" and (url.hostname == "robertsspaceindustries.com" or
                url.hostname.endswith(".robertsspaceindustries.com") or url.hostname in {"www.youtube.com", "youtu.be"})


def test_galaxy_modules_in_systems_page_and_no_duplicate_on_combat_page():
    galaxy = VehicleRef("rsi-galaxy", "Galaxy", "RSI Galaxy", "RSI_Galaxy", "银河")
    context = ship_detail_context({"name": "Galaxy"}, "银河", lambda word: None)
    context["mission_modules"] = modules_for(galaxy)
    combat = BeautifulSoup(render_ship_detail(context, 1), "html.parser")
    systems = BeautifulSoup(render_ship_detail(context, 2), "html.parser")
    assert combat.select_one(".module-pointer") and not combat.select(".mission-modules")
    section = systems.select_one(".mission-modules")
    rows = {row.strong.get_text(): row.get_text(" ", strip=True) for row in section.select(".module-row")}
    assert "720 SCU" in rows["货运舱"] and "已实装" in rows["医疗舱"]
    assert "官方规划" in rows["精炼舱"] and section.select_one(".module-source a[href]")
    assert module_query_ship("RSI Galaxy modules") and module_query_ship("银河的模块")


def test_concept_ship_shows_declared_modules_only_for_listed_hulls():
    context = concept_card_context({"name": "Example"}, "示例")
    context["mission_modules"] = modules_for(VehicleRef("unknown", "Other", "Other", "", None))
    assert not BeautifulSoup(render_ship_card(context), "html.parser").select(".mission-modules")
    context["mission_modules"] = modules_for(VehicleRef("concept-endeavor", "Endeavor", "Endeavor", "", None, concept=True))
    assert BeautifulSoup(render_ship_card(context), "html.parser").select(".mission-modules .module-row")
    assert module_query_ship("量子模块") is None and module_query_ship("极光 MR 模块") is None
    assert module_query_ship("先锋重步模块") is None
    assert module_query_ship("超黄模块") == "F7C-M Super Hornet"
