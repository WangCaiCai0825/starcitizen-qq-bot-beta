from datetime import datetime

from scdata.card_cache import CardCache, data_day


def test_data_day_starts_at_0517():
    assert data_day(datetime(2026, 10, 19, 5, 16)) == "20261018"
    assert data_day(datetime(2026, 10, 19, 5, 17)) == "20261019"


async def test_get_or_create_renders_once(tmp_path):
    cache = CardCache(tmp_path)
    calls = 0

    async def render() -> list[bytes]:
        nonlocal calls
        calls += 1
        return [b"page1", b"page2"]

    assert await cache.get_or_create("catalog_Shield_all", render) == [b"page1", b"page2"]
    assert await cache.get_or_create("catalog_Shield_all", render) == [b"page1", b"page2"]
    assert calls == 1


async def test_empty_result_not_cached(tmp_path):
    cache = CardCache(tmp_path)

    async def render() -> list[bytes]:
        return []

    assert await cache.get_or_create("ship_missing", render) == []
    assert cache.get("ship_missing") is None


def test_prune_removes_other_days(tmp_path):
    cache = CardCache(tmp_path)
    cache.put("ship_a", [b"x"])
    (tmp_path / "20000101").mkdir()
    cache.prune()
    assert [p.name for p in tmp_path.iterdir()] == [data_day()]
    assert cache.get("ship_a") == [b"x"]


def test_keys_are_filesystem_safe(tmp_path):
    cache = CardCache(tmp_path)
    cache.put("ship_a/b:c", [b"x"])
    assert cache.get("ship_a/b:c") == [b"x"]
