from nonebot import logger, on_command
from nonebot.adapters import Event
from nonebot.adapters import Message as BaseMessage
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.matcher import Matcher
from nonebot.params import CommandArg

from scdata import get_service
from scdata.card_builder import catalog_cards
from scdata.catalog import (
    ARMOR_PARTS,
    CATEGORIES,
    MAX_ROWS,
    Category,
    Group,
    catalog_entries,
    category_names,
    group_summary,
    parse_request,
)

from .cards import RENDER_FAILED, item_image, say
from .common import fit_replies, guard, offer

USAGE = (
    f"用法：/清单 <类别> [分组]\n类别：{category_names()}\n"
    "组件按尺寸分组，手持武器按类型分组，配件按瞄具 / 枪口 / 下挂 / 弹匣分组，护甲和背包按轻中重分组\n"
    "例：/清单 护盾 S2　/清单 手持武器 狙击　/清单 配件 瞄具　/清单 头盔 重型"
)


async def send_catalog(matcher: type[Matcher], category: Category, group: Group | None) -> None:
    svc = get_service()
    loc = await svc.localization()
    items = await guard(matcher, svc.items_of_type(category.item_type))
    entries = catalog_entries(category, items, loc.zh_for_en, group)
    if not entries:
        where = f"{group.label}的" if group else ""
        await matcher.finish(await say("cry", f"没有找到{where}{category.name}", [f"发 /{category.name} 可以看全部清单"]))
    if group is None and len(entries) > MAX_ROWS:
        first = entries[0].group
        await matcher.finish(
            f"{category.name}一共 {len(entries)} 种，太多了：{group_summary(entries)}\n"
            f"请加上分组，例如 /{category.name} {first.label}"
        )
    try:
        pictures = await catalog_cards(svc, category, group)
    except Exception:
        logger.exception(f"清单渲染失败：{category.name} {group}")
        await matcher.finish(RENDER_FAILED)
    hint = f"可以加上分组只看一部分，例如 /{category.name} {entries[0].group.label}" if group is None and entries[0].group else ""
    parts = fit_replies([Message(MessageSegment.image(p)) for p in pictures], hint)
    for number, part in enumerate(parts, 1):
        try:
            await matcher.send(part)
        except Exception as e:
            # QQ 偶尔上传超时，一张失败不影响后面几张
            logger.warning(f"清单第 {number}/{len(parts)} 张发送失败：{e}")
    await matcher.finish()


catalog_cmd = on_command("清单", aliases={"列表", "全部", "列出"}, priority=10, block=True)


@catalog_cmd.handle()
async def _catalog(args: BaseMessage = CommandArg()) -> None:
    request = parse_request(args.extract_plain_text().strip())
    if request is None:
        await catalog_cmd.finish(USAGE)
    await send_catalog(catalog_cmd, request.category, request.group)


# 类别名本身也是指令：「/舰炮 纷争」查单件，「/舰炮 S3」「/舰炮」看清单。
# 「武器」已经是 /物品 的别名，不重复注册
_TAKEN = {"武器"}


def _register(category: Category) -> type[Matcher]:
    names = [n for n in (category.name, *category.aliases) if n not in _TAKEN]
    matcher = on_command(names[0], aliases=set(names[1:]), priority=10, block=True)

    @matcher.handle()
    async def _lookup(event: Event, args: BaseMessage = CommandArg()) -> None:
        text = args.extract_plain_text().strip()
        if not text:
            await send_catalog(matcher, category, None)
        if (group := category.grouping.match(text)) is not None:
            await send_catalog(matcher, category, group)
        matches = await guard(matcher, get_service().find_items_of_type(text, category.item_type))
        if not matches:
            await matcher.finish(
                await say("cry", f"没有找到与「{text}」相关的{category.name}", [f"发 /{category.name} 可以看全部清单"])
            )
        await offer(matcher, event, f"找到多个与「{text}」相关的{category.name}：", matches, item_image)

    return matcher


category_cmds = {c.item_type: _register(c) for c in CATEGORIES}


# 「护甲」不是单一类别，提示按部位查
armor_cmd = on_command("护甲", aliases={"盔甲", "armor"}, priority=10, block=True)


@armor_cmd.handle()
async def _armor() -> None:
    parts = "　".join(f"/{c.name}" for c in ARMOR_PARTS)
    await armor_cmd.finish(f"护甲按部位查：{parts}\n可以加轻型 / 中型 / 重型，例如 /头盔 重型；也可以查单件，例如 /胸甲 ADP")
