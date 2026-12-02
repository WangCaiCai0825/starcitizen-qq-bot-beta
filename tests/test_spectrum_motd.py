from datetime import datetime, timezone

import httpx
import pytest

from scdata.errors import DataSourceError
from scdata.sources.spectrum_motd import FEED_URL, LOBBY_URL, fetch_motd, fetch_motd_history


def revision(sec, body):
    return {
        "id": f"motd-motd-sc-{sec}",
        "source": "CIG",
        "timestamp": datetime.fromtimestamp(sec, timezone.utc).isoformat(),
        "body": body,
        "title": "Truncated headline",
    }


def channel(*rows):
    return {"id": "sc-motd", "file": "sc-motd", "messages": list(rows)}


async def test_public_history_filters_channel_and_reads_full_revisions():
    earlier = revision(10000, "Monday: Test build available.")
    latest = revision(10001, "Tuesday: A potential new build.\r\n Monday:    Test build available.")
    old_format = dict(earlier, id="motd-38230-10000")
    data = [
        {"id": "patch-news", "messages": [revision(10003, "Other feed")]},
        {"id": "evo-motd", "messages": [revision(10002, "Other lobby")]},
        channel(latest, old_format, earlier),
    ]

    def public_response(request):
        assert request.method == "GET" and str(request.url) == FEED_URL
        assert "authorization" not in request.headers
        return httpx.Response(200, json=data)

    async with httpx.AsyncClient(transport=httpx.MockTransport(public_response)) as client:
        history = await fetch_motd_history(client)
        assert await fetch_motd(client) == history[-1]
    assert [item.updated_at for item in history] == [10000, 10001]
    assert history[-1].text == "Tuesday: A potential new build.\nMonday: Test build available."
    assert all(item.url == LOBBY_URL and "SC Feed" in item.source for item in history)


async def test_revision_fingerprint_ignores_time_and_link_markup():
    rows = [
        revision(20000, "Try [the test build](https://example.org/build)."),
        revision(20001, "Try the test build."),
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(
        200, json=[channel(*rows)]
    ))) as client:
        history = await fetch_motd_history(client)
    assert history[0].id == history[1].id


async def test_retries_a_stalled_connection():
    calls = 0

    def response(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectTimeout("timed out", request=request)
        return httpx.Response(200, json=[channel(revision(45, "Update"))])

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        assert (await fetch_motd_history(client))[0].text == "Update"
    assert calls == 2


@pytest.mark.parametrize("data", [
    {},
    [{"id": "evo-motd", "messages": [revision(42, "Private")]}],
    [channel()],
    [channel(dict(revision(42, "x"), id="motd-motd-evo-42"))],
    [channel(dict(revision(42, "x"), source="Other"))],
    [channel(dict(revision(42, "x"), timestamp="1992-01-01T00:00:00Z"))],
    [channel(revision(42, ""), revision(41, "An older complete item"))],
    [channel(revision(42, "Build one"), revision(42, "Build two"))],
])
async def test_incomplete_or_unconfirmed_feed_is_an_error(data):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(
        200, json=data
    ))) as client:
        with pytest.raises(DataSourceError):
            await fetch_motd_history(client)
