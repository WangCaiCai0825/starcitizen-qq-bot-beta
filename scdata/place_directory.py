"""UEX 公开地点目录。设施标记只描述该地点，站点与现场终端证据分开保留。"""

import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx

from .errors import DataSourceError
from .sources import uex


PLACE_SOURCES = {
    "star_systems": "星系", "planets": "行星", "moons": "卫星", "orbits": "轨道地点",
    "space_stations": "空间站", "cities": "城市", "outposts": "前哨站", "poi": "兴趣点",
    "jump_points": "跳跃通道", "terminals": "站点终端",
}
FACILITIES = {
    "has_cargo_center": "货运中心", "has_freight_elevator": "货运电梯",
    "has_loading_dock": "装卸码头", "has_docking_port": "对接口",
    "has_trade_terminal": "商品交易", "has_refinery": "矿石精炼",
    "has_clinic": "医疗", "has_habitation": "住宿", "has_refuel": "补给燃料",
    "has_repair": "维修", "has_food": "餐饮", "has_shops": "商店",
    "has_quantum_marker": "量子导航标记", "has_gravity": "重力",
}
# 仅按最具体的所属地点归并，不能把一座城市下辖空间站的设施算作整个城市的。
_OWNERS = (("id_poi", "poi"), ("id_outpost", "outposts"),
           ("id_space_station", "space_stations"), ("id_city", "cities"))
_OWNER_FIELD = {table: key for key, table in _OWNERS}
_TERMINAL_FLAGS = {
    "is_cargo_center": "has_cargo_center", "has_freight_elevator": "has_freight_elevator",
    "has_loading_dock": "has_loading_dock", "has_docking_port": "has_docking_port",
    "is_habitation": "has_habitation",
    "is_refuel": "has_refuel", "is_repair": "has_repair", "is_food": "has_food",
}
_PATH_FIELDS = ("star_system_name", "planet_name", "orbit_name", "moon_name", "city_name",
                "space_station_name", "outpost_name", "poi_name")


@dataclass(frozen=True)
class DirectoryPlace:
    resource: str
    id: int
    name: str
    nickname: str = ""
    path: tuple[str, ...] = ()
    facilities: dict[str, bool | None] = field(default_factory=dict)
    live: bool | None = None
    decommissioned: bool | None = None
    source_url: str = ""
    terminal_facilities: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    terminal_source_url: str = ""
    poitype: str = ""
    subtype: str = ""

    @property
    def key(self):
        return f"{self.resource}:{self.id}"


def _flag(value):
    if (type(value) in (int, bool) and value == 1) or value == "1":
        return True
    if (type(value) in (int, bool) and value == 0) or value == "0":
        return False
    return None


def _valid_id(value):
    return type(value) is int and value > 0


def _name(resource, row):
    if resource == "jump_points":
        origin = row.get("star_system_origin_name")
        destination = row.get("star_system_destination_name")
        return f"{origin} → {destination}" if all(isinstance(v, str) and v.strip() for v in (origin, destination)) else ""
    name = row.get("name")
    return name.strip() if isinstance(name, str) else ""


async def fetch_directory(client: httpx.AsyncClient, token: str | None = None) -> dict[str, list[dict]]:
    """各端点均支持不带星系参数返回全集；任何子表不完整则放弃整次换版。"""
    limit = asyncio.Semaphore(3)

    async def fetch(resource):
        async with limit:
            rows = await uex._get(client, resource, token)
        if not isinstance(rows, list) or not rows:
            raise DataSourceError(uex.SOURCE, f"{resource} 地点目录为空")
        ids = set()
        for row in rows:
            if (not isinstance(row, dict) or not _valid_id(row.get("id"))
                    or row["id"] in ids or not _name(resource, row)):
                raise DataSourceError(uex.SOURCE, f"{resource} 地点记录不完整")
            ids.add(row["id"])
        return rows

    tables = await asyncio.gather(*(fetch(table) for table in PLACE_SOURCES), return_exceptions=True)
    for result in tables:
        if isinstance(result, BaseException):
            raise result
    return dict(zip(PLACE_SOURCES, tables))


def _positive_terminal_fields(row):
    result = {dest for source, dest in _TERMINAL_FLAGS.items() if _flag(row.get(source)) is True}
    if row.get("type") in ("commodity", "commodity_raw"):
        result.add("has_trade_terminal")
    # 原矿销售也可能标 is_refinery。只有加工终端能单独佐证实际精炼服务；同理药店不能佐证诊所。
    if row.get("type") == "refinery":
        result.add("has_refinery")
    if _flag(row.get("is_shop_fps")) is True or _flag(row.get("is_shop_vehicle")) is True:
        result.add("has_shops")
    return result


def _terminal_evidence(rows):
    evidence = defaultdict(set)
    for row in rows:
        if _flag(row.get("is_available_live")) is not True or _flag(row.get("is_player_owned")) is True:
            continue
        for column, table in _OWNERS:
            if _valid_id(row.get(column)):
                evidence[(table, row[column])].update(_positive_terminal_fields(row))
                break
    return evidence


def _source_url(resource, row):
    base = f"{uex.BASE}/{resource}"
    if resource == "terminals" and row.get("code"):
        return f"{base}?{urlencode({'code': row['code']})}"
    if resource == "jump_points":
        filters = ("id_star_system_origin", "id_star_system_destination")
    elif resource in ("space_stations", "outposts", "poi", "cities", "terminals", "moons"):
        filters = ("id_moon", "id_orbit", "id_planet", "id_star_system")
    else:
        filters = ("id_star_system",)
    for column in filters:
        if _valid_id(row.get(column)):
            return f"{base}?{column}={row[column]}"
    return base


def directory_places(snapshot: dict[str, list[dict]]) -> list[DirectoryPlace]:
    terminal_evidence = _terminal_evidence(snapshot.get("terminals", []))
    planet_names = {(p.get("id_star_system"), p["name"].casefold()) for p in snapshot.get("planets", [])}
    poi_names = {p["id"]: p["name"] for p in snapshot.get("poi", [])}
    places = []
    for resource in PLACE_SOURCES:
        for row in snapshot.get(resource, []):
            name = _name(resource, row)
            if resource == "orbits" and (row.get("id_star_system"), name.casefold()) in planet_names:
                continue
            if resource == "terminals" and _flag(row.get("is_player_owned")) is True:
                continue
            parents = [row.get(col) for col in _PATH_FIELDS if not (resource == "space_stations" and col == "city_name")]
            if resource == "terminals":
                parents.append(poi_names.get(row.get("id_poi")))
            if resource == "jump_points":
                parents = [row.get("star_system_origin_name"), row.get("orbit_origin_name")]
            path = tuple(dict.fromkeys(p for p in parents if p and p != name))
            fields = {key: _flag(row.get(key)) for key in FACILITIES}
            if resource == "terminals":
                # 一个商店不是精炼终端，不等于站内没有精炼甲板。
                positive = _positive_terminal_fields(row)
                fields = {key: True if key in positive else None for key in FACILITIES}
            verified = terminal_evidence.get((resource, row["id"]), ())
            conflicts = tuple(key for key in FACILITIES if key in verified and fields[key] is False)
            for key in verified:
                fields[key] = None if key in conflicts else True
            terminal_url = (f"{uex.BASE}/terminals?{_OWNER_FIELD[resource]}={row['id']}" if verified else "")
            nickname = "" if resource == "terminals" else (row.get("nickname") or row.get("code") or "")
            places.append(DirectoryPlace(
                resource=resource, id=row["id"], name=name, nickname=nickname, path=path, facilities=fields,
                live=_flag(row.get("is_available_live")), decommissioned=_flag(row.get("is_decommissioned")),
                source_url=_source_url(resource, row), terminal_facilities=tuple(sorted(verified)),
                conflicts=conflicts, terminal_source_url=terminal_url,
                poitype=row.get("type") or "", subtype=row.get("subtype") or "",
            ))
    return places
