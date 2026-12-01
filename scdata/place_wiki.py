"""从 Star Citizen Wiki 按一个 LIVE 构建取得完整的游戏内星图地点目录。"""

import asyncio
from urllib.parse import quote
from uuid import UUID

import httpx

from .errors import DataSourceError
from .http import get_json
from .localization import Localization


ROOT = "https://api.star-citizen.wiki"
SOURCE = "Star Citizen Wiki 星图"
PAGE_SIZE = 200


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if value.startswith(("<=", "@")):
        return ""
    return value


async def _page(client, version, sort, number):
    result = await get_json(client, SOURCE, ROOT + "/api/locations", params={
        "version": version, "include": "amenities", "sort": sort,
        "page[size]": PAGE_SIZE, "page[number]": number,
    })
    if not isinstance(result, dict):
        raise DataSourceError(SOURCE, "未返回地点目录")
    rows, meta = result.get("data"), result.get("meta")
    if not isinstance(rows, list) or not isinstance(meta, dict):
        raise DataSourceError(SOURCE, "目录格式异常")
    total = meta.get("total")
    if not isinstance(total, int) or total <= 0:
        raise DataSourceError(SOURCE, "地点总数缺失")
    if (meta.get("current_page") != number or meta.get("per_page") != PAGE_SIZE
            or meta.get("last_page") != (total + PAGE_SIZE - 1) // PAGE_SIZE
            or len(rows) != min(PAGE_SIZE, total - (number - 1) * PAGE_SIZE)):
        raise DataSourceError(SOURCE, "目录分页不完整")
    for row in rows:
        if not isinstance(row, dict) or row.get("version") != version:
            raise DataSourceError(SOURCE, "地点构建版本不一致")
        try:
            UUID(row["uuid"])
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise DataSourceError(SOURCE, "地点标识缺失") from exc
        if not isinstance(row.get("amenities"), list):
            raise DataSourceError(SOURCE, "地点设施字段缺失")
    return total, rows


def _records(rows, version, localizer):
    records = []
    for uid, row in rows.items():
        name = _text(row.get("name"))
        if not name:
            continue
        system = _text(row.get("system"))
        parent = row.get("parent") or {}
        lineage, seen = [], {uid}
        ancestor = parent
        while ancestor and ancestor.get("uuid") not in seen:
            ancestor_id = ancestor.get("uuid")
            seen.add(ancestor_id)
            if label := _text(ancestor.get("name")):
                lineage.append(label)
            ancestor = rows.get(ancestor_id, {}).get("parent")
        path = list(dict.fromkeys(filter(None, [system, *reversed(lineage)])))
        description = _text(row.get("description"))
        amenity_names = [a["name"] for a in row["amenities"] if isinstance(a, dict) and _text(a.get("name"))]
        kind = row.get("type") or {}
        records.append({
            "id": uid, "name": name, "zh": (localizer.phrase_zh(name) if localizer else "") or "",
            "description": description,
            "description_zh": (localizer.text_zh(description) if localizer else "") or "",
            "type": _text(kind.get("name")), "classification": _text(kind.get("classification")),
            "system": system, "parent_id": parent.get("uuid") or "", "path": [s for s in path if s != name],
            "amenities": amenity_names,
            "hide_in_starmap": row.get("hide_in_starmap"), "hide_in_world": row.get("hide_in_world"),
            "block_travel": row.get("block_travel"), "version": version,
            "updated_at": _text(row.get("updated_at")),
            "source_url": f"{ROOT}/locations/{uid}?version={quote(version, safe='')}",
        })
    return records


async def fetch_wiki_directory(client: httpx.AsyncClient, localizer: Localization | None = None) -> list[dict]:
    default = await get_json(client, SOURCE, ROOT + "/api/game-versions/default")
    data = default.get("data") if isinstance(default, dict) else None
    version = _text(data.get("code")) if isinstance(data, dict) else ""
    if not version or str(data.get("channel", "")).lower() != "live":
        raise DataSourceError(SOURCE, "默认构建不是已知 LIVE 版本")

    rows = {}
    total = None
    # 大量相同名称会跨页，例如 QV Logistics Station。同名项的 SQL 排序不稳定，
    # 必要时反向取页补齐，并始终用同一构建的 UUID 数量验证结果，再交给缓存。
    for sort in ("-name", "name"):
        count, first = await _page(client, version, sort, 1)
        if total is not None and count != total:
            raise DataSourceError(SOURCE, "采集期间地点总数变化")
        total = count
        rows.update((item["uuid"], item) for item in first)
        pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
        for start in range(2, pages + 1, 3):
            batch = await asyncio.gather(*(_page(client, version, sort, n)
                                           for n in range(start, min(start + 3, pages + 1))))
            for count, items in batch:
                if count != total:
                    raise DataSourceError(SOURCE, "采集期间地点总数变化")
                rows.update((item["uuid"], item) for item in items)
        if len(rows) == total:
            return await asyncio.to_thread(_records, rows, version, localizer)
    raise DataSourceError(SOURCE, "星图地点重复或遗漏，保留上次完整目录")
