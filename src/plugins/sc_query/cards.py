"""把查询结果渲染成图片消息（图片当天缓存，见 scdata.card_builder）。"""

from collections.abc import Awaitable

from nonebot import logger
from nonebot.adapters.onebot.v11 import Message, MessageSegment

from scdata import CommodityRef, DataSourceError, ItemRef, VehicleRef, get_service
from scdata.card_builder import item_card, prices_card, routes_card, say_card, ship_card, ship_detail_cards

RENDER_FAILED = "图片生成失败，请稍后再试"


async def ship_image(ref: VehicleRef, story: bool = False, detail: bool = False) -> Message | str | list[Message]:
    if detail and not ref.concept:
        try:
            pages = await ship_detail_cards(get_service(), ref, story)
        except Exception:
            logger.exception(f"舰船详细卡片渲染失败：{ref.slug}")
            return RENDER_FAILED
        if pages:
            return [Message(MessageSegment.image(p)) for p in pages]
    try:
        picture = await ship_card(get_service(), ref, story)
    except Exception:
        logger.exception(f"舰船卡片渲染失败：{ref.slug}")
        return RENDER_FAILED
    if picture is None:
        return f"Wiki 上暂时没有「{ref.label}」的详细数据"
    return Message(MessageSegment.image(picture))


async def item_image(ref: ItemRef) -> Message | str:
    try:
        picture = await item_card(get_service(), ref)
    except Exception:
        logger.exception(f"物品卡片渲染失败：{ref.en}")
        return RENDER_FAILED
    if picture is None:
        return f"Wiki 上暂时没有「{ref.label}」的详细数据"
    return Message(MessageSegment.image(picture))


async def panel_image(render: Awaitable[bytes], what: str) -> Message | str:
    """实时信息卡片（玩家、舰队、状态、价格……）。数据源出错时把异常抛给 guard 回复错误信息。"""
    try:
        return Message(MessageSegment.image(await render))
    except DataSourceError:
        raise
    except Exception:
        logger.exception(f"{what}卡片渲染失败")
        return RENDER_FAILED


async def price_image(ref: CommodityRef, sides: tuple[str, ...] = ("buy", "sell")) -> Message | str:
    return await panel_image(prices_card(get_service(), ref, sides), f"商品价格 {ref.name}")


async def route_image(ref: CommodityRef) -> Message | str:
    return await panel_image(routes_card(get_service(), ref), f"贸易路线 {ref.name}")


async def say(
    mood: str,
    title: str,
    lines: list[str] | None = None,
    *,
    items: list[str] | None = None,
    hint: str | None = None,
    fallback: str | None = None,
) -> Message | str:
    """守岸人表情回复卡片；画不出来时退回文字（fallback，默认把标题和各行拼起来）。"""
    try:
        return Message(MessageSegment.image(await say_card(mood, title, lines, items, hint)))
    except Exception:
        logger.exception(f"表情回复卡片渲染失败：{title}")
        return fallback or "\n".join([title, *(lines or []), *(f"{i}. {x}" for i, x in enumerate(items or [], 1))])
