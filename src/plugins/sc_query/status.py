from nonebot import on_command

from scdata import get_service
from scdata.card_builder import funding_card, status_card, versions_card

from .cards import panel_image, say
from .common import guard

status_cmd = on_command("状态", aliases={"服务器", "服务器状态"}, priority=10, block=True)
funding_cmd = on_command("众筹", priority=10, block=True)
version_cmd = on_command("版本", aliases={"游戏版本"}, priority=10, block=True)


@status_cmd.handle()
async def _status() -> None:
    status = await guard(status_cmd, get_service().server_status())
    await status_cmd.finish(await panel_image(status_card(status), "服务器状态"))


@funding_cmd.handle()
async def _funding() -> None:
    stats = await guard(funding_cmd, get_service().funding())
    if not stats:
        await funding_cmd.finish(await say("shock", "暂时拿不到众筹数据", ["请稍后再试"]))
    await funding_cmd.finish(await panel_image(funding_card(stats), "众筹"))


@version_cmd.handle()
async def _version() -> None:
    versions = await guard(version_cmd, get_service().game_versions())
    if not versions:
        await version_cmd.finish(await say("shock", "暂时拿不到版本数据", ["请稍后再试"]))
    await version_cmd.finish(await panel_image(versions_card(versions), "游戏版本"))
