"""Star Citizen Wiki API（https://api.star-citizen.wiki，文档 https://docs.star-citizen.wiki）。

舰船、物品数据来自游戏解包，并内嵌了 UEX 的游戏内售卖地点与价格、官网商店价格。
"""

from typing import Any
from urllib.parse import quote

import httpx

from ..http import get_json

SOURCE = "Star Citizen Wiki"
BASE = "https://api.star-citizen.wiki/api/v2"

# 舰船索引只保留搜索需要的字段，完整数据按需请求
VEHICLE_INDEX_FIELDS = ("name", "game_name", "shipmatrix_name", "class_name", "slug", "is_vehicle")


def vehicle_stats(v: dict[str, Any]) -> dict[str, Any]:
    """图片卡片里用来和同尺寸舰船比较的几项性能。"""
    speed = v.get("speed") or {}
    return {
        "size_class": v.get("size_class"),
        "is_spaceship": v.get("is_spaceship"),
        "scm": speed.get("scm"),
        "max": speed.get("max"),
        "cargo": v.get("cargo_capacity"),
        "health": v.get("health"),
        "shield": v.get("shield_hp"),
        "quantum": (v.get("quantum") or {}).get("quantum_speed"),
    }


async def list_vehicles(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    vehicles: list[dict[str, Any]] = []
    page = 1
    while True:
        data = await get_json(
            client,
            SOURCE,
            f"{BASE}/vehicles",
            params={"page[size]": 100, "page[number]": page},
        )
        if not data:
            break
        for v in data.get("data") or []:
            entry = {k: v.get(k) for k in VEHICLE_INDEX_FIELDS}
            entry["manufacturer"] = (v.get("manufacturer") or {}).get("code")
            entry["stats"] = vehicle_stats(v)
            vehicles.append(entry)
        last = (data.get("meta") or {}).get("last_page") or page
        if page >= last:
            break
        page += 1
    return vehicles


async def get_vehicle(client: httpx.AsyncClient, slug: str) -> dict[str, Any] | None:
    data = await get_json(client, SOURCE, f"{BASE}/vehicles/{quote(slug, safe='')}")
    return data.get("data") if data else None


async def search_items(client: httpx.AsyncClient, name: str, limit: int = 20) -> list[dict[str, Any]]:
    """按英文名搜索物品（服务端做包含匹配）。"""
    data = await get_json(
        client,
        SOURCE,
        f"{BASE}/items",
        params={"filter[name]": name, "page[size]": limit},
    )
    return (data or {}).get("data") or []


async def get_stats(client: httpx.AsyncClient) -> dict[str, Any] | None:
    data = await get_json(client, SOURCE, f"{BASE}/stats/latest")
    return data.get("data") if data else None


async def get_game_versions(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    data = await get_json(client, SOURCE, f"{BASE}/game-versions")
    return (data or {}).get("data") or []


async def list_items_by_type(client: httpx.AsyncClient, item_type: str) -> list[dict[str, Any]]:
    """某一类物品的全部条目（如 Shield、QuantumDrive），自动翻页。"""
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        data = await get_json(
            client,
            SOURCE,
            f"{BASE}/items",
            params={"filter[type]": item_type, "page[size]": 100, "page[number]": page},
        )
        if not data:
            break
        items += data.get("data") or []
        last = (data.get("meta") or {}).get("last_page") or page
        if page >= last:
            break
        page += 1
    return items


# 官网舰船矩阵：包含还没进游戏的概念船（游戏数据里没有它们）
SHIPMATRIX = "https://api.star-citizen.wiki/api/shipmatrix/vehicles"
FLIGHT_READY = "flight-ready"


async def list_concept_ships(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """舰船矩阵里尚未可飞的船（概念阶段、开发中），保留完整数据，数量很少。"""
    ships: list[dict[str, Any]] = []
    page = 1
    while True:
        data = await get_json(client, SOURCE, SHIPMATRIX, params={"page[size]": 200, "page[number]": page})
        if not data:
            break
        for v in data.get("data") or []:
            if (v.get("production_status") or {}).get("en_EN") != FLIGHT_READY and v.get("slug"):
                ships.append(v)
        last = (data.get("meta") or {}).get("last_page") or page
        if page >= last:
            break
        page += 1
    return ships


async def list_blueprints(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """全部制造蓝图（含材料，不含解锁任务的详细列表）。"""
    blueprints: list[dict[str, Any]] = []
    page = 1
    while True:
        data = await get_json(client, SOURCE, f"{BASE}/blueprints", params={"page[size]": 200, "page[number]": page})
        if not data:
            break
        blueprints += data.get("data") or []
        last = (data.get("meta") or {}).get("last_page") or page
        if page >= last:
            break
        page += 1
    return blueprints


async def get_blueprint(client: httpx.AsyncClient, uuid: str) -> dict[str, Any] | None:
    data = await get_json(client, SOURCE, f"{BASE}/blueprints/{quote(uuid, safe='')}")
    return data.get("data") if data else None


async def get_mission(client: httpx.AsyncClient, uuid: str) -> dict[str, Any] | None:
    data = await get_json(client, SOURCE, f"{BASE}/missions/{quote(uuid, safe='')}")
    return data.get("data") if data else None


# 维克洛（Wikelo，班努商人）的交换合约：带指定物品去换维克洛特别版飞船、武器、护甲
WIKELO_GIVER = "Wikelo"


async def list_wikelo_contracts(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """全部维克洛合约的详情（需要的物品、奖励、声望、前置任务）。"""
    data = await get_json(client, SOURCE, f"{BASE}/missions", params={"filter[mission_giver]": WIKELO_GIVER, "page[size]": 200})
    contracts = []
    for row in (data or {}).get("data") or []:
        detail = await get_mission(client, row["uuid"])
        if detail:
            for key in ("description_html", "entity_spawns", "mission_tokens"):
                detail.pop(key, None)
            contracts.append(detail)
    return contracts
