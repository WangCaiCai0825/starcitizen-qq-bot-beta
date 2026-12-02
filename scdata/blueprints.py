"""制造蓝图：把 Wiki 的蓝图数据整理成物品卡片上的「蓝图信息」和「蓝图解锁任务」两块。"""

from collections.abc import Callable
from typing import Any

from .database import mission_uuid
from .formatters import num

# 同一件物品最多列出几个解锁任务（同名任务合并后），其余只写个数
MAX_MISSIONS = 6

# 材料品质会影响的属性（蓝图的 summary_properties），常见的给中文名
_PROPERTY_ZH = {
    "Integrity": "耐久",
    "Max. Shield Strength": "护盾强度",
    "Damage": "伤害",
    "Fire Rate": "射速",
    "Power Output": "输出功率",
    "Cooling Rate": "冷却速率",
    "Armor": "护甲",
    "Damage Reduction": "伤害减免",
    "Recoil": "后坐力",
    "Spread": "散布",
    "Range": "射程",
    "Quantum Speed": "量子速度",
    "Fuel Efficiency": "燃料效率",
    "Detection Range": "探测范围",
    "Temperature Resistance": "温度耐受",
    "Capacity": "容量",
    "Ammo": "弹药",
    "Impact Force": "冲击力",
    "Heat": "热量",
    "Power Draw": "耗电",
    "Max. Ammo": "弹药上限",
    "Projectile Speed": "弹速",
    "Rate of Fire": "射速",
    "Health": "耐久",
}

# 任务的内部名称里通常带着星系（InterSec_Nyx_TSG_…），Wiki 没给星系时用它补
_KNOWN_SYSTEMS = ("Stanton", "Pyro", "Nyx", "Castra", "Terra")


def _duration(seconds: float | None) -> str | None:
    if not seconds:
        return None
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    parts = [f"{hours} 小时" if hours else "", f"{minutes} 分" if minutes else "", f"{secs} 秒" if secs else ""]
    return " ".join(p for p in parts if p)


def _amount(row: dict[str, Any]) -> str:
    if row.get("quantity_scu") is not None:
        return f"{num(row['quantity_scu'], 2).rstrip('0').rstrip('.')} SCU"
    if row.get("quantity") is not None:
        return f"× {num(row['quantity'])}"
    return ""


def _material(row: dict[str, Any], zh_for_en: Callable[[str], str | None]) -> dict[str, str]:
    en = row.get("name") or "?"
    zh = zh_for_en(en)
    return {"name": zh or en, "en": en if zh and zh != en else "", "amount": _amount(row)}


def _systems(mission: dict[str, Any], debug_name: str | None = None) -> list[str]:
    systems = [s for s in mission.get("star_systems") or [] if s]
    if not systems:
        for loc in (mission.get("merged_locations") or {}).get("Availability") or []:
            system = (loc.get("system") or "").removesuffix(" System")
            if system and system not in systems:
                systems.append(system)
    if not systems:
        parts = (debug_name or mission.get("debug_name") or "").casefold().split("_")
        systems = [s for s in _KNOWN_SYSTEMS if s.casefold() in parts]
    return systems


def _standing(mission: dict[str, Any], zh: Callable[[str], str | None]) -> str | None:
    standing = (mission.get("reputation_prerequisite") or {}).get("min_standing") or mission.get("min_standing") or {}
    if (standing.get("min_reputation") or 0) > 0 and standing.get("name"):
        return f"声望 ≥ {zh(standing['name']) or standing['name']}"
    return None


def blueprint_missions(
    blueprint: dict[str, Any],
    missions: dict[str, dict[str, Any]],
    zh: Callable[[str], str | None] = lambda _: None,
    limit: int = MAX_MISSIONS,
) -> tuple[list[dict[str, str]], int]:
    """解锁任务列表：同名任务合并（不同星系、不同发布方的同一类任务），按掉落概率从高到低。

    zh 把任务名、发布方、声望等级、星系翻成中文；没有译名的保留英文。
    """
    merged: dict[str, dict[str, Any]] = {}
    for entry in blueprint.get("unlocking_missions") or []:
        title = entry.get("title") or ""
        # 游戏数据里没填好的任务名
        if not title or "UNINITIALIZED" in title or "PLACEHOLDER" in title:
            title = "任务名未收录"
        detail = missions.get(mission_uuid(entry) or "") or {}
        row = merged.setdefault(title, {"chance": 0.0, "givers": [], "systems": [], "standing": None, "count": 0})
        row["count"] += 1
        row["chance"] = max(row["chance"], float(entry.get("chance") or 0))
        giver = detail.get("mission_giver") or (detail.get("faction") or {}).get("name")
        if giver and giver not in row["givers"]:
            row["givers"].append(giver)
        for system in _systems(detail, entry.get("debug_name")):
            if system not in row["systems"]:
                row["systems"].append(system)
        row["standing"] = row["standing"] or _standing(detail, zh)

    ordered = sorted(merged.items(), key=lambda kv: (-kv[1]["chance"], kv[0]))
    rows = []
    for title, m in ordered[:limit]:
        label = "奖励池最高触发率" if m["count"] > 1 else "奖励池触发率"
        conditions = [f"{label} {m['chance'] * 100:g}%" if m["chance"] else "", m["standing"] or ""]
        title_zh = zh(title)
        rows.append({
            "title": title_zh or title,
            # 有中文名时在下面附上英文原名，方便在游戏里或网上搜
            "title_en": title if title_zh else "",
            "variants": f"{m['count']} 个变体" if m["count"] > 1 else "",
            "giver": "、".join(zh(g) or g for g in m["givers"][:2]) or "-",
            "where": "、".join(zh(s) or s for s in m["systems"]) or "地点未收录",
            "conditions": " · ".join(c for c in conditions if c) or "-",
        })
    return rows, max(0, len(ordered) - limit)


def blueprint_context(
    blueprint: dict[str, Any] | None,
    missions: dict[str, dict[str, Any]],
    zh_for_en: Callable[[str], str | None],
) -> dict[str, Any] | None:
    """物品卡片上的蓝图信息；物品不能制造时返回 None。"""
    if blueprint is None:
        return None
    mission_rows, more = blueprint_missions(blueprint, missions, zh_for_en)
    if blueprint.get("is_available_by_default"):
        unlock = "默认可用"
    elif blueprint.get("unlocking_missions_count") or mission_rows:
        unlock = "需要完成任务解锁"
    else:
        unlock = "获取方式暂未收录"
    dismantle = blueprint.get("dismantle") or {}
    returns = [_material(r, zh_for_en) for r in blueprint.get("dismantle_returns") or []]
    quality = [_PROPERTY_ZH.get(p.get("label"), p.get("label")) for p in blueprint.get("summary_properties") or [] if p.get("label")]
    return {
        "time": _duration(blueprint.get("craft_time_seconds")) or "-",
        "unlock": unlock,
        "unlock_level": "good" if unlock == "默认可用" else "warn" if mission_rows else "none",
        "materials": [_material(r, zh_for_en) for r in blueprint.get("ingredients") or []],
        "quality": "、".join(quality),
        "dismantle": (
            f"{_duration(dismantle.get('time_seconds')) or '-'}，回收 {dismantle['efficiency'] * 100:.0f}%"
            if dismantle.get("efficiency") is not None else None
        ),
        "returns": returns,
        "missions": mission_rows,
        "missions_more": more,
    }
