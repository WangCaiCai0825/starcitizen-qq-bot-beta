"""月度订阅赠品、当月载具和 Imperator 限时体验的群播报。"""

import logging
import time
from datetime import datetime

from .beacons import TZ
from .card_builder import _official_panel


TIERS = (("centurion", "Centurion"), ("imperator", "Imperator"))
log = logging.getLogger(__name__)


async def localize_subscriber_payload(svc, payload: dict) -> dict:
    """保存能精确核对的游戏内中译名，之后制卡和发送均可离线使用。"""
    if payload["kind"] == "monthly":
        names = [name for field in ("gifts", "vehicles") for tier, _ in TIERS
                 for name in payload[field][tier]]
        names.extend(payload.get("trials", []))
        names.extend(payload.get("store_only", []))
    else:
        names = payload["ships"]
    translated = {}
    try:
        loc = await svc.localization()
        for name in names:
            zh = loc.zh_for_en(name)
            if zh and zh.casefold() != name.casefold():
                translated[name] = zh
    except Exception:
        log.warning("本地订阅商品译名暂不可用，保留官网原名", exc_info=True)
    return {**payload, "names_zh": translated}


def _name(payload: dict, name: str, *, short: bool = False) -> str:
    if zh := payload.get("names_zh", {}).get(name):
        return zh if short else f"{zh}（{name}）"
    if name.casefold().endswith("toy pistol"):
        if short and "wowblast" in name.casefold():
            return "WowBlast 玩具手枪"
        return f"玩具手枪（{name}）"
    if name.casefold().endswith("play kit"):
        return name + "（玩具套装）"
    return name


def _month_label(month: str) -> str:
    year, number = month.split("-")
    return f"{year} 年 {int(number)} 月"


def _section(title: str, paragraphs: list[str]) -> dict:
    return dict(kind="text", title=title, paragraphs=paragraphs)


def _active_monthly_trials(payload: dict) -> list[str]:
    expires = payload.get("trial_expires_at")
    return [] if expires and time.time() >= expires else payload.get("trials", [])


def _monthly_context(payload: dict) -> dict:
    sections = []
    for key, tier in TIERS:
        groups = []
        for label, names in (("本月赠品", payload["gifts"][key]), ("本月限时体验", payload["vehicles"][key])):
            groups.append(dict(label=label, points=[_name(payload, v) for v in names] or ["官方月报未列出"]))
        tier_label = "基础档" if key == "centurion" else "高级档"
        sections.append(dict(kind="brief", title=f"{tier} {tier_label}", groups=groups))
    descs = payload.get("descriptions", {})
    gift_notes = []
    for name in dict.fromkeys(v for names in payload["gifts"].values() for v in names):
        desc = descs.get(name, "").casefold()
        if "foam darts" in desc:
            gift_notes.append(f"{_name(payload, name, short=True)}可以发射泡沫软弹。")
        elif "kiddie ride" in name.casefold() and "miniature" in desc:
            gift_notes.append(f"{_name(payload, name, short=True)}按舰船外形缩小制作，可以坐上去玩。")
    if gift_notes:
        sections.append(_section("赠品玩法", gift_notes))
    if trials := _active_monthly_trials(payload):
        sections.append(_section("Imperator 新载具七天体验", [_name(payload, v) for v in trials]))
    if payload.get("store_only"):
        store = []
        for v in payload["store_only"]:
            text = _name(payload, v)
            desc = descs.get(v, "").casefold()
            if "includes" in desc:
                included = [name for name in dict.fromkeys(n for items in payload["gifts"].values() for n in items)
                            if name.casefold() in desc.partition("includes")[2]]
                if included:
                    text += "，内含" + "和".join(_name(payload, name, short=True) for name in included) + "。"
            store.append(text)
        sections.append(_section("订阅商店另购", store))
    if deadline := payload.get("claim_deadline"):
        sections.append(_section("赠品领取资格", ["新订阅者须在以下时间前订阅，才能获得本月赠品。", deadline]))
    return dict(title=f"{_month_label(payload['month'])}订阅者月报",
                subtitle="订阅赠品与本月可体验载具", sections=sections,
                official_url=payload["url"], source="RSI · Subscriber Promotions")


def _trial_context(payload: dict) -> dict:
    details = [payload["basis"]]
    if payload.get("expires_at"):
        end = datetime.fromtimestamp(payload["expires_at"], TZ)
        details.append(f"体验截止　{end:%Y 年 %m 月 %d 日 %H:%M}（北京时间）")
    else:
        details.append("体验期为七天，起算时间以官方开放体验的时间为准。")
    return dict(title="新载具七天体验", subtitle="Imperator 订阅权益",
                sections=[_section("开放体验的载具", [_name(payload, v) for v in payload["ships"]]),
                          _section("体验时间与资格", details)],
                official_url=payload["url"], source="RSI · Imperator Test Flight")


def _context(payload: dict) -> dict:
    if payload["kind"] == "monthly":
        return _monthly_context(payload)
    if payload["kind"] == "trial":
        return _trial_context(payload)
    raise ValueError(f"未知订阅播报类型 {payload['kind']}")


async def render_subscriber_card(payload: dict) -> bytes:
    return await _official_panel(_context(payload))


def subscriber_caption(payload: dict) -> str:
    def short_names(names):
        return "、".join(_name(payload, name, short=True) for name in names)

    if payload["kind"] == "trial":
        return f"Imperator 订阅者可限时体验 {short_names(payload['ships'])}，体验期为七天。"
    vehicles = payload["vehicles"]["centurion"]
    gifts = payload["gifts"]["centurion"]
    parts = [f"{_month_label(payload['month'])}的订阅权益已公布。"]
    if gifts and vehicles:
        parts.append(f"Centurion 档赠品为{short_names(gifts)}，本月可体验{short_names(vehicles)}。")
    if extras := [v for v in payload["vehicles"]["imperator"] if v not in vehicles]:
        parts.append(f"Imperator 还可体验{short_names(extras)}。")
    if extra_gifts := [v for v in payload["gifts"]["imperator"] if v not in gifts]:
        parts.append(f"该档另赠{short_names(extra_gifts)}。" if extras else f"Imperator 另赠{short_names(extra_gifts)}。")
    if _active_monthly_trials(payload):
        parts.append("另有 Imperator 新载具七天体验。")
    return "".join(parts)


def subscriber_text(payload: dict) -> str:
    """图片未能发出时，提供可由 QQ 直接发送的完整文字。"""
    context = _context(payload)
    lines = [context["title"], context["subtitle"]]
    for section in context["sections"]:
        lines.extend(["", section["title"]])
        if section["kind"] == "brief":
            for group in section["groups"]:
                lines.append(group["label"] + "　" + "、".join(group["points"]))
        else:
            lines.extend(section["paragraphs"])
    lines.extend(["", context["source"]])
    return "\n".join(lines)
