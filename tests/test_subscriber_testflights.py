from types import SimpleNamespace
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from scdata.subscriber_testflights import (
    article_candidate, patch_candidate, publication_time, trial_from_article,
    trial_from_lines, trial_from_patch,
)

POST = "https://robertsspaceindustries.com/comm-link/transmission/17233-September-2949-Subscriber-Promotions"
PATCH = "https://robertsspaceindustries.com/spectrum/community/SC/forum/190048/thread/live-release"
ISSUED = int(datetime(2019, 9, 12, tzinfo=timezone.utc).timestamp())


def note(channel="LIVE", title="Alpha 4.10.3 LIVE Release Notes"):
    return SimpleNamespace(url=PATCH, title=title, channel=channel, created=ISSUED)


def article(title, *, url=POST, ago="just now"):
    return SimpleNamespace(url=url, title=title, summary="", kind="post", ago=ago)


def test_live_new_models_and_stop_at_next_heading():
    lines = ["New Flyable Ships", "Anvil Asgard", "• 890 Jump", "Locations", "Port Olisar",
             "New Ground Vehicles: Tumbril Storm", "New ship: MISC Fortune",
             "► New Ships available for aUEC in game", "Drake Vulture",
             "The Anvil Paladin is now flight-ready."]
    data = trial_from_lines(lines, PATCH, ISSUED, live=True)
    assert data["ships"] == ["Anvil Asgard", "890 Jump", "Tumbril Storm", "MISC Fortune", "Anvil Paladin"]
    assert "expires_at" not in data
    assert data["published_at"] == ISSUED


@pytest.mark.parametrize("lines", [
    ["► New Ships available for aUEC in game", "Anvil Asgard"],
    ["New Ship Weapons", "Anvil Ballista"],
    ["New Ship: Drake Cutter Paint"],
    ["New Ship Sale: Aegis Sabre"],
    ["The Drake Cutter is now flyable on PTU."],
    ["Imperator subscribers can test-fly the MISC Hull C for the whole month."],
    ["Imperator Test Flight: Esperia Prowler", "When it goes live, you will receive access."],
    ["Imperator Test Flight: Esperia Prowler"],
    ["All newly released ships may be test-flown by Imperators for one week."],
    ["Imperator subscribers can fly the Anvil Asgard for one week when it goes live."],
])
def test_false_positives(lines):
    assert trial_from_lines(lines, PATCH, ISSUED, live=True) is None


def test_explicit_named_ship_and_official_utc_end():
    result = trial_from_lines([
        "Exclusively for Imperators, the 890 Jump will be available to fly at no additional charge as part of the Imperator Test Flight perk.",
        "This Test Flight runs from Patch Day (September 6th) until September 14th at 0700 UTC.",
    ], POST, ISSUED)
    assert result["ships"] == ["890 Jump"]
    assert result["expires_at"] == int(datetime(2019, 9, 14, 7, tzinfo=timezone.utc).timestamp())


def test_current_official_trial_can_cover_two_models():
    result = trial_from_lines(["Imperator subscribers can now test-fly the Anvil Paladin and MISC Fortune for seven days."], POST, ISSUED)
    assert result["ships"] == ["Anvil Paladin", "MISC Fortune"]
    assert "expires_at" not in result


def test_candidate_sources_and_ages():
    assert patch_candidate(note()) and not patch_candidate(note("PTU"))
    assert not patch_candidate(note(title="LIVE Hotfix Central"))
    assert article_candidate(article("This Week in Star Citizen - December 1"))
    assert not article_candidate(article("CitizenCon Free Fly"))
    assert not article_candidate(article("Star Citizen Alpha 5.0", url="https://example.com/comm-link/note"))
    assert publication_time(article("x", ago="just now"), None, ISSUED) == ISSUED-60
    assert publication_time(article("x", ago="3 days ago"), None, ISSUED) == ISSUED-4*86400


async def test_patch_only_reads_confirmed_official_live():
    svc = SimpleNamespace(patch_note_text=AsyncMock(return_value="New Ship: MISC Fortune"))
    assert await trial_from_patch(svc, note("EPTU")) is None
    svc.patch_note_text.assert_not_awaited()
    assert (await trial_from_patch(svc, note()))["ships"] == ["MISC Fortune"]


async def test_official_html_real_heading_with_nested_list():
    body = """<div><h3>Date:</h3><p>March 31st 2018</p></div>
    <div id="post"><div class="content">
    <p>Announcing the release of Alpha Patch 3.1.0 to all backers.</p>
    <h3>New Ships and Vehicles<br><ul><li>Tumbril Cyclone</li><li>Nox Kue</li></ul></h3>
    <h3>New Ship Weapons</h3></div></div>"""
    src = article("Star Citizen Alpha 3.1.0", url=POST.replace("17233-September-2949-Subscriber-Promotions", "16487-Star-Citizen-Alpha-310"))
    svc = SimpleNamespace(client=AsyncMock())
    svc.client.get.return_value = httpx.Response(200, request=httpx.Request("GET", src.url), text=body)
    data = await trial_from_article(svc, src)
    assert data["ships"] == ["Tumbril Cyclone", "Nox Kue"]
    assert data["published_at"] == int(datetime(2018, 3, 31, tzinfo=timezone.utc).timestamp())
