from scdata import brand


class FakeService:
    async def image_data_uri(self, url):
        return "data:logo"


async def test_signature_depends_on_group(monkeypatch):
    monkeypatch.setattr(brand, "fleet_groups", lambda path=brand.SOCIAL_FILE: frozenset({100000001}))
    monkeypatch.setattr(brand, "group_resolver", lambda: 100000001)
    fleet = await brand.brand_context(FakeService())
    assert fleet["fleet"] == "黑海岸驻斯坦顿分部" and fleet["logo"] == "data:logo" and brand.variant() == ""
    # 其他群：没有舰队名和徽标，缓存另存一份
    monkeypatch.setattr(brand, "group_resolver", lambda: 100000002)
    other = await brand.brand_context(FakeService())
    assert other["fleet"] is None and other["logo"] is None and other["ai"] == "守岸人号舰载AI"
    assert brand.variant() == "_group"
    # 私聊、预生成（没有群号）按舰队处理；定时任务可以直接指定
    monkeypatch.setattr(brand, "group_resolver", lambda: None)
    assert brand.in_fleet()
    token = brand.fleet_context.set(False)
    try:
        assert not brand.in_fleet()
    finally:
        brand.fleet_context.reset(token)


def test_templates_drop_fleet_name_for_other_groups():
    from scdata.cards import _env

    deco = _env.get_template("_brand.html").module
    other = {"fleet": None, "ai": "守岸人号舰载AI", "logo": None, "avatar": "data:avatar", "butterflies": []}
    sig = str(deco.signature(other))
    assert "守岸人号舰载AI" in sig and "黑海岸" not in sig and "data:avatar" in sig
    bar = str(deco.brand_bar(other, "舰船档案"))
    assert 'class="fleet"' not in bar and "舰船档案" in bar
    fleet = {**other, "fleet": "黑海岸驻斯坦顿分部", "logo": "data:logo"}
    assert "黑海岸驻斯坦顿分部 · 守岸人号舰载AI" in str(deco.signature(fleet))
