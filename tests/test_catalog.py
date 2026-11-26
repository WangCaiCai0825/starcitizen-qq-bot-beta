from scdata.cards import render_catalog_card
from scdata.catalog import (
    CATEGORIES,
    build_rows,
    catalog_entries,
    family_key,
    group_summary,
    paginate,
    parse_request,
    select_items,
)

SHIELDS = next(c for c in CATEGORIES if c.name == "护盾")
WEAPONS = next(c for c in CATEGORIES if c.name == "手持武器")
HELMETS = next(c for c in CATEGORIES if c.name == "头盔")
NO_ZH = lambda _: None  # noqa: E731


def shield(name: str, size: int, hp: int, price: int | None = None, grade: str = "A", cls: str = "Military") -> dict:
    return {
        "name": name,
        "size": size,
        "grade": grade,
        "class": cls,
        "shield": {"max_health": hp, "regen_rate": hp / 10},
        "uex_prices": {"purchase": [{"price_buy": price}] if price else []},
    }


def rifle(name: str, class_name: str, price: int | None = None, kind: str = "Assault Rifle") -> dict:
    return {
        "name": name, "class_name": class_name, "size": 2, "type": "WeaponPersonal", "sub_type": "Medium",
        "personal_weapon": {"type": kind, "damage_per_shot": 12, "rpm": 810, "magazine_size": 40},
        "uex_prices": {"purchase": [{"price_buy": price}] if price else []},
    }


def helmet(name: str, class_name: str, weight: str, price: int | None = None) -> dict:
    return {
        "name": name, "class_name": class_name, "size": 1, "type": "Char_Armor_Helmet", "sub_type": weight,
        "suit_armor": {"damage_resistance": {"physical": {"multiplier": 0.8}}},
        "temperature_resistance": {"min": -38, "max": 68},
        "uex_prices": {"purchase": [{"price_buy": price}] if price else []},
    }


def test_parse_request():
    assert parse_request("护盾").category.name == "护盾"
    assert parse_request("盾 S2").group.label == "S2"
    assert parse_request("护盾 S0").group.label == "S0"
    assert parse_request("量子 3").category.item_type == "QuantumDrive"
    assert parse_request("鱼雷").category.name == "导弹"
    assert parse_request("护盾 很大").group is None
    assert parse_request("手持武器 狙击").group.label == "狙击步枪"
    assert parse_request("枪 喷子").group.label == "霰弹枪"
    assert parse_request("头盔 重").group.label == "重型"
    assert parse_request("飞船") is None
    assert parse_request("") is None


def test_select_items_dedupes_and_filters():
    items = [
        shield("FR-66", 1, 3000),
        shield("FR-66", 1, 3000, price=50000),  # 同名里优先保留有售卖记录的
        shield("<= PLACEHOLDER =>", 1, 1),
        shield("Castra", 0, 1500),  # S0 是地面载具用的真实组件，要保留
        {"name": "No Size", "size": None},
        shield("Palisade", 2, 6000),
    ]
    picked = select_items(items, None)
    assert sorted(i["name"] for i in picked) == ["Castra", "FR-66", "Palisade"]
    assert next(i for i in picked if i["name"] == "FR-66")["uex_prices"]["purchase"]
    assert [i["name"] for i in select_items(items, 2)] == ["Palisade"]
    assert [i["name"] for i in select_items(items, 0)] == ["Castra"]


def test_component_entries_grouped_by_size_and_sorted():
    items = [shield("Weak", 1, 1000), shield("Strong", 1, 5000, price=12345), shield("Big", 2, 9000, cls="Civilian", grade="C")]
    entries = catalog_entries(SHIELDS, items, {"Strong": "强力"}.get)
    rows = build_rows(SHIELDS, entries)
    assert [r["name"] for r in rows] == ["强力", "Weak", "Big"]
    assert [r["group"] for r in rows] == ["S1", "S1", "S2"]
    assert rows[0]["en"] == "Strong" and rows[0]["price"] == "12,345" and rows[0]["stats"] == ["5,000", "500/s"]
    assert rows[1]["price"] == "-"
    assert rows[2]["tags"] == "C 级 · 民用"
    assert group_summary(entries) == "S1 2 种、S2 1 种"
    only_s2 = catalog_entries(SHIELDS, items, NO_ZH, parse_request("护盾 2").group)
    assert [e.name for e in only_s2] == ["Big"]


def test_family_key():
    assert family_key({"class_name": "behr_rifle_ballistic_01_black02"}) == "behr_rifle_ballistic_01"
    assert family_key({"class_name": "behr_rifle_ballistic_01"}) == "behr_rifle_ballistic_01"
    assert family_key({"class_name": "rsi_explorer_armor_light_helmet_01_01_17"}) == "rsi_explorer_armor_light_helmet_01"
    assert family_key({"class_name": "cds_armor_heavy_core_02_01_xenothreat"}) == "cds_armor_heavy_core_02"


def test_weapon_variants_merged_into_base():
    items = [
        rifle("P4-AR Rifle", "behr_rifle_ballistic_01"),
        rifle('P4-AR "Warhawk" Rifle', "behr_rifle_ballistic_01_green01", price=4138),
        rifle('P4-AR "Boneyard" Rifle', "behr_rifle_ballistic_01_white02", price=5000),
        rifle("Arrowhead Sniper Rifle", "klwe_sniper_energy_01", kind="Sniper Rifle"),
    ]
    entries = catalog_entries(WEAPONS, items, {"P4-AR Rifle": "P4-AR 步枪"}.get)
    rows = build_rows(WEAPONS, entries)
    assert [(r["group"], r["name"], r["tags"], r["price"]) for r in rows] == [
        ("突击步枪", "P4-AR 步枪", "3 款配色", "4,138"),  # 价格取所有配色里最便宜的
        ("狙击步枪", "Arrowhead Sniper Rifle", "", "-"),
    ]
    assert rows[0]["stats"] == ["162.0", "12.0", "40"]


def test_armor_without_base_uses_common_name_and_weight_groups():
    items = [
        helmet("Venture Helmet White", "rsi_explorer_armor_light_helmet_01_01_01", "Light"),
        helmet("Venture Helmet Red", "rsi_explorer_armor_light_helmet_01_01_02", "Light", price=900),
        helmet("Antium Helmet", "cds_armor_heavy_helmet_01", "Heavy", price=12000),
    ]
    zh = {"Venture Helmet White": "冒险者 头盔 白色", "Venture Helmet Red": "冒险者 头盔 红色"}.get
    rows = build_rows(HELMETS, catalog_entries(HELMETS, items, zh))
    assert [(r["group"], r["name"], r["en"], r["tags"]) for r in rows] == [
        ("轻型", "冒险者 头盔", "Venture Helmet", "2 款配色"),
        ("重型", "Antium Helmet", "", ""),
    ]
    assert rows[0]["stats"] == ["20%", "-38~68℃", "-"]


def test_render_keeps_group_order():
    rows = [{"group": g, "name": g, "en": "", "tags": "", "stats": ["1"], "price": "-"} for g in ("S2", "S10")]
    html = render_catalog_card("机炮", None, ["DPS"], rows)
    assert html.index("<h2>S2") < html.index("<h2>S10")
    assert "机炮清单 · S0" in render_catalog_card("机炮", "S0", ["DPS"], [])


def test_paginate_breaks_between_groups_then_inside_large_groups():
    rows = [{"group": "S0"}] * 2 + [{"group": "S1"}] * 22 + [{"group": "S2"}] * 22 + [{"group": "S3"}] * 14 + [{"group": "S4"}] * 4
    pages = paginate(rows, per_page=25)
    assert [len(p) for p in pages] == [24, 22, 18]
    assert {r["group"] for r in pages[0]} == {"S0", "S1"}
    assert [len(p) for p in paginate([{"group": "S3"}] * 31, per_page=25)] == [25, 6]
    assert paginate([], per_page=25) == []
    # 略超上限的分组整组保留，不拆出零碎的图
    three = [{"group": "轻型"}] * 26 + [{"group": "中型"}] * 28 + [{"group": "重型"}] * 26
    assert [len(p) for p in paginate(three, per_page=25)] == [26, 28, 26]


def test_beam_weapon_damage():
    from scdata.catalog import personal_damage, personal_dps

    beam = {"personal_weapon": {"damage_per_shot": 0, "rpm": None,
                                "damages": [{"damage": 13}, {"damage": 5}, {"damage": 3}],
                                "modes": [{"damage_per_second": 260}, {"damage_per_second": 210}]}}
    assert personal_damage(beam) == 21
    assert personal_dps(beam) == 260
    plain = {"personal_weapon": {"damage_per_shot": 12, "rpm": 810, "modes": [{}]}}
    assert personal_dps(plain) == 162


def test_same_name_across_families_merged():
    # 真实数据：另外两个系列只有带配色后缀的名字，取共同部分后也叫 Fortifier Helmet
    items = [
        helmet("Fortifier Helmet", "rrs_armor_heavy_helmet_01", "Heavy"),
        helmet("Fortifier Helmet Black", "rrs_armor_heavy_helmet_02_01", "Heavy", price=5000),
        helmet("Fortifier Helmet Red", "rrs_armor_heavy_helmet_02_02", "Heavy"),
        helmet("Fortifier Helmet Woodland", "rrs_armor_heavy_helmet_03_01", "Heavy", price=4000),
        helmet("Fortifier Helmet Tan", "rrs_armor_heavy_helmet_03_02", "Heavy"),
    ]
    [entry] = catalog_entries(HELMETS, items, NO_ZH)
    assert entry.name == "Fortifier Helmet" and entry.variants == 5 and entry.price == 4000


def test_attachment_effects():
    from scdata.catalog import attachment_effect

    sight = {"sub_type": "IronSight", "iron_sight": {"zoom_scale": 8}, "weapon_modifier": {"aim": {"second_zoom_scale": 1}}}
    assert attachment_effect(sight) == "1x / 8x"
    assert attachment_effect({"sub_type": "Magazine", "magazine": {"max_ammo_count": 40}}) == "40 发"
    barrel = {"sub_type": "Barrel", "stabilizer": {"aim_recoil_change": -0.3, "visual_recoil_change": -0.2, "spread_change": 0}}
    assert attachment_effect(barrel) == "后坐 -30% · 画面晃动 -20%"
    laser = {"sub_type": "BottomAttachment", "laser_pointer": {"range": 20}, "weapon_modifier": {"spread": {"min_change": -0.11}}}
    assert attachment_effect(laser) == "激光 20 m · 散布 -11%"
    assert attachment_effect({"sub_type": "Utility"}) is None


def test_quoted_skin_names_merged():
    from scdata.catalog import strip_variant

    assert strip_variant('FarSight "Darkwave" (8x Telescopic)') == "FarSight (8x Telescopic)"
    assert strip_variant("远景 暗潮（8倍光学）") == "远景 暗潮（8倍光学）"  # 中文译名没有引号时保持不变
    assert strip_variant("加伦特 步枪 “红线”") == "加伦特 步枪"
    attachments = next(c for c in CATEGORIES if c.name == "配件")
    sights = [
        {"name": n, "class_name": c, "size": 3, "sub_type": "IronSight", "iron_sight": {"zoom_scale": 8},
         "uex_prices": {"purchase": [{"price_buy": p}] if p else []}}
        for n, c, p in [
            ("FarSight (8x Telescopic)", "optics_tsco_x8_s3", 1750),
            ('FarSight "Darkwave" (8x Telescopic)', "optics_tsco_x8_s3_darkwave", 1600),
            ('FarSight "Snow Camo" (8x Telescopic)', "optics_tsco_x8_s3_snow", None),
        ]
    ]
    zh = {"FarSight (8x Telescopic)": "远景（8倍光学）", 'FarSight "Darkwave" (8x Telescopic)': "远景 暗潮（8倍光学）"}.get
    # 涂装款排在前面时，也要用基础款的名字和译名
    [entry] = catalog_entries(attachments, list(reversed(sights)), zh)
    assert entry.name == "FarSight (8x Telescopic)" and entry.zh == "远景（8倍光学）"
    assert entry.variants == 3 and entry.price == 1600
    # 没有基础款时，用去掉涂装名后的英文名查中文名
    [entry] = catalog_entries(attachments, sights[1:], zh)
    assert entry.name == "FarSight (8x Telescopic)" and entry.zh == "远景（8倍光学）" and entry.variants == 2
