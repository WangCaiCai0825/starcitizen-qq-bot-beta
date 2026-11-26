"""行政机库开关时间（/机库），以及舰团长私聊校准（/机库校准）。NapCat 小号和官方机器人都能用。"""

from datetime import datetime

from nonebot import get_plugin_config, on_command
from nonebot.adapters import Event
from nonebot.adapters import Message as BaseMessage
from nonebot.params import CommandArg
from nonebot.rule import Rule
from pydantic import BaseModel

from scdata.beacons import TZ, parse_start, when_text
from scdata.card_builder import exec_hangar_card
from scdata.exec_hangar import save_anchor

from .cards import panel_image


class _Owner(BaseModel):
    sc_companion_owner: int = 0


owner = get_plugin_config(_Owner).sc_companion_owner
hangar_cmd = on_command("机库", aliases={"行政机库", "行政", "机库时间", "exec"}, priority=10, block=True)


async def _is_owner(event: Event) -> bool:
    from src.plugins.sc_core import who

    return bool(owner) and who.user_id(event) == str(owner)


calibrate_cmd = on_command("机库校准", rule=Rule(_is_owner), priority=5, block=True)

from src.plugins.sc_core import keep_on_napcat  # noqa: E402

keep_on_napcat(calibrate_cmd)  # 舰团长私聊小号校准


@hangar_cmd.handle()
async def _hangar() -> None:
    await hangar_cmd.finish(await panel_image(exec_hangar_card(), "行政机库"))


@calibrate_cmd.handle()
async def _calibrate(args: BaseMessage = CommandArg()) -> None:
    """/机库校准：机库刚开放的这一刻发；/机库校准 21:30：告诉它某次开放的时间（北京时间）。"""
    text = args.extract_plain_text().strip()
    if text:
        ts, _ = parse_start(text)
        if ts is None:
            await calibrate_cmd.finish("没看懂时间，可以写 21:30、今天14:05，或者不写时间（表示机库刚刚开放）")
        # parse_start 会把已经过去的钟点算到明天；校准用的是刚观察到的开放，挪回今天
        when = datetime.fromtimestamp(ts, TZ)
        if when > datetime.now(TZ):
            when = datetime.fromtimestamp(ts - 86400, TZ)
    else:
        when = datetime.now(TZ)
    save_anchor(when)
    await calibrate_cmd.finish(f"已按 {when_text(when.timestamp())} 开放重新对时，/机库 现在按这个时间推算")
