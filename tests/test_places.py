import pytest

from scdata import places
from scdata.localization import Localization
from scdata.search import normalize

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


def test_place_names_resolve_without_collisions():
    owners = {}
    for place in places.PLACES:
        for name in (place.zh, place.en, *place.aliases):
            assert owners.setdefault(normalize(name), place) == place
            assert places.find_place(name) == place
    assert places.find_place("Ａ１８") == places.find_place("Area 18")
    assert places.find_place("奥利森").en == "Orison"
    assert places.find_place("nb").en == "New Babbage"
    assert places.find_place("mt").en == "microTech"
    for unknown in ("GH", "海盗站", "监狱", "大巴", "新巴贝"):
        assert places.find_place(unknown) is None


@pytest.mark.parametrize(("query", "expected"), [
    ("阿伯丁监狱", "克莱舍尔劳教所（Klescher Rehabilitation Facility）\n斯坦顿星系 · 赫斯顿卫星阿伯丁"),
    ("戴马尔", "戴玛尔（Daymar）\n斯坦顿星系 · 十字军星的卫星"),
    ("GH", "没有收录这个地点名称，请试试完整的中文名或英文名。"),
    ("", "用法：/地点 <地名或别称>，例如 /地点 奥利森、/地点 A18"),
])
async def test_official_place_command(app, query, expected):
    from nonebot.adapters.qq import Bot
    from nonebot.adapters.qq.config import BotInfo
    from test_qq_official import qq_group_event

    from src.plugins.sc_query.lookups import place_cmd

    event = qq_group_event(f"/地点 {query}".strip())
    async with app.test_matcher(place_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, bot_info=BotInfo(id="test", secret=""))
        ctx.receive_event(bot, event)
        ctx.should_call_send(event, expected)
        ctx.should_finished(place_cmd)
