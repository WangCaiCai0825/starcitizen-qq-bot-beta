from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scdata import news_briefs
from scdata.config import Settings
from scdata.news_translate import translated_lines
from scdata.sources.rsi_store import CommLink, PatchNote


def test_patch_selection_keeps_release_state_and_uncertainty():
    body = """Version 5.0.0-PTU.123456
Audience: All Backers
Testing/Feedback Focus
Vehicle stability during long flights
Feature Updates
Added a new set of missions involving freight terminals.
Known Issues
One station hangar can remain closed when a ship is retrieved.
Bug Fixes
Potential Fix: Quantum travel routes resetting immediately after being set.
"""
    points = news_briefs.patch_points(body)
    assert [label for label, _ in points] == ["功能更新", "尝试修复", "测试重点"]
    assert all("Audience" not in detail and "Version" not in detail for _, detail in points)


def test_live_summary_recognizes_short_bullets_and_repair_section():
    body = """Features and Gameplay
Gameplay
► Expo
► InterSec missions
Bug Fixes and Technical Updates
Alpha 4.10.3 closes 129 issues, including hangar and vehicle HUD issues.
36 of these came to us through the Issue Council.
"""
    assert news_briefs.patch_points(body) == [
        ("玩法更新", "Expo"),
        ("修复", "Alpha 4.10.3 closes 129 issues, including hangar and vehicle HUD issues."),
        ("玩法更新", "InterSec missions"),
    ]


def test_article_browser_uses_bot_direct_setting_and_explicit_proxy_precedence(monkeypatch):
    monkeypatch.setattr(news_briefs, "getproxies_environment", lambda: {"no": "*"})
    assert news_briefs._article_browser_options(None) == {"args": ["--no-proxy-server"]}
    options = news_briefs._article_browser_options("http://reader:sample@localhost:8080")
    assert options == {"proxy": {"server": "http://localhost:8080", "username": "reader", "password": "sample"}}
    monkeypatch.setattr(news_briefs, "getproxies_environment", lambda: {})
    assert news_briefs._article_browser_options(None) == {}


def test_article_extract_ignores_navigation_and_disclaimer():
    html = """<nav><article><p>Choose our other products and official websites here.</p></article></nav>
    <div class="g-header__content-body"><p>New guild missions are available in the Pyro system.</p></div>
    <footer><article><p>Cloud Imperium Games. Legal, copyright, terms of service.</p></article></footer>"""
    assert news_briefs._article_paragraphs(html) == ["New guild missions are available in the Pyro system."]


def test_weekly_article_uses_editorial_body_before_community_spotlights():
    release = "The new vehicles are now flyable in the Persistent Universe."
    schedule = "All three events close on November 27 at the expo center."
    html = f"""<article><div class="g-feature__body"><p>Check out the latest photos from our community.</p></div></article>
    <div class="g-article__body"><p>{release}</p></div>
    <div class="g-article__body"><p>{schedule}</p></div>
    <article><p>Every week, we feature a new player creation.</p></article>"""
    assert news_briefs._article_paragraphs(html) == [release, schedule]


def test_article_prioritises_dates_and_scope_in_original_order():
    release = "The new ship repair service opens on March 14 at 18:00 UTC."
    scope = "The initial rollout includes Area18, Lorville, and New Babbage."
    paragraphs = ["Each year we celebrate everything that makes our community special.",
                  f"For pilots everywhere, there is something for everyone. {release} {scope}",
                  "We look forward to seeing you all again in the universe."]
    assert news_briefs._article_points(paragraphs) == [release, scope]


def test_translation_rejects_missing_and_reordered_lines():
    assert translated_lines("1. 新任务\n2. 新星系 [end of text]".encode(), 2) == ["新任务", "新星系"]
    with pytest.raises(ValueError):
        translated_lines("2. 甲\n1. 乙".encode(), 2)


async def test_patch_brief_coordinates_channel_with_source(monkeypatch):
    note = PatchNote("12", "Patch notes", "https://robertsspaceindustries.com/spectrum/x", 0, "5.0", "PTU")
    svc = SimpleNamespace(patch_note_text=AsyncMock(return_value="VERSION 5.0.0-PTU.123456\nBug Fixes\nPotential Fix: Quantum travel routes resetting immediately after being set."))
    monkeypatch.setattr(news_briefs, "_translated", AsyncMock(return_value=["设定的量子航线可能立即重置。"]))
    result = await news_briefs.patch_brief(svc, note)
    assert "测试服 PTU · 5.0.0-PTU.123456" in result and "尝试修复" in result
    assert result.splitlines()[-1] == note.url


async def test_news_uses_full_sentence_from_official_description_on_failure(monkeypatch):
    monkeypatch.setattr(news_briefs, "article_paragraphs", AsyncMock(return_value=[]))
    translate = AsyncMock(return_value=["新航线", "首条航线已经开放。"])
    monkeypatch.setattr(news_briefs, "_translated", translate)
    link = CommLink("1", "New Route", "https://robertsspaceindustries.com/comm-link/news/1-X", None, None,
                    "The first route is open. The next route", None)
    msg = await news_briefs.commlink_brief(SimpleNamespace(client=None, settings=Settings()), link)
    translate.assert_awaited_once_with(["New Route", "The first route is open."])
    assert "原题：New Route" in msg and msg.endswith(link.url)


async def test_original_points_remain_available_when_both_local_translators_fail(monkeypatch):
    monkeypatch.setattr(news_briefs, "_translated", AsyncMock(return_value=[]))
    point = "A new cargo mission is available at the orbital station."
    monkeypatch.setattr(news_briefs, "article_paragraphs", AsyncMock(return_value=[point]))
    svc = SimpleNamespace(client=None, settings=Settings(), patch_note_text=AsyncMock(return_value="Feature Updates\n" + point))
    note = PatchNote("12", "Release", "https://robertsspaceindustries.com/spectrum/12", 0, "5.0", "PTU")
    article = CommLink("13", "Cargo Update", "https://robertsspaceindustries.com/comm-link/13", None, None, "", None)
    for message, source in [(await news_briefs.patch_brief(svc, note), note.url),
                            (await news_briefs.commlink_brief(svc, article), article.url)]:
        assert point in message and "原文要点" in message
        assert message.endswith(source)
