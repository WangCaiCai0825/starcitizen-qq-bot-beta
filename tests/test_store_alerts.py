from unittest.mock import AsyncMock

import pytest

from scdata.errors import DataSourceError
from scdata.sources import rsi_store
from scdata.store_alerts import Offer, compare_store, format_store_batches


def store_page(ids, total):
    products = [
        {"id": str(i), "name": f"Ship {i}", "price": {"amount": 10000}, "isWarbond": True,
         "stock": {"unlimited": True, "available": True}}
        for i in ids
    ]
    return [{"data": {"store": {"listing": {"resources": products, "totalCount": total}}}}]


@pytest.mark.parametrize("next_page", [
    store_page([], 2), store_page([1], 2), store_page([2], 3),
    [{"data": {"store": {"listing": {"resources": None, "totalCount": 2}}}}],
    [dict(store_page([2], 2)[0], errors=[{"message": "partial data"}])],
])
async def test_rejects_incomplete_or_shifting_store(monkeypatch, next_page):
    monkeypatch.setattr(rsi_store, "_post", AsyncMock(side_effect=[store_page([1], 2), next_page]))
    with pytest.raises(DataSourceError):
        await rsi_store.standalone_ships(None)


async def test_store_has_no_five_page_truncation(monkeypatch):
    pages = [store_page([i], 7) for i in range(1, 8)]
    monkeypatch.setattr(rsi_store, "_post", AsyncMock(side_effect=pages))
    assert len(await rsi_store.standalone_ships(None)) == 7


def test_only_visible_wb_upgrade_skus_determine_their_own_stock():
    catalog = [{"data": {"ships": [{"id": 1, "name": "Carrack", "skus": [
        {"id": 4, "title": "Warbond Edition"}, {"id": 5, "title": "Standard Edition"},
        {"id": 6, "title": "Warbond Edition (old)"},
    ]}]}}]
    visible_skus = [
        {"id": 5, "price": 60000, "available": True, "unlimitedStock": True, "availableStock": 0},
        {"id": 4, "price": 56000, "available": True, "unlimitedStock": False, "availableStock": 0},
    ]
    filtered = [{"data": {"to": {"ships": [{"id": 1, "skus": visible_skus}]}}}]
    assert rsi_store.warbond_offers(catalog, filtered) == [rsi_store.WarbondUpgrade(4, "Carrack", 560.0, "sold_out")]
    visible_skus[1]["unlimitedStock"] = True
    assert rsi_store.warbond_offers(catalog, filtered)[0].status == "available"
    visible_skus[1]["id"] = 999
    with pytest.raises(DataSourceError):
        rsi_store.warbond_offers(catalog, filtered)


def offer(name, kind="ship", status="available"):
    return Offer(kind=kind, name=name, label=name, price=100, status=status)


def test_same_ship_and_ccu_keep_separate_stock_history():
    before = {"ship:1": offer("北极星"), "ccu:1": offer("北极星", kind="ccu")}
    after = {"ship:1": offer("北极星", status="sold_out"), "ship:2": offer("云雀")}
    batch, = format_store_batches(compare_store(before, after))
    assert "整船 WB 售罄｜北极星" in batch and "WB CCU 下架｜北极星" in batch
    assert "整船 WB 上架｜云雀" in batch
    back, = format_store_batches(compare_store(after, before))
    assert "整船 WB 恢复销售｜北极星" in back and "目标舰 WB 估值 $100" in back
    assert not compare_store(before, {"ship:1": dict(before["ship:1"], price=99, label="Polaris"), "ccu:1": before["ccu:1"]})


def test_large_change_keeps_every_offer_in_self_contained_messages():
    changes = compare_store({}, {f"ship:{i}": offer(f"货船测试型号-{i:03d}") for i in range(150)})
    batches = format_store_batches(changes)
    assert len(batches) > 1
    for batch in batches:
        assert batch.startswith("【RSI 商店变动】") and batch.endswith("/wbccu")
        assert len(batch.encode()) <= 1900
    all_text = "\n".join(batches)
    assert all_text.count("整船 WB 上架｜") == len(changes)
    assert all(all_text.count(c.offer["label"]) == 1 for c in changes)
