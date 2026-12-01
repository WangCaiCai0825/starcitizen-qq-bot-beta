import asyncio
import os
from pathlib import Path

import pytest
from playwright.async_api import Error as PlaywrightError

from scdata.renderer import CardRenderer


async def test_parallel_cards_after_driver_stops(monkeypatch):
    installed = Path(__file__).resolve().parents[2] / "SC-Environment" / "browsers"
    if not os.getenv("PLAYWRIGHT_BROWSERS_PATH") and installed.is_dir():
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(installed))
    renderer = CardRenderer()
    html = "<p>舰队测试</p>"
    try:
        try:
            expected = await renderer.screenshot(html)
        except PlaywrightError as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("未安装测试所需的 Chromium")
            raise
        assert expected.startswith(b"\xff\xd8") and expected.endswith(b"\xff\xd9")
        driver = renderer._playwright
        assert driver is not None
        await driver.stop()
        images = await asyncio.wait_for(
            asyncio.gather(*(renderer.screenshot(html) for _ in range(4))),
            timeout=30,
        )
        assert images == [expected] * 4
        assert renderer._playwright is not driver
    finally:
        await renderer.close()
