from types import SimpleNamespace

import pytest
import httpx

from scdata import production_data as data


async def test_scmdb_version_manifest_updates_without_erasing_on_failure(tmp_path):
    payload = [{"version": "4.10.3-live.13220821"}, {"version": "5.0.0-ptu.13284307"}]
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as client:
        svc = SimpleNamespace(client=client, settings=SimpleNamespace(database_path=tmp_path/"game.db"))
        await data.refresh_reference(svc)
        before = data.reference_versions(svc)
        assert before["PTU"] == "5.0.0-PTU.13284307"
        payload.clear()
        with pytest.raises(ValueError):
            await data.refresh_reference(svc)
        assert data.reference_versions(svc) == before


async def test_update_failure_leaves_verified_data_and_retries(tmp_path, monkeypatch):
    svc = SimpleNamespace(settings=SimpleNamespace(database_path=tmp_path / "game.db"), client=None)
    old, new = "4.10.3-LIVE.1", "4.10.3-LIVE.2"
    version = old
    broken = False

    async def fetch(_, endpoint, params=None):
        if endpoint == "game-versions":
            return {"data": [{"code": version, "channel": "live"}]}
        if endpoint == "blueprints/b":
            if broken:
                raise RuntimeError("upstream interrupted")
            return {"data": {"uuid": "b", "aspects": [], "game_version": version,
                             "craft_time_seconds": int(version[-1])}}
        uid = {"blueprints":"b","missions":"m","commodities":"c"}[endpoint]
        return {"data":[{"uuid":uid, "game_version":version}],
                "meta":{"total":1,"last_page":1,"current_page":1}}

    monkeypatch.setattr(data,"_fetch",fetch)
    from unittest.mock import AsyncMock
    monkeypatch.setattr(data, "refresh_reference", AsyncMock())
    await data.refresh_catalogs(svc, force=True)
    assert data.load_catalog(svc)["version"] == old
    assert data.load_catalog(svc,"PTU") is None
    version, broken = new, True
    with pytest.raises(RuntimeError):
        await data.refresh_catalogs(svc,force=True)
    assert data.load_catalog(svc)["version"] == old
    broken = False
    await data.refresh_catalogs(svc,force=True)
    assert data.load_catalog(svc)["blueprints"]["b"]["craft_time_seconds"] == 2
    assert "调整 1" in data.catalog_meta(svc,"LIVE")["delta"]
    assert sorted(p.name for p in (tmp_path/"production").iterdir()) == ["LIVE.db","last-check"]
    version = old
    await data.refresh_catalogs(svc,force=True)
    assert data.load_catalog(svc)["version"] == new
