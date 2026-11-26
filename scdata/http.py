from typing import Any

import httpx

from .config import Settings
from .errors import DataSourceError


def create_client(settings: Settings) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"User-Agent": settings.user_agent},
        timeout=httpx.Timeout(20.0, connect=10.0),
        follow_redirects=True,
        proxy=settings.http_proxy or None,
    )


async def get_json(
    client: httpx.AsyncClient,
    source: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    try:
        resp = await client.get(url, params=params, headers=headers)
    except httpx.TimeoutException as e:
        raise DataSourceError(source, "请求超时") from e
    except httpx.HTTPError as e:
        raise DataSourceError(source, "网络错误") from e
    if resp.status_code == 404:
        return None
    if resp.status_code >= 400:
        raise DataSourceError(source, f"HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as e:
        raise DataSourceError(source, "返回数据格式异常") from e


async def get_text(client: httpx.AsyncClient, source: str, url: str) -> str | None:
    try:
        resp = await client.get(url)
    except httpx.TimeoutException as e:
        raise DataSourceError(source, "请求超时") from e
    except httpx.HTTPError as e:
        raise DataSourceError(source, "网络错误") from e
    if resp.status_code == 404:
        return None
    if resp.status_code >= 400:
        raise DataSourceError(source, f"HTTP {resp.status_code}")
    return resp.text
