"""星际公民节日倒计时：按 data/sc_festivals.yaml 算出每个节日下一次的日期（北京时间）。不依赖 NoneBot。"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

from .beacons import TZ

FESTIVALS_FILE = Path("data/sc_festivals.yaml")


@dataclass(frozen=True)
class Upcoming:
    """某个节日下一次（或正在进行的这一次）的日期。"""

    festival: dict[str, Any]
    start: date
    end: date
    exact: bool  # True = 固定日期或官方已公布；False = 按往年时间估的

    def days_left(self, today: date) -> int:
        return (self.start - today).days

    def status(self, today: date) -> str:
        if self.start <= today <= self.end:
            left = (self.end - today).days
            return "就是今天" if self.start == self.end else (f"进行中，还剩 {left} 天" if left else "进行中，今天最后一天")
        days = self.days_left(today)
        return "明天" if days == 1 else f"还有 {days} 天"


def load_festivals(path: Path = FESTIVALS_FILE) -> dict[str, Any]:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


def _md(year: int, text: str) -> date | None:
    try:
        month, day = (int(x) for x in str(text).split("-")[-2:])
        return date(year, month, day)
    except ValueError:
        return None


def _iso(text: str) -> date | None:
    try:
        return date.fromisoformat(str(text))
    except ValueError:
        return None


def occurrence(fest: dict[str, Any], year: int, lunar: dict[Any, str]) -> Upcoming | None:
    """某个节日在某一年的日期；算不出来（比如农历新年没登记）返回 None。"""
    exact = (fest.get("dates") or {}).get(year) or (fest.get("dates") or {}).get(str(year))
    if exact:
        start, end = _iso(exact[0]), _iso(exact[-1])
        return Upcoming(fest, start, end, True) if start and end else None
    when = fest.get("when")
    if when == "fixed":
        day = _md(year, fest.get("date"))
        return Upcoming(fest, day, day, True) if day else None
    if when == "lunar":
        text = lunar.get(year) or lunar.get(str(year))
        day = _md(year, text) if text else None
        return Upcoming(fest, day, day, True) if day else None
    if when == "window":
        start, end = _md(year, fest.get("start")), _md(year, fest.get("end"))
        if start and end:
            return Upcoming(fest, start, end if end >= start else _md(year + 1, fest.get("end")), False)
    return None


def upcoming(data: dict[str, Any], now: datetime | None = None) -> list[Upcoming]:
    """所有节日下一次的日期，按开始时间排好（正在进行的排最前）。"""
    today = (now or datetime.now(TZ)).astimezone(TZ).date() if (now is None or now.tzinfo) else now.date()
    lunar = data.get("lunar_new_year") or {}
    result = []
    for fest in data.get("festivals") or []:
        for year in (today.year, today.year + 1):
            occ = occurrence(fest, year, lunar)
            if occ and occ.end >= today:
                result.append(occ)
                break
    return sorted(result, key=lambda o: (o.start > today, o.start))


# ---------- 从官网 Comm-Link 公告里读当年的日期 ----------
# 每个 window 类节日在 yaml 里写 rsi: 官网公告标题里的名字（比如 Foundation Festival）。
# 当年的公告（标题里有游戏年份 2956 或现实年份 2026）摘要里写了「July 29–August 10」这种日期，就用官方日期。

GAME_YEAR_OFFSET = 930  # 游戏年份 = 现实年份 + 930
_MONTH = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_MON = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
_RANGE_RE = re.compile(
    _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\s*(?:-|–|—|to|through|until|thru)\s*(?:" + _MON + r"\s+)?(\d{1,2})(?!\d)",
    re.I)


def parse_range(text: str, year: int) -> tuple[date, date] | None:
    """「From November 13 - 27」「July 29–August 10」→ (开始, 结束)。跨年的（12 月到 1 月）结束算第二年。"""
    m = _RANGE_RE.search(text or "")
    if not m:
        return None
    m1, d1, m2, d2 = m.group(1), int(m.group(2)), m.group(3) or m.group(1), int(m.group(4))
    try:
        start = date(year, _MONTH[m1[:3].lower()], d1)
        end = date(year, _MONTH[m2[:3].lower()], d2)
    except ValueError:
        return None
    if end < start:
        end = date(year + 1, end.month, end.day)
    return (start, end) if (end - start).days <= 45 else None


def search_key(fest: dict[str, Any]) -> str | None:
    """官网公告里用的名字；只有日期每年不固定的 window 类节日才需要去官网查。"""
    if fest.get("when") != "window":
        return None
    return str(fest.get("rsi") or "").strip() or None


def announced_dates(fest: dict[str, Any], posts: list[Any], year: int) -> tuple[date, date] | None:
    """在官网公告里找这个节日这一年的日期；找不到返回 None。posts 是 CommLink（有 title / summary）。"""
    key = (search_key(fest) or "").casefold()
    if not key:
        return None
    years = (str(year), str(year + GAME_YEAR_OFFSET))
    for p in posts:
        title = str(getattr(p, "title", "") or "")
        if key not in title.casefold() or not any(y in title for y in years):
            continue
        found = parse_range(f"{title} {getattr(p, 'summary', '') or ''}", year)
        if found:
            return found
    return None


def with_announced(data: dict[str, Any], posts_by_key: dict[str, list[Any]], today: date) -> dict[str, Any]:
    """把官网公告里读到的当年日期填进 dates（yaml 里手写了当年日期的不动）。返回新的 data，不改原来的。"""
    festivals = []
    for fest in data.get("festivals") or []:
        key = search_key(fest)
        dates = dict(fest.get("dates") or {})
        if key and posts_by_key.get(key):
            for year in (today.year, today.year + 1):
                if year in dates or str(year) in dates:
                    continue
                found = announced_dates(fest, posts_by_key[key], year)
                if found:
                    dates[year] = [found[0].isoformat(), found[1].isoformat()]
        festivals.append({**fest, "dates": dates} if dates else fest)
    return {**data, "festivals": festivals}


def find(items: list[Upcoming], query: str) -> list[Upcoming]:
    q = query.strip().casefold()
    return [o for o in items if q in str(o.festival.get("name", "")).casefold() or q in str(o.festival.get("en", "")).casefold()]
