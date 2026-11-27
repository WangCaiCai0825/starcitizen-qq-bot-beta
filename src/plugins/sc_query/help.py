from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Message, MessageSegment

from scdata.brand import KOOK_ART, asset_uri, variant
from scdata.card_builder import _brand
from scdata.cards import render_help_card
from scdata.renderer import get_renderer

# (分组标题, [(指令, 说明), ...])
SECTIONS: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "查询",
        [
            (
                "/船 <船名>",
                "例如 /船 黑弯刀，直接收到战斗篇和系统篇两张完整资料卡。有背景资料时附在系统篇。"
                "概念船和 NPC 舰船各发一张专属卡。旧后缀「背景」「详细」已停用。",
            ),
            ("/物品 <名称>", "组件、武器、护甲卡片：详细属性、与同尺寸对比、购买地点、蓝图材料和解锁任务（也可以发 /蓝图 <名称>）"),
            ("/<类别> <名称>", "只在某一类里查，如 /舰炮 纷争、/护盾 完全格挡、/量子 Atlas"),
            ("/<类别> [分组]", "某一类的全部型号清单，如 /护盾、/舰炮 S3、/手持武器 狙击、/配件 瞄具、/头盔 重型"),
            ("/护盾 /发电机 /冷却器 /量子 /雷达 /舰炮 /导弹", "舰船组件，按尺寸 S0–S12 分组"),
            ("/手持武器 /配件", "手持武器按突击步枪 / 狙击步枪 / 手枪…分组；配件按瞄具 / 枪口 / 下挂 / 弹匣分组"),
            ("/头盔 /胸甲 /臂甲 /腿甲 /内衬 /背包", "护甲，按轻型 / 中型 / 重型分组；同款配色合并为一行"),
            ("/价格 <商品>", "价格卡片：最便宜的买入点、出价最高的卖出点、库存与更新时间"),
            ("/路线 <商品>", "利润最高的贸易路线：单位利润、利润率、可买数量"),
            ("/维克洛 [名称/分类]", "维克洛交换合约：分类清单，或某个合约要带的全部材料，例如 /维克洛 游隼、/维克洛 科力晶"),
            ("/玩家 <RSI 用户名>", "用官网 Handle 查公民档案、徽章和主舰队。官网暂时无法读取时，可从回复中打开该玩家的官网入口"),
            ("/舰队 [SID] [介绍]", "舰队卡片：横幅、人数、方向、简介；不写 SID 显示黑海岸驻斯坦顿分部；加「介绍」附完整介绍、历史、宣言、章程"),
            ("/状态", "RSI 服务器状态（各项服务正常 / 异常）"),
            ("/排障 <错误码>", "查看原因和处理图卡，例如 /排障 30000。同码多种情况时，按提示在命令末尾加序号。"),
            ("/版本　/众筹", "游戏数据版本、众筹总额"),
            ("/邀请奖励 [人数]　/礼宾 [美元]", "邀请奖励、礼宾奖励的全部档位；带上人数或累计消费，标出已达成和离下一档还差多少"),
            ("/节日 [名字]", "星际公民节日倒计时：航空航天博览会、光灯节、火红节……按北京时间算还有几天"),
            ("/ccu [起点船 目标船]", "官网现在在售（能升级过去）的船；带两艘船时算升级差价，例如 /ccu 300i 卡拉克"),
            ("/船厂 [名字]", "船厂（舰船制造商）：游戏里的介绍、旗下全部舰船按尺寸分组，带官网现价；不写名字列出全部船厂"),
            ("/wb", "官网实时 WB CCU：只列官网此刻真能买的 WB 升级（WB 价、省多少、库存），下面附同时在卖的整船 WB"),
            ("/wbccu", "只看实时 WB CCU（不附整船）"),
            ("/更新", "最新补丁说明（正式服 / 测试服版本）和 Comm-Link 新闻；有新的会自动推到群里，新补丁附中文总结和原文链接"),
            ("/补丁总结 [版本/测试服]", "补丁说明的中文翻译总结：测试重点、新内容、主要修复、已知问题，例如 /补丁总结、/补丁总结 5.0"),
            ("/机库", "行政机库现在开没开、指示灯、距离开放 / 关闭还有多久，接下来几次的开放时间"),
            ("/kook", "KOOK 语音服务器：服务器号、邀请链接和加入方法"),
        ],
    ),
    (
        "直接问（@守岸人 后直接说，不用打 /）",
        [
            ("黑弯刀在哪买", "回复舰船卡片（含官网价格、购买地点）"),
            ("复仇者在哪租", "回复舰船卡片（含租赁地点）"),
            ("砬兰石哪里卖", "只列出价最高的卖出点"),
            ("P4-AR多少钱", "回复物品卡片（含购买地点）"),
        ],
    ),
    (
        "舰队集结",
        [
            ("/集结 <类型> [人数] [时间] [说明]", "发起集结，例：/集结 采矿 3 今晚21:00 Daymar 缺打手；约了时间会在开始前 10 分钟 @ 所有队员"),
            ("/集结", "查看本群进行中的集结（列表卡片）"),
            ("/集结名单 [#集结编号]", "查看当前编号。1 号是队长，2 号起是正式队员，候补另排。"),
            ("/集结队长退出并移交 2", "队长把集结交给当前名单上的 2 号队员并退出。多个集结时用 /集结队长退出并移交 #12 2。"),
            ("/加入 [编号]　/退出 [编号]", "报名 / 取消报名；人满自动 @ 所有人，之后报名的进候补，有人退出自动转正"),
            ("/结束 [编号]", "现任队长或群管理可手动结束。已约时间的集结在约定开始时间 5 小时后自动解散，解散时不发群消息。未约时间的集结需手动结束。"),
        ],
    ),
]
TIPS = [
    "在群里先 @守岸人号舰载AI 再发指令（输入 / 会弹出指令面板）；名称支持中英文和模糊搜索，匹配到多个结果时 2 分钟内 @守岸人 回复序号即可",
    "集结类型：采矿 打捞 运货 护航 战斗 赏金 医疗 探索；群里只有一个集结时可以不写编号",
    "@守岸人 发 o7、30k、理赔、qt、电梯、寄了 会收到她的表情",
]

HELP_TEXT = "\n".join(
    [f"【{title}】\n" + "\n".join(f"{cmd}　{desc}" for cmd, desc in items) for title, items in SECTIONS] + TIPS
)

help_cmd = on_command("帮助", aliases={"菜单", "help"}, priority=10, block=True)
_cached: dict[str, bytes] = {}


async def help_image() -> Message | str:
    """帮助内容固定，只渲染一次。"""
    key = variant()
    if key not in _cached:
        try:
            brand = await _brand()
            if brand:
                brand["avatar"] = brand["avatar"] or asset_uri("persona-avatar.png", KOOK_ART)
                if brand["fleet"] and not brand["logo"]:
                    brand["logo"] = asset_uri("fleet-logo.png", KOOK_ART)
                if not brand["butterflies"]:
                    butterfly = asset_uri("butterfly-header.png", KOOK_ART)
                    if butterfly:
                        small = asset_uri("butterfly-signature.png", KOOK_ART) or butterfly
                        brand["butterflies"] = [butterfly, small, small]
            _cached[key] = await get_renderer().screenshot(render_help_card(SECTIONS, TIPS, brand))
        except Exception:
            logger.exception("帮助卡片渲染失败")
            return HELP_TEXT
    return Message(MessageSegment.image(_cached[key]))


@help_cmd.handle()
async def _help() -> None:
    await help_cmd.finish(await help_image())
