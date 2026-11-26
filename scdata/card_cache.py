"""预先生成的图片缓存。

图片按「数据日」存放：每天 05:17 刷新基础数据后算新的一天，旧目录整个删掉。
同一张图当天反复发送时字节完全相同，QQ 可以秒传，不用每次重新上传。
"""

import asyncio
import re
import shutil
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path

# 和 sc_core 里每日刷新任务的时间一致
DAY_STARTS_AT = timedelta(hours=5, minutes=17)
_UNSAFE = re.compile(r"[^0-9A-Za-z_.-]+")


def data_day(now: datetime | None = None) -> str:
    return ((now or datetime.now()) - DAY_STARTS_AT).strftime("%Y%m%d")


class CardCache:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._locks: dict[str, asyncio.Lock] = {}

    def _dir(self) -> Path:
        return self.root / data_day()

    @staticmethod
    def _safe(key: str) -> str:
        return _UNSAFE.sub("_", key)

    def get(self, key: str) -> list[bytes] | None:
        files = sorted(self._dir().glob(f"{self._safe(key)}.p*.jpg"), key=lambda p: int(p.stem.rsplit(".p", 1)[1]))
        return [f.read_bytes() for f in files] or None

    def put(self, key: str, pages: list[bytes]) -> None:
        folder = self._dir()
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(f"{self._safe(key)}.p*.jpg"):
            old.unlink()
        for number, data in enumerate(pages, 1):
            tmp = folder / f"{self._safe(key)}.p{number}.jpg.part"
            tmp.write_bytes(data)
            tmp.replace(folder / f"{self._safe(key)}.p{number}.jpg")

    async def get_or_create(self, key: str, factory: Callable[[], Awaitable[list[bytes]]]) -> list[bytes]:
        cached = self.get(key)
        if cached is not None:
            return cached
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self.get(key)
            if cached is not None:
                return cached
            pages = await factory()
            if pages:
                self.put(key, pages)
            return pages

    def drop(self, prefix: str) -> int:
        """删除今天以 prefix 开头的图片（数据更新后让它们重新生成），返回删除的张数。"""
        folder = self._dir()
        if not folder.exists():
            return 0
        removed = 0
        for f in folder.glob(f"{self._safe(prefix)}*.jpg"):
            f.unlink(missing_ok=True)
            removed += 1
        return removed

    def prune(self) -> None:
        """删除不是今天的数据日目录。"""
        if not self.root.exists():
            return
        today = data_day()
        for folder in self.root.iterdir():
            if folder.is_dir() and folder.name != today:
                shutil.rmtree(folder, ignore_errors=True)
        self._locks.clear()
