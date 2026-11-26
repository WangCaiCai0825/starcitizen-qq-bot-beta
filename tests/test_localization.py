import json

from scdata.localization import Localization, parse_ini, parse_labels

ZH_INI = """﻿vehicle_NameDRAK_Cutlass_Black=德雷克 黑弯刀
vehicle_NameDRAK_Cutlass_Black_desc=一艘多用途船
item_Nameklwe_rifle_energy_01=加伦特 步枪
item_Nameklwe_rifle_energy_01_short=加伦特
item_NameBEHR_LaserCannon_S2=M4A 激光加农炮
item_NamePlaceholder=<= PLACEHOLDER =>
items_commodities_agricium=艾格瑞金属
ui_SomethingElse=不相关
"""

EN_LABELS = {
    "﻿vehicle_NameDRAK_Cutlass_Black": "Drake Cutlass Black",
    "item_Nameklwe_rifle_energy_01": "Gallant Rifle",
    "item_Nameklwe_rifle_energy_01_tint02": "Gallant Rifle",
    "item_NameBEHR_LaserCannon_S2": "M4A Cannon",
    "items_commodities_agricium": "Agricium",
    "ui_SomethingElse": "Unrelated",
}


def test_parse_ini_keeps_only_name_keys():
    parsed = parse_ini(ZH_INI)
    assert parsed["vehicle_namedrak_cutlass_black"] == "德雷克 黑弯刀"
    assert "vehicle_namedrak_cutlass_black_desc" not in parsed
    assert "item_nameklwe_rifle_energy_01_short" not in parsed
    assert "item_nameplaceholder" not in parsed
    assert "ui_somethingelse" not in parsed


def test_lookups(tmp_path):
    zh_file = tmp_path / "global.ini"
    en_file = tmp_path / "labels.json"
    zh_file.write_text(ZH_INI, encoding="utf-8")
    en_file.write_text(json.dumps(EN_LABELS, ensure_ascii=False), encoding="utf-8")
    loc = Localization.from_files(zh_file, en_file)

    assert loc.vehicle_zh("DRAK_Cutlass_Black") == "德雷克 黑弯刀"
    # 类名对不上时退回按英文名找
    assert loc.vehicle_zh("DRAK_Cutlass_Black_BIS2950", "Drake Cutlass Black") == "德雷克 黑弯刀"
    assert loc.commodity_zh("agricium") == "艾格瑞金属"
    assert loc.zh_for_en("Unknown Thing") is None

    names = {p.en: p.zh for p in loc.item_names()}
    assert names == {"Gallant Rifle": "加伦特 步枪", "M4A Cannon": "M4A 激光加农炮"}


def test_parse_labels_ignores_non_string_values():
    assert parse_labels({"item_NameX": 3, "item_NameY": "Y"}) == {"item_namey": "Y"}


def test_mission_title_templates():
    from scdata.localization import parse_phrases

    zh_ini = "\n".join([
        "t1=让~mission(Location)处的不法分子据点失效",
        "t2=确保~mission(Location)安全",
        "t3=~mission(NearbyLocation)附近的边远前哨站",
        "t4=夺回~mission(Location)",
        "l1=小行星采矿基地",
        "r1=需要资源用于研究\n",
    ])
    en = {
        "t1": "Disable Outlaw Stronghold at ~mission(Location)",
        "t2": "Keep ~mission(Location) Safe",
        "t3": "Remote Outpost near ~mission(NearbyLocation)",
        "t4": "Rally at ~mission(Location)",
        "l1": "Asteroid Mining Base",
        "r1": "Need Resource for Research",
    }
    phrases, templates = parse_phrases(zh_ini, en)
    loc = Localization({}, {}, phrases, templates)
    # Wiki 的任务数据把占位符写成 [Location]
    assert loc.phrase_zh("Disable Outlaw Stronghold at [Location]") == "让[地点]处的不法分子据点失效"
    # 已经填好的标题套模板，填进去的地点也翻译
    assert loc.phrase_zh("Keep Asteroid Mining Base Safe") == "确保小行星采矿基地安全"
    # 嵌套：填进去的是另一个任务名
    assert loc.phrase_zh("Rally at Remote Outpost near [NearbyLocation]") == "夺回[附近地点]附近的边远前哨站"
    # 末尾多出来的换行去掉
    assert loc.phrase_zh("Need Resource for Research") == "需要资源用于研究"
    assert loc.phrase_zh("[Contractor|RecoverItemTitle]") == "物品回收委托"
    assert loc.phrase_zh("Bounty Nyx - Easy") is None
