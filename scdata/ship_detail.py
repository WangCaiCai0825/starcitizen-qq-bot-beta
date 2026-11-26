"""舰船详细卡片（/船 xxx 详细）：在普通卡片之外，列出价格获取、基本信息、详细武器、防护、
飞行性能、详细组件、信号与系统、货舱。内容很长，分成两张图（战斗篇 / 系统篇）。

这里只整理模板变量，不访问网络；配图和借用船中文名由调用方传入。
"""

import math
from collections import Counter
from collections.abc import Callable
from typing import Any

from markupsafe import Markup

from .cards import _GROUP_NAMES, _GROUP_ORDER, _TAG_ZH, _TOOL_TYPES, ArmamentGroups, _env, _places, clean_story, component_name, pilot_dps
from .formatters import _zh, num
from .item_cards import _CLASS_ZH, facts_for

ZhForEn = Callable[[str], str | None]

_DAMAGE_TYPES = (
    ("physical", "物理"),
    ("energy", "能量"),
    ("distortion", "畸变"),
    ("thermal", "热能"),
    ("biochemical", "生化"),
    ("stun", "眩晕"),
)
_SYSTEM_ZH = {
    "Radar": "雷达",
    "Cooler": "冷却器",
    "WeaponGun": "武器",
    "PowerPlant": "发电机",
    "QuantumDrive": "量子引擎",
    "Shield": "护盾",
    "LifeSupportGenerator": "维生系统",
    "FlightController": "飞控",
    "WeaponMining": "采矿头",
    "TractorBeam": "牵引光束",
    "SalvageHead": "打捞头",
}
# 详细组件：挂点分类 → 中文名，按显示顺序
_DETAIL_COMPONENTS = (
    ("Power Plants", "发电机"),
    ("Shields", "护盾"),
    ("Coolers", "冷却器"),
    ("Quantum Drives", "量子引擎"),
    ("Radars", "雷达"),
    ("Life Support", "维生系统"),
)
_FACE_ZH = {"Quadrant": "四面", "Bubble": "全向", "FrontBack": "前后两面"}
# 组件一行里最多显示几项属性
_COMPONENT_STATS = 3
_WEAPON_TYPES = {"WeaponGun", "Missile"} | set(_TOOL_TYPES)


def _walk(ports: list[dict[str, Any]]):
    """深度优先遍历挂点，产出 (顶层挂点, 挂点, 装着的物品)。"""
    for top in ports:
        stack = [top]
        while stack:
            port = stack.pop()
            item = port.get("equipped_item") or {}
            yield top, port, item
            stack.extend(reversed(port.get("ports") or item.get("ports") or []))


def _pct_change(multiplier: float | None) -> tuple[str, str]:
    """伤害倍率 0.75 →（「-25%」，「good」）；1 → 「0%」；1.08 → 「+8%」（受到更多伤害）。"""
    if multiplier is None:
        return "-", ""
    change = round((multiplier - 1) * 100)
    if change == 0:
        return "0%", ""
    return (f"{change:+d}%", "good" if change < 0 else "bad")


def _range(r: dict[str, Any] | None) -> str:
    if not r:
        return "-"
    low, high = r.get("minimum"), r.get("maximum")
    if low is None and high is None:
        return "-"
    if low == high or low is None:
        return f"{(high or 0) * 100:.0f}%"
    return f"{low * 100:.0f}~{high * 100:.0f}%"


def _stat_text(item: dict[str, Any], limit: int) -> str:
    parts = []
    for fact in facts_for(item):
        value = fact.value(item)
        if value in (None, "", 0):
            continue
        parts.append(f"{fact.label} {fact.show(value)}")
        if len(parts) >= limit:
            break
    return " · ".join(parts)


def _tags(item: dict[str, Any]) -> str:
    grade = f"{item['grade']} 级" if item.get("grade") else ""
    cls = _CLASS_ZH.get(item.get("class") or "", item.get("class") or "")
    return " · ".join(t for t in (grade, cls) if t)


# ---------- 战斗篇 ----------

def detailed_armament(v: dict[str, Any], zh_for_en: ZhForEn) -> list[dict[str, Any]]:
    """按操作方式分组的武器，每种武器带上 DPS、单发伤害、射程等。"""
    owners = ArmamentGroups(v)
    groups: dict[str, Counter] = {}
    samples: dict[tuple, dict[str, Any]] = {}
    for top, port, item in _walk(v.get("ports") or []):
        if item.get("type") not in _WEAPON_TYPES:
            continue
        group = owners.of(top)
        if group is None:
            continue
        key = (item.get("size") or 0, item.get("name") or "?", item.get("type"))
        groups.setdefault(group, Counter())[key] += 1
        samples.setdefault(key, item)

    result = []
    for group in _GROUP_ORDER:
        if group not in groups:
            continue
        lines = []
        for key, count in sorted(groups[group].items(), key=lambda x: (-x[0][0], x[0][1])):
            size, name, kind = key
            label = zh_for_en(name) or name
            if kind in _TOOL_TYPES and _TOOL_TYPES[kind] not in label:
                label = f"{label}（{_TOOL_TYPES[kind]}）"
            lines.append({"count": count, "size": size, "name": label, "stats": _stat_text(samples[key], 4)})
        result.append({"title": _GROUP_NAMES[group], "weapons": lines})
    return result


def _countermeasures(v: dict[str, Any], zh_for_en: ZhForEn) -> str | None:
    found: Counter = Counter()
    for _, _, item in _walk(v.get("ports") or []):
        if item.get("type") == "WeaponDefensive":
            name = item.get("name") or "?"
            low = name.casefold()
            kind = (
                "干扰弹" if "flare" in low else "噪声弹" if "chaff" in low or "noise" in low
                else "诱饵弹" if "decoy" in low else "反制"
            )
            ammo = (item.get("vehicle_weapon") or {}).get("capacity") or (item.get("ammunition") or {}).get("capacity")
            found[(kind, ammo)] += 1
    if not found:
        return None
    return "、".join(f"{kind} ×{count}" + (f"（每个 {num(ammo)} 发）" if ammo else "") for (kind, ammo), count in found.items())


def _weapon_summary(v: dict[str, Any], zh_for_en: ZhForEn) -> list[tuple[str, str]]:
    w = v.get("weaponry") or {}
    snap = v.get("weapon_snapshot") or {}
    burst, adjusted = pilot_dps(v)
    if burst is None:
        pilot_row, alpha_row = "-", "-"
    elif adjusted:
        # 可接管炮塔归副驾驶 / 舰桥席位，扣掉以后只知道爆发 DPS
        pilot_row, alpha_row = f"{num(burst)} / -", "-"
    else:
        pilot_row = f"{num(burst)} / {num(w.get('pilot_sustained_dps'))}"
        alpha_row = num(w.get("pilot_alpha")) if w.get("pilot_alpha") else "-"
    rows = [
        ("主驾驶 DPS（爆发 / 持续）", pilot_row),
        ("主驾驶单次齐射", alpha_row),
        ("炮塔 DPS（爆发 / 持续）", f"{num(w.get('turret_dps'))} / {num(w.get('turret_sustained_dps'))}" if w.get("turret_dps") else "-"),
        ("炮塔单次齐射", num(w.get("turret_alpha")) if w.get("turret_alpha") else "-"),
        ("导弹", f"{num(snap.get('missile_count') or (w.get('missiles') or {}).get('count'))} 枚 · 总伤害 {num(w.get('total_missile_damage'))}"
         if w.get("total_missile_damage") else "-"),
        ("炮塔数量", f"载人 {snap.get('turrets_manned_count') or 0} · 遥控 {snap.get('turrets_remote_count') or 0}"),
        ("反制措施", _countermeasures(v, zh_for_en) or "-"),
    ]
    return [r for r in rows if r[1] != "-" or r[0] in ("主驾驶 DPS（爆发 / 持续）",)]


def defense(v: dict[str, Any]) -> dict[str, Any]:
    shield = v.get("shield") or {}
    armor = v.get("armor") or {}
    resistance = shield.get("resistance") or {}
    absorption = shield.get("absorption") or {}
    armor_rows = []
    for key, label in _DAMAGE_TYPES[:3]:
        text, level = _pct_change(armor.get(f"damage_{key}"))
        armor_rows.append({"label": label, "value": text, "level": level})
    pen = v.get("penetration_multiplier") or {}
    return {
        "shield": [
            ("护盾值", f"{num(shield.get('hp') or v.get('shield_hp'))} HP" if (shield.get("hp") or v.get("shield_hp")) else "-"),
            ("回复速度", f"{num(shield.get('regeneration'))} HP/s" if shield.get("regeneration") else "-"),
            ("满充时间", f"{num(shield.get('regeneration_time'), 1)} s" if shield.get("regeneration_time") else "-"),
            ("护盾面", _FACE_ZH.get(shield.get("face_type") or v.get("shield_face_type") or "", shield.get("face_type") or "-")),
        ],
        "shield_table": [
            {"label": label, "absorption": _range(absorption.get(key)), "resistance": _range(resistance.get(key))}
            for key, label in _DAMAGE_TYPES
            if absorption.get(key) or resistance.get(key)
        ],
        "armor_hp": armor.get("health"),
        "armor": armor_rows,
        "penetration": [
            (label, f"{value * 100:.0f}%")
            for label, value in (("保险丝受伤", pen.get("fuse")), ("组件受伤", pen.get("components")))
            if isinstance(value, (int, float))
        ],
    }


# ---------- 系统篇 ----------

def flight(v: dict[str, Any]) -> dict[str, Any]:
    s = v.get("speed") or {}
    a = v.get("agility") or {}
    ab = v.get("afterburner") or {}
    q = v.get("quantum") or {}
    fuel = v.get("fuel") or {}

    def ms(x: Any) -> str:
        return f"{num(x)} m/s" if x else "-"

    def sec(x: Any) -> str:
        return f"{num(x, 1)} s" if x else "-"

    def turn(base: Any, boosted: Any) -> str:
        if not base:
            return "-"
        return f"{num(base)}°/s" + (f"（加力 {num(boosted)}）" if boosted and boosted != base else "")

    gm = (q.get("quantum_range") or 0) / 1e9
    return {
        "speed": [
            ("SCM 巡航", ms(s.get("scm"))),
            ("NAV 最大", ms(s.get("max"))),
            ("加力前进", ms(s.get("boost_forward"))),
            ("加力后退", ms(s.get("boost_backward"))),
            ("0 → SCM", sec(s.get("zero_to_scm"))),
            ("0 → NAV", sec(s.get("zero_to_max"))),
            ("SCM → 0", sec(s.get("scm_to_zero"))),
            ("NAV → 0", sec(s.get("max_to_zero"))),
        ],
        "agility": [
            ("俯仰", turn(a.get("pitch"), a.get("pitch_boosted"))),
            ("偏航", turn(a.get("yaw"), a.get("yaw_boosted"))),
            ("滚转", turn(a.get("roll"), a.get("roll_boosted"))),
            ("加力电容", f"{num(ab.get('capacitor'))}，{num(ab.get('regen_time'), 1)} s 充满" if ab.get("capacitor") else "-"),
        ],
        "fuel": [
            ("氢燃料", f"{num(fuel.get('capacity'), 1)} SCU" if fuel.get("capacity") else "-"),
            ("量子燃料", f"{num(q.get('quantum_fuel_capacity'), 1)} SCU" if q.get("quantum_fuel_capacity") else "-"),
            ("量子速度", f"{num((q.get('quantum_speed') or 0) / 1000)} km/s" if q.get("quantum_speed") else "-"),
            ("量子充能", sec(q.get("quantum_spool_time"))),
            ("量子航程", f"{num(gm, 1)} Gm" if gm else "-"),
            ("跨星球参考", f"奥利瑟港 → 弧光星 {num(q.get('port_olisar_to_arccorp_time'))} s"
             if q.get("port_olisar_to_arccorp_time") else "-"),
        ],
    }


def detailed_components(v: dict[str, Any], zh_for_en: ZhForEn) -> list[dict[str, Any]]:
    found: dict[str, Counter] = {}
    samples: dict[tuple, dict[str, Any]] = {}
    for _, port, item in _walk(v.get("ports") or []):
        category = port.get("category_label")
        if category not in dict(_DETAIL_COMPONENTS) or not item.get("name"):
            continue
        key = (item.get("size") or 0, item["name"], item.get("grade") or "", item.get("class") or "")
        found.setdefault(category, Counter())[key] += 1
        samples.setdefault(key, item)
    result = []
    for category, title in _DETAIL_COMPONENTS:
        for key, count in sorted((found.get(category) or {}).items(), key=lambda x: (-x[0][0], x[0][1])):
            item = samples[key]
            result.append({
                "title": title,
                "count": count,
                "size": key[0],
                "name": component_name(item, zh_for_en),
                "tags": _tags(item),
                "stats": _stat_text(item, _COMPONENT_STATS),
            })
    return result


def signatures(v: dict[str, Any]) -> dict[str, Any]:
    e = v.get("emission") or {}
    cs = v.get("cross_section") or {}
    sig = v.get("signature") or {}
    groups = sig.get("em_groups_shields") or sig.get("em_groups_quantum") or {}
    top = max(groups.values(), default=0)
    em_bars = [
        {"label": _SYSTEM_ZH.get(k, k), "value": num(val), "width": round(val / top * 100, 1) if top else 0}
        for k, val in sorted(groups.items(), key=lambda kv: -kv[1])
    ]
    power = v.get("power") or {}
    cooling = v.get("cooling") or {}
    # 耗电的统计口径和发电量不一致（会出现「用 54 / 发 27」），只显示发电量；冷却的口径一致，可以画占用条
    systems = []
    if cooling.get("generation_segments") and cooling.get("used_segments_shields"):
        systems.append(("冷却", cooling["used_segments_shields"], cooling["generation_segments"]))
    return {
        "facts": [
            ("红外信号", num(e.get("ir")) if e.get("ir") else "-"),
            ("电磁（待机 / 最大）", f"{num(e.get('em_idle'))} / {num(e.get('em_max'))}" if e.get("em_max") else "-"),
            ("横截面", "×".join(num(cs.get(k)) for k in ("length", "width", "height")) if cs else "-"),
            ("发电量", f"{num(power['generation_segments'])} 段" if power.get("generation_segments") else "-"),
            ("冷却量", f"{num(cooling['generation_segments'])} 段" if cooling.get("generation_segments") else "-"),
        ],
        "em_bars": em_bars,
        "systems": [
            {"label": label, "used": num(used), "total": num(total),
             "width": round(min((used or 0) / total, 1) * 100, 1), "over": (used or 0) > total}
            for label, used, total in systems
        ],
    }


SCU_METERS = 1.25
_COS30, _SIN30 = math.cos(math.pi / 6), 0.5
# 立体货舱图：最大的格子画多大（像素），最小的格子至少多大，每个方向最多画几条格线
ISO_MAX_PX, ISO_MIN_PX, ISO_MAX_LINES = 190, 56, 16


def _cells(meters: float | None) -> int:
    return max(1, round((meters or 0) / SCU_METERS))


def _iso_extent(nx: int, ny: int, nz: int) -> tuple[float, float]:
    """一个 nx×ny×nz 的箱子画成等轴测图后的宽和高（以 1 SCU 为单位）。"""
    return (nx + ny) * _COS30, (nx + ny) * _SIN30 + nz


def iso_box_svg(nx: int, ny: int, nz: int, scale: float) -> str:
    """把货舱格子画成等轴测立体图：顶面、左面、右面三个面，面上画出 1 SCU 的格线。
    x 是宽（往右下）、y 是长（往左下）、z 是高（往上）；格子太多时隔几格画一条线。"""
    w, h = _iso_extent(nx, ny, nz)
    pad = 2

    def xy(x: float, y: float, z: float) -> tuple[float, float]:
        return ((x - y + ny) * _COS30 * scale + pad, ((x + y) * _SIN30 - z + nz) * scale + pad)

    def pt(x: float, y: float, z: float) -> str:
        return "{:.1f},{:.1f}".format(*xy(x, y, z))

    def face(points: list[tuple[float, float, float]], fill: str) -> str:
        return f'<polygon points="{" ".join(pt(*p) for p in points)}" fill="{fill}"/>'

    def lines(count: int, start: Callable[[int], tuple], end: Callable[[int], tuple]) -> str:
        step = max(1, math.ceil(count / ISO_MAX_LINES))
        out = []
        for i in range(step, count, step):
            (x1, y1), (x2, y2) = xy(*start(i)), xy(*end(i))
            out.append(f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}"/>')
        return "".join(out)

    top = face([(0, 0, nz), (nx, 0, nz), (nx, ny, nz), (0, ny, nz)], "rgba(92,200,255,.30)")
    right = face([(nx, 0, 0), (nx, ny, 0), (nx, ny, nz), (nx, 0, nz)], "rgba(92,200,255,.12)")
    left = face([(0, ny, 0), (nx, ny, 0), (nx, ny, nz), (0, ny, nz)], "rgba(92,200,255,.20)")
    grid = (
        # 顶面：沿宽、沿长的线
        lines(nx, lambda i: (i, 0, nz), lambda i: (i, ny, nz)) + lines(ny, lambda i: (0, i, nz), lambda i: (nx, i, nz))
        # 右面（x = nx）：沿长、沿高
        + lines(ny, lambda i: (nx, i, 0), lambda i: (nx, i, nz)) + lines(nz, lambda i: (nx, 0, i), lambda i: (nx, ny, i))
        # 左面（y = ny）：沿宽、沿高
        + lines(nx, lambda i: (i, ny, 0), lambda i: (i, ny, nz)) + lines(nz, lambda i: (0, ny, i), lambda i: (nx, ny, i))
    )
    edges = "".join(
        f'<polyline points="{" ".join(pt(*p) for p in path)}"/>'
        for path in (
            [(0, ny, 0), (nx, ny, 0), (nx, 0, 0)],
            [(0, ny, 0), (0, ny, nz), (0, 0, nz), (nx, 0, nz), (nx, 0, 0)],
            [(0, ny, nz), (nx, ny, nz), (nx, 0, nz)],
            [(nx, ny, nz), (nx, ny, 0)],
        )
    )
    return (f'<svg class="iso" width="{w * scale + pad * 2:.0f}" height="{h * scale + pad * 2:.0f}" xmlns="http://www.w3.org/2000/svg">'
            f'{top}{right}{left}<g stroke="rgba(92,200,255,.35)" stroke-width="1">{grid}</g>'
            f'<g fill="none" stroke="#5cc8ff" stroke-width="1.6" stroke-linejoin="round">{edges}</g></svg>')


def _iso_scale(sizes: list[tuple[int, int, int]]) -> float:
    """所有格子用同一个比例（看得出大小差别）：最大的格子画到 ISO_MAX_PX。"""
    biggest = max(max(_iso_extent(*s)) for s in sizes)
    return ISO_MAX_PX / biggest


def cargo(v: dict[str, Any]) -> dict[str, Any]:
    # 一模一样的格子（容量、尺寸、最大箱、内外都相同）合成一个，标「×N」
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for g in v.get("cargo_grids") or []:
        if g.get("scu"):
            key = tuple(g.get(k) for k in ("scu", "width", "length", "height", "max_scu_box", "external"))
            groups.setdefault(key, []).append(g)
    grids = sorted((same[0] for same in groups.values()), key=lambda g: -(g.get("scu") or 0))
    counts = [len(groups[tuple(g.get(k) for k in ("scu", "width", "length", "height", "max_scu_box", "external"))]) for g in grids]
    sizes = [(_cells(g.get("width")), _cells(g.get("length")), _cells(g.get("height")))
             if all(g.get(k) for k in ("width", "length", "height")) else None for g in grids]
    scale = _iso_scale([s for s in sizes if s]) if any(sizes) else 0
    # 太小的格子单独放大到能看清（会标出尺寸，不影响读数）
    svgs = [Markup(iso_box_svg(*s, max(scale, ISO_MIN_PX / max(_iso_extent(*s))))) if s else None for s in sizes]
    storage = v.get("weapon_storage") or {}
    inventory = v.get("vehicle_inventory")
    return {
        "total": v.get("cargo_capacity"),
        "grids": [
            {"scu": num(g["scu"]), "box": num(g.get("max_scu_box")) if g.get("max_scu_box") else None,
             "dims": "×".join(num(g.get(k), 2).rstrip("0").rstrip(".") for k in ("width", "length", "height") if g.get(k)),
             "external": g.get("external"), "svg": svg, "cells": "×".join(map(str, s)) if s else None, "count": n}
            for g, s, svg, n in zip(grids, sizes, svgs, counts)
        ],
        "extra": [
            x for x in (
                ("个人储物", f"{num(inventory / 1e6, 2).rstrip('0').rstrip('.')} SCU") if inventory else None,
                ("武器柜", f"{storage.get('lockers')} 个（步枪位 {storage.get('slots_rifle') or 0}、手枪位 {storage.get('slots_pistol') or 0}）")
                if storage.get("lockers") else None,
            ) if x
        ],
    }


# ---------- 价格、基本信息 ----------

def acquisition(v: dict[str, Any], loaners: list[str]) -> dict[str, Any]:
    curated = v.get("curated_data") or {}
    insurance = v.get("insurance") or {}
    uex = v.get("uex_prices") or {}
    prices = [
        ("官网价格", f"${num(v['msrp'])}" if v.get("msrp") else "-"),
        ("原始众筹价", f"${num(curated['original_pledge_price'])}" if curated.get("original_pledge_price") else "-"),
        ("战争债券价", f"${num(v.get('warbond_price') or curated.get('original_warbond_price'))}"
         if (v.get("warbond_price") or curated.get("original_warbond_price")) else "-"),
        ("官网销售", curated.get("pledge_availability") and _AVAILABILITY.get(curated["pledge_availability"], curated["pledge_availability"]) or "-"),
    ]
    return {
        "prices": prices,
        "buy": _places(uex.get("purchase"), "price_buy"),
        "rent": _places(uex.get("rental"), "price_rent"),
        "loaners": loaners,
        "insurance": [
            ("理赔时间", f"{num(insurance['claim_time'], 1)} 分钟" if insurance.get("claim_time") is not None else "-"),
            ("加急时间", f"{num(insurance['expedite_time'], 1)} 分钟" if insurance.get("expedite_time") is not None else "-"),
            ("加急费用", f"{num(insurance['expedite_cost'])} aUEC" if insurance.get("expedite_cost") else "-"),
        ],
    }


_AVAILABILITY = {
    "Quantity-limited sales": "限量销售",
    "Limited sales": "限时销售",
    "Always available": "常驻销售",
    "Not available": "暂停销售",
}


def basics(v: dict[str, Any]) -> list[tuple[str, str]]:
    crew = v.get("crew") or {}
    seats = v.get("seating") or {}
    dims = v.get("dimension") or v.get("sizes") or {}
    curated = v.get("curated_data") or {}
    medical = seats.get("medical_beds") or {}
    crew_text = f"{crew.get('min')}" if crew.get("min") == crew.get("max") else f"{crew.get('min')}-{crew.get('max')}"
    mass = v.get("mass_total") or v.get("mass")
    rows = [
        ("船员", f"{crew_text} 人" if crew.get("max") else "-"),
        ("岗位 / 折叠座", f"{seats.get('crew_stations') or 0} / {seats.get('jump_seats') or 0}" if seats else "-"),
        ("床位", f"{seats['beds']} 张" if seats.get("beds") else "-"),
        ("医疗床", "、".join(f"{tier} ×{n}" for tier, n in medical.items()) if medical else "-"),
        ("尺寸（米）", "×".join(num(dims.get(k)) for k in ("length", "width", "height")) if dims.get("length") else "-"),
        ("质量", f"{num(mass / 1000)} 吨" if mass else "-"),
        ("加入游戏", curated.get("added_in_version") or "-"),
        ("概念发布", curated.get("concept_date") or "-"),
    ]
    return rows


# ---------- 汇总 ----------

def ship_detail_context(
    v: dict[str, Any],
    zh_name: str | None,
    zh_for_en: ZhForEn = lambda _: None,
    story: str | None = None,
    loaners: list[str] | None = None,
) -> dict[str, Any]:
    armor = v.get("armor") or {}
    shield_hp = (v.get("shield") or {}).get("hp") or v.get("shield_hp")
    version = v.get("version") or ""
    return {
        "zh_name": zh_name,
        "en_name": v.get("game_name") or v.get("name"),
        "manufacturer": (v.get("manufacturer") or {}).get("name"),
        "role": _TAG_ZH.get(_zh(v.get("type")) or "", _zh(v.get("type"))),
        "size_class": v.get("size_class"),
        "hp_bar": [
            ("船体", v.get("health")),
            ("装甲", armor.get("health")),
            ("护盾", shield_hp),
        ],
        "acquisition": acquisition(v, loaners or []),
        "basics": basics(v),
        "armament": detailed_armament(v, zh_for_en),
        "weapon_summary": _weapon_summary(v, zh_for_en),
        "defense": defense(v),
        "flight": flight(v),
        "components": detailed_components(v, zh_for_en),
        "signatures": signatures(v),
        "cargo": cargo(v),
        "story": clean_story(story),
        "version": version.rsplit(".", 1)[0] if "-" in version else version,
    }


def render_ship_detail(context: dict[str, Any], part: int) -> str:
    """part 1：战斗篇（价格、基本信息、武器、防护）；part 2：系统篇（飞行、组件、信号、货舱、背景）。"""
    return _env.get_template("ship_detail.html").render(part=part, **context)
