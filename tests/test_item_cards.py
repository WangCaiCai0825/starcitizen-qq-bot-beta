from scdata.cards import render_item_card
from scdata.item_cards import item_card_context


def shield(name: str, hp: int, size: int = 2) -> dict:
    return {"name": name, "type": "Shield", "size": size, "grade": "B", "class": "Military",
            "shield": {"max_health": hp, "regen_rate": hp / 5, "regen_time": 5, "absorption": {"physical": {"max": 0.45}}}}


def test_shield_ranked_within_same_size():
    peers = [shield("A", 1000), shield("B", 2000), shield("C", 3000), shield("Huge", 99999, size=4)]
    item = {**shield("FullBlock", 3000), "description": {"zh_CN": "制造商：戈贡\n分类：军用\n\n可靠的护盾。"},
            "durability": {"health": 1800}, "mass": 1100}
    ctx = item_card_context(item, "完全格挡", peers)
    facts = {f["label"]: f for f in ctx["facts"]}
    assert facts["护盾值"]["compare"] == "同尺寸第 1/4" and facts["护盾值"]["level"] == "high"
    assert facts["回复速度"]["compare"] == "同尺寸第 1/4"
    assert facts["满充时间"]["width"] is None  # 非比较项不画条
    assert facts["物理吸收"]["value"] == "45%"
    assert ctx["peer_count"] == 4  # 只和同尺寸比较，含自己
    assert ctx["tags"] == ["护盾发生器", "S2", "B 级", "军用"]
    assert ctx["story"] == ["可靠的护盾。"]
    assert ("耐久", "1,800 HP") in ctx["common"]
    html = render_item_card(ctx)
    assert "完全格挡" in html and "FullBlock" in html and "暂无售卖记录" in html


def test_too_few_peers_no_bar():
    ctx = item_card_context(shield("Solo", 1000), None, [shield("Solo", 1000)])
    assert all(f["width"] is None for f in ctx["facts"])
    assert ctx["zh_name"] is None


def test_weapon_damage_type_translated():
    gun = {"name": "G", "type": "WeaponGun", "size": 3,
           "vehicle_weapon": {"damage_per_shot": 40, "rpm": 750, "range": 1900, "capacity": 0,
                              "damages": [{"name": "energy"}], "modes": [{"damage_per_second": 500}]}}
    facts = {f["label"]: f["value"] for f in item_card_context(gun, None, [])["facts"]}
    assert facts["伤害类型"] == "能量" and facts["弹药"] == "能量武器" and facts["DPS"] == "500.0"
