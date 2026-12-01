"""从 QQ 开放平台「我的机器人」读取正式版当前的可见状态。"""

import asyncio
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, asynccontextmanager, contextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.async_api import Error as BrowserError
from playwright.async_api import async_playwright
from scripts.dashboard_paths import APP, PRIVATE, select_browser

log = logging.getLogger(__name__)
OBSERVATION = APP / "data" / "primary-presence.json"
URL = "https://q.qq.com/qqbot/dashboard/"
NAME = "守岸人号舰载AI"
INTERVAL = 22


class ProfileInUse(RuntimeError):
    pass


def protect_private_directory():
    """会话存储在部署目录，Windows 访问权限仅授予运行账户、系统和本机管理员。"""
    PRIVATE.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        PRIVATE.chmod(0o700)
        return
    command = r"""
    $ErrorActionPreference='Stop'
    $acl=New-Object System.Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true,$false)
    $current=[Security.Principal.WindowsIdentity]::GetCurrent().User
    $owners=@($current,[Security.Principal.SecurityIdentifier]::new("S-1-5-18"),
              [Security.Principal.SecurityIdentifier]::new("S-1-5-32-544"))
    foreach ($owner in $owners) {
        $rule=[Security.AccessControl.FileSystemAccessRule]::new($owner,'FullControl',
                'ContainerInherit,ObjectInherit','None','Allow')
        $acl.AddAccessRule($rule)
    }
    [IO.DirectoryInfo]::new((Get-Location).Path).SetAccessControl($acl)
    """
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                   cwd=str(PRIVATE), check=True, capture_output=True, timeout=10,
                   creationflags=subprocess.CREATE_NO_WINDOW)


@contextmanager
def exclusive(path):
    """系统释放文件锁，即使持锁的进程异常退出也能恢复。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        if lock.seek(0, os.SEEK_END) == 0:
            lock.write(b"0")
            lock.flush()
        lock.seek(0)
        try:
            if sys.platform == "win32":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ProfileInUse(f"正在占用 {path.name}") from error
        yield


def is_dashboard(url):
    parsed = urlsplit(url)
    return (parsed.scheme == "https" and parsed.netloc == "q.qq.com"
            and parsed.path.rstrip("/") == "/qqbot/dashboard")


def is_login_entry(url):
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc == "q.qq.com" and parsed.path in ("", "/")


def classify(cards):
    """页面上同名机器人必须唯一，且名片里只出现一种明确状态。"""
    if len(cards) != 1:
        return "unknown"
    content = "".join("".join(cards[0]).split()).replace("(", "（").replace(")", "）")
    count = r"[\d,]+(?:\.\d+)?(?:万|亿|\+)?"
    matched = re.fullmatch(
        re.escape(NAME) + r"(?:成员|管理员|创建者|拥有者)"
        r"(在线(?:（服务可用）|（服务正常）)?|离线(?:（服务不可用）)?)"
        + rf"(?:累计进群{count}累计用户{count})?", content)
    if not matched:
        return "unknown"
    return "online" if matched[1].startswith("在线") else "offline"


# 以精确名称的可见文字为起点，找包含同名头像、权限和状态的最近名片。
# 附带的「累计进群/用户」统计可省略，卡片里出现其他机器人内容时放弃本次观察。
_READ_CARD = """name => {
  const norm = text => (text || '').trim();
  const visible = element => element.getClientRects().length > 0 &&
    getComputedStyle(element).visibility !== 'hidden';
  const leaves = [];
  const nodes = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while(nodes.nextNode()) {
    const node = nodes.currentNode;
    if (node.parentElement && visible(node.parentElement) && norm(node.nodeValue)) {
      leaves.push([node.parentElement,norm(node.nodeValue)]);
    }
  }
  const labels = leaves.filter(([,text]) => text === name);
  if (!leaves.some(([,text]) => text === '我的机器人') || labels.length !== 1) return [];
  for (let el = labels[0][0].parentElement; el && el !== document.body; el = el.parentElement) {
    const texts = leaves.filter(([child]) => el.contains(child)).map(([,text]) => text);
    const avatars = Array.from(el.querySelectorAll('img,[role="img"]')).filter(img => {
      const labelled = (img.getAttribute('aria-labelledby') || '').split(/\\s+/)
        .map(id => document.getElementById(id)?.textContent || '').join(' ');
      return visible(img) && [img.alt,img.title,img.getAttribute('aria-label'),labelled]
        .some(t => norm(t) === name);
    });
    if (avatars.length === 1 && texts.some(t => /在线|离线/.test(t))) return [texts];
  }
  return [];
}"""


_LOGIN_FORM = """() => {
  const labels = (document.body?.innerText || '').split(/\\r?\\n/).map(s => s.trim());
  if (!labels.includes('QQ登录') || !labels.includes('邮箱登录')) return false;
  return Array.from(document.querySelectorAll('iframe[src]')).some(frame => {
    const url = new URL(frame.src, document.baseURI);
    const box = frame.getBoundingClientRect();
    return url.origin === 'https://xui.ptlogin2.qq.com' && url.pathname === '/cgi-bin/xlogin'
      && box.width > 0 && box.height > 0 && getComputedStyle(frame).visibility !== 'hidden';
  });
}"""

# 快捷登录后有时停在门户。必须等正常首页呈现、所有可见登录或验证控件消失。
_FINISHED_LOGIN_HOME = """() => {
  const text = document.body?.innerText || '';
  if (document.readyState !== 'complete' || !/机器人|帮助文档|控制台|工作台/.test(text))
    return false;
  if (/QQ登录|邮箱登录|扫码|二维码登录|验证身份|验证码|安全验证|设备锁|手机确认|授权登录/.test(text))
    return false;
  const controls = document.querySelectorAll('iframe,dialog[open],[role="dialog"],input[type="password"]');
  return ![...controls].some(el => {
    const box = el.getBoundingClientRect();
    return box.height > 0 && box.width > 0 && getComputedStyle(el).visibility !== 'hidden';
  });
}"""


def _write_json(path, record):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".presence-", delete=False) as out:
        tmp = Path(out.name)
        try:
            json.dump(record, out, ensure_ascii=False)
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write_observation(path, state):
    _write_json(path, {"source": "qqbot_dashboard", "primary_name": NAME,
                       "status": state, "observed_at": time.time()})


def update_login_request(state, streak):
    """只在连续两轮明确看到登录页时向本机桌面发出请求。"""
    path = PRIVATE / "login-required.json"
    if state in ("online", "offline"):
        path.unlink(missing_ok=True)
    if state != "login_required":
        return 0
    streak += 1
    if streak >= 2:
        now = time.time()
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            previous = None
        since = previous.get("required_since") if isinstance(previous, dict) else None
        if type(since) not in (int, float) or not 0 < since <= now:
            since = now
        _write_json(path, {"required_since": since, "observed_at": now})
    return streak


def _publish(state):
    # On Windows another reader may briefly prevent replacing the destination.
    # The previous observation keeps its original expiry until the next poll.
    try:
        write_observation(OBSERVATION, state)
    except OSError as error:
        log.warning("本轮状态记录写入失败，下次轮询将重试：%s", type(error).__name__)


async def new_context(driver, visible):
    executable = driver.chromium.executable_path
    return await driver.chromium.launch_persistent_context(
        str(PRIVATE / "profile"), executable_path=executable, headless=not visible,
        service_workers="block", timeout=12_000)


async def observe(context, login_page=None):
    # 后台每次从空白页开始；登录时只刷新已经确认的列表页，不打开抢焦点的验证标签。
    page = login_page if login_page is not None else await context.new_page()
    try:
        session = await context.new_cdp_session(page)
        await session.send("Network.enable")
        await session.send("Network.setCacheDisabled", {"cacheDisabled": True})
        response = await page.goto(URL, wait_until="domcontentloaded", timeout=9_000)
        if not response or not response.ok or not (is_dashboard(response.url) or is_login_entry(response.url)):
            return "unknown"
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            try:
                if is_dashboard(page.url):
                    state = classify(await page.evaluate(_READ_CARD, NAME))
                    if state != "unknown" and is_dashboard(page.url):
                        return state
                elif is_login_entry(page.url):
                    if await page.evaluate(_LOGIN_FORM) is True and is_login_entry(page.url):
                        return "login_required"
                else:
                    return "unknown"
            except BrowserError:
                # 后台跳转至登录首页时，旧页面可能恰好在读取期间卸载。
                if page.is_closed():
                    return "unknown"
            await asyncio.sleep(.4)
        return "unknown"
    finally:
        if login_page is None:
            with suppress(BrowserError):
                await page.close()


async def run_monitor():
    """持续观察；首次登录之前不占浏览器。取消任务会清理浏览器和锁。"""
    select_browser()
    await asyncio.to_thread(protect_private_directory)
    with exclusive(PRIVATE / "monitor.lock"):
        _publish("unknown")
        ready = PRIVATE / "login.complete"
        streak = 0
        try:
            while True:
                started = time.monotonic()
                state = "unknown"
                if ready.exists():
                    try:
                        with exclusive(PRIVATE / "browser.lock"):
                            async with async_playwright() as driver:
                                context = await new_context(driver, False)
                                try:
                                    state = await observe(context)
                                finally:
                                    await context.close()
                    except ProfileInUse:
                        log.info("正在交互登录，稍后重新观察")
                    except (BrowserError, OSError) as error:
                        state = "unknown"
                        log.warning("开放平台观察失败：%s", type(error).__name__)
                try:
                    streak = update_login_request(state, streak)
                except OSError as error:
                    log.warning("本轮登录提醒写入失败，下次轮询将重试：%s", type(error).__name__)
                _publish("unknown" if state == "login_required" else state)
                await asyncio.sleep(max(1, INTERVAL - (time.monotonic() - started)))
        finally:
            _publish("unknown")


@asynccontextmanager
async def interactive_browser_slot():
    # 只允许一个交互窗口等待后台短时检查结束。
    with exclusive(PRIVATE / "interactive-login.lock"), ExitStack() as stack:
        deadline = time.monotonic() + 45
        while True:
            try:
                stack.enter_context(exclusive(PRIVATE / "browser.lock"))
                break
            except ProfileInUse:
                if time.monotonic() >= deadline:
                    raise
                await asyncio.sleep(.5)
        yield


async def _home_ready(page):
    return (is_login_entry(page.url) and await page.evaluate(_FINISHED_LOGIN_HOME) is True
            and is_login_entry(page.url))


async def _verify_from_home(context, home):
    """在同一专用会话中开后台标签验证两次，保持用户窗口及焦点。"""
    if context.pages != [home] or not await _home_ready(home):
        return "unknown"
    session = await context.new_cdp_session(home)
    target = None
    probe = None
    try:
        info = await session.send("Target.getTargetInfo")
        context_id = info.get("targetInfo", {}).get("browserContextId")
        if not context_id:
            return "unknown"
        url = f"about:blank#dashboard-check-{uuid4().hex}"
        async with context.expect_page(lambda p: p.url == url, timeout=4_000) as created:
            target = await session.send("Target.createTarget", {
                "url": url, "background": True,
                "browserContextId": context_id})
        probe = await created.value
        state = await observe(context, login_page=probe)
        if state not in ("online", "offline"):
            return "unknown"
        await asyncio.sleep(4)
        if set(context.pages) != {home, probe} or not await _home_ready(home):
            return "unknown"
        return await observe(context, login_page=probe)
    finally:
        with suppress(BrowserError):
            if probe is not None:
                await probe.close()
            elif target:
                await session.send("Target.closeTarget", {"targetId": target["targetId"]})
        with suppress(BrowserError):
            await session.detach()


async def login():
    """在专用窗口登录，连续两次新鲜验证后释放 profile 给后台观察器。"""
    from scdata.dashboard_quick_login import QuickLogin

    select_browser()
    await asyncio.to_thread(protect_private_directory)
    async with interactive_browser_slot():
        async with async_playwright() as driver:
            context = await new_context(driver, True)
            try:
                initial = context.pages[0] if context.pages else await context.new_page()
                await initial.goto(URL, wait_until="domcontentloaded", timeout=20_000)
                print("请在专用窗口登录 QQ 开放平台，返回「我的机器人」列表。", flush=True)
                quick_login = QuickLogin.from_private(PRIVATE)
                good = 0
                next_home_check = 0.
                while context.pages:
                    await asyncio.sleep(4)
                    await quick_login.try_pages(context.pages)
                    shown = False
                    for page in context.pages:
                        if is_dashboard(page.url):
                            with suppress(BrowserError):
                                if classify(await page.evaluate(_READ_CARD, NAME)) != "unknown":
                                    shown = True
                                    break
                    state = "unknown"
                    try:
                        if shown:
                            state = await observe(context, login_page=page)
                            good = good + 1 if state in ("online", "offline") else 0
                        else:
                            good = 0
                            if (quick_login.attempted and len(context.pages) == 1
                                    and time.monotonic() >= next_home_check):
                                next_home_check = time.monotonic() + INTERVAL
                                state = await _verify_from_home(context, context.pages[0])
                                if state in ("online", "offline"):
                                    good = 2
                    except BrowserError:
                        good = 0
                    if good >= 2:
                        (PRIVATE / "login.complete").touch()
                        update_login_request(state, 0)
                        print("专用账号登录已验证，后台观察器可以接替。", flush=True)
                        return True
                return False
            finally:
                with suppress(BrowserError):
                    await context.close()
