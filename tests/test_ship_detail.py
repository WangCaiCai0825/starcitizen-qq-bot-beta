from scdata.ship_detail import render_ship_detail, ship_detail_context

GUN = {"type": "WeaponGun", "name": "M6A Cannon", "size": 4,
       "vehicle_weapon": {"modes": [{"damage_per_second": 1025.5}], "damage_per_shot": 615.3, "rpm": 100, "range": 2799}}
SHIP = {
    "name": "890 Jump", "game_name": "Origin 890 Jump", "msrp": 950, "health": 153200, "size_class": 6,
    "manufacturer": {"name": "Origin Jumpworks"},
    "armor": {"health": 32640, "damage_physical": 0.75, "damage_energy": 0.6, "damage_distortion": 1},
    "shield": {"hp": 720000, "regeneration": 52800, "regeneration_time": 13.64, "face_type": "Quadrant",
               "absorption": {"physical": {"minimum": 0, "maximum": 0.45}},
               "resistance": {"physical": {"minimum": 0, "maximum": 0.25}}},
    "insurance": {"claim_time": 67.5, "expedite_time": 22.5, "expedite_cost": 33750},
    "curated_data": {"original_pledge_price": 600, "pledge_availability": "Quantity-limited sales", "added_in_version": "Alpha 3.6.2"},
    "weaponry": {"turret_dps": 5268.9, "turret_sustained_dps": 3007, "total_missile_damage": 71680},
    "weapon_snapshot": {"missile_count": 40, "turrets_manned_count": 2, "turrets_remote_count": 13},
    "ports": [
        {"name": "turret_left", "category_label": "Manned Turrets", "equipped_item": {"type": "Turret", "ports": [
            {"name": "gun", "equipped_item": GUN}, {"name": "gun2", "equipped_item": GUN}]}},
        {"name": "shield_l", "category_label": "Shields", "equipped_item": {
            "type": "Shield", "name": "Glacis", "size": 4, "grade": "A", "class": "Industrial", "shield": {"max_health": 360000}}},
        {"name": "cm", "category_label": "Counter Measures", "equipped_item": {
            "type": "WeaponDefensive", "name": "Joker Defcon Flares Ammo", "vehicle_weapon": {"capacity": 25}}},
    ],
    "speed": {"scm": 110, "max": 915, "zero_to_scm": 4.42},
    "agility": {"pitch": 10, "pitch_boosted": 15},
    "cooling": {"generation_segments": 130, "used_segments_shields": 78},
    "power": {"generation_segments": 27, "used_segments_shields": 54},
    "cargo_capacity": 388,
    "cargo_grids": [{"scu": 288, "width": 7.5, "length": 15, "height": 5}, {"scu": 30, "max_scu_box": 16}],
    "version": "4.10.2-LIVE.12881860",
}
ZH = {"M6A Cannon": "M6A 激光加农炮", "Glacis": "斜堤"}.get


def test_detail_context():
    ctx = ship_detail_context(SHIP, "起源 890 跃动", ZH, loaners=["85X"])
    assert ctx["hp_bar"] == [("船体", 153200), ("装甲", 32640), ("护盾", 720000)]
    prices = dict(ctx["acquisition"]["prices"])
    assert prices["官网价格"] == "$950" and prices["原始众筹价"] == "$600" and prices["官网销售"] == "限量销售"
    assert dict(ctx["acquisition"]["insurance"])["加急费用"] == "33,750 aUEC"
    [group] = ctx["armament"]
    assert group["title"] == "载人炮塔"
    assert group["weapons"] == [{"count": 2, "size": 4, "name": "M6A 激光加农炮",
                                 "stats": "DPS 1,025.5 · 单发伤害 615.3 · 射速 100 rpm · 射程 2,799 m"}]
    summary = dict(ctx["weapon_summary"])
    assert summary["导弹"] == "40 枚 · 总伤害 71,680" and summary["反制措施"] == "干扰弹 ×1（每个 25 发）"
    assert [(r["label"], r["value"], r["level"]) for r in ctx["defense"]["armor"]] == [
        ("物理", "-25%", "good"), ("能量", "-40%", "good"), ("畸变", "0%", ""),
    ]
    assert ctx["defense"]["shield_table"] == [{"label": "物理", "absorption": "0~45%", "resistance": "0~25%"}]
    [comp] = ctx["components"]
    assert comp["name"] == "斜堤" and comp["tags"] == "A 级 · 工业" and comp["stats"].startswith("护盾值 360,000 HP")
    # 只画冷却占用（耗电口径和发电量对不上）
    assert [s["label"] for s in ctx["signatures"]["systems"]] == ["冷却"]
    assert [(g["scu"], g["box"]) for g in ctx["cargo"]["grids"]] == [("288", None), ("30", "16")]


def test_detail_renders_two_parts():
    ctx = ship_detail_context(SHIP, "起源 890 跃动", ZH, story="一段背景。")
    one, two = render_ship_detail(ctx, 1), render_ship_detail(ctx, 2)
    assert "1/2 战斗篇" in one and "M6A 激光加农炮" in one and "飞行性能" not in one
    assert "2/2 系统篇" in two and "斜堤" in two and "一段背景。" in two and "武器配置" not in two


def test_cargo_grids_drawn_in_3d_and_merged():
    from scdata.ship_detail import cargo

    same = {"scu": 96, "width": 5, "length": 7.5, "height": 5, "max_scu_box": 16, "external": True}
    ship = {"cargo_capacity": 400, "cargo_grids": [same, dict(same), {"scu": 8, "width": 5, "length": 1.25, "height": 2.5}]}
    big, small = cargo(ship)["grids"]
    assert big["count"] == 2 and big["cells"] == "4×6×4" and small["cells"] == "4×1×2"
    assert big["svg"].startswith("<svg") and "<polygon" in big["svg"]
    # 共用比例：大格子画得比小格子大
    width = lambda svg: float(svg.split('width="')[1].split('"')[0])  # noqa: E731
    assert width(big["svg"]) > width(small["svg"])
    # 没有尺寸的格子不画图
    assert cargo({"cargo_grids": [{"scu": 30, "max_scu_box": 16}]})["grids"][0]["svg"] is None
