from scdata import formatters as fmt
from scdata.sources.rsi_status import parse_status

VEHICLE = {
    "name": "Cutlass Black",
    "game_name": "Drake Cutlass Black",
    "class_name": "DRAK_Cutlass_Black",
    "manufacturer": {"name": "Drake Interplanetary", "code": "DRAK"},
    "size": {"en_EN": "Medium", "zh_CN": "中等"},
    "type": {"en_EN": "Multi-Role", "zh_CN": "多用途"},
    "foci": [{"en_EN": "Medium Fighter", "zh_CN": "中型战斗机"}],
    "production_status": {"en_EN": "flight-ready", "zh_CN": "可飞行"},
    "crew": {"min": 1, "max": 3},
    "cargo_capacity": 46,
    "speed": {"scm": 217, "max": 1150},
    "quantum": {"quantum_speed": 238314000, "quantum_range": 422000000000},
    "health": 29760,
    "shield": {"hp": 7200},
    "weaponry": {"pilot_dps": 2798.2, "turret_dps": 1091, "missiles": {"count": 16}},
    "insurance": {"claim_time": 10.0, "expedite_time": 3.3, "expedite_cost": 6251},
    "msrp": 110,
    "uex_prices": {
        "purchase": [
            {"price_buy": 2100000, "terminal_name": "Astro Armada", "starmap_location": {"name": "Area18", "star_system_name": "Stanton"}},
            {"price_buy": 2010960, "terminal_name": "New Deal", "starmap_location": {"name": "Lorville", "star_system_name": "Stanton"}},
        ]
    },
    "version": "4.10.1-LIVE.12660092",
}


def test_vehicle_text():
    text = fmt.vehicle(VEHICLE, "德雷克 黑弯刀", show_links=True)
    assert text.splitlines()[0] == "【德雷克 黑弯刀】Drake Cutlass Black"
    assert "类型：中等 · 多用途 · 中型战斗机" in text
    assert "船员：1-3 人　货舱：46 SCU" in text
    assert "量子：238,314 km/s，航程 422.0 Gm" in text
    assert "火力：主驾驶 DPS 2,798　炮塔 DPS 1,091　导弹 16 枚" in text
    # 购买地点按价格从低到高
    assert text.index("2,010,960 aUEC  New Deal") < text.index("2,100,000 aUEC  Astro Armada")
    assert "数据版本：4.10.1-LIVE" in text
    assert text.endswith("配装计算：https://erkul.games/ship/DRAK_Cutlass_Black")


def test_vehicle_text_without_links():
    assert "erkul" not in fmt.vehicle(VEHICLE, None, show_links=False)


def test_server_status_text():
    status = parse_status(
        {
            "summaryStatus": "degraded",
            "systems": [
                {"name": "Platform", "status": "operational", "unresolvedIssues": []},
                {"name": "Persistent Universe", "status": "degraded", "unresolvedIssues": [{"title": "登录排队"}]},
            ],
        }
    )
    text = fmt.server_status(status)
    assert "总体：⚠️ 性能下降" in text
    assert "· 官网平台：✅ 正常" in text
    assert "· 持久宇宙 PU：⚠️ 性能下降\n    - 登录排队" in text


def test_commodity_prices_sorted():
    rows = [
        {"terminal_name": "A", "star_system_name": "Stanton", "price_buy": 9000, "price_sell": 0},
        {"terminal_name": "B", "star_system_name": "Pyro", "price_buy": 6840, "price_sell": 0},
        {"terminal_name": "C", "star_system_name": "Stanton", "price_buy": 0, "price_sell": 12000},
    ]
    text = fmt.commodity_prices("艾格瑞金属（Agricium）", rows)
    assert text.index("6,840  B（Pyro）") < text.index("9,000  A（Stanton）")
    assert "12,000  C（Stanton）" in text


def test_routes_empty():
    assert "暂时没有" in fmt.commodity_routes("X", [])
