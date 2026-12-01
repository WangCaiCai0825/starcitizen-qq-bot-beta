"""RSI 公开整船、升级商品的 WB 目录与差异播报。"""

import asyncio
from dataclasses import dataclass
from typing import TypedDict

from .card_builder import store_ship_zh
from .panels import _insurance, store_base_name
from .service import SCService
from .sources import rsi_store


class Offer(TypedDict):
    kind: str
    name: str
    label: str
    price: float
    status: str


StoreSnapshot = dict[str, Offer]


async def fetch_store_snapshot(svc: SCService) -> StoreSnapshot:
    """两张公开目录均完整后才返回。SKU 身份独立于翻译和促销价格。"""
    store, upgrades = await asyncio.gather(svc.store_ships(), rsi_store.warbond_upgrades(svc.client))
    snapshot: StoreSnapshot = {}
    for ship in store:
        if ship.warbond:
            status = "available" if ship.available else "sold_out"
            if ship.unlimited and not ship.available:
                status = "unavailable"
            snapshot[f"ship:{ship.id}"] = Offer(kind="ship", name=ship.name, label=ship.name, price=ship.price, status=status)
    for upgrade in upgrades:
        snapshot[f"ccu:{upgrade.sku_id}"] = Offer(kind="ccu", name=upgrade.name, label=upgrade.name, price=upgrade.price, status=upgrade.status)

    translated = {}
    for offer in snapshot.values():
        base = store_base_name(offer["name"])
        if base not in translated:
            translated[base] = await store_ship_zh(svc, base) or base
        # 不同保险/版本的商品共用船名，保留商店名称的后缀以便区分。
        insurance = _insurance(offer["name"]) if base != offer["name"] else None
        offer["label"] = f"{translated[base]}（{insurance}）" if insurance else translated[base]
    return snapshot


@dataclass(frozen=True)
class StoreChange:
    action: str
    offer: Offer


def compare_store(previous: StoreSnapshot, current: StoreSnapshot) -> list[StoreChange]:
    changes = []
    for key in sorted(previous.keys() | current.keys()):
        before, after = previous.get(key), current.get(key)
        if before is None:
            changes.append(StoreChange("上架", current[key]))
        elif after is None:
            changes.append(StoreChange("下架", before))
        elif before["status"] != after["status"]:
            action = {"available": "恢复销售", "sold_out": "售罄", "unavailable": "暂不可购"}[after["status"]]
            changes.append(StoreChange(action, after))
    return changes


_HEADING = "【RSI 商店变动】"
_FOOT = "完整清单可查 /wb 或 /wbccu"
_ACTIONS = ("上架", "恢复销售", "售罄", "暂不可购", "下架")


def _offer_line(change: StoreChange) -> str:
    o = change.offer
    label = " ".join(o["label"].split())[:120]
    kind = "整船 WB" if o["kind"] == "ship" else "WB CCU"
    detail = ""
    if change.action in ("上架", "恢复销售"):
        price = f"${o['price']:,.2f}".rstrip("0").rstrip(".")
        detail = f" · {price}" if o["kind"] == "ship" else f" · 目标舰 WB 估值 {price}"
        if o["status"] == "sold_out":
            detail += "（已售罄）"
        elif o["status"] == "unavailable":
            detail += "（暂不可购）"
    return f"{kind} {change.action}｜{label}{detail}"


def format_store_batches(changes: list[StoreChange]) -> list[str]:
    """按整条商品分段，每条群消息限制在 1900 个 UTF-8 字节以内。"""
    entries = sorted(changes, key=lambda c: (_ACTIONS.index(c.action), c.offer["kind"] != "ship", c.offer["label"]))
    batches = []
    lines: list[str] = []
    overhead = len(f"{_HEADING}\n{_FOOT}".encode())
    size = overhead
    for change in entries:
        line = _offer_line(change)
        added_size = len(line.encode()) + 1
        if lines and size + added_size > 1900:
            batches.append("\n".join([_HEADING, *lines, _FOOT]))
            lines = []
            size = overhead
        lines.append(line)
        size += added_size
    if lines:
        batches.append("\n".join([_HEADING, *lines, _FOOT]))
    return batches


def format_store_changes(changes: list[StoreChange]) -> str:
    return "\n\n".join(format_store_batches(changes))
