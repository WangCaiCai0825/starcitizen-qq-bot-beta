import os
import time
from datetime import timedelta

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


@pytest.fixture
def service(tmp_path) -> SCService:
    return SCService(Settings(cache_dir=tmp_path / "cache", alias_file=tmp_path / "none.yaml"))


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
