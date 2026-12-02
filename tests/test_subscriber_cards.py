from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from scdata import subscriber_cards as cards


async def test_monthly_card_keeps_tier_and_source_without_a_link_in_qq_text(monkeypatch):
    payload = {"kind": "monthly", "month": "2026-12", "url": "https://robertsspaceindustries.com/article",
               "gifts": {"centurion": ["Toy Pistol"], "imperator": ["Toy Pistol", "Hornet Kiddie Ride"]},
               "vehicles": {"centurion": ["Hornet"], "imperator": ["Hornet", "Super Hornet"]}, "trials": []}
    loc = SimpleNamespace(zh_for_en={"Hornet Kiddie Ride": "大黄蜂儿童摇摇车", "Hornet": "大黄蜂"}.get)
    payload = await cards.localize_subscriber_payload(SimpleNamespace(localization=AsyncMock(return_value=loc)), payload)
    render = AsyncMock(return_value=b"image")
    monkeypatch.setattr(cards, "_official_panel", render)
    assert await cards.render_subscriber_card(payload) == b"image"
    context = render.await_args.args[0]
    assert context["official_url"] == payload["url"]
    assert len(context["sections"]) == 2
    centurion, imperator = context["sections"]
    assert centurion["groups"][0]["points"] == ["玩具手枪（Toy Pistol）"]
    assert "大黄蜂儿童摇摇车（Hornet Kiddie Ride）" in imperator["groups"][0]["points"]
    assert "https://" not in cards.subscriber_text(payload) + cards.subscriber_caption(payload)


def test_seven_day_card_only_prints_exact_end_if_official():
    trial = {"kind": "trial", "ships": ["Argus"], "url": "https://robertsspaceindustries.com/live",
             "basis": "官方公告已列出新载具。", "published_at": 1796169600}
    assert "体验截止" not in cards.subscriber_text(trial)
    trial["expires_at"] = int(datetime(2026, 12, 8, 12, tzinfo=timezone.utc).timestamp())
    assert "2026 年 12 月 08 日 20:00（北京时间）" in cards.subscriber_text(trial)
    assert "Imperator" in cards.subscriber_caption(trial)


def test_store_and_gifts_are_separate_and_expired_trials_disappear():
    payload = {"kind": "monthly", "month": "2026-12", "url": "https://robertsspaceindustries.com/article",
               "gifts": {"centurion": ["Toy Pistol"], "imperator": ["Toy Pistol", "Hornet Kiddie Ride"]},
               "vehicles": {"centurion": ["Hornet"], "imperator": ["Hornet", "Super Hornet"]},
               "descriptions": {"Toy Pistol": "Fires foam darts.", "F7C Hornet Play Kit": "Includes the Toy Pistol and Hornet Kiddie Ride."},
               "claim_deadline": "2026-12-09 04:00（北京时间）", "store_only": ["F7C Hornet Play Kit"],
               "trials": ["Argus"], "trial_expires_at": 1}
    text = cards.subscriber_text(payload)
    grants, store = text.split("订阅商店另购")
    assert "F7C Hornet Play Kit" not in grants and "内含" in store
    assert "泡沫软弹" in grants and "2026-12-09 04:00" in store
    assert "Argus" not in text and "七天" not in cards.subscriber_caption(payload)
