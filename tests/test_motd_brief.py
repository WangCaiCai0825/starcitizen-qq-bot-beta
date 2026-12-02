from unittest.mock import AsyncMock

import pytest

from scdata import news_briefs
from scdata.news_caption import brief_body, brief_caption
from scdata.panels import official_brief_context


URL = "https://robertsspaceindustries.com/spectrum/community/SC/lobby/38230"


@pytest.mark.asyncio
async def test_plan_is_distinct_from_previous_release_on_card_and_caption(monkeypatch):
    translator = AsyncMock(return_value=["任务团队正在征集针对 5.0 任务公告板的反馈。"])
    monkeypatch.setattr(news_briefs, "_translated", translator)
    lines = [
        "☁️ (Tysdagr) We are currently putting together a new build for a potential 5.0 PTU release later today",
        "☁️ (Mánadagr) A new 5.0 PTU Update is now available to all backers! VERSION 5.0.0-PTU.13320575 | "
        "The mission team is looking for more feedback on the mission boards in 5.0.",
    ]
    message = await news_briefs.motd_brief(lines, URL)
    context = official_brief_context(message)
    assert context["official_url"] == URL
    assert context["source"] == "CIG Spectrum · SC Feed 转录"
    sections = context["sections"][0]["groups"]
    assert [row["label"] for row in sections] == ["周二", "周一"]
    plan, release = (row["points"] for row in sections)
    assert "可能在公告当天晚些时候发布" in plan[0] and "已" not in plan[0]
    assert "已向全体支持者开放" in release[0] and "5.0.0-PTU.13320575" in release[0]
    assert "反馈" in release[1]
    caption = brief_caption(brief_body(message))
    assert caption.startswith("周二公告") and caption.index("可能") < caption.index("周一公告")
    assert "https://" not in caption


@pytest.mark.parametrize("translation", [[], ["4.2 PTU 已经上线。"]])
@pytest.mark.asyncio
async def test_translation_fallback_preserves_postponed_or_unconfirmed_announcement(monkeypatch, translation):
    monkeypatch.setattr(news_briefs, "_translated", AsyncMock(return_value=translation))
    source = "We may release 4.2 PTU, but not today."
    message = await news_briefs.motd_brief([source], URL)
    assert source in message and "已经上线" not in message and message.endswith(URL)
    assert brief_caption(brief_body(message)) == "Spectrum 测试频道公告已更新，本条内容见卡片内的官方原文。"
