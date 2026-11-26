"""/清单：按类别列出全部舰船组件、武器、导弹、手持武器、护甲。

舰船组件按尺寸分组；手持武器按武器类型分组；护甲按轻中重分组。
手持武器和护甲有大量涂装 / 配色变体，清单里同一款只列一行。
"""

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .formatters import num

# 一次最多列多少行（每张图 25 行，也就是最多 4 张）
MAX_ROWS = 100
# 单张图最多多少行。太长的图 QQ 上传会超时（实测 64 行、1440×8000 像素的图发送失败）
ROWS_PER_IMAGE = 25
# 一个分组只比上限多几行时整组放在一张图里，避免拆出只有一两行的图
PAGE_SLACK = 5


def _get(item: dict[str, Any], path: str) -> Any:
    value: Any = item
    for key in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _weapon_dps(item: dict[str, Any]) -> Any:
    modes = _get(item, "vehicle_weapon.modes") or [{}]
    return modes[0].get("damage_per_second")


def personal_damage(item: dict[str, Any]) -> Any:
    """手持武器单发伤害。光束 / 能量武器的 damage_per_shot 是 0，改用各伤害类型之和。"""
    damage = _get(item, "personal_weapon.damage_per_shot")
    if damage:
        return damage
    total = sum(d.get("damage") or 0 for d in _get(item, "personal_weapon.damages") or [])
    return total or None


def personal_dps(item: dict[str, Any]) -> Any:
    """手持武器 DPS：取各射击模式里最高的；数据里没有时用 单发 × 弹丸数 × 射速 估算。"""
    modes = [m.get("damage_per_second") for m in _get(item, "personal_weapon.modes") or []]
    if best := max((d for d in modes if d), default=None):
        return best
    damage = personal_damage(item)
    rpm = _get(item, "personal_weapon.rpm")
    if not damage or not rpm:
        return None
    return damage * (_get(item, "personal_weapon.pellets_per_shot") or 1) * rpm / 60


def _armor_reduction(item: dict[str, Any]) -> Any:
    m = _get(item, "suit_armor.damage_resistance.physical.multiplier")
    return 1 - m if isinstance(m, (int, float)) else None


def _temperature(item: dict[str, Any]) -> Any:
    low = _get(item, "temperature_resistance.min")
    high = _get(item, "temperature_resistance.max")
    return f"{num(low)}~{num(high)}℃" if isinstance(low, (int, float)) and isinstance(high, (int, float)) else None


@dataclass(frozen=True)
class Stat:
    label: str
    value: Callable[[dict[str, Any]], Any]
    show: Callable[[Any], str]


def _n(digits: int = 0, unit: str = "") -> Callable[[Any], str]:
    return lambda v: f"{num(v, digits)}{unit}" if isinstance(v, (int, float)) else (str(v) if v else "-")


def _pct(v: Any) -> str:
    return f"{v * 100:.0f}%" if isinstance(v, (int, float)) else "-"


# ---------- 分组方式 ----------


@dataclass(frozen=True)
class Group:
    order: int
    label: str
    # 只用 ASCII，用作缓存文件名
    key: str
    aliases: tuple[str, ...] = ()


_SIZE_RE = re.compile(r"^[sS]?(\d{1,2})$")


def parse_size(text: str) -> int | None:
    """「S2」「s2」「2」→ 2；不是尺寸时返回 None。"""
    m = _SIZE_RE.match(text.strip())
    return int(m.group(1)) if m else None


class SizeGrouping:
    def of(self, item: dict[str, Any]) -> Group:
        size = item.get("size") or 0
        return Group(size, f"S{size}", f"s{size}")

    def match(self, token: str) -> Group | None:
        size = parse_size(token)
        return Group(size, f"S{size}", f"s{size}") if size is not None else None


class TableGrouping:
    """按查表分组：classify 给出分组 key，groups 定义显示名、顺序和别名。"""

    def __init__(self, groups: list[Group], classify: Callable[[dict[str, Any]], str]):
        self.groups = {g.key: g for g in groups}
        self.classify = classify
        self._aliases = {a.casefold(): g for g in groups for a in (g.label, g.key, *g.aliases)}

    def of(self, item: dict[str, Any]) -> Group:
        return self.groups.get(self.classify(item)) or self.groups["other"]

    def match(self, token: str) -> Group | None:
        return self._aliases.get(token.strip().casefold())


_WEAPON_GROUPS = [
    Group(1, "突击步枪", "ar", ("突击", "ar")),
    Group(2, "步枪", "rifle", ("精确射手步枪", "dmr")),
    Group(3, "冲锋枪", "smg", ("smg",)),
    Group(4, "轻机枪", "lmg", ("机枪", "lmg")),
    Group(5, "霰弹枪", "shotgun", ("喷子", "散弹枪")),
    Group(6, "狙击步枪", "sniper", ("狙击", "狙击枪", "狙")),
    Group(7, "手枪", "pistol", ()),
    Group(8, "重武器", "heavy", ("火箭筒", "发射器")),
    Group(9, "投掷物", "grenade", ("手雷", "雷")),
    Group(10, "近战", "melee", ("刀", "匕首", "刀具")),
    Group(11, "工具", "tool", ("医疗枪", "道具")),
    Group(12, "其他", "other", ()),
]
_WEAPON_TYPES = {
    "assault rifle": "ar", "rifle": "rifle", "smg": "smg", "lmg": "lmg", "shotgun": "shotgun",
    "sniper rifle": "sniper", "pistol": "pistol", "frag pistol": "pistol",
}
_WEAPON_SUB_TYPES = {"knife": "melee", "grenade": "grenade", "gadget": "tool", "large": "heavy"}


def _weapon_group(item: dict[str, Any]) -> str:
    kind = (_get(item, "personal_weapon.type") or "").lower()
    if kind in _WEAPON_TYPES:
        return _WEAPON_TYPES[kind]
    if kind in ("utility", "medical device"):
        return "tool"
    return _WEAPON_SUB_TYPES.get((item.get("sub_type") or "").lower(), "other")


_WEIGHT_GROUPS = [
    Group(1, "轻型", "light", ("轻", "轻甲")),
    Group(2, "中型", "medium", ("中", "中甲")),
    Group(3, "重型", "heavy", ("重", "重甲")),
    Group(4, "其他", "other", ()),
]

_ATTACHMENT_GROUPS = [
    Group(1, "瞄具", "sight", ("瞄准镜", "倍镜", "镜")),
    Group(2, "枪口", "barrel", ("消音器", "补偿器", "稳定器")),
    Group(3, "下挂", "under", ("激光", "镭射", "手电")),
    Group(4, "弹匣", "mag", ("弹夹", "电池")),
    Group(5, "工具", "utility", ()),
    Group(6, "其他", "other", ()),
]
_ATTACHMENT_SUB_TYPES = {
    "ironsight": "sight", "barrel": "barrel", "bottomattachment": "under", "magazine": "mag", "utility": "utility",
}
_CHANGE_LABELS = (
    ("spread_change", "散布"),
    ("aim_recoil_change", "后坐"),
    ("visual_recoil_change", "画面晃动"),
    ("sound_radius_change", "噪音"),
    ("muzzle_flash_change", "枪口焰"),
    ("damage_change", "伤害"),
    ("projectile_speed_change", "弹速"),
    ("fire_rate_change", "射速"),
)


def _changes(effects: dict[str, Any] | None, limit: int = 3) -> list[str]:
    parts = []
    for key, label in _CHANGE_LABELS:
        value = (effects or {}).get(key)
        if isinstance(value, (int, float)) and abs(value) >= 0.005:
            parts.append(f"{label} {value * 100:+.0f}%")
    return parts[:limit]


def attachment_effect(item: dict[str, Any]) -> str | None:
    """配件最关键的效果，按配件种类各取各的：倍率、弹量、对散布 / 后坐的影响……"""
    kind = _ATTACHMENT_SUB_TYPES.get((item.get("sub_type") or "").lower())
    if kind == "sight":
        zoom = _get(item, "iron_sight.zoom_scale") or _get(item, "weapon_modifier.aim.zoom_scale")
        second = _get(item, "weapon_modifier.aim.second_zoom_scale")
        if not zoom:
            return None
        # 第二个倍率是瞄具的切换档位，按从小到大列出
        return " / ".join(f"{z:g}x" for z in sorted({zoom, second or zoom}))
    if kind == "mag":
        count = _get(item, "magazine.max_ammo_count")
        return f"{count} 发" if count else None
    if kind == "barrel":
        parts = _changes(item.get("stabilizer")) or _changes(_get(item, "weapon_modifier.base"))
        return " · ".join(parts) or None
    if kind == "under":
        parts = []
        if laser := _get(item, "laser_pointer.range"):
            parts.append(f"激光 {laser:g} m")
        spread = _get(item, "weapon_modifier.spread.min_change")
        if isinstance(spread, (int, float)) and spread:
            parts.append(f"散布 {spread * 100:+.0f}%")
        return " · ".join(parts) or None
    return None


SIZE = SizeGrouping()
WEAPON_TYPE = TableGrouping(_WEAPON_GROUPS, _weapon_group)
WEIGHT = TableGrouping(_WEIGHT_GROUPS, lambda i: (i.get("sub_type") or "").lower())
ALL = TableGrouping([Group(1, "全部", "other", ())], lambda i: "other")
ATTACHMENT = TableGrouping(_ATTACHMENT_GROUPS, lambda i: _ATTACHMENT_SUB_TYPES.get((i.get("sub_type") or "").lower(), "other"))
# 背包尺寸 1/2/3 分别配轻、中、重甲
BACKPACK = TableGrouping(_WEIGHT_GROUPS, lambda i: {1: "light", 2: "medium", 3: "heavy"}.get(i.get("size"), "other"))


@dataclass(frozen=True)
class Category:
    name: str
    item_type: str
    aliases: tuple[str, ...]
    stats: tuple[Stat, ...]
    grouping: Any = SIZE
    # 合并同一款的涂装 / 配色变体
    merge_variants: bool = False
    # 显示「等级 · 类别」一列（舰船组件才有）
    show_grade: bool = True
    # 第一列数值是文字（比如配件的「效果」）时按名称排序
    sort_by_name: bool = False
    examples: tuple[str, ...] = field(default=("S2",))


_ARMOR_STATS = (
    Stat("物理减伤", _armor_reduction, _pct),
    Stat("耐温", _temperature, _n()),
    Stat("辐射容量", lambda i: _get(i, "radiation_resistance.maximum_radiation_capacity"), _n()),
)

CATEGORIES = (
    Category("护盾", "Shield", ("盾", "护盾发生器", "shield"), (
        Stat("护盾值", lambda i: _get(i, "shield.max_health"), _n()),
        Stat("回复", lambda i: _get(i, "shield.regen_rate"), _n(0, "/s")),
    )),
    Category("发电机", "PowerPlant", ("电源", "发电", "powerplant"), (
        Stat("发电量", lambda i: _get(i, "power_plant.power_segment_generation"), _n(0, " 段")),
    )),
    Category("冷却器", "Cooler", ("冷却", "cooler"), (
        Stat("冷却量", lambda i: _get(i, "cooler.coolant_segment_generation"), _n(0, " 段")),
    )),
    Category("量子引擎", "QuantumDrive", ("量子", "量子驱动", "quantum"), (
        Stat("速度", lambda i: (_get(i, "quantum_drive.standard_jump.drive_speed") or 0) / 1000 or None, _n(0, " km/s")),
        Stat("油耗", lambda i: _get(i, "quantum_drive.quantum_fuel_requirement"), _n(4)),
    )),
    Category("雷达", "Radar", ("radar",), (
        Stat("冷却时间", lambda i: _get(i, "radar.cooldown"), _n(1, " s")),
    )),
    Category("机炮", "WeaponGun", ("炮", "舰炮", "武器", "船炮", "gun"), (
        Stat("DPS", _weapon_dps, _n(1)),
        Stat("射程", lambda i: _get(i, "vehicle_weapon.range"), _n(0, " m")),
    )),
    Category("导弹", "Missile", ("鱼雷", "missile"), (
        Stat("伤害", lambda i: _get(i, "missile.damage_total"), _n()),
        Stat("制导", lambda i: _get(i, "missile.signal_type"), lambda v: _SIGNAL_ZH.get(v, v or "-")),
    )),
    Category(
        "手持武器", "WeaponPersonal", ("个人武器", "枪", "枪械", "枪支", "fps武器"),
        (
            Stat("DPS", personal_dps, _n(1)),
            Stat("单发", personal_damage, _n(1)),
            Stat("弹匣", lambda i: _get(i, "personal_weapon.magazine_size"), _n()),
        ),
        grouping=WEAPON_TYPE, merge_variants=True, show_grade=False, examples=("狙击", "手枪"),
    ),
    Category("头盔", "Char_Armor_Helmet", ("helmet",), _ARMOR_STATS,
             grouping=WEIGHT, merge_variants=True, show_grade=False, examples=("重型",)),
    Category("胸甲", "Char_Armor_Torso", ("躯干护甲", "护甲上衣", "上衣", "torso"), _ARMOR_STATS,
             grouping=WEIGHT, merge_variants=True, show_grade=False, examples=("重型",)),
    Category("臂甲", "Char_Armor_Arms", ("手甲", "护臂", "arms"), _ARMOR_STATS,
             grouping=WEIGHT, merge_variants=True, show_grade=False, examples=("重型",)),
    Category("腿甲", "Char_Armor_Legs", ("护腿", "legs"), _ARMOR_STATS,
             grouping=WEIGHT, merge_variants=True, show_grade=False, examples=("重型",)),
    Category("内衬服", "Char_Armor_Undersuit", ("内衬", "内衬甲", "undersuit"), _ARMOR_STATS[1:],
             grouping=ALL, merge_variants=True, show_grade=False, examples=()),
    Category("背包", "Char_Armor_Backpack", ("backpack",), (
        Stat("容量", lambda i: _get(i, "inventory.scu_converted"), _n(0, " µSCU")),
    ), grouping=BACKPACK, merge_variants=True, show_grade=False, examples=("重型",)),
    Category(
        "配件", "WeaponAttachment", ("武器配件", "枪械配件", "附件", "attachment"),
        (
            Stat("效果", attachment_effect, _n()),
            Stat("尺寸", lambda i: f"S{i['size']}" if i.get("size") is not None else None, _n()),
        ),
        grouping=ATTACHMENT, merge_variants=True, show_grade=False, sort_by_name=True, examples=("瞄具", "枪口"),
    ),
)
_SIGNAL_ZH = {"Infrared": "红外", "Electromagnetic": "电磁", "CrossSection": "截面"}
_CLASS_ZH = {"Civilian": "民用", "Military": "军用", "Industrial": "工业", "Stealth": "隐身", "Competition": "竞赛"}
_LOOKUP = {a.casefold(): c for c in CATEGORIES for a in (c.name, *c.aliases)}
ARMOR_PARTS = tuple(c for c in CATEGORIES if c.item_type.startswith("Char_Armor"))


@dataclass(frozen=True)
class CatalogRequest:
    category: Category
    group: Group | None


def parse_request(text: str) -> CatalogRequest | None:
    """「护盾 S2」→ 护盾、S2 组；「头盔 重型」→ 头盔、重型组；类别不认识时返回 None。"""
    tokens = text.split()
    if not tokens or tokens[0].casefold() not in _LOOKUP:
        return None
    category = _LOOKUP[tokens[0].casefold()]
    group = category.grouping.match(tokens[1]) if len(tokens) > 1 else None
    return CatalogRequest(category, group)


def category_names() -> str:
    return "、".join(c.name for c in CATEGORIES)


# ---------- 选出要列的条目 ----------


def _usable(item: dict[str, Any]) -> bool:
    name = item.get("name") or ""
    # 尺寸 0 是地面载具、小型载具用的真实组件（S0），不能过滤；只去掉没有尺寸或占位名的条目
    return (
        bool(name)
        and item.get("size") is not None
        and "PLACEHOLDER" not in name.upper()
        and not name.startswith("@")
    )


def _cheapest(item: dict[str, Any]) -> float | None:
    prices = [r["price_buy"] for r in (item.get("uex_prices") or {}).get("purchase") or [] if r.get("price_buy")]
    return min(prices) if prices else None


def select_items(items: list[dict[str, Any]], size: int | None) -> list[dict[str, Any]]:
    """去掉模板物品、按名称去重（优先保留有售卖记录的），再按尺寸筛选。"""
    best: dict[str, dict[str, Any]] = {}
    for item in items:
        if not _usable(item) or (size is not None and item.get("size") != size):
            continue
        key = item["name"].casefold()
        if key not in best or (_cheapest(item) is not None and _cheapest(best[key]) is None):
            best[key] = item
    return list(best.values())


# behr_rifle_ballistic_01_black02 → behr_rifle_ballistic_01：取到第一个两位数编号为止
_FAMILY_RE = re.compile(r"^(.*?_\d{2})(?:_|$)")


def family_key(item: dict[str, Any]) -> str:
    class_name = (item.get("class_name") or "").lower()
    m = _FAMILY_RE.match(class_name)
    return m.group(1) if m else (class_name or (item.get("name") or "").casefold())


_QUOTED = re.compile(r'\s*["“”「」『』][^"“”「」『』]*["“”「」『』]\s*')


def strip_variant(name: str) -> str:
    """去掉名字里引号中的涂装名：FarSight "Darkwave" (8x Telescopic) → FarSight (8x Telescopic)。"""
    return " ".join(_QUOTED.sub(" ", name).split())


def _common_words(names: list[str]) -> str:
    """几个名字共同的开头单词：「Venture Helmet White / Red」→「Venture Helmet」。"""
    split = [n.split() for n in names if n]
    if not split:
        return ""
    common = []
    for words in zip(*split):
        if len(set(words)) != 1:
            break
        common.append(words[0])
    return " ".join(common)


@dataclass
class Entry:
    """清单里的一行：一件物品，或者合并后的一款（多个配色）。"""

    item: dict[str, Any]
    name: str
    zh: str | None
    group: Group
    variants: int = 1
    price: float | None = None


def catalog_entries(
    category: Category,
    items: list[dict[str, Any]],
    zh_for_en: Callable[[str], str | None],
    group: Group | None = None,
) -> list[Entry]:
    """按类别规则选出清单条目（合并变体、按分组筛选），并排好序。"""
    usable = select_items(items, None)
    if category.merge_variants:
        families: dict[str, list[dict[str, Any]]] = {}
        for item in usable:
            families.setdefault(family_key(item), []).append(item)
        entries = []
        for key, members in families.items():
            base = next((m for m in members if (m.get("class_name") or "").lower() == key), None)
            rep = base or max(members, key=lambda m: _cheapest(m) is not None)
            names = [m["name"] for m in members]
            name = rep["name"] if base else (_common_words(names) or rep["name"])
            zh_names = [z for m in members if (z := zh_for_en(m["name"]))]
            zh = zh_for_en(rep["name"]) if base else (_common_words(zh_names) or None)
            prices = [p for m in members if (p := _cheapest(m)) is not None]
            entries.append(Entry(rep, name, zh, category.grouping.of(rep), len(members), min(prices) if prices else None))
        # 去掉引号里的涂装名后同名的再合成一行：类名没有编号的配件（瞄具等），
        # 以及不同类名系列下同名的款式（如 3 个系列都叫 Fortifier Helmet）
        by_name: dict[str, Entry] = {}
        for e in entries:
            key = strip_variant(e.name).casefold()
            if (same := by_name.get(key)) is None:
                by_name[key] = e
                continue
            same.variants += e.variants
            if e.price is not None and (same.price is None or e.price < same.price):
                same.price = e.price
            # 名字里没有涂装名的那款是基础款，用它的数据和译名
            if e.name == strip_variant(e.name) and same.name != strip_variant(same.name):
                same.item, same.name, same.zh = e.item, e.name, e.zh
        for e in by_name.values():
            if e.name != strip_variant(e.name) and e.variants > 1:
                # 没有基础款：用去掉涂装名后的英文名，并按它查中文名
                e.name = strip_variant(e.name)
                e.zh = zh_for_en(e.name)
        entries = list(by_name.values())
    else:
        entries = [Entry(i, i["name"], zh_for_en(i["name"]), category.grouping.of(i), 1, _cheapest(i)) for i in usable]
    if group is not None:
        entries = [e for e in entries if e.group.key == group.key]

    first = category.stats[0]

    def sort_key(e: Entry) -> tuple:
        if category.sort_by_name:
            return (e.group.order, e.name.casefold())
        value = first.value(e.item)
        return (e.group.order, -(value if isinstance(value, (int, float)) else -1), e.name)

    return sorted(entries, key=sort_key)


def group_summary(entries: list[Entry]) -> str:
    counts = Counter(e.group for e in entries)
    return "、".join(f"{g.label} {counts[g]} 种" for g in sorted(counts, key=lambda g: g.order))


def build_rows(category: Category, entries: list[Entry]) -> list[dict[str, Any]]:
    rows = []
    for e in entries:
        item = e.item
        tags = []
        if category.show_grade:
            tags = [f"{item['grade']} 级" if item.get("grade") else "", _CLASS_ZH.get(item.get("class") or "", item.get("class") or "")]
        elif e.variants > 1:
            tags = [f"{e.variants} 款配色"]
        rows.append({
            "group": e.group.label,
            "name": e.zh or e.name,
            "en": e.name if e.zh and e.zh != e.name else "",
            "tags": " · ".join(t for t in tags if t),
            "stats": [s.show(s.value(item)) for s in category.stats],
            "price": num(e.price) if e.price else "-",
        })
    return rows


def paginate(rows: list[dict[str, Any]], per_page: int = ROWS_PER_IMAGE) -> list[list[dict[str, Any]]]:
    """把表格行拆成多张图：优先在分组之间断开，单个分组太多时再从中间断开。"""
    pages: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for label in dict.fromkeys(r["group"] for r in rows):
        group = [r for r in rows if r["group"] == label]
        if current and len(current) + len(group) > per_page:
            pages.append(current)
            current = []
        while len(group) > per_page + PAGE_SLACK:
            pages.append(group[:per_page])
            group = group[per_page:]
        current += group
    if current:
        pages.append(current)
    return pages
