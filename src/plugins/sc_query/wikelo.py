"""/维克洛：维克洛（Wikelo）的交换合约清单和单个合约需要的材料。"""

from nonebot import logger, on_command
from nonebot.adapters import Event, Message
from nonebot.adapters.onebot.v11 import Message as V11Message
from nonebot.adapters.onebot.v11 import MessageSegment
from nonebot.params import CommandArg

from scdata import DataSourceError, get_service
from scdata.card_builder import wikelo_contracts, wikelo_detail_card, wikelo_list_cards
from scdata.wikelo import Contract, category_of, search

from .cards import RENDER_FAILED, say
from .common import _finish_all, guard, offer

wikelo_cmd = on_command("维克洛", aliases={"维克罗", "wikelo", "Wikelo", "维克洛商行"}, priority=10, block=True)


async def _detail(contract: Contract) -> V11Message | str:
    try:
        return V11Message(MessageSegment.image(await wikelo_detail_card(contract)))
    except Exception:
        logger.exception(f"维克洛合约卡片渲染失败：{contract.title_en}")
        return RENDER_FAILED


@wikelo_cmd.handle()
async def _wikelo(event: Event, args: Message = CommandArg()) -> None:
    text = args.extract_plain_text().strip()
    svc = get_service()
    category = category_of(text) if text else None
    if not text or category:
        try:
            pages = await wikelo_list_cards(svc, category)
        except DataSourceError as e:
            pages = None
            error = await say("shock", "查询失败了", [f"{e}，请稍后再试"])
        except Exception:
            logger.exception("维克洛清单渲染失败")
            pages, error = None, RENDER_FAILED
        if pages is None:
            await wikelo_cmd.finish(error)
        if not pages:
            await wikelo_cmd.finish(await say("shock", "暂时拿不到维克洛的合约数据", ["请稍后再试"]))
        await _finish_all(wikelo_cmd, [V11Message(MessageSegment.image(p)) for p in pages],
                          "可以按分类看：/维克洛 飞船、/维克洛 武器、/维克洛 护甲、/维克洛 其他")
    contracts = await guard(wikelo_cmd, wikelo_contracts(svc))
    matches = search(contracts, text)
    if not matches:
        await wikelo_cmd.finish(
            await say(
                "cry",
                f"没有找到与「{text}」相关的维克洛合约",
                ["可以按奖励名、合约名或需要的材料搜，例如 /维克洛 游隼、/维克洛 科力晶", "发 /维克洛 飞船 / 武器 / 护甲 / 其他 看分类清单"],
            )
        )
    await offer(wikelo_cmd, event, f"找到多个与「{text}」相关的维克洛合约：", matches, _detail)
