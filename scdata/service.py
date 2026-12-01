import asyncio
import base64
import hashlib
import json
import re
import logging
import mimetypes
import sqlite3
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlparse

import yaml

from .aliases import Aliases
from .cache import FileCache, TTLCache
from .card_cache import CardCache, query_card_layout
from .config import Settings
from .database import GameDatabase, build_database, mission_uuid
from .errors import DataSourceError
from .http import create_client
from .localization import Localization
from .org_snapshot import read_snapshot, update_snapshot
from .place_lookup import refresh_place_sources
from . import places
from .search import Match, NameIndex, normalize
from .sources import rsi_status, rsi_store, rsi_web, sctools, uex, wiki

logger = logging.getLogger("scdata")

T = TypeVar("T")


def _mirrors(repo: str, branch: str, path: str) -> list[str]:
    # jsDelivr 在国内通常比 raw.githubusercontent.com 好连，放前面
    return [
        f"https://fastly.jsdelivr.net/gh/{repo}@{branch}/{path}",
        f"https://cdn.jsdelivr.net/gh/{repo}@{branch}/{path}",
        f"https://raw.githubusercontent.com/{repo}/{branch}/{path}",
    ]


ZH_INI_URLS = _mirrors("StarCitizenToolBox/LocalizationData", "main", "chinese_(simplified)/global.ini")
EN_LABELS_URLS = _mirrors("StarCitizenWiki/scunpacked-data", "master", "labels.json")


CONCEPTS_FILE = "shipmatrix_concepts.json"
WIKELO_FILE = "wikelo_contracts.json"
CONCEPT_PREFIX = "concept-"
NPC_PREFIX = "npc-"


# 游戏类名和官网船名对不上的概念船
_CONCEPT_CLASS = {
    "Genesis": "CRUS_Starliner",
    "Zeus Mk II MR": "RSI_Zeus_MR",
    "Nautilus Solstice Edition": "AEGS_Nautilus_Solstice",
}
# 汉化文件里还没有译名的概念船，用玩家社区的常见叫法
CONCEPT_ZH = {
    "Orion": "RSI 猎户座",
    "Ranger RC": "盾博尔 游骑兵 RC",
    "Ranger CV": "盾博尔 游骑兵 CV",
    "Geotack Planetary Beacon": "Geotack 行星信标",
    "Geotack-X Planetary Beacon": "Geotack-X 行星信标",
    "Nautilus Solstice Edition": "圣盾 鹦鹉螺 冬至版",
}


def concept_class_name(v: dict[str, Any]) -> str:
    """概念船没有游戏类名，按惯例拼一个（DRAK + Kraken Privateer → DRAK_Kraken_Privateer），用来查中文名和介绍。"""
    if (name := v.get("name")) in _CONCEPT_CLASS:
        return _CONCEPT_CLASS[name]
    code = (v.get("manufacturer") or {}).get("code") or ""
    name = (v.get("name") or "").replace(" ", "_")
    return f"{code}_{name}" if code else name


SHORTCUT_PENALTY = 1.0


def _zh_shortcuts(zh_short: str | None) -> list[str]:
    """「战神 星际战斗机 地狱火」这种中间夹着类型词的长名字，再收录「战神地狱火」「战神 地狱火」：
    群友一般只说型号加变体，不会把「星际战斗机」念出来。"""
    if not zh_short:
        return []
    words = zh_short.split()
    found = [f"{words[0]} {words[-1]}", f"{words[0]}{words[-1]}"] if len(words) >= 3 else []
    # 维克洛特别版的船名中间带着「鬼祟 / 战争 / 工作」，群友一般只说「流星维克洛特别版」「流星维克洛」
    if "维克洛" in zh_short:
        base = zh_short.split("维克洛", 1)[0].strip()
        found += [f"{base}维克洛特别版", f"{base} 维克洛特别版", f"{base}维克洛"]
    if " " in zh_short:
        found.append(zh_short.replace(" ", ""))
    return found


def _game_name(v: dict[str, Any]) -> str:
    return v.get("game_name") or v.get("name") or v["class_name"]


def _variant(class_name: str, siblings: list[str]) -> tuple[str | None, bool]:
    """同名舰船里，类名是其他类名前缀的那艘算基础款；其余返回类名多出来的部分作为区分后缀。

    例：DRAK_Cutlass_Black 与 DRAK_Cutlass_Black_BIS2950 → 后者后缀为 "BIS2950"。
    """
    if len(siblings) == 1:
        return None, True
    base = min(siblings, key=len)
    if all(s.lower().startswith(base.lower()) for s in siblings):
        if class_name == base:
            return None, True
        return class_name[len(base):].strip("_").replace("_", " "), False
    # 没有基础款（如 PYAM 行政版的军用 / 潜行涂装），都显示各自不同的部分
    prefix_len = len(_common_prefix(siblings))
    return class_name[prefix_len:].strip("_").replace("_", " ") or class_name, True


def _common_prefix(names: list[str]) -> str:
    first, last = min(names), max(names)
    i = 0
    while i < min(len(first), len(last)) and first[i] == last[i]:
        i += 1
    return first[:i]


@dataclass(frozen=True)
class VehicleRef:
    slug: str
    name: str
    game_name: str
    class_name: str
    zh: str | None
    # 与其他舰船同名时的区分后缀，例如 BIS2950、Exec Military
    variant: str | None = None
    # 还没进游戏的概念船：只有官网舰船矩阵的规格，没有游戏数据
    concept: bool = False
    # NPC 舰船（data/npc_ships.yaml）：玩家买不到，按概念船的方式出卡片
    npc: bool = False

    @property
    def label(self) -> str:
        en = f"{self.game_name} · {self.variant}" if self.variant else self.game_name
        label = f"{self.zh}（{en}）" if self.zh else en
        if self.variant and (tag := variant_zh(self.variant)):
            # 同名的军用 / 隐身版在候选列表里一眼分得清
            label = f"{label}【{tag}】"
        if self.npc:
            return f"{label} [NPC]"
        return f"{label} [概念]" if self.concept else label


_VARIANT_WORDS = {"military": "军用", "stealth": "隐身", "industrial": "工业", "civilian": "民用", "competition": "竞赛",
                  "plat": "白金", "bis2950": "年度最佳 2950", "bis2951": "年度最佳 2951", "gs": "GS"}


def variant_zh(variant: str) -> str | None:
    """「Military」「StealthIndustrial」「GS Military」→「军用」「隐身工业」「GS 军用」；认不出的返回 None。"""
    words = []
    for chunk in variant.split():
        if chunk.lower() in _VARIANT_WORDS:
            words.append(_VARIANT_WORDS[chunk.lower()])
            continue
        # 驼峰拼在一起的（StealthIndustrial）拆开
        words += [_VARIANT_WORDS.get(w.lower()) for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]+|\d+", chunk) or [chunk]]
    return " ".join(words) if words and all(words) else None


@dataclass(frozen=True)
class ItemRef:
    en: str
    zh: str | None
    # 同名物品有好几个尺寸时（比如亡魂加特林 S3/S4/S6），指定要哪个尺寸；None = 自动挑
    size: int | None = None

    @property
    def label(self) -> str:
        name = f"{self.zh}（{self.en}）" if self.zh else self.en
        return f"{name} S{self.size}" if self.size is not None else name


_SIZE_TOKEN = re.compile(r"(?:^|\s)[Ss](\d{1,2})(?=\s|$)|(?<=\S)\s*[Ss](\d{1,2})$")


def split_size(query: str) -> tuple[int | None, str]:
    """「亡魂加特林 S4」「S6 亡魂加特林」「亡魂加特林S4」→ (4, "亡魂加特林")；没写尺寸返回 (None, 原文)。"""
    m = _SIZE_TOKEN.search(query)
    if not m:
        return None, query
    rest = (query[: m.start()] + " " + query[m.end():]).strip()
    return (int(m.group(1) or m.group(2)), rest) if rest else (None, query)


def with_size(matches: list[Match[ItemRef]], size: int | None) -> list[Match[ItemRef]]:
    if size is None:
        return matches
    return [Match(ItemRef(m.item.en, m.item.zh, size), m.score) for m in matches]


def is_bespoke(item: dict[str, Any]) -> bool:
    """舰船专属的武器 / 组件（类名带 Bespoke），一般不单独出售。"""
    return "bespoke" in str(item.get("class_name") or "").casefold()


def pick_same_name(items: list[dict[str, Any]], size: int | None = None) -> dict[str, Any] | None:
    """同名物品里挑一个：指定了尺寸就按尺寸；否则优先普通款（不是舰船专属）、有售卖地点、基础款。

    上游数据会把同名物品的售卖地点挂错：比如亡魂加特林的商店价格挂在 S3 舰船专属款上，
    真正在卖的 S4 反而没有。专属款带着售卖地点、而同名的普通款都没有时，把这些地点挪给普通款。
    结果里附上 _same_name_sizes（同名的其他尺寸），卡片上会提一句。"""
    if not items:
        return None
    items = [dict(i) for i in items]
    plain = [i for i in items if not is_bespoke(i)]
    shops = lambda i: len((i.get("uex_prices") or {}).get("purchase") or [])  # noqa: E731
    if plain and not any(shops(i) for i in plain):
        stray = next((i for i in items if is_bespoke(i) and shops(i)), None)
        if stray is not None:
            target = min(plain, key=lambda i: abs((i.get("size") or 0) - (stray.get("size") or 0)))
            target["uex_prices"], stray["uex_prices"] = stray.get("uex_prices"), {}
    pool = [i for i in items if i.get("size") == size] if size is not None else items
    if not pool:
        return None
    chosen = max(pool, key=lambda i: (not is_bespoke(i), shops(i), bool(i.get("is_base_variant"))))
    sizes = sorted({(i.get("size"), is_bespoke(i)) for i in items if i is not chosen and i.get("size") is not None},
                   key=lambda t: (t[0] or 0))
    if len({i.get("size") for i in items}) > 1:
        chosen["_same_name_sizes"] = [{"size": sz, "bespoke": b} for sz, b in sizes]
    return chosen


@dataclass(frozen=True)
class CommodityRef:
    id: int
    name: str
    code: str
    kind: str | None
    zh: str | None
    price_buy: float | None
    price_sell: float | None

    @property
    def label(self) -> str:
        return f"{self.zh}（{self.name}）" if self.zh else self.name


_KIND_NAMES = {"vehicle": "舰船", "item": "物品", "commodity": "商品"}


@dataclass(frozen=True)
class AnyRef:
    """跨类别搜索的结果：kind 为 vehicle / item / commodity。"""

    kind: str
    ref: VehicleRef | ItemRef | CommodityRef

    @property
    def label(self) -> str:
        return f"{self.ref.label}［{_KIND_NAMES[self.kind]}］"


class SCService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = create_client(settings)
        self.files = FileCache(settings.cache_dir)
        self.card_cache = CardCache(settings.cache_dir / "cards", layout=query_card_layout(settings.card_theme))
        self.memo = TTLCache()
        self.aliases = Aliases.load(settings.alias_file)
        self._loc: Localization | None = None
        self._loc_lock = asyncio.Lock()
        self._indexes: dict[str, NameIndex[Any]] = {}
        self._index_locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._db: GameDatabase | None = None
        self._db_lock = asyncio.Lock()

    async def close(self) -> None:
        await self.client.aclose()
        if self._db is not None:
            self._db.close()
            self._db = None

    # ---------- 本地游戏数据库 ----------

    def database(self) -> GameDatabase | None:
        """已建好的本地库；还没建过时返回 None，查询会退回 Wiki 接口。"""
        if self._db is None and self.settings.database_path.exists():
            try:
                self._db = GameDatabase(self.settings.database_path)
            except sqlite3.Error as e:
                logger.warning("本地游戏数据库打不开：%s", e)
        return self._db

    async def ensure_database(self) -> bool:
        """本地库不存在，或是还没有蓝图数据的旧版本时重建。返回是否重建了。"""
        db = self.database()
        if db is not None and "blueprints" in db.counts():
            return False
        if db is not None:
            logger.info("本地游戏数据库是旧版本（没有蓝图数据），正在重建")
        return await self.rebuild_database()

    async def rebuild_database(self) -> bool:
        """重新下载全部飞船和物品数据。下载期间旧库照常使用，完成后再替换。"""
        async with self._db_lock:
            try:
                fresh = await build_database(self.client, self.settings.database_path)
            except DataSourceError as e:
                logger.warning("本地游戏数据库更新失败，继续使用旧数据：%s", e)
                return False
            if self._db is not None:
                self._db.close()
                self._db = None
            fresh.replace(self.settings.database_path)
            self.memo.clear()
            return True

    async def warm_up(self) -> None:
        """启动时预先加载索引，避免第一个查询的群友等太久。失败只记日志，查询时会重试。"""
        await asyncio.to_thread(self.files.prune_abandoned_downloads)
        for name, loader in (
            ("本地化", self.localization),
            ("舰船索引", self.vehicle_index),
            ("物品索引", self.item_index),
            ("商品索引", self.commodity_index),
        ):
            try:
                await loader()
            except DataSourceError as e:
                logger.warning("预加载%s失败：%s", name, e)

    async def refresh_static(self) -> None:
        """强制重新下载本地化、舰船列表、商品列表并重建索引（每天定时执行）。"""
        tasks = [
            refresh_place_sources(self),
            self.files.ensure_download(self.client, "global_zh.ini", ZH_INI_URLS, self.settings.static_ttl, force=True),
            self.files.ensure_download(self.client, "labels_en.json", EN_LABELS_URLS, self.settings.static_ttl, force=True),
            self.files.ensure_json("wiki_vehicles.json", self.settings.static_ttl, self._vehicles_json, force=True),
            self.files.ensure_json(CONCEPTS_FILE, self.settings.static_ttl, self._concepts_json, force=True),
            self.files.ensure_json(WIKELO_FILE, self.settings.static_ttl, self._wikelo_json, force=True),
            self.files.ensure_json("uex_commodities.json", self.settings.static_ttl, self._commodities_json, force=True),
        ]
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(result, Exception):
                logger.warning("刷新数据失败：%s", result)
        self._loc = None
        self._indexes.clear()
        self.aliases = Aliases.load(self.settings.alias_file)
        await self.warm_up()

    # ---------- 索引 ----------

    async def localization(self) -> Localization:
        if self._loc is not None:
            return self._loc
        async with self._loc_lock:
            if self._loc is None:
                try:
                    zh = await self.files.ensure_download(
                        self.client, "global_zh.ini", ZH_INI_URLS, self.settings.static_ttl
                    )
                    en = await self.files.ensure_download(
                        self.client, "labels_en.json", EN_LABELS_URLS, self.settings.static_ttl
                    )
                    self._loc = await asyncio.to_thread(Localization.from_files, zh, en)
                    places.set_localization(self._loc)
                except DataSourceError as e:
                    # 没有中文名也能按英文查询，不让整个功能挂掉
                    logger.warning("本地化文件不可用，只支持英文搜索：%s", e)
                    return Localization.empty()
        return self._loc

    async def _index(self, name: str, build: Callable[[Localization], Awaitable[NameIndex[T]]]) -> NameIndex[T]:
        if name in self._indexes:
            return self._indexes[name]
        async with self._index_locks[name]:
            if name in self._indexes:
                return self._indexes[name]
            loc = await self.localization()
            index = await build(loc)
            # 本地化没加载成功时先用纯英文索引顶着，不缓存，下次查询再重试
            if loc is self._loc:
                self._indexes[name] = index
            return index

    async def _vehicles_json(self) -> str:
        return json.dumps(await wiki.list_vehicles(self.client), ensure_ascii=False)

    async def vehicle_index(self) -> NameIndex[VehicleRef]:
        return await self._index("vehicles", self._build_vehicle_index)

    async def _build_vehicle_index(self, loc: Localization) -> NameIndex[VehicleRef]:
        path = await self.files.ensure_json("wiki_vehicles.json", self.settings.static_ttl, self._vehicles_json)
        raw = [v for v in json.loads(path.read_text(encoding="utf-8")) if v.get("slug") and v.get("class_name")]
        groups: defaultdict[str, list[str]] = defaultdict(list)
        for v in raw:
            groups[_game_name(v)].append(v["class_name"])

        # 每艘船自己的名字；上游有时把别的船的名字填进舰船矩阵名（F8A 的矩阵名写成「F8C Lightning」），这种不收录
        own_names = {str(n).casefold() for v in raw for n in (v.get("name"), _game_name(v)) if n}

        index: NameIndex[VehicleRef] = NameIndex()
        for v in raw:
            game_name = _game_name(v)
            variant, is_base = _variant(v["class_name"], groups[game_name])
            zh = loc.vehicle_zh(v["class_name"], game_name)
            ref = VehicleRef(v["slug"], v.get("name") or game_name, game_name, v["class_name"], zh, variant)
            # 中文名一般是「厂商 船名」，单独收录去掉厂商的部分，方便直接搜「黑弯刀」
            zh_short = zh.split(" ", 1)[1] if zh and " " in zh else None
            matrix_name = v.get("shipmatrix_name")
            if matrix_name and matrix_name.casefold() in own_names - {str(ref.name).casefold(), game_name.casefold()}:
                matrix_name = None
            penalty = 0.0 if is_base else 0.5
            index.add(ref, [ref.name, game_name, matrix_name, ref.class_name, zh, zh_short], penalty=penalty)
            # 简称（「战神地狱火」「流星维克洛」）比正式名字弱一点：和别的船的正式名字撞上时，正式名字优先
            if shortcuts := _zh_shortcuts(zh_short):
                index.add(ref, shortcuts, penalty=penalty + SHORTCUT_PENALTY)

        # 概念船：游戏数据里还没有，用舰船矩阵的名字补进索引
        in_game = {n.casefold() for v in raw for n in (v.get("name"), v.get("shipmatrix_name"), _game_name(v)) if n}
        for v in await self._concept_ships():
            name = v.get("name") or ""
            if not name or name.casefold() in in_game:
                continue
            class_name = concept_class_name(v)
            zh = loc.vehicle_zh(class_name, name) or CONCEPT_ZH.get(name)
            ref = VehicleRef(f"{CONCEPT_PREFIX}{v['slug']}", name, name, class_name, zh, concept=True)
            zh_short = zh.split(" ", 1)[1] if zh and " " in zh else None
            index.add(ref, [name, zh, zh_short])

        for v in self.npc_ships():
            ref = VehicleRef(f"{NPC_PREFIX}{v['slug']}", v.get("wiki") or v["name"], v["name"], v["slug"], v.get("zh"),
                             concept=True, npc=True)
            index.add(ref, [v["name"], v.get("zh"), *(v.get("aliases") or [])])
        return index

    async def manufacturers(self) -> list[dict[str, Any]]:
        """按厂商分好的舰船：代码、中英文厂商名、游戏里的介绍，以及旗下每艘船（中文名、尺寸）。"""
        loc = await self.localization()
        path = await self.files.ensure_json("wiki_vehicles.json", self.settings.static_ttl, self._vehicles_json)
        makers: dict[str, dict[str, Any]] = {}
        for v in json.loads(path.read_text(encoding="utf-8")):
            code, cls = str(v.get("manufacturer") or ""), str(v.get("class_name") or "")
            if not code or code == "UNKN" or not v.get("slug") or "display" in cls.lower():
                continue
            maker = makers.setdefault(code, {
                "code": code, "zh": loc.manufacturer_zh(code), "en": loc.manufacturer_en(code),
                "desc": loc.manufacturer_desc(code), "ships": {},
            })
            game_name = _game_name(v)
            zh = loc.vehicle_zh(cls, game_name)
            key = (zh or game_name).casefold()
            stats = v.get("stats") or {}
            # 同一艘船的不同变体（BIS 涂装版、展示版……）只留一个
            maker["ships"].setdefault(key, {
                "name": v.get("name") or game_name, "zh": zh, "slug": v["slug"],
                "size": stats.get("size_class"), "ground": stats.get("is_spaceship") is False,
            })
        # 还没进游戏的概念船（官网舰船矩阵）：单独列出来
        in_game = {x["name"].casefold() for m in makers.values() for x in m["ships"].values()}
        for v in await self._concept_ships():
            name = str(v.get("name") or "")
            code = str((v.get("manufacturer") or {}).get("code") or "")
            if not name or not code or name.casefold() in in_game:
                continue
            maker = makers.setdefault(code, {
                "code": code, "zh": loc.manufacturer_zh(code), "en": loc.manufacturer_en(code) or (v.get("manufacturer") or {}).get("name"),
                "desc": loc.manufacturer_desc(code), "ships": {},
            })
            zh = loc.vehicle_zh(concept_class_name(v), name) or CONCEPT_ZH.get(name)
            maker.setdefault("concepts", []).append({
                "name": name, "zh": zh, "msrp": v.get("msrp"),
                "size": ((v.get("size") or {}).get("en_EN") if isinstance(v.get("size"), dict) else v.get("size")),
            })
        result = []
        for maker in makers.values():
            maker["ships"] = sorted(maker["ships"].values(), key=lambda x: ((x["size"] or 0), x["zh"] or x["name"]))
            maker["concepts"] = sorted(maker.get("concepts") or [], key=lambda x: (x["msrp"] or 0, x["name"]))
            result.append(maker)
        return sorted(result, key=lambda m: -(len(m["ships"]) + len(m["concepts"])))

    def find_manufacturer(self, makers: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
        """「铁砧」「Anvil」「ANVL」「德雷克」都能找到对应的厂商。"""
        q = query.strip().casefold()
        if not q:
            return None
        for m in makers:
            names = [m["code"], m.get("zh") or "", m.get("en") or ""]
            if q in (n.casefold() for n in names if n):
                return m
        hits = [m for m in makers if any(q in (n or "").casefold() for n in (m.get("zh"), m.get("en")))]
        return hits[0] if hits else None

    def npc_ships(self) -> list[dict[str, Any]]:
        path = self.settings.npc_ship_file
        if not path.exists():
            return []
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            logger.warning("NPC 舰船文件读取失败：%s", e)
            return []
        return [v for v in data.get("ships") or [] if v.get("slug") and v.get("name")]

    async def _wikelo_json(self) -> str:
        return json.dumps(await wiki.list_wikelo_contracts(self.client), ensure_ascii=False)

    async def wikelo_contracts(self) -> list[dict[str, Any]]:
        """维克洛的全部交换合约（每天随静态数据刷新）。"""
        path = await self.files.ensure_json(WIKELO_FILE, self.settings.static_ttl, self._wikelo_json)
        return json.loads(path.read_text(encoding="utf-8"))

    async def _concepts_json(self) -> str:
        return json.dumps(await wiki.list_concept_ships(self.client), ensure_ascii=False)

    async def _concept_ships(self) -> list[dict[str, Any]]:
        """概念船列表；下载失败时返回空列表，不影响游戏内舰船的查询。"""
        try:
            path = await self.files.ensure_json(CONCEPTS_FILE, self.settings.static_ttl, self._concepts_json)
        except DataSourceError as e:
            logger.warning("概念船列表下载失败：%s", e)
            return []
        return json.loads(path.read_text(encoding="utf-8"))

    async def matrix_entry(self, name: str, slug: str | None = None) -> dict[str, Any] | None:
        """官网舰船矩阵里的这艘船（设计武器、组件、商店配图）；矩阵一天拉一次，找不到返回 None。"""
        try:
            ships = await self.memo.get_or_set("rsi:matrix", self.settings.static_ttl, lambda: rsi_store.ship_matrix(self.client))
        except DataSourceError as e:
            logger.warning("官网舰船矩阵获取失败：%s", e)
            return None
        key = name.strip().casefold()
        hit = next((x for x in ships if str(x.get("name") or "").strip().casefold() == key), None)
        if hit is None and slug:
            hit = next((x for x in ships if str(x.get("url") or "").rstrip("/").casefold().endswith("/" + slug.casefold())), None)
        return hit

    async def concept_image(self, ref: VehicleRef) -> str | None:
        """概念船的配图地址（Star Citizen Tools 维基页面主图）；找不到时返回 None。"""

        async def fetch() -> str | None:
            try:
                return await sctools.page_image(self.client, ref.name)
            except DataSourceError as e:
                logger.warning("概念船配图查询失败 %s：%s", ref.name, e)
                return None

        return await self.memo.get_or_set(f"sctools:image:{ref.slug}", self.settings.static_ttl, fetch)

    async def item_index(self) -> NameIndex[ItemRef]:
        return await self._index("items", self._build_item_index)

    async def _build_item_index(self, loc: Localization) -> NameIndex[ItemRef]:
        index: NameIndex[ItemRef] = NameIndex()
        for pair in loc.item_names():
            index.add(ItemRef(pair.en, pair.zh), [pair.en, pair.zh])
        return index

    async def _commodities_json(self) -> str:
        return json.dumps(await uex.list_commodities(self.client, self.settings.uex_token), ensure_ascii=False)

    async def commodity_index(self) -> NameIndex[CommodityRef]:
        return await self._index("commodities", self._build_commodity_index)

    async def _build_commodity_index(self, loc: Localization) -> NameIndex[CommodityRef]:
        path = await self.files.ensure_json("uex_commodities.json", self.settings.static_ttl, self._commodities_json)
        index: NameIndex[CommodityRef] = NameIndex()
        for c in json.loads(path.read_text(encoding="utf-8")):
            if not c.get("is_visible", 1):
                continue
            ref = CommodityRef(
                id=c["id"],
                name=c["name"],
                code=c.get("code") or "",
                kind=c.get("kind"),
                zh=loc.commodity_zh(c["name"]),
                price_buy=c.get("price_buy") or None,
                price_sell=c.get("price_sell") or None,
            )
            index.add(ref, [ref.name, ref.code, ref.zh])
        return index

    # ---------- 查询 ----------

    async def server_status(self) -> rsi_status.ServerStatus:
        return await self.memo.get_or_set(
            "rsi:status", self.settings.status_ttl, lambda: rsi_status.fetch_status(self.client)
        )

    async def funding(self) -> dict[str, Any] | None:
        return await self.memo.get_or_set("wiki:stats", self.settings.price_ttl, lambda: wiki.get_stats(self.client))

    async def game_versions(self) -> list[dict[str, Any]]:
        return await self.memo.get_or_set(
            "wiki:versions", self.settings.price_ttl, lambda: wiki.get_game_versions(self.client)
        )

    # 官网升级商店、补丁说明、Comm-Link、商品价格和贸易路线：每次查询都现拿，不用缓存，查到的就是此刻的

    async def upgrade_ships(self) -> list[rsi_store.UpgradeShip]:
        """官网升级（CCU）商店：每艘船现在能不能升级过去、普通价和 WB 价。"""
        return await rsi_store.upgrade_ships(self.client)

    async def store_ships(self) -> list[rsi_store.StoreShip]:
        """官网商店现在在卖的整船（普通版和战争债券 WB 版）。"""
        return await rsi_store.standalone_ships(self.client)

    async def commlinks(self, page: int = 1) -> list[rsi_store.CommLink]:
        return await rsi_store.commlinks(self.client, page=page)

    async def festival_posts(self, keys: list[str]) -> dict[str, list[rsi_store.CommLink]]:
        """按节日名搜官网 Comm-Link（节日倒计时用来读当年的官方日期）；一小时内同一个名字只搜一次，搜不到就跳过。"""

        async def one(key: str) -> list[rsi_store.CommLink]:
            try:
                return await self.memo.get_or_set(
                    f"rsi:festival:{key}", timedelta(hours=1), lambda: rsi_store.commlinks(self.client, text=key))
            except DataSourceError as e:
                logger.info("搜官网公告「%s」失败：%s", key, e)
                return []

        found = await asyncio.gather(*(one(k) for k in keys))
        return dict(zip(keys, found))

    async def patch_notes(self, page: int = 1) -> list[rsi_store.PatchNote]:
        return await rsi_store.patch_notes(self.client, page=page)

    async def patch_note_text(self, note: rsi_store.PatchNote) -> str:
        """补丁说明英文全文（翻译总结用）。"""
        return await rsi_store.patch_note_text(self.client, note)

    async def ship_zh(self, name: str) -> str | None:
        """升级商店里的英文船名对应的中文名（对不上就返回 None）。"""
        matches = await self.find_vehicles(name)
        if matches and matches[0].score >= 90:
            return matches[0].item.zh
        return None

    async def find_vehicles(self, query: str) -> list[Match[VehicleRef]]:
        query = Aliases.resolve(self.aliases.ships, query)
        index = await self.vehicle_index()
        models = self.aliases.ship_families.get(normalize(query))
        if models:
            # 家族别名只列出已核实的具体型号，缺失的型号不能由模糊结果代替。
            return [match for model in models for match in index.search(model) if match.score == 100]
        return index.search(query)

    async def image_data_uri(self, url: str | None) -> str | None:
        """下载并缓存图片，返回可直接嵌进卡片的 data URI；失败返回 None（卡片不显示该图）。"""
        if not url:
            return None
        suffix = Path(urlparse(url).path).suffix.lower() or ".jpg"
        name = f"images/{hashlib.sha256(url.encode()).hexdigest()[:24]}{suffix}"
        try:
            path = await self.files.ensure_download(self.client, name, [url], timedelta(days=30), image=True)
        except DataSourceError as e:
            logger.warning("图片下载失败 %s：%s", url, e)
            return None
        mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
        return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"

    async def wiki_file_image(self, file: str | None, width: int = 240) -> str | None:
        """Star Citizen Wiki（starcitizen.tools）上某个图片文件的缩略图，返回 data URI；找不到返回 None。"""
        if not file:
            return None

        async def thumb_url() -> str | None:
            resp = await self.client.get(
                "https://starcitizen.tools/api.php",
                params={"action": "query", "titles": f"File:{file}", "prop": "imageinfo", "iiprop": "url",
                        "iiurlwidth": width, "format": "json"},
            )
            pages = (resp.json().get("query") or {}).get("pages") or {}
            info = next(iter(pages.values()), {}).get("imageinfo") or [{}]
            return info[0].get("thumburl") or info[0].get("url")

        try:
            url = await self.memo.get_or_set(f"wikifile:{file}:{width}", self.settings.static_ttl, thumb_url)
        except Exception as e:  # 查不到图就不显示，不影响卡片
            logger.warning("Wiki 图片查询失败 %s：%s", file, e)
            return None
        return await self.image_data_uri(url)

    async def size_class_stats(self) -> dict[int, dict[str, list[tuple[str, float]]]]:
        """按尺寸等级收集飞船各项性能的 (slug, 数值)，用来给舰船卡排名（只算有数值的船，地面载具不计）。"""
        path = await self.files.ensure_json("wiki_vehicles.json", self.settings.static_ttl, self._vehicles_json)
        if '"stats"' not in path.read_text(encoding="utf-8"):
            # 旧版本缓存没有性能字段，强制重新拉一次
            path = await self.files.ensure_json(
                "wiki_vehicles.json", self.settings.static_ttl, self._vehicles_json, force=True
            )
        stats_by_size: defaultdict[int, defaultdict[str, list[tuple[str, float]]]] = defaultdict(lambda: defaultdict(list))
        for v in json.loads(path.read_text(encoding="utf-8")):
            stats = v.get("stats") or {}
            size = stats.get("size_class")
            if not size or not stats.get("is_spaceship"):
                continue
            for key in ("scm", "max", "cargo", "health", "shield", "quantum"):
                if stats.get(key):
                    stats_by_size[size][key].append((str(v.get("slug") or ""), float(stats[key])))
        return {size: dict(fields) for size, fields in stats_by_size.items()}

    async def vehicle_by_id(self, key: str) -> VehicleRef | None:
        """按 slug 或类名精确查找，用于从候选列表里点名某个同名变体。"""
        key = key.strip().casefold()
        for ref in (await self.vehicle_index()).items():
            if key in (ref.slug.casefold(), ref.class_name.casefold()):
                return ref
        return None

    async def vehicle_detail(self, ref: VehicleRef) -> dict[str, Any] | None:
        if ref.npc:
            slug = ref.slug.removeprefix(NPC_PREFIX)
            found = next((v for v in self.npc_ships() if v["slug"] == slug), None)
            return {**found, "npc": True} if found else None
        if ref.concept:
            slug = ref.slug.removeprefix(CONCEPT_PREFIX)
            return next((v for v in await self._concept_ships() if v.get("slug") == slug), None)
        if (db := self.database()) is not None and (data := db.vehicle(ref.slug)) is not None:
            return data
        return await self.memo.get_or_set(
            f"wiki:vehicle:{ref.slug}", self.settings.price_ttl, lambda: wiki.get_vehicle(self.client, ref.slug)
        )

    async def find_items(self, query: str) -> list[Match[ItemRef]]:
        size, stripped = split_size(query)
        matches = await self._find_items(stripped)
        if size is not None and not matches:
            # 名字里本来就带「S4」这类字样的物品：按原文再找一次
            return await self._find_items(query)
        return with_size(matches, size)

    async def _find_items(self, query: str) -> list[Match[ItemRef]]:
        query = Aliases.resolve(self.aliases.items, query)
        matches = (await self.item_index()).search(query)
        if matches or not query.isascii():
            return matches
        # 本地化里没有的英文名：先在本地库里找，没有本地库时让 Wiki 搜
        if (db := self.database()) is not None:
            names = db.search_item_names(query, limit=8)
        else:
            names = [i.get("name") for i in await wiki.search_items(self.client, query)]
        seen: dict[str, ItemRef] = {}
        for name in names:
            if name and name.casefold() not in seen:
                seen[name.casefold()] = ItemRef(name, None)
        return [Match(ref, 80.0) for ref in list(seen.values())[:8]]

    def blueprint_info(self, item: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, dict[str, Any]]]:
        """物品的制造蓝图和解锁任务详情（只读本地库；库里没有蓝图数据时返回 None）。"""
        db = self.database()
        blueprint = db.blueprint_for(item) if db is not None else None
        if blueprint is None:
            return None, {}
        missions = {}
        for entry in blueprint.get("unlocking_missions") or []:
            if (uuid := mission_uuid(entry)) and uuid not in missions and (m := db.mission(uuid)):
                missions[uuid] = m
        return blueprint, missions

    async def item_detail(self, ref: ItemRef) -> dict[str, Any] | None:
        async def load() -> dict[str, Any] | None:
            db = self.database()
            results = db.items_by_name(ref.en) if db is not None else []
            if not results:
                results = await wiki.search_items(self.client, ref.en)
            exact = [i for i in results if (i.get("name") or "").casefold() == ref.en.casefold()]
            return pick_same_name(exact, ref.size)

        key = f"wiki:item:{ref.en.casefold()}" + (f":s{ref.size}" if ref.size is not None else "")
        return await self.memo.get_or_set(key, self.settings.price_ttl, load)

    async def find_items_of_type(self, query: str, item_type: str) -> list[Match[ItemRef]]:
        """只在某一类物品里按名称查找（例如 /舰炮 纷争 只搜机炮）。"""

        async def build(loc: Localization) -> NameIndex[ItemRef]:
            index: NameIndex[ItemRef] = NameIndex()
            seen: set[str] = set()
            for item in await self.items_of_type(item_type):
                name = item.get("name")
                if not name or name.casefold() in seen or (item.get("size") is None):
                    continue
                seen.add(name.casefold())
                ref = ItemRef(name, loc.zh_for_en(name))
                index.add(ref, [name, ref.zh])
            return index

        size, query = split_size(query)
        query = Aliases.resolve(self.aliases.items, query)
        return with_size((await self._index(f"items:{item_type}", build)).search(query), size)

    async def items_of_type(self, item_type: str) -> list[dict[str, Any]]:
        if (db := self.database()) is not None and (items := db.items_by_type(item_type)):
            return items
        return await self.memo.get_or_set(
            f"wiki:items:{item_type}",
            self.settings.price_ttl,
            lambda: wiki.list_items_by_type(self.client, item_type),
        )

    async def find_commodities(self, query: str) -> list[Match[CommodityRef]]:
        query = Aliases.resolve(self.aliases.commodities, query)
        return (await self.commodity_index()).search(query)

    async def find_any(self, query: str, kinds: tuple[str, ...] = ("vehicle", "item", "commodity")) -> list[Match[AnyRef]]:
        """同时搜舰船、物品、商品，按匹配度合并排序。用于「xx在哪买」这类不说明类别的问法。"""
        finders = {"vehicle": self.find_vehicles, "item": self.find_items, "commodity": self.find_commodities}
        merged: list[Match[AnyRef]] = []
        for kind in kinds:
            merged += [Match(AnyRef(kind, m.item), m.score) for m in (await finders[kind](query))[:5]]
        # 同分时舰船优先于物品、物品优先于商品（sort 是稳定的）
        merged.sort(key=lambda m: -m.score)
        return merged[:8]

    async def commodity_prices(self, ref: CommodityRef) -> list[dict[str, Any]]:
        return await uex.commodity_prices(self.client, self.settings.uex_token, ref.id)

    async def commodity_routes(self, ref: CommodityRef) -> list[dict[str, Any]]:
        return await uex.commodity_routes(self.client, self.settings.uex_token, ref.id)

    async def citizen(self, handle: str) -> rsi_web.Citizen | None:
        return await self.memo.get_or_set(
            f"rsi:citizen:{handle.casefold()}",
            self.settings.profile_ttl,
            lambda: rsi_web.fetch_citizen(self.client, handle),
        )

    async def org(self, sid: str) -> rsi_web.Organization | None:
        if not rsi_web.SID_RE.fullmatch(sid):
            return None
        sid = sid.upper()
        path = self.files.path(f"organizations/org-{sid}.json")
        snapshot = await asyncio.to_thread(read_snapshot, path, sid)
        ttl = self.settings.profile_ttl
        if snapshot and snapshot.cached_at and datetime.now(timezone.utc) - snapshot.cached_at < ttl:
            return replace(snapshot, cached_at=None)

        async def refresh() -> rsi_web.Organization | None:
            org = await rsi_web.fetch_org(self.client, sid)
            if org is not None and org.sid.upper() != sid:
                raise DataSourceError(rsi_web.SOURCE, "官网返回了其他舰队的档案")
            await asyncio.to_thread(update_snapshot, path, org)
            return org

        try:
            return await self.memo.get_or_set(f"rsi:org:{sid}", ttl, refresh)
        except DataSourceError:
            if snapshot is not None:
                return snapshot
            raise
