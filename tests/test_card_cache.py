from datetime import datetime
import asyncio
import os

import pytest

from scdata.card_cache import CardCache, data_day


def test_data_day_starts_at_0517():
    assert data_day(datetime(2026, 10, 19, 5, 16)) == "20261018"
    assert data_day(datetime(2026, 10, 19, 5, 17)) == "20261019"


async def test_help_revision_replaces_the_single_page_and_survives_restart(tmp_path):
    cache = CardCache(tmp_path)

    async def first():
        return [b"old help"]

    async def second():
        return [b"current help"]

    async def failed():
        raise RuntimeError("renderer unavailable")

    await cache.get_or_create("help_shore", first, content_revision=b"first")
    with pytest.raises(RuntimeError):
        await cache.get_or_create("help_shore", failed, content_revision=b"second")
    await cache.get_or_create("help_shore", second, content_revision=b"second")
    assert await CardCache(tmp_path).get_or_create("help_shore", failed, content_revision=b"second") == [b"current help"]
    assert len(list((tmp_path / "latest").glob("*.zip"))) == 1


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


async def test_template_update_never_serves_an_incompatible_fallback(tmp_path):
    async def unavailable():
        raise OSError("source offline")

    for old_layout in (b"", b"previous"):
        CardCache(tmp_path, layout=old_layout).put("ship_a", [b"old card"])
        current = CardCache(tmp_path, layout=b"current")
        assert current.get("ship_a") is None
        with pytest.raises(OSError):
            await current.get_or_create("ship_a", unavailable)

    current.put("ship_a", [b"new card"])
    current.invalidate()
    assert await current.get_or_create("ship_a", unavailable) == [b"new card"]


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
    assert [p.name for p in tmp_path.iterdir()] == ["latest"]
    assert cache.get("ship_a") == [b"x"]


def test_keys_are_filesystem_safe(tmp_path):
    cache = CardCache(tmp_path)
    cache.put("ship_a/b:c", [b"x"])
    assert cache.get("ship_a/b:c") == [b"x"]
    cache.put("ship_a_b_c", [b"other"])
    assert cache.get("ship_a/b:c") == [b"x"]


async def test_new_set_replaces_old_pages_only_after_success(tmp_path, monkeypatch):
    cache = CardCache(tmp_path)
    cache.put("ship_a", [b"first", b"second"])
    cache.put("ship_a_group", [b"group"])
    cache.invalidate()
    async def failure():
        raise OSError("unavailable")
    assert await cache.get_or_create("ship_a", failure) == [b"first", b"second"]

    from zipfile import ZipFile
    with monkeypatch.context() as patch:
        patch.setattr(ZipFile, "writestr", lambda *args: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises(OSError):
            cache.put("ship_a", [b"new"])
    assert await cache.get_or_create("ship_a", failure) == [b"first", b"second"]
    cache.put("ship_a", [b"only"])
    assert CardCache(tmp_path).get("ship_a") == [b"only"]
    assert await cache.get_or_create("ship_a_group", failure) == [b"group"]
    assert len(list(tmp_path.rglob("*.zip"))) == 2
    assert not list(tmp_path.rglob("*.tmp"))


async def test_data_change_during_render_restarts_with_new_source(tmp_path):
    cache = CardCache(tmp_path)
    entered, release = asyncio.Event(), asyncio.Event()
    count = 0
    async def render():
        nonlocal count
        count += 1
        if count == 1:
            entered.set()
            await release.wait()
            return [b"old"]
        return [b"new"]
    pending = asyncio.create_task(cache.get_or_create("ship_a", render))
    await entered.wait()
    cache.invalidate()
    release.set()
    assert await pending == [b"new"]
    assert cache.get("ship_a") == [b"new"]


def test_prune_legacy_only_with_successful_replacement(tmp_path, monkeypatch):
    today = "20261130"
    monkeypatch.setattr("scdata.card_cache.data_day", lambda: today)
    yesterday = tmp_path / "20261129"
    current = tmp_path / today
    yesterday.mkdir()
    current.mkdir()
    for d in (yesterday, current):
        (d / "ship_a.p1.jpg").write_bytes(d.name.encode())
        (d / "ship_a_detail.p1.jpg").write_bytes(b"first")
    (yesterday / "ship_a_detail.p2.jpg").write_bytes(b"second")
    (yesterday / "ship_a_group.p1.jpg").write_bytes(b"other")
    (yesterday / "manual.jpg").write_bytes(b"mine")
    cache = CardCache(tmp_path)
    cache.prune()
    assert not (yesterday / "ship_a.p1.jpg").exists()
    assert cache.get("ship_a") == [today.encode()]
    assert (yesterday / "ship_a_detail.p1.jpg").exists()
    cache.put("ship_a_detail", [b"one", b"two"])
    assert not list(tmp_path.rglob("ship_a_detail*.jpg"))
    assert (yesterday / "ship_a_group.p1.jpg").exists()
    assert (yesterday / "manual.jpg").read_bytes() == b"mine"


def test_restart_finishes_interrupted_cleanup_without_removing_unknown_files(tmp_path, monkeypatch):
    legacy = tmp_path / "20250101"
    legacy.mkdir()
    (legacy / "item_a.p1.jpg").write_bytes(b"old")
    (legacy / "item_a.p2.jpg.part").write_bytes(b"incomplete")
    cache = CardCache(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(cache, "_retire_legacy", lambda key: None)
        cache.put("item_a", [b"new"])
    restarted = CardCache(tmp_path)
    assert restarted.get("item_a") == [b"new"]
    assert not list(legacy.iterdir())
    for name in ("card-publish-abcd.tmp", "manual.tmp"):
        temp = cache.latest / name
        temp.write_bytes(b"temp")
        os.utime(temp, (1, 1))
    restarted.prune()
    assert (cache.latest / "manual.tmp").is_file()
    assert not (cache.latest / "card-publish-abcd.tmp").exists()
