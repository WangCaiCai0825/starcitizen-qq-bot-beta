"""RSI 官方服务器状态页（status.robertsspaceindustries.com，cState 生成的 JSON）。"""

from dataclasses import dataclass, field

import httpx

from ..errors import DataSourceError
from ..http import get_json

SOURCE = "RSI 状态页"
URL = "https://status.robertsspaceindustries.com/index.json"


@dataclass(frozen=True)
class SystemStatus:
    name: str
    status: str
    issues: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ServerStatus:
    summary: str
    systems: list[SystemStatus]


def parse_status(data: dict) -> ServerStatus:
    systems = [
        SystemStatus(
            name=s.get("name", "?"),
            status=s.get("status", "unknown"),
            issues=[i.get("title", "") for i in s.get("unresolvedIssues") or [] if isinstance(i, dict)],
        )
        for s in data.get("systems") or []
    ]
    return ServerStatus(summary=data.get("summaryStatus", "unknown"), systems=systems)


async def fetch_status(client: httpx.AsyncClient) -> ServerStatus:
    data = await get_json(client, SOURCE, URL)
    if not isinstance(data, dict):
        raise DataSourceError(SOURCE, "返回数据格式异常")
    return parse_status(data)
