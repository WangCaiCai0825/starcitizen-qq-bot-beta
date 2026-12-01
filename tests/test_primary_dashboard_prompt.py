import json
from unittest.mock import AsyncMock

import pytest

from scripts import primary_dashboard_prompt as prompt


def write_request(directory, first=1000, seen=1020):
    (directory / "login-required.json").write_text(
        json.dumps({"required_since": first, "observed_at": seen}), encoding="utf-8"
    )


async def test_healthy_does_not_launch_or_create_files(tmp_path, monkeypatch):
    open_login = AsyncMock()
    monkeypatch.setattr(prompt, "_open_login", open_login)
    assert await prompt.check_once(tmp_path) == "idle"
    assert list(tmp_path.iterdir()) == []
    open_login.assert_not_awaited()


@pytest.mark.parametrize(("first", "seen"), [(1000, 1001), (1000, 2000), (1000, True), (1500, 1100)])
def test_dismisses_stale_future_and_invalid_requests(tmp_path, first, seen):
    write_request(tmp_path, first=first, seen=seen)
    assert prompt.pending_event(tmp_path, 1200) is None


async def test_check_only_does_not_change_pending_request(tmp_path, monkeypatch):
    write_request(tmp_path)
    open_login = AsyncMock()
    monkeypatch.setattr(prompt, "_open_login", open_login)
    monkeypatch.setattr(prompt.time, "time", lambda: 1030)
    assert await prompt.check_once(tmp_path, check_only=True) == "pending"
    assert {p.name for p in tmp_path.iterdir()} == {"login-required.json"}
    open_login.assert_not_awaited()


async def test_cooldown_starts_after_close_and_new_event_resets(tmp_path, monkeypatch):
    write_request(tmp_path)
    now = 1030
    monkeypatch.setattr(prompt.time, "time", lambda: now)

    async def dismiss():
        nonlocal now
        now += 900
        return False

    monkeypatch.setattr(prompt, "_open_login", dismiss)
    assert await prompt.check_once(tmp_path) == "dismissed"
    same = 1000
    now += prompt.REMIND_AFTER - 1
    write_request(tmp_path, first=same, seen=now)
    assert prompt.pending_event(tmp_path, now) is None
    assert prompt.pending_event(tmp_path, now + 1) == same
    write_request(tmp_path, first=now, seen=now)
    assert prompt.pending_event(tmp_path, now) == now


async def test_browser_busy_then_eligible(tmp_path, monkeypatch):
    write_request(tmp_path)
    monkeypatch.setattr(prompt.time, "time", lambda: 1030)
    monkeypatch.setattr(prompt.asyncio, "sleep", AsyncMock())
    open_login = AsyncMock(side_effect=[None, True])
    monkeypatch.setattr(prompt, "_open_login", open_login)
    assert await prompt.check_once(tmp_path) == "verified"
    assert open_login.await_count == 2


async def test_removal_while_waiting_cancels_prompt(tmp_path, monkeypatch):
    write_request(tmp_path)
    monkeypatch.setattr(prompt.time, "time", lambda: 1030)
    open_login = AsyncMock(return_value=None)
    monkeypatch.setattr(prompt, "_open_login", open_login)

    async def remove(_):
        (tmp_path / "login-required.json").unlink()

    monkeypatch.setattr(prompt.asyncio, "sleep", remove)
    assert await prompt.check_once(tmp_path) == "idle"
    open_login.assert_awaited_once()
    assert not (tmp_path / "login-prompted.json").exists()
