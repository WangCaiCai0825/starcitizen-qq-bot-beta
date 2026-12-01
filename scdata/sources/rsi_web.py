"""解析 RSI 官网的公民档案页和舰队页。

官网没有公开 API，这里解析 HTML，页面改版时需要跟着调整选择器。
"""

import asyncio
import re
from dataclasses import dataclass, field
from datetime import datetime

import httpx
from bs4 import BeautifulSoup, Tag

from ..errors import DataSourceError

SOURCE = "RSI 官网"
BASE = "https://robertsspaceindustries.com"

HANDLE_RE = re.compile(r"^[A-Za-z0-9_-]{1,60}$")
SID_RE = re.compile(r"^[A-Za-z0-9_]{1,20}$")
_ART_HOSTS = {
    "robertsspaceindustries.com", "www.robertsspaceindustries.com",
    "static.robertsspaceindustries.com", "theverse.robertsspaceindustries.com",
}
_BACKGROUND_IMAGE = re.compile(
    r"""(?:^|;)\s*background-image\s*:\s*url\(\s*(?:"([^"]+)"|'([^']+)'|([^'")\s]+))"""
    r"\s*\)\s*(?:!important\s*)?(?=;|$)", re.I,
)


class CitizenAccessDenied(DataSourceError):
    """RSI 拒绝了本次公开公民档案请求。"""


def citizen_url(handle: str) -> str:
    return f"{BASE}/citizens/{handle}"


def org_url(sid: str) -> str:
    return f"{BASE}/en/orgs/{sid.upper()}"


def org_logo_original(logo: str | None) -> str | None:
    """RSI 的 /logo/ 缩略图和 /source/ 原图共用素材编号和文件名。"""
    media = re.fullmatch(
        r"(https://(?:www\.)?robertsspaceindustries\.com(?::443)?/media/[\w-]+/)logo/"
        r"([^/?#]+(?:\?[^#]*)?)", logo or "", flags=re.ASCII,
    )
    return f"{media[1]}source/{media[2]}" if media else None


@dataclass(frozen=True)
class MainOrg:
    name: str
    sid: str
    rank: str | None
    logo: str | None = None
    # 官网的 0～5 颗星，表示在舰队里的等级
    stars: int = 0


@dataclass(frozen=True)
class Citizen:
    handle: str
    moniker: str | None
    record: str | None
    badge: str | None
    enlisted: str | None
    location: str | None
    fluency: str | None
    main_org: MainOrg | None
    # True 表示玩家把主舰队设成了隐藏
    org_hidden: bool
    url: str
    avatar: str | None = None
    badge_icon: str | None = None
    bio: str | None = None
    website: str | None = None


@dataclass(frozen=True)
class Organization:
    sid: str
    name: str
    members: int | None
    model: str | None
    commitment: str | None
    primary_focus: str | None
    secondary_focus: str | None
    exclusive: bool
    url: str
    logo: str | None = None
    banner: str | None = None
    roleplay: bool = False
    # 舰队页的「介绍 / 历史 / 宣言 / 章程」，每段是一个段落列表
    sections: dict[str, list[str]] = field(default_factory=dict)
    # 官网暂时不可用时，标注这份旧资料上次成功读取的 UTC 时间。
    cached_at: datetime | None = None
    background: str | None = None


def _text(node: Tag | None) -> str | None:
    if node is None:
        return None
    text = " ".join(node.get_text(" ", strip=True).split()).replace(" ,", ",")
    return text or None


def _src(node: Tag | None) -> str | None:
    """图片地址补全成绝对地址。"""
    src = node.get("src") if node is not None else None
    if not src or not isinstance(src, str):
        return None
    return src if src.startswith("http") else BASE + src


def _org_background(node: Tag | None, page_url: str) -> str | None:
    style = node.get("style") if node else None
    match = _BACKGROUND_IMAGE.search(style) if isinstance(style, str) else None
    if not match:
        return None
    src = next(value for value in match.groups() if value is not None)
    try:
        url = httpx.URL(page_url).join(src)
    except httpx.InvalidURL:
        return None
    if (url.scheme == "https" and url.host in _ART_HOSTS and url.port in (None, 443)
            and not url.userinfo and url.path.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif"))):
        return str(url)
    return None


def _paragraphs(node: Tag | None) -> list[str]:
    if node is None:
        return []
    return [" ".join(line.split()) for line in node.get_text("\n").splitlines() if line.strip()]


def _labelled(scope: Tag) -> dict[str, str]:
    """收集 <p class="entry"><span class="label">X</span><strong class="value">Y</strong></p> 形式的字段。"""
    fields: dict[str, str] = {}
    for entry in scope.select(".entry"):
        label, value = entry.select_one(".label"), entry.select_one(".value")
        label_text, value_text = _text(label), _text(value)
        if label_text and value_text:
            fields.setdefault(label_text, value_text)
    return fields


def parse_citizen(html: str, handle: str) -> Citizen | None:
    soup = BeautifulSoup(html, "html.parser")
    profile = soup.select_one(".profile .info")
    if profile is None:
        return None
    actual_handle = _labelled(profile).get("Handle name")
    if not actual_handle or actual_handle.casefold() != handle.casefold():
        return None
    fields = _labelled(soup)
    first_value = profile.select_one(".entry strong.value")
    badge = profile.select_one(".entry span.value")

    main_org = None
    org_block = soup.select_one(".main-org")
    org_hidden = org_block is not None and "visibility-V" not in (org_block.get("class") or [])
    if org_block is not None and not org_hidden:
        link = org_block.select_one(".info a.value")
        sid = fields.get("Spectrum Identification (SID)")
        if link is not None and sid:
            main_org = MainOrg(
                name=_text(link) or sid,
                sid=sid,
                rank=fields.get("Organization rank"),
                logo=_src(org_block.select_one(".thumb img")),
                stars=len(org_block.select(".ranking span.active")),
            )

    return Citizen(
        handle=actual_handle,
        moniker=_text(first_value),
        record=fields.get("UEE Citizen Record"),
        badge=_text(badge),
        enlisted=fields.get("Enlisted"),
        location=fields.get("Location"),
        fluency=fields.get("Fluency"),
        main_org=main_org,
        org_hidden=org_hidden,
        url=citizen_url(actual_handle),
        avatar=_src(soup.select_one(".profile .thumb img")),
        badge_icon=_src(profile.select_one(".entry img")),
        bio=" ".join(_paragraphs(soup.select_one(".bio .value"))) or None,
        website=fields.get("Website"),
    )


def parse_org(html: str, sid: str) -> Organization | None:
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.select_one("#organization h1") or soup.select_one("h1:has(span.symbol)")
    if heading is None:
        return None
    symbol = heading.select_one("span.symbol")
    real_sid = _text(symbol)
    if symbol is None or not real_sid or real_sid.casefold() != sid.casefold():
        return None
    symbol.extract()
    name = (_text(heading) or real_sid).rstrip(" /").strip()

    members = None
    count = _text(soup.select_one(".logo .count"))
    if count and (m := re.search(r"\d[\d,]*", count)):
        members = int(m.group().replace(",", ""))

    def focus(cls: str) -> str | None:
        img = soup.select_one(f"ul.focus li.{cls} img")
        return img.get("alt") if img is not None else None

    return Organization(
        sid=real_sid,
        name=name,
        members=members,
        model=_text(soup.select_one("ul.tags li.model")),
        commitment=_text(soup.select_one("ul.tags li.commitment")),
        primary_focus=focus("primary"),
        secondary_focus=focus("secondary"),
        exclusive=soup.select_one("ul.tags li.exclusive") is not None,
        url=org_url(real_sid),
        logo=_src(soup.select_one(".heading .logo img") or soup.select_one(".logo img")),
        banner=_src(soup.select_one(".heading .banner img")),
        background=_org_background(soup.select_one("#post-background"), org_url(real_sid)),
        roleplay=soup.select_one("ul.tags li.roleplay") is not None,
        sections={
            key: text
            for key, node in (
                ("description", soup.select_one(".join-us .body")),
                ("history", soup.select_one("#tab-history .markitup-text")),
                ("manifesto", soup.select_one("#tab-manifesto .markitup-text")),
                ("charter", soup.select_one("#tab-charter .markitup-text")),
            )
            if (text := _paragraphs(node))
        },
    )


async def _get_profile_page(
    client: httpx.AsyncClient, address: str, *, retry_disconnect: bool = False
) -> httpx.Response:
    try:
        try:
            return await client.get(address)
        except (httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError):
            if not retry_disconnect:
                raise
            # 官网偶尔在返回页面前断开连接；第二次请求最多再占用三秒。
            return await asyncio.wait_for(client.get(address), timeout=3.0)
    except (httpx.TimeoutException, asyncio.TimeoutError) as e:
        raise DataSourceError(SOURCE, "请求超时") from e
    except httpx.HTTPError as e:
        raise DataSourceError(SOURCE, "网络错误") from e


def _is_official_url(url: httpx.URL) -> bool:
    return (
        url.scheme == "https"
        and url.host in {"robertsspaceindustries.com", "www.robertsspaceindustries.com"}
        and url.port in (None, 443)
    )


async def fetch_citizen(client: httpx.AsyncClient, handle: str) -> Citizen | None:
    if not HANDLE_RE.fullmatch(handle):
        return None
    response = await _get_profile_page(client, citizen_url(handle))
    url = response.url
    if not _is_official_url(url):
        raise DataSourceError(SOURCE, "公民档案请求跳转到了其他站点")
    if response.status_code in (401, 403):
        raise CitizenAccessDenied(SOURCE, f"官网拒绝读取公开档案，HTTP {response.status_code}")
    if response.status_code >= 400 and response.status_code != 404:
        raise DataSourceError(SOURCE, f"HTTP {response.status_code}")
    # 官网可能重定向到语言前缀；只有查询对象的档案地址返回 404，才可报查无公开档案。
    if not re.fullmatch(rf"/(?:[a-z]{{2}}(?:-[a-z]{{2}})?/)?citizens/{re.escape(handle)}/?", url.path, re.I):
        raise DataSourceError(SOURCE, "官网未返回所查公民的档案页")
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise DataSourceError(SOURCE, f"HTTP {response.status_code}")
    citizen = parse_citizen(response.text, handle)
    if citizen is None:
        raise DataSourceError(SOURCE, "官网页面未能确认该公民的 Handle")
    return citizen


async def fetch_org(client: httpx.AsyncClient, sid: str) -> Organization | None:
    if not SID_RE.fullmatch(sid):
        raise ValueError("舰队 SID 格式无效")
    response = await _get_profile_page(client, org_url(sid), retry_disconnect=True)
    url = response.url
    if not _is_official_url(url):
        raise DataSourceError(SOURCE, "舰队档案请求跳转到了其他站点")
    if not re.fullmatch(rf"/(?:[a-z]{{2}}(?:-[a-z]{{2}})?/)?orgs/{re.escape(sid)}/?", url.path, re.I):
        raise DataSourceError(SOURCE, "官网未返回所查舰队的档案页")
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise DataSourceError(SOURCE, f"HTTP {response.status_code}")
    org = parse_org(response.text, sid)
    if org is None:
        raise DataSourceError(SOURCE, "官网页面未能确认该舰队的 SID")
    return org
