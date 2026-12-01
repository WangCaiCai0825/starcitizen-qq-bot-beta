from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scdata import news_briefs
from scdata.news_translate import translated_lines
from scdata.panels import official_brief_context
from scdata.sources.rsi_store import PatchNote


def test_one_unambiguous_chinese_translation_can_omit_numbering():
    assert translated_lines("货运合约已开放。[end of text]".encode(), 1) == ["货运合约已开放。"]
    with pytest.raises(ValueError):
        translated_lines("货运合约已开放。\n补充说明".encode(), 1)


def test_detailed_patch_covers_sections_and_preserves_uncertainty():
    body = """Testing/Feedback Focus
Test stability when travelling between stations.
Feature Updates
Contracts
Courier contract rewards increased for deliveries to orbital facilities.
Audio
A broad update this week. Mission completion audio now plays when a courier contract ends.
Bug Fixes
Potential Fix: Cargo disappearing when a player retrieves a stored ship.
Known Issues
The navigation display can remain blank after emergency landing.
Crash Fixes
Potential Fix: Server deadlock when scanning oversized cargo containers.
"""
    points = news_briefs.patch_points(body, limit=7)
    assert {label for label, _ in points} >= {"测试重点", "合约", "音效", "尝试修复", "已知问题", "稳定性·尝试修复"}
    assert ("音效", "Mission completion audio now plays when a courier contract ends.") in points
    assert len({text for _, text in points}) == len(points)


def test_patch_scope_includes_only_conditions_reported_by_cig():
    assert news_briefs._patch_scope("Feature Updates\nNew contracts.") == ""
    assert news_briefs._patch_scope("Server Info: EPTU Channel - EU Only\nLong-Term Persistence: Disabled") == (
        "EPTU 仅开放欧洲区服务器，长期持久化（LTP）已关闭。"
    )
    assert "美国" not in news_briefs._patch_scope("Audience: Evocati")


async def test_wrong_numeric_unit_retains_official_source(monkeypatch):
    source = "The location inventory is now limited to 7,500 SCU."
    svc = SimpleNamespace(patch_note_text=AsyncMock(return_value="Feature Updates\n" + source))
    note = PatchNote("1", "Patch", "https://robertsspaceindustries.com/spectrum/1", 0, "5.0", "PTU")
    monkeypatch.setattr(news_briefs, "_translated", AsyncMock(return_value=["地点库存上限为 7,500 信用点。"]))
    message = await news_briefs.patch_brief(svc, note)
    assert "官方原文 · " + source in message and "信用点" not in message


async def test_short_note_uses_only_supported_points(monkeypatch):
    svc = SimpleNamespace(patch_note_text=AsyncMock(return_value="Testing/Feedback Focus\n12x Rep reward multiplier is currently active on EPTU"))
    note = PatchNote("2", "Patch", "https://robertsspaceindustries.com/spectrum/2", 0, "5.0", "EPTU")
    monkeypatch.setattr(news_briefs, "_translated", AsyncMock(return_value=[]))
    message = await news_briefs.patch_brief(svc, note)
    assert "本轮 EPTU 的声望奖励为通常的 12 倍。" in message
    assert message.count("•") == 1 and "适用范围" not in message


@pytest.mark.parametrize(("translation", "expected"), [
    ("载具可运载 1/8 SCU货物。", "载具可运载 1/8 SCU货物。"),
    ("载具可运载 8 SCU货物。", "官方原文 · "),
])
async def test_fractional_units_must_match_in_full(monkeypatch, translation, expected):
    body = "Feature Updates\nThe new vehicle can hold 1/8 SCU of cargo."
    svc = SimpleNamespace(patch_note_text=AsyncMock(return_value=body))
    note = PatchNote("3", "Patch", "https://robertsspaceindustries.com/spectrum/3", 0, "5.0", "PTU")
    monkeypatch.setattr(news_briefs, "_translated", AsyncMock(return_value=[translation]))
    assert expected in await news_briefs.patch_brief(svc, note)


async def test_partial_translation_renders_each_category(monkeypatch):
    body = """Audience: All Backers
Testing/Feedback Focus
12x Rep reward multiplier is currently active on PTU
Bug Fixes
Potential Fix: Cargo occasionally disappearing when a ship returns to port."""
    svc = SimpleNamespace(patch_note_text=AsyncMock(return_value=body))
    note = PatchNote("4", "Patch", "https://robertsspaceindustries.com/spectrum/4", 0, "5.0", "PTU")
    monkeypatch.setattr(news_briefs, "_translated", AsyncMock(return_value=[]))
    card = official_brief_context(await news_briefs.patch_brief(svc, note))
    section = card["sections"][0]
    assert section["kind"] == "brief"
    groups = {g["label"]: g["points"][0] for g in section["groups"]}
    assert {"适用范围", "测试重点", "尝试修复"} == set(groups)
    assert groups["尝试修复"].startswith("原文要点 · Cargo")
