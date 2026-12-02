from types import SimpleNamespace
from unittest.mock import AsyncMock

from scdata import subscriber_alerts as alerts
from scdata.alert_state import AlertState
from scdata.sources.rsi_store import CommLink, PatchNote


async def test_late_monthly_post_after_month_check_retries_and_reaches_qq_once(tmp_path, monkeypatch):
    from src.plugins.sc_query import news

    path = tmp_path / "alerts.sqlite3"
    state = AlertState(path)
    stamp = alerts.datetime(2026, 12, 2, tzinfo=alerts.BEIJING).timestamp()
    clock = [stamp]
    monkeypatch.setattr(alerts.time, "time", lambda: clock[0])
    discover = AsyncMock(return_value=None)
    monkeypatch.setattr(alerts.promotions, "discover_month", discover)
    async def localize(svc, payload):
        return payload
    monkeypatch.setattr(alerts, "localize_subscriber_payload", localize)
    article = CommLink("21312", "December 2026 Subscriber Promotions",
                       "https://robertsspaceindustries.com/comm-link/transmission/21312-December-2026-Subscriber-Promotions",
                       "post", None, None, "4 minutes ago")
    payload = dict(kind="monthly", month="2026-12", gifts={"centurion":["A"], "imperator":["A","B"]},
                   vehicles={"centurion":["Ship A"], "imperator":["Ship A","Ship B"]}, trials=[], url=article.url)
    fetch = AsyncMock(side_effect=[TimeoutError(),payload])
    monkeypatch.setattr(alerts.promotions, "fetch_month", fetch)
    svc = SimpleNamespace(client=object())
    assert await alerts.check(state, svc, [71]) == 0
    assert await alerts.check(state, svc, [71]) == 0
    discover.assert_awaited_once()
    state.observe_feed("commlinks", ["old"], [71], {})
    generic = AsyncMock()
    await news._check_feed(state, "commlinks", AsyncMock(return_value=[article,CommLink(
        "old","Old","https://robertsspaceindustries.com/old","post",None,None,None)]),
        generic, [71], capture=alerts.capture_feed)
    generic.assert_not_awaited()
    assert await alerts.check(state, svc, [71]) == 0
    assert state.claim(71) is None
    clock[0] += 601
    assert await alerts.check(AlertState(path), svc, [71]) == 1
    assert await alerts.monthly_payload(state, svc, article) == payload
    assert fetch.await_count == 2
    alerts.capture_feed(state, "commlinks", [article])
    assert await alerts.check(state, svc, [71]) == 0
    monkeypatch.setattr(news, "STATE_FILE", path)
    monkeypatch.setattr(news.config, "sc_news_push_groups", [71])
    monkeypatch.setattr(news.brand, "official_group_openid", lambda group: "subscribed")
    monkeypatch.setattr(news.subscriber_cards, "render_subscriber_card", AsyncMock(return_value=b"sub-card"))
    bot = SimpleNamespace(send_to_group=AsyncMock())
    monkeypatch.setattr(news, "_official_bot", lambda: bot)
    assert await news.deliver_alerts() == 1
    assert await news.deliver_alerts() == 0
    msg = bot.send_to_group.await_args.kwargs["message"]
    assert msg["file_image"][0].data["content"] == b"sub-card"
    assert "Ship B" in msg.extract_plain_text() and "https://" not in msg.extract_plain_text()
    # An explicit /官网新闻 request reuses the complete card, even after the group alert was sent.
    svc.commlinks = AsyncMock(return_value=[article])
    monkeypatch.setattr(news, "get_service", lambda: svc)
    monkeypatch.setattr(news.article_cmd, "send", AsyncMock())
    monkeypatch.setattr(news.article_cmd, "finish", AsyncMock())
    monkeypatch.setattr(news.news_briefs, "commlink_brief", generic)
    await news._latest_article()
    assert "Ship B" in news.article_cmd.send.await_args.args[0].extract_plain_text()
    generic.assert_not_awaited()
    assert fetch.await_count == 2


async def test_trial_cross_feed_dedup_and_expiry(tmp_path, monkeypatch):
    state = AlertState(tmp_path / "state.db")
    now = int(alerts.time.time())
    note = PatchNote("1","4.10.3 LIVE","https://robertsspaceindustries.com/spectrum/test",now,"4.10.3","LIVE")
    article = CommLink("3","Imperator Test Flight","https://robertsspaceindustries.com/comm-link/test","post",None,None,None)
    monkeypatch.setattr(alerts.flights,"patch_candidate", lambda entry: True)
    monkeypatch.setattr(alerts.flights,"article_candidate", lambda entry: True)
    alerts.capture_feed(state, "patches", [note])
    alerts.capture_feed(state, "commlinks", [article])
    first = dict(kind="trial", ships=["Ship A"], published_at=now, url=note.url, basis="正式服公告")
    assert alerts._finish(state, "patch", "1", first, [71]) == 1
    assert alerts._finish(state, "article", "3", dict(first, ships=["Ship A","Ship B"]), [71]) == 1
    one = state.claim(71)
    assert alerts.unpack(one.text)["ships"] == ["Ship A"]
    state.ack(one)
    two = state.claim(71)
    assert alerts.unpack(two.text)["ships"] == ["Ship B"]
    assert not alerts.expired(first)
    monkeypatch.setattr(alerts.time, "time", lambda: now+alerts.WEEK+1)
    assert alerts.expired(first)
