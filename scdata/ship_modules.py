"""按已核实的船型关联任务模块，普通舰载组件仍走物品查询。"""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from .aliases import Aliases
from .search import normalize

CATALOG = Path(__file__).resolve().parents[1] / "data" / "ship_modules.json"
_MODULE_QUESTION = re.compile(
    r"^(.+?)\s*(?:的\s*)?(?:有(?:哪些|什么|哪几种)|支持哪些|可装哪些)?\s*"
    r"(?:任务)?模块(?:有(?:哪些|什么)|列表|介绍)?$|^(.+?)\s+(?:mission\s+)?modules?$", re.I
)


@lru_cache(maxsize=1)
def _indexes():
    cards = {}
    queries = {}
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    for entry in catalog["entries"]:
        entry["checked_on"] = catalog["checked_on"]
        for ship in entry["ships"]:
            cards[normalize(ship)] = entry
            queries[normalize(ship)] = ship
        for alias, search_term in entry["queries"].items():
            queries[normalize(alias)] = search_term
    aliases = Aliases.load(CATALOG.with_name("aliases.yaml"))
    for alias, target in aliases.ships.items():
        family = aliases.ship_families.get(normalize(target), [])
        if normalize(target) in cards or (family and all(normalize(ship) in cards for ship in family)):
            queries.setdefault(alias, target)
    return cards, queries


def modules_for(ref):
    if ref.npc:
        return None
    cards, _ = _indexes()
    # 先匹配具体型号，再匹配游戏索引中省略涂装或制造商的名称。
    for name in (ref.slug, ref.class_name, ref.game_name, ref.name):
        if name and (entry := cards.get(normalize(name))):
            return entry
    return None


def module_query_ship(text: str) -> str | None:
    """只在问的是已收录舰船的模块时返回舰船搜索词。"""
    query = unicodedata.normalize("NFKC", text).strip().rstrip("?？").strip()
    match = _MODULE_QUESTION.fullmatch(query)
    if not match:
        return None
    _, queries = _indexes()
    return queries.get(normalize(match[1] or match[2]))
