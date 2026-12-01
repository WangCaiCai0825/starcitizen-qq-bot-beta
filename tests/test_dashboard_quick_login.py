"""使用全新、断网的 Chromium 上下文检查快捷登录，所有页面均由本地测试提供。"""

import json
import os
from pathlib import Path

import pytest
from playwright.async_api import async_playwright

from scdata.dashboard_quick_login import QuickLogin


ENTRY = "https://q.qq.com/"
WIDGET = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin"
TARGET = "100000031"
OTHER = "100000032"


def account_row(qq, kind="1"):
    return (f'<a class="face" uin="{qq}" type="{kind}" href="#" data-click="{qq}">'
            f'<img id="img_{qq}" uin="{qq}"><span class="uin">{qq}</span></a>')


def widget(rows):
    return f'<div id="qlogin_list">{rows}</div>'


@pytest.fixture(scope="module")
async def chromium():
    installed = Path(__file__).resolve().parents[2] / "SC-Environment" / "browsers"
    with pytest.MonkeyPatch.context() as env:
        if installed.is_dir() and not os.getenv("PLAYWRIGHT_BROWSERS_PATH"):
            env.setenv("PLAYWRIGHT_BROWSERS_PATH", str(installed))
        async with async_playwright() as driver:
            executable = driver.chromium.executable_path
            if not Path(executable).is_file():
                pytest.skip("未安装测试所需 Chromium")
            browser = await driver.chromium.launch(headless=True, executable_path=executable)
            try:
                yield browser
            finally:
                await browser.close()


@pytest.fixture
async def local_page(chromium):
    context = await chromium.new_context(offline=True, service_workers="block")
    documents = {}

    async def local_response(route):
        url = route.request.url
        await route.fulfill(status=200 if url in documents else 404, content_type="text/html",
                            body=documents.get(url, "test resource unavailable"))

    await context.route("**/*", local_response)

    async def load(body, *, entry=ENTRY, frame_url=WIDGET, frame_style="", copies=1):
        frame = f'<iframe style="{frame_style}" src="{frame_url}"></iframe>'
        documents[entry] = frame * copies
        documents[frame_url] = (
            '<meta charset="utf-8"><style>a,button{display:inline-block;padding:4px}</style>'
            '<script>window.clicks=[]; document.addEventListener("click", event => {'
            'event.preventDefault(); const target = event.target.closest("[data-click]");'
            'window.clicks.push(target?.dataset.click || "other"); });</script>' + body
        )
        page = await context.new_page()
        await page.goto(entry, wait_until="load")
        frames = page.main_frame.child_frames
        assert len(frames) == copies and all(frame.url == frame_url for frame in frames)
        return page, frames

    try:
        yield load
    finally:
        await context.close()


async def test_clicks_only_configured_account_once(tmp_path, local_page):
    (tmp_path / "quick-login-account.json").write_text(json.dumps({"qq": TARGET}), encoding="utf-8")
    quick = QuickLogin.from_private(tmp_path)
    page, (frame,) = await local_page(widget(account_row(OTHER) + account_row(TARGET)))
    assert await quick.try_pages([page]) is True
    assert await quick.try_pages([page]) is False
    assert await frame.evaluate("window.clicks") == [TARGET]


async def test_saved_official_account_control(local_page):
    page, (frame,) = await local_page(
        f'<a id="auth_area" data-click="{TARGET}" href="#"><span id="auth_uin">{TARGET}</span></a>')
    assert await QuickLogin(TARGET).try_pages([page]) is True
    assert await frame.evaluate("window.clicks") == [TARGET]


@pytest.mark.parametrize("body", [
    "",
    widget(account_row(OTHER)),
    widget(account_row(TARGET) * 2),
    widget(account_row(TARGET, kind="3")),
    f'<button data-click="ordinary">{TARGET}</button>',
    '<button data-click="qr">扫码登录</button>',
    widget(account_row(TARGET)) + '<div style="position:fixed;inset:0;z-index:100">验证中</div>',
], ids=["empty", "wrong-account", "duplicate", "qr-account", "ordinary-button", "qr-only", "covered"])
async def test_ineligible_controls_never_click(local_page, body):
    page, (frame,) = await local_page(body)
    assert await QuickLogin(TARGET).try_pages([page]) is False
    assert await frame.evaluate("window.clicks") == []


@pytest.mark.parametrize(("entry", "frame_url", "frame_style", "copies"), [
    ("https://q.qq.com.example.test/", WIDGET, "", 1),
    (ENTRY, "https://xui.ptlogin2.qq.com.example.test/cgi-bin/xlogin", "", 1),
    (ENTRY, "https://xui.ptlogin2.qq.com/other", "", 1),
    (ENTRY, WIDGET, "display:none", 1),
    (ENTRY, WIDGET, "", 2),
], ids=["foreign-parent", "foreign-frame", "other-frame-path", "hidden-frame", "duplicate-frames"])
async def test_untrusted_or_ambiguous_frames_never_click(local_page, entry, frame_url, frame_style, copies):
    page, frames = await local_page(widget(account_row(TARGET)), entry=entry, frame_url=frame_url,
                                   frame_style=frame_style, copies=copies)
    assert await QuickLogin(TARGET).try_pages([page]) is False
    for frame in frames:
        assert await frame.evaluate("window.clicks") == []


@pytest.mark.parametrize("config", [None, "{", "[]", "{}", '{"qq": 100000031}', '{"qq": "not a QQ"}'])
async def test_missing_or_invalid_desktop_configuration(tmp_path, local_page, config):
    if config is not None:
        (tmp_path / "quick-login-account.json").write_text(config, encoding="utf-8")
    page, (frame,) = await local_page(widget(account_row(TARGET)))
    assert await QuickLogin.from_private(tmp_path).try_pages([page]) is False
    assert await frame.evaluate("window.clicks") == []
