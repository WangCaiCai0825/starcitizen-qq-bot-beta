from scdata.cards import clean_story, render_ship_card, ship_card_context, vehicle_armament, vehicle_components


def _gun(name: str, size: int) -> dict:
    return {"name": "hardpoint_class_2", "equipped_item": {"name": name, "type": "WeaponGun", "size": size}}


def _mount(port_name: str, category: str, *guns: dict) -> dict:
    return {
        "name": port_name,
        "category_label": category,
        "equipped_item": {"name": "Gimbal", "type": "Turret", "size": 3, "ports": list(guns)},
    }


VEHICLE = {
    "game_name": "Test Ship",
    "size_class": 3,
    "ports": [
        _mount("hardpoint_nose", "Turrets", _gun("CF-337 Panther Repeater", 3)),
        _mount("hardpoint_wing_l", "Turrets", _gun("CF-337 Panther Repeater", 3)),
        _mount("hardpoint_turret_top", "Manned Turrets", _gun("M6A Cannon", 4), _gun("M6A Cannon", 4)),
        _mount("hardpoint_remote_bottom", "Remote Turrets", _gun("CF-337 Panther Repeater", 3)),
        _mount("hardpoint_remote_tractor", "Remote Turrets",
               {"name": "w", "equipped_item": {"name": "SureGrip S1 Tractor Beam", "type": "TractorBeam", "size": 1}}),
        {
            "name": "hardpoint_pylon",
            "category_label": "Missile & Bomb Racks",
            "equipped_item": {
                "name": "Rack",
                "type": "MissileLauncher",
                "ports": [{"name": f"m{i}", "equipped_item": {"name": "Arrester III Missile", "type": "Missile", "size": 3}} for i in range(4)],
            },
        },
        {"name": "hardpoint_shield", "category_label": "Shields", "equipped_item": {"name": "FR-66", "type": "Shield"}},
        {"name": "hardpoint_empty", "category_label": "Turrets", "equipped_item": None},
    ],
    "turrets": {"remote": [{"hardpoint_name": "hardpoint_remote_bottom", "is_pilot_slaveable": True}]},
}

ZH = {"CF-337 Panther Repeater": "CF-337 黑豹 能量速射炮", "M6A Cannon": "M6A 激光加农炮"}


def test_armament_groups_by_operator():
    groups = {g["title"]: [(w["count"], w["size"], w["name"]) for w in g["weapons"]] for g in vehicle_armament(VEHICLE, ZH.get)}
    assert list(groups) == ["主驾驶控制", "遥控炮塔\n主驾驶可接管", "载人炮塔", "遥控炮塔", "导弹 · 主驾驶"]
    assert groups["主驾驶控制"] == [(2, 3, "CF-337 黑豹 能量速射炮")]
    assert groups["遥控炮塔\n主驾驶可接管"] == [(1, 3, "CF-337 黑豹 能量速射炮")]
    assert groups["载人炮塔"] == [(2, 4, "M6A 激光加农炮")]
    assert groups["遥控炮塔"] == [(1, 1, "SureGrip S1 Tractor Beam（牵引光束）")]
    assert groups["导弹 · 主驾驶"] == [(4, 3, "Arrester III Missile")]


def test_multiple_turrets_only_count_weapons():
    two_manned = {**VEHICLE, "ports": [VEHICLE["ports"][2], {**VEHICLE["ports"][2], "name": "hardpoint_turret_bottom"}]}
    [group] = vehicle_armament(two_manned, ZH.get)
    assert group["title"] == "载人炮塔"
    assert [(w["count"], w["size"]) for w in group["weapons"]] == [(4, 4)]


def test_bars_rank_within_size_and_render():
    v = {**VEHICLE, "slug": "test-ship", "speed": {"scm": 300, "max": 1000}, "cargo_capacity": 10, "health": 5000}
    peers = {3: {
        # 自己（按 slug）不重复计入
        "scm": [("test-ship", 300), ("a", 200), ("b", 100)],
        "max": [("a", 1200), ("b", 800)],
        "cargo": [("a", 40), ("b", 20)],
        "health": [("a", 5000)],
    }}
    ctx = ship_card_context(v, "测试船", peers, ZH.get)
    bars = {b["label"]: b for b in ctx["bars"]}
    assert bars["巡航速度"]["compare"] == "同尺寸第 1/3" and bars["巡航速度"]["level"] == "high"
    assert bars["巡航速度"]["width"] == 100
    assert bars["最大速度"]["compare"] == "同尺寸第 2/3" and bars["最大速度"]["level"] == "mid"
    assert bars["货舱"]["compare"] == "同尺寸第 3/3" and bars["货舱"]["level"] == "low"
    assert bars["船体"]["compare"] == "同尺寸第 1/2"  # 并列算同名次
    assert bars["护盾"]["width"] == 0  # 没有数值时不画条
    html = render_ship_card(ctx)
    assert "测试船" in html and "主驾驶可接管" in html and "S4" in html


def test_clean_story_drops_header_lines():
    text = "制造商：德雷克行星际\n定位：轻型战斗机 / 中型货运\n\n德雷克宣称黑弯刀低成本易维护。\n第二段。"
    assert clean_story(text) == ["德雷克宣称黑弯刀低成本易维护。", "第二段。"]
    assert clean_story(None) == []


def test_story_section_only_when_requested():
    assert "背景" not in render_ship_card(ship_card_context(VEHICLE, "测试船", {}))
    html = render_ship_card(ship_card_context(VEHICLE, "测试船", {}, story="定位：测试\n很久很久以前。"))
    assert "<h2>背景</h2>" in html and "很久很久以前。" in html and "定位：测试" not in html


def test_components_grouped_with_grade_and_class():
    def comp(port: str, category: str, name: str, size: int, grade: str, cls: str) -> dict:
        return {"name": port, "category_label": category,
                "equipped_item": {"name": name, "size": size, "grade": grade, "class": cls}}

    v = {"ports": [
        comp("hardpoint_cooler_left", "Coolers", "ColdSnap", 2, "C", "Civilian"),
        comp("hardpoint_cooler_right", "Coolers", "ColdSnap", 2, "C", "Civilian"),
        comp("hardpoint_shield", "Shields", "FR-66", 2, "A", "Military"),
        comp("hardpoint_power_plant", "Power Plants", "DayBreak", 2, "C", "Civilian"),
        {"name": "hardpoint_qed", "category_label": "QED", "equipped_item": None},
    ]}
    groups = vehicle_components(v, {"ColdSnap": "冷霜"}.get)
    assert [g["title"] for g in groups] == ["发电机", "护盾", "冷却器"]
    assert groups[2]["parts"] == [{"count": 2, "size": 2, "name": "冷霜", "tags": "C 级 · 民用"}]
    assert groups[1]["parts"][0]["tags"] == "A 级 · 军用"


def test_concept_card_shows_matrix_specs_only():
    from sc_mocks import CONCEPTS
    from scdata.cards import concept_card_context, render_ship_card

    ctx = concept_card_context(CONCEPTS[0], "德雷克 海妖", "游戏内介绍。", ["黑弯刀"])
    assert ctx["status"] == "概念阶段"
    assert ctx["tags"] == ["主力舰", "轻型航母"]  # 定位用英文查译名，不用机翻
    assert dict(ctx["facts"]) == {"船员": "最多 10", "货舱": "3,792 SCU", "尺寸（米）": "270×104×64", "官网": "暂未开售"}
    html = render_ship_card(ctx)
    assert "还没有进入游戏" in html and "黑弯刀" in html and "游戏内介绍。" in html
    assert "同尺寸飞船中位数" not in html and "游戏内租赁" not in html


def test_slaved_turret_goes_to_copilot_or_bridge():
    from scdata.cards import pilot_dps

    gun = {"type": "WeaponGun", "name": "CF-337 Panther Repeater", "size": 3,
           "vehicle_weapon": {"modes": [{"damage_per_second": 545.6}]}}
    polaris = {
        "crew": {"max": 14},
        "is_spaceship": True,
        "weaponry": {"pilot_dps": 2182.4},
        "turrets": {"remote": [{"hardpoint_name": "turret_bottom", "is_pilot_slaveable": True}]},
        "ports": [
            {"name": "hardpoint_seat_pilot"},
            {"name": "hardpoint_seat_copilot"},
            {"name": "turret_bottom", "category_label": "Remote Turrets",
             "equipped_item": {"type": "Turret", "ports": [{"equipped_item": gun}] * 4}},
            {"name": "hardpoint_missile_rack_left", "category_label": "Missile & Bomb Racks",
             "equipped_item": {"type": "Missile", "name": "Arrester III Missile", "size": 3}},
            {"name": "hardpoint_torpedo_left", "category_label": "Missile & Bomb Racks",
             "equipped_item": {"type": "Missile", "name": "VT-T10 Torpedo", "size": 10}},
        ],
    }
    titles = [g["title"] for g in vehicle_armament(polaris, ZH.get)]
    assert titles == ["遥控炮塔\n副驾驶可接管", "导弹 · 主驾驶", "鱼雷"]
    # Wiki 的主驾驶 DPS 全是这座炮塔，归副驾驶以后主驾驶没有武器
    assert pilot_dps(polaris) == (None, True)
    # 舰桥席位（600i、890 跃动）
    bridge = {**polaris, "ports": [{"name": "hardpoint_seat_bridge_left"}, *polaris["ports"][2:3]]}
    assert [g["title"] for g in vehicle_armament(bridge, ZH.get)] == ["遥控炮塔\n舰桥席位可接管"]
    # 只有主驾驶一个飞行座位
    solo = {**polaris, "ports": [{"name": "hardpoint_seat_pilot"}, *polaris["ports"][2:3]]}
    assert [g["title"] for g in vehicle_armament(solo, ZH.get)] == ["遥控炮塔\n主驾驶可接管"]
    assert pilot_dps(solo) == (2182.4, False)
