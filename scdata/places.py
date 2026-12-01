"""地点名翻译：星系、行星、主城、空间站、商店终端名统一翻成汉化组的中文名。

UEX 的终端名常常是几段拼起来的（「TDD - Trade and Development Division - Area 18」），
整段查不到时逐段翻译。翻译用的本地化在服务加载后通过 set_localization 设置，
没设置（比如单元测试）时原样返回英文。
"""

import re
from dataclasses import dataclass

from .localization import Localization
from .search import normalize

_loc: Localization | None = None

# 汉化文件里没有、或者通用译法不适合地点的词
_MANUAL = {
    "admin": "管理处",
    "commons": "公共区",
    "maintenance room": "维修室",
    # 飞船经销商：汉化组只译了品牌名（Astro Armada → 天文舰队），看不出是卖船的，补上店铺类型
    "astro armada": "天文舰队飞船店",
    "new deal": "全新交易飞船店",
    "new deal lorville": "全新交易飞船店 - 罗威尔",
    "buy and fly": "Buy and Fly 飞船店",
    "teach's ship shop": "蒂奇飞船店",
    "teach's rentals": "蒂奇租船",
    "new babbage interstellar spaceport": "新巴贝奇星际空港",
}
# 后面紧跟全称的缩写，翻译时去掉（「TDD - 贸易&发展司」→「贸易&发展司」）
_ABBREVIATIONS = {"TDD", "CBD"}
# 拉格朗日点空间站：游戏里写作「弧-L1」「十-L4」
_LAGRANGE = re.compile(r"\b(ARC|CRU|HUR|MIC)-L(\d)\b")
_LAGRANGE_ZH = {"ARC": "弧", "CRU": "十", "HUR": "赫", "MIC": "微"}
_PAREN = re.compile(r"^(.*?)\s*\(([^()]+)\)$")


@dataclass(frozen=True)
class Place:
    zh: str
    en: str
    location: str
    aliases: tuple[str, ...]


# 城市/空间站位置：https://support.robertsspaceindustries.com/hc/en-us/articles/360008085873-Locations-in-Star-Citizen
# 玩家对 A18、NB、MT、GHex、EH、SPK 的释义：https://www.reddit.com/r/starcitizen/comments/17gjm6p/
# 同帖对 GH 有两种解释（Grim HEX、Ghost Hollow），不把 GH 指定给任一地点。
PLACES = (
    Place("18区", "Area18", "斯坦顿星系 · 弧光星", ("A18", "十八区")),
    Place("新巴贝奇", "New Babbage", "斯坦顿星系 · 微科星", ("NB",)),
    # 吧内采矿路线使用「微科」「弧光」及其卫星的中文异写。
    # https://tieba.baidu.com/p/10974795347
    Place("微科星", "microTech", "斯坦顿星系 · 第四颗行星", ("MT", "微科")),
    Place("弧光星", "ArcCorp", "斯坦顿星系 · 第三颗行星，18区所在地", ("弧光",)),
    Place("瓦菈", "Wala", "斯坦顿星系 · 弧光星的卫星", ("瓦拉",)),
    Place("欧忒耳佩", "Euterpe", "斯坦顿星系 · 微科星的卫星", ("欧忒耳配",)),
    Place("卡利俄佩", "Calliope", "斯坦顿星系 · 微科星的卫星", ()),
    # 戴马尔/戴玛尔及当地地标在同一篇寻路帖中给出。
    # https://tieba.baidu.com/p/9521900922?fr=good
    # https://robertsspaceindustries.com/galactapedia/article/V3GqNQAAXA-uees-flyssa
    Place("戴玛尔", "Daymar", "斯坦顿星系 · 十字军星的卫星", ("戴马尔",)),
    Place("耶拉", "Yela", "斯坦顿星系 · 十字军星的卫星", ()),
    Place("努恩废物管理中心", "Nuen Waste Management", "斯坦顿星系 · 戴玛尔地表", ("努恩垃圾管理点",)),
    Place("UEES Flyssa 残骸", "Wreck of the UEES Flyssa", "斯坦顿星系 · 戴玛尔地表，标枪级驱逐舰残骸", ("标枪遗址",)),
    # https://tieba.baidu.com/home/main?fr=pb&id=tb.1.277f497f.DPadKLZumVVM6iAL8LjycQ%3Ft%3D1750731095
    Place("十-L5 美丽峡谷站", "CRU-L5 Beautiful Glen Station", "斯坦顿星系 · 十字军星第五拉格朗日点", ("CRU-L5", "十字军5号休息站")),
    # https://www.bilibili.com/video/BV13R4y1k7bo/
    Place("奥里森", "Orison", "斯坦顿星系 · 十字军星大气层", ("奥利森",)),
    # https://www.gamersky.com/news/202602/2094287.shtml
    Place("罗威尔", "Lorville", "斯坦顿星系 · 赫斯顿", ("洛维尔",)),
    # https://www.bilibili.com/video/BV1Rf4y1E7aW/
    Place("六角湾", "Grim HEX", "斯坦顿星系 · 十字军卫星耶拉的小行星带", ("GHex", "六角湾海盗站")),
    # https://www.bilibili.com/video/BV1z44y1V7f4/
    Place("埃弗勒斯空间站", "Everus Harbor", "斯坦顿星系 · 赫斯顿轨道", ("EH", "埃弗勒斯港")),
    # https://citizenwiki.cn/Security_Post_Kareah
    Place("加利亚安保站", "Security Post Kareah", "斯坦顿星系 · 十字军卫星赛琳轨道", ("SPK", "加利亚安保空间站")),
    # https://www.bilibili.com/video/BV1nv411P7RP/
    # https://robertsspaceindustries.com/en/comm-link/transmission/17506-Alpha-39-Locked-Up-Loaded
    Place("克莱舍尔劳教所", "Klescher Rehabilitation Facility", "斯坦顿星系 · 赫斯顿卫星阿伯丁", ("阿伯丁监狱",)),
)
_PLACE_NAMES = {normalize(name): place for place in PLACES for name in (place.zh, place.en, *place.aliases)}


def find_place(name: str) -> Place | None:
    """仅匹配已核实的名称，让简短或指代不明的地名留空。"""
    return _PLACE_NAMES.get(normalize(name))


def set_localization(loc: Localization | None) -> None:
    global _loc
    _loc = loc


def _lookup(text: str) -> str | None:
    if not text:
        return None
    if (manual := _MANUAL.get(text.casefold())) is not None:
        return manual
    if _loc is None:
        return None
    for variant in (text, text.replace(" and ", " & "), text.replace(" ", ""), f"{text} Station"):
        if zh := _loc.phrase_zh(variant):
            return zh
    return None


def _part(text: str) -> str:
    text = text.strip()
    if zh := _lookup(text):
        return zh
    # 「Nyx Gateway (Pyro)」→「尼克斯星门（派罗）」
    if m := _PAREN.match(text):
        base, inner = m.groups()
        return f"{_part(base)}（{_part(inner)}）"
    return _LAGRANGE.sub(lambda m: f"{_LAGRANGE_ZH[m.group(1)]}-L{m.group(2)}", text)


def place_zh(name: str | None) -> str | None:
    """地点或终端名的中文；查不到的部分保留英文。"""
    if not name:
        return name
    if zh := _lookup(name):
        return zh
    parts = [p.strip() for p in name.split(" - ") if p.strip()]
    if len(parts) > 1 and parts[0] in _ABBREVIATIONS:
        parts = parts[1:]
    return " - ".join(_part(p) for p in parts)
