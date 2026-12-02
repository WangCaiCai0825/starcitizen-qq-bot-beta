"""Read the tier-specific grants from the official monthly Subscriber Promotions."""

import asyncio
import json
import re
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

from .errors import DataSourceError
from .news_briefs import _article_browser_options
from .sources.rsi_store import CommLink, commlinks
from .subscriber_testflights import publication_time, trial_from_lines

MONTHS = "January February March April May June July August September October November December".split()
_MONTH = "|".join(MONTHS)
_TITLE = re.compile(rf"^({_MONTH})\s+(20\d{{2}})\s+Subscriber\s+Promotions?$", re.I)
_VEHICLE_TIER = re.compile(r"^(Centurion|Imperator)(?:-level)?\s+Subscribers?\s*:\s*(.+)$", re.I)
_GIFT_TIER = re.compile(
    r"\b(Centurion|Imperator)(?:[- ]level)?\s+Subscribers?\s+(?:get|receive)\s+(?:this|these)\b", re.I)
_STORE_ONLY = re.compile(r"available\s+(?:for|to)\s+all\s+subscribers?\s+to\s+(?:pledge for|purchase|buy)", re.I)
_DEADLINE = re.compile(
    rf"subscribe\s+before\s+({_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(20\d{{2}})\s*"
    r"[\(,]?\s*(\d{1,2}):(\d{2})\s*(UTC|GMT)\b", re.I)
_TIERS = ("centurion", "imperator")


def _official_url(url):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname == "robertsspaceindustries.com" and "/comm-link/" in parts.path


def _title_month(title):
    match = _TITLE.fullmatch(title.strip())
    if match:
        return f"{match[2]}-{MONTHS.index(match[1].title())+1:02d}"
    return None


def promotion_month(article: CommLink):
    return _title_month(article.title) if _official_url(article.url) else None


async def discover_month(client, month: str):
    """Only match the requested calendar month, even when last month's result is first."""
    date = datetime.strptime(month, "%Y-%m")
    query = f"{MONTHS[date.month-1]} {date.year} Subscriber Promotions"
    return next((a for a in await commlinks(client, text=query) if promotion_month(a) == month), None)


def _text(tag):
    return " ".join(tag.stripped_strings).strip() if tag else ""


def _dedup(items):
    return list(dict.fromkeys(items))


def _vehicles(header, body):
    # Some headlines name just the extra Imperator ship; the paragraphs name both.
    names = []
    for paragraph in body.select("p, li"):
        name, sep, _ = _text(paragraph).partition(":")
        if sep and 1 < len(name) < 95 and not re.search(r"[!?;]", name):
            names.append(name.strip())
    if names:
        return _dedup(names)
    display_name = re.sub(r"\s*\(with\s+[^)]*insurance\)\s*$", "", header, flags=re.I).strip()
    return [display_name] if display_name else []


def _claim_deadline(text):
    match = _DEADLINE.search(" ".join(text.split()))
    if not match:
        return ""
    try:
        utc = datetime(int(match[3]), MONTHS.index(match[1].title()) + 1, int(match[2]),
                       int(match[4]), int(match[5]), tzinfo=timezone.utc)
    except ValueError:
        return ""
    local = utc.astimezone(timezone(timedelta(hours=8)))
    return f"{local:%Y-%m-%d %H:%M}（北京时间，官网原文为 {utc:%Y-%m-%d %H:%M} {match[6].upper()}）"


def _check_month(soup, article):
    month = promotion_month(article)
    meta = soup.select_one('meta[property="og:title"]')
    if not month or (meta and _title_month(meta.get("content", "")) != month):
        raise DataSourceError("RSI 订阅月报", "正文标题和目标月份不一致")
    return month


def _entries(soup):
    for element in soup.select("g-faq"):
        for entry in json.loads(element.get(":question-list", "[]")):
            yield entry["title"].strip(), BeautifulSoup(entry["content"], "html.parser")
    for tab in soup.select(".g-faq__tab"):
        title = _text(tab.select_one(".g-faq__header-title"))
        body = tab.select_one(".g-faq__text")
        if title and body is not None:
            yield title, body


def _editorial_lines(soup):
    lines = [_text(node) for node in soup.select("template, .g-header__title, .g-header__content, .g-banner__content")]
    for banner in soup.select("g-banner-advanced"):
        text = json.loads(banner.get(":content", "{}")).get("text") or {}
        lines.extend(_text(BeautifulSoup(text.get(k) or "", "html.parser")) for k in ("title", "paragraph"))
    return [line for line in lines if line]


def parse_month(html: str, article: CommLink, *, published_at=None):
    soup = BeautifulSoup(html, "html.parser")
    month = _check_month(soup, article)
    gifts = {tier: [] for tier in _TIERS}
    vehicles = {tier: [] for tier in _TIERS}
    store = []
    descriptions = {}
    inherit = False
    lines = _editorial_lines(soup)
    for name, body in _entries(soup):
        parts = [_text(p) for p in body.select("p, li")] or [_text(body)]
        lines.extend([name, *parts])
        tier = _VEHICLE_TIER.fullmatch(name)
        if tier:
            vehicles[tier[1].lower()].extend(_vehicles(tier[2], body))
            continue
        for text in parts:
            sentence = " ".join(text.split())
            grant = _GIFT_TIER.search(sentence)
            if grant:
                gifts[grant[1].lower()].append(name)
                if grant[1].lower() == "imperator" and re.search(r"above\s+Centurion", sentence, re.I):
                    inherit = True
            elif _STORE_ONLY.search(sentence):
                store.append(name)
            elif name not in descriptions and len(sentence) >= 20:
                descriptions[name] = sentence[:600]
    if inherit:
        gifts["imperator"] = gifts["centurion"] + gifts["imperator"]
    if not all(gifts.values()) or not all(vehicles.values()):
        raise DataSourceError("RSI 订阅月报", "官网未能确认两个档位的赠品及月度载具")
    gifts = {tier: _dedup(names) for tier, names in gifts.items()}
    trial = trial_from_lines(lines, article.url, published_at)
    expires = (trial.get("expires_at") or published_at + 7*86400) if trial else None
    active = bool(expires and time.time() < expires)
    return dict(kind="monthly", month=month, url=article.url, gifts=gifts,
                vehicles={tier: _dedup(names) for tier, names in vehicles.items()},
                store_only=[item for item in _dedup(store) if not any(item in names for names in gifts.values())],
                claim_deadline=_claim_deadline(" ".join(lines) + " " + _text(soup)),
                descriptions=descriptions, trials=trial["ships"] if active else [],
                trial_expires_at=expires if active else None)


async def _render_article(url, http_proxy):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(**_article_browser_options(http_proxy))
        try:
            page = await browser.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=25000)
            await page.locator(".g-faq__tab .g-faq__header-title").first.wait_for(state="attached", timeout=20000)
            if not _official_url(page.url):
                raise DataSourceError("RSI 订阅月报", "跳转至非官方页面")
            return await page.content()
        finally:
            await browser.close()


async def fetch_month(svc, article: CommLink):
    if not promotion_month(article):
        raise DataSourceError("RSI 订阅月报", "无效的官方月报地址或标题")
    response = await svc.client.get(article.url, timeout=20)
    response.raise_for_status()
    if not _official_url(str(response.url)):
        raise DataSourceError("RSI 订阅月报", "跳转至非官方页面")
    html = response.text
    shell = BeautifulSoup(html, "html.parser")
    _check_month(shell, article)
    # A recovered outbox entry may contain an old relative time such as "2 hours ago".
    published_at = publication_time(replace(article, ago=None), shell, time.time())
    if "g-faq__tab" not in html and "platform-client-root" in html:
        marker = shell.select_one("[data-platform-client-props]")
        if marker:
            props = json.loads(marker["data-platform-client-props"]).get("routerParams", {}).get("props", {})
            url = urljoin(str(response.url), (props.get("content") or {}).get("htmlUrl") or "")
            parts = urlsplit(url)
            if (parts.scheme == "https" and parts.hostname == "robertsspaceindustries.com"
                    and parts.path.startswith("/alexandria/html/")):
                body = await svc.client.get(url, timeout=20)
                body.raise_for_status()
                if urlsplit(str(body.url)).hostname == parts.hostname and "<g-faq " in body.text:
                    html = body.text
        if html == response.text:
            html = await asyncio.wait_for(_render_article(str(response.url), svc.settings.http_proxy), timeout=55)
    if not published_at and re.search(r"test[- ]flight|seven[- ]days?|7[- ]days?|one[- ]week", html, re.I):
        latest = await discover_month(svc.client, promotion_month(article))
        if latest and latest.id == article.id:
            published_at = publication_time(latest, shell, time.time())
    return parse_month(html, article, published_at=published_at)
