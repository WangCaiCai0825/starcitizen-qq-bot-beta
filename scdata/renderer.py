"""用无头 Chromium 把 HTML 卡片截成图片。浏览器在第一次使用时启动，之后一直复用。

首次部署需要下载浏览器：python -m playwright install chromium
"""

import asyncio
import logging
import os
from pathlib import Path

# 项目里自带一份浏览器（.playwright-browsers）时优先用它：装在 AppData 里的那份
# 有时只对安装它的环境可见，从桌面快捷方式后台启动的机器人会找不到
_LOCAL_BROWSERS = Path(__file__).resolve().parents[1] / ".playwright-browsers"
if _LOCAL_BROWSERS.is_dir() and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_LOCAL_BROWSERS)

from playwright.async_api import Browser, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError

logger = logging.getLogger("scdata")

CARD_WIDTH = 720


# 1.5 倍像素密度 + JPEG 质量 80：手机上看依然清楚，图片大约只有原来（2 倍、质量 88）的一半，
# QQ 上传大图容易超时（NapCat 报 sendMsg Timeout），图越小越稳
DEFAULT_SCALE = 1.5
JPEG_QUALITY = 80


class CardRenderer:
    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._lock = asyncio.Lock()

    async def _ensure_browser(self) -> Browser:
        async with self._lock:
            if self._browser is None or not self._browser.is_connected():
                await self._close_locked()
                self._playwright = await async_playwright().start()
                self._browser = await self._launch()
                logger.info("卡片渲染浏览器已启动")
            return self._browser

    async def _launch(self) -> Browser:
        """启动无头浏览器。浏览器文件偶尔会被安全软件扫描时临时锁住（报「Executable doesn't exist」），
        等几秒重试；还不行就改用一起安装的完整版 Chromium。"""
        assert self._playwright is not None
        last: PlaywrightError | None = None
        for attempt in range(3):
            try:
                return await self._playwright.chromium.launch()
            except PlaywrightError as e:
                last = e
                logger.warning("卡片渲染浏览器启动失败（第 %d 次），稍后重试：%s", attempt + 1, str(e).splitlines()[0])
                await asyncio.sleep(3)
        try:
            return await self._playwright.chromium.launch(channel="chromium")
        except PlaywrightError:
            raise last from None

    async def screenshot(self, html: str, width: int = CARD_WIDTH, scale: float = DEFAULT_SCALE,
                         *, lossless: bool = False) -> bytes:
        try:
            return await self._screenshot(html, width, scale, lossless)
        except PlaywrightError as e:
            # Chromium 偶尔会截图失败（Unable to capture screenshot），换一个新页面重试一次
            logger.warning("截图失败，重试一次：%s", e)
            return await self._screenshot(html, width, scale, lossless)

    async def _screenshot(self, html: str, width: int, scale: float, lossless: bool) -> bytes:
        browser = await self._ensure_browser()
        try:
            page = await browser.new_page(viewport={"width": width, "height": 100}, device_scale_factor=scale)
        except Exception as exc:
            # 驱动退出后 is_connected() 仍可能为真，重试必须换掉这组句柄。
            async with self._lock:
                if self._browser is browser:
                    await self._close_locked()
            raise PlaywrightError(f"无法创建卡片页面：{exc}") from exc
        try:
            # 图片都已内嵌为 data URI，不依赖外网，load 即可
            await page.set_content(html, wait_until="load", timeout=15_000)
            if lossless:
                return await page.screenshot(full_page=True, type="png")
            return await page.screenshot(full_page=True, type="jpeg", quality=JPEG_QUALITY)
        finally:
            await page.close()

    async def close(self) -> None:
        async with self._lock:
            await self._close_locked()

    async def _close_locked(self) -> None:
        browser, self._browser = self._browser, None
        driver, self._playwright = self._playwright, None
        try:
            if browser is not None:
                await browser.close()
        except Exception as exc:
            logger.debug("清理卡片浏览器：%s", exc)
        finally:
            if driver is not None:
                try:
                    await driver.stop()
                except Exception as exc:
                    logger.debug("清理卡片渲染驱动：%s", exc)


_renderer: CardRenderer | None = None


def get_renderer() -> CardRenderer:
    global _renderer
    if _renderer is None:
        _renderer = CardRenderer()
    return _renderer


async def close_renderer() -> None:
    if _renderer is not None:
        await _renderer.close()
