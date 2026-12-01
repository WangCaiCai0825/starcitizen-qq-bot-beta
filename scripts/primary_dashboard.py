"""运行正式版状态观察器；--login 用独立窗口首次登录或更新专用会话。"""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scdata.primary_dashboard import ProfileInUse, login, run_monitor


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--login", action="store_true", help="用专用浏览器登录 QQ 开放平台")
    args = parser.parse_args()
    try:
        if args.login:
            sys.exit(0 if asyncio.run(login()) else 1)
        asyncio.run(run_monitor())
    except ProfileInUse as exc:
        sys.exit(f"{exc}，请稍后重试。")
