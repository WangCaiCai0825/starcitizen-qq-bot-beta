"""地点名翻译：星系、行星、主城、空间站、商店终端名统一翻成汉化组的中文名。

UEX 的终端名常常是几段拼起来的（「TDD - Trade and Development Division - Area 18」），
整段查不到时逐段翻译。翻译用的本地化在服务加载后通过 set_localization 设置，
没设置（比如单元测试）时原样返回英文。
"""

import re

from .localization import Localization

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
