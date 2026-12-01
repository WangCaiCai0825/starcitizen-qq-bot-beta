from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .search import normalize


@dataclass
class Aliases:
    """舰队自定义别名：别名 → 实际用来搜索的名称。"""

    ships: dict[str, str] = field(default_factory=dict)
    items: dict[str, str] = field(default_factory=dict)
    commodities: dict[str, str] = field(default_factory=dict)
    ship_families: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Aliases":
        if not path.exists():
            return cls()
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

        def section(name: str) -> dict[str, str]:
            data = raw.get(name) or {}
            return {normalize(str(k)): str(v) for k, v in data.items() if k and v}

        families = {normalize(name): models for name, models in (raw.get("ship_families") or {}).items()}
        return cls(section("ships"), section("items"), section("commodities"), families)

    @staticmethod
    def resolve(table: dict[str, str], query: str) -> str:
        return table.get(normalize(query), query)
