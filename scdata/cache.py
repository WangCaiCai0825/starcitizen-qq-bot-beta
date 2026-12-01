import asyncio
import logging
import tempfile
import time
from collections.abc import Awaitable, Callable
from datetime import timedelta
from pathlib import Path
from typing import Any, TypeVar

import httpx

from .errors import DataSourceError

T = TypeVar("T")
logger = logging.getLogger("scdata")


class TTLCache:
    """进程内缓存，同一个 key 并发请求时只打一次外部接口。"""

    def __init__(self) -> None:
        self._data: dict[str, tuple[float, Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def get_or_set(
        self, key: str, ttl: timedelta, factory: Callable[[], Awaitable[T]]
    ) -> T:
        hit = self._data.get(key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit = self._data.get(key)
            if hit and hit[0] > time.monotonic():
                return hit[1]
            value = await factory()
            self._data[key] = (time.monotonic() + ttl.total_seconds(), value)
            return value

    def clear(self) -> None:
        self._data.clear()


class FileCache:
    """把大文件（本地化文本、舰船列表）落盘缓存。

    过期了但本地还有旧文件时，先用旧文件马上回答，新文件在后台下载（下好了下次就用新的）；
    这样电脑关机一晚上再开、或者镜像很慢时，查询不会卡着等几分钟的下载。
    本地一份都没有时才当场下载。下载失败时继续使用旧文件。
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._locks: dict[str, asyncio.Lock] = {}
        self._refreshing: dict[str, asyncio.Task[Any]] = {}

    def path(self, name: str) -> Path:
        return self.root / name

    def prune_abandoned_downloads(self) -> None:
        # 异常关机不会执行下载的 finally。只回收本程序一天前留下的暂存文件。
        cutoff = time.time() - timedelta(days=1).total_seconds()
        for folder in (self.root, self.root / "images"):
            if folder != self.root and folder.resolve().parent != self.root.resolve():
                continue
            for part in folder.glob(".sc-download-*.part"):
                try:
                    if part.is_file() and not part.is_symlink() and part.stat().st_mtime < cutoff:
                        part.unlink(missing_ok=True)
                except OSError as exc:
                    logger.debug("暂存文件暂无法清理 %s：%s", part.name, type(exc).__name__)

    def is_fresh(self, name: str, ttl: timedelta) -> bool:
        p = self.path(name)
        return p.exists() and (time.time() - p.stat().st_mtime) < ttl.total_seconds()

    def _refresh_later(self, name: str, job: Callable[[], Awaitable[Any]]) -> None:
        """后台更新一个过期文件；同一个文件同时只更新一次。"""
        running = self._refreshing.get(name)
        if running is not None and not running.done():
            return

        async def run() -> None:
            try:
                await job()
            except Exception as e:  # 后台更新失败就继续用旧文件，下次过期再试
                logger.warning("后台更新 %s 失败：%s", name, e)

        self._refreshing[name] = asyncio.create_task(run(), name=f"refresh:{name}")

    async def wait_refreshing(self) -> None:
        """等后台更新都结束（测试和关机时用）。"""
        tasks = [t for t in self._refreshing.values() if not t.done()]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _stale(self, name: str, ttl: timedelta, force: bool) -> bool:
        return not force and self.path(name).exists() and not self.is_fresh(name, ttl)

    async def ensure_download(
        self,
        client: httpx.AsyncClient,
        name: str,
        urls: list[str],
        ttl: timedelta,
        *,
        force: bool = False,
        image: bool = False,
    ) -> Path:
        """按顺序尝试多个镜像地址下载文件，返回本地路径。"""
        if self._stale(name, ttl, force):
            self._refresh_later(name, lambda: self.ensure_download(client, name, urls, ttl, force=True, image=image))
            return self.path(name)
        lock = self._locks.setdefault(name, asyncio.Lock())
        async with lock:
            target = self.path(name)
            if not force and self.is_fresh(name, ttl):
                return target
            last_error = ""
            for url in urls:
                try:
                    await self._download(client, url, target, image=image)
                    return target
                except (httpx.HTTPError, OSError) as e:
                    last_error = type(e).__name__
            if target.exists():
                return target
            raise DataSourceError(name, f"下载失败：{last_error}")

    async def ensure_json(
        self,
        name: str,
        ttl: timedelta,
        factory: Callable[[], Awaitable[str]],
        *,
        force: bool = False,
    ) -> Path:
        """缓存需要多次请求拼出来的数据（例如分页的舰船列表），factory 返回 JSON 文本。"""
        if self._stale(name, ttl, force):
            self._refresh_later(name, lambda: self.ensure_json(name, ttl, factory, force=True))
            return self.path(name)
        lock = self._locks.setdefault(name, asyncio.Lock())
        async with lock:
            target = self.path(name)
            if not force and self.is_fresh(name, ttl):
                return target
            try:
                text = await factory()
            except DataSourceError:
                if target.exists():
                    return target
                raise
            self._write_atomic(target, text.encode("utf-8"))
            return target

    async def _download(self, client: httpx.AsyncClient, url: str, target: Path, *, image: bool) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = None
        try:
            async with client.stream("GET", url, timeout=httpx.Timeout(120.0, connect=10.0)) as resp:
                resp.raise_for_status()
                media_type = resp.headers.get("content-type", "").partition(";")[0].strip().lower()
                if image and media_type in {"text/html", "application/json", "application/xhtml+xml"}:
                    raise httpx.DecodingError("Expected an image", request=resp.request)
                with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".sc-download-", suffix=".part", delete=False) as f:
                    tmp = Path(f.name)
                    async for chunk in resp.aiter_bytes():
                        f.write(chunk)
                    if image and not f.tell():
                        raise httpx.DecodingError("Empty image", request=resp.request)
            tmp.replace(target)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    @staticmethod
    def _write_atomic(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(dir=target.parent, prefix=".sc-download-", suffix=".part", delete=False)
        tmp = Path(stream.name)
        try:
            with stream:
                stream.write(data)
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
