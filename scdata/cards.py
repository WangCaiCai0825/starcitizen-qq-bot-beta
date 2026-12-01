"""图片卡片：把查询结果整理成模板变量，用 Jinja2 渲染成 HTML（截图由调用方负责）。"""

import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from .formatters import _zh, num
from .places import place_zh

TEMPLATE_DIR = Path(__file__).parent / "templates"
_env = Environment(loader=FileSystemLoader(TEMPLATE_DIR), autoescape=select_autoescape(["html"]))

# 进度条和同尺寸平均值比较：平均值画在条的一半处，超过两倍平均值就画满
_BARS = (
    ("scm", "巡航速度", "m/s"),
    ("max", "最大速度", "m/s"),
    ("cargo", "货舱", "SCU"),
    ("health", "船体", "HP"),
    ("shield", "护盾", "HP"),
    ("quantum", "量子速度", "km/s"),
)


# Wiki 没有给出中文翻译的常见标签
_TAG_ZH = {
    "capital": "主力舰",
    "large": "大型",
    "medium": "中型",
    "small": "小型",
    "vehicle": "载具",
    "snub": "子船",
    "Multi-Role": "多用途",
    "Transporter": "运输",
    "Competition": "竞速",
    "Ground": "地面",
    "Support": "支援",
    "Industrial": "工业",
}

# 舰船矩阵的定位只有机翻的中文，常见的按英文直接给译名
_FOCUS_ZH = {
    "Multi-Role": "多用途",
    "Light Carrier": "轻型航母",
    "Carrier": "航母",
    "Heavy Freight": "重型货运",
    "Medium Freight": "中型货运",
    "Light Freight": "轻型货运",
    "Exploration": "探索",
    "Expedition": "远征",
    "Mining": "采矿",
    "Salvage": "打捞",
    "Refinery": "精炼",
    "Construction": "建造",
    "Medical": "医疗",
    "Reporting": "新闻报道",
    "Data": "数据",
    "Racing": "竞速",
    "Destroyer": "驱逐舰",
    "Battlecruiser": "战列巡洋舰",
    "Frigate": "护卫舰",
    "Corvette": "轻型护卫舰",
    "Gunship": "炮艇",
    "Dropship": "运兵船",
    "Heavy Fighter": "重型战斗机",
    "Starter": "新手",
    "Touring": "观光",
    "Luxury": "豪华",
    "Passenger": "客运",
    "Modular": "模块化",
}


def _matrix_tag(field: Any) -> str | None:
    if isinstance(field, dict):
        en = field.get("en_EN")
        return _FOCUS_ZH.get(en) or _TAG_ZH.get(en) or _TAG_ZH.get(_zh(field), _zh(field))
    return _TAG_ZH.get(field, field)


def rank_compare(value: float, others: list[float]) -> dict[str, Any]:
    """在同级里排名（越大越好）：others 不含自己。进度条按排名画，第 1 名最长。"""
    rank = 1 + sum(1 for x in others if x > value)
    total = len(others) + 1
    level = "high" if rank <= total / 3 else "low" if rank > total * 2 / 3 else "mid"
    return {
        "width": round((total - rank + 1) / total * 100, 1),
        "level": level,
        "compare": f"同尺寸第 {rank}/{total}",
    }


def _bar(key: str, label: str, unit: str, value: float | None, others: list[float]) -> dict[str, Any]:
    shown = (value or 0) / 1000 if key == "quantum" else (value or 0)
    if not value or not others:
        return {"label": label, "value": f"{num(shown)} {unit}" if value else "-", "width": 0, "level": "none"}
    return {"label": label, "value": f"{num(shown)} {unit}", **rank_compare(value, others)}


def _places(rows: list[dict[str, Any]] | None, price_key: str, limit: int = 3) -> list[dict[str, str]]:
    rows = sorted((r for r in rows or [] if r.get(price_key)), key=lambda r: r[price_key])
    places = []
    for r in rows[:limit]:
        loc = r.get("starmap_location") or {}
        places.append(
            {
                "price": num(r[price_key]),
                "terminal": place_zh(r.get("terminal_name")) or "-",
                "where": " · ".join(place_zh(x) for x in (loc.get("star_system_name"), loc.get("name")) if x),
            }
        )
    return places


_GROUP_ORDER = (
    "pilot", "remote_slave", "manned_slave", "remote_slave_co", "manned_slave_co",
    "remote_slave_bridge", "manned_slave_bridge", "manned", "remote", "pdc", "missile", "missile_ground", "torpedo",
)
_GROUP_NAMES = {
    "pilot": "主驾驶控制",
    "remote_slave": "遥控炮塔\n主驾驶可接管",
    "manned_slave": "载人炮塔\n主驾驶可接管",
    "remote_slave_co": "遥控炮塔\n副驾驶可接管",
    "manned_slave_co": "载人炮塔\n副驾驶可接管",
    "remote_slave_bridge": "遥控炮塔\n舰桥席位可接管",
    "manned_slave_bridge": "载人炮塔\n舰桥席位可接管",
    "manned": "载人炮塔",
    "remote": "遥控炮塔",
    "pdc": "自动防御炮",
    "missile": "导弹 · 主驾驶",
    "torpedo": "鱼雷",
    "missile_ground": "导弹",
}
_TOOL_TYPES = {"TractorBeam": "牵引光束", "WeaponMining": "采矿激光", "SalvageHead": "打捞头"}


def _port_group(category: str | None) -> str | None:
    """按挂点分类判断由谁操作；不是武器的挂点返回 None。"""
    c = (category or "").lower()
    if "missile" in c:
        return "missile"
    if "manned" in c:
        return "manned"
    if "remote" in c:
        return "remote"
    if "point defense" in c or "pdc" in c:
        return "pdc"
    if "turret" in c or "weapon" in c:
        return "pilot"
    return None


class ArmamentGroups:
    """一艘船的挂点 → 由谁操作。

    Wiki 数据里的 is_pilot_slaveable 只说明炮塔能被驾驶舱接管，没说是哪个座位，按船上的座位判断：
    有副驾驶座（北极星、卡拉克、星际枪骑兵……）归副驾驶；有舰桥席位（600i、890 跃动）归舰桥席位；
    只有主驾驶一个飞行座位的（救赎者、天蝎座……）才算主驾驶可接管。
    飞船的导弹架由主驾驶发射；多人船上的鱼雷架单独列出；地面载具的导弹不标操作者（一般是炮手）。
    """

    def __init__(self, v: dict[str, Any]) -> None:
        self.slaveable = {
            t.get("hardpoint_name")
            for turrets in (v.get("turrets") or {}).values()
            for t in turrets or []
            if t.get("is_pilot_slaveable")
        }
        seats = [
            (p.get("name") or "").lower()
            for p in v.get("ports") or []
            if "seat" in (p.get("name") or "").lower() and "access" not in (p.get("name") or "").lower()
        ]
        if any("copilot" in s or "co_pilot" in s for s in seats):
            self.slave_seat = "co"
        elif any("bridge" in s and "turret" not in s for s in seats):
            self.slave_seat = "bridge"
        else:
            self.slave_seat = ""
        self.multi_crew = ((v.get("crew") or {}).get("max") or 1) > 1
        # 没有 is_spaceship 字段的数据按飞船处理
        self.ground = v.get("is_spaceship") is False

    def of(self, port: dict[str, Any]) -> str | None:
        group = _port_group(port.get("category_label"))
        name = port.get("name") or ""
        if group in ("manned", "remote") and name in self.slaveable:
            return f"{group}_slave_{self.slave_seat}" if self.slave_seat else f"{group}_slave"
        if group == "missile":
            if self.ground:
                return "missile_ground"
            if self.multi_crew and "torpedo" in name.lower():
                return "torpedo"
        return group

    def handed_over_dps(self, v: dict[str, Any]) -> float:
        """被归到副驾驶 / 舰桥席位的可接管炮塔的 DPS（Wiki 的主驾驶 DPS 把它们也算进去了）。"""
        if not self.slave_seat:
            return 0.0
        total = 0.0
        for port in v.get("ports") or []:
            if port.get("name") not in self.slaveable:
                continue
            stack = [port]
            while stack:
                p = stack.pop()
                item = p.get("equipped_item") or {}
                if item.get("type") == "WeaponGun":
                    modes = (item.get("vehicle_weapon") or {}).get("modes") or [{}]
                    total += modes[0].get("damage_per_second") or 0
                stack.extend(p.get("ports") or item.get("ports") or [])
        return total


def pilot_dps(v: dict[str, Any]) -> tuple[float | None, bool]:
    """主驾驶 DPS 和是否做过调整（扣掉了归副驾驶 / 舰桥席位的炮塔）。没有主驾驶武器时返回 None。"""
    wiki = (v.get("weaponry") or {}).get("pilot_dps")
    handed = ArmamentGroups(v).handed_over_dps(v)
    if not wiki:
        return None, False
    if handed <= 0:
        return wiki, False
    left = wiki - handed
    return (left if left > 1 else None), True


def _equipped_weapons(port: dict[str, Any]) -> list[tuple[int, str, str]]:
    """递归找出挂点下实际装着的武器，返回 (尺寸, 英文名, 种类)。"""
    found = []
    item = port.get("equipped_item") or {}
    kind = item.get("type")
    if kind in ("WeaponGun", "Missile") or kind in _TOOL_TYPES:
        found.append((item.get("size") or 0, item.get("name") or "?", kind))
        return found
    for child in port.get("ports") or item.get("ports") or []:
        found += _equipped_weapons(child)
    return found


def vehicle_armament(v: dict[str, Any], zh_for_en: Callable[[str], str | None]) -> list[dict[str, Any]]:
    """按操作方式分组列出武器：几门、多大尺寸、什么型号。"""
    owners = ArmamentGroups(v)
    groups: dict[str, dict[str, Any]] = {}
    for port in v.get("ports") or []:
        group = owners.of(port)
        weapons = _equipped_weapons(port) if group else []
        if not weapons:
            continue
        g = groups.setdefault(group, {"weapons": Counter()})
        for size, name, kind in weapons:
            g["weapons"][(size, name, kind)] += 1

    result = []
    for key in _GROUP_ORDER:
        if key not in groups:
            continue
        g = groups[key]
        title = _GROUP_NAMES[key]
        lines = []
        for (size, name, kind), count in sorted(g["weapons"].items(), key=lambda x: (-x[0][0], x[0][1])):
            label = zh_for_en(name) or name
            if kind in _TOOL_TYPES and _TOOL_TYPES[kind] not in label:
                label = f"{label}（{_TOOL_TYPES[kind]}）"
            lines.append({"count": count, "size": size, "name": label})
        result.append({"title": title, "weapons": lines})
    return result


# 挂点分类 → 组件中文名，按卡片上的显示顺序
_COMPONENT_GROUPS = (
    ("Power Plants", "发电机"),
    ("Shields", "护盾"),
    ("Coolers", "冷却器"),
    ("Quantum Drives", "量子引擎"),
    ("Radars", "雷达"),
)
_COMPONENT_CLASS_ZH = {
    "Civilian": "民用",
    "Military": "军用",
    "Industrial": "工业",
    "Stealth": "隐身",
    "Competition": "竞赛",
}


# 没有正式名称的舰船专用组件（radr_rsi_s04_polaris 这种内部名）
_INTERNAL_NAME = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)+$", re.IGNORECASE)
_KIND_ZH = {
    "Radar": "雷达", "Shield": "护盾", "Cooler": "冷却器", "PowerPlant": "发电机",
    "QuantumDrive": "量子引擎", "LifeSupportGenerator": "维生系统",
}
_MAKER_SHORT = {"Roberts Space Industries": "RSI"}


def component_name(item: dict[str, Any], zh_for_en: Callable[[str], str | None]) -> str:
    """组件的显示名：优先中文名；只有内部名时拼成「厂商 S4 专用雷达」。"""
    name = item.get("name") or "?"
    if zh := zh_for_en(name):
        return zh
    if not _INTERNAL_NAME.match(name):
        return name
    maker = (item.get("manufacturer") or {}).get("name") or ""
    maker = _MAKER_SHORT.get(maker, maker if maker and maker != "Unknown" else "")
    kind = _KIND_ZH.get(item.get("type") or "", "组件")
    size = f"S{item['size']} " if item.get("size") is not None else ""
    return " ".join(x for x in (maker, f"{size}专用{kind}") if x)


def vehicle_components(v: dict[str, Any], zh_for_en: Callable[[str], str | None]) -> list[dict[str, Any]]:
    """出厂组件：每类几个、尺寸、型号、等级和类别。"""
    found: dict[str, Counter] = {}
    samples: dict[tuple, dict[str, Any]] = {}
    for port in v.get("ports") or []:
        category = port.get("category_label")
        item = port.get("equipped_item") or {}
        if category not in dict(_COMPONENT_GROUPS) or not item.get("name"):
            continue
        key = (item.get("size") or 0, item["name"], item.get("grade") or "", item.get("class") or "")
        found.setdefault(category, Counter())[key] += 1
        samples.setdefault(key, item)

    result = []
    for category, title in _COMPONENT_GROUPS:
        if category not in found:
            continue
        items = []
        for (size, name, grade, cls), count in sorted(found[category].items(), key=lambda x: (-x[0][0], x[0][1])):
            tags = [f"{grade} 级" if grade else "", _COMPONENT_CLASS_ZH.get(cls, cls)]
            items.append(
                {"count": count, "size": size, "name": component_name(samples[(size, name, grade, cls)], zh_for_en), "tags": " · ".join(t for t in tags if t)}
            )
        result.append({"title": title, "parts": items})
    return result


# 介绍开头的「制造商：/定位：」两行卡片上已经有了，去掉
_STORY_HEADER = ("制造商", "定位", "Manufacturer", "Focus", "Role")


def clean_story(text: str | None, headers: tuple[str, ...] = _STORY_HEADER) -> list[str]:
    """把介绍文字整理成段落列表，去掉开头那些「制造商：…」之类的规格行。"""
    paragraphs = []
    # Wiki 的介绍里换行有时是字面的「\n」两个字符
    for line in (text or "").replace("\\n", "\n").splitlines():
        line = line.strip()
        if not line or line.split("：", 1)[0].split(":", 1)[0].strip() in headers:
            continue
        paragraphs.append(line)
    return paragraphs


def ship_card_context(
    v: dict[str, Any],
    zh_name: str | None,
    peers: dict[int, dict[str, list[tuple[str, float]]]],
    zh_for_en: Callable[[str], str | None] = lambda _: None,
    story: str | None = None,
) -> dict[str, Any]:
    speed = v.get("speed") or {}
    stats = {
        "scm": speed.get("scm"),
        "max": speed.get("max"),
        "cargo": v.get("cargo_capacity"),
        "health": v.get("health"),
        "shield": (v.get("shield") or {}).get("hp") or v.get("shield_hp"),
        "quantum": (v.get("quantum") or {}).get("quantum_speed"),
    }
    # 同尺寸的其他船（按 slug 排除自己）
    same_size = peers.get(v.get("size_class") or 0, {})
    slug = v.get("slug")
    others = {k: [x for s, x in rows if not slug or s != slug] for k, rows in same_size.items()}
    crew = v.get("crew") or {}
    weapons = v.get("weaponry") or {}
    insurance = v.get("insurance") or {}
    images = v.get("images") or []
    version = v.get("version") or ""
    uex = v.get("uex_prices") or {}
    return {
        "zh_name": zh_name,
        "en_name": v.get("game_name") or v.get("name"),
        "manufacturer": (v.get("manufacturer") or {}).get("name"),
        "image": images[0].get("original_url") if images else None,
        "tags": [
            _TAG_ZH.get(t, t) for t in (_zh(v.get("size")), _zh(v.get("type")), *(_zh(f) for f in v.get("foci") or [])) if t
        ],
        "status": _zh(v.get("production_status")),
        "facts": [
            ("船员", f"{crew.get('min')}" if crew.get("min") == crew.get("max") else f"{crew.get('min')}-{crew.get('max')}"),
            ("货舱", f"{num(v.get('cargo_capacity'))} SCU"),
            ("官网", f"${num(v.get('msrp'))}" if v.get("msrp") else "-"),
            ("理赔", f"{insurance['claim_time']:.1f} 分钟" if insurance.get("claim_time") is not None else "-"),
        ],
        "bars": [_bar(k, label, unit, stats[k], others.get(k) or []) for k, label, unit in _BARS],
        "size_class": v.get("size_class"),
        "armament": vehicle_armament(v, zh_for_en),
        "components": vehicle_components(v, zh_for_en),
        "dps": [
            (label, num(value))
            for label, value in (("主驾驶 DPS", pilot_dps(v)[0]), ("炮塔 DPS", weapons.get("turret_dps")))
            if value
        ],
        "buy": _places(uex.get("purchase"), "price_buy"),
        "rent": _places(uex.get("rental"), "price_rent"),
        "version": version.rsplit(".", 1)[0] if "-" in version else version,
        "story": clean_story(story),
    }


_CONCEPT_STATUS = {"in-concept": "概念阶段", "in-production": "开发中"}


def _crew(crew: dict[str, Any]) -> str:
    low, high = crew.get("min"), crew.get("max")
    if not high:
        return "-"
    if not low or low == high:
        return f"{high}" if low == high else f"最多 {high}"
    return f"{low}-{high}"


# 官网舰船矩阵里武器和组件的英文名
_MATRIX_PART = {
    "laser": "激光炮", "ballistic": "实弹炮", "weapon": "武器", "pdt": "点防御炮塔", "torpedo": "鱼雷", "missile": "导弹",
    "missile rack": "导弹架", "power plant": "发电机", "shield generator": "护盾发生器", "cooler": "冷却器",
    "quantum drive": "量子引擎", "jump module": "跃迁模块", "radar": "雷达", "computer": "计算机", "fuel tank": "氢燃料罐",
    "quantum fuel tank": "量子燃料罐", "fuel intake": "燃料进气口", "main thruster": "主推进器", "retro thruster": "反推推进器",
    "maneuvering thruster": "姿态推进器", "tractor beam": "牵引光束", "mining laser": "采矿激光", "salvage head": "打捞头",
    "turret": "炮塔", "gun": "机炮", "cannon": "加农炮", "repeater": "连发炮", "scattergun": "霰弹炮",
}
_SIZE_CLASS = {"S": "小型", "M": "中型", "L": "大型", "C": "主力级", "V": "载具级"}
_WEAPON_GROUPS = [("weapons", "固定武器"), ("turrets", "炮塔"), ("missiles", "导弹 / 鱼雷"), ("utility_items", "功能设备")]
_PART_GROUPS = [("RSIModular", "power_plants"), ("RSIModular", "shield_generators"), ("RSIModular", "coolers"),
                ("RSIPropulsion", "quantum_drives"), ("RSIPropulsion", "jump_modules"), ("RSIAvionic", "radar"),
                ("RSIAvionic", "computers")]


def _part_name(raw: str) -> str:
    """「S12 Laser」「S8 Weapon」「S2 PDT」「Power Plant」→ 中文。"""
    text = re.sub(r"^S\d+\s+", "", str(raw or "")).strip()
    if text.upper().startswith("TBD"):
        # 官网还没定下来的写 TBD：「TBD」「TBD Missile」→「待定」「待定导弹」
        rest = text[3:].strip()
        return "待定" + (_MATRIX_PART.get(rest.lower(), rest) if rest else "")
    return _MATRIX_PART.get(text.lower(), text)


def _matrix_count(part: dict[str, Any]) -> int:
    try:
        return int(part.get("mounts") or 1)
    except (TypeError, ValueError):
        return 1


def matrix_armament(entry: dict[str, Any] | None) -> list[dict[str, Any]]:
    """官网舰船矩阵里公布的设计武器配置，按固定武器 / 炮塔 / 导弹分组。"""
    weapons = ((entry or {}).get("compiled") or {}).get("RSIWeapon") or {}
    groups = []
    for key, title in _WEAPON_GROUPS:
        rows = []
        for part in weapons.get(key) or []:
            size = str(part.get("size") or "-")
            per = int(part.get("quantity") or 1) if str(part.get("quantity") or "1").isdigit() else 1
            name = _part_name(part.get("name"))
            if key == "turrets":
                name = f"{name}炮塔" if not name.endswith("炮塔") else name
            rows.append({"count": _matrix_count(part), "size_label": f"S{size}" if size.isdigit() else "",
                         "name": name + (f"（每座 {per} 门）" if per > 1 else "")})
        if rows:
            groups.append({"title": title, "weapons": rows})
    return groups


def matrix_components(entry: dict[str, Any] | None) -> list[dict[str, Any]]:
    compiled = (entry or {}).get("compiled") or {}
    parts = []
    for group, key in _PART_GROUPS:
        for part in (compiled.get(group) or {}).get(key) or []:
            size = str(part.get("size") or "-")
            parts.append({"count": _matrix_count(part), "size_label": _SIZE_CLASS.get(size, size if size != "-" else ""),
                          "name": _part_name(part.get("name"))})
    return [{"title": "组件", "weapons": parts}] if parts else []


def concept_card_context(
    v: dict[str, Any],
    zh_name: str | None,
    story: str | None = None,
    loaner_names: list[str] | None = None,
    matrix: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """还没进游戏的概念船：官网舰船矩阵公布的规格、设计武器和组件（上线前可能调整），没有游戏内性能和售价。"""
    status = (v.get("production_status") or {}).get("en_EN")
    dims = v.get("dimension") or v.get("sizes") or {}
    size = [dims.get(k) for k in ("length", "width", "height")]
    m = matrix or {}
    mass = v.get("mass") or m.get("mass")
    scm, top = m.get("scm_speed"), m.get("afterburner_speed")
    note = _zh(v.get("production_note"))
    facts = [
        ("船员", _crew(v.get("crew") or {})),
        ("货舱", f"{num(v.get('cargo_capacity'))} SCU" if v.get("cargo_capacity") else "-"),
        ("尺寸（米）", "×".join(num(x) for x in size) if all(size) else "-"),
        ("官网", f"${num(v.get('msrp'))}" if v.get("msrp") else "暂未开售"),
        ("质量", f"{num(float(mass) / 1000)} 吨" if mass else "-"),
        ("战斗 / 最大速度", f"{num(scm)} / {num(top)} m/s" if scm and top else "-"),
        ("开发进度", note if note and note not in ("无", "None") else "-"),
    ]
    return {
        "concept": True,
        "zh_name": zh_name,
        "en_name": v.get("name"),
        "manufacturer": (v.get("manufacturer") or {}).get("name"),
        "tags": [t for t in (_matrix_tag(f) for f in (v.get("size"), v.get("type"), *(v.get("foci") or []))) if t],
        "status": _CONCEPT_STATUS.get(status, _zh(v.get("production_status"))),
        # 官网没公布的规格不占格子（前四项一直显示）
        "facts": facts[:4] + [f for f in facts[4:] if f[1] != "-"],
        "concept_armament": matrix_armament(matrix),
        "concept_components": matrix_components(matrix),
        "loaners": loaner_names or [],
        "story": clean_story(story),
    }


def npc_card_context(v: dict[str, Any]) -> dict[str, Any]:
    """NPC 舰船（data/npc_ships.yaml）：玩家买不到，只有维基上的规格和介绍。"""
    size = v.get("size") or []
    speed = v.get("speed") or []
    facts = [
        ("船员", f"约 {num(v['crew'])}" if v.get("crew") else "-"),
        ("尺寸（米）", "×".join(num(x) for x in size) if size else "-"),
        ("战斗 / 最大速度", f"{num(speed[0])} / {num(speed[1])} m/s" if len(speed) == 2 else "-"),
    ]
    # 维基上没有的规格不占格子
    facts = [f for f in facts if f[1] != "-"]
    return {
        "concept": True,
        "npc": True,
        "zh_name": v.get("zh"),
        "en_name": v.get("name"),
        "manufacturer": v.get("manufacturer"),
        "tags": list(v.get("tags") or []),
        "status": "NPC 舰船",
        "seen": v.get("seen"),
        "facts": facts,
        "loaners": [],
        "story": clean_story(v.get("story")),
    }


def render_ship_card(context: dict[str, Any]) -> str:
    return _env.get_template("ship.html").render(**context)


def render_help_card(
    sections: list[tuple[str, list[tuple[str, str]]]], tips: list[str], brand: dict[str, Any] | None = None,
    *, generated_at: str | None = None,
) -> str:
    return _env.get_template("help.html").render(sections=sections, tips=tips, brand=brand, generated_at=generated_at)


def render_catalog_card(
    title: str,
    group_label: str | None,
    stat_labels: list[str],
    rows: list[dict[str, Any]],
    total: int | None = None,
    page: int = 1,
    pages: int = 1,
    generated_at: str | None = None,
    tag_label: str = "等级",
    command: str = "",
    order_note: str | None = None,
    brand: dict[str, Any] | None = None,
) -> str:
    # 按行的原有顺序分组（Jinja 的 groupby 会按名称重新排序，S10 会排到 S2 前面）
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(row["group"], []).append(row)
    return _env.get_template("list.html").render(
        title=title,
        group_label=group_label,
        stat_labels=stat_labels,
        groups=list(groups.items()),
        total=total if total is not None else len(rows),
        page=page,
        pages=pages,
        generated_at=generated_at,
        tag_label=tag_label,
        command=command,
        order_note=order_note or f"同组内按{stat_labels[0]}从高到低" if stat_labels else "",
        brand=brand,
    )


def render_item_card(context: dict[str, Any]) -> str:
    return _env.get_template("item.html").render(**context)
