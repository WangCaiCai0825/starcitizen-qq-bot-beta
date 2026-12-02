"""Versioned local production catalogs. The public Wiki API supplies the game records."""

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
import zlib
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from .errors import DataSourceError

API = "https://api.star-citizen.wiki/api"
SCMDB_VERSIONS = "https://scmdb.net/data/versions.json"
SOURCES = {"resources": "commodities", "missions": "missions", "blueprints": "blueprints"}
log = logging.getLogger(__name__)
_cache = {}
_lock = asyncio.Lock()


def _pack(value):
    return zlib.compress(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def _unpack(value):
    return json.loads(zlib.decompress(value))


def _folder(svc):
    return Path(svc.settings.database_path).parent / "production"


def load_catalog(svc, channel="LIVE"):
    channel = channel.upper()
    if channel not in ("LIVE", "PTU"):
        return None
    path = _folder(svc) / (channel + ".db")
    try:
        stamp = path.stat().st_mtime_ns
    except FileNotFoundError:
        return None
    if path in _cache and _cache[path][0] == stamp:
        return _cache[path][1]
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        catalog = dict(db.execute("select key,value from meta"))
        for kind in SOURCES:
            catalog[kind] = {uid: _unpack(blob) for uid, blob in db.execute(
                "select uuid,body from records where kind=?", (kind,))}
    _cache[path] = stamp, catalog
    return catalog


def catalog_meta(svc, channel):
    """News rendering only needs a few fields, not the full catalog."""
    if channel not in ("LIVE", "PTU") or not getattr(getattr(svc, "settings", None), "database_path", None):
        return {}
    path = _folder(svc) / (channel + ".db")
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return dict(db.execute("select key,value from meta"))


def reference_versions(svc):
    path = _folder(svc) / "scmdb-versions.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


async def refresh_reference(svc):
    response = await svc.client.get(SCMDB_VERSIONS, timeout=15)
    response.raise_for_status()
    channels = {}
    for entry in response.json():
        version = entry["version"].upper()
        match = re.fullmatch(r"\d+(?:\.\d+){1,3}[A-Z]?-(LIVE|PTU)\.(\d+)", version)
        if match:
            channel = match[1]
            if channel not in channels or int(match[2]) > int(channels[channel].rsplit(".", 1)[1]):
                channels[channel] = version
    if not channels.get("LIVE"):
        raise ValueError("SCMDB 未提供可核验的正式服版本")
    folder = _folder(svc)
    folder.mkdir(parents=True, exist_ok=True)
    if channels != reference_versions(svc):
        tmp = folder / "scmdb-versions.tmp"
        try:
            tmp.write_text(json.dumps(channels), encoding="utf-8")
            tmp.replace(folder / "scmdb-versions.json")
        finally:
            tmp.unlink(missing_ok=True)


def flag_patch(svc):
    if getattr(getattr(svc, "settings", None), "database_path", None):
        folder = _folder(svc)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "patch-check").touch()


async def _fetch(client, endpoint, params=None):
    for attempt in range(3):
        try:
            res = await client.get(API + "/" + endpoint, params=params, timeout=35)
            if res.status_code == 429:
                if attempt == 2:
                    res.raise_for_status()
                await asyncio.sleep(min(60, max(5, int(res.headers.get("Retry-After", "30")))))
                continue
            res.raise_for_status()
            return res.json()
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            if attempt == 2 or (isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500):
                raise
            await asyncio.sleep(2 ** attempt)


async def _listing(client, endpoint, version):
    rows = {}
    page = 1
    while True:
        data = await _fetch(client, endpoint, {"version": version, "sort": "uuid", "page[size]": 200, "page[number]": page})
        meta = data["meta"]
        if meta["current_page"] != page or not data["data"]:
            raise DataSourceError(endpoint, "数据分页不完整")
        for row in data["data"]:
            if row.get("game_version") and row["game_version"].casefold() != version.casefold():
                raise DataSourceError(endpoint, "数据版本不一致")
            rows[row["uuid"]] = row
        if page >= meta["last_page"]:
            if len(rows) != meta["total"]:
                raise DataSourceError(endpoint, f"数据总数未通过校验 ({len(rows)}/{meta['total']})")
            return rows
        page += 1


def _reuse_local(svc, version, blueprints):
    path = Path(svc.settings.database_path)
    if not path.is_file():
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if dict(db.execute("select key,value from meta")).get("game_version") != version:
            return
        for uid, blob in db.execute("select uuid,data from blueprints"):
            if uid in blueprints:
                row = _unpack(blob)
                if row.get("aspects") and row.get("game_version") == version:
                    blueprints[uid] = row


def _signature(kind, row):
    keys = {"blueprints": ("ingredients","aspects","craft_time_seconds","is_available_by_default"),
            "missions": ("reward_min","reward_max","rank_index","min_standing","has_blueprints"),
            "resources": ("locations","methods","is_mineable")}[kind]
    data = json.dumps([row.get(k) for k in keys], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).digest()


async def _build(svc, channel, version):
    folder = _folder(svc)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / (channel + ".db")
    stage = folder / (channel + ".partial")
    info = catalog_meta(svc, channel)
    if info:
        old_build = int(info["version"].rsplit(".", 1)[1])
        if old_build >= int(version.rsplit(".", 1)[1]):
            return
    old = load_catalog(svc, channel)
    with closing(sqlite3.connect(stage)) as db:
        db.executescript("create table if not exists meta(key text primary key,value text);"
                         "create table if not exists records(kind text,uuid text,body blob,primary key(kind,uuid));")
        if dict(db.execute("select key,value from meta")).get("version") != version:
            with db:
                db.execute("delete from records")
                db.execute("delete from meta")
                db.execute("insert into meta values ('version',?)", (version,))
        snapshots = {}
        for kind, endpoint in SOURCES.items():
            snapshots[kind] = await _listing(svc.client, endpoint, version)
        blueprints = snapshots["blueprints"]
        _reuse_local(svc, version, blueprints)
        for uid, blob in db.execute("select uuid,body from records where kind='blueprints'"):
            if uid in blueprints:
                blueprints[uid] = _unpack(blob)
        missing = [uid for uid, row in blueprints.items() if "aspects" not in row]
        async def detail(uid):
            row = (await _fetch(svc.client, "blueprints/" + uid, {"version": version}))["data"]
            if row.get("uuid") != uid or row.get("game_version") != version or "aspects" not in row:
                raise DataSourceError("蓝图", "详情身份或版本未通过校验")
            return uid, row
        for index in range(0, len(missing), 5):
            batch = await asyncio.gather(*(detail(uid) for uid in missing[index:index+5]))
            blueprints.update(batch)
            with db:
                db.executemany("insert or replace into records values ('blueprints',?,?)",
                               [(uid, _pack(row)) for uid, row in batch])
        delta = []
        labels = {"missions":"任务","blueprints":"蓝图","resources":"资源"}
        with db:
            db.execute("delete from records")
            for kind, rows in snapshots.items():
                db.executemany("insert into records values (?,?,?)", [(kind, uid, _pack(row)) for uid,row in rows.items()])
                if old:
                    before = old[kind]
                    added, removed = len(rows.keys()-before.keys()), len(before.keys()-rows.keys())
                    changed = sum(_signature(kind,rows[k]) != _signature(kind,before[k]) for k in rows.keys() & before.keys())
                    if added or removed or changed:
                        delta.append(f"{labels[kind]}：新增 {added}、移除 {removed}、调整 {changed}")
            db.executemany("insert or replace into meta values (?,?)", [
                ("delta", "；".join(delta)), ("previous", old["version"] if old else ""),
                ("checked_at", datetime.now().isoformat(timespec="seconds"))])
        if db.execute("pragma quick_check").fetchone()[0] != "ok":
            raise DataSourceError("制造资料", "文件校验失败")
    os.replace(stage, dest)
    _cache.pop(dest, None)
    log.info("制造资料已更新 %s %s", channel, version)


async def refresh_catalogs(svc, *, force=False):
    """Retry interrupted refreshes and keep each channel's last verified file online."""
    if _lock.locked():
        return
    async with _lock:
        folder = _folder(svc)
        folder.mkdir(parents=True, exist_ok=True)
        marker = folder / "last-check"
        now = datetime.now()
        daily = now.replace(hour=5, minute=17, second=0, microsecond=0)
        if daily > now:
            daily -= timedelta(days=1)
        patch = folder / "patch-check"
        follow_patch = patch.exists() and time.time() - patch.stat().st_mtime <= 24*3600
        if not force and not follow_patch and marker.exists() and marker.stat().st_mtime >= daily.timestamp():
            return
        reference_ready = True
        try:
            await refresh_reference(svc)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            reference_ready = False
            log.warning("SCMDB 版本清单暂时无法更新，保留已核验记录：%s", type(exc).__name__)
        versions = (await _fetch(svc.client, "game-versions"))["data"]
        if not versions:
            raise DataSourceError("Wiki", "未获得版本列表")
        failures = []
        for channel in ("LIVE", "PTU"):
            candidates = [r for r in versions if str(r.get("channel")).upper() == channel
                          and re.fullmatch(r"\d+(?:\.\d+){1,3}[a-z]?-" + channel + r"\.\d+", r["code"], re.I)]
            if candidates:
                newest = max(candidates, key=lambda r: int(r["code"].rsplit(".", 1)[1]))
                try:
                    await _build(svc, channel, newest["code"])
                except Exception as exc:
                    failures.append(exc)
                    log.warning("资料同步失败 %s %s: %s", channel, newest["code"], type(exc).__name__)
            elif channel == "LIVE":
                failures.append(DataSourceError("Wiki", "未获得正式服版本"))
        if failures:
            marker.unlink(missing_ok=True)
            raise failures[0]
        if reference_ready:
            marker.touch()
        else:
            marker.unlink(missing_ok=True)
        if patch.exists() and not follow_patch:
            patch.unlink(missing_ok=True)
