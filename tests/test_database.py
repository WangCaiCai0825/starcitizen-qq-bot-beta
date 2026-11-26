import httpx
import respx

from sc_mocks import VEHICLES, mock_vehicles
from scdata.database import GameDatabase, build_database

ITEMS = [
    {"uuid": "1", "name": "FR-66", "class_name": "SHLD_GODI_S01_FR66_SCItem", "type": "Shield", "size": 1, "grade": "A", "class": "Military", "shield": {"max_health": 3168}},
    {"uuid": "2", "name": "Palisade", "class_name": "SHLD_X_S02", "type": "Shield", "size": 2, "grade": "C", "class": "Civilian"},
    {"uuid": "3", "name": "P4-AR Rifle", "class_name": "behr_rifle_ballistic_01", "type": "WeaponPersonal", "size": 2},
    {"uuid": "4", "name": "100% Discount_Item", "class_name": "x", "type": "Misc", "size": 0},
]


MISSION_URL = "https://api.star-citizen.wiki/missions/m-1"
BLUEPRINTS = [
    # 需要任务解锁：列表里只有任务个数，详情里才有任务列表
    {"uuid": "bp-1", "output_item_uuid": "1", "output_class": "SHLD_GODI_S01_FR66_SCItem", "unlocking_missions_count": 1,
     "craft_time_seconds": 930, "ingredients": [{"name": "Lindinium", "kind": "resource", "quantity_scu": 3.1}]},
    {"uuid": "bp-2", "output_item_uuid": "3", "output_class": "behr_rifle_ballistic_01", "unlocking_missions_count": 0,
     "is_available_by_default": True, "craft_time_seconds": 150, "ingredients": []},
]


def _mock_api(router: respx.Router) -> None:
    router.get("https://api.star-citizen.wiki/api/v2/blueprints").mock(
        return_value=httpx.Response(200, json={"data": BLUEPRINTS, "meta": {"last_page": 1}})
    )
    router.get("https://api.star-citizen.wiki/api/v2/blueprints/bp-1").mock(
        return_value=httpx.Response(200, json={"data": {**BLUEPRINTS[0], "unlocking_missions": [
            {"title": "Assist Vessel Tranquility", "debug_name": "InterSec_Nyx_TSG", "chance": 1, "web_url": MISSION_URL}
        ]}})
    )
    router.get("https://api.star-citizen.wiki/api/v2/missions/m-1").mock(
        return_value=httpx.Response(200, json={"data": {"uuid": "m-1", "title": "Assist Vessel Tranquility",
                                                         "mission_giver": "InterSec", "description_html": "很长的简报"}})
    )
    mock_vehicles(router)
    for v in VEHICLES:
        router.get(f"https://api.star-citizen.wiki/api/v2/vehicles/{v['slug']}").mock(
            return_value=httpx.Response(200, json={"data": {**v, "version": "4.10.2-LIVE.1", "ports": [{"name": "p"}]}})
        )
    router.get("https://api.star-citizen.wiki/api/v2/items", params={"page[number]": "1"}).mock(
        return_value=httpx.Response(200, json={"data": ITEMS[:2], "meta": {"last_page": 2}})
    )
    router.get("https://api.star-citizen.wiki/api/v2/items", params={"page[number]": "2"}).mock(
        return_value=httpx.Response(200, json={"data": ITEMS[2:], "meta": {"last_page": 2}})
    )


@respx.mock(assert_all_called=False)
async def test_build_and_query(respx_mock, tmp_path):
    _mock_api(respx_mock)
    target = tmp_path / "game.db"
    async with httpx.AsyncClient() as client:
        fresh = await build_database(client, target)
    assert not target.exists()  # 由调用方关掉旧连接后再替换
    fresh.replace(target)

    db = GameDatabase(target)
    try:
        assert db.counts() == {"vehicles": len(VEHICLES), "items": len(ITEMS), "blueprints": 2, "missions": 1}
        assert db.meta()["game_version"] == "4.10.2-LIVE.1"
        # 舰船详情完整保存，按 slug 或类名都能取
        assert db.vehicle("drak-cutlass-black")["ports"] == [{"name": "p"}]
        assert db.vehicle("drak_cutlass_black")["slug"] == "drak-cutlass-black"
        assert db.vehicle("nope") is None
        # 物品按类型、尺寸、名称检索
        assert [i["name"] for i in db.items_by_type("Shield")] == ["FR-66", "Palisade"]
        assert [i["name"] for i in db.items_by_type("Shield", 2)] == ["Palisade"]
        assert db.items_by_name("fr-66")[0]["shield"]["max_health"] == 3168
        assert db.search_item_names("P4") == ["P4-AR Rifle"]
        # LIKE 里的 % 和 _ 按字面匹配
        assert db.search_item_names("100%") == ["100% Discount_Item"]
        assert db.search_item_names("0_") == []
        # 蓝图按产出物品找到，需要解锁的带上了详情里的任务；任务去掉了用不到的大字段
        shield = db.items_by_name("FR-66")[0]
        assert db.blueprint_for(shield)["unlocking_missions"][0]["title"] == "Assist Vessel Tranquility"
        assert db.blueprint_for(db.items_by_name("Palisade")[0]) is None
        mission = db.mission("m-1")
        assert mission["mission_giver"] == "InterSec" and "description_html" not in mission
    finally:
        db.close()


@respx.mock(assert_all_called=False)
async def test_failed_download_leaves_old_database(respx_mock, tmp_path):
    respx_mock.get("https://api.star-citizen.wiki/api/v2/vehicles").mock(return_value=httpx.Response(503))
    target = tmp_path / "game.db"
    target.write_bytes(b"old")
    async with httpx.AsyncClient() as client:
        try:
            await build_database(client, target)
        except Exception:
            pass
    assert target.read_bytes() == b"old"
