import asyncio
import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest
from nonebot.adapters.qq import Bot


STANDBY_TEXT = "检测到守岸人号舰载AI上线，守岸人号舰载AI（Beta版）进入待机。但群成员仍可使用此Bot进行查询"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    from src.plugins.sc_social import failover as f

    for key in ("CONFIG", "PRESENCE", "STATE"):
        monkeypatch.setattr(f, key, tmp_path / key)
    f.CONFIG.write_text(json.dumps({"beta_app_id": "42", "group_openid": "target", "primary_name": "primary"}))
    bot = Mock(spec=Bot)
    bot.self_id = "42"
    bot.send_to_group = AsyncMock()
    monkeypatch.setattr(f, "get_bots", lambda: {"42": bot})
    clock = SimpleNamespace(now=1000)
    monkeypatch.setattr(f, "time", SimpleNamespace(time=lambda: clock.now))

    def observe(now, status, name="primary", stamp=None):
        clock.now = now
        f.PRESENCE.write_text(json.dumps({"primary_name": name, "status": status,
                                         "observed_at": now if stamp is None else stamp}))

    return f, bot, clock, observe


async def test_only_bound_bot_and_group_and_two_distinct_recent_samples(rig):
    f, bot, clock, observe = rig
    await f.check_primary()
    observe(1000, "offline")
    await f.check_primary()
    clock.now = 1020  # Rereading the same sample cannot confirm an outage.
    assert not f.handling_members(bot, "target")
    observe(1020, "offline")
    assert not f.handling_members(bot, "other")
    assert f.handling_members(bot, "target")
    await f.check_primary()
    await f.check_primary()
    bot.send_to_group.assert_awaited_once_with(group_openid="target", message=f.ANNOUNCEMENT)
    bot.self_id = "43"
    assert not f.handling_members(bot, "target")


async def test_unknown_or_stale_suspends_and_recovery_rearms(rig):
    f, bot, clock, observe = rig
    observe(1000, "offline")
    await f.check_primary()
    observe(1010, "offline")
    assert not f.handling_members(bot, "target")
    observe(1015, "offline")
    await f.check_primary()
    clock.now = 1080
    assert not f.handling_members(bot, "target")
    await f.check_primary()
    observe(1081, "offline")
    assert not f.handling_members(bot, "target")
    observe(1100, "offline")
    await f.check_primary()
    assert f.handling_members(bot, "target")
    observe(1101, "unknown")
    assert not f.handling_members(bot, "target")
    await f.check_primary()
    assert bot.send_to_group.await_count == 1
    observe(1102, "online")
    # A member event can see the recovery before the scheduler: it must stop
    # welcoming immediately while leaving the one public announcement pending.
    assert not f.handling_members(bot, "target")
    assert bot.send_to_group.await_count == 1
    await f.check_primary()
    await f.check_primary()
    observe(1103, "offline")
    await f.check_primary()
    observe(1123, "offline")
    await f.check_primary()
    assert bot.send_to_group.await_args_list == [
        call(group_openid="target", message=f.ANNOUNCEMENT),
        call(group_openid="target", message=STANDBY_TEXT),
        call(group_openid="target", message=f.ANNOUNCEMENT),
    ]


async def test_startup_online_and_unconfirmed_outage_stay_silent(rig):
    f, bot, _, observe = rig
    for stamp, status in [(1000, "online"), (1010, "offline"), (1014, "online"),
                          (1030, "unknown"), (1050, "online")]:
        observe(stamp, status)
        await f.check_primary()
        assert not f.handling_members(bot, "target")
    bot.send_to_group.assert_not_awaited()


async def test_restart_from_previous_version_announces_only_fresh_recovery(rig):
    f, bot, _, observe = rig
    key = json.dumps(["42", "target", "primary"])
    db = sqlite3.connect(f.STATE)
    try:
        db.execute("""CREATE TABLE outages (
            binding TEXT PRIMARY KEY, last_sample REAL NOT NULL, first_offline REAL,
            claimed REAL, retry_after REAL NOT NULL)""")
        db.execute("INSERT INTO outages VALUES(?,?,?,?,?)", (key, 1020, 1000, 1020, 0))
        db.commit()
    finally:
        db.close()

    observe(1100, "online", stamp=1021)  # Old dashboard copy after a restart.
    await f.check_primary()
    bot.send_to_group.assert_not_awaited()
    observe(1101, "online")
    assert not f.handling_members(bot, "target")
    await asyncio.gather(f.check_primary(), f.check_primary())
    observe(1125, "online")
    await f.check_primary()
    bot.send_to_group.assert_awaited_once_with(group_openid="target", message=STANDBY_TEXT)


async def test_unconfirmed_delivery_and_restart_do_not_repeat(rig):
    f, bot, _, observe = rig
    observe(1000, "offline")
    await f.check_primary()
    observe(1015, "offline")
    bot.send_to_group.side_effect = TimeoutError()
    await f.check_primary()
    # Each call reopens the durable state, as a restarted service would.
    observe(1030, "offline")
    await f.check_primary()
    assert bot.send_to_group.await_count == 1
    assert f.handling_members(bot, "target")


async def test_invalid_report_never_starts_takeover(rig):
    f, bot, _, observe = rig
    observe(1000, "offline", name="other")
    await f.check_primary()
    observe(1020, "offline", stamp=1030)
    await f.check_primary()
    observe(1030, "offline", stamp=True)
    await f.check_primary()
    assert not f.handling_members(bot, "target")
    f.PRESENCE.write_text("{")
    await f.check_primary()
    bot.send_to_group.assert_not_awaited()


async def test_concurrent_polls_reserve_before_sending(rig):
    f, bot, _, observe = rig
    observe(1000, "offline")
    await f.check_primary()
    observe(1020, "offline")
    sending, release = asyncio.Event(), asyncio.Event()

    async def delayed(**kwargs):
        sending.set()
        await release.wait()

    bot.send_to_group.side_effect = delayed
    task = asyncio.create_task(f.check_primary())
    await asyncio.wait_for(sending.wait(), 2)
    try:
        await f.check_primary()
        assert bot.send_to_group.await_count == 1
    finally:
        release.set()
        await task


async def test_explicit_denial_can_retry_with_fresh_observations(rig):
    from nonebot.adapters.qq.exception import ActionFailed
    from nonebot.drivers import Response

    f, bot, _, observe = rig
    observe(1000, "offline")
    await f.check_primary()
    observe(1015, "offline")
    bot.send_to_group.side_effect = ActionFailed(Response(403, content=b'{"code":40034105}'))
    await f.check_primary()
    bot.send_to_group.side_effect = None
    for timestamp in range(1045, 1315, 30):
        observe(timestamp, "offline")
        await f.check_primary()
        assert bot.send_to_group.await_count == 1
    observe(1315, "offline")
    await f.check_primary()
    assert bot.send_to_group.await_count == 2
