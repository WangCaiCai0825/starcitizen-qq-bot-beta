import sys
from typing import Any
from urllib.request import getproxies_environment, proxy_bypass

import httpx

from .config import Settings
from .errors import DataSourceError

RSI_HOST = "robertsspaceindustries.com"


class _WindowsRSIClient(httpx.AsyncClient):
    def _transport_for_url(self, url: httpx.URL) -> httpx.AsyncBaseTransport:
        # HTTPX 读取 Windows 注册表中的代理服务器，却没有导入 ProxyOverride。
        # 每个请求和重定向都按其目标域名匹配，保留系统对主域、子域的独立设置。
        host = url.host
        if (host == RSI_HOST or host.endswith("." + RSI_HOST)) and proxy_bypass(host):
            return self._transport
        return super()._transport_for_url(url)


def create_client(settings: Settings) -> httpx.AsyncClient:
    client = httpx.AsyncClient
    if sys.platform == "win32" and not settings.http_proxy and not getproxies_environment():
        client = _WindowsRSIClient
    return client(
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
