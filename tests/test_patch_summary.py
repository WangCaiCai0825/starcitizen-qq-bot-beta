from types import SimpleNamespace as NS

from scdata.patch_summary import PatchSummary, load_cache, parse_summary, save_cached
from scdata.sources.rsi_store import thread_text


async def test_same_note_reuses_unchanged_body_and_replaces_revised_summary(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock
    from src.plugins.sc_query import news

    path = tmp_path / "patch_summaries.json"
    monkeypatch.setattr(news.patch_summary, "CACHE_FILE", path)
    monkeypatch.setattr(news.config, "sc_patch_summary", True)
    svc = NS(patch_note_text=AsyncMock(side_effect=["first", "first", "edited", "edited"]))
    generate = AsyncMock(side_effect=[PatchSummary("first summary"), None, PatchSummary("revised summary")])
    monkeypatch.setattr(news.patch_summary, "summarize", generate)
    note = NS(id="1")

    assert (await news.summary_for(svc, note)).overview == "first summary"
    assert (await news.summary_for(svc, note)).overview == "first summary"
    assert await news.summary_for(svc, note) is None
    assert load_cache(path)["1"].overview == "first summary"
    assert (await news.summary_for(svc, note)).overview == "revised summary"
    assert generate.await_count == 3
    assert list(load_cache(path)) == ["1"]
    assert "first summary" not in path.read_text(encoding="utf-8")


def test_interrupted_summary_replace_keeps_last_good_file(tmp_path, monkeypatch):
    from pathlib import Path
    import pytest

    target = tmp_path / "summaries.json"
    save_cached("1", PatchSummary("previous"), target)
    def fail_replace(self, path):
        raise OSError("disk busy")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="disk busy"):
        save_cached("1", PatchSummary("new"), target)
    assert load_cache(target)["1"].overview == "previous"
    assert list(tmp_path.iterdir()) == [target]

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


def test_news_can_use_the_configured_qq_account_while_gateway_is_down(monkeypatch):
    from src.plugins.sc_query import news

    account = NS(id="bot")
    adapter = NS(qq_config=NS(qq_bots=[account]))
    monkeypatch.setattr(news, "get_adapter", lambda _: adapter)
    monkeypatch.setattr(news, "get_bots", lambda: {})
    monkeypatch.setattr(news, "_push_client", None)
    client = news._official_bot()
    assert client.self_id == account.id and client.adapter is adapter
    assert news._official_bot() is client
    assert news.get_bots() == {}
    adapter.qq_config.qq_bots = []
    assert news._official_bot() is None


async def test_new_brief_queues_once_and_reaches_official_group_even_in_standby(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock
    from src.plugins.sc_query import news

    older = NS(id="8", title="Earlier")
    newer = NS(id="9", title="5.0 PTU", url="https://robertsspaceindustries.com/spectrum/9")
    feed = AsyncMock(side_effect=[[older], [newer, older], [newer, older]])
    svc = NS(client=object(), patch_notes=feed, commlinks=AsyncMock(return_value=[]))
    snapshot = AsyncMock(side_effect=[{}, RuntimeError("RSI store offline"), {}])
    brief = AsyncMock(return_value="测试服更新\n" + newer.url)
    bot = NS(send_to_group=AsyncMock())
    monkeypatch.setattr(news, "STATE_FILE", tmp_path / "alerts.sqlite3")
    monkeypatch.setattr(news.config, "sc_news_push_groups", [111])
    monkeypatch.setattr(news, "get_service", lambda: svc)
    monkeypatch.setattr(news.spectrum_motd, "fetch_motd_history", AsyncMock(side_effect=RuntimeError("feed offline")))
    monkeypatch.setattr(news.news_briefs, "patch_brief", brief)
    monkeypatch.setattr(news, "official_brief_card", AsyncMock(return_value=b"jpeg"))
    monkeypatch.setattr(news.store_alerts, "fetch_store_snapshot", snapshot)
    monkeypatch.setattr(news, "_official_bot", lambda: bot)
    monkeypatch.setattr(news.brand, "official_group_openid", lambda g: "target" if g == 111 else None)

    await news.check_news()
    brief.assert_not_awaited()
    await news.check_news()
    await news.check_news()
    assert await news.deliver_alerts() == 1
    assert await news.deliver_alerts() == 0
    brief.assert_awaited_once_with(svc, newer)
    send = bot.send_to_group.await_args.kwargs
    assert send["group_openid"] == "target"
    assert send["message"]["file_image"][0].data["content"] == b"jpeg"
    assert send["message"].extract_plain_text() == "测试服更新"
    assert bot.send_to_group.await_count == 1


async def test_multi_page_gap_stops_at_previous_head(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock
    from src.plugins.sc_query import news

    state = news.AlertState(tmp_path / "alerts.sqlite3")
    state.observe_feed("news", ["4", "3"], [1], {})
    pages = [["8", "7"], ["6", "5"], ["4", "3", "2"]]
    fetch = AsyncMock(side_effect=[[NS(id=n) for n in page] for page in pages])
    brief = AsyncMock(side_effect=lambda entry: "alert " + entry.id)
    await news._check_feed(state, "news", fetch, brief, [1])
    assert [call.args[0].id for call in brief.await_args_list] == ["5", "6", "7", "8"]
    assert fetch.await_count == 3
    message = state.claim(1)
    assert message.text == "alert 5"


async def test_queries_with_links_fall_back_after_explicit_rejection():
    from unittest.mock import AsyncMock
    from nonebot.adapters.qq.exception import ActionFailed
    from nonebot.drivers import Response
    from src.plugins.sc_query import news

    error = ActionFailed(Response(400, content='{"message":"消息域名未报备"}'.encode()))
    send = AsyncMock(side_effect=[error, None])
    await news._send_presented(send, "标题\n正文", "标题\n正文", news.STORE_URL)
    assert send.await_count == 2
    delivered = send.await_args.args[0]
    assert "标题" in delivered and "正文" in delivered and "QQ" in delivered
    assert "https://" not in delivered


async def test_brief_media_failure_keeps_text_details_without_raw_url(monkeypatch):
    from unittest.mock import AsyncMock
    from nonebot.adapters.qq.exception import ActionFailed
    from nonebot.drivers import Response
    from src.plugins.sc_query import news

    url = "https://robertsspaceindustries.com/a"
    message = "标题\n正文\n" + url
    monkeypatch.setattr(news.brand, "official_group_openid", lambda _: "target")
    error = ActionFailed(Response(400, content=b'{"message":"invalid file_info"}'))
    for renderer, responses in [(AsyncMock(return_value=b"jpeg"), [error, None]),
                                (AsyncMock(side_effect=RuntimeError("render failed")), [None])]:
        monkeypatch.setattr(news, "official_brief_card", renderer)
        bot = NS(send_to_group=AsyncMock(side_effect=responses))
        await news._deliver_one(bot, 1, message)
        assert bot.send_to_group.await_count == len(responses)
        reply = bot.send_to_group.await_args.kwargs["message"]
        assert reply.type == "text" and reply.data["text"] == "标题\n正文"


async def test_adapter_uploads_silently_and_submits_card_and_caption_in_one_message(monkeypatch):
    from unittest.mock import AsyncMock
    from nonebot.adapters.qq import Bot
    from src.plugins.sc_query import news

    class Transport:
        _prepare_message = staticmethod(Bot._prepare_message)
        _extract_send_message = staticmethod(Bot._extract_send_message)
        _extract_qq_media = staticmethod(Bot._extract_qq_media)
        send_to_group = Bot.send_to_group

    bot = Transport()
    bot.post_group_files = AsyncMock(return_value=NS(file_info="upload-id"))
    bot.post_group_messages = AsyncMock(return_value=NS(id="accepted"))
    monkeypatch.setattr(news, "official_brief_card", AsyncMock(return_value=b"jpeg"))
    monkeypatch.setattr(news.brand, "official_group_openid", lambda _: "target")
    url = "https://robertsspaceindustries.com/comm-link/example"
    await news._deliver_one(bot, 1, "【官网资讯】活动开放\n• 周五起所有玩家都可报名。\n" + url)
    bot.post_group_files.assert_awaited_once()
    assert not bot.post_group_files.await_args.kwargs["srv_send_msg"]
    bot.post_group_messages.assert_awaited_once()
    submitted = bot.post_group_messages.await_args.kwargs
    assert submitted["msg_type"] == 7 and submitted["media"].file_info == "upload-id"
    assert submitted["content"] == "周五起所有玩家都可报名。"


async def test_query_media_rejection_sends_same_capture_with_prices():
    from unittest.mock import AsyncMock
    from nonebot.adapters.qq.exception import ActionFailed
    from nonebot.drivers import Response
    from src.plugins.sc_query import news

    capture = AsyncMock(return_value=(b"jpeg", "整船 WB\nSkylark · $40"))
    error = ActionFailed(Response(413))
    matcher = NS(send=AsyncMock(side_effect=[error, None]), finish=AsyncMock())
    await news._finish_query(matcher, capture(), news.STORE_URL)
    assert matcher.send.await_args.args[0] == "整船 WB\nSkylark · $40\n" + news.STORE_URL
    capture.assert_awaited_once()


def test_store_caption_distinguishes_ship_upgrade_and_stock_state():
    from scdata.news_caption import brief_body, brief_caption

    message = ("【RSI 商店变动】\n整船 WB 售罄｜Liberator\nWB CCU 下架｜Galaxy\n"
               "WB CCU 下架｜Liberator\n完整清单可查 /wb 或 /wbccu")
    caption = brief_caption(brief_body(message))
    assert "1 款整船 WB 售罄" in caption and "2 款 WB 升级包下架" in caption
    assert "Liberator" in caption and "Galaxy" in caption


def test_patch_caption_preserves_uncertainty_and_never_shows_the_source_url():
    from scdata.news_caption import brief_body, brief_caption

    message = ("【游戏补丁】测试服 PTU\n• 测试重点｜测试服启用了 50 倍声望奖励。\n"
               "• 尝试修复｜运输合约可能无法交付。\n原文：https://robertsspaceindustries.com/example")
    body = brief_body(message)
    assert "原文" not in body and "https" not in body
    caption = brief_caption(body)
    assert "50 倍声望" in caption and "尝试修复" in caption and "运输合约" in caption
