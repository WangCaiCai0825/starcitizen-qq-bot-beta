"""UEX API 2.0（https://uexcorp.space/api/documentation/）：玩家众包的商品价格与贸易路线。

限速 120 次/分钟。目前公开数据不带 token 也能查，配置了 token 会以 Bearer 方式附带。
"""

from typing import Any

import httpx

from ..errors import DataSourceError
from ..http import get_json

SOURCE = "UEX"
BASE = "https://api.uexcorp.uk/2.0"


async def _get(client: httpx.AsyncClient, resource: str, token: str | None, **params: Any) -> list[dict]:
    headers = {"Authorization": f"Bearer {token}"} if token else None
    data = await get_json(client, SOURCE, f"{BASE}/{resource}", params=params or None, headers=headers)
    if not isinstance(data, dict):
        raise DataSourceError(SOURCE, "返回数据格式异常")
    if data.get("status") != "ok":
        raise DataSourceError(SOURCE, str(data.get("status") or "请求被拒绝"))
    return data.get("data") or []


async def list_commodities(client: httpx.AsyncClient, token: str | None) -> list[dict]:
    return await _get(client, "commodities", token)


async def commodity_prices(client: httpx.AsyncClient, token: str | None, commodity_id: int) -> list[dict]:
    return await _get(client, "commodities_prices", token, id_commodity=commodity_id)


async def commodity_routes(client: httpx.AsyncClient, token: str | None, commodity_id: int) -> list[dict]:
    return await _get(client, "commodities_routes", token, id_commodity=commodity_id)
