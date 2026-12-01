"""通用信息卡片的模板变量：玩家、舰队、状态、价格、路线、集结。"""

import base64
import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, call

import pytest
from bs4 import BeautifulSoup

from scdata.beacons import Beacon, Member
from scdata.formatters import beacon_card
from scdata.panels import (
    ORG_INTRO_LIMIT,
    beacon_context,
    beacon_list_context,
    citizen_context,
    org_context,
    prices_context,
    render_panel,
    routes_context,
    status_context,
)
from scdata.service import CommodityRef
from scdata.sources.rsi_status import ServerStatus, SystemStatus
from scdata.sources.rsi_web import Citizen, MainOrg, Organization

LARANITE = CommodityRef(id=47, name="Laranite", code="LARA", kind="Metal", zh="砬兰石", price_buy=7385, price_sell=8604)


def _facts(ctx: dict) -> dict:
    return {f["k"]: f["v"] for f in ctx["facts"]}


def test_citizen_translates_fields_and_shows_rank_stars():
    c = Citizen(
        handle="Blackshore-Tuner", moniker="守岸人", record="#4033004", badge="Odin Founders Club",
        enlisted="Oct 23, 2024", location="China, Zhejiang", fluency="Chinese, English",
        main_org=MainOrg("Blackshores Stanton Branch", "125848202", "调律者", stars=5),
        org_hidden=False, url="https://robertsspaceindustries.com/citizens/Blackshore-tuner", bio="SCB:7CEC43",
    )
    ctx = citizen_context(c, "data:avatar", "data:badge", "data:logo")
    facts = _facts(ctx)
    assert ctx["title"] == "守岸人" and ctx["subtitle"] == "@Blackshore-Tuner"
    assert facts["注册时间"] == "2024-10-23" and facts["所在地"] == "中国 · Zhejiang" and facts["语言"] == "中文、英语"
    rank = next(f for f in ctx["facts"] if f["k"] == "舰队职位")
    assert rank["v"] == "调律者" and rank["stars"] == 5
    html = render_panel(ctx)
    assert html.count("★") == 5 and "SCB:7CEC43" in html

    hidden = citizen_context(Citizen(**{**c.__dict__, "main_org": None, "org_hidden": True}), None, None, None)
    assert _facts(hidden)["主舰队"] == "已隐藏"


def _org(**sections) -> Organization:
    return Organization(
        sid="125848202", name="Blackshores Stanton Branch", members=50, model="Organization", commitment="Casual",
        primary_focus="Exploration", secondary_focus="Bounty Hunting", exclusive=False,
        url="https://robertsspaceindustries.com/orgs/125848202", roleplay=True, sections=sections,
    )


async def test_org_banner_all_four_corners_remain_visible_above_header(monkeypatch):
    from playwright.async_api import async_playwright

    installed = Path(__file__).resolve().parents[2] / "SC-Environment" / "browsers"
    if installed.is_dir() and not os.getenv("PLAYWRIGHT_BROWSERS_PATH"):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(installed))
    async with async_playwright() as driver:
        executable = driver.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("未安装测试所需 Chromium")
        browser = await driver.chromium.launch(executable_path=executable)
        try:
            page = await browser.new_page(viewport={"width": 720, "height": 1100})
            # 地标只占图案四角，能识别 center/cover 裁切及覆盖在横幅上的渐变。
            for width, height in [(1140, 380), (800, 400)]:
                image = await page.evaluate("""([w, h]) => {
                    const canvas = document.createElement('canvas');
                    canvas.width = w; canvas.height = h;
                    const ctx = canvas.getContext('2d');
                    for (const [x, y, color] of [[0, 0, 'red'], [w-20, 0, 'lime'],
                            [0, h-20, 'blue'], [w-20, h-20, 'yellow']]) {
                        ctx.fillStyle = color;
                        ctx.fillRect(x, y, 20, 20);
                    }
                    return canvas.toDataURL();
                }""", [width, height])
                context = org_context(_org(), None, image, background=image if width == 1140 else None)
                context["brand"] = {"ai": "守岸人号舰载AI"}
                await page.set_content(render_panel(context), wait_until="load")
                banner = page.locator("img.org-banner")
                bounds = await banner.bounding_box(timeout=2000)
                header = await page.locator(".header").bounding_box()
                assert bounds["width"] == pytest.approx(720, abs=1)
                assert bounds["height"] == pytest.approx(bounds["width"] * height / width, abs=1)
                assert header["y"] >= bounds["y"] + bounds["height"] - 0.5
                screenshot = base64.b64encode(await banner.screenshot()).decode("ascii")
                colors = await page.evaluate("""async data => {
                    const image = new Image();
                    image.src = 'data:image/png;base64,' + data;
                    await image.decode();
                    const canvas = document.createElement('canvas');
                    const w = canvas.width = image.width, h = canvas.height = image.height;
                    const ctx = canvas.getContext('2d');
                    ctx.drawImage(image, 0, 0);
                    return [[3, 3], [w-4, 3], [3, h-4], [w-4, h-4]].map(([x, y]) =>
                        Array.from(ctx.getImageData(x, y, 1, 1).data).slice(0, 3));
                }""", screenshot)
                assert colors == [[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 255, 0]]
        finally:
            await browser.close()


def test_panels_without_banner_keep_header_and_reserve_no_banner_space():
    for context in [org_context(_org(), None, None), status_context(ServerStatus("ok", []))]:
        dom = BeautifulSoup(render_panel(context), "html.parser")
        assert dom.select_one(".header h1").get_text(strip=True) == context["title"]
        assert not dom.select(".org-banner, .banner")


@pytest.mark.parametrize("full,original_available", [(False, True), (True, False)])
async def test_org_card_uses_full_size_art_and_lossless_output(monkeypatch, full, original_available):
    from scdata import card_builder

    url = "https://robertsspaceindustries.com/media/x1xc0zal85c71r/logo/125848202-Logo.png"
    original = url.replace("/logo/", "/source/")
    org = replace(_org(), logo=url, banner="banner-url", background="background-url")
    images = {original: "original-art" if original_available else None, url: "preview-art",
              org.banner: "banner-art", org.background: "scenery-art"}
    svc = AsyncMock()
    svc.image_data_uri.side_effect = images.get
    renderer = AsyncMock()
    monkeypatch.setattr(card_builder, "get_renderer", lambda: renderer)
    monkeypatch.setattr(card_builder, "_brand", AsyncMock(return_value=None))

    await card_builder.org_card(svc, org, full=full)
    args, options = renderer.screenshot.await_args
    assert options == {"scale": 2, "lossless": True}
    dom = BeautifulSoup(args[0], "html.parser")
    assert dom.select_one("img.org-banner")["src"] == "banner-art"
    assert dom.select_one(".org-details .org-scenery")["src"] == "scenery-art"
    logo = dom.select_one(".org-details .header .avatar.contain img")
    assert logo["src"] == ("original-art" if original_available else "preview-art")
    assert call(original) in svc.image_data_uri.await_args_list
    assert (call(url) in svc.image_data_uri.await_args_list) is (not original_available)


def test_org_short_card_trims_intro_and_points_to_full_version():
    long_intro = ["黑海岸" * 100, "第二段"]
    ctx = org_context(_org(description=long_intro, history=["2955.11.12舰队成立"]), None, None)
    assert [t["text"] for t in ctx["tags"]] == ["组织", "休闲", "角色扮演"]
    assert _facts(ctx) == {"成员": "50 人", "主要方向": "探索", "次要方向": "赏金狩猎"}
    [intro] = ctx["sections"]
    assert sum(len(p) for p in intro["paragraphs"]) <= ORG_INTRO_LIMIT + 2 and intro["paragraphs"][-1].endswith("……")
    assert intro["hint"] == "发 /舰队 125848202 介绍 查看完整介绍、历史、宣言和章程"

    full = org_context(_org(description=long_intro, history=["2955.11.12舰队成立"]), None, None, full=True)
    assert [s["title"] for s in full["sections"]] == ["舰队介绍", "历史"]
    assert full["sections"][0]["paragraphs"] == long_intro and "hint" not in full["sections"][0]


def test_org_short_intro_without_extra_sections_has_no_hint():
    ctx = org_context(_org(description=["很短的介绍。"]), None, None)
    assert ctx["sections"][0]["hint"] is None


def test_status_levels():
    status = ServerStatus("degraded", [SystemStatus("Platform", "operational"), SystemStatus("Persistent Universe", "major", ["登录排队"])])
    ctx = status_context(status)
    assert ctx["tags"] == [{"text": "总体性能下降", "level": "warn"}]
    entries = ctx["sections"][0]["entries"]
    assert [(e["name"], e["state"], e["level"]) for e in entries] == [("官网平台", "正常", "good"), ("持久宇宙 PU", "中断", "bad")]
    assert entries[1]["issues"] == ["登录排队"]
    assert "登录排队" in render_panel(ctx)


def test_prices_sorted_and_empty_side():
    rows = [
        {"terminal_name": "TDD Area 18", "star_system_name": "Stanton", "planet_name": "ArcCorp", "city_name": "Area 18",
         "price_sell": 8500, "scu_sell": 1676},
        {"terminal_name": "Admin - Ruin Station", "star_system_name": "Pyro", "planet_name": "Terminus", "price_sell": 8700},
    ]
    ctx = prices_context(LARANITE, rows)
    buy, sell = ctx["sections"]
    assert buy["rows"] == [] and "暂无买入记录" in buy["empty"]
    assert [r[0]["v"] for r in sell["rows"]] == ["管理处 - Ruin Station", "TDD Area 18"]  # 没有加载本地化时只套用内置的几个词
    # 城市名已经包含在终端名里时不重复显示
    assert sell["rows"][1][0]["sub"] == "Stanton · ArcCorp" and sell["rows"][1][2]["v"] == "1,676 SCU"
    assert "暂无买入记录" in render_panel(ctx)

    only_sell = prices_context(LARANITE, rows, sides=("sell",))
    assert [s["title"] for s in only_sell["sections"]] == ["出价最高的卖出点"] and only_sell["notice"] is None


def test_routes_ranked_by_score():
    def route(score, origin, dest, buy, sell):
        return {"score": score, "origin_terminal_name": origin, "destination_terminal_name": dest,
                "origin_star_system_name": "Stanton", "destination_star_system_name": "Pyro",
                "price_origin": buy, "price_destination": sell, "price_roi": 28.6, "scu_reachable": 1050, "profit": 2266950}

    ctx = routes_context(LARANITE, [route(10, "A", "B", 7000, 8000), route(99, "HDMS-Lathan", "Dudley", 7541, 9700)])
    first = ctx["sections"][0]["rows"][0]
    assert first[1]["v"] == "HDMS-Lathan  →  Dudley" and first[1]["sub"] == "Stanton  →  Pyro"
    assert first[3]["v"] == "+2,159" and first[3]["sub"] == "28.6%"
    assert routes_context(LARANITE, [])["sections"][0]["rows"] == []


def _beacon(members: list[str], size: int | None = 4, status: str = "open") -> Beacon:
    return Beacon(7, "1", "采矿", size, "Daymar", Member("1", "守岸人"), 0, status,
                  members=[Member(str(i + 2), n) for i, n in enumerate(members)])


def test_beacon_chips_mark_open_slots():
    ctx = beacon_context(_beacon(["执花"]), "✅ 执花 加入了集结")
    chips = ctx["sections"][0]
    assert chips["entries"] == ["1 号 守岸人（队长）", "2 号 执花", "空位", "空位", "空位"]
    assert _facts(ctx)["已报名"] == "1 / 4" and ctx["tags"][0]["text"] == "招募中"
    html = render_panel(ctx)
    assert html.count('class="chip empty"') == 3 and "✅ 执花 加入了集结" in html

    full = beacon_context(_beacon(["执花", "客卿", "漂泊者", "椿"], status="full"))
    assert "空位" not in full["sections"][0]["entries"] and full["tags"][0]["text"] == "已满员"
    unlimited = beacon_context(_beacon([], size=None))
    assert _facts(unlimited)["已报名"] == "0 人（不限）"


def test_beacon_list_rows():
    ctx = beacon_list_context([_beacon(["执花"])])
    [row] = ctx["sections"][0]["rows"]
    assert [c["v"] for c in row[:4]] == ["#7", "采矿", "守岸人", "1/4"]


def test_beacon_waitlist_and_start_time():
    import time

    b = _beacon(["执花"], size=1, status="full")
    b.waitlist = [Member("9", "椿")]
    b.start_at = time.time() + 3600
    ctx = beacon_context(b)
    assert [s["title"] for s in ctx["sections"]] == ["队员", "候补"]
    assert ctx["sections"][1]["entries"] == ["候补 1 · 椿"]
    assert _facts(ctx)["候补"] == "1 人" and _facts(ctx)["开始时间"].startswith(("今天", "明天"))
    [row] = beacon_list_context([b])["sections"][0]["rows"]
    assert row[3]["v"] == "1/1 +1 候补"
    assert _facts(beacon_context(_beacon([])))["开始时间"].startswith("未定")


def test_numbered_roster_matches_card_and_text():
    b = _beacon(["小明", "小红", "小张", "小林"], status="full")
    b.waitlist = [Member("9", "小周")]
    expected = ["1 号 守岸人（队长）", "2 号 小明", "3 号 小红", "4 号 小张", "5 号 小林"]
    card = beacon_context(b)
    assert card["sections"][0]["entries"] == expected
    text = beacon_card(b)
    assert "队员：" + "、".join(expected) in text
    assert "候补 1 · 小周" in text
    assert "/集结队长退出并移交 #7 <队员编号>" in text


def test_prices_live_average_levels_and_stale_rows():
    import time

    from scdata.formatters import commodity_prices

    now = time.time()
    rows = [
        {"terminal_name": "A", "price_sell": 9000, "scu_sell": 924, "status_sell": 2, "date_modified": now - 120},
        {"terminal_name": "B", "price_sell": 8000, "scu_sell": 100, "status_sell": 6, "date_modified": now - 5 * 86400},
        {"terminal_name": "C", "price_buy": 7000, "scu_buy": 1200, "status_buy": 5, "date_modified": now - 60},
    ]
    ctx = prices_context(LARANITE, rows)
    facts = _facts(ctx)
    # 均价按这次拿到的实时价格算，不用商品列表里一天一更新的旧均价
    assert facts["平均卖出价"] == "8,500 aUEC" and facts["平均买入价"] == "7,000 aUEC"
    buy, sell = ctx["sections"]
    assert buy["rows"][0][2]["sub"] == "充足"
    assert sell["rows"][0][2]["sub"] == "需求很高" and sell["rows"][1][2]["sub"] == "需求很低"
    assert sell["rows"][0][3]["sub"] is None and sell["rows"][1][3]["sub"] == "可能过时"
    assert "实时数据" in ctx["caption"] and "北京时间" in ctx["caption"]
    text = commodity_prices("砬兰石", rows)
    assert "需求 924 SCU 很高，2 分钟前" in text and "库存 1,200 SCU 充足" in text


def test_kook_card_context():
    from scdata.panels import kook_context

    ctx = kook_context({"name": "示例大群", "server_id": "93012301"})
    assert _facts(ctx)["服务器号 / 邀请码"] == "93012301" and [s["kind"] for s in ctx["sections"]] == ["text"]
    assert any("93012301" in p for p in ctx["sections"][0]["paragraphs"])
    with_qr = kook_context({"server_id": "1", "invite": "https://kook.top/abc"}, qr="data:image/png;base64,xx")
    assert with_qr["sections"][0]["kind"] == "qr" and _facts(with_qr)["邀请链接"] == "https://kook.top/abc"
    html = render_panel(with_qr)
    assert 'class="qr"' in html


async def test_missing_player_uses_kook_header_footer_and_single_message(monkeypatch):
    from scdata import brand, card_builder

    class Renderer:
        async def screenshot(self, html, **kwargs):
            return html.encode()

    monkeypatch.setattr(card_builder, "get_renderer", Renderer)
    monkeypatch.setattr(card_builder, "_generated_at", lambda: "11-27 13:45")
    monkeypatch.setattr(brand, "asset_uri", lambda name: "data:image/png;base64,AA==")
    monkeypatch.setattr(card_builder, "_brand", AsyncMock(return_value=brand.card_brand()))
    missing = BeautifulSoup((await card_builder.citizen_not_found_card()).decode(), "html.parser")
    kook = BeautifulSoup((await card_builder.kook_card({"server_id": "93012301"})).decode(), "html.parser")
    for css in (".brand-strip", ".footer"):
        assert missing.select_one(css) == kook.select_one(css)
    assert missing.select_one(".brand .fleet").get_text(strip=True) == brand.FLEET_NAME
    for css in (".brand .ai img", ".brand-strip .butterfly", ".signature .rest"):
        assert missing.select_one(css)["src"].startswith("data:image/png;base64,")
    assert missing.select_one(".text").get_text(strip=True) == "未查询到该玩家，请检查输入的ID"
    assert not missing.select(".content h2, .facts, .qr, .srcnote")
