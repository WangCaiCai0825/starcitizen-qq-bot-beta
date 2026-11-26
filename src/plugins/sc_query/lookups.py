from scdata import get_service

from .cards import item_image, price_image, route_image, ship_image
from .common import lookup_command


_STORY_WORDS = ("背景", "故事", "介绍")
_DETAIL_WORDS = ("详细", "详情", "全部", "detail")


def _ship_options(query: str) -> tuple[str, dict[str, bool]]:
    """「黑弯刀 背景」→ 加背景介绍；「黑弯刀 详细」→ 详细资料（两张图）；两个可以一起写，顺序不限。"""
    options: dict[str, bool] = {}
    while True:
        head, _, last = query.rpartition(" ")
        if not head:
            return query, options
        if last in _STORY_WORDS:
            options["story"] = True
        elif last.casefold() in _DETAIL_WORDS:
            options["detail"] = True
        else:
            return query, options
        query = head.strip()


ship_cmd = lookup_command(
    "船",
    {"舰船", "查船", "ship"},
    usage=(
        "用法：/船 <船名> [详细] [背景]，中英文都行\n"
        "末尾加「详细」看详细资料（两张图），加「背景」附上舰船背景介绍\n"
        "例：/船 黑弯刀　/船 890 详细　/船 Carrack 背景"
    ),
    noun="舰船",
    find=lambda q: get_service().find_vehicles(q),
    reply=ship_image,
    options=_ship_options,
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
