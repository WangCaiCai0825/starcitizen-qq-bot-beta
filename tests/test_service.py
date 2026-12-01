import asyncio
import os
import time
from dataclasses import replace
from datetime import timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest
import respx

from sc_mocks import mock_commodities as _mock_commodities
from sc_mocks import mock_localization as _mock_localization
from sc_mocks import mock_vehicles as _mock_vehicles
from scdata import Settings
from scdata.cache import FileCache
from scdata.errors import DataSourceError
from scdata.search import pick
from scdata.service import SCService
from scdata.sources import rsi_web


def test_prune_abandoned_downloads_only_removes_aged_owned_staging(tmp_path):
    images = tmp_path / "images"
    images.mkdir()
    old = images / ".sc-download-abandoned.part"
    recent = images / ".sc-download-running.part"
    unrelated = images / "original.part"
    current = images / "latest.jpg"
    yesterday = time.time() - 90000
    for path in (old, recent, unrelated, current):
        path.write_bytes(b"cache")
        if path != recent:
            os.utime(path, (yesterday, yesterday))
    FileCache(tmp_path).prune_abandoned_downloads()
    assert set(images.iterdir()) == {recent, unrelated, current}


@pytest.fixture
def service(tmp_path) -> SCService:
    return SCService(Settings(cache_dir=tmp_path / "cache", alias_file=tmp_path / "none.yaml"))


async def test_super_hornet_nickname_only_offers_verified_generations(service, monkeypatch):
    from scdata.aliases import Aliases
    from scdata.search import NameIndex
    from scdata.service import VehicleRef

    service.aliases = Aliases.load(Settings().alias_file)
    index = NameIndex()
    for name in ("F7C Hornet Mk I", "F7C Hornet Mk II", "F7A Hornet Mk II", "F7C-M Hornet Heartseeker Mk II",
                 "F7C-M Super Hornet Mk I", "F7C-M Super Hornet Mk II"):
        ref = VehicleRef(name, name, f"Anvil {name}", name, None)
        index.add(ref, [ref.name, ref.game_name])
    monkeypatch.setattr(service, "vehicle_index", AsyncMock(return_value=index))
    try:
        for alias in ("超黄", "超级大黄蜂"):
            matches = await service.find_vehicles(alias)
            assert [m.item.name for m in matches] == ["F7C-M Super Hornet Mk I", "F7C-M Super Hornet Mk II"]
            assert pick(matches) is None
        assert pick(await service.find_vehicles("超黄 MK2")).name == "F7C-M Super Hornet Mk II"
        ordinary = await service.find_vehicles("普黄")
        assert [m.item.name for m in ordinary] == ["F7C Hornet Mk I", "F7C Hornet Mk II"]
        assert pick(ordinary) is None
    finally:
        await service.close()


async def test_idris_nickname_offers_two_models_once(service, monkeypatch):
    from scdata.aliases import Aliases
    from scdata.search import NameIndex
    from scdata.service import VehicleRef

    service.aliases = Aliases.load(Settings().alias_file)
    index = NameIndex()
    for name, key in (("Idris-M", "AEGS_Idris_M"), ("Idris-P", "AEGS_Idris_P"), ("Idris-P", "AEGS_Idris_P_FW_25")):
        ref = VehicleRef(key, name, f"Aegis {name}", key, None)
        index.add(ref, [ref.name, ref.game_name, ref.class_name])
    monkeypatch.setattr(service, "vehicle_index", AsyncMock(return_value=index))
    try:
        matches = await service.find_vehicles("小姨")
        assert [m.item.class_name for m in matches] == ["AEGS_Idris_M", "AEGS_Idris_P"]
        assert pick(matches) is None
        assert pick(await service.find_vehicles("姨Ｍ")).name == "Idris-M"
    finally:
        await service.close()


async def test_concurrent_card_requests_share_the_render_across_pruning(service):
    from scdata.card_builder import card_cache

    started, release = asyncio.Event(), asyncio.Event()

    async def create():
        started.set()
        await release.wait()
        return [b"first", b"second"]

    render = AsyncMock(side_effect=create)
    cache = card_cache(service)
    cache.put("another", [b"existing"])
    first = asyncio.create_task(cache.get_or_create("ship_test", render))
    await asyncio.wait_for(started.wait(), 2)
    cache.prune()
    second = asyncio.create_task(card_cache(service).get_or_create("ship_test", render))
    await asyncio.sleep(0)
    release.set()
    try:
        assert await asyncio.gather(first, second) == [[b"first", b"second"]] * 2
        render.assert_awaited_once()
    finally:
        await service.close()


async def test_failed_rebuild_does_not_signal_cache_invalidation(tmp_path, monkeypatch):
    svc = SCService(Settings(cache_dir=tmp_path / "cache", database_path=tmp_path / "game.db"))
    monkeypatch.setattr("scdata.service.build_database", AsyncMock(side_effect=DataSourceError("Wiki", "断线")))
    try:
        assert await svc.ensure_database() is False
    finally:
        await svc.close()


async def test_org_snapshot_survives_restart_and_honors_confirmed_removal(service, monkeypatch):
    org = rsi_web.Organization(
        sid="SAMPLE", name="Sample organization", members=12, model=None, commitment=None,
        primary_focus=None, secondary_focus=None, exclusive=False,
        url="https://robertsspaceindustries.com/orgs/SAMPLE", sections={"history": ["Public history"]},
    )
    fetch = AsyncMock(return_value=org)
    monkeypatch.setattr(rsi_web, "fetch_org", fetch)
    restarted = SCService(service.settings)
    expired = SCService(replace(service.settings, profile_ttl=timedelta(0)))
    try:
        assert await service.org("sample") == org
        fetch.side_effect = DataSourceError("RSI 官网", "网络错误")
        assert await restarted.org("SAMPLE") == org
        assert fetch.await_count == 1
        cached = await expired.org("sample")
        assert cached.cached_at.tzinfo == timezone.utc
        assert replace(cached, cached_at=None) == org
        with pytest.raises(DataSourceError):
            await expired.org("OTHER")
        fetch.side_effect = None
        fetch.return_value = None
        assert await expired.org("SAMPLE") is None
        fetch.side_effect = DataSourceError("RSI 官网", "网络错误")
        with pytest.raises(DataSourceError):
            await expired.org("SAMPLE")
    finally:
        await service.close()
        await restarted.close()
        await expired.close()


@respx.mock(assert_all_called=False)
async def test_vehicle_search_with_chinese_name_and_variants(respx_mock, service):
    _mock_localization(respx_mock)
    _mock_vehicles(respx_mock)

    matches = await service.find_vehicles("黑弯刀")
    chosen = pick(matches)
    assert chosen is not None and chosen.slug == "drak-cutlass-black"
    assert chosen.zh == "德雷克 黑弯刀" and chosen.variant is None

    variant = next(m.item for m in matches if m.item.slug.endswith("bis2950"))
    assert variant.variant == "BIS2950"
    assert variant.label == "德雷克 黑弯刀（Drake Cutlass Black · BIS2950）【年度最佳 2950】"

    # 没有基础款的同名船都列出来，并标注各自的后缀
    corsairs = await service.find_vehicles("Corsair PYAM Exec")
    assert pick(corsairs) is None
    assert {m.item.variant for m in corsairs} == {"Military", "Stealth"}
    await service.close()


@respx.mock(assert_all_called=False)
async def test_index_falls_back_to_english_when_localization_down(respx_mock, service):
    _mock_localization(respx_mock, ok=False)
    _mock_vehicles(respx_mock)

    matches = await service.find_vehicles("Cutlass Black")
    assert pick(matches).zh is None
    # 中文索引不可用时不缓存，下次查询会重试
    assert "vehicles" not in service._indexes
    assert await service.find_vehicles("黑弯刀") == []
    await service.close()


@respx.mock(assert_all_called=False)
async def test_commodity_search_and_prices(respx_mock, service):
    _mock_localization(respx_mock)
    _mock_commodities(respx_mock)
    prices = respx_mock.get("https://api.uexcorp.uk/2.0/commodities_prices", params={"id_commodity": "1"}).mock(
        return_value=httpx.Response(200, json={"status": "ok", "data": [{"terminal_name": "Area 18", "price_sell": 10000}]})
    )

    chosen = pick(await service.find_commodities("艾格瑞金属"))
    assert chosen is not None and chosen.id == 1 and chosen.label == "艾格瑞金属（Agricium）"

    rows = await service.commodity_prices(chosen)
    await service.commodity_prices(chosen)
    assert rows[0]["price_sell"] == 10000
    assert prices.call_count == 2  # 价格每次查询都现拿，不走缓存
    await service.close()


@respx.mock(assert_all_called=False)
async def test_uex_error_status_raises(respx_mock, service):
    _mock_localization(respx_mock)
    respx_mock.get("https://api.uexcorp.uk/2.0/commodities").mock(
        return_value=httpx.Response(200, json={"status": "invalid_token", "data": []})
    )
    with pytest.raises(DataSourceError):
        await service.find_commodities("Agricium")
    await service.close()


@respx.mock
async def test_file_cache_uses_stale_copy_when_download_fails(respx_mock, tmp_path):
    cache = FileCache(tmp_path)
    stale = tmp_path / "data.txt"
    stale.write_text("old", encoding="utf-8")
    old = time.time() - 3 * 86400
    os.utime(stale, (old, old))
    respx_mock.get("https://example.com/a").mock(return_value=httpx.Response(500))
    respx_mock.get("https://example.com/b").mock(side_effect=httpx.ConnectError("down"))

    async with httpx.AsyncClient() as client:
        path = await cache.ensure_download(
            client, "data.txt", ["https://example.com/a", "https://example.com/b"], timedelta(hours=1)
        )
        await cache.wait_refreshing()
    assert path.read_text(encoding="utf-8") == "old"


@respx.mock
async def test_file_cache_answers_with_stale_copy_and_refreshes_in_background(respx_mock, tmp_path):
    """过期的旧文件先拿来用，不等下载；后台下好后文件换成新的。"""
    cache = FileCache(tmp_path)
    stale = tmp_path / "data.txt"
    stale.write_text("old", encoding="utf-8")
    old = time.time() - 3 * 86400
    os.utime(stale, (old, old))
    route = respx_mock.get("https://example.com/a").mock(return_value=httpx.Response(200, text="new"))

    async with httpx.AsyncClient() as client:
        path = await cache.ensure_download(client, "data.txt", ["https://example.com/a"], timedelta(hours=1))
        assert path.read_text(encoding="utf-8") == "old"  # 马上返回旧的
        await cache.ensure_download(client, "data.txt", ["https://example.com/a"], timedelta(hours=1))
        await cache.wait_refreshing()
    assert path.read_text(encoding="utf-8") == "new" and route.call_count == 1  # 只在后台下了一次

    async def build() -> str:
        return '{"v": 2}'

    stale_json = tmp_path / "x.json"
    stale_json.write_text('{"v": 1}', encoding="utf-8")
    os.utime(stale_json, (old, old))
    got = await cache.ensure_json("x.json", timedelta(hours=1), build)
    assert got.read_text(encoding="utf-8") == '{"v": 1}'
    await cache.wait_refreshing()
    assert got.read_text(encoding="utf-8") == '{"v": 2}'


@respx.mock
async def test_file_cache_tries_next_mirror(respx_mock, tmp_path):
    cache = FileCache(tmp_path)
    respx_mock.get("https://example.com/a").mock(side_effect=httpx.ConnectError("down"))
    respx_mock.get("https://example.com/b").mock(return_value=httpx.Response(200, text="fresh"))

    async with httpx.AsyncClient() as client:
        path = await cache.ensure_download(
            client, "data.txt", ["https://example.com/a", "https://example.com/b"], timedelta(hours=1)
        )
    assert path.read_text(encoding="utf-8") == "fresh"


async def test_image_refresh_keeps_last_copy_and_removes_partial_downloads(tmp_path):
    cache = FileCache(tmp_path)
    target = tmp_path / "images" / "same.jpg"
    target.parent.mkdir()
    target.write_bytes(b"previous image")

    class Interrupted(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"incomplete"
            raise httpx.ReadError("broken connection")

    replies = iter([
        httpx.Response(200, text="<html>temporary error</html>", headers={"Content-Type": "text/html"}),
        httpx.Response(200, content=b""),
        httpx.Response(200, stream=Interrupted()),
        httpx.Response(200, content=b"latest image", headers={"Content-Type": "image/jpeg"}),
    ])
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: next(replies))) as client:
        for expected in [b"previous image"] * 3 + [b"latest image"]:
            path = await cache.ensure_download(client, "images/same.jpg", ["https://example.com/ship.jpg"],
                                               timedelta(days=30), force=True, image=True)
            assert path.read_bytes() == expected
            assert list(target.parent.iterdir()) == [target]


@respx.mock(assert_all_called=False)
async def test_concept_ships_searchable_with_matrix_detail(respx_mock, service):
    _mock_localization(respx_mock)
    _mock_vehicles(respx_mock)

    kraken = pick(await service.find_vehicles("海妖"))
    assert kraken is not None and kraken.concept and kraken.slug == "concept-kraken"
    assert kraken.class_name == "DRAK_Kraken" and kraken.label == "德雷克 海妖（Kraken） [概念]"
    assert (await service.vehicle_detail(kraken))["cargo_capacity"] == 3792
    # 已经在游戏里的船不会再以概念船收录一次
    assert not any(m.item.concept for m in await service.find_vehicles("Cutlass Black"))
    await service.close()


@respx.mock(assert_all_called=False)
async def test_concept_list_failure_keeps_game_ships(respx_mock, service):
    _mock_localization(respx_mock)
    _mock_vehicles(respx_mock)
    respx_mock.get("https://api.star-citizen.wiki/api/shipmatrix/vehicles").mock(return_value=httpx.Response(503))

    assert pick(await service.find_vehicles("黑弯刀")).slug == "drak-cutlass-black"
    assert await service.find_vehicles("Kraken") == []
    await service.close()
