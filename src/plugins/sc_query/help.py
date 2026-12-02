import hashlib

from nonebot import logger, on_command, on_message
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.adapters.qq import Bot as QQBot
from nonebot.adapters.qq import GroupAtMessageCreateEvent
from nonebot.rule import Rule

from scdata import get_service
from scdata.brand import variant
from scdata.card_builder import _brand, _generated_at
from scdata.cards import render_help_card
from scdata.renderer import get_renderer

# 群友帮助图与无法发图时的文字回复共用这份指令表。
SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    ("地点与空间站", [
        ("/查地点 <地名> [设施]", "看地点介绍、设施和资料来源。可直接问「弧光l1 有没有货运精炼」。"),
        ("/查地点 空间站", "列出全部空间站及任务设施。可按斯坦顿、派罗或尼克斯筛选，如 /查地点 尼克斯空间站。"),
        ("/查地点 派罗空间站 第2页", "翻页后，@测试版 回复本页序号选站。卡片分别列出货运中心、货运电梯、商品交易和矿石精炼。"),
        ("/地点 <地名或别称>", "快速查常用别称的中英文名和位置，如 /地点 A18。"),
    ]),
    ("任务、制造与采矿", [
        ("/查任务 <关键词>", "按任务、委托方或星系查合约。要找蓝图来源，可发 /查任务 蓝图 Omnisky III。"),
        ("/查声望 <阵营>", "查已收录的任务门槛和报酬，例如 /查声望 InterSec。"),
        ("/制造 <物品> [数量]", "按件数计算材料和用量，如 /制造 FR-66 3件。"),
        ("/品质预览 <物品> <各槽品质>", "例如 /品质预览 FR-66 500 500 1000。在制造卡后也可 @机器人 回复「控制器1000」调整一个槽位。"),
        ("/查矿 <矿名> [星系] [品质]", "如 /查矿 量子矿 斯坦顿 Q900，筛选已知品质范围可达目标的采点。"),
        ("/查地点 <地名> 矿产", "反查该地点的矿物、采集方式和已知品质，如 /查地点 戴玛尔 矿产。"),
    ]),
    ("舰船、装备与蓝图", [
        ("/船 <船名>", "查性能、武器、组件及购租地点。常规舰船发战斗篇和系统篇，概念船及 NPC 舰船发专属卡。"),
        ("/船厂 [名称]", "列出制造商，或查指定船厂旗下的舰船和官网售价。"),
        ("/物品 <名称>　/蓝图 <名称>", "查组件、武器和护甲的属性、购买地点及已收录的制造材料。"),
        ("/清单 <类别> [分组]", "如 /清单 护盾 S2。也可直接发 /舰炮 S3、/配件 瞄具、/手持武器 狙击。"),
        ("/护盾　/发电机　/冷却器　/量子　/雷达　/舰炮　/导弹", "直接查看该类清单，命令后加型号可查单件，如 /量子 Atlas。"),
        ("/护甲", "按部位选 /头盔、/胸甲、/臂甲、/腿甲、/内衬 或 /背包，如 /头盔 重型。"),
        ("/维克洛 [名称或分类]", "查看交换合约及所需材料，如 /维克洛 游隼。"),
    ]),
    ("交易与商城", [
        ("/价格 <商品>　/路线 <商品>", "查最佳买卖点、报价和库存，或比较贸易路线的单位利润。"),
        ("/wb　/wbccu", "/wb 看在售 Warbond 整船及升级，/wbccu 单查折扣升级。"),
        ("/ccu [起点船 目标船]", "查在售升级目标，或计算两艘船之间的升级差价。"),
        ("/邀请奖励 [人数]　/礼宾 [美元]", "看奖励档位。填入邀请人数或累计消费，可查距下一档还差多少。"),
    ]),
    ("版本、新闻与排障", [
        ("/更新　/官网新闻", "查看近期补丁和官网新闻，或读最新官网文章的中文要点与原文。"),
        ("/更新 资料", "分别查看 LIVE、PTU 在本机和 SCMDB 网页上的资料版本。"),
        ("/补丁总结 [版本或测试服]", "查看更新要点和原文，可指定版本或测试服。"),
        ("/状态　/版本　/众筹", "分别查看 RSI 服务状态、游戏版本和众筹总额。"),
        ("/排障 <错误码>", "如 /排障 30000。看错误原因和处理步骤，同码有多种情况时按提示补序号。"),
        ("/节日 [名称]　/机库", "查节日倒计时，或查行政机库开放状态与下一次开关时间。"),
    ]),
    ("公民、舰队与组队语音", [
        ("/玩家 <RSI 用户名>", "用官网 Handle 查公民档案。官网受限时，回复中提供档案入口。"),
        ("/舰队 [SID] [介绍]", "查舰队档案。省略 SID 查看默认舰队，加「介绍」查看历史、宣言与章程。"),
        ("/kook", "查看本群 KOOK 语音服务器号和加入方法。"),
    ]),
    ("舰队集结 · 已绑定群", [
        ("/集结 <类型> [人数] [时间] [说明]", "如 /集结 采矿 3 今晚21:00 Daymar。只发 /集结 查看本群进行中的队伍。"),
        ("/加入 [编号]　/退出 [编号]", "报名或退出。满员后进入候补，有空位时按顺序转正。"),
        ("/集结名单 [#集结编号]", "查看队员序号，1 号是队长。群内只有一个集结时可省略集结编号。"),
        ("/集结队长退出并移交 2", "队长退出并交给名单上的 2 号队员。有多个集结时用 /集结队长退出并移交 #12 2。"),
        ("/结束 [编号]", "现任队长或群管理可结束集结。有约定时间的队伍提前 10 分钟提醒，开始 5 小时后静默解散。"),
    ]),
]
TIPS = [
    "也可 @测试版 直接问「黑弯刀在哪买」「复仇者在哪租」「砬兰石哪里卖」或「P4-AR多少钱」。",
    "出现多个匹配结果时，在 2 分钟内 @测试版 回复序号。发 /帮助、/菜单 或 /help 可再次打开本图。",
    "已订阅的群会收到补丁、Spectrum 测试频道每日公告、官网新闻和 WB 商店变动。启用主备的群由 Beta 在主机器人离线时接替进退群通知。",
    "每月另推送 RSI 订阅赠品和各档体验船；有 Imperator 新载具七天体验时也会播报。",
    "@测试版 发 o7、理赔或电梯等关键词，可收到对应的回应。",
]

HELP_TEXT = "\n".join(
    [f"【{title}】\n" + "\n".join(f"{cmd}　{desc}" for cmd, desc in items) for title, items in SECTIONS] + TIPS
)

help_cmd = on_command("帮助", aliases={"菜单", "help"}, priority=10, block=True)


async def help_image() -> Message | str:
    """按当前指令、版面和署名生成一张图，各群类型只保留最新版。"""
    try:
        svc = get_service()
        brand = await _brand(svc, local_only=True)
        html = render_help_card(SECTIONS, TIPS, brand)
        revision = hashlib.sha256(html.encode()).hexdigest().encode("ascii")

        async def render() -> list[bytes]:
            dated = render_help_card(SECTIONS, TIPS, brand, generated_at=_generated_at())
            return [await get_renderer().screenshot(dated)]

        key = "help_" + svc.settings.card_theme + variant()
        pages = await svc.card_cache.get_or_create(key, render, content_revision=revision)
        return Message(MessageSegment.image(pages[0]))
    except Exception:
        logger.exception("帮助卡片生成失败")
        return HELP_TEXT


@help_cmd.handle()
async def _help() -> None:
    await help_cmd.finish(await help_image())


async def _is_bare_group_mention(bot: QQBot, event: GroupAtMessageCreateEvent) -> bool:
    if not event.is_tome() or event.author.bot or event.attachments or event.msg_elements:
        return False
    if any(m.scope != "single" or not m.is_you for m in event.mentions or []):
        return False
    for seg in event.get_message():
        if seg.is_text() and not seg.data["text"].strip():
            continue
        if seg.type == "mention_user" and (seg.data.get("is_bot") or seg.data["user_id"] == bot.self_info.id):
            continue
        return False
    return True


bare_mention = on_message(rule=Rule(_is_bare_group_mention), priority=15, block=True)


@bare_mention.handle()
async def _bare_mention() -> None:
    await bare_mention.finish("我在。发 /帮助 查看指令，或发 /船 黑弯刀 查询舰船。")
