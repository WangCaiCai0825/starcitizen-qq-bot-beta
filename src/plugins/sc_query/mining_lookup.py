from nonebot import logger, on_command
from nonebot.adapters import Message as BaseMessage
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.params import CommandArg

from scdata import DataSourceError, get_service
from scdata.card_builder import _kook_panel
from scdata.mining_lookup import mining_result, parse_query


async def mining_card(text: str, *, by_place: bool = False):
    from scdata.production_data import load_catalog

    try:
        query = parse_query(text, by_place=by_place)
        svc = get_service()
        catalog = load_catalog(svc, query.channel)
        loc = None
        if catalog:
            try:
                loc = await svc.localization()
            except DataSourceError:
                pass
        result = mining_result(catalog, query, by_place=by_place, localization=loc)
    except ValueError as exc:
        return str(exc)
    if isinstance(result, str):
        return result
    try:
        return Message(MessageSegment.image(await _kook_panel(result)))
    except Exception as exc:
        logger.warning("矿产卡片渲染失败，转为文字回复（{}）", type(exc).__name__)
        lines = [result["title"], result["subtitle"], result["caption"]]
        for section in result["sections"]:
            lines.extend(section["paragraphs"])
        return "\n".join(filter(None, [*lines, result["source"]]))


mining_cmd = on_command("查矿", priority=10, block=True)


@mining_cmd.handle()
async def _mining(args: BaseMessage = CommandArg()) -> None:
    await mining_cmd.finish(await mining_card(args.extract_plain_text()))
