"""同一查询只保留最近一次完整成卡的页组，跨数据日或更新资料后按需重画。"""

import asyncio
import hashlib
import logging
import re
import tempfile
import time
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from pathlib import Path
from zipfile import BadZipFile, ZIP_STORED, ZipFile

from .ship_modules import CATALOG as SHIP_MODULE_CATALOG

log = logging.getLogger(__name__)
DAY_STARTS_AT = timedelta(hours=5, minutes=17)
_UNSAFE = re.compile(r"[^0-9A-Za-z_.-]+")
_LEGACY_PAGE = re.compile(r"((?:ship_|item_|catalog_).+)\.p([1-9]\d*)\.jpg", re.I)


def data_day(now: datetime | None = None) -> str:
    return ((now or datetime.now()) - DAY_STARTS_AT).strftime("%Y%m%d")


def query_card_layout(theme: str) -> bytes:
    """查询图片可跨天回退，但不能跨模板或主题回退。"""
    source = Path(__file__).parent
    templates = source / "templates"
    names = ("_theme.css", "_shore.css", "_brand.html", "ship.html", "ship_detail.html", "item.html", "list.html")
    files = [*(templates / name for name in names), templates / "_ship_modules.html", SHIP_MODULE_CATALOG]
    files.extend(sorted(p for p in (source / "assets").iterdir() if p.suffix.lower() in {".png", ".jpg", ".webp"}))
    digest = hashlib.sha256(theme.encode())
    for path in files:
        digest.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest().encode()


class CardCache:
    def __init__(self, root: Path, *, layout: bytes = b"") -> None:
        self.root = root
        self.latest = root / "latest"
        self._layout_prefix = b"ui:" + layout + b":" if layout else b""
        self._locks: dict[str, asyncio.Lock] = {}
        self._legacy: dict[str, dict[str, list[Path]]] | None = None
        self._partials: dict[tuple[str, str], list[Path]] = defaultdict(list)

    def _revision(self) -> bytes:
        try:
            generation = (self.latest / "generation").read_bytes()
        except FileNotFoundError:
            generation = b""
        return self._layout_prefix + data_day().encode() + b":" + generation

    def invalidate(self) -> None:
        """资料已刷新。旧卡仍可用于回退，正在渲染的旧数据不得成为最新版。"""
        self._prepare_directory()
        with tempfile.NamedTemporaryFile(dir=self.latest, prefix="card-publish-", suffix=".tmp", delete=False) as tmp:
            path = Path(tmp.name)
        try:
            path.write_bytes(uuid.uuid4().hex.encode())
            path.replace(self.latest / "generation")
        finally:
            path.unlink(missing_ok=True)

    def _bundle(self, key: str) -> Path:
        # 散列原始查询键，避免标点和空格不同的物品及不同署名相互覆盖。
        if self.latest.resolve() != self.root.resolve() / "latest":
            raise OSError("卡片目录指向其他位置")
        return self.latest / (hashlib.sha256(key.encode()).hexdigest() + ".zip")

    def _prepare_directory(self) -> None:
        if self.latest.resolve() != self.root.resolve() / "latest":
            raise OSError("卡片目录指向其他位置")
        self.latest.mkdir(parents=True, exist_ok=True)

    def _legacy_groups(self) -> dict[str, dict[str, list[Path]]]:
        if self._legacy is None:
            groups: dict[str, dict[str, list[Path]]] = defaultdict(dict)
            for folder in self.root.glob("[0-9]" * 8):
                if not folder.is_dir() or folder.resolve() != self.root.resolve() / folder.name:
                    continue
                for page in folder.iterdir():
                    if page.suffix == ".part" and (partial := _LEGACY_PAGE.fullmatch(page.stem)):
                        safe = partial[1].casefold()
                        if page.is_file() and not page.is_symlink():
                            self._partials[folder.name, safe].append(page)
                            groups[safe].setdefault(folder.name, [])
                        continue
                    match = _LEGACY_PAGE.fullmatch(page.name)
                    if match and page.is_file() and not page.is_symlink():
                        groups[match[1].casefold()].setdefault(folder.name, []).append(page)
            self._legacy = groups
        return self._legacy

    @staticmethod
    def _ordered(pages: list[Path]) -> list[Path]:
        return sorted(pages, key=lambda p: int(p.stem.lower().rsplit(".p", 1)[1]))

    def _legacy_complete(self, pages: list[Path]) -> bool:
        if not pages:
            return False
        ordered = CardCache._ordered(pages)
        first = ordered[0]
        stem = first.stem.casefold().rsplit(".p", 1)[0]
        if stem.startswith("ship_") and re.search(r"_detail(?:_story)?(?:_group)?$", stem) and len(ordered) != 2:
            return False
        return (first.parent.name, stem) not in self._partials and all(
            p.name.casefold() == f"{stem}.p{i}.jpg" and p.is_file() and p.stat().st_size > 0
            for i, p in enumerate(ordered, 1)
        )

    def _read(self, key: str, revision: bytes | None) -> list[bytes] | None:
        try:
            with ZipFile(self._bundle(key)) as bundle:
                if revision is not None and bundle.comment != revision:
                    return None
                if revision is None and not bundle.comment.startswith(self._layout_prefix):
                    return None
                pages = [bundle.read(name) for name in bundle.namelist()]
            if pages:
                self._retire_legacy(key)
                return pages
        except FileNotFoundError:
            pass
        except BadZipFile:
            log.warning("查询卡片包损坏，将重新生成：%s", key)
        if self._layout_prefix:
            return None  # 日期目录中的旧图片没有界面版本。
        groups = self._legacy_groups().get(_UNSAFE.sub("_", key).casefold(), {})
        for day, pages in sorted(groups.items(), reverse=True):
            if revision is not None and revision != day.encode() + b":":
                continue
            if self._legacy_complete(pages):
                return [p.read_bytes() for p in self._ordered(pages)]
        return None

    def get(self, key: str) -> list[bytes] | None:
        return self._read(key, self._revision())

    def _discard_version(self, safe: str, day: str, versions: dict[str, list[Path]]) -> None:
        folder = self.root / day
        if folder.resolve() != self.root.resolve() / day:
            return
        try:
            for page in [*versions[day], *self._partials.get((day, safe), ())]:
                page.unlink(missing_ok=True)
        except OSError:
            log.warning("旧卡片文件暂时无法清理：%s / %s", day, safe)
            return
        del versions[day]
        self._partials.pop((day, safe), None)

    def _retire_legacy(self, key: str) -> None:
        groups = self._legacy_groups()
        safe = _UNSAFE.sub("_", key).casefold()
        versions = groups.get(safe, {})
        for day in list(versions):
            self._discard_version(safe, day, versions)
        if not versions:
            groups.pop(safe, None)

    def put(self, key: str, pages: list[bytes], *, revision: bytes | None = None) -> None:
        if not pages or not all(pages):
            return
        self._prepare_directory()
        target = self._bundle(key)
        with tempfile.NamedTemporaryFile(dir=self.latest, prefix="card-publish-", suffix=".tmp", delete=False) as tmp:
            path = Path(tmp.name)
        try:
            with ZipFile(path, "w", compression=ZIP_STORED) as bundle:
                for i, data in enumerate(pages, 1):
                    bundle.writestr(f"{i}.jpg", data)
                bundle.comment = self._revision() if revision is None else revision
            path.replace(target)
        finally:
            path.unlink(missing_ok=True)
        self._retire_legacy(key)

    async def get_or_create(self, key: str, factory: Callable[[], Awaitable[list[bytes]]],
                            *, content_revision: bytes | None = None) -> list[bytes]:
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            while True:
                revision = content_revision if content_revision is not None else self._revision()
                cached = self._read(key, revision)
                if cached is not None:
                    return cached
                try:
                    pages = await factory()
                except Exception:
                    if content_revision is not None:
                        raise  # 当前帮助内容无法成图时，由调用方发送相同版本的文字。
                    if self._revision() != revision:
                        continue
                    previous = self._read(key, None)
                    if previous is None:
                        raise
                    log.warning("卡片刷新失败，使用最后成功生成的版本：%s", key, exc_info=True)
                    return previous
                if content_revision is None and self._revision() != revision:
                    continue
                if pages and all(pages):
                    try:
                        self.put(key, pages, revision=revision)
                    except OSError:
                        log.warning("本次新卡未完整缓存，直接发送已生成的图片：%s", key, exc_info=True)
                return pages

    def prune(self) -> None:
        """清理可识别的旧版日期目录；没有更新替代的卡片继续保留。"""
        if not self.root.exists():
            return
        legacy = self._legacy_groups()
        for safe, versions in legacy.items():
            if len(versions) < 2:
                continue
            latest_day = next((day for day in sorted(versions, reverse=True)
                               if self._legacy_complete(versions[day])), None)
            for day in list(versions):
                if latest_day is not None and day < latest_day:
                    self._discard_version(safe, day, versions)
        # 空目录和中断前未发布的临时文件都不代表成功成卡。
        for folder in self.root.glob("[0-9]" * 8):
            if folder.is_dir() and folder.resolve() == self.root.resolve() / folder.name and not any(folder.iterdir()):
                folder.rmdir()
        if self.latest.resolve() == self.root.resolve() / "latest":
            for partial in self.latest.glob("card-publish-*.tmp"):
                if partial.is_file() and not partial.is_symlink() and partial.stat().st_mtime < time.time() - 86400:
                    partial.unlink(missing_ok=True)
        self._locks = {key: lock for key, lock in self._locks.items() if lock.locked()}

