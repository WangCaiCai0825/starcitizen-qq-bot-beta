from scdata import brand


async def test_same_publisher_in_both_group_variants(monkeypatch):
    monkeypatch.setattr(brand, "fleet_groups", lambda path=brand.SOCIAL_FILE: frozenset({910123001}))
    monkeypatch.setattr(brand, "group_resolver", lambda: 910123001)
    fleet = await brand.brand_context()
    assert fleet["fleet"] == brand.FLEET_NAME and brand.variant() == ""
    monkeypatch.setattr(brand, "group_resolver", lambda: 910123002)
    assert await brand.brand_context() == fleet
    assert brand.variant() == "_group" and not brand.in_fleet()
    # 私聊、预生成（没有群号）按舰队处理；定时任务可以直接指定
    monkeypatch.setattr(brand, "group_resolver", lambda: None)
    assert brand.in_fleet()
    token = brand.fleet_context.set(False)
    try:
        assert not brand.in_fleet()
    finally:
        brand.fleet_context.reset(token)


def test_reference_strip_and_signature_use_configured_art(monkeypatch):
    from bs4 import BeautifulSoup
    from scdata.cards import _env

    deco = _env.get_template("_brand.html").module
    monkeypatch.setattr(brand, "asset_uri", lambda name: "data:image/png;base64,AA==")
    artwork = brand.card_brand()
    html = BeautifulSoup(str(deco.strip(artwork)) + str(deco.signature(artwork)), "html.parser")
    assert html.select_one(".brand .fleet").get_text(strip=True) == brand.FLEET_NAME
    assert html.select_one(".brand .ai").get_text(strip=True) == f"{brand.AI_NAME} · 舰载终端"
    assert html.select_one(".signature").get_text(strip=True) == f"{brand.FLEET_NAME} · {brand.AI_NAME}"
    for selector in (".fleet img", ".ai img", ".brand-strip .butterfly", ".signature img", ".signature .rest"):
        assert html.select_one(selector)["src"].startswith("data:image/png;base64,")


def test_missing_art_has_no_broken_images(monkeypatch):
    from bs4 import BeautifulSoup
    from scdata.cards import _env

    monkeypatch.setattr(brand, "asset_uri", lambda name: None)
    deco = _env.get_template("_brand.html").module
    art = brand.card_brand()
    html = BeautifulSoup(str(deco.strip(art)) + str(deco.signature(art)) + str(deco.butterflies(art)), "html.parser")
    assert html.find("img") is None
    assert html.select("svg.butterfly")
