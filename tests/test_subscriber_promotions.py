import html
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest

from scdata import subscriber_promotions as promos
from scdata.errors import DataSourceError
from scdata.sources.rsi_store import CommLink


ARTICLE = CommLink("21312", "December 2026 Subscriber Promotions",
                   "https://robertsspaceindustries.com/comm-link/transmission/21312-December-2026-Subscriber-Promotions",
                   "post", None, None, "1 hour ago")
ENTRIES = [
    ("Toy Pistol", "<li>A colorful pistol that launches foam darts.</li>"
     "<li>Current Centurion-level Subscribers get this item as part of their subscriptions.</li>"),
    ("Hornet Kiddie Ride", "<p>Current Imperator-level Subscribers get this item and the above Centurion-level item.</p>"),
    ("Play Kit", "<p>This pack is available for all subscribers to pledge for in the Subscriber Store.</p>"),
    ("Centurion Subscribers: Hornet Mk II (with 12-month insurance)", "<p><b>Anvil F7C Hornet Mk II:</b> Light fighter.</p>"),
    ("Imperator Subscribers: Super Hornet (with 24-month insurance)",
     "<p><strong>Anvil F7C Hornet Mk II:</strong> Light fighter.</p>"
     "<p><strong>Anvil F7C-M Super Hornet Mk II:</strong> Heavy fighter.</p>"),
]


def _html(entries=ENTRIES, *, component=True, extra=""):
    if component:
        faq = html.escape(json.dumps([{"title": n, "content": b} for n, b in entries]), quote=True)
        body = f'<g-faq :question-list="{faq}"></g-faq>'
    else:
        body = "".join(f'<div class="g-faq__tab"><div class="g-faq__header-title">{n}</div>'
                       f'<div class="g-faq__text">{b}</div></div>' for n, b in entries)
    return body + '<p>You can <a>subscribe</a> before <strong>December 8, 2026 (20:00 UTC)</strong>.</p>' + extra


@pytest.mark.parametrize("component", [True, False])
def test_official_components_and_browser_render_agree(component):
    data = promos.parse_month(_html(component=component), ARTICLE)
    assert data["gifts"] == {"centurion": ["Toy Pistol"], "imperator": ["Toy Pistol", "Hornet Kiddie Ride"]}
    assert data["vehicles"]["imperator"] == ["Anvil F7C Hornet Mk II", "Anvil F7C-M Super Hornet Mk II"]
    assert data["store_only"] == ["Play Kit"]
    assert data["claim_deadline"].startswith("2026-12-09 04:00")
    assert "foam darts" in data["descriptions"]["Toy Pistol"]
    assert not data["trials"]


def test_month_and_trial_evidence():
    assert promos.promotion_month(replace(ARTICLE, title="December 2026 Subscriber Newsletter")) is None
    assert promos.promotion_month(replace(ARTICLE, url="https://example.org/comm-link/a")) is None
    with pytest.raises(DataSourceError):
        promos.parse_month(_html(ENTRIES[:-1]), ARTICLE)
    with pytest.raises(DataSourceError):
        promos.parse_month('<meta property="og:title" content="July 2026 Subscriber Promotions">'+_html(), ARTICLE)
    trial = '<g-header><template>Imperator subscribers can test-fly the RSI Galaxy for seven days.</template></g-header>'
    now = int(time.time())
    assert promos.parse_month(_html(extra=trial), ARTICLE, published_at=now)["trials"] == ["RSI Galaxy"]
    assert not promos.parse_month(_html(extra=trial), ARTICLE, published_at=now-10*86400)["trials"]


async def test_discovery_only_accepts_requested_month(monkeypatch):
    async def list_articles(client, *, text):
        assert text == "December 2026 Subscriber Promotions"
        return [replace(ARTICLE, title="November 2026 Subscriber Promotions")]
    monkeypatch.setattr(promos, "commlinks", list_articles)
    assert await promos.discover_month(None, "2026-12") is None


async def test_follow_public_official_article_body_without_browser():
    url = "https://robertsspaceindustries.com/alexandria/html/example"
    data = json.dumps({"routerParams": {"props": {"content": {"htmlUrl": url}}}})
    requests = []

    def source(request):
        requests.append(str(request.url))
        body = (f'<div id="platform-client-root" data-platform-client-props="{html.escape(data, quote=True)}"></div>'
                if len(requests) == 1 else _html())
        return httpx.Response(200, text=body)

    async with httpx.AsyncClient(transport=httpx.MockTransport(source)) as client:
        svc = SimpleNamespace(client=client, settings=SimpleNamespace(http_proxy=""))
        result = await promos.fetch_month(svc, ARTICLE)
    assert requests == [ARTICLE.url, url]
    assert result["gifts"]["centurion"] == ["Toy Pistol"]
