from types import SimpleNamespace
from unittest.mock import AsyncMock

from scdata import news_briefs
from scdata.sources.rsi_store import CommLink


def test_news_balances_story_and_weekly_schedule():
    paragraphs = [
        "Every week, we select one amazing piece of content submitted to the Community Hub.",
        "The highlighted content creator will be awarded an MVP badge on Spectrum.",
        "New salvage missions are available in three star systems.",
        "Alpha 5.0 is now open to all waves on the PTU.",
        "Wednesday brings the latest Roadmap Update and Roadmap Roundup.",
        "Then on Thursday, Patch Watch returns for Alpha 5.0! This time, we look at missile lock changes.",
        "On Friday, Behind the Ships returns with a special focus on ground vehicles!",
    ]
    assert news_briefs._article_points(paragraphs) == paragraphs[2:]


async def test_weekly_heading_and_source_facts_survive_incomplete_translation(monkeypatch):
    url = "https://robertsspaceindustries.com/comm-link/transmission/21467-This-Week-In-Star-Citizen"
    link = CommLink("21467", "This Week in Star Citizen - November 2, 2026", url, None, None, None, None)
    paragraphs = ["Alpha 5.0 is now open to all waves on the PTU.",
                  "Wednesday brings the latest Roadmap Update and Roadmap Roundup."]
    monkeypatch.setattr(news_briefs, "article_paragraphs", AsyncMock(return_value=paragraphs))
    monkeypatch.setattr(news_briefs, "_translated", AsyncMock(return_value=[
        "2026年11月2日，", "Alpha 5.0 对所有测试批次开放。", "周三有路线图解读和路线图解读。",
    ]))
    message = await news_briefs.commlink_brief(SimpleNamespace(client=None, settings=SimpleNamespace(http_proxy=None)), link)
    assert message.splitlines()[0] == "【官网资讯】星际公民本周动态"
    assert "November 2" not in message and "2026年11月2日" not in message
    assert "PTU 测试服" in message and "路线图更新和路线图解读" in message
    assert message.endswith(url)


def test_weekly_shell_waits_for_editorial_body():
    placeholder = "<article><p>This week's featured picture is available from the Community Hub.</p></article>"
    assert news_briefs._article_paragraphs(placeholder, editorial_only=True) == []
