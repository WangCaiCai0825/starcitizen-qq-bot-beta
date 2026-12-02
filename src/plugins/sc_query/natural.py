"""不带 / 的自然语言问法：「黑弯刀在哪买」「砬兰石哪里卖」「复仇者在哪租」「P4-AR多少钱」。

匹配不到任何东西时保持沉默，避免干扰正常聊天。
"""

import re
from typing import Any

from nonebot import get_plugin_config, on_message, on_regex
from nonebot.adapters import Event
from nonebot.adapters.onebot.v11 import Message
from nonebot.matcher import Matcher
from nonebot.params import RegexDict
from nonebot.rule import Rule
from nonebot.typing import T_State

from scdata import AnyRef, get_service
from scdata.ship_modules import module_query_ship

from .cards import item_image, price_image, ship_image
from .common import guard, offer
from .config import Config
from .lookups import send_module_ship

_TAIL = r"(?:啊|呀|呢|吗|嘛)?[?？!！。~～]*$"
# 第一个字不能是 /，避免和指令重复；名称最长 30 个字，防止长句误触发
WHERE_RE = (
    r"^(?P<name>[^/\s][^\n?？]{0,30}?)\s*(?:在|去|到|从)?(?:哪里|哪儿|哪个地方|哪)(?:能|可以)?"
    r"(?P<act>买|卖|租)(?:到|得到)?" + _TAIL
)
PRICE_RE = r"^(?P<name>[^/\s][^\n?？]{0,30}?)\s*(?P<act>多少钱|啥价|什么价格?|几个钱|价格多少|价格)" + _TAIL

# 问句开头的客套话，搜索前去掉
_LEAD_IN = re.compile(r"^(?:守岸人|请问|问一下|问下|有人知道|谁知道|我想知道|想问|大佬们?|各位)[，,\s]*")

# 不同问法会搜哪些类别
_KINDS = {
    "买": ("vehicle", "item", "commodity"),
    "卖": ("commodity",),
    "租": ("vehicle",),
    "价格": ("vehicle", "item", "commodity"),
}


def _act(raw: str) -> str:
    return raw if raw in ("买", "卖", "租") else "价格"


async def answer(any_ref: AnyRef, act: str) -> Message | str:
    """舰船、物品回复对应的卡片（卡片上有购买 / 租赁地点）；商品回复价格卡片，问「买」「卖」只列一边。"""
    ref = any_ref.ref
    if any_ref.kind == "vehicle":
        return await ship_image(ref)  # type: ignore[arg-type]
    if any_ref.kind == "item":
        return await item_image(ref)  # type: ignore[arg-type]
    sides = {"买": ("buy",), "卖": ("sell",)}.get(act, ("buy", "sell"))
    return await price_image(ref, sides)  # type: ignore[arg-type]


async def _ask(matcher: Any, current: Matcher, event: Event, groups: dict[str, Any]) -> None:
    name = _LEAD_IN.sub("", groups["name"]).strip()
    act = _act(groups["act"])
    # 只认精确或包含匹配；两个字以内的词（「这个」「矿石」）必须完全一致，否则太容易误触发
    matches = [m for m in await guard(matcher, get_service().find_any(name, _KINDS[act])) if m.score >= 90]
    if len(name) <= 2:
        matches = [m for m in matches if m.score >= 99]
    if not name or not matches:
        # 不认识的问法不拦着，让后面的 @守岸人 对话接着处理
        await matcher.finish()
    current.stop_propagation()
    await offer(matcher, event, f"「{name}」可能是：", matches, lambda r: answer(r, act))


def _register(matcher: Any) -> None:
    @matcher.handle()
    async def _search(current: Matcher, event: Event, groups: dict[str, Any] = RegexDict()) -> None:
        await _ask(matcher, current, event, groups)


async def _is_module_query(event: Event, state: T_State) -> bool:
    text = event.get_plaintext().strip()
    if not text or text.startswith("/") or len(text) > 80:
        return False
    ship = module_query_ship(_LEAD_IN.sub("", text))
    if ship is None:
        return False
    state["module_ship"] = ship
    return True


if get_plugin_config(Config).sc_natural_query:
    # 只有真的回答了才拦截后续处理（见 _ask），认不出来的问题交给 @守岸人 对话
    where_matcher = on_regex(WHERE_RE, priority=20, block=False)
    price_matcher = on_regex(PRICE_RE, priority=20, block=False)
    _register(where_matcher)
    _register(price_matcher)
    module_matcher = on_message(rule=Rule(_is_module_query), priority=20, block=True)

    @module_matcher.handle()
    async def _modules(event: Event, state: T_State) -> None:
        await send_module_ship(module_matcher, event, state["module_ship"])
