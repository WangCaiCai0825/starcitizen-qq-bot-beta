"""共同的观察器目录，供常驻服务和用户桌面登录程序读取。"""

import os
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
ENVIRONMENT = APP.parent / "SC-Environment"
PRIVATE = (APP / Path(os.getenv("SC_DASHBOARD_PROFILE_DIR") or "data/private/primary-dashboard").expanduser()).resolve()


def select_browser():
    if "PLAYWRIGHT_BROWSERS_PATH" in os.environ:
        return
    for bundled in (APP / ".playwright-browsers", ENVIRONMENT / "browsers"):
        if bundled.is_dir():
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(bundled)
            break
