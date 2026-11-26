"""维克洛（Wikelo）交换合约：带指定物品去换维克洛特别版飞船、武器和护甲。

数据来自 Star Citizen Wiki 的任务数据（发布方为 Wikelo 的合约），名称和台词用汉化组的译文。
这里负责分类、搜索和整理成卡片内容，不访问网络。
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .localization import Localization
from .search import Match, NameIndex

CATEGORIES = ("飞船载具", "武器", "护甲", "其他")
# 群友可能的说法 → 分类
CATEGORY_WORDS = {
    "飞船载具": ("飞船", "载具", "船", "飞船载具", "ship", "ships"),
    "武器": ("武器", "枪", "weapon", "weapons"),
    "护甲": ("护甲", "盔甲", "装甲", "armor"),
    "其他": ("其他", "其它", "涂装", "other"),
}
# 清单里每个合约最多列几样材料；每张清单图最多几个合约（太长的图 QQ 发送会超时）
LIST_MATERIALS = 3
LIST_PAGE = 20


@dataclass
class Contract:
    uuid: str
    title_en: str
    title: str
    category: str
    quote: str | None
    rewards: list[str]
    rewards_en: list[str]
    needs: list[tuple[str, str, int]]  # (显示名, 英文名, 数量)
    reputation: int
    prerequisites: list[str]
    repeatable: bool
    names: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        reward = self.rewards[0] if self.rewards else self.title
        return f"{reward}（{self.title}）" if reward != self.title else reward


def _zh(loc: Localization, name: str | None) -> str | None:
    if not name:
        return None
    return loc.zh_for_en(name) or loc.phrase_zh(name)


def classify(reward_en: str, vehicle_names: set[str], item_type: Callable[[str], str | None]) -> str:
    name = reward_en.casefold()
    if name in vehicle_names:
        return "飞船载具"
    kind = item_type(reward_en) or ""
    # 维克洛特别版飞船（RSI Polaris Wikelo Special）不在舰船索引里：不是物品、名字里含已知船名就算飞船
    if not kind and any(len(v) > 4 and v in name for v in vehicle_names):
        return "飞船载具"
    if kind.startswith("WeaponPersonal") or kind in ("WeaponGun", "Missile"):
        return "武器"
    if kind.startswith("Char_Armor") or kind.startswith("Char_Clothing"):
        return "护甲"
    return "其他"


def build_contracts(
    raw: list[dict[str, Any]],
    loc: Localization,
    vehicle_names: set[str],
    item_type: Callable[[str], str | None],
) -> list[Contract]:
    contracts = []
    for m in raw:
        rewards_en = [r.get("name") or "?" for r in m.get("reward_items") or []]
        needs = []
        for h in m.get("hauling_orders") or []:
            name = h.get("name") or "?"
            amount = h.get("min_amount") or h.get("max_amount") or 1
            needs.append((_zh(loc, name) or name, name, int(amount)))
        prereqs = []
        for group in m.get("prerequisite_groups") or []:
            for pm in group.get("missions") or []:
                title = pm.get("title")
                if title and (zh := _zh(loc, title) or title) not in prereqs:
                    prereqs.append(zh)
        title_en = m.get("title") or "?"
        c = Contract(
            uuid=m.get("uuid") or title_en,
            title_en=title_en,
            title=_zh(loc, title_en) or title_en,
            category=classify(rewards_en[0], vehicle_names, item_type) if rewards_en else "其他",
            quote=loc.text_zh(m.get("description")) or m.get("description"),
            rewards=[_zh(loc, r) or r for r in rewards_en],
            rewards_en=rewards_en,
            needs=needs,
            reputation=sum(int(r.get("amount") or 0) for r in m.get("reputation_gained") or []),
            prerequisites=prereqs,
            repeatable=not m.get("once_only"),
        )
        c.names = [c.title, c.title_en, *c.rewards, *c.rewards_en]
        contracts.append(c)
    order = {name: i for i, name in enumerate(CATEGORIES)}
    contracts.sort(key=lambda c: (order[c.category], c.rewards[0] if c.rewards else c.title))
    return contracts


def category_of(text: str) -> str | None:
    t = text.strip().casefold()
    for category, words in CATEGORY_WORDS.items():
        if t in words:
            return category
    return None


def search(contracts: list[Contract], query: str) -> list[Match[Contract]]:
    """按合约名、奖励名搜；搜不到再按需要的材料搜（例如「科力晶」列出所有要它的合约）。"""
    index: NameIndex[Contract] = NameIndex()
    for c in contracts:
        index.add(c, c.names)
    found = index.search(query, limit=8)
    if found:
        return found
    materials: NameIndex[Contract] = NameIndex()
    for c in contracts:
        materials.add(c, [n for zh, en, _ in c.needs for n in (zh, en)])
    return materials.search(query, limit=8)


def _cell(v: Any, sub: str | None = None, cls: str | None = None) -> dict[str, Any]:
    return {"v": v, "sub": sub, "cls": cls}


def list_context(category: str, contracts: list[Contract], page: int = 1, pages: int = 1, total: int | None = None) -> dict[str, Any]:
    rows = []
    for c in contracts:
        extra = len(c.needs) - LIST_MATERIALS
        materials = " · ".join(f"{zh} ×{n}" for zh, _, n in c.needs[:LIST_MATERIALS]) + (f" 等 {len(c.needs)} 样" if extra > 0 else "")
        reward = c.rewards[0] if c.rewards else c.title
        more = f"另含 {len(c.rewards) - 1} 件" if len(c.rewards) > 1 else None
        rows.append([
            _cell(reward, c.title if c.title != reward else more),
            _cell(materials or "-"),
            _cell(f"+{c.reputation}" if c.reputation else "-", cls="good" if c.reputation else None),
        ])
    return {
        "title": f"维克洛交换合约 · {category}" + (f"（{page}/{pages}）" if pages > 1 else ""),
        "caption": f"共 {total or len(contracts)} 个 · 带上材料去找维克洛换",
        "brand_label": "维克洛商行",
        "sections": [{
            "title": category, "note": f"{total or len(contracts)} 个", "kind": "table",
            "headers": ["奖励 / 合约", "需要的材料", "声望"], "num": [2], "rows": rows,
            "hint": "发 /维克洛 <名称> 查看某个合约需要的全部材料，例如 /维克洛 游隼",
        }],
        "source": "数据：Star Citizen Wiki（游戏任务数据）",
    }


def detail_context(c: Contract) -> dict[str, Any]:
    needs = [[_cell(zh, en if en != zh else None), _cell(f"× {n}", cls="price")] for zh, en, n in c.needs]
    sections = []
    if c.quote:
        sections.append({"title": "维克洛说", "kind": "text", "paragraphs": [p for p in c.quote.split("\n") if p.strip()]})
    sections.append({"title": "可以换到", "kind": "chips", "entries": c.rewards, "empty": "没有收录奖励"})
    sections.append({
        "title": "需要带去的材料", "note": f"{len(c.needs)} 样", "kind": "table",
        "headers": ["物品", "数量"], "num": [1], "rows": needs, "empty": "没有收录需要的物品",
    })
    facts = [
        {"k": "完成后维克洛声望", "v": f"+{c.reputation}" if c.reputation else "-", "stars": None},
        {"k": "能否重复", "v": "可以重复兑换" if c.repeatable else "只能兑换一次", "stars": None},
    ]
    if c.prerequisites:
        facts.append({"k": "前置任务", "v": "、".join(c.prerequisites), "stars": None, "wide": True})
    return {
        "title": c.title,
        "subtitle": c.title_en if c.title_en != c.title else None,
        "caption": f"维克洛交换合约 · {c.category}",
        "brand_label": "维克洛商行",
        "facts": facts,
        "sections": sections,
        "source": "数据：Star Citizen Wiki（游戏任务数据）",
    }
