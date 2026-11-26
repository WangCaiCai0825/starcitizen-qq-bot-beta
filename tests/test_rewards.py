from scdata.card_builder import load_rewards
from scdata.panels import concierge_context, referral_context


def facts(ctx):
    return {f["k"]: f["v"] for f in ctx["facts"] if f}


def test_number_parsing():
    from src.plugins.sc_query.rewards import number

    assert number("12人") == 12 and number("$3,000") == 3000 and number("1.5k") == 1500 and number("2万") == 20000
    assert number("") is None


def test_referral_progress():
    data = load_rewards()["referral"]
    ctx = referral_context(data, 12)
    rows = ctx["sections"][0]["rows"]
    states = [r[-1]["v"] for r in rows]
    assert states[:10] == ["已达成"] * 10 and states[10] == "下一档" and states[11] == ""
    assert ctx["notice"] == "再邀请 3 人到下一档（15 人）" and facts(ctx)["已邀请"] == "12 人"
    assert len(referral_context(data)["sections"][0]["rows"][0]) == 3  # 配图、人数、奖励；不带人数时没有进度列
    assert [s["title"] for s in referral_context(data)["sections"]] == ["新版奖励", "旧版奖励（军衔制）", "规则"]


def test_concierge_progress():
    data = load_rewards()["concierge"]
    ctx = concierge_context(data, 3000)
    assert facts(ctx)["当前称号"] == "舰队上将（Grand Admiral）"
    assert ctx["notice"] == "再消费 $2,000 升到太空元帅（Space Marshal）"
    assert facts(concierge_context(data, 500))["当前称号"] == "还没进礼宾"
    assert concierge_context(data, 30000)["notice"] == "已经是最高档了"


def test_same_name_items_pick_plain_and_fix_shops():
    from scdata.service import pick_same_name, split_size

    shops = {"purchase": [{"terminal_name": "Orison"}]}
    items = [
        {"name": "Revenant Gatling", "size": 6, "class_name": "Bengal_BallisticGatling_S6"},
        {"name": "Revenant Gatling", "size": 3, "class_name": "ANVL_BallisticGatling_Bespoke", "uex_prices": shops},
        {"name": "Revenant Gatling", "size": 4, "class_name": "APAR_BallisticGatling_S4"},
    ]
    chosen = pick_same_name(items)
    # 不指定尺寸：选普通款，挂错在专属款上的售卖地点挪到最接近的普通款（S4）
    assert chosen["size"] == 4 and chosen["uex_prices"] == shops
    assert chosen["_same_name_sizes"] == [{"size": 3, "bespoke": True}, {"size": 6, "bespoke": False}]
    assert pick_same_name(items, 6)["size"] == 6 and pick_same_name(items, 5) is None
    assert split_size("亡魂加特林 S6") == (6, "亡魂加特林") and split_size("亡魂加特林S4") == (4, "亡魂加特林")
    assert split_size("P4-AR") == (None, "P4-AR") and split_size("S3") == (None, "S3")


def test_manufacturer_card_strips_only_maker_prefix():
    from scdata.panels import manufacturer_context
    from scdata.service import SCService

    maker = {"code": "DRAK", "zh": "德雷克行星际", "en": "Drake Interplanetary", "desc": "便宜实惠", "ships": [
        {"name": "Cutlass Black", "zh": "德雷克 黑弯刀", "size": 3, "ground": False},
        {"name": "Cutlass Black PYAM Exec", "zh": "黑弯刀 焰火联合 行政版", "size": 3, "ground": False},
        {"name": "Mule", "zh": "德雷克 骡", "size": 0, "ground": True},
    ]}
    ctx = manufacturer_context(maker, {"cutlass black": 110.0})
    chips = {sec["title"]: sec["entries"] for sec in ctx["sections"] if sec["kind"] == "chips"}
    assert chips["中型（3 级）"] == ["黑弯刀 $110", "黑弯刀 焰火联合 行政版"] and chips["地面载具"] == ["骡"]
    makers = [maker, {"code": "ANVL", "zh": "铁砧航天", "en": "Anvil Aerospace", "ships": []}]
    find = SCService.find_manufacturer
    assert find(None, makers, "铁砧")["code"] == "ANVL" and find(None, makers, "drak")["code"] == "DRAK"
    assert find(None, makers, "anvil")["code"] == "ANVL" and find(None, makers, "随便") is None


def test_concept_matrix_parts_and_store_price():
    from scdata.cards import matrix_armament, matrix_components
    from scdata.panels import _store_price

    entry = {"compiled": {"RSIWeapon": {"turrets": [{"name": "S8 Weapon", "size": "8", "mounts": "8", "quantity": "2"}],
                                        "missiles": [{"name": "TBD Missile", "size": "-", "mounts": "1", "quantity": "1"}]},
                          "RSIModular": {"power_plants": [{"name": "Power Plant", "size": "C", "mounts": "6", "quantity": "1"}]}}}
    [turrets, missiles] = matrix_armament(entry)
    assert turrets["weapons"] == [{"count": 8, "size_label": "S8", "name": "武器炮塔（每座 2 门）"}]
    assert missiles["weapons"][0]["name"] == "待定导弹" and missiles["weapons"][0]["size_label"] == ""
    assert matrix_components(entry)[0]["weapons"] == [{"count": 6, "size_label": "主力级", "name": "发电机"}]
    assert _store_price({"prospector": 155.0}, "MISC Prospector") == 155.0 and _store_price({}, "X") is None


def test_zh_shortcuts_drop_middle_class_words():
    from scdata.service import _zh_shortcuts

    assert _zh_shortcuts("战神 星际战斗机 地狱火")[:2] == ["战神 地狱火", "战神地狱火"]
    assert _zh_shortcuts("黑弯刀") == [] and _zh_shortcuts(None) == []
    assert "流星维克洛特别版" in _zh_shortcuts("流星 维克洛鬼祟特别版") and "流星维克洛" in _zh_shortcuts("流星 维克洛鬼祟特别版")
