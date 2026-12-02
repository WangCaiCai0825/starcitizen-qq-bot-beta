from scdata.blueprints import blueprint_context

ZH = {"Lindinium": "林登金", "Feynmaline": "熵瞬晶"}.get


def _mission(title: str, chance: float, uuid: str, debug: str = "") -> dict:
    return {"title": title, "chance": chance, "debug_name": debug, "web_url": f"https://api.star-citizen.wiki/missions/{uuid}"}


def test_blueprint_context_like_fullblock():
    bp = {
        "craft_time_seconds": 930,
        "is_available_by_default": False,
        "unlocking_missions_count": 1,
        "ingredients": [
            {"name": "Lindinium", "kind": "resource", "quantity_scu": 3.0999999999999996},
            {"name": "Feynmaline", "kind": "item", "quantity": 170},
        ],
        "dismantle": {"time_seconds": 15, "efficiency": 0.5},
        "summary_properties": [{"label": "Integrity"}, {"label": "Max. Shield Strength"}],
        "unlocking_missions": [_mission("Assist Vessel Tranquility", 1, "m1", "InterSec_Nyx_TSG_Solo")],
    }
    missions = {"m1": {"mission_giver": "InterSec Defense Solutions", "star_systems": []}}
    ctx = blueprint_context(bp, missions, ZH)
    assert ctx["time"] == "15 分 30 秒" and ctx["unlock"] == "需要完成任务解锁"
    assert [(m["name"], m["en"], m["amount"]) for m in ctx["materials"]] == [
        ("林登金", "Lindinium", "3.1 SCU"), ("熵瞬晶", "Feynmaline", "× 170"),
    ]
    assert ctx["quality"] == "耐久、护盾强度" and ctx["dismantle"] == "15 秒，回收 50%"
    # Wiki 没给星系时从任务内部名称里取
    assert ctx["missions"] == [{
        "title": "Assist Vessel Tranquility", "title_en": "", "variants": "", "giver": "InterSec Defense Solutions",
        "where": "Nyx", "conditions": "奖励池触发率 100%",
    }]


def test_missions_merged_sorted_and_limited():
    entries = [_mission("Common Job", 0.25, f"c{i}") for i in range(3)]
    entries += [_mission(f"Rare {i}", 0.1, f"r{i}") for i in range(7)] + [_mission("Sure Thing", 1, "s")]
    missions = {
        "c0": {"mission_giver": "Hurston", "star_systems": ["Stanton"]},
        "c1": {"mission_giver": "Hurston", "star_systems": ["Pyro"]},
        "s": {"min_standing": {"name": "Contractor", "min_reputation": 2200}},
    }
    ctx = blueprint_context({"unlocking_missions": entries, "unlocking_missions_count": 11}, missions, ZH)
    rows = ctx["missions"]
    assert [r["title"] for r in rows[:2]] == ["Sure Thing", "Common Job"]
    assert rows[0]["conditions"] == "奖励池触发率 100% · 声望 ≥ Contractor"
    assert rows[1]["variants"] == "3 个变体" and rows[1]["where"] == "Stanton、Pyro"
    assert len(rows) == 6 and ctx["missions_more"] == 3


def test_default_and_unknown_unlock():
    assert blueprint_context(None, {}, ZH) is None
    assert blueprint_context({"is_available_by_default": True}, {}, ZH)["unlock"] == "默认可用"
    assert blueprint_context({}, {}, ZH)["unlock"] == "获取方式暂未收录"
