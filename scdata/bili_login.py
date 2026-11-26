"""B 站扫码登录：生成登录二维码，用 B 站 App 扫码确认后，把登录凭证存到 data/bili_cookies.json（只在本机）。

用法：.venv\\Scripts\\python.exe -m scdata.bili_login
二维码图片会保存到 data/bili_login_qr.png，三分钟内用小号的 B 站 App 扫码并确认。
"""

import asyncio
import io
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import segno

from .bilibili import UA

COOKIE_FILE = Path("data/bili_cookies.json")
QR_FILE = Path("data/bili_login_qr.png")
# 登录后要保存的 cookie（SESSDATA 是登录凭证本身，bili_jct 是写操作要用的 csrf）
KEEP = ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid")

# poll 接口返回的状态码
SUCCESS, NOT_SCANNED, SCANNED, EXPIRED = 0, 86101, 86090, 86038


def qr_png(url: str) -> bytes:
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="png", scale=8, border=3)
    return buf.getvalue()


def load_cookies(path: Path | None = None) -> dict[str, str]:
    path = path or COOKIE_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: str(v) for k, v in (data.get("cookies") or {}).items() if k in KEEP and v}


def save_cookies(cookies: dict[str, str], refresh_token: str = "", path: Path | None = None) -> None:
    path = path or COOKIE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"cookies": {k: v for k, v in cookies.items() if k in KEEP}, "refresh_token": refresh_token, "saved_at": time.time()}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


class QRLogin:
    def __init__(self) -> None:
        self._client = httpx.AsyncClient(headers={"User-Agent": UA, "Referer": "https://www.bilibili.com/"},
                                         timeout=15, follow_redirects=True, trust_env=False)
        self.key = ""

    async def close(self) -> None:
        await self._client.aclose()

    async def start(self) -> bytes:
        """申请一个登录二维码，返回 PNG 图片。"""
        resp = await self._client.get("https://passport.bilibili.com/x/passport-login/web/qrcode/generate")
        data = resp.json()["data"]
        self.key = data["qrcode_key"]
        return qr_png(data["url"])

    async def poll_once(self) -> tuple[int, dict[str, Any]]:
        resp = await self._client.get("https://passport.bilibili.com/x/passport-login/web/qrcode/poll",
                                      params={"qrcode_key": self.key})
        data = resp.json()["data"]
        return int(data.get("code", -1)), {"cookies": dict(resp.cookies), "refresh_token": data.get("refresh_token") or ""}

    async def wait(self, timeout: float = 180, on_scanned: Any = None) -> dict[str, str] | None:
        """等扫码确认：成功时保存并返回 cookie，过期或超时返回 None。"""
        deadline = time.time() + timeout
        told = False
        while time.time() < deadline:
            code, info = await self.poll_once()
            if code == SUCCESS:
                cookies = {**dict(self._client.cookies), **info["cookies"]}
                save_cookies(cookies, info["refresh_token"])
                return load_cookies()
            if code == EXPIRED:
                return None
            if code == SCANNED and not told and on_scanned:
                told = True
                await on_scanned()
            await asyncio.sleep(2)
        return None


async def _main() -> int:
    login = QRLogin()
    try:
        QR_FILE.parent.mkdir(parents=True, exist_ok=True)
        QR_FILE.write_bytes(await login.start())
        print(f"二维码已保存到 {QR_FILE.resolve()}，请在三分钟内用 B 站 App 扫码并确认", flush=True)

        async def scanned() -> None:
            print("已扫码，请在手机上点确认", flush=True)

        cookies = await login.wait(on_scanned=scanned)
    finally:
        await login.close()
        QR_FILE.unlink(missing_ok=True)
    if not cookies:
        print("登录失败：二维码过期或超时，请重新运行", flush=True)
        return 1
    print(f"登录成功，用户 ID {cookies.get('DedeUserID')}，凭证已保存到 {COOKIE_FILE}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
