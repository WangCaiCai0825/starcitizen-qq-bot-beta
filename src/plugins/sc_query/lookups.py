from functools import partial

from nonebot import on_command
from nonebot.adapters import Event, Message
from nonebot.matcher import Matcher
from nonebot.params import Command, CommandArg

from scdata import get_service
from scdata.places import find_place
from scdata.ship_modules import module_query_ship

from .cards import item_image, price_image, route_image, ship_image
from .common import lookup_command, send_lookup
from .craft_preview import craft_lookup


async def send_module_ship(matcher, event: Event, ship: str) -> None:
    await send_lookup(matcher, event, ship, "舰船", get_service().find_vehicles, partial(ship_image, full=True))


async def _item_module_query(
    event: Event, matcher: Matcher, command: tuple[str, ...] = Command(), args: Message = CommandArg(),
) -> None:
    if command in {("物品",), ("查物品",), ("item",)}:
        if ship := module_query_ship(args.extract_plain_text().strip()):
            await send_module_ship(matcher, event, ship)


ship_cmd = lookup_command(
    "船",
    {"舰船", "查船", "ship"},
    usage="用法：/船 <船名>\n输入中文名、英文名或昵称即可查看完整资料，例如 /船 黑弯刀",
    noun="舰船",
    find=lambda q: get_service().find_vehicles(module_query_ship(q) or q),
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
    handlers=[_item_module_query, craft_lookup],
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

place_cmd = on_command("地点", priority=10, block=True)


@place_cmd.handle()
async def _place(args: Message = CommandArg()) -> None:
    query = args.extract_plain_text().strip()
    if not query:
        await place_cmd.finish("用法：/地点 <地名或别称>，例如 /地点 奥利森、/地点 A18")
    place = find_place(query)
    if place is None:
        await place_cmd.finish("没有收录这个地点名称，请试试完整的中文名或英文名。")
    await place_cmd.finish(f"{place.zh}（{place.en}）\n{place.location}")
