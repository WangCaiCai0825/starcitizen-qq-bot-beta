from nonebot import on_command
from nonebot.adapters import Message
from nonebot.params import CommandArg

from scdata import get_service
from scdata.card_builder import citizen_card, org_card
from scdata.sources.rsi_web import HANDLE_RE, SID_RE

from .cards import panel_image, say
from .common import guard

citizen_cmd = on_command("玩家", aliases={"公民", "查人"}, priority=10, block=True)
org_cmd = on_command("舰队", aliases={"组织"}, priority=10, block=True)

HANDLE_HINT = (
    "要填官网的用户名（Handle），也就是个人主页地址 /citizens/ 后面那一段，不是昵称。\n"
    "例：主页是 robertsspaceindustries.com/citizens/Blackshore-tuner，就发 /玩家 Blackshore-tuner"
)
# 「/舰队 SID 介绍」附上完整的介绍、历史、宣言和章程
_FULL_WORDS = ("介绍", "详细", "详情", "全部")


@citizen_cmd.handle()
async def _citizen(args: Message = CommandArg()) -> None:
    handle = args.extract_plain_text().strip()
    if not HANDLE_RE.match(handle):
        await citizen_cmd.finish(await say("think", "用法：/玩家 <RSI 用户名>", [HANDLE_HINT]))
    svc = get_service()
    citizen = await guard(citizen_cmd, svc.citizen(handle))
    if citizen is None:
        await citizen_cmd.finish(await say("cry", f"官网上没有找到用户名为「{handle}」的公民", [HANDLE_HINT]))
    await citizen_cmd.finish(await guard(citizen_cmd, panel_image(citizen_card(svc, citizen), f"玩家 {handle}")))


def _org_options(text: str) -> tuple[str, bool]:
    head, _, last = text.rpartition(" ")
    if head and last in _FULL_WORDS:
        return head.strip(), True
    return text, False


# /舰队 后面什么都不写时，展示本舰队并附一句欢迎加入
HOME_FLEET_SID = "125848202"
HOME_FLEET_WELCOME = "欢迎加入黑海岸驻斯坦顿分部！在 RSI 官网搜索舰队 SID 125848202 即可申请加入。"


@org_cmd.handle()
async def _org(args: Message = CommandArg()) -> None:
    text = args.extract_plain_text().strip()
    notice = None
    if not text or text in _FULL_WORDS:
        sid, full, notice = HOME_FLEET_SID, bool(text), HOME_FLEET_WELCOME
    else:
        sid, full = _org_options(text)
    if not SID_RE.match(sid):
        await org_cmd.finish(
            await say(
                "think",
                "用法：/舰队 <舰队 SID> [介绍]",
                ["SID 是官网舰队页地址 /orgs/ 后面那一段，例如 /舰队 QUQU", "末尾加「介绍」会附上完整的介绍、历史、宣言和章程"],
            )
        )
    svc = get_service()
    org = await guard(org_cmd, svc.org(sid))
    if org is None:
        await org_cmd.finish(
            await say("cry", f"官网上没有找到 SID 为「{sid.upper()}」的舰队", ["SID 是官网舰队页地址 /orgs/ 后面那一段"])
        )
    await org_cmd.finish(await guard(org_cmd, panel_image(org_card(svc, org, full, notice), f"舰队 {sid}")))
