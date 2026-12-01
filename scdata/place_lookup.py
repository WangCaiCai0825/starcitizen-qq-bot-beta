"""将同一地点的星图和 UEX 现场资料合并，用于 /查地点。"""

import asyncio
import json
import re
import time
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from .errors import DataSourceError
from .place_directory import FACILITIES, PLACE_SOURCES, DirectoryPlace, directory_places, fetch_directory
from .place_wiki import fetch_wiki_directory
from .places import PLACES
from .search import normalize
from .space_stations import (STATION_STATUS_ZH, station_catalog, station_extra_sources, station_family_note,
                             station_kind, station_pair_override, station_record_count, station_status,
                             station_system, station_wiki_names)


async def _snapshot(svc, source, *, force=False):
    async def fetch():
        rows = (await fetch_wiki_directory(svc.client) if source == "wiki"
                else await fetch_directory(svc.client, svc.settings.uex_token))
        return json.dumps({"time": time.time(), "rows": rows}, ensure_ascii=False, separators=(",", ":"))

    name = f"place_directory_{source}_v1.json"
    path = await svc.files.ensure_json(name, svc.settings.static_ttl, fetch, force=force)
    def read():
        with path.open(encoding="utf-8") as stream:
            data = json.load(stream)
        if not isinstance(data["time"], (int, float)) or not data["rows"]:
            raise ValueError("地点缓存不完整")
        return data
    try:
        return await asyncio.to_thread(read)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if not force:
            return await _snapshot(svc, source, force=True)
        raise DataSourceError("地点目录", "缓存无法读取") from exc


async def refresh_place_sources(svc):
    results = await asyncio.gather(*(_snapshot(svc, source, force=True) for source in ("wiki", "uex")),
                                   return_exceptions=True)
    for result in results:
        if isinstance(result, Exception):
            raise result


_TYPES = {
    "Outpost": "前哨站", "Outpost_InvalidQT": "前哨站", "Asteroid": "小行星",
    "Asteroid_ValidQT": "小行星", "PointOfInterest": "兴趣点", "Manmade": "人造设施",
    "Manmade_VisibleOnInteraction": "人造设施", "Moon": "卫星", "Anomaly": "异常现象",
    "Planet": "行星", "LandingZone": "着陆区", "SolarSystem": "星系", "Star": "恒星",
    "NavPoint": "导航点", "JumpPoint": "跳跃点",
}
_COMPATIBLE = {
    "star_systems": {"SolarSystem"}, "planets": {"Planet"}, "moons": {"Moon"},
    "cities": {"LandingZone", "Manmade"}, "space_stations": {"Manmade", "Manmade_VisibleOnInteraction"},
    "outposts": {"Outpost", "Outpost_InvalidQT"}, "poi": {"PointOfInterest", "Anomaly", "NavPoint"},
}
_SHORT = {"ARC": ("弧", "弧光"), "CRU": ("十", "十字军"), "HUR": ("赫", "赫斯顿"), "MIC": ("微", "微科")}
_STATION_CODE = re.compile(r"^(ARC|CRU|HUR|MIC)[ -]?L([1-5])\b", re.I)
_SYSTEMS = {"stanton": "斯坦顿", "pyro": "派罗", "nyx": "尼克斯"}
_MANUAL = {normalize(p.en): p for p in PLACES}


@dataclass(frozen=True)
class PlaceHit:
    key: str
    title: str
    name: str
    kind: str
    location: str
    names: frozenset[str]
    path_names: frozenset[str]
    station_codes: frozenset[str]
    wiki: dict | None
    uex: DirectoryPlace | None
    dates: dict[str, float]
    duplicate: bool

    @property
    def label(self):
        state = station_status(self)
        parts = [self.title, station_kind(self) or self.kind, self.location]
        if state and state != "open":
            parts.append(STATION_STATUS_ZH[state])
        if self.uex and self.uex.decommissioned:
            parts.append("已退役")
        elif self.uex and self.uex.live is False:
            parts.append("UEX 标为未开放")
        if self.duplicate:
            parts.append(self.key.partition(":")[2])
        return " · ".join(filter(None, parts))


@dataclass
class PlaceIndex:
    hits: list[PlaceHit]
    partial: bool


@dataclass
class PlaceDetails:
    intro: str
    services: dict[str, str]
    sources: tuple[tuple[str, str], ...]
    updated: str
    station_state: str | None = None
    station_type: str | None = None


def _system(value):
    return normalize(re.sub(r"\s+system$", "", value or "", flags=re.I))


def _wiki_name(row):
    return _system(row["name"]) if row["type"] == "SolarSystem" else normalize(row["name"])


def _same_site(w, u):
    override = station_pair_override(w, u)
    if override is not None:
        return override
    if w["type"] not in _COMPATIBLE.get(u.resource, ()):
        return False
    system = _system(w["system"])
    if u.resource == "star_systems":
        return system == _system(u.name)
    if not u.path or not system or _system(u.path[0]) != system:
        return False
    # 星图有时只给出所属恒星；双方都明确给出更具体的位置时，至少应有一级相符。
    wiki_parents = [normalize(p) for p in w["path"] if _system(p) != system]
    uex_parents = [normalize(p) for p in u.path[1:]]
    return (not wiki_parents or not uex_parents or wiki_parents[-1] in uex_parents
            or uex_parents[-1] in wiki_parents)


def build_index(wiki_rows, uex_places, localizer, dates):
    by_name = defaultdict(list)
    for w in wiki_rows:
        by_name[_wiki_name(w)].append(w)
    matches = {}
    used = defaultdict(list)
    for u in uex_places:
        names = {normalize(u.name), *(normalize(n) for n in station_wiki_names(u))}
        # 部分 UEX 空间站比游戏地名多一个 Station，需由 UEX 自己登记的简称佐证。
        if (u.resource == "space_stations" and u.nickname
                and normalize(u.name) == normalize(u.nickname + " Station")):
            names.add(normalize(u.nickname))
        candidates = [w for n in names for w in by_name.get(n, ()) if _same_site(w, u)]
        if len(candidates) == 1:
            matches[u.key] = candidates[0]
            used[candidates[0]["id"]].append(u.key)
    pairs = []
    merged = set()
    for u in uex_places:
        w = matches.get(u.key)
        if w and len(used[w["id"]]) == 1:
            merged.add(w["id"])
            pairs.append((w, u))
        else:
            pairs.append((None, u))
    pairs.extend((w, None) for w in wiki_rows if w["id"] not in merged)

    @lru_cache(maxsize=None)
    def translate(name):
        if _system(name) in _SYSTEMS:
            return _SYSTEMS[_system(name)] + ("星系" if name.lower().endswith(" system") else "")
        if point := re.fullmatch(r"(.+) Lagrange Point ([1-5])", name, flags=re.I):
            return f"{translate(point[1])} L{point[2]} 拉格朗日点"
        manual = _MANUAL.get(normalize(name))
        return (manual.zh if manual else None) or localizer.phrase_zh(name) or name

    collisions = defaultdict(int)
    hits = []
    for w, u in pairs:
        name = w["name"] if w else u.name
        kind = PLACE_SOURCES[u.resource] if u else _TYPES.get(w["type"], "星图地点")
        if w and w.get("description") and not w.get("description_zh"):
            w = dict(w, description_zh=localizer.text_zh(w["description"]) or "")
        title = (w and w.get("zh")) or translate(name)
        if kind == "星系" and title in _SYSTEMS.values():
            title += "星系"
        path = u.path if u and u.path else (w["path"] if w else ())
        display_path = []
        for i, p in enumerate(path):
            if i > 0 and _system(p) == _system(path[0]):
                continue
            display = translate(p)
            if i == 0 and _system(p) in _SYSTEMS:
                display = _SYSTEMS[_system(p)] + "星系"
            display_path.append(display)
        location = " · ".join(display_path)
        names = {name, title}
        if u:
            names.update([u.name, u.nickname])
        if kind == "星系":
            names.update([name.removesuffix(" System"), title.removesuffix("星系")])
        if manual := _MANUAL.get(normalize(name)):
            names.update((manual.zh, *manual.aliases))
        codes = set()
        if (kind == "空间站" or (w and "Station" in name and w["classification"] == "Manmade")) and (m := _STATION_CODE.match(name)):
            code, number = m[1].upper(), m[2]
            codes.update(normalize(f"{prefix}L{number}") for prefix in (code, *_SHORT[code]))
        key = u.key if u else "wiki:" + w["id"]
        names.add(key)
        path_names = set(path) | set(display_path)
        if w:
            path_names.update(w["path"])
            names.add("wiki:" + w["id"])
        collisions[(title, kind, location)] += 1
        hits.append(PlaceHit(key, title, name, kind, location, frozenset(normalize(n) for n in names if n),
                             frozenset(normalize(p) for p in path_names if p), frozenset(codes), w, u, dates,
                             False))
    return PlaceIndex([replace(h, duplicate=True) if collisions[h.title, h.kind, h.location] > 1 else h
                       for h in hits], len(dates) != 2)


def find_hits(index, query):
    term = normalize(query.strip())
    if not term:
        return []
    words = [normalize(p) for p in re.split(r"[\s/·>]+", query.strip()) if normalize(p)]
    qualified = []
    for split in range(1, len(words)):
        first, second = "".join(words[:split]), "".join(words[split:])
        qualified.extend(((first, second), (second, first)))
    matches = []
    for h in index.hits:
        if term in h.station_codes:
            rank = 0
        elif term in h.names:
            rank = 1
        elif any(name in h.names and any(area in p for p in (*h.path_names, normalize(h.kind)))
                 for name, area in qualified):
            rank = 2
        elif any(term in n for n in h.names):
            rank = 3
        elif (len(words) > 1 and any(any(t in n for n in h.names) for t in words)
              and all(any(t in n for n in (*h.names, *h.path_names, normalize(h.kind))) for t in words)):
            rank = 4
        else:
            continue
        retired = bool(h.uex and (h.uex.decommissioned or h.uex.live is False))
        matches.append((rank, retired, h.kind == "站点终端", h.title.casefold(), h.location, h.key, h))
    if not matches:
        return []
    best = min(x[0] for x in matches)
    return [x[-1] for x in sorted(matches) if x[0] == best or best >= 3]


async def _index(svc):
    async def build():
        wiki, uex, loc = await asyncio.gather(_snapshot(svc, "wiki"), _snapshot(svc, "uex"),
                                              svc.localization(), return_exceptions=True)
        dates = {k: data["time"] for k, data in (("wiki", wiki), ("uex", uex)) if isinstance(data, dict)}
        if not dates:
            raise DataSourceError("地点目录", "两个资料源均不可用，本机也还没有可用的目录")
        if isinstance(loc, Exception):
            from .localization import Localization
            loc = Localization.empty()
        return await asyncio.to_thread(build_index, wiki["rows"] if "wiki" in dates else [],
                                       directory_places(uex["rows"]) if "uex" in dates else [], loc, dates)
    return await svc.memo.get_or_set("places:directory:v1", timedelta(minutes=5), build)


async def search_places(svc, query):
    index = await _index(svc)
    system = station_directory_query(query)
    if system is not None:
        if index.partial:
            raise DataSourceError("空间站目录", "完整名录需要两份资料，请稍后再试；仍可按站名查询已有资料")
        return [h for h in station_catalog(index) if not system or station_system(h) == system]
    hits = find_hits(index, query)
    if (len(hits) > 1 and all(station_kind(h) for h in hits)
            and len({(station_system(h), normalize(h.name)) for h in hits}) == 1):
        keys = {h.key for h in hits}
        representative = [h for h in station_catalog(index) if h.key in keys]
        if len(representative) == 1:
            return representative
    if not hits and index.partial:
        raise DataSourceError("地点目录", "现有资料未匹配，另一个数据源暂不可用，请稍后再查")
    return hits


def station_directory_query(text):
    """仅将完整的目录用语识别为选站请求，保留包含「空间站」的具体站名。"""
    term = normalize(text)
    for system, prefix in (("", ""), *((s.title(), n) for s, zh in _SYSTEMS.items()
                                        for n in (s, zh, zh + "星系", s + "system"))):
        for noun in ("空间站", "太空站"):
            if term in (prefix + noun, prefix + noun + "列表", prefix + "所有" + noun,
                        prefix + "全部" + noun, noun + prefix):
                return system
    return None


_LABELS = {**FACILITIES, "has_clinic": "医疗诊所", "has_refuel": "加油",
           "rent": "载具租赁", "vehicle_services": "载具服务", "hangar": "机库",
           "landing_pad": "起降平台", "garage": "车库"}
_AMENITIES = {
    "Commodity Trading - Freight Elevator": ("has_trade_terminal", "has_freight_elevator"),
    "Commodity Trading - Loading Dock": ("has_trade_terminal", "has_loading_dock"),
    "Refinery": ("has_refinery",), "Cargo Center": ("has_cargo_center",),
    "Cargo Deck": ("has_cargo_center",), "Docking": ("has_docking_port",),
    "Clinic": ("has_clinic",), "Hospital": ("has_clinic",), "Food Court": ("has_food",),
    "Vehicle Services": ("vehicle_services",), "Rent Vehicles": ("rent",),
    "Buy and Rent Vehicles": ("has_shops", "rent"), "Garage": ("garage",),
}
_COMMON = ("has_cargo_center", "has_freight_elevator", "has_trade_terminal", "has_refinery")
_TERMINAL_ROLE = {"commodity": "商品交易", "commodity_raw": "原料交易", "item": "物品商店",
                  "fuel": "燃料服务", "refinery": "矿石精炼", "vehicle_rent": "载具租赁",
                  "vehicle_buy": "载具销售"}
_POI_TYPE = {"Comm Array": "通信阵列", "UGF": "地下设施", "Underground Facility (UGF)": "地下设施",
             "Asteroid Belt": "小行星带", "Asteroid Field": "小行星群", "Spaceport": "太空港",
             "Distribution Center": "配送中心", "Cave": "洞穴", "Racetrack": "赛道",
             "Outpost": "前哨站", "Skyscraper": "摩天大楼", "FOB": "前线作战基地"}


def service_values(hit):
    if station_family_note(hit):
        return {_LABELS[field]: "同名记录缺少逐站设施资料" for field in _COMMON}
    if station_status(hit) == "closed":
        return {_LABELS[field]: "原有业务已停运，此项服务未获确认" for field in _COMMON}
    wiki_flags = set()
    if hit.wiki:
        for item in hit.wiki["amenities"]:
            wiki_flags.update(_AMENITIES.get(item, ()))
            if item.startswith("Buy "):
                wiki_flags.add("has_shops")
            elif item.startswith("Landing Pad "):
                wiki_flags.add("landing_pad")
            elif item.startswith("Hangar "):
                wiki_flags.add("hangar")
    u = hit.uex
    result = {}
    for field in dict.fromkeys((*_COMMON, *_LABELS)):
        wiki = field in wiki_flags
        flag = u.facilities.get(field) if u else None
        terminal = bool(u and field in u.terminal_facilities)
        if not wiki and u and u.resource == "terminals" and field == "rent" and u.poitype == "vehicle_rent":
            result[_LABELS[field]] = "有（UEX 租赁终端）"
            continue
        if u and field in u.conflicts:
            value = ("有（游戏数据和站内终端均有记录，UEX 地点表标为无）" if wiki else
                     "待核实（UEX 地点表标为无，站内终端有记录）")
        elif flag is False and wiki:
            value = "待核实（游戏数据列有，UEX 地点表标为无）"
        elif wiki and (flag or terminal):
            value = "有（游戏数据与 UEX 均有记录）"
        elif wiki:
            value = "有（游戏数据）"
        elif field == "has_refinery" and u and u.resource == "space_stations" and flag and not terminal:
            value = "待核实（UEX 地点表标为有，尚未查到精炼加工终端）"
        elif flag or terminal:
            value = "有（UEX 站内终端）" if terminal else "有（UEX 地点表）"
        elif flag is False:
            value = "UEX 地点表标为无"
        elif field in _COMMON:
            value = "资料未注明"
        else:
            continue
        result[_LABELS[field]] = value
    return result


def _intro(hit):
    w, u = hit.wiki, hit.uex
    text = ""
    if w:
        text = (w.get("description_zh") or w.get("description") or "").replace("\\n", "\n").strip()
        # 保留第一次出现的玩法和定位信息；特别长的背景故事可在星图原文中继续看。
        if len(text) > 550:
            sentences = re.split(r"(?<=[。！？])|(?<=[.!?])\s+", text)
            excerpt = ""
            for sentence in sentences:
                if len(excerpt) + len(sentence) > 545:
                    break
                excerpt = (excerpt + ("" if w.get("description_zh") else " ") + sentence).strip()
            text = excerpt or text[:540].rstrip() + "…"
    if not text:
        where = f"所属位置为{hit.location}。" if hit.location else ""
        kind = station_kind(hit) or hit.kind
        if u and u.resource == "terminals" and u.poitype in _TERMINAL_ROLE:
            kind = _TERMINAL_ROLE[u.poitype] + "终端"
        elif u and u.resource == "poi" and u.subtype in _POI_TYPE and not station_kind(hit):
            kind = _POI_TYPE[u.subtype]
        text = f"「{hit.title}」是目录收录的{kind}。{where}目前没有可核实的背景介绍。"
    notices = []
    if u and u.decommissioned:
        notices.append("UEX 将此地点列为已退役。")
    elif u and u.live is False:
        notices.append("UEX 将此地点标为未在 LIVE 开放。")
    elif u and u.live is None and not w:
        notices.append("资料未确认此地点是否已在 LIVE 开放。")
    if w and w.get("hide_in_starmap") is True:
        notices.append("此记录在游戏星图中默认隐藏。")
    if hit.kind in ("星系", "行星", "卫星"):
        notices.append("设施按具体地点登记，可查下属城市或空间站。")
    return " ".join([text, *notices])


async def describe_place(svc, hit):
    sources = []
    stamps = []
    w, u = hit.wiki, hit.uex
    if w:
        sources.append(("LIVE 星图游戏数据", w["source_url"]))
        stamps.append(w["version"])
    if u:
        sources.append(("UEX 地点表", u.source_url))
        if u.terminal_source_url and u.terminal_facilities:
            sources.append(("UEX 站内终端", u.terminal_source_url))
    sources.extend(station_extra_sources(hit))
    if w and station_system(hit) == "Nyx" and w["name"].startswith("People's Service Station "):
        sources.append(("人民服务站设施对照", "https://starcitizen.tools/People%27s_service_stations"))
    now = time.time()
    zone = timezone(timedelta(hours=8))
    for source, name in (("wiki", "星图"), ("uex", "UEX")):
        if source == "wiki" and not w or source == "uex" and not u:
            continue
        stamp = hit.dates[source]
        date = datetime.fromtimestamp(stamp, zone).strftime("%Y-%m-%d")
        outdated = now - stamp > svc.settings.static_ttl.total_seconds()
        stamps.append(f"{name}{'旧缓存' if outdated else '采集'} {date}")
    intro = _intro(hit)
    if note := station_family_note(hit):
        count = station_record_count(await _index(svc), hit)
        count_text = f"星图中有 {count} 条同名记录。" if count > 1 else ""
        intro = f"{count_text}{note}" + (f"\n星图记录：{intro}" if w and w.get("description") else "")
    elif hit.duplicate and station_kind(hit):
        count = station_record_count(await _index(svc), hit)
        if count > 1:
            intro += f" 同一站名在本星系有 {count} 条资料记录，目录按站名合并。"
    return PlaceDetails(intro, service_values(hit), tuple(sources), " · ".join(stamps),
                        station_status(hit), station_kind(hit))
