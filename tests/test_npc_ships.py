from pathlib import Path

import yaml

from scdata.cards import npc_card_context, render_ship_card
from scdata.formatters import concept_where

NPC_FILE = Path("data/npc_ships.yaml")


def test_npc_file_entries_complete():
    ships = yaml.safe_load(NPC_FILE.read_text(encoding="utf-8"))["ships"]
    slugs = [v["slug"] for v in ships]
    assert len(slugs) == len(set(slugs))
    for v in ships:
        assert v["name"] and v["zh"] and v["wiki"] and v["aliases"] and v["story"], v["slug"]
    aliases = {a for v in ships for a in v["aliases"]}
    assert {"孟加拉", "惩戒", "王舰"} <= aliases


def test_npc_card_skips_missing_specs():
    ship = {"slug": "x", "name": "Retribution-class Dreadnought", "zh": "惩戒级无畏舰", "size": [2700, 700, 400],
            "tags": ["主力舰"], "seen": "《42 中队》", "story": "第一段。\n第二段。", "npc": True}
    ctx = npc_card_context(ship)
    assert ctx["facts"] == [("尺寸（米）", "2,700×700×400")]
    assert ctx["status"] == "NPC 舰船" and ctx["story"] == ["第一段。", "第二段。"]
    html = render_ship_card(ctx)
    assert "惩戒级无畏舰" in html and "玩家买不到也开不了" in html and "出现在：《42 中队》" in html
    assert "还没有进入游戏" not in html
    text = concept_where(ship, "惩戒级无畏舰 [NPC]")
    assert "NPC 舰船" in text and "第二段。" in text


async def test_npc_ships_searchable(tmp_path):
    from scdata.config import Settings
    from scdata.service import SCService

    svc = SCService(Settings(cache_dir=tmp_path, npc_ship_file=NPC_FILE))
    try:
        ships = svc.npc_ships()
        assert any(v["slug"] == "bengal" for v in ships)
    finally:
        await svc.close()
