"""两个机器人通用的「这条消息是谁、在哪个群、什么身份」。

NapCat（OneBot V11）直接给群号、QQ 号、群名片和群身份；QQ 官方机器人只给加密过的 openid 和群身份，
群号和 QQ 号按 data/social.local.yaml 的 official_groups / official_users 对照表换算，名字从群友档案里找。
"""

import json
from pathlib import Path
from typing import Any

from nonebot.adapters.onebot.v11 import GroupMessageEvent as OBGroupEvent
from nonebot.adapters.onebot.v11 import PrivateMessageEvent as OBPrivateEvent
from nonebot.adapters.qq import C2CMessageCreateEvent as QQPrivateEvent
from nonebot.adapters.qq import GroupAtMessageCreateEvent as QQGroupEvent

from scdata.brand import real_group_id, real_user_id

MEMBERS_FILE = Path("data/members.json")


def is_group(event: Any) -> bool:
    return isinstance(event, (OBGroupEvent, QQGroupEvent))


def is_private(event: Any) -> bool:
    return isinstance(event, (OBPrivateEvent, QQPrivateEvent))


def is_official(event: Any) -> bool:
    return isinstance(event, (QQGroupEvent, QQPrivateEvent))


def group_id(event: Any) -> int | None:
    """真实群号；官方机器人所在的群没登记时返回 None。"""
    if isinstance(event, OBGroupEvent):
        return event.group_id
    if isinstance(event, QQGroupEvent):
        return real_group_id(event.group_openid)
    return None


def user_id(event: Any) -> str:
    """能认出来就是 QQ 号，认不出来（官方机器人那边没登记的人）就是 openid。"""
    if isinstance(event, (OBGroupEvent, OBPrivateEvent)):
        return str(event.user_id)
    raw = event.get_user_id()
    real = real_user_id(raw)
    return str(real) if real is not None else raw


def qq_number(event: Any) -> int | None:
    uid = user_id(event)
    return int(uid) if uid.isdigit() else None


def _known_name(group: int | None, uid: str) -> str | None:
    """群友档案里记着的名字（NapCat 那边见过的群名片）。"""
    if group is None or not uid.isdigit():
        return None
    try:
        data = json.loads(MEMBERS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return ((data.get(str(group)) or {}).get(uid) or {}).get("name")


def user_name(event: Any) -> str:
    if isinstance(event, (OBGroupEvent, OBPrivateEvent)):
        return event.sender.card or event.sender.nickname or str(event.user_id)
    uid = user_id(event)
    username = getattr(getattr(event, "author", None), "username", None)
    return username or _known_name(group_id(event), uid) or f"群友{uid[-4:]}"


def role(event: Any) -> str:
    """owner / admin / member；私聊返回 member。"""
    if isinstance(event, OBGroupEvent):
        return event.sender.role or "member"
    if isinstance(event, QQGroupEvent):
        return event.author.member_role or "member"
    return "member"
