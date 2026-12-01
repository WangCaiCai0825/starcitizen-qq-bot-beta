from unittest.mock import AsyncMock
from types import SimpleNamespace

from scdata import card_builder, panels
from scdata import DataSourceError


def test_saved_news_recovers_original_title_url_and_escapes_markup():
    url = "https://robertsspaceindustries.com/comm-link/article"
    context = panels.official_brief_context(f"【官网资讯】标题\n原题：Hello\n• <script>unsafe</script>\n{url}")
    html = panels.render_panel(context)
    assert context["title"] == "标题" and context["subtitle"] == "原题：Hello"
    assert url in html and "&lt;script&gt;unsafe&lt;/script&gt;" in html


def test_patch_groups_preserve_order_and_plain_text():
    points = ["本次开放全部波次测试。", "测试地区为美国。", "已修正多个货运任务。"]
    context = panels.official_brief_context(
        "【游戏补丁】PTU\n原文要点\n" + "\n".join(
            f"• {label}｜{point}" for label, point in zip(["测试范围", "测试范围", "合约"], points)))
    html = panels.render_panel({**context, "official_panel": True})
    assert html.count('class="brief-label"') == 2 and html.count('class="brief-point"') == 3
    assert panels.official_query_text(context).splitlines() == [
        "PTU", "原文要点", "测试范围", points[0], points[1], "合约", points[2]]


def test_news_without_summary_retains_its_notice_and_has_no_empty_list():
    context = panels.official_brief_context("【官网资讯】银河周报\n官方文章已发布，可查看官方原文。")
    html = panels.render_panel(context)
    assert "官方文章已发布，可查看官方原文。" in html and 'class="brief-point"' not in html


def test_store_card_splits_standalone_and_upgrade_with_same_name():
    context = panels.official_brief_context(
        "【RSI 商店变动】\n整船 WB 下架｜银河\nWB CCU 上架｜银河 · 目标舰 WB 估值 $360\n完整清单可查 /wb 或 /wbccu"
    )
    ships, upgrades, instructions = context["sections"]
    assert ships["title"] == "整船 WB" and ships["rows"][0][0]["v"] == "下架"
    assert upgrades["title"] == "WB CCU" and "估值 $360" in upgrades["rows"][0][1]["v"]
    assert "/wbccu" in instructions["paragraphs"][0]
    assert "官方商店 · https://robertsspaceindustries.com/pledge/" in panels.render_panel(context)


async def test_render_failure_preserves_fetched_query_data(monkeypatch):
    context = {"title": "最近补丁", "sections": [{"kind": "table", "headers": ["版本"], "rows": [[{"v": "5.0"}]]}]}
    monkeypatch.setattr(card_builder, "_official_panel", AsyncMock(side_effect=OSError("offline renderer")))
    assert await card_builder._official_query(context) == "最近补丁\n版本\n5.0"
    assert await card_builder._official_query(context, with_text=True) == (None, "最近补丁\n版本\n5.0")
    monkeypatch.setattr(card_builder, "_official_panel", AsyncMock(return_value=b"image"))
    assert await card_builder._official_query(context, with_text=True) == (b"image", "最近补丁\n版本\n5.0")


async def test_shop_can_keep_original_name_when_translation_catalog_offline():
    svc = SimpleNamespace(ship_zh=AsyncMock(side_effect=DataSourceError("Wiki", "未连接")))
    assert await card_builder.store_ship_zh(svc, "Galaxy") is None
    assert await card_builder._upgrade_zh(svc, [SimpleNamespace(name="Galaxy")]) == {}
