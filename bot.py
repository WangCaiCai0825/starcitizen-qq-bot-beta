"""守岸人号舰载AI（测试版）的官方 QQ 机器人入口。"""

import argparse
import os
from pathlib import Path

import nonebot
from nonebot.log import default_format, logger
from tzlocal import get_localzone_name

from src.qq_gateway import RecoveringQQAdapter


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="离线检查适配器和插件加载")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent
    os.chdir(root)
    os.environ.setdefault("NO_PROXY", "*")
    if not args.check:
        Path("data/logs").mkdir(parents=True, exist_ok=True)
        logger.add("data/logs/bot.log", level="INFO", format=default_format,
                   rotation="10 MB", retention=7, encoding="utf-8", diagnose=False)
    nonebot.init(
        _env_file=root / ".env.dev",
        driver="~fastapi+~httpx+~websockets",
        qq_api_base="https://api.bot.qq.com/",
        qq_auth_base="https://bots.qq.com/app/getAppAccessToken",
        apscheduler_config={"apscheduler.timezone": get_localzone_name()},
    )
    driver = nonebot.get_driver()
    model_dir = getattr(driver.config, "sc_news_translation_dir", None) or root / "tools" / "news-translation"
    os.environ.setdefault("SC_NEWS_TRANSLATION_DIR", str(Path(model_dir).resolve()))
    driver.register_adapter(RecoveringQQAdapter)
    plugins = ["nonebot_plugin_apscheduler", *(
        "src.plugins." + folder.name for folder in sorted((root / "src/plugins").iterdir())
        if (folder / "__init__.py").is_file()
    )]
    loaded = {plugin.module_name for plugin in nonebot.load_all_plugins(plugins, [])}
    missing = set(plugins) - loaded
    if missing:
        raise SystemExit("插件加载失败：" + "、".join(sorted(missing)))
    if args.check:
        print("官方 QQ 连接和插件配置检查通过：" + "、".join(sorted(loaded)))
        return
    accounts = nonebot.get_adapter(RecoveringQQAdapter).qq_config.qq_bots
    if not accounts or any(not bot.id.isdecimal() or not bot.secret.strip() or
                           bot.secret.strip() == "YOUR_APP_SECRET" for bot in accounts):
        raise SystemExit("请先将 .env.example 复制为 .env.dev，填写 QQ_BOTS 中的 AppID 和 AppSecret。")
    nonebot.run()


if __name__ == "__main__":
    main()
