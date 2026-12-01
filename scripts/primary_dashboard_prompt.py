"""在已登录的 Windows 桌面上检查一次正式版状态监控的登录请求。"""

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
import time

APP = Path(__file__).resolve().parents[1]
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))
from scripts.dashboard_paths import PRIVATE
MAX_AGE = 120
REMIND_AFTER = 3600


def _record(path):
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def _timestamp(value):
    return type(value) in (int, float) and 0 < value < math.inf


def pending_event(directory, now):
    request = _record(directory / "login-required.json")
    first, seen = request.get("required_since"), request.get("observed_at")
    if not (_timestamp(first) and _timestamp(seen) and first <= seen and 0 <= now - seen <= MAX_AGE):
        return None
    previous = _record(directory / "login-prompted.json")
    last = previous.get("prompted_at")
    if previous.get("required_since") == first and _timestamp(last) and now - last < REMIND_AFTER:
        return None
    return first


def _remember(directory, event, when):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump({"required_since": event, "prompted_at": when}, stream)
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        tmp.replace(directory / "login-prompted.json")
    finally:
        tmp.unlink(missing_ok=True)


async def _open_login():
    # 健康时只用标准库读取小文件，不启动 Chromium，也不加载机器人的插件。
    from scdata.primary_dashboard import BrowserError, ProfileInUse, login

    try:
        return await login()
    except ProfileInUse:
        return None
    except BrowserError:
        # 已打开的窗口被用户关闭时，Playwright 也可能通过异常结束。
        return False


async def check_once(directory, *, check_only=False):
    event = pending_event(directory, time.time())
    if event is None or check_only:
        return "pending" if event is not None else "idle"
    # 同一个专用 profile 每 22 秒被后台占用一次；等待当前观察结束并重新核对标记。
    for _ in range(15):
        if pending_event(directory, time.time()) != event:
            return "idle"
        result = await _open_login()
        if result is not None:
            _remember(directory, event, time.time())
            return "verified" if result else "dismissed"
        await asyncio.sleep(2)
    return "busy"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只读检查是否需要桌面登录")
    args = parser.parse_args()
    # pythonw 没有控制台；现有交互登录流程会打印提示，由浏览器承载实际交互。
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    status = asyncio.run(check_once(PRIVATE, check_only=args.check))
    if args.check:
        print(status)


if __name__ == "__main__":
    main()
