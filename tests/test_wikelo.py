from scdata.localization import Localization
from scdata.wikelo import build_contracts, category_of, detail_context, list_context, search

RAW = [
    {
        "uuid": "1", "title": "Peregrine Wikelo Mod", "description": "Bring me things.", "once_only": False,
        "hauling_orders": [{"name": "Wikelo Favor", "min_amount": 4}, {"name": "Carinite", "min_amount": 2}],
        "reward_items": [{"name": "Aegis Sabre Peregrine Wikelo Speedy Special"}],
        "reputation_gained": [{"amount": 30}],
        "prerequisite_groups": [{"missions": [{"title": "Wikelo Arrive to System"}]}],
    },
    {
        "uuid": "2", "title": "Big Style LMG", "description": None, "once_only": True,
        "hauling_orders": [{"name": "Carinite", "min_amount": 10}],
        "reward_items": [{"name": "F55 LMG"}], "reputation_gained": [],
    },
    {
        "uuid": "3", "title": "Polaris now", "hauling_orders": [], "reward_items": [{"name": "RSI Polaris Wikelo Special"}],
    },
]
PHRASES = {"peregrine wikelo mod": "游隼的维克洛改版", "wikelo favor": "维克洛的人情", "carinite": "科力晶",
           "wikelo arrive to system": "维克洛来到星系"}


def _contracts():
    loc = Localization({}, {}, PHRASES)
    vehicles = {"aegis sabre peregrine wikelo speedy special", "rsi polaris"}
    types = {"F55 LMG": "WeaponPersonal"}
    return build_contracts(RAW, loc, vehicles, types.get)


def test_build_and_classify():
    cs = {c.uuid: c for c in _contracts()}
    assert cs["1"].category == "飞船载具" and cs["1"].title == "游隼的维克洛改版"
    assert cs["1"].needs == [("维克洛的人情", "Wikelo Favor", 4), ("科力晶", "Carinite", 2)]
    assert cs["1"].reputation == 30 and cs["1"].prerequisites == ["维克洛来到星系"] and cs["1"].repeatable
    assert cs["2"].category == "武器" and not cs["2"].repeatable
    # 不在舰船索引里的维克洛特别版飞船，名字里含已知船名就算飞船
    assert cs["3"].category == "飞船载具"


def test_search_by_name_then_material():
    cs = _contracts()
    assert [m.item.uuid for m in search(cs, "游隼")] == ["1"]
    assert {m.item.uuid for m in search(cs, "科力晶")} == {"1", "2"}
    assert category_of("飞船") == "飞船载具" and category_of("盔甲") == "护甲" and category_of("游隼") is None


def test_cards():
    cs = _contracts()
    ctx = list_context("飞船载具", cs[:2], page=1, pages=2, total=30)
    assert ctx["title"].endswith("（1/2）") and "共 30 个" in ctx["caption"]
    detail = detail_context(next(c for c in cs if c.uuid == "1"))
    assert detail["title"] == "游隼的维克洛改版" and detail["subtitle"] == "Peregrine Wikelo Mod"
    table = next(s for s in detail["sections"] if s["kind"] == "table")
    assert [r[1]["v"] for r in table["rows"]] == ["× 4", "× 2"]
