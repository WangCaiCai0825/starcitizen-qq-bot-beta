from uuid import UUID

import httpx
import pytest

from scdata import place_wiki
from scdata.errors import DataSourceError


VERSION = "4.10.3-LIVE.12345"


def location(n, name, parent=None):
    return {
        "uuid": str(UUID(int=n)), "name": name, "version": VERSION,
        "amenities": [], "description": "Above the planet", "system": "Stanton",
        "parent": {"uuid": parent["uuid"], "name": parent["name"]} if parent else None,
        "type": {"name": "Space station", "classification": "Station"},
        "hide_in_world": False, "hide_in_starmap": False, "block_travel": False,
    }


def transport(pages, channel="live"):
    def handle(request):
        if request.url.path.endswith("/game-versions/default"):
            return httpx.Response(200, json={"data": {"channel": channel, "code": VERSION}})
        assert request.url.path == "/api/locations"
        params = request.url.params
        assert params["include"] == "amenities" and params["version"] == VERSION
        assert params["page[size]"] == "2"
        number = int(params["page[number]"])
        total, rows = pages(params["sort"], number)
        return httpx.Response(200, json={"data": rows, "meta": {
            "total": total, "per_page": 2, "current_page": number, "last_page": (total + 1) // 2,
        }})
    return httpx.MockTransport(handle)


@pytest.fixture(autouse=True)
def small_pages(monkeypatch):
    monkeypatch.setattr(place_wiki, "PAGE_SIZE", 2)


@pytest.mark.asyncio
async def test_game_labels_hierarchy_and_localization():
    planet = location(1, "ArcCorp")
    station = location(2, "ARC-L1 Wide Forest Station", planet)
    station["amenities"] = [{"name": "Commodity Trading - Freight Elevator", "display_name": "Commodity Trading"}]
    hidden = location(3, "<= PLACEHOLDER =>")
    internal = location(4, "@untranslated_label")
    pages = [[planet, station], [hidden, internal]]

    class Localizer:
        def phrase_zh(self, name):
            return {"ArcCorp": "弧光星"}.get(name)

        def text_zh(self, description):
            return "位于行星上方" if description == "Above the planet" else None

    async with httpx.AsyncClient(transport=transport(lambda _, n: (4, pages[n - 1]))) as client:
        records = await place_wiki.fetch_wiki_directory(client, Localizer())
    assert [r["name"] for r in records] == [planet["name"], station["name"]]
    assert records[0]["zh"] == "弧光星"
    assert records[1]["path"] == ["Stanton", "ArcCorp"]
    assert records[1]["amenities"] == ["Commodity Trading - Freight Elevator"]
    assert records[1]["description_zh"] == "位于行星上方"
    assert records[1]["parent_id"] == planet["uuid"]
    assert station["uuid"] in records[1]["source_url"] and VERSION in records[1]["source_url"]


@pytest.mark.asyncio
async def test_alternative_order_recovers_duplicate_across_pages():
    a, b, c = (location(n, "Site") for n in (1, 2, 3))

    def pages(order, number):
        rows = [[a, b], [b]] if order == "-name" else [[c, a], [a]]
        return 3, rows[number - 1]

    async with httpx.AsyncClient(transport=transport(pages)) as client:
        records = await place_wiki.fetch_wiki_directory(client)
    assert {r["id"] for r in records} == {a["uuid"], b["uuid"], c["uuid"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["duplicate", "truncated", "version", "id", "amenities", "total", "channel"])
async def test_refuses_incomplete_or_mixed_directory(fault):
    a, b, c = (location(n, "Site") for n in (1, 2, 3))
    if fault == "version":
        c["version"] = "4.0-PTU"
    if fault == "id":
        c.pop("uuid")
    if fault == "amenities":
        del c["amenities"]

    def pages(_, number):
        if number == 1:
            return 3, [a, b]
        if fault == "total":
            return 4, [c, a]
        if fault == "truncated":
            return 3, []
        return 3, [a] if fault == "duplicate" else [c]

    async with httpx.AsyncClient(transport=transport(pages, "ptu" if fault == "channel" else "live")) as client:
        with pytest.raises(DataSourceError):
            await place_wiki.fetch_wiki_directory(client)
