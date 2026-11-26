from scdata.sources.rsi_store import parse_commlinks, parse_patch_notes, parse_upgrade_ships


def test_parse_upgrade_ships():
    data = [{"data": {"ships": [
        {"id": 7, "name": "300i", "msrp": 6000, "flyableStatus": "Flyable", "skus": [
            {"title": "Standard Edition", "available": True, "price": 6000, "unlimitedStock": True},
            {"title": "Warbond Edition", "available": True, "price": 5500, "unlimitedStock": True}]},
        {"id": 9, "name": "Idris-P", "msrp": 150000, "skus": [
            {"title": "Warbond Edition", "available": True, "price": 140000, "unlimitedStock": False, "availableStock": 12}]},
        {"id": 1, "name": "Aurora", "msrp": 2000, "skus": []},
    ]}}]
    a, b, c = parse_upgrade_ships(data)
    assert (a.msrp, a.standard, a.warbond, a.limited) == (60.0, 60.0, 55.0, False)
    assert (b.standard, b.warbond, b.limited, b.stock) == (None, 1400.0, True, 12)
    assert c.standard is None and c.warbond is None


def test_upgrade_ships_only_trust_live_skus():
    """初始化列表里 available 还是 true 的旧 WB，官网升级工具没列出来的就不算在卖。"""
    from scdata.sources.rsi_store import live_skus

    data = [{"data": {"ships": [
        {"id": 7, "name": "Galaxy", "msrp": 40000, "skus": [
            {"id": 1, "title": "Standard Edition", "available": True, "price": 40000, "unlimitedStock": True},
            {"id": 2, "title": "Warbond Edition", "available": True, "price": 36000, "unlimitedStock": True}]},
        {"id": 8, "name": "Carrack", "msrp": 60000, "skus": [
            {"id": 3, "title": "Standard Edition", "available": True, "price": 60000, "unlimitedStock": True},
            {"id": 4, "title": "Warbond Edition", "available": True, "price": 57000, "unlimitedStock": True}]},
    ]}}]
    live = live_skus([{"data": {"to": {"ships": [
        {"id": 7, "skus": [{"id": 1, "price": 40000, "available": True, "unlimitedStock": True},
                           {"id": 2, "price": 36000, "available": True, "unlimitedStock": False, "availableStock": 50}]},
        {"id": 8, "skus": [{"id": 3, "price": 60000, "available": True, "unlimitedStock": True}]},
    ]}}}])
    galaxy, carrack = parse_upgrade_ships(data, live)
    assert (galaxy.standard, galaxy.warbond, galaxy.limited, galaxy.stock) == (400.0, 360.0, True, 50)
    assert (carrack.standard, carrack.warbond) == (600.0, None)  # 旧的 Carrack WB 已经下架
    assert parse_upgrade_ships(data)[1].warbond == 570.0  # 不给 live 时才会混进去


def test_parse_commlinks_and_patch_notes():
    html = ('<a class="content-block2 hub-block full" href="/comm-link/transmission/21311-Promo">'
            '<div class="type post"><span>post</span></div>'
            "<div class=\"background\" style=\"background-image:url('https://media.example/x.jpg');\"></div>"
            '<div class="title">November Promotions</div><div class="time_ago">Posted: <span class="value">12 hours ago</span></div>'
            '<div class="body"><p>It’s safe   to say</p></div></a>')
    [link] = parse_commlinks(html)
    assert (link.id, link.title, link.image, link.ago, link.summary) == ("21311", "November Promotions", "https://media.example/x.jpg", "12 hours ago", "It’s safe to say")
    notes = parse_patch_notes({"data": {"threads": [
        {"id": "1", "slug": "a", "subject": "Star Citizen Alpha 4.10.2 LIVE Release Notes", "time_created": 100},
        {"id": "2", "slug": "b", "subject": "[Wave 1] Star Citizen Alpha 4.10.3 PTU Patch Notes 12999338", "time_created": 200},
    ]}})
    assert [(n.id, n.version, n.channel) for n in notes] == [("2", "4.10.3", "PTU"), ("1", "4.10.2", "LIVE")]


def test_news_fresh_items_and_ccu_path():
    from datetime import datetime
    from types import SimpleNamespace as NS

    from scdata.panels import _ago_text, ccu_path_context
    from src.plugins.sc_query.news import fresh_items

    state = {}
    items = [NS(id="2"), NS(id="1")]
    assert fresh_items(state, "k", items) == []  # 第一次只记录
    assert [i.id for i in fresh_items(state, "k", [NS(id="3")] + items)] == ["3"]
    assert _ago_text("12 hours ago") == "12 小时前" and _ago_text("a day ago") == "1 天前"
    src = NS(name="Cutlass Black", msrp=110.0)
    dst = NS(name="Carrack", msrp=600.0, standard=600.0, warbond=560.0, limited=False, stock=None)
    ctx = ccu_path_context(src, dst, {"Carrack": "克拉克"}, datetime(2026, 11, 4, 15, 0))
    facts = {f["k"]: f["v"] for f in ctx["facts"] if f}
    assert facts["普通升级"] == "$490" and facts["WB 升级"] == "$450" and ctx["notice_level"] == "good"
    down = ccu_path_context(dst, src, {}, datetime(2026, 11, 4, 15, 0))
    assert down["notice_level"] == "bad"


def test_parse_standalone_ships_and_warbond_card():
    from datetime import datetime
    from types import SimpleNamespace as NS

    from scdata.panels import _insurance, store_base_name, warbond_context
    from scdata.sources.rsi_store import parse_standalone_ships

    def sku(i, name, price, wb, unlimited=True, level="high", img=None):
        return {"id": str(i), "name": name, "url": f"/pledge/Standalone-Ships/{i}", "isWarbond": wb,
                "media": {"thumbnail": {"storeSmall": img}}, "price": {"amount": price},
                "stock": {"unlimited": unlimited, "available": True, "level": level}}

    data = [{"data": {"store": {"listing": {"totalCount": 4, "resources": [
        sku(1, "890 Jump - 10 Year", 89000, True, unlimited=False, img="https://m/890.jpg"),
        sku(2, "890 Jump - 10 Year", 95000, False),
        sku(3, "Skylark", 4000, True),
        sku(4, "Galaxy Hospital - 10 Year", 44500, True),
        {"id": "5", "name": "", "price": {"amount": 1}},  # 没名字的丢掉
    ]}}}}]
    ships, total = parse_standalone_ships(data)
    assert total == 4 and len(ships) == 4
    jump = ships[0]
    assert (jump.price, jump.warbond, jump.unlimited, jump.url) == (890.0, True, False,
                                                                   "https://robertsspaceindustries.com/pledge/Standalone-Ships/1")
    assert store_base_name("890 Jump - 10 Year") == "890 Jump" and store_base_name("Skylark") == "Skylark"
    assert _insurance("890 Jump - 10 Year") == "10 年保险" and _insurance("Hornet - LTI") == "终身保险"
    assert _insurance("Skylark") is None

    upgrades = [NS(name="Skylark", msrp=45.0, warbond=None, standard=45.0, limited=False, stock=None),
                NS(name="Carrack", msrp=600.0, warbond=560.0, standard=600.0, limited=False, stock=None)]
    ctx = warbond_context(ships, upgrades, {"890 Jump": "起源 890 跃动", "Carrack": "铁砧 克拉克"},
                          {"https://m/890.jpg": "data:x"}, datetime(2026, 11, 15, 13, 0))
    ups, whole = ctx["sections"][0], ctx["sections"][1]  # WB CCU 在最上面
    # 整船：只列 WB 版；普通价先找同名的普通版，再找升级商店的官网价；按省得多少排
    first = whole["rows"][0]
    assert first[0]["img"] == "data:x" and first[1]["v"] == "起源 890 跃动"
    assert "10 年保险" in first[1]["sub"] and first[2]["v"] == "$890" and first[3]["v"] == "$950"
    assert first[4]["v"] == "省 $60" and first[5]["v"] == "限量"
    assert [r[1]["v"] for r in whole["rows"]] == ["起源 890 跃动", "Skylark", "Galaxy Hospital - 10 Year"]
    assert whole["rows"][1][3]["v"] == "$45" and whole["rows"][2][3]["v"] == "-"
    # WB 升级：只列有 WB 价的
    assert [r[0]["v"] for r in ups["rows"]] == ["铁砧 克拉克"]
    assert {f["k"]: f["v"] for f in ctx["facts"]} == {"WB CCU 在售": "1 个", "整船 WB 在售": "3 个", "最多省": "$60"}


def test_store_ship_zh_falls_back_to_prefix():
    import asyncio

    from scdata.card_builder import store_ship_zh

    class Svc:
        async def ship_zh(self, name):
            return {"Galaxy": "RSI 银河", "Skylark": "RSI 云雀"}.get(name)

    assert asyncio.run(store_ship_zh(Svc(), "Skylark")) == "RSI 云雀"
    assert asyncio.run(store_ship_zh(Svc(), "Galaxy Hospital")) == "RSI 银河 医疗版"
    assert asyncio.run(store_ship_zh(Svc(), "Galaxy Mystery")) == "RSI 银河 Mystery"
    assert asyncio.run(store_ship_zh(Svc(), "Unknown Ship")) is None
