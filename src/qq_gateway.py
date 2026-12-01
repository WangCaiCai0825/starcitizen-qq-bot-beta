"""Keep the official QQ connection recoverable across temporary network outages."""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass

from nonebot import logger
from nonebot.adapters.qq import Adapter
from nonebot.adapters.qq.models.payload import HeartbeatAck


HANDSHAKE_TIMEOUT = 30.0


@dataclass
class _HeartbeatWindow:
    seconds: float
    deadline: float | None = None


# The SDK runs each shard's connection loop in its own task.
_heartbeats: ContextVar[_HeartbeatWindow | None] = ContextVar("qq_heartbeats", default=None)


class RecoveringQQAdapter(Adapter):
    async def _call_api(self, bot, api, **data):
        if api != "shard_url_get":
            return await super()._call_api(bot, api, **data)

        # The SDK abandons this bot's startup task on a single discovery failure.
        delay = 5
        while True:
            try:
                gateway = await asyncio.wait_for(super()._call_api(bot, api, **data), HANDSHAKE_TIMEOUT)
                if gateway.session_start_limit.remaining > 0:
                    return gateway
                reason = "连接配额尚未恢复"
            except Exception as exc:
                reason = type(exc).__name__
            logger.warning("QQ 网关暂不可用（{}），{} 秒后重新获取", reason, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)

    async def _hello(self, bot, ws):
        _heartbeats.set(None)
        interval = await asyncio.wait_for(super()._hello(bot, ws), HANDSHAKE_TIMEOUT)
        if interval and interval > 0:
            _heartbeats.set(_HeartbeatWindow(max(5.0, interval / 1000 * 2.5)))
            return interval
        return None

    async def _authenticate(self, bot, ws, shard):
        result = await asyncio.wait_for(super()._authenticate(bot, ws, shard), HANDSHAKE_TIMEOUT)
        window = _heartbeats.get()
        if result and window is not None:
            window.deadline = asyncio.get_running_loop().time() + window.seconds
        return result

    async def receive_payload(self, bot, ws):
        window = _heartbeats.get()
        if window is None or window.deadline is None:
            return await super().receive_payload(bot, ws)

        # Event traffic alone does not confirm that QQ receives our heartbeats.
        loop = asyncio.get_running_loop()
        remaining = window.deadline - loop.time()
        if remaining <= 0:
            raise asyncio.TimeoutError("QQ 网关心跳确认超时")
        try:
            payload = await asyncio.wait_for(super().receive_payload(bot, ws), remaining)
        except asyncio.TimeoutError as exc:
            raise asyncio.TimeoutError("QQ 网关心跳确认超时") from exc
        if isinstance(payload, HeartbeatAck):
            window.deadline = loop.time() + window.seconds
        return payload
