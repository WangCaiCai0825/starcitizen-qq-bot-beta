"""本地游戏数据库：每天从 Star Citizen Wiki 镜像全部飞船和物品数据到 SQLite。

查询优先读本地库，库里没有再访问 Wiki 接口。每条数据以 zlib 压缩的 JSON 保存，
常用字段（名称、类型、尺寸、等级）单独成列以便检索。
"""

import asyncio
import json
import logging
import sqlite3
import time
import zlib
from pathlib import Path
from typing import Any

import httpx

from .errors import DataSourceError
from .http import get_json
from .sources import wiki

logger = logging.getLogger("scdata")

SCHEMA = """
CREATE TABLE vehicles (
    slug TEXT PRIMARY KEY,
    class_name TEXT NOT NULL,
    name TEXT,
    game_name TEXT,
    data BLOB NOT NULL
);
CREATE TABLE items (
    uuid TEXT PRIMARY KEY,
    class_name TEXT,
    name TEXT,
    type TEXT,
    sub_type TEXT,
    size INTEGER,
    grade TEXT,
    class TEXT,
    data BLOB NOT NULL
);
CREATE INDEX idx_vehicles_class ON vehicles(class_name COLLATE NOCASE);
CREATE INDEX idx_items_type ON items(type, size);
CREATE INDEX idx_items_name ON items(name COLLATE NOCASE);
CREATE TABLE blueprints (
    uuid TEXT PRIMARY KEY,
    output_uuid TEXT,
    output_class TEXT,
    data BLOB NOT NULL
);
CREATE INDEX idx_blueprints_output ON blueprints(output_uuid);
CREATE TABLE missions (
    uuid TEXT PRIMARY KEY,
    data BLOB NOT NULL
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
"""

# 同时请求几艘船的详情；Wiki 是社区服务，别压太狠
DETAIL_CONCURRENCY = 4


def _pack(data: dict[str, Any]) -> bytes:
    return zlib.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6)


def _unpack(blob: bytes) -> dict[str, Any]:
    return json.loads(zlib.decompress(blob))


class GameDatabase:
    """只读访问已经建好的本地库。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)

    def close(self) -> None:
        self._db.close()

    def meta(self) -> dict[str, str]:
        return dict(self._db.execute("SELECT key, value FROM meta"))

    def counts(self) -> dict[str, int]:
        return {
            table: self._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("vehicles", "items", "blueprints", "missions")
            if self._has_table(table)
        }

    def _has_table(self, name: str) -> bool:
        return self._db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None

    def blueprint_for(self, item: dict[str, Any]) -> dict[str, Any] | None:
        """物品的制造蓝图：先按物品数据里的蓝图 uuid 找，再按产出物品的 uuid 找。旧库没有蓝图表时返回 None。"""
        if not self._has_table("blueprints"):
            return None
        for ref in item.get("blueprint") or []:
            row = self._db.execute("SELECT data FROM blueprints WHERE uuid = ?", (ref.get("uuid"),)).fetchone()
            if row:
                return _unpack(row[0])
        if item.get("uuid"):
            row = self._db.execute("SELECT data FROM blueprints WHERE output_uuid = ? LIMIT 1", (item["uuid"],)).fetchone()
            if row:
                return _unpack(row[0])
        return None

    def mission(self, uuid: str) -> dict[str, Any] | None:
        if not self._has_table("missions"):
            return None
        row = self._db.execute("SELECT data FROM missions WHERE uuid = ?", (uuid,)).fetchone()
        return _unpack(row[0]) if row else None

    def vehicle(self, key: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT data FROM vehicles WHERE slug = ? OR class_name = ? COLLATE NOCASE LIMIT 1", (key, key)
        ).fetchone()
        return _unpack(row[0]) if row else None

    def items_by_type(self, item_type: str, size: int | None = None) -> list[dict[str, Any]]:
        if size is None:
            rows = self._db.execute("SELECT data FROM items WHERE type = ?", (item_type,))
        else:
            rows = self._db.execute("SELECT data FROM items WHERE type = ? AND size = ?", (item_type, size))
        return [_unpack(r[0]) for r in rows]

    def items_by_name(self, name: str) -> list[dict[str, Any]]:
        rows = self._db.execute("SELECT data FROM items WHERE name = ? COLLATE NOCASE", (name,))
        return [_unpack(r[0]) for r in rows]

    def search_item_names(self, text: str, limit: int = 20) -> list[str]:
        """名称包含 text 的物品名（去重），用于本地化里没有的英文名。"""
        rows = self._db.execute(
            "SELECT DISTINCT name FROM items WHERE name LIKE ? ESCAPE '\\' ORDER BY length(name) LIMIT ?",
            ("%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%", limit),
        )
        return [r[0] for r in rows if r[0]]


async def _all_items(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        data = await get_json(client, wiki.SOURCE, f"{wiki.BASE}/items", params={"page[size]": 100, "page[number]": page})
        if not data:
            break
        items += data.get("data") or []
        last = (data.get("meta") or {}).get("last_page") or page
        if page >= last:
            break
        page += 1
    return items


async def _all_vehicle_details(client: httpx.AsyncClient, slugs: list[str]) -> list[dict[str, Any]]:
    semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)

    async def one(slug: str) -> dict[str, Any] | None:
        async with semaphore:
            try:
                return await wiki.get_vehicle(client, slug)
            except DataSourceError as e:
                logger.warning("舰船详情下载失败 %s：%s", slug, e)
                return None

    return [d for d in await asyncio.gather(*(one(s) for s in slugs)) if d]


def mission_uuid(mission: dict[str, Any]) -> str | None:
    """蓝图里的解锁任务只给了网页地址，uuid 在地址最后一段。"""
    url = mission.get("uuid") or mission.get("web_url") or mission.get("link") or ""
    return url.rstrip("/").rsplit("/", 1)[-1] or None


# 任务数据里卡片用不到的大字段，入库前去掉
_MISSION_DROP = ("description", "description_html", "description_variants", "entity_spawns", "hauling_orders", "mission_tokens")


async def _blueprints_and_missions(client: httpx.AsyncClient) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """全部蓝图；需要解锁的蓝图再取详情（带解锁任务列表），并下载这些任务的详情。"""
    blueprints = await wiki.list_blueprints(client)
    semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)

    async def detail(fetch, key: str) -> dict[str, Any] | None:
        async with semaphore:
            try:
                return await fetch(client, key)
            except DataSourceError as e:
                logger.warning("详情下载失败 %s：%s", key, e)
                return None

    locked = [b for b in blueprints if b.get("unlocking_missions_count")]
    details = await asyncio.gather(*(detail(wiki.get_blueprint, b["uuid"]) for b in locked))
    by_uuid = {d["uuid"]: d for d in details if d}
    blueprints = [by_uuid.get(b["uuid"], b) for b in blueprints]

    mission_ids = {
        uuid for b in by_uuid.values() for m in b.get("unlocking_missions") or [] if (uuid := mission_uuid(m))
    }
    missions = [m for m in await asyncio.gather(*(detail(wiki.get_mission, u) for u in sorted(mission_ids))) if m]
    for m in missions:
        for key in _MISSION_DROP:
            m.pop(key, None)
    return blueprints, missions


def _write(
    path: Path,
    vehicles: list[dict[str, Any]],
    items: list[dict[str, Any]],
    meta: dict[str, str],
    blueprints: list[dict[str, Any]] | None = None,
    missions: list[dict[str, Any]] | None = None,
) -> None:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    try:
        db.executescript(SCHEMA)
        db.executemany(
            "INSERT OR REPLACE INTO vehicles VALUES (?, ?, ?, ?, ?)",
            [(v["slug"], v["class_name"], v.get("name"), v.get("game_name"), _pack(v)) for v in vehicles if v.get("slug")],
        )
        db.executemany(
            "INSERT OR REPLACE INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    i["uuid"], i.get("class_name"), i.get("name"), i.get("type"), i.get("sub_type"),
                    i.get("size"), i.get("grade"), i.get("class"), _pack(i),
                )
                for i in items
                if i.get("uuid")
            ],
        )
        db.executemany(
            "INSERT OR REPLACE INTO blueprints VALUES (?, ?, ?, ?)",
            [(b["uuid"], b.get("output_item_uuid"), b.get("output_class"), _pack(b)) for b in blueprints or [] if b.get("uuid")],
        )
        db.executemany(
            "INSERT OR REPLACE INTO missions VALUES (?, ?)",
            [(m["uuid"], _pack(m)) for m in missions or [] if m.get("uuid")],
        )
        db.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
        db.commit()
    finally:
        db.close()


async def build_database(client: httpx.AsyncClient, path: Path) -> Path:
    """完整下载一遍数据写进一个新文件并返回它的路径。

    不直接覆盖 path：Windows 上打开着的 SQLite 文件不能替换，由调用方关掉旧连接后再换上。
    下载失败时抛出异常，旧库保持不动。
    """
    started = time.monotonic()
    index = await wiki.list_vehicles(client)
    vehicles = await _all_vehicle_details(client, [v["slug"] for v in index if v.get("slug")])
    items = await _all_items(client)
    if not vehicles or not items:
        raise DataSourceError(wiki.SOURCE, "下载到的数据为空")
    try:
        blueprints, missions = await _blueprints_and_missions(client)
    except DataSourceError as e:
        # 蓝图是附加数据，下载失败时照样建库，卡片上只是没有蓝图信息
        logger.warning("蓝图数据下载失败：%s", e)
        blueprints, missions = [], []
    versions = {v.get("version") for v in vehicles if v.get("version")}
    meta = {
        "built_at": time.strftime("%Y-%m-%d %H:%M"),
        "game_version": max(versions) if versions else "",
        "source": wiki.BASE,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".building")
    await asyncio.to_thread(_write, tmp, vehicles, items, meta, blueprints, missions)
    logger.info(
        "本地游戏数据库已下载：%d 艘船、%d 件物品、%d 张蓝图、%d 个任务，用时 %.0f 秒",
        len(vehicles), len(items), len(blueprints), len(missions), time.monotonic() - started,
    )
    return tmp
