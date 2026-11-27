from fnmatch import fnmatchcase
from types import SimpleNamespace

import httpx
import pytest

from scdata import http
from scdata.config import Settings


@pytest.fixture
def windows_proxy(monkeypatch):
    via = []

    def direct(request):
        via.append("direct")
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"location": "https://example.com/asset"})
        return httpx.Response(200)

    def proxy(request):
        via.append("proxy")
        return httpx.Response(200)

    monkeypatch.setattr(http, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(http, "getproxies_environment", lambda: {})
    monkeypatch.setattr(httpx._client, "get_environment_proxies", lambda: {"https://": "http://127.0.0.1:3128"})
    monkeypatch.setattr(httpx.AsyncClient, "_init_transport", lambda *a, **kw: httpx.MockTransport(direct))
    monkeypatch.setattr(httpx.AsyncClient, "_init_proxy_transport", lambda *a, **kw: httpx.MockTransport(proxy))
    return via


@pytest.mark.parametrize(("rule", "expected"), [
    ("", ["proxy", "proxy", "proxy"]),
    ("robertsspaceindustries.com", ["direct", "proxy", "proxy"]),
    ("*.robertsspaceindustries.com", ["proxy", "direct", "direct"]),
    ("cdn.robertsspaceindustries.com", ["proxy", "direct", "proxy"]),
])
async def test_windows_respects_each_rsi_exception(monkeypatch, windows_proxy, rule, expected):
    monkeypatch.setattr(http, "proxy_bypass", lambda host: fnmatchcase(host, rule))
    async with http.create_client(Settings()) as client:
        for host in [http.RSI_HOST, "cdn." + http.RSI_HOST, "media.cdn." + http.RSI_HOST]:
            await client.get("https://" + host)
    assert windows_proxy == expected


async def test_exceptions_only_apply_to_rsi_requests_and_redirects(monkeypatch, windows_proxy):
    monkeypatch.setattr(http, "proxy_bypass", lambda host: True)
    async with http.create_client(Settings()) as client:
        await client.get(f"https://{http.RSI_HOST}/redirect")
        await client.get("https://fake" + http.RSI_HOST)
        await client.get(f"https://{http.RSI_HOST}.example.com")
    assert windows_proxy == ["direct", "proxy", "proxy", "proxy"]


@pytest.mark.parametrize(("platform", "app_proxy", "env"), [
    ("linux", None, {}),
    ("win32", "http://127.0.0.1:8000", {}),
    ("win32", None, {"https": "http://127.0.0.1:3128"}),
])
async def test_keep_existing_proxy_precedence(monkeypatch, windows_proxy, platform, app_proxy, env):
    monkeypatch.setattr(http, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(http, "getproxies_environment", lambda: env)
    monkeypatch.setattr(http, "proxy_bypass", lambda host: pytest.fail("unexpected Windows lookup"))
    async with http.create_client(Settings(http_proxy=app_proxy)) as client:
        await client.get(f"https://{http.RSI_HOST}")
    assert windows_proxy == ["proxy"]
