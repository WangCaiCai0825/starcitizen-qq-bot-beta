from scdata import places
from scdata.localization import Localization

PHRASES = {
    "ruin station": "废墟空间站",
    "trade & development division": "贸易&发展司",
    "area18": "18区",
    "nyx gateway": "尼克斯星门",
    "pyro": "派罗",
    "seraphim station": "炽天使空间站",
    "cargo center": "货运中心",
    "traveler rentals": "旅行者租赁",
}


def setup_module():
    places.set_localization(Localization({}, {}, PHRASES))


def teardown_module():
    places.set_localization(None)


def test_whole_and_part_translation():
    assert places.place_zh("Admin - Ruin Station") == "管理处 - 废墟空间站"
    # 缩写去掉，and 换成 &，空格不同也能对上
    assert places.place_zh("TDD - Trade and Development Division - Area 18") == "贸易&发展司 - 18区"
    # 括号里的星系单独翻译；简称补上 Station 再查
    assert places.place_zh("Admin - Nyx Gateway (Pyro)") == "管理处 - 尼克斯星门（派罗）"
    assert places.place_zh("Traveler Rentals - Cargo Center - Seraphim") == "旅行者租赁 - 货运中心 - 炽天使空间站"
    # 拉格朗日点空间站按游戏里的写法
    assert places.place_zh("Vantage Rentals - HUR-L2") == "Vantage Rentals - 赫-L2"
    assert places.place_zh("Unknown Place") == "Unknown Place"
    assert places.place_zh(None) is None


def test_ship_shops_say_they_sell_ships():
    from scdata.places import place_zh

    assert place_zh("Astro Armada - Area 18").startswith("天文舰队飞船店")
    assert place_zh("Teach's Ship Shop - Levski").startswith("蒂奇飞船店")
    assert place_zh("New Deal Lorville") == "全新交易飞船店 - 罗威尔"
