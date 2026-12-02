from types import SimpleNamespace
from unittest.mock import AsyncMock

from scdata.alert_state import AlertState


async def test_scheduled_motd_recovers_missed_edits_and_delivers_to_qq_once(tmp_path, monkeypatch):
    from src.plugins.sc_query import news

    url = "https://robertsspaceindustries.com/spectrum/community/SC/lobby/38230"
    monday = "The earlier PTU build is available."
    tuesday = "We are preparing a potential release."
    release = "The new build is now available."
    entries = [SimpleNamespace(updated_at=i, text=text, url=url) for i, text in enumerate(
        [monday, tuesday + "\n" + monday, release + "\n" + monday], start=1)]
    fetch = AsyncMock(side_effect=[entries[:1], TimeoutError(), entries, entries, entries])
    monkeypatch.setattr(news.spectrum_motd, "fetch_motd_history", fetch)
    build = AsyncMock(side_effect=[ValueError("translation failed"), "周二准备中\n" + url, "新版已开放\n" + url])
    monkeypatch.setattr(news.news_briefs, "motd_brief", build)
    monkeypatch.setattr(news, "STATE_FILE", tmp_path / "alerts.sqlite3")
    monkeypatch.setattr(news.config, "sc_news_push_groups", [71])
    svc = SimpleNamespace(client=object(), patch_notes=AsyncMock(return_value=[]), commlinks=AsyncMock(return_value=[]))
    monkeypatch.setattr(news, "get_service", lambda: svc)
    monkeypatch.setattr(news.store_alerts, "fetch_store_snapshot", AsyncMock(return_value={}))
    monkeypatch.setattr(news, "official_brief_card", AsyncMock(return_value=b"card"))
    monkeypatch.setattr(news.brand, "official_group_openid", lambda group: "subscribed" if group == 71 else None)
    qq = SimpleNamespace(send_to_group=AsyncMock())
    monkeypatch.setattr(news, "_official_bot", lambda: qq)

    for _ in range(3):
        await news.check_news()
        assert await news.deliver_alerts() == 0
        assert AlertState(news.STATE_FILE).motd_revision("spectrum_sc_testing_chat") == 1
    await news.check_news()
    await news.check_news()
    assert await news.deliver_alerts() == 2
    assert await news.deliver_alerts() == 0
    assert [call.args for call in build.await_args_list] == [([tuesday], url), ([tuesday], url), ([release], url)]
    delivered = [call.kwargs for call in qq.send_to_group.await_args_list]
    assert all(payload["group_openid"] == "subscribed" for payload in delivered)
    assert [payload["message"].extract_plain_text() for payload in delivered] == ["周二准备中", "新版已开放"]
