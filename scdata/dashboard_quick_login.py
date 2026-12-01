"""在 QQ 开放平台的官方快捷登录控件上选中本机配置的账号。"""

import json
import re
from urllib.parse import urlsplit

from playwright.async_api import Error as BrowserError


class QuickLogin:
    def __init__(self, account=None):
        self.account = account if isinstance(account, str) and re.fullmatch(r"[1-9][0-9]{4,11}", account) else None
        self.attempted = False

    @classmethod
    def from_private(cls, directory):
        try:
            config = json.loads((directory / "quick-login-account.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        return cls(config.get("qq") if isinstance(config, dict) else None)

    def _rows(self, frame):
        # 官方名片的账号属性、头像和号码标签都指向同一 QQ。昵称可能重复。
        qq = self.account
        row = (f'#qlogin_list > a.face[uin="{qq}"][type]:not([type="3"])'
               f':has(> img[id="img_{qq}"][uin="{qq}"]):has(> span.uin:text-is("{qq}"))')
        saved = f'a#auth_area:has(#auth_uin:text-is("{qq}"))'
        return frame.locator(f'{row}:visible, {saved}:visible')

    async def try_pages(self, pages):
        if not self.account or self.attempted:
            return False
        candidates = []
        try:
            for page in pages:
                entry = urlsplit(page.url)
                if (entry.scheme, entry.netloc, entry.path) not in {
                    ("https", "q.qq.com", "/"), ("https", "q.qq.com", "")
                }:
                    continue
                for frame in page.frames:
                    target = urlsplit(frame.url)
                    if (frame.parent_frame != page.main_frame or
                        (target.scheme, target.netloc, target.path) !=
                            ("https", "xui.ptlogin2.qq.com", "/cgi-bin/xlogin")):
                        continue
                    iframe = await frame.frame_element()
                    try:
                        if not await iframe.is_visible():
                            continue
                    finally:
                        await iframe.dispose()
                    rows = self._rows(frame)
                    count = await rows.count()
                    if count > 1:
                        return False
                    if count == 1:
                        candidates.append((page, rows))
            if len(candidates) != 1:
                return False
            # 不强行点击被验证码、提示或其他弹层覆盖的头像。试点通过后只提交一次。
            page, rows = candidates[0]
            row = await rows.element_handle(timeout=800)
            try:
                await row.click(trial=True, timeout=800)
                # 固定为本次认出的元素。即使 iframe 导航，也不会重选新网页上的按钮。
                entry = urlsplit(page.url)
                if ((entry.scheme, entry.netloc) != ("https", "q.qq.com") or entry.path not in ("", "/") or
                    not await row.evaluate("""el => el.isConnected &&
                        location.origin === 'https://xui.ptlogin2.qq.com' &&
                        location.pathname === '/cgi-bin/xlogin'""") or
                    await rows.count() != 1 or
                    not await rows.evaluate("(current, original) => current === original", row, timeout=800)):
                    return False
                self.attempted = True
                await row.click(timeout=1200)
                return True
            finally:
                await row.dispose()
        except BrowserError:
            # 登录组件在跳转期间会卸载，窗口仍可由用户手动操作。
            return False
