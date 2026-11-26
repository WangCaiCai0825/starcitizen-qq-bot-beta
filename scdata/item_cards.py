"""物品卡片：按类型挑选要展示的属性，关键属性在同类型同尺寸物品里排名。"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .cards import clean_story, rank_compare
from .catalog import attachment_effect, personal_damage, personal_dps, select_items
from .formatters import _ITEM_KINDS, num
from .places import place_zh


def _get(item: dict[str, Any], path: str) -> Any:
    value: Any = item
    for key in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _consumption(item: dict[str, Any], resource: str) -> Any:
    for state in (item.get("resource_network") or {}).get("states") or []:
        if state.get("name") == "Online":
            for delta in state.get("deltas") or []:
                if delta.get("type") == "Consumption" and delta.get("resource") == resource and delta.get("rate"):
                    return delta["rate"]
    return None


def _pct(v: Any) -> str:
    return f"{v * 100:.0f}%" if isinstance(v, (int, float)) else "-"


def _n(digits: int = 0, unit: str = "") -> Callable[[Any], str]:
    return lambda v: f"{num(v, digits)}{unit}" if isinstance(v, (int, float)) else (str(v) if v else "-")


def _text(v: Any) -> str:
    return str(v) if v not in (None, "") else "-"


@dataclass(frozen=True)
class Fact:
    label: str
    value: Callable[[dict[str, Any]], Any]
    show: Callable[[Any], str]
    # True：画进度条，在同类型同尺寸物品里排名
    compare: bool = False


_ARMOR_REDUCTION = lambda i: (  # noqa: E731
    1 - m if isinstance(m := _get(i, "suit_armor.damage_resistance.physical.multiplier"), (int, float)) else None
)

_SIGNAL_ZH = {"Infrared": "红外", "Electromagnetic": "电磁", "CrossSection": "截面"}
_DAMAGE_ZH = {"energy": "能量", "physical": "物理", "distortion": "干扰", "thermal": "热能", "biochemical": "生化", "stun": "眩晕"}

SPECS: dict[str, tuple[Fact, ...]] = {
    "Shield": (
        Fact("护盾值", lambda i: _get(i, "shield.max_health"), _n(0, " HP"), True),
        Fact("回复速度", lambda i: _get(i, "shield.regen_rate"), _n(0, " /s"), True),
        Fact("满充时间", lambda i: _get(i, "shield.regen_time"), _n(2, " s")),
        Fact("受伤后回复延迟", lambda i: _get(i, "shield.regen_delay.damage"), _n(2, " s")),
        Fact("击穿后回复延迟", lambda i: _get(i, "shield.regen_delay.downed"), _n(2, " s")),
        Fact("物理吸收", lambda i: _get(i, "shield.absorption.physical.max"), _pct),
        Fact("能量吸收", lambda i: _get(i, "shield.absorption.energy.max"), _pct),
    ),
    "PowerPlant": (
        Fact("发电量", lambda i: _get(i, "power_plant.power_segment_generation"), _n(0, " 段"), True),
    ),
    "Cooler": (
        Fact("冷却量", lambda i: _get(i, "cooler.coolant_segment_generation"), _n(0, " 段"), True),
    ),
    "QuantumDrive": (
        Fact("速度", lambda i: (_get(i, "quantum_drive.standard_jump.drive_speed") or 0) / 1000 or None, _n(0, " km/s"), True),
        Fact("油耗", lambda i: _get(i, "quantum_drive.quantum_fuel_requirement"), _n(4)),
        Fact("冷却时间", lambda i: _get(i, "quantum_drive.standard_jump.cooldown_time"), _n(1, " s")),
        Fact("一段加速", lambda i: _get(i, "quantum_drive.standard_jump.stage_one_accel_rate_formatted"), _text),
        Fact("二段加速", lambda i: _get(i, "quantum_drive.standard_jump.stage_two_accel_rate_formatted"), _text),
        Fact("断开距离", lambda i: _get(i, "quantum_drive.disconnect_range_formatted"), _text),
    ),
    "Radar": (
        Fact("冷却时间", lambda i: _get(i, "radar.cooldown"), _n(1, " s")),
        Fact("红外灵敏度", lambda i: _get(i, "radar.sensitivity.infrared"), _pct),
        Fact("电磁灵敏度", lambda i: _get(i, "radar.sensitivity.electromagnetic"), _pct),
        Fact("截面灵敏度", lambda i: _get(i, "radar.sensitivity.cross_section"), _pct),
    ),
    "WeaponGun": (
        Fact("DPS", lambda i: ((_get(i, "vehicle_weapon.modes") or [{}])[0]).get("damage_per_second"), _n(1), True),
        Fact("单发伤害", lambda i: _get(i, "vehicle_weapon.damage_per_shot"), _n(1), True),
        Fact("射速", lambda i: _get(i, "vehicle_weapon.rpm"), _n(0, " rpm")),
        Fact("射程", lambda i: _get(i, "vehicle_weapon.range"), _n(0, " m"), True),
        Fact("弹速", lambda i: _get(i, "ammunition.speed"), _n(0, " m/s")),
        Fact("弹药", lambda i: _get(i, "vehicle_weapon.capacity") or "能量武器", _n(0, " 发")),
        Fact(
            "伤害类型",
            lambda i: "、".join(
                _DAMAGE_ZH.get((d.get("name") or "").lower(), d.get("name") or "") for d in _get(i, "vehicle_weapon.damages") or []
            ),
            _text,
        ),
    ),
    "Missile": (
        Fact("伤害", lambda i: _get(i, "missile.damage_total"), _n(0), True),
        Fact("制导", lambda i: _SIGNAL_ZH.get(_get(i, "missile.signal_type"), _get(i, "missile.signal_type")), _text),
        Fact("锁定时间", lambda i: _get(i, "missile.lock_time"), _n(1, " s")),
        Fact("锁定距离", lambda i: _get(i, "missile.lock_range_max"), _n(0, " m"), True),
        Fact("速度", lambda i: _get(i, "missile.speed"), _n(0, " m/s"), True),
    ),
    "WeaponPersonal": (
        Fact("类型", lambda i: " ".join(x for x in (_get(i, "personal_weapon.class"), _get(i, "personal_weapon.type")) if x), _text),
        Fact("DPS", personal_dps, _n(1), True),
        Fact("单发伤害", personal_damage, _n(1), True),
        Fact("射速", lambda i: _get(i, "personal_weapon.rpm"), _n(0, " rpm")),
        Fact("弹匣", lambda i: _get(i, "personal_weapon.magazine_size"), _n(0, " 发")),
        Fact("有效射程", lambda i: _get(i, "personal_weapon.effective_range"), _n(0, " m"), True),
    ),
}
_ARMOR = (
    Fact("部位", lambda i: _get(i, "suit_armor.slot") or _get(i, "clothing.slot"), _text),
    Fact("物理减伤", _ARMOR_REDUCTION, _pct, True),
    Fact("耐寒", lambda i: _get(i, "temperature_resistance.min"), _n(0, " ℃")),
    Fact("耐热", lambda i: _get(i, "temperature_resistance.max"), _n(0, " ℃")),
    Fact("辐射容量", lambda i: _get(i, "radiation_resistance.maximum_radiation_capacity"), _n(0), True),
)
_POSITION_ZH = {"Optic": "瞄具位", "Barrel": "枪口", "Underbarrel": "下挂", "Magazine Well": "弹匣", "Utility": "工具位"}
SPECS["WeaponAttachment"] = (
    Fact("效果", attachment_effect, _text),
    Fact("安装位置", lambda i: _POSITION_ZH.get(i.get("position"), i.get("position")), _text),
    Fact("弹匣容量", lambda i: _get(i, "magazine.max_ammo_count"), _n(0, " 发")),
    Fact("激光射程", lambda i: _get(i, "laser_pointer.range"), _n(0, " m")),
)
_BACKPACK = (
    Fact("容量", lambda i: _get(i, "inventory.scu_converted"), _n(0, " µSCU"), True),
    Fact("尺寸", lambda i: {1: "轻型", 2: "中型", 3: "重型"}.get(i.get("size"), i.get("size")), _text),
)
# 所有组件都会显示的通用属性
COMMON = (
    Fact("耐久", lambda i: _get(i, "durability.health"), _n(0, " HP")),
    Fact("耗电", lambda i: _consumption(i, "Power"), _n(0, " 段")),
    Fact("电磁信号", lambda i: _get(i, "emission.em_max"), _n(0)),
    Fact("红外信号", lambda i: _get(i, "emission.ir"), _n(0)),
    Fact("质量", lambda i: _get(i, "mass"), _n(0, " kg")),
)
_CLASS_ZH = {"Civilian": "民用", "Military": "军用", "Industrial": "工业", "Stealth": "隐身", "Competition": "竞赛"}
# 物品介绍开头的规格行，卡片上已经有了
_DESC_HEADERS = ("制造商", "物品类型", "类型", "尺寸", "等级", "类别", "分类", "Classification", "Manufacturer", "Item Type", "Size", "Grade", "Class")


def facts_for(item: dict[str, Any]) -> tuple[Fact, ...]:
    item_type = item.get("type") or ""
    if item_type == "Char_Armor_Backpack":
        return _BACKPACK
    if item_type.startswith("Char_Armor"):
        return _ARMOR
    return SPECS.get(item_type, ())


def _purchases(item: dict[str, Any], limit: int = 5) -> tuple[list[dict[str, str]], int]:
    rows = sorted((r for r in (item.get("uex_prices") or {}).get("purchase") or [] if r.get("price_buy")), key=lambda r: r["price_buy"])
    places = []
    for r in rows[:limit]:
        loc = r.get("starmap_location") or {}
        places.append({
            "price": num(r["price_buy"]),
            "terminal": place_zh(r.get("terminal_name")) or "-",
            "where": " · ".join(place_zh(x) for x in (loc.get("star_system_name"), loc.get("name")) if x),
        })
    return places, len(rows)


def item_card_context(
    item: dict[str, Any], zh_name: str | None, peers: list[dict[str, Any]]
) -> dict[str, Any]:
    """peers：同类型的全部物品，用来在同尺寸里排名（会排除物品自己）。"""
    same_size = select_items(peers, item.get("size")) if peers else []
    me = item.get("uuid") or item.get("name")
    same_size = [p for p in same_size if (p.get("uuid") or p.get("name")) != me]
    rows = []
    for fact in facts_for(item):
        value = fact.value(item)
        if value in (None, ""):
            continue  # 不适用的属性（比如瞄具的弹匣容量）不显示
        row = {"label": fact.label, "value": fact.show(value), "width": None, "level": "none", "compare": ""}
        if fact.compare and isinstance(value, (int, float)) and value:
            values = [v for p in same_size if isinstance(v := fact.value(p), (int, float)) and v]
            if len(values) >= 3:
                row.update(rank_compare(value, values))
        rows.append(row)
    common = [(f.label, f.show(v)) for f in COMMON if (v := f.value(item)) not in (None, 0, "")]
    kind = item.get("classification_label") or item.get("type_label") or item.get("type") or ""
    tags = [_ITEM_KINDS.get(kind, kind)]
    if item.get("size") is not None:
        tags.append(f"S{item['size']}")
    if item.get("grade"):
        tags.append(f"{item['grade']} 级")
    if item.get("class"):
        tags.append(_CLASS_ZH.get(item["class"], item["class"]))
    places, total = _purchases(item)
    desc = item.get("description") or {}
    return {
        "zh_name": zh_name if zh_name and zh_name != item.get("name") else None,
        "en_name": item.get("name"),
        "manufacturer": (item.get("manufacturer") or {}).get("name"),
        "tags": [t for t in tags if t],
        "facts": rows,
        "has_bars": any(r["width"] is not None for r in rows),
        "peer_count": len(same_size) + 1,  # 含物品自己
        "common": common,
        "story": clean_story(desc.get("zh_CN") or desc.get("en_EN"), _DESC_HEADERS),
        "buy": places,
        "buy_total": total,
        "image": None,
        "version": (item.get("version") or "").rsplit(".", 1)[0],
        "same_name": _same_name_note(item),
    }


def _same_name_note(item: dict[str, Any]) -> str | None:
    """同名的其他尺寸：「同名还有 S3（舰船专属，不单独出售）、S6，查别的尺寸在名字后面加尺寸，比如 /物品 亡魂加特林 S6」。"""
    others = item.get("_same_name_sizes") or []
    if not others:
        return None
    parts = [f"S{o['size']}" + ("（舰船专属，一般不单独出售）" if o.get("bespoke") else "") for o in others]
    plain = next((o["size"] for o in others if not o.get("bespoke")), others[0]["size"])
    return f"同名还有 {'、'.join(parts)}。查别的尺寸在名字后面加尺寸，比如「{item.get('name')} S{plain}」"
