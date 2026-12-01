import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from nonebot.adapters.qq import Adapter
from nonebot.adapters.qq.models.payload import HeartbeatAck

from src import qq_gateway


async def test_gateway_discovery_recovers_and_respects_quota(monkeypatch):
    def gateway(remaining):
        return SimpleNamespace(session_start_limit=SimpleNamespace(remaining=remaining))

    ready = gateway(1)
    discover = AsyncMock(side_effect=[OSError("offline"), gateway(0), ready])
    sleep = AsyncMock()
    monkeypatch.setattr(Adapter, "_call_api", discover)
    monkeypatch.setattr(qq_gateway.asyncio, "sleep", sleep)
    adapter = object.__new__(qq_gateway.RecoveringQQAdapter)
    assert await adapter._call_api(None, "shard_url_get") is ready
    assert [call.args for call in sleep.await_args_list] == [(5,), (10,)]
    discover.side_effect = asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError):
        await adapter._call_api(None, "shard_url_get")


@pytest.mark.parametrize("phase", ["_hello", "_authenticate"])
async def test_gateway_handshake_cannot_wait_forever(monkeypatch, phase):
    async def hang(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr(Adapter, phase, hang)
    monkeypatch.setattr(qq_gateway, "HANDSHAKE_TIMEOUT", 0.01)
    adapter = object.__new__(qq_gateway.RecoveringQQAdapter)
    with pytest.raises(asyncio.TimeoutError):
        await getattr(adapter, phase)(*((None, None) if phase == "_hello" else (None, None, (0, 1))))


async def test_ack_required_even_when_other_events_arrive(monkeypatch):
    adapter = object.__new__(qq_gateway.RecoveringQQAdapter)
    monkeypatch.setattr(Adapter, "_hello", AsyncMock(return_value=41000))
    monkeypatch.setattr(Adapter, "_authenticate", AsyncMock(return_value=True))
    await adapter._hello(None, None)
    await adapter._authenticate(None, None, (0, 1))
    window = qq_gateway._heartbeats.get()
    assert window.seconds == 102.5
    now = asyncio.get_running_loop().time()
    window.deadline = now + 1
    ack = HeartbeatAck()
    monkeypatch.setattr(Adapter, "receive_payload", AsyncMock(side_effect=["activity", ack]))
    assert await adapter.receive_payload(None, None) == "activity"
    assert window.deadline == now + 1
    assert await adapter.receive_payload(None, None) is ack
    assert window.deadline >= now + window.seconds
    window.deadline = now - 1
    with pytest.raises(asyncio.TimeoutError, match="心跳"):
        await adapter.receive_payload(None, None)
