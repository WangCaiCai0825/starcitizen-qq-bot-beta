"""官方 QQ 机器人的 /排障 指令。"""

import asyncio
from pathlib import Path

from nonebot import logger, on_command
from nonebot.adapters import Bot, Message
from nonebot.adapters.qq import Bot as QQBot
from nonebot.adapters.qq import MessageSegment
from nonebot.adapters.qq.exception import ActionFailed, ApiNotAvailable, NetworkError
from nonebot.params import CommandArg
from nonebot.rule import Rule

from scdata.troubleshooting import load_catalog

CARD_DIR = Path(__file__).resolve().parents[3] / "data" / "troubleshooting_cards"


async def _official(bot: Bot) -> bool:
    return isinstance(bot, QQBot)


troubleshoot_cmd = on_command("排障", rule=Rule(_official), priority=10, block=True)


@troubleshoot_cmd.handle()
async def _troubleshoot(args: Message = CommandArg()) -> None:
    try:
        catalog = await asyncio.to_thread(load_catalog)
        reply = catalog.resolve(args.extract_plain_text().strip())
    except (OSError, ValueError):
        logger.exception("排障资料库读取失败")
        await troubleshoot_cmd.send("暂时读不到排障资料库，请稍后重试。")
        return

    entry = reply.entry
    if entry is None:
        await troubleshoot_cmd.send(reply.text)
        return

    card = CARD_DIR / (entry["id"] + ".jpg")
    try:
        picture = await asyncio.to_thread(card.read_bytes)
        await troubleshoot_cmd.send(MessageSegment.file_image(picture))
    except (OSError, ActionFailed, ApiNotAvailable, NetworkError) as exc:
        logger.warning(f"排障卡片 {entry['id']} 发送失败 ({type(exc).__name__})")
        lines = [
            " / ".join(entry["codes"]) + " · " + entry["context"],
            entry["meaning"],
            entry["action"],
            entry.get("next"),
            entry["evidence"],
            reply.text,
        ]
        await troubleshoot_cmd.send("\n".join(line for line in lines if line))
        return

    if reply.text:
        await troubleshoot_cmd.send(reply.text)
