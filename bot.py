from pathlib import Path

import nonebot
from nonebot.adapters.onebot.v11 import Adapter as OneBotV11Adapter
from nonebot.adapters.qq import Adapter as QQAdapter
from nonebot.log import default_format, logger
from tzlocal import get_localzone_name

# 隐藏窗口运行时看不到控制台，日志同时写进 data/logs/bot.log（每 10 MB 换一个文件，保留 7 个）
Path("data/logs").mkdir(parents=True, exist_ok=True)
logger.add("data/logs/bot.log", level="INFO", format=default_format, rotation="10 MB", retention=7, encoding="utf-8")

# 定时任务按这台电脑的时区算：定时插件默认用北京时间，电脑在别的时区时早安会在晚上发出去
nonebot.init(apscheduler_config={"apscheduler.timezone": get_localzone_name()})

driver = nonebot.get_driver()
driver.register_adapter(OneBotV11Adapter)
# QQ 官方机器人（.env.dev 的 QQ_BOTS），和 NapCat 小号同时运行；没配置时不会连接
driver.register_adapter(QQAdapter)

nonebot.load_from_toml("pyproject.toml")

# 只收消息、不回复的群（比如只想让 NapCat 小号存聊天记录的群），填真实群号。
# 这些群的消息不交给任何插件处理；万一哪个插件还是要往这些群发东西，也在发出前拦下。
LISTEN_ONLY_GROUPS: set[int] = set()

from nonebot.adapters.onebot.v11 import Bot as OneBotV11Bot  # noqa: E402
from nonebot.exception import IgnoredException, MockApiException  # noqa: E402
from nonebot.message import event_preprocessor  # noqa: E402


@event_preprocessor
async def _listen_only(event) -> None:
    if getattr(event, "group_id", None) in LISTEN_ONLY_GROUPS:
        raise IgnoredException("只收消息的群")


@OneBotV11Bot.on_calling_api
async def _no_send(bot, api: str, data: dict) -> None:
    if data.get("group_id") in LISTEN_ONLY_GROUPS and api not in {"get_group_msg_history", "get_group_info",
                                                                   "get_group_member_list", "get_group_member_info"}:
        logger.info(f"拦下发往只收消息群 {data.get('group_id')} 的 {api}")
        raise MockApiException(result=None)

if __name__ == "__main__":
    nonebot.run()
