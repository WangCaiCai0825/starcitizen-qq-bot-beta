from nonebot import require
from nonebot.plugin import PluginMetadata

require("sc_core")

from . import catalog, hangar, help, lookups, natural, news, place_lookup, rewards, rsi, status, troubleshooting, wikelo  # noqa: E402, F401
from . import mission_lookup, mining_lookup  # noqa: E402, F401
from .config import Config  # noqa: E402
from .help import HELP_TEXT  # noqa: E402

__plugin_meta__ = PluginMetadata(
    name="星际公民查询",
    description="舰船、物品、商品价格、贸易路线、服务器状态、玩家与舰队查询",
    usage=HELP_TEXT,
    config=Config,
)
