import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from scdata import primary_dashboard as monitor


@pytest.mark.parametrize(("cards", "expected"), [
    ([[monitor.NAME, "成员", "离线（服务不可用）"]], "offline"),
    ([[monitor.NAME, "成员 在线（服务可用）", "累计进群", "2", "累计用户", "107"]], "online"),
    ([[monitor.NAME, "管理员", "在线", "累计进群 2 累计用户 107"]], "online"),
    ([[monitor.NAME + "（Beta版）", "成员", "离线"]], "unknown"),
    ([[monitor.NAME, "成员", "状态获取失败"]], "unknown"),
    ([[monitor.NAME, "成员", "离线", monitor.NAME, "成员", "在线"]], "unknown"),
    ([[monitor.NAME, "成员", "离线"], [monitor.NAME, "管理员", "在线"]], "unknown"),
    ([[monitor.NAME, "成员", "离线", "网络错误"]], "unknown"),
    ([], "unknown"),
])
def test_named_card(cards, expected):
    assert monitor.classify(cards) == expected


@pytest.mark.parametrize("url", ["http://q.qq.com/qqbot/dashboard/", "https://q.qq.com/login/",
    "https://q.qq.com.example/qqbot/dashboard/", "https://user@q.qq.com/qqbot/dashboard/"])
def test_rejects_wrong_origin_or_page(url):
    assert not monitor.is_dashboard(url)


async def test_failed_reload_does_not_reuse_visible_card():
    page = AsyncMock()
    page.url = monitor.URL
    page.goto.return_value = SimpleNamespace(ok=False, url=monitor.URL)
    page.evaluate.return_value = [[monitor.NAME, "成员", "离线"]]
    ctx = AsyncMock()
    ctx.new_page.return_value = page
    assert await monitor.observe(ctx) == "unknown"
    ctx.new_page.assert_awaited_once()
    page.evaluate.assert_not_awaited()
    page.close.assert_awaited_once()


async def test_redirect_during_render_is_unknown():
    page = AsyncMock()
    page.url = monitor.URL
    page.goto.return_value = SimpleNamespace(ok=True, url=monitor.URL)

    async def redirected(*_):
        page.url = "https://q.qq.com/login"
        return [[monitor.NAME, "成员", "离线"]]

    page.evaluate.side_effect = redirected
    ctx = AsyncMock()
    ctx.new_page.return_value = page
    assert await monitor.observe(ctx) == "unknown"


@pytest.mark.parametrize(("destination", "form", "expected"), [
    ("https://q.qq.com/", True, "login_required"),
    ("https://q.qq.com/", False, "unknown"),
    ("https://q.qq.com/login-error", True, "unknown"),
    ("https://q.qq.com.example/", True, "unknown"),
])
async def test_validates_redirect_and_form(destination, form, expected, monkeypatch):
    page = AsyncMock()
    page.url = destination
    page.goto.return_value = SimpleNamespace(ok=True, url=monitor.URL)
    page.evaluate.return_value = form
    # Exit after a single observation when the form cannot be confirmed.
    async def redirect_to_unknown(_):
        page.url = "about:blank"
    monkeypatch.setattr(monitor.asyncio, "sleep", redirect_to_unknown)
    ctx = AsyncMock()
    ctx.new_page.return_value = page
    assert await monitor.observe(ctx) == expected


async def test_navigation_overlapping_dom_read_checks_final_login_form(monkeypatch):
    page = AsyncMock()
    page.url = monitor.URL
    page.is_closed = Mock(return_value=False)
    page.goto.return_value = SimpleNamespace(ok=True, url=monitor.URL)
    async def evaluate(script, *_):
        if script == monitor._READ_CARD:
            page.url = "https://q.qq.com/"
            raise monitor.BrowserError("Execution context was destroyed")
        return script == monitor._LOGIN_FORM
    page.evaluate.side_effect = evaluate
    ctx = AsyncMock()
    ctx.new_page.return_value = page
    monkeypatch.setattr(monitor.asyncio, "sleep", AsyncMock())
    assert await monitor.observe(ctx) == "login_required"


def test_login_request_requires_two_checks_and_preserves_incident(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, "PRIVATE", tmp_path)
    now = iter([100., 122., 210.])
    monkeypatch.setattr(monitor.time, "time", lambda: next(now))
    path = tmp_path / "login-required.json"
    streak = 0
    for state in ("login_required", "unknown", "login_required"):
        streak = monitor.update_login_request(state, streak)
        assert not path.exists()
    streak = monitor.update_login_request("login_required", streak)
    assert json.loads(path.read_text()) == {"required_since": 100., "observed_at": 100.}
    streak = monitor.update_login_request("login_required", streak)
    assert json.loads(path.read_text()) == {"required_since": 100., "observed_at": 122.}
    streak = monitor.update_login_request("unknown", streak)
    assert streak == 0 and json.loads(path.read_text())["observed_at"] == 122.
    streak = monitor.update_login_request("login_required", streak)
    monitor.update_login_request("login_required", streak)
    assert json.loads(path.read_text()) == {"required_since": 100., "observed_at": 210.}
    assert monitor.update_login_request("offline", streak) == 0
    assert not path.exists()


async def test_interactive_window_waits_for_monitor_and_excludes_duplicates(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, "PRIVATE", tmp_path)
    async def login_when_free():
        async with monitor.interactive_browser_slot():
            with pytest.raises(monitor.ProfileInUse):
                async with monitor.interactive_browser_slot():
                    pytest.fail("two login windows")
    with monitor.exclusive(tmp_path / "browser.lock"):
        login = asyncio.create_task(login_when_free())
        await asyncio.sleep(.02)
        assert not login.done()
    await asyncio.wait_for(login, timeout=2)


async def test_quick_login_home_recovery_leaves_user_tab_in_place(tmp_path, monkeypatch):
    from playwright.async_api import async_playwright
    from scdata.dashboard_quick_login import QuickLogin

    monitor.select_browser()
    monkeypatch.setattr(monitor, "PRIVATE", tmp_path)
    monkeypatch.setattr(monitor, "protect_private_directory", lambda: None)
    monkeypatch.setattr(QuickLogin, "from_private", lambda _: SimpleNamespace(
        attempted=True, try_pages=AsyncMock()))
    marker = tmp_path / "login-required.json"
    marker.write_text("{}")
    checks = []
    @asynccontextmanager
    async def fake_driver():
        yield None
    async with async_playwright() as driver:
        if not Path(driver.chromium.executable_path).is_file():
            pytest.skip("工作站未安装 Chromium")
        context = await driver.chromium.launch_persistent_context(str(tmp_path / "test-profile"),
            executable_path=driver.chromium.executable_path, headless=True)
        home = context.pages[0]
        async def site(route):
            if route.request.url == monitor.URL:
                if not checks:
                    checks.append("initial")
                    await route.fulfill(content_type="text/html",
                                        body="<script>location.replace('https://q.qq.com/')</script>")
                else:
                    checks.append("home" if route.request.frame.page == home else "background")
                    await route.fulfill(content_type="text/html; charset=utf-8", body="""
                        <h1>我的机器人</h1><section>
                        <img alt="守岸人号舰载AI"><span>守岸人号舰载AI</span>
                        <span>成员</span><span>在线</span></section>""")
            elif route.request.url == "https://q.qq.com/":
                await route.fulfill(content_type="text/html; charset=utf-8", body="<main>帮助文档 我的工作台</main>")
            else:
                await route.abort()
        await context.route("**/*", site)
        verify = monitor._verify_from_home
        async def verify_closed(context, home_page):
            state = await verify(context, home_page)
            assert context.pages == [home_page] and home_page.url == "https://q.qq.com/"
            return state
        monkeypatch.setattr(monitor, "_verify_from_home", verify_closed)
        monkeypatch.setattr(monitor, "new_context", AsyncMock(return_value=context))
        monkeypatch.setattr(monitor, "async_playwright", fake_driver)
        try:
            assert await asyncio.wait_for(monitor.login(), timeout=18)
            assert checks == ["initial", "background", "background"]
            assert not marker.exists() and (tmp_path / "login.complete").exists()
        finally:
            await context.close()


async def test_background_check_missing_context_id_leaves_user_window_open():
    home = AsyncMock()
    home.url = "https://q.qq.com/"
    home.evaluate.return_value = True
    ctx = AsyncMock()
    ctx.pages = [home]
    session = await ctx.new_cdp_session(home)
    session.send.return_value = {"targetInfo": {}}
    assert await monitor._verify_from_home(ctx, home) == "unknown"
    session.send.assert_awaited_once_with("Target.getTargetInfo")
    session.detach.assert_awaited_once()
    home.close.assert_not_awaited()
    home.goto.assert_not_awaited()


async def test_monitor_publishes_unknown_during_reauth_and_clears_request(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, "PRIVATE", tmp_path)
    monkeypatch.setattr(monitor, "protect_private_directory", lambda: None)
    (tmp_path / "login.complete").touch()
    request = tmp_path / "login-required.json"
    @asynccontextmanager
    async def driver():
        yield None
    monkeypatch.setattr(monitor, "async_playwright", driver)
    monkeypatch.setattr(monitor, "new_context", AsyncMock(return_value=AsyncMock()))
    states = ["login_required", "login_required", "online"]
    monkeypatch.setattr(monitor, "observe", AsyncMock(side_effect=states))
    calls = []
    class Done(Exception):
        pass
    def record(state):
        calls.append((state, request.exists()))
        if state == "online":
            raise Done
    monkeypatch.setattr(monitor, "_publish", record)
    monkeypatch.setattr(monitor.asyncio, "sleep", AsyncMock())
    with pytest.raises(Done):
        await monitor.run_monitor()
    assert calls == [("unknown", False), ("unknown", False), ("unknown", True),
                     ("online", False), ("unknown", False)]


def test_observations_and_profile_lock(tmp_path):
    lock = tmp_path / "browser.lock"
    with monitor.exclusive(lock):
        with pytest.raises(monitor.ProfileInUse), monitor.exclusive(lock):
            pytest.fail("exclusive user profile expected")
    with monitor.exclusive(lock):
        persist = tmp_path / "state.json"
        monitor.write_observation(persist, "offline")
        monitor.write_observation(persist, "unknown")
        value = json.loads(persist.read_text(encoding="utf-8"))
        assert value["status"] == "unknown"
        assert value["source"] == "qqbot_dashboard" and value["primary_name"] == monitor.NAME
        assert value["observed_at"] > 0


async def test_monitor_recovers_after_locked_observation_and_disconnected_driver(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, "PRIVATE", tmp_path)
    monkeypatch.setattr(monitor, "OBSERVATION", tmp_path / "observation.json")
    monkeypatch.setattr(monitor, "INTERVAL", 0)
    monkeypatch.setattr(monitor, "protect_private_directory", lambda: None)
    (tmp_path / "login.complete").touch()
    drivers = []

    @asynccontextmanager
    async def fake_playwright():
        driver = object()
        drivers.append(driver)
        yield driver

    async def new_context(driver, visible):
        if driver is drivers[0]:
            raise monitor.BrowserError("driver disconnected")
        return AsyncMock()

    published = asyncio.Event()
    writes = []
    write = monitor.write_observation

    def reader_conflict(path, state):
        writes.append(state)
        if len(writes) == 1:
            raise PermissionError("destination in use")
        write(path, state)
        if state == "online":
            published.set()

    monkeypatch.setattr(monitor, "async_playwright", fake_playwright)
    monkeypatch.setattr(monitor, "new_context", new_context)
    monkeypatch.setattr(monitor, "observe", AsyncMock(return_value="online"))
    monkeypatch.setattr(monitor, "write_observation", reader_conflict)
    task = asyncio.create_task(monitor.run_monitor())
    try:
        await asyncio.wait_for(published.wait(), timeout=5)
        assert len(drivers) == 2
        assert json.loads(monitor.OBSERVATION.read_text(encoding="utf-8"))["status"] == "online"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert writes == ["unknown", "unknown", "online", "unknown"]


async def test_service_retries_startup_after_temporary_monitor_lock(monkeypatch):
    from src.plugins.sc_social import failover

    running = asyncio.Event()
    attempts = 0

    async def run():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise monitor.ProfileInUse("previous service is shutting down")
        running.set()
        await asyncio.Future()

    monkeypatch.setattr(monitor, "run_monitor", run)
    monkeypatch.setattr(monitor, "INTERVAL", 0)
    task = asyncio.create_task(failover._supervise_monitor())
    try:
        await asyncio.wait_for(running.wait(), timeout=1)
        assert attempts == 2
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_visible_dashboard_card_dom(monkeypatch):
    # 独立临时浏览器，仅加载虚构的内联 HTML，外部网络全部禁止。
    from playwright.async_api import async_playwright

    monitor.select_browser()
    async with async_playwright() as driver:
        executable = driver.chromium.executable_path
        if not Path(executable).is_file():
            pytest.skip("工作站未安装 Chromium")
        browser = await driver.chromium.launch(headless=True, executable_path=executable)
        try:
            ctx = await browser.new_context(offline=True, service_workers="block")
            page = await ctx.new_page()
            await page.set_content("""
            <main><h1>我的机器人</h1><div class="card" role="group">
              <img alt="守岸人号舰载AI"><span>守岸人号舰载AI</span>
              <span>成员 </span><span id="state">离线（服务不可用）</span>
              <div role="group"><span>累计进群</span><b>2</b><span>累计用户</span><b>73</b></div>
            </div><div class="card" role="group">
              <img alt="守岸人号舰载AI（Beta版）"><span>守岸人号舰载AI（Beta版）</span>
              <span>成员</span><span>在线</span>
            </div></main>""")
            async def read():
                return monitor.classify(await page.evaluate(monitor._READ_CARD, monitor.NAME))

            assert await read() == "offline"
            await page.locator("#state").evaluate("(el) => el.textContent = '在线（服务可用）'")
            assert await read() == "online"
            await page.locator(".card").first.evaluate("(el) => el.after(el.cloneNode(true))")
            assert await read() == "unknown"
            await page.locator(".card").first.evaluate("(el) => el.remove()")
            await page.locator("#state").evaluate("(el) => el.remove()")
            assert await read() == "unknown"  # 不能取下一张 Beta 卡上的在线状态
            await page.set_content("""<div>QQ登录</div><div>邮箱登录</div>
                <iframe src="https://xui.ptlogin2.qq.com/cgi-bin/xlogin"></iframe>""")
            assert await page.evaluate(monitor._LOGIN_FORM) is True
            await page.locator("iframe").evaluate("(el) => el.style.display = 'none'")
            assert await page.evaluate(monitor._LOGIN_FORM) is False
            await page.locator("iframe").evaluate("""el => {
                el.style.display = ''; el.src = 'https://example.org/cgi-bin/xlogin';
            }""")
            assert await page.evaluate(monitor._LOGIN_FORM) is False
            for challenge in ("请扫码登录", "请输入验证码", "请在手机确认", '<div role="dialog">请继续操作</div>',
                              '<iframe src="about:blank"></iframe>'):
                await page.set_content(f"<main>机器人控制台</main>{challenge}")
                assert await page.evaluate(monitor._FINISHED_LOGIN_HOME) is False
        finally:
            await browser.close()
