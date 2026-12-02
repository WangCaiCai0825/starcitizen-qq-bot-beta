import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from nonebot import on_command, on_message
from nonebot.adapters import Event, Message
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.rule import Rule

from scdata import DataSourceError
from scdata import formatters as fmt
from scdata.search import Match, pick

from .cards import say

T = TypeVar("T")

CHOICE_TTL_SECONDS = 120


async def guard(matcher: type[Matcher] | Matcher, awaitable: Awaitable[T]) -> T:
    """外部数据源出错时直接回复错误信息并结束本次会话。"""
    try:
        return await awaitable
    except DataSourceError as e:
        await matcher.finish(await say("shock", "查询失败了", [f"{e}，请稍后再试"], fallback=f"查询失败：{e}，请稍后再试"))


def choice_hint() -> str:
    """候选列表下面那行提示：官方机器人为主时只有 @ 它才收得到序号。"""
    from src.plugins.sc_core import official_primary

    if official_primary():
        return "2 分钟内 @守岸人号舰载AI 发序号查看详情（例如 @守岸人号舰载AI 1）"
    return "2 分钟内在群里直接发序号就能查看详情，不用 @"


# QQ 官方机器人对同一条消息最多只能回复 5 次
OFFICIAL_MAX_REPLIES = 5


def fit_replies(parts: list[Any], hint: str = "") -> list[Any]:
    """官方机器人那边一次最多回 5 条：超出时发前 4 条，第 5 条说明还剩几张、怎么缩小范围。NapCat 小号不受限制。"""
    from nonebot.matcher import current_event

    from src.plugins.sc_core import who

    try:
        official = who.is_official(current_event.get())
    except LookupError:
        official = False
    if not official or len(parts) <= OFFICIAL_MAX_REPLIES:
        return parts
    keep = OFFICIAL_MAX_REPLIES - 1
    note = f"官方机器人一次最多回复 {OFFICIAL_MAX_REPLIES} 条，还有 {len(parts) - keep} 张没发出来。{hint}".strip()
    return parts[:keep] + [note]


async def _finish_all(matcher: type[Matcher] | Matcher, reply: Any, hint: str = "") -> None:
    """回复是列表时逐条发送（例如详细资料的两张图分开发，避免一条消息太大发送超时）。"""
    if type(reply) is list:  # Message 本身也是 list 的子类，只认普通列表
        reply = fit_replies(reply, hint)
        for part in reply[:-1]:
            await matcher.send(part)
        reply = reply[-1] if reply else None
    await matcher.finish(reply)


@dataclass
class _Pending:
    items: list[Any]
    reply: Callable[[Any], Awaitable[Any]]
    expires_at: float


# 「群 + 发言人」→ 最近一次的候选列表。不用 NoneBot 的 got() 等待，
# 是为了让群友发别的消息（包括其他指令）时照常处理，不会被「等待选择」吞掉。
# 按真实群号和 QQ 号记，两个机器人通用：在官方机器人那边查出候选，直接在群里发「1」（不用 @）
# 由 NapCat 小号接着回答。官方机器人那边认不出 QQ 号的人，候选挂在「这个群」名下，2 分钟内群里第一个发序号的算数
_pending: dict[str, _Pending] = {}


def _choice_keys(event: Event) -> list[str]:
    """查找候选用的键：先按人，再按群（官方机器人那边认不出是谁时用）。"""
    from src.plugins.sc_core import who

    if who.is_group(event) and (group := who.group_id(event)) is not None:
        return [f"g{group}:u{who.user_id(event)}", f"g{group}:anyone"]
    if who.is_private(event):
        return [f"p:u{who.user_id(event)}"]
    return [event.get_session_id()]


def _owner_key(event: Event) -> str:
    """候选记在哪个键下：认得出 QQ 号的记在人名下；官方机器人那边认不出的人记在群名下。"""
    from src.plugins.sc_core import who

    keys = _choice_keys(event)
    if who.is_official(event) and who.is_group(event) and who.qq_number(event) is None and len(keys) > 1:
        return keys[1]
    return keys[0]


async def offer(
    matcher: type[Matcher],
    event: Event,
    title: str,
    matches: list[Match[T]],
    reply: Callable[[T], Awaitable[Any]],
) -> None:
    """唯一结果直接回复；多个结果发候选列表，2 分钟内同一个人回复序号即可查看。"""
    chosen = pick(matches)
    if chosen is not None:
        await _finish_all(matcher, await guard(matcher, reply(chosen)))
    await offer_choices(matcher, event, title, [m.item for m in matches], reply,
                        owner_key=_owner_key(event), fallback=fmt.candidates(title, matches))


async def offer_choices(matcher: type[Matcher], event: Event, title: str, items: list[T],
                        reply: Callable[[T], Awaitable[Any]], *, owner_key: str | None = None,
                        fallback: str | None = None) -> None:
    """展示已排好的候选；新查询默认仅允许当前发言人选择。"""
    now = time.monotonic()
    for key in [k for k, p in _pending.items() if p.expires_at < now]:
        del _pending[key]
    _pending[owner_key or _choice_keys(event)[0]] = _Pending(items, reply, now + CHOICE_TTL_SECONDS)
    labels = [item.label for item in items]
    hint = choice_hint()
    await matcher.finish(
        await say(
            "think",
            title.rstrip("：:"),
            items=labels, hint=hint,
            fallback=fallback or "\n".join([title, *(f"{i}. {label}" for i, label in enumerate(labels, 1)), hint]),
        )
    )


def _choice_of(event: Event) -> tuple[str, _Pending, int] | None:
    text = event.get_plaintext().strip()
    if not text.isdigit():
        return None
    for key in _choice_keys(event):
        pending = _pending.get(key)
        if pending is None:
            continue
        if pending.expires_at < time.monotonic():
            _pending.pop(key, None)
            continue
        if 1 <= int(text) <= len(pending.items):
            return key, pending, int(text) - 1
    return None


def _ats_someone_else(event: Event) -> bool:
    """NapCat 小号看到「@官方机器人 1」时让官方机器人自己回答，免得两个机器人都回。"""
    message = getattr(event, "message", None) or []
    self_id = str(getattr(event, "self_id", ""))
    return any(getattr(seg, "type", None) == "at" and str(seg.data.get("qq")) not in (self_id, "all") for seg in message)


async def _is_choice(event: Event) -> bool:
    return event.get_type() == "message" and not _ats_someone_else(event) and _choice_of(event) is not None


choice_matcher = on_message(rule=Rule(_is_choice), priority=5, block=True)


@choice_matcher.handle()
async def _choose(event: Event) -> None:
    found = _choice_of(event)
    if found is None:
        await choice_matcher.finish()
    key, pending, index = found
    _pending.pop(key, None)
    await _finish_all(choice_matcher, await guard(choice_matcher, pending.reply(pending.items[index])))


async def send_lookup(
    matcher: type[Matcher], event: Event, query: str, noun: str,
    find: Callable[[str], Awaitable[list[Match[T]]]], reply: Callable[[T], Awaitable[Any]],
) -> None:
    matches = await guard(matcher, find(query))
    if not matches:
        await matcher.finish(
            await say(
                "cry",
                f"没有找到与「{query}」相关的{noun}",
                ["换个关键词试试，中英文、昵称、同音字都可以"],
                fallback=f"没有找到与「{query}」相关的{noun}，换个关键词试试",
            )
        )
    await offer(matcher, event, f"找到多个与「{query}」相关的{noun}：", matches, reply)


def lookup_command(
    cmd: str,
    aliases: set[str],
    *,
    usage: str,
    noun: str,
    find: Callable[[str], Awaitable[list[Match[T]]]],
    reply: Callable[[T], Awaitable[Any]],
    retired_suffixes: frozenset[str] = frozenset(),
    handlers: list[Callable[..., Awaitable[Any]]] | None = None,
) -> type[Matcher]:
    """「按名称查找 → 唯一则直接回复，多个则列出候选让用户回复序号」的通用指令。

    已取消的选项直接提示当前用法，避免被模糊搜索当作名称的一部分。
    """
    matcher = on_command(cmd, aliases=aliases, priority=10, block=True, handlers=handlers)

    @matcher.handle()
    async def _search(event: Event, args: Message = CommandArg()) -> None:
        query = args.extract_plain_text().strip()
        if not query or (retired_suffixes and query.rsplit(maxsplit=1)[-1].casefold() in retired_suffixes):
            first, *rest = usage.split("\n")
            await matcher.finish(await say("think", first, rest, fallback=usage))
        await send_lookup(matcher, event, query, noun, find, reply)

    return matcher
