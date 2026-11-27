from functools import partial

from scdata import get_service

from .cards import item_image, price_image, route_image, ship_image
from .common import lookup_command


ship_cmd = lookup_command(
    "船",
    {"舰船", "查船", "ship"},
    usage="用法：/船 <船名>\n输入中文名、英文名或昵称即可查看完整资料，例如 /船 黑弯刀",
    noun="舰船",
    find=lambda q: get_service().find_vehicles(q),
    reply=partial(ship_image, full=True),
    retired_suffixes=frozenset({"背景", "故事", "介绍", "详细", "详情", "全部", "detail"}),
)

item_cmd = lookup_command(
    "物品",
    {"查物品", "装备", "武器", "item", "蓝图", "制造", "合成"},
    usage="用法：/物品 <名称>，可查舰船组件、个人武器、护甲等\n例：/物品 M4A　/物品 P4-AR",
    noun="物品",
    find=lambda q: get_service().find_items(q),
    reply=item_image,
)

price_cmd = lookup_command(
    "价格",
    {"商品", "货物", "查价"},
    usage="用法：/价格 <商品名>，查买入卖出价格最好的地点\n例：/价格 艾格瑞金属　/价格 Laranite",
    noun="商品",
    find=lambda q: get_service().find_commodities(q),
    reply=price_image,
)

route_cmd = lookup_command(
    "路线",
    {"跑商", "贸易路线"},
    usage="用法：/路线 <商品名>，查该商品利润最高的贸易路线\n例：/路线 Laranite",
    noun="商品",
    find=lambda q: get_service().find_commodities(q),
    reply=route_image,
)
