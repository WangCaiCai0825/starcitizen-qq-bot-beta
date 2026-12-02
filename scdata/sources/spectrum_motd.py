"""Spectrum 测试频道置顶公告。SC Feed 公开转录正文及官网的 last_modified。"""

import asyncio
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime

import httpx

from ..errors import DataSourceError
from ..http import get_json

FEED_URL = "https://sc-feed.subliminal.gg/api/sc-feed"
LOBBY_URL = "https://robertsspaceindustries.com/spectrum/community/SC/lobby/38230"
SOURCE = "CIG Spectrum · SC Feed 转录"
_SC_RECORD = re.compile(r"motd-(?:motd-sc|38230)-(\d+)")
_LINK = re.compile(r"\[([^]\n]+)\]\(<?https?://[^\s)>]+>?\)", re.IGNORECASE)


@dataclass(frozen=True)
class Motd:
    text: str
    updated_at: int
    url: str = LOBBY_URL
    source: str = SOURCE

    @property
    def id(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def _read_history(data: object) -> list[Motd]:
    if not isinstance(data, list):
        raise DataSourceError(SOURCE, "未返回公告频道列表")
    channels = [item for item in data if isinstance(item, dict) and item.get("id") == "sc-motd"]
    if len(channels) != 1 or channels[0].get("file") != "sc-motd":
        raise DataSourceError(SOURCE, "未能识别 SC 测试频道")
    rows = channels[0].get("messages")
    if not isinstance(rows, list) or not rows:
        raise DataSourceError(SOURCE, "测试频道没有返回置顶公告")

    revisions: dict[int, Motd] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise DataSourceError(SOURCE, "置顶公告记录格式异常")
        record = _SC_RECORD.fullmatch(str(row.get("id")))
        if not record or row.get("source") != "CIG":
            raise DataSourceError(SOURCE, "无法确认置顶公告所属频道或来源")
        try:
            stamp = datetime.fromisoformat(row["timestamp"])
            updated_at = int(record[1])
            if stamp.tzinfo is None or int(stamp.timestamp()) != updated_at or updated_at <= 0:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
            raise DataSourceError(SOURCE, "置顶公告修订时间异常") from exc
        body = row.get("body")
        if not isinstance(body, str) or not body.strip():
            raise DataSourceError(SOURCE, "置顶公告缺少正文")

        # 转录标题会截断，使用完整正文。保留官网按天分段的换行和链接文字。
        body = _LINK.sub(r"\1", body)
        lines = [" ".join(line.split()) for line in body.splitlines() if line.strip()]
        notice = Motd("\n".join(lines), updated_at)
        if updated_at in revisions and revisions[updated_at] != notice:
            raise DataSourceError(SOURCE, "同一修订时间出现冲突的公告")
        revisions[updated_at] = notice
    return [revisions[stamp] for stamp in sorted(revisions)]


async def fetch_motd_history(client: httpx.AsyncClient) -> list[Motd]:
    """仅返回 #sc-testing-chat 的置顶公告，按官网修订时间从早到晚排序。"""
    try:
        data = await get_json(client, SOURCE, FEED_URL)
    except DataSourceError as exc:
        if not isinstance(exc.__cause__, httpx.TransportError):
            raise
        await asyncio.sleep(2)
        data = await get_json(client, SOURCE, FEED_URL)
    return _read_history(data)


async def fetch_motd(client: httpx.AsyncClient) -> Motd:
    return (await fetch_motd_history(client))[-1]
