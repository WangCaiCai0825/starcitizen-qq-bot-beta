from types import SimpleNamespace as NS

from scdata.patch_summary import PatchSummary, load_cache, parse_summary, save_cached
from scdata.sources.rsi_store import thread_text

MODEL_OUTPUT = """概括：Alpha 5.0 PTU 第 3 波测试，重点是稳定性和 Starchitect POI。

【主要修复】
- 修复多处客户端崩溃
- 修复多处客户端崩溃
- Arclight 手枪空弹匣问题修复

**【测试重点】**
- 25 倍声望奖励
【已知问题】
（无）
"""


def test_parse_summary_orders_sections_and_drops_repeats():
    s = parse_summary(MODEL_OUTPUT, "gpt-oss:20b")
    assert s.overview.startswith("Alpha 5.0 PTU")
    assert [t for t, _ in s.sections] == ["测试重点", "主要修复"]  # 按固定顺序，空的分类丢掉
    assert dict(s.sections)["主要修复"] == ["修复多处客户端崩溃", "Arclight 手枪空弹匣问题修复"]  # 复读的去掉
    assert parse_summary("模型胡言乱语") is None


def test_summary_cache_roundtrip(tmp_path):
    path = tmp_path / "s.json"
    save_cached("579522", PatchSummary("概括", [("主要修复", ["a"])], "m"), path)
    got = load_cache(path)["579522"]
    assert (got.overview, got.sections, got.model) == ("概括", [("主要修复", ["a"])], "m")


def test_thread_text_from_spectrum():
    data = {"content_blocks": [{"type": "text", "data": {"blocks": [
        {"text": "Alpha Patch 5.0 has been released"}, {"text": ""}, {"text": ""}, {"text": ""},
        {"text": "Known Issues"}, {"text": "- Thing"}]}}]}
    assert thread_text(data) == "Alpha Patch 5.0 has been released\n\nKnown Issues\n- Thing"


def test_pick_note_and_links_text():
    from src.plugins.sc_query.news import links_text, pick_note

    notes = [NS(id="2", version="5.0", channel="PTU", title="Star Citizen Alpha 5.0 PTU Patch Notes", url="https://x/2"),
             NS(id="1", version="4.10.2", channel="LIVE", title="Star Citizen Alpha 4.10.2 LIVE", url="https://x/1")]
    assert pick_note(notes, "").id == "2"
    assert pick_note(notes, "正式服").id == "1" and pick_note(notes, "4.10").id == "1"
    assert pick_note(notes, "9.9") is None
    text = links_text(notes[:1], [NS(title="IAE 2956", url="https://x/news")])
    assert text == "原文链接：\n补丁 5.0 测试服：https://x/2\n《IAE 2956》：https://x/news"


def test_patch_summary_card_context():
    from datetime import datetime

    from scdata.panels import patch_summary_context

    note = NS(version="5.0", channel="PTU", title="[Wave 3] Star Citizen Alpha 5.0 PTU Patch Notes", url="https://x/2", created=0)
    ctx = patch_summary_context(note, PatchSummary("概括一句", [("主要修复", ["修崩溃"])]), datetime(2026, 11, 23, 10, 0))
    assert ctx["title"] == "补丁 5.0 测试服 · 中文总结" and ctx["source"] == "原文：https://x/2"
    assert [s["title"] for s in ctx["sections"]] == ["概括", "主要修复"] and ctx["sections"][1]["paragraphs"] == ["· 修崩溃"]


async def test_push_sends_summary_card_then_links(monkeypatch, tmp_path):
    from src.plugins.sc_query import news

    note = NS(id="9", version="5.0", channel="PTU", title="5.0 PTU Patch Notes", url="https://x/9", created=0)
    sent = []

    class Svc:
        async def patch_notes(self):
            return [note]

        async def commlinks(self):
            return []

    async def summary_for(svc, n):
        return PatchSummary("概括", [("主要修复", ["修崩溃"])])

    async def card(n, s):
        return b"SUMMARY"

    async def send_to_group(group, message):
        sent.append((group, message))
        return True

    import nonebot

    from src.plugins import sc_core

    monkeypatch.setattr(news, "STATE_FILE", tmp_path / "state.json")
    news.save_state({"patch_notes": [], "commlinks": []})
    monkeypatch.setattr(news, "get_service", lambda: Svc())
    monkeypatch.setattr(news, "summary_for", summary_for)
    monkeypatch.setattr(news, "patch_summary_card", card)
    monkeypatch.setattr(news, "get_bots", lambda: {"x": object()})
    monkeypatch.setattr(sc_core, "send_to_group", send_to_group)
    monkeypatch.setattr(news.config, "sc_news_push_groups", [111])
    assert await news.check_news() == 1
    assert len(sent) == 2 and sent[0][0] == 111
    assert "SUMMARY" in str(sent[0][1]) or sent[0][1][0].type == "image"
    assert sent[1][1] == "原文链接：\n补丁 5.0 测试服：https://x/9"
    assert nonebot  # 只是确认 nonebot 已初始化
