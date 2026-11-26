"""邀请奖励 / 礼宾奖励查询（data/sc_rewards.yaml）和节日倒计时（data/sc_festivals.yaml）。NapCat 小号和官方机器人都能用。"""

import re

from nonebot import on_command
from nonebot.adapters import Message as BaseMessage
from nonebot.params import CommandArg

from scdata.card_builder import concierge_card, festivals_card, referral_card

from .cards import panel_image

referral_cmd = on_command("邀请奖励", aliases={"邀请", "推荐奖励", "招募奖励", "推荐码"}, priority=10, block=True)
festival_cmd = on_command("节日", aliases={"节日倒计时", "倒计时", "活动倒计时", "活动"}, priority=10, block=True)
concierge_cmd = on_command("礼宾", aliases={"礼宾奖励", "礼宾俱乐部", "主席俱乐部", "礼宾等级"}, priority=10, block=True)


def number(text: str) -> float | None:
    """「12」「12人」「$3,000」「3000刀」「1.5k」→ 数字；没写数字返回 None。"""
    text = text.replace(",", "").replace("，", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*([kK千wW万])?", text)
    if not m:
        return None
    value = float(m.group(1))
    unit = (m.group(2) or "").lower()
    return value * (1000 if unit in ("k", "千") else 10000 if unit in ("w", "万") else 1)


@referral_cmd.handle()
async def _referral(args: BaseMessage = CommandArg()) -> None:
    n = number(args.extract_plain_text())
    await referral_cmd.finish(await panel_image(referral_card(int(n) if n is not None else None), "邀请奖励"))


@concierge_cmd.handle()
async def _concierge(args: BaseMessage = CommandArg()) -> None:
    await concierge_cmd.finish(await panel_image(concierge_card(number(args.extract_plain_text())), "礼宾奖励"))


@festival_cmd.handle()
async def _festival(args: BaseMessage = CommandArg()) -> None:
    await festival_cmd.finish(await panel_image(festivals_card(args.extract_plain_text().strip()), "节日倒计时"))
