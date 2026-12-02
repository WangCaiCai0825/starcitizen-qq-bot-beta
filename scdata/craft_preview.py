"""按版本读取制造蓝图，计算采购量及 Wiki 蓝图页面定义的品质预览。"""

import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

from .blueprints import _duration, _PROPERTY_ZH
from .errors import DataSourceError
from .http import get_json
from .sources import wiki

# Independent slot names, keyed by game data's English labels.
SLOT_NAMES = {
    "Shell": "外壳", "Field Array": "阵列", "Frequency Controller": "控制器",
    "Insulative Liner": "隔热衬层", "Frame": "框架", "Armored Carapace": "装甲外壳",
    "Support Structure": "支撑结构", "Emitter": "发射器", "Segment Paneling": "分段面板",
    "Casing": "壳体", "Barrel": "枪管", "Coolant": "冷却液", "Pump Impeller": "泵叶轮",
    "Panel Covering": "面板覆层", "Casing Weave": "外壳编织层", "Protective Sheathing": "保护套",
    "Wiring": "布线", "Case": "机壳", "Voltage Regulator": "稳压器", "Stator Cores": "定子芯",
    "Sheathing Coating": "护套涂层", "Magazine": "弹匣", "Aperture Iris": "光圈", "Lenses": "镜片",
    "Suit Underlay": "服装衬层", "Cabling": "线缆", "Power Regulator": "功率调节器",
    "Reinforced Frame": "加强框架", "Stock": "枪托", "Transmitter": "发射机",
    "Bus Bars": "母线", "Cycler": "循环器", "Thermal Sink": "散热器", "Plating": "装甲板",
}
PROP_NAMES = {**_PROPERTY_ZH, "Max. Shield Strength": "护盾容量", "Damage Mitigation": "伤害减免",
              "Min Temp": "最低温度", "Max Temp": "最高温度", "Power Pips": "供电格数",
              "Coolant Rating": "冷却能力", "Quantum Fuel Burn": "量子燃料消耗"}

class CraftInputError(ValueError):
    """可直接向玩家展示的输入提示。"""


def parse_count(text: str) -> tuple[str, int]:
    match = re.search(r"([-+]?\d+(?:\.\d+)?)\s*件\s*$", text)
    if not match:
        return text.strip(), 1
    value = match[1]
    if not re.fullmatch(r"[0-9]{1,9}", value) or not int(value):
        raise CraftInputError("件数须为 1 至 999999999 的整数，例如 /制造 FR-66 3件。")
    return text[:match.start()].strip(), int(value)


def parse_channel(text: str) -> tuple[str, str | None]:
    tokens = text.split()
    versions = {t.upper() for t in tokens if t.upper() in {"LIVE", "PTU"}}
    if len(versions) > 1:
        raise CraftInputError("每次请选择一个版本，LIVE 或 PTU。")
    return " ".join(t for t in tokens if t.upper() not in versions), next(iter(versions), None)


def selected_slots(bp: dict) -> list[dict]:
    return [s for s in (bp.get("aspects") or {}).get("aspects") or [] if s.get("is_selected") is not False]


def _slot_name(slot: dict, zh: Callable[[str], str | None]) -> str:
    name = slot.get("name") or slot.get("key") or "未命名"
    return SLOT_NAMES.get(name) or zh(name) or name


def _bounds(slot: dict) -> tuple[int, int]:
    return max(slot.get("slider_min") or 0, (slot.get("input") or {}).get("min_quality") or 0), slot.get("slider_max", 1000)


def _slot_aliases(slots: list[dict], zh: Callable[[str], str | None]) -> dict[str, list[int]]:
    names: dict[str, list[int]] = defaultdict(list)
    for i, slot in enumerate(slots):
        for label in {_slot_name(slot, zh), slot.get("name"), f"槽{i+1}", f"#{i+1}"} - {None, ""}:
            names[label.casefold()].append(i)
    return names


def apply_qualities(slots: list[dict], raw: str, previous: tuple[int, ...] = (),
                    zh: Callable[[str], str | None] = lambda _: None) -> tuple[int, ...]:
    if not slots:
        raise CraftInputError("此版本未收录可调槽位的明细。")
    values = list(previous or tuple(s.get("initial_quality", 500) for s in slots))
    if not raw.strip():
        return tuple(values)
    tokens = re.split(r"[\s,，、]+", raw.strip())
    if all(re.fullmatch(r"[Qq]?[+-]?[0-9]+", t) for t in tokens):
        if len(tokens) != len(slots):
            raise CraftInputError(f"共 {len(slots)} 个槽位，请按顺序提供 {len(slots)} 个品质，或写 槽1=700 来单独调整。")
        pairs = [(i, t.lstrip("Qq")) for i, t in enumerate(tokens)]
    else:
        aliases = _slot_aliases(slots, zh)
        labels = "|".join(re.escape(x) for x in sorted(aliases, key=len, reverse=True))
        token = re.compile(rf"({labels})\s*[=:：]?\s*[Qq]?([+-]?[0-9]+)", re.I)
        pairs = []
        rest = raw.strip()
        while rest:
            found = token.match(rest)
            if not found:
                raise CraftInputError("请使用卡上的槽位名称或编号，例如 槽1=700 槽2=900。")
            indexes = aliases[found[1].casefold()]
            if len(indexes) != 1:
                raise CraftInputError(f"「{found[1]}」对应多个槽位，请使用卡上的槽位编号。")
            pairs.append((indexes[0], found[2]))
            rest = rest[found.end():].lstrip(" ,，、\t")
    seen = set()
    for i, value in pairs:
        if i in seen:
            raise CraftInputError(f"槽{i+1} 重复输入了品质。")
        low, high = _bounds(slots[i])
        if len(value) > 5 or not low <= int(value) <= high:
            raise CraftInputError(f"槽{i+1}「{_slot_name(slots[i], zh)}」品质须为 {low} 至 {high} 的整数。")
        seen.add(i)
        values[i] = int(value)
    return tuple(values)


def split_quality_query(text: str) -> tuple[str, str]:
    """竖线可用于型号本身以独立数字结尾或使用英文槽名的情况。"""
    if "|" in text:
        name, quality = text.split("|", 1)
        return name.strip(), quality.strip()
    named = "|".join(map(re.escape, SLOT_NAMES.values()))
    start = re.search(rf"(?:^|\s)(?=(?:(?:槽|#)\d+|{named})\s*[=：:]?\s*[Qq]?[+-]?\d)", text)
    if start:
        return text[:start.start()].strip(), text[start.end():].strip()
    match = re.search(r"(?:^|\s)([Qq]?[+-]?\d+(?:[\s,，、]+[Qq]?[+-]?\d+)*)$", text)
    return (text[:match.start()].strip(), match[1]) if match else (text, "")


def _number(raw: Any) -> Decimal | None:
    try:
        number = Decimal(str(raw))
        return number if number.is_finite() else None
    except InvalidOperation:
        return None


def _fmt(number: Decimal, places: int = 5) -> str:
    value = f"{number:.{places}f}".rstrip("0").rstrip(".")
    return value if value != "-0" else "0"


def _amount(input_: dict, count: int) -> str:
    for key, unit in (("quantity_scu", " SCU"), ("quantity", " 个")):
        value = _number(input_.get(key))
        if value is not None:
            return _fmt(value * count) + unit
    return "数量未收录"


def modifier_at(modifier: dict, quality: int) -> Decimal | None:
    """Wiki blueprintTuning.js, interpolateSegments. Only evaluate verified linear multipliers."""
    if modifier.get("value_range_type") != "linear":
        return None
    segments = modifier.get("value_segments") or []
    if not segments:
        ranges = modifier.get("quality_range") or {}
        effects = modifier.get("modifier_range") or {}
        segments = [dict(quality_min=ranges.get("min"), quality_max=ranges.get("max"),
                         modifier_at_start=effects.get("at_min_quality"), modifier_at_end=effects.get("at_max_quality"))]
    for part in segments:
        low, high, start, end = (_number(part.get(key)) for key in
                                 ("quality_min", "quality_max", "modifier_at_start", "modifier_at_end"))
        if None in (low, high, start, end) or high < low:
            return None
        if low <= quality <= high:
            return end if low == high else start + (end - start) * (quality - low) / (high - low)
    return None  # Incomplete bands in legacy records must not be extrapolated.


def _known_range(mod: dict) -> str:
    parts = mod.get("value_segments") or []
    values = [_number(p.get(key)) for p in parts for key in ("modifier_at_start", "modifier_at_end")]
    if not parts:
        values = [_number((mod.get("modifier_range") or {}).get(k)) for k in ("at_min_quality", "at_max_quality")]
    if not values or None in values:
        return "缺少系数"
    return "来源系数 " + "～".join(_fmt(x) for x in [min(values), max(values)])


@dataclass
class Recipe:
    bp: dict
    item: dict
    version: str
    source: str


def _version_match(version: str, channel: str) -> bool:
    return bool(re.search(rf"-{channel}[.\-]", version, re.I))


def catalog_recipe(catalog: dict, bp: dict, item: dict) -> Recipe:
    version = bp.get("game_version") or catalog["version"]
    return Recipe(bp, item, version, "Star Citizen Wiki · 本地蓝图库")


async def lookup_recipe(svc, ref, channel: str, catalog: dict | None, bp: dict | None = None) -> Recipe | None:
    """Never use a LIVE recipe/base stat to fill a missing PTU field."""
    item = {}
    if bp:
        if db := svc.database():
            item = next((x for x in db.items_by_name(bp["output_name"]) if
                         x.get("uuid") == bp.get("output_item_uuid") and x.get("version") == catalog["version"]), {})
        if (bp.get("game_version") or catalog["version"]) != catalog["version"] or not _version_match(catalog["version"], channel):
            return None
        return catalog_recipe(catalog, bp, item)
    if channel != "LIVE":
        return None
    item = await svc.item_detail(ref) or {}
    if not item or not _version_match(item.get("version") or "", channel):
        return None
    version = item["version"]
    local = svc.database()
    fallback = local.blueprint_for(item) if local else None
    if fallback and fallback.get("game_version") != version:
        fallback = None
    if fallback and selected_slots(fallback):
        return Recipe(fallback, item, version, "Star Citizen Wiki · 本地游戏库")
    refs = item.get("blueprint") or []
    uuid = (fallback or {}).get("uuid") or next((r["uuid"] for r in refs if r.get("uuid")), None)
    if uuid:
        async def detail():
            payload = await get_json(svc.client, wiki.SOURCE, f"{wiki.BASE}/blueprints/{quote(uuid, safe='')}",
                                     params={"version": version})
            record = (payload or {}).get("data") or {}
            return record if record.get("game_version") == version and record.get("output_item_uuid") == item.get("uuid") else None
        try:
            full = await svc.memo.get_or_set(f"craft:{version}:{uuid}", svc.settings.price_ttl, detail)
        except DataSourceError:
            if not fallback:
                raise
            full = None
        if full:
            return Recipe(full, item, version, "Star Citizen Wiki · 版本指定查询")
    return Recipe(fallback, item, version, "Star Citizen Wiki · 本地游戏库") if fallback else None


def _table(title: str, headers: list[str], rows: list[list[str]]) -> dict:
    return dict(kind="table", title=title, headers=headers, rows=[[{"v": c} for c in row] for row in rows], num=[])


def _name(raw: str, zh: Callable[[str], str | None]) -> str:
    translated = zh(raw)
    return f"{translated}（{raw}）" if translated and translated != raw else raw


def craft_context(recipe: Recipe, count: int, qualities: tuple[int, ...],
                  zh: Callable[[str], str | None] = lambda _: None) -> dict:
    bp, item = recipe.bp, recipe.item
    slots = selected_slots(bp)
    title = _name(bp.get("output_name") or item.get("name") or "未命名物品", zh)
    totals = defaultdict(Decimal)
    units_missing = []
    inputs = [s.get("input") or {} for s in slots] if slots else bp.get("ingredients") or []
    for material in inputs:
        name = _name(material.get("name") or "未知材料", zh)
        key = "quantity_scu" if material.get("quantity_scu") is not None else "quantity"
        value = _number(material.get(key))
        if value is None:
            units_missing.append([name, "用量未收录"])
        else:
            totals[name, key] += value * count
    shopping = [[n, _amount({k: v}, 1)] for (n, k), v in totals.items()] + units_missing
    sections = [_table(f"{count} 件用料合计", ["材料", "总需求"], shopping)]
    sections[0]["empty"] = "材料用量未收录"
    notes = []
    if any(g.get("is_choice_group") for g in (bp.get("aspects") or {}).get("aspect_groups") or []):
        notes.append("此配方可选材料，以下采用 Wiki 默认选项。")
    seconds = bp.get("craft_time_seconds")
    if seconds is not None:
        notes.append(f"单件 {_duration(seconds) or '0 秒'} · 单机连续制造 {_duration(seconds * count) or '0 秒'}")
    rows = []
    aggregate: dict[str, Decimal | None] = {}
    property_names = {}
    for i, slot in enumerate(slots):
        q, initial = qualities[i], slot.get("initial_quality", 500)
        material = slot.get("input") or {}
        effects = []
        for mod in slot.get("modifiers") or []:
            key = mod.get("property_key")
            label = mod.get("label") or key or "未命名属性"
            label = PROP_NAMES.get(label) or zh(label) or label
            current, baseline = modifier_at(mod, q), modifier_at(mod, initial)
            ratio = current / baseline if current is not None and baseline else None
            if key:
                property_names[key] = label
                previous = aggregate.get(key, Decimal(1))
                aggregate[key] = ratio * previous if ratio is not None and previous is not None else None
            if ratio is None:
                effects.append(f"{label}（{_known_range(mod)}，计算规则待核实）")
            else:
                effects.append(f"{label} ×{_fmt(ratio)}")
        name = _slot_name(slot, zh)
        low, high = _bounds(slot)
        rows.append([f"槽{i+1} {name}", f"{_name(material.get('name') or '未知', zh)} {_amount(material, 1)}",
                     f"{q}（{low}～{high}）", "、".join(effects) or "无已知调整"])
    if rows:
        sections.append(_table("每件材料槽位", ["槽位", "单件材料", "品质（范围）", "相对基准"], rows))
    else:
        notes.append("该版本仅有材料汇总，槽位与品质曲线尚未收录。")
    stat_rows = []
    base_fields = {"shield_maxhealth": ("shield", "max_health"), "health_maxhealth": ("durability", "health")}
    for key, ratio in aggregate.items():
        base = None
        if item.get("version") == recipe.version and key in base_fields:
            section, field = base_fields[key]
            base = _number((item.get(section) or {}).get(field))
        if ratio is None:
            stat_rows.append([property_names[key], "规则待核实", "—", "—"])
            continue
        pct = _fmt((ratio - 1) * 100)
        stat_rows.append([property_names[key], ("+" if ratio > 1 else "") + pct + "%",
                          _fmt(base) if base is not None else "未收录", _fmt(base * ratio) if base is not None else "—"])
    if stat_rows:
        sections.append(_table("成品属性预览", ["属性", "相对基准", "基准值", "预览值"], stat_rows))
    if slots:
        example = " ".join(f"{_slot_name(s, zh)}{q}" for s, q in zip(slots[:3], qualities[:3]))
        notes.append(f"10 分钟内可继续调整，例如「{example}」，也可发 /品质预览 槽1={qualities[0]}。")
    notes.append(f"查询蓝图获取任务：/查任务 蓝图 {bp.get('output_name') or title}")
    if inputs and inputs[0].get("name"):
        material = inputs[0]["name"]
        notes.append(f"查询材料产地：/查矿 {zh(material) or material}")
    if bp.get("key"):
        notes.append(f"SCMDB 制造页（请核对版本）：https://scmdb.net/?page=fab&fab={quote(bp['key'], safe='')}")
    sections.append(dict(kind="text", title="制造说明", paragraphs=notes))
    return dict(title=f"{title} · 制造 {count} 件", subtitle="材料清单与品质预览",
                sections=sections, source=f"{recipe.source} · {recipe.version}")
