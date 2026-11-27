"""守岸人号舰载AI（测试版）的官方 QQ 沙箱入口。"""

import argparse
import os
from pathlib import Path

import nonebot
from nonebot.adapters.qq import Adapter
from nonebot.log import default_format, logger
from tzlocal import get_localzone_name


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="离线检查适配器和插件加载")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent
    os.chdir(root)
    if not args.check:
        Path("data/logs").mkdir(parents=True, exist_ok=True)
        logger.add("data/logs/bot.log", level="INFO", format=default_format,
                   rotation="10 MB", retention=7, encoding="utf-8", diagnose=False)
    nonebot.init(
        _env_file=root / ".env.dev",
        driver="~fastapi+~httpx+~websockets",
        qq_api_base="https://sandbox.api.sgroup.qq.com/",
        qq_auth_base="https://bots.qq.com/app/getAppAccessToken",
        apscheduler_config={"apscheduler.timezone": get_localzone_name()},
    )
    nonebot.get_driver().register_adapter(Adapter)
    expected = {"nonebot_plugin_apscheduler", "sc_core", "sc_query", "sc_fleet", "sc_social"}
    loaded = {plugin.name for plugin in nonebot.load_from_toml("pyproject.toml")}
    missing = expected - loaded
    if missing:
        raise SystemExit("插件加载失败：" + "、".join(sorted(missing)))
    if args.check:
        print("官方 QQ 沙箱插件检查通过。")
        return
    accounts = nonebot.get_adapter(Adapter).qq_config.qq_bots
    if not accounts or any(not bot.id.isdecimal() or not bot.secret.strip() or
                           bot.secret.strip() == "YOUR_APP_SECRET" for bot in accounts):
        raise SystemExit("请先将 .env.example 复制为 .env.dev，填写 QQ_BOTS 中的 AppID 和 AppSecret。")
    nonebot.run()


if __name__ == "__main__":
    main()
