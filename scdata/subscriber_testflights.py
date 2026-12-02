"""Recognize specific Imperator test flights in official releases and announcements."""

import re
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from .news_briefs import article_paragraphs
from .errors import DataSourceError

RULE_URL = "https://support.robertsspaceindustries.com/hc/en-us/articles/115013173847-Subscriptions-FAQ"
_TEST_CHANNEL = re.compile(r"\b(?:[EP]?PTU|evocati|tech[- ]preview|preview channel)\b", re.I)
_UNCONFIRMED = re.compile(
    r"\b(?:concept|planned|upcoming|might|may become|will become|expected|not yet|not available|"
    r"targeting|once .{0,25}live|when .{0,25}live|not flight.ready|not flyable|"
    r"previously|last week|last month|test flight (?:has )?ended)\b", re.I)
_NOT_NAMES = re.compile(
    r"\b(?:ships?|vehicles?|available|new|paint|paints|livery|concept|auec|weapons?|"
    r"systems?|updates?|rework|variants?|features?|balance|fixes|armor|combat|patch|"
    r"patches|imperator|subscribers?|flair|rewards?|insurance|sale|pack|store|test flight|"
    r"locations?|gameplay|technical|bug|missions?|characters?|user interface|known issues|star marine)\b", re.I)
_MAKER = re.compile(r"^(?:Aegis|Anvil|Aopoa|ARGO|Banu|CNOU|Consolidated Outland|Crusader|Drake|"
                    r"Esperia|Gatac|Greycat|Kruger|Mirai|MISC|Origin|RSI|Tumbril|Vanduul)\s+", re.I)
_SHIP_HEADING = re.compile(
    r"(?:added\s+)?(?:new(?:ly)?\s+)?(?:flyable|flight[- ]ready|drivable|new)\s+"
    r"(?:ships?|vehicles?|ground vehicles?)(?:\s*(?:and|&|/)\s*(?:ships?|vehicles?))?"
    r"|new\s+(?:ships?|vehicles?)(?:\s*(?:and|&|/)\s*(?:ships?|vehicles?))?", re.I)
_EXPLICIT = re.compile(r"\bImperator(?:s|\s+subscribers?|-level subscribers?)?\b", re.I)
_TRIAL = re.compile(r"\b(?:test[- ]fl(?:y|ight)|(?:one|a|1) week|(?:seven|7)[ -]days?)\b", re.I)
_WEEK = re.compile(r"\b(?:(?:one|a|1)[ -](?:full[ -])?week|(?:seven|7)[ -]days?)\b", re.I)
_PERK = re.compile(r"\bImperator test flight\b", re.I)
_ACTIVE_TRIAL = (
    re.compile(r"\bImperator(?:-level)? subscribers?\s+(?:can (?:now )?|may now |are (?:now )?able to )"
               r"(?:test[- ]fly|fly|try(?: out)?|drive|test[- ]drive)\s+(?:the )?(.+?)"
               r"(?=\s+(?:for|until|through|during|at no|as part|this week|starting|with their)\b|[.!;]|$)", re.I),
    re.compile(r"\b(?:Exclusively for Imperators?,\s*(?:the )?)(.+?)\s+"
               r"(?:is|are|will be) (?:now )?available to (?:fly|drive|test)", re.I),
    re.compile(r"^(?:Imperator(?: subscriber)? test flight)\s*[:–—]\s*(.+?)\s*$", re.I),
)
_NOW_READY = re.compile(
    r"^(?:The |Introducing (?:the )?)?(.+?)\s+(?:is|are|has become|have become) "
    r"now (?:flight[- ]ready|flyable|drivable)(?:[.,!]|$|\s+(?:in|on)\b)", re.I)
_LIVE_RELEASE = re.compile(
    r"\b(?:released (?:onto|to|on) (?:the )?live|now live|has gone live|now available "
    r"(?:in|on) (?:the )?live|version\s+\d[\w.]*-live\.\d+|release of alpha patch .{1,18}to all)\b", re.I)
_DATE_MONTH = r"(January|February|March|April|May|June|July|August|September|October|November|December)"
_END_DATE = re.compile(
    r"\b(?:until|through|ends?(?: on)?)\s+" + _DATE_MONTH +
    r"\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?(?:\s+at)?\s+"
    r"(\d{2}):?(\d{2})\s*(?:UTC|GMT)\b", re.I)


def _official(url, path):
    parsed = urlsplit(url or "")
    return (parsed.scheme == "https" and parsed.hostname == "robertsspaceindustries.com"
            and bool(re.match(path, parsed.path, re.I)))


def patch_candidate(note):
    return (_official(note.url, r"/spectrum/community/SC/forum/190048/thread/")
            and str(note.channel or "").upper() == "LIVE" and not _TEST_CHANNEL.search(note.title)
            and not re.search(r"\bhotfix central\b", note.title, re.I))


def article_candidate(article):
    if not _official(article.url, r"/(?:en/)?comm-link/") or article.kind == "video":
        return False
    title = article.title or ""
    if re.match(r"^This Week in Star Citizen\b", title, re.I):
        return True
    if _TEST_CHANNEL.search(title) or re.search(
        r"subscriber promotions|^Q&A|monthly (?:studio )?report|roadmap|free fly|ship showdown|"
        r"^behind the", title, re.I
    ):
        return False
    teaser = title + " " + (article.summary or "")
    return bool(re.search(r"\bImperator(?:s|\b.*\b(?:trial|test flight))|test flight|"
                          r"flight[- ]ready|straight to flyable|now flyable|"
                          r"new(?:ly)? (?:flyable |drivable )?(?:ships?|vehicles?)\b", teaser, re.I)
                or re.search(r"/patch-notes/|/[^/]*star-citizen-alpha-[^/]*$", article.url, re.I))


def _names(text):
    # Only a standalone list of model names qualifies. Reject descriptions and sales terms.
    parts = re.split(r"\s*,\s*(?:and\s+)?|\s+(?:and|&)\s+", text.strip(" .:;!*•►–—"))
    result = []
    for part in parts:
        name = re.sub(r"^(?:the|a new)\s+", "", part.strip(), flags=re.I)
        if (not name or len(name) > 75 or _NOT_NAMES.search(name)
                or not re.fullmatch(r"[\w'’.\-]+(?:\s+[\w'’.\-]+){0,8}", name)
                or any(not (word[0].isupper() or word[0].isdigit()) for word in name.split())):
            return []
        result.append(name)
    return result


def _newly_flyable(lines):
    names = []
    reading_names = False
    for raw in lines:
        text = raw.strip(" \t•►–—*-")
        if not text:
            reading_names = False
            continue
        heading, _, rest = text.partition(":")
        if _SHIP_HEADING.fullmatch(heading.strip()):
            reading_names = not rest.strip()
            names.extend(_names(rest))
            continue
        if reading_names:
            marked = raw.lstrip().startswith(("•", "- ", "* "))
            found = _names(text) if (marked or _MAKER.match(text)) and not raw.lstrip().startswith("►") else []
            if found:
                names.extend(found)
                continue
            reading_names = False
        match = _NOW_READY.match(text)
        if match and not (_TEST_CHANNEL.search(text) or _UNCONFIRMED.search(text)):
            names.extend(_names(match[1]))
    return names


def _expiry(text, published_at):
    match = _END_DATE.search(text)
    if not match:
        return None
    month, day, year, hour, minute = match.groups()
    issued = datetime.fromtimestamp(published_at, timezone.utc)
    month_number = datetime.strptime(month.title(), "%B").month
    # An early January deadline can be announced in December.
    announced_year = issued.year + int(issued.month == 12 and month_number == 1)
    try:
        return int(datetime(int(year or announced_year), month_number, int(day), int(hour),
                            int(minute), tzinfo=timezone.utc).timestamp())
    except ValueError:
        return None


def trial_from_lines(lines, url, published_at, *, live=False):
    """Parse editorial text. A publication timestamp is for freshness, never an end time."""
    if not published_at or not _official(url, r"/(?:(?:en/)?comm-link/|spectrum/community/SC/forum/190048/thread/)"):
        return None
    lines = [" ".join(t.split()) for t in lines]
    ships = []
    end = None
    for i, line in enumerate(lines):
        if not (_EXPLICIT.search(line) and _TRIAL.search(line)) or _UNCONFIRMED.search(line) or _TEST_CHANNEL.search(line):
            continue
        for pattern in _ACTIVE_TRIAL:
            match = pattern.search(line)
            if not match:
                continue
            scope = line
            heading = pattern is _ACTIVE_TRIAL[-1]
            if i+1 < len(lines) and (heading or re.match(
                    r"^(?:This |The )?(?:test flight|trial) ", lines[i+1], re.I)):
                scope += " " + lines[i+1]
            if _UNCONFIRMED.search(scope) or not (_WEEK.search(scope) or _PERK.search(scope)):
                continue
            if heading and not re.search(r"\b(?:now|today|currently|is live|runs from)\b", scope, re.I):
                continue
            expires = _expiry(scope, published_at)
            if re.search(r"\bwill be\b", line, re.I) and not (expires or re.search(r"from (?:now|today)", scope, re.I)):
                continue
            if selected := _names(match[1]):
                ships.extend(selected)
                end = expires or end
                break
    explicit = bool(ships)
    if live:
        ships.extend(_newly_flyable(lines))
    if not ships:
        return None
    data = dict(kind="trial", ships=list(dict.fromkeys(ships)), url=url,
                published_at=int(published_at), rule_url=RULE_URL,
                basis=("官网点名公布的 Imperator 订阅试飞。" if explicit else
                       "正式服更新公布了新实装载具。按 RSI 订阅规则，Imperator 可从新载具上线起体验一周。"))
    if end:
        data["expires_at"] = end
    return data


async def trial_from_patch(svc, note):
    if not patch_candidate(note) or not note.created:
        return None
    body = await svc.patch_note_text(note)
    if not body:
        raise DataSourceError("RSI Spectrum", "新船试飞检测没有读到补丁正文")
    if _TEST_CHANNEL.search(body[:160]) and not _LIVE_RELEASE.search(body[:360]):
        return None
    return trial_from_lines(body.splitlines(), note.url, note.created, live=True)


def publication_time(article, soup, observed_at):
    element = soup.select_one('meta[property="article:published_time"], time[datetime]') if soup else None
    date = (element.get("content") or element.get("datetime")) if element else None
    if not date:
        heading = soup.find(["h3", "dt"], string=re.compile(r"^\s*Date:\s*$", re.I)) if soup else None
        stamp = heading.find_next_sibling(["p", "dd"]) if heading else None
        date = stamp.get_text(" ", strip=True) if stamp else article.ago
    date = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", date or "", flags=re.I).strip()
    try:
        parsed = datetime.fromisoformat(date)
    except ValueError:
        for fmt in ("%B %d %Y", "%B %d, %Y"):
            try:
                parsed = datetime.strptime(date, fmt)
                break
            except ValueError:
                continue
        else:
            # Use the oldest edge of an official relative-time bucket only for age filtering.
            # Never show a calculated start or expiry as a time supplied by RSI.
            if date.lower() in ("just now", "moments ago"):
                return int(observed_at - 60)
            match = re.fullmatch(r"(\d+|an?|one) (second|minute|hour|day)s? ago", date, re.I)
            if not match:
                return None
            n = int(match[1]) if match[1].isdigit() else 1
            seconds = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}
            return int(observed_at - (n+1)*seconds[match[2].lower()])
    return int((parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp())


async def trial_from_article(svc, article, *, observed_at=None):
    if not article_candidate(article):
        return None
    observed_at = observed_at or time.time()
    resp = await svc.client.get(article.url, timeout=20)
    resp.raise_for_status()
    if not _official(str(resp.url), r"/(?:en/)?comm-link/"):
        return None
    soup = BeautifulSoup(resp.text, "html.parser")
    timestamp = publication_time(article, soup, observed_at)
    if not timestamp:
        return None
    editorial = soup.select("#post .content, .g-article__body, article, .segment .content")
    lines = []
    for block in editorial:
        for el in block.select("p, li, h1, h2, h3, h4, .no-margin"):
            if el.name.startswith("h"):
                # Some older Comm-Links have a list inside the heading itself.
                direct = el.find(string=True, recursive=False)
                lines.append(direct.strip() if direct else el.get_text(" ", strip=True))
            else:
                lines.append(("• " if el.name == "li" else "") + el.get_text(" ", strip=True))
    if not lines and "platform-client-root" in resp.text:
        lines = await article_paragraphs(svc.client, article.url, svc.settings.http_proxy)
        if not lines:
            raise DataSourceError("RSI Comm-Link", "新船试飞检测没有读到官网公告正文")
    # Consolidated Comm-Link patch pages sometimes include older build notes. Spectrum
    # supplies those individual dated builds; do not date old releases to a new page edit.
    if re.search(r"/patch-notes/", article.url, re.I):
        builds = set(re.findall(r"VERSION\s+(\d+(?:\.\d+){1,3}[A-Z]?-LIVE\.\d+)", " ".join(lines), re.I))
        if len(builds) > 1:
            return None
    weekly = re.match(r"^This Week in Star Citizen\b", article.title, re.I)
    release = bool(_LIVE_RELEASE.search(" ".join(lines)[:1400]))
    if not release and not weekly:
        lines_for_ships = [l for l in lines if _NOW_READY.match(l) and re.search(
            r"\b(?:in|on) (?:the )?(?:LIVE (?:universe|environment|servers?)|Star Citizen)\b", l, re.I)]
        if lines_for_ships and not _TEST_CHANNEL.search(" ".join(lines_for_ships)):
            return trial_from_lines(lines_for_ships, article.url, timestamp, live=True)
    return trial_from_lines(lines, article.url, timestamp,
                            live=not weekly and release)
