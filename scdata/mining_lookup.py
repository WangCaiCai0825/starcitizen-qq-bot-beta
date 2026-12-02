"""Version-scoped, bidirectional lookup of the Wiki's extracted mining entries."""

import re
from dataclasses import dataclass

from .places import find_place, place_zh
from .search import normalize

SYSTEMS = {"Stanton": "斯坦顿", "Pyro": "派罗", "Nyx": "尼克斯"}
METHODS = {"SpaceShip_Mineables": "船采", "FPS_Mineables": "手采", "GroundVehicle_Mineables": "地面载具采矿"}
RESOURCE_GUIDE = "https://scmdb.net/?page=mine"
MINING_SOLVER = "https://scmdb.net/?page=solver"
PAGE_SIZE = 8
USAGE = "例如 /查矿 量子矿 斯坦顿 Q900，或 /查地点 戴玛尔 矿产。可加 PTU 或 第2页。"


@dataclass(frozen=True)
class MiningQuery:
    term: str
    channel: str
    system: str
    quality: int | None
    page: int


def parse_query(text: str, *, by_place: bool = False) -> MiningQuery:
    channel, system, quality, page = "", "", None, None
    words = []
    for token in text.strip().split():
        if token.upper() in ("LIVE", "PTU"):
            if channel:
                raise ValueError("请只指定一个游戏渠道。")
            channel = token.upper()
        elif re.fullmatch(r"[qQ][+-]?\d+(?:\.\d+)?", token) or token.upper() == "Q":
            if quality is not None or not re.fullmatch(r"[qQ][0-9]{1,4}", token) or int(token[1:]) > 1000:
                raise ValueError("目标品质请填写 Q0 至 Q1000，例如 Q900。")
            quality = int(token[1:])
        elif token.startswith("第") and token.endswith("页"):
            digits = token[1:-1]
            if page is not None or not re.fullmatch(r"[1-9][0-9]{0,4}", digits):
                raise ValueError("页码请填写正整数，例如 第2页。")
            page = int(digits)
        elif not by_place and (name := next((en for en, zh in SYSTEMS.items()
                                             if token.removesuffix("星系").casefold() in (en.casefold(), zh)), None)):
            if system:
                raise ValueError("请只指定一个星系。")
            system = name
        else:
            words.append(token)
    if not words:
        raise ValueError(USAGE)
    return MiningQuery(" ".join(words), channel or "LIVE", system, quality, page or 1)


def extract_place_query(text: str) -> str | None:
    """Preserve ordinary facility questions, in particular /查地点 … 矿石精炼."""
    match = re.fullmatch(r"(.*?)\s*(?:的)?矿产((?:\s+(?:第\S+页|[qQ]\S*|PTU|LIVE))*)", text.strip(), re.I)
    return (" ".join(filter(None, (match[1].strip(), match[2].strip()))) if match else None)


def _ore_names(row, loc):
    name = row["name"]
    base = re.sub(r"^Raw |\s*\((?:Ore|Raw|R)\)$", "", name, flags=re.I)
    zh = None
    if loc:
        zh = loc.zh_by_key.get("items_commodities_" + base.casefold().replace(" ", ""))
        zh = zh or loc.commodity_zh(base) or loc.commodity_zh(name)
    if base.casefold() == "quantainium":
        zh = zh or "量子矿"
    return zh or base, (name, base, row.get("key") or "", zh or "")


def _system(location):
    return (location.get("system") or "").removesuffix(" System")


def _bounds(entry):
    lo, hi = entry.get("quality_min"), entry.get("quality_max")
    if all(isinstance(n, (int, float)) and 0 <= n <= 1000 for n in (lo, hi)) and lo <= hi:
        return lo, hi
    return None


def _records(location, quality):
    labels = []
    for entry in location.get("entries") or []:
        if entry.get("resource_kind") != "mineable":
            continue
        limits = _bounds(entry)
        if quality is not None and (not limits or limits[1] < quality):
            continue
        method = METHODS.get(entry.get("group_name"), "采掘方式未收录")
        scale = f"Q{limits[0]:g}–{limits[1]:g}" if limits else "品质范围未收录"
        labels.append(f"{method} {scale}")
    return list(dict.fromkeys(labels))


def _location_names(location):
    en = location.get("name") or location.get("display_name") or ""
    manual = find_place(en)
    zh = (manual.zh if manual else place_zh(en)) or en
    return zh, (en, zh, location.get("display_name") or "", *(manual.aliases if manual else ()))


def _page(rows, page):
    total = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    if page > total:
        raise ValueError(f"本次查询共 {total} 页，请调整页码。")
    pos = (page - 1) * PAGE_SIZE
    return f"共 {len(rows)} 条 · 第 {page}/{total} 页", rows[pos:pos + PAGE_SIZE]


def _panel(title, note, query, version, heading, rows, empty, links):
    number, chunk = _page(sorted(set(rows)), query.page)
    section = {"kind": "text", "title": heading, "paragraphs": chunk or [empty]}
    guide = ["Q 为游戏数据中该地点登记的材料品质区间。单块矿石的实际品质以游戏扫描为准。", links]
    if query.quality is not None:
        guide[0] = f"已筛选品质上限达到 Q{query.quality} 的记录，品质未知的记录未计入。"
    if len(set(rows)) > PAGE_SIZE:
        guide.append("在原指令末尾加「第2页」等页码可翻页。")
    return {"title": title, "subtitle": note, "caption": f"{query.channel} · {version} · {number}",
            "brand_label": "矿物查询", "sections": [section, {"kind": "text", "title": "查询说明", "paragraphs": guide}],
            "source": f"数据：Star Citizen Wiki　·　工具：SCMDB 资源指南 {RESOURCE_GUIDE}"}


def mining_result(catalog, query: MiningQuery, *, by_place=False, localization=None):
    if not catalog or not catalog.get("resources"):
        return f"{query.channel} 矿物数据尚未就绪。可在 SCMDB 资源页选择对应版本查询：{RESOURCE_GUIDE}"
    ores = [r for r in catalog["resources"].values() if r.get("name") and
            (r.get("kind") == "mineable" or any(r.get(k) for k in (
                "has_ship_mineables", "has_ground_vehicle_mineables", "has_fps_mineables")))]
    if not ores:
        return f"{query.channel} 资源目录暂无可核实的采矿记录。"
    if by_place:
        return _place_minerals(ores, catalog["version"], query, localization)
    term = normalize(query.term)
    if not term:
        return USAGE
    candidates = []
    for ore in ores:
        zh, names = _ore_names(ore, localization)
        keys = {normalize(name) for name in names if name}
        if term in keys:
            rank = 0
        elif any(term in key for key in keys):
            rank = 1
        else:
            continue
        candidates.append((rank, ore, zh))
    if not candidates:
        return f"{query.channel} {catalog['version']} 没有找到「{query.term}」对应的矿物。可尝试英文矿名。"
    best = min(row[0] for row in candidates)
    candidates = [row for row in candidates if row[0] == best]
    # An unqualified base name can match both a commodity with no known deposits and its raw ore.
    available = [row for row in candidates if row[1].get("locations")]
    if len(candidates) > 1 and best == 0 and len(available) == 1:
        candidates = available
    if len(candidates) > 1:
        summary, chunk = _page(sorted({row[1]["name"] for row in candidates}), query.page)
        return f"{summary}，请用完整矿名查询：\n" + "\n".join(chunk)
    _, ore, zh = candidates[0]
    rows = []
    for loc in ore.get("locations") or []:
        system = _system(loc)
        if query.system and system != query.system:
            continue
        if methods := _records(loc, query.quality):
            label, _ = _location_names(loc)
            parent = loc.get("parent_name")
            parent = (place_zh(parent) or parent) if parent else ""
            where = " · ".join(filter(None, (SYSTEMS.get(system, system), label, parent)))
            rows.append(f"{where}　{'；'.join(methods)}")
    note = " · ".join(filter(None, (ore["name"], SYSTEMS.get(query.system, query.system))))
    return _panel(zh, note, query, catalog["version"], "登记的产地与品质", rows, "该版本暂未收录符合条件的矿点。",
                  f"发 /制造 <物品名> 查看材料槽和品质预览；采矿配置可参考 {MINING_SOLVER}")


def _place_minerals(ores, version, query, localization):
    parts = query.term.split()
    system = next((en for en, zh in SYSTEMS.items() if parts[0].removesuffix("星系").casefold() in (en.casefold(), zh)), "")
    term = " ".join(parts[1:] if system else parts)
    if term and (known := find_place(term)):
        term = known.en
    needle = normalize(term)
    if not needle and not system:
        return USAGE
    rows = []
    for ore in ores:
        zh, _ = _ore_names(ore, localization)
        for loc in ore.get("locations") or []:
            host = _system(loc)
            if system and host != system:
                continue
            label, names = _location_names(loc)
            if needle and needle not in {normalize(n) for n in names if n}:
                continue
            if methods := _records(loc, query.quality):
                where = " · ".join(filter(None, (SYSTEMS.get(host, host), label, place_zh(loc.get("parent_name")))))
                rows.append(f"{zh}　{where}　{'；'.join(methods)}")
    return _panel(f"{query.term} · 矿产", "地点反查", query, version, "登记的矿物与品质", rows,
                  "该地点暂未收录符合条件的矿物。可尝试地点的完整名称或按星系查询。",
                  "/查地点 <空间站> 精炼 可核对设施；/查矿 <矿名> 可查其他产地。")
