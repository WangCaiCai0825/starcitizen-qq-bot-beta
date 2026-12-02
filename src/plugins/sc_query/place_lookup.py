"""查询地点档案，可在同一条指令中指定要核对的设施。"""

import re

from nonebot import logger, on_command
from nonebot.adapters import Event, Message as BaseMessage
from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.params import CommandArg

from scdata import get_service
from scdata.card_builder import _kook_panel
from scdata.place_lookup import describe_place, search_places
from scdata.mining_lookup import extract_place_query
from scdata.space_stations import STATION_STATUS_ZH
from .common import guard, offer_choices
from .mining_lookup import mining_card
from .news import _send_presented


USAGE = ("发送 /查地点 地名 查看介绍和设施。\n例如 /查地点 弧光L1，或 /查地点 弧L1 有没有货运精炼。"
         "\n发送 /查地点 空间站 可选择站点，也可以发 /查地点 派罗空间站 或 /查地点 尼克斯空间站。"
         "\n同名地点可在地名前加星系或上级地点，也可在查询末尾加「第2页」翻页。")
PAGE_SIZE = 8
_CARGO = ("货运中心", "货运电梯", "商品交易")
_STATION_FACILITIES = (*_CARGO, "矿石精炼")
_NAMES = {
    "货运": _CARGO, "货运中心": ("货运中心",), "货运电梯": ("货运电梯",), "货梯": ("货运电梯",),
    "商品交易": ("商品交易",), "贸易终端": ("商品交易",), "交易": ("商品交易",),
    "装卸码头": ("装卸码头",), "对接口": ("对接口",),
    "矿石精炼": ("矿石精炼",), "精炼厂": ("矿石精炼",), "精炼": ("矿石精炼",),
    "医疗诊所": ("医疗诊所",), "医疗": ("医疗诊所",), "医院": ("医疗诊所",), "诊所": ("医疗诊所",), "住宿": ("住宿",),
    "补给燃料": ("加油",), "加油": ("加油",), "维修": ("维修",), "补给": ("补给",),
    "飞船租赁": ("飞船租赁",), "租船": ("飞船租赁",),
    "载具租赁": ("载具租赁",), "租车": ("载具租赁",), "租载具": ("载具租赁",),
    "载具服务": ("载具服务",), "机库": ("机库",), "起降平台": ("起降平台",), "车库": ("车库",),
    "餐饮": ("餐饮",), "商店": ("商店",), "量子导航标记": ("量子导航标记",), "重力": ("重力",),
}
_TERM = "|".join(sorted(_NAMES, key=len, reverse=True))
_TOKEN = re.compile(f"({_TERM})")
_SPLIT_QUESTION = re.compile(r"有没有|有无|是否(?:有|提供|支持)|能不能|可不可以|有(?=\s*(?:" + _TERM + r"))")
_CONNECTORS = re.compile(r"[\s、，,和与及/+？?。]+")


def _facilities(question: str) -> tuple[str, ...]:
    result = []
    for part in _TOKEN.split(question.removesuffix("吗").strip()):
        if part in _NAMES:
            result.extend(_NAMES[part])
        else:
            result.extend(word for word in _CONNECTORS.split(part) if word and word not in ("服务", "设施", "的"))
    return tuple(dict.fromkeys(result))


def parse_place_query(text: str) -> tuple[str, tuple[str, ...]]:
    text = text.strip().rstrip("？?。").strip()
    question = _SPLIT_QUESTION.search(text)
    if question:
        return text[:question.start()].strip(" ，,？?"), _facilities(text[question.end():])
    # 空格后可简写设施列表；英文地名中的空格原样保留。
    suffix = re.search(r"\s+((?:(?:" + _TERM + r")[\s、，,和与及/+]*)+)$", text)
    if suffix:
        return text[:suffix.start()].strip(), _facilities(suffix[1])
    return re.sub(r"(?:\s+|的)(?:地点)?介绍$", "", text).strip(), ()


def _content(hit, details, requested):
    available = dict(details.services)
    for label, alternate in [("医疗诊所", "医疗"), ("加油", "补给燃料")]:
        if alternate in available:
            available.setdefault(label, available[alternate])
    if available.get("载具租赁", "").startswith("有"):
        available.setdefault("飞船租赁", "能租载具，具体飞船型号需查租赁清单")
    station = getattr(details, "station_state", None) or hit.kind == "空间站"
    sections = []
    selected = requested or (_STATION_FACILITIES if station else ())
    if selected:
        service_lines = [f"{key}　{available.get(key, '暂无可核实的资料')}" for key in selected]
        sections.append({"title": "所问设施" if requested else "货运与精炼", "kind": "text",
                         "paragraphs": service_lines})
    if not requested:
        by_status = {}
        for facility, status in details.services.items():
            if facility not in selected:
                by_status.setdefault(status, []).append(facility)
        extra = [f"{'、'.join(by_status[status])}　{status}"
                 for status in sorted(by_status, key=lambda s: not s.startswith("有"))]
        if extra or not sections:
            sections.append({"title": "其他设施" if station else "设施与服务", "kind": "text",
                             "paragraphs": extra or ["暂无可核实的设施资料。"]})
    facilities = [line for section in sections for line in section["paragraphs"]]
    state = getattr(details, "station_state", None)
    status_label = STATION_STATUS_ZH.get(state, "") if state != "open" else ""
    location = " · ".join(part for part in (getattr(details, "station_type", None) or hit.kind, hit.location,
                                             status_label) if part)
    english = hit.name if hit.name.casefold() != hit.title.casefold() else ""
    sections.append({"title": "地点介绍", "kind": "text", "paragraphs": [details.intro]})
    source = "、".join(dict.fromkeys(label for label, _ in details.sources))
    credit = "　·　".join(filter(None, [source, details.updated]))
    panel = {"title": hit.title, "subtitle": english, "caption": location, "brand_label": "地点查询",
             "sections": sections, "source": credit}
    lines = [hit.title, english, location, *facilities, details.intro, credit]
    return panel, "\n".join(filter(None, lines))


async def render_place_card(hit, details, requested=()) -> bytes:
    panel, _ = _content(hit, details, requested)
    return await _kook_panel(panel)


place_lookup_cmd = on_command("查地点", priority=10, block=True)


@place_lookup_cmd.handle()
async def _lookup(event: Event, args: BaseMessage = CommandArg()) -> None:
    text = args.extract_plain_text().strip().rstrip("？?。").strip()
    minerals = extract_place_query(text)
    if minerals is not None:
        await place_lookup_cmd.finish(await mining_card(minerals, by_place=True))
    digits = "1"
    page_arg = re.search(r"(?:^|\s+)第\s*([^\s页]+)\s*页$", text)
    if page_arg:
        digits = page_arg[1].lstrip("0")
        if not re.fullmatch(r"[1-9][0-9]*", digits):
            await place_lookup_cmd.finish("页码请填写有效的正整数，例如 /查地点 弧L1 第2页。")
        text = text[:page_arg.start()].strip()
    name, requested = parse_place_query(text)
    if not name:
        await place_lookup_cmd.finish(USAGE)
    svc = get_service()
    hits = await guard(place_lookup_cmd, search_places(svc, name))
    if not hits:
        await place_lookup_cmd.finish(f"地点目录里未找到「{name}」。可以试试完整的中文名、英文名或地点代号。")
    pages = (len(hits) + PAGE_SIZE - 1) // PAGE_SIZE
    if len(digits) > len(str(pages)) or int(digits) > pages:
        await place_lookup_cmd.finish(f"「{name}」共 {len(hits)} 个匹配地点，只有 {pages} 页。")
    page = int(digits)

    async def reply(hit):
        details = await describe_place(svc, hit)
        panel, text = _content(hit, details, requested)
        try:
            message = Message(MessageSegment.image(await _kook_panel(panel)))
        except Exception as exc:
            logger.warning("地点卡片渲染失败，改发文字 ({})", type(exc).__name__)
            message = text
        links = "\n".join(dict.fromkeys(url for _, url in details.sources if url))
        await _send_presented(place_lookup_cmd.send, message, text, links,
                              blocked_links_note="QQ 未许可附上原文链接，可按资料来源和英文地名查找。")

    if len(hits) == 1:
        await guard(place_lookup_cmd, reply(hits[0]))
        await place_lookup_cmd.finish()
    title = f"选择与「{name}」对应的地点"
    if pages > 1:
        nearby = page + 1 if page < pages else page - 1
        title = (f"找到 {len(hits)} 个地点（第 {page}/{pages} 页），请回复本页序号。"
                 f"翻页可发 /查地点 {text} 第{nearby}页，或在地名前加星系缩小范围")
    offset = (page - 1) * PAGE_SIZE
    await offer_choices(place_lookup_cmd, event, title, hits[offset:offset + PAGE_SIZE], reply)
