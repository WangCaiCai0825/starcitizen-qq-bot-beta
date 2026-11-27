"""把查询结果排成适合发到 QQ 群的纯文本。"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from .beacons import Beacon, when_text
from .places import place_zh
from .search import Match
from .sources.rsi_status import ServerStatus
from .sources.rsi_web import Citizen, Organization

ERKUL_SHIP_URL = "https://erkul.games/ship/{class_name}"

_STATUS_TEXT = {
    "operational": "✅ 正常",
    "ok": "✅ 正常",
    "degraded": "⚠️ 性能下降",
    "disrupted": "⚠️ 部分异常",
    "partial": "⚠️ 部分异常",
    "down": "❌ 中断",
    "major": "❌ 中断",
    "maintenance": "🔧 维护中",
    "notice": "📢 公告",
}
_SYSTEM_NAMES = {
    "Platform": "官网平台",
    "Persistent Universe": "持久宇宙 PU",
    "Arena Commander": "竞技场指挥官 AC",
}
# Wiki 物品分类标签的常见值，没收录的原样显示英文
_ITEM_KINDS = {
    "Gun": "机炮",
    "Shield": "护盾发生器",
    "Quantum Drive": "量子引擎",
    "Power Plant": "发电机",
    "Cooler": "冷却器",
    "Missile": "导弹",
    "Missile Rack": "导弹架",
    "Turret": "炮塔",
    "Mining Laser": "采矿激光",
    "Small Weapon": "小型武器",
    "Medium Weapon": "中型武器",
    "Large Weapon": "大型武器",
    "Medical": "医疗用品",
    "Helmet": "头盔",
    "Torso": "躯干护甲",
    "Arms": "臂甲",
    "Legs": "腿甲",
    "Undersuit": "内衬服",
    "Backpack": "背包",
}


def num(value: float | int | None, digits: int = 0) -> str:
    if value is None:
        return "-"
    return f"{value:,.{digits}f}"


def _zh(field: Any) -> str | None:
    """Wiki 的多语言字段形如 {"en_EN": ..., "zh_CN": ...}。"""
    if isinstance(field, dict):
        return field.get("zh_CN") or field.get("en_EN")
    return field


def _date(value: str | None) -> str:
    if not value:
        return "-"
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).strftime("%Y-%m-%d")
    except ValueError:
        return value[:10]


def candidates(title: str, matches: Sequence[Match[Any]]) -> str:
    lines = [title]
    lines += [f"{i}. {m.item.label}" for i, m in enumerate(matches, 1)]
    lines.append("回复序号查看详情（回复其他内容取消）")
    return "\n".join(lines)


def server_status(status: ServerStatus) -> str:
    lines = [f"【RSI 服务器状态】总体：{_STATUS_TEXT.get(status.summary, status.summary)}"]
    for s in status.systems:
        name = _SYSTEM_NAMES.get(s.name, s.name)
        lines.append(f"· {name}：{_STATUS_TEXT.get(s.status, s.status)}")
        lines += [f"    - {issue}" for issue in s.issues if issue]
    lines.append("数据：status.robertsspaceindustries.com")
    return "\n".join(lines)


def funding(stats: dict[str, Any]) -> str:
    funds = float(stats.get("funds") or 0)
    return "\n".join(
        [
            "【星际公民众筹】",
            f"众筹总额：${num(funds)}（约 {funds / 1e8:.2f} 亿美元）",
            f"公民数：{num(stats.get('fans'))}",
            f"统计时间：{_date(stats.get('timestamp'))}",
        ]
    )


def game_versions(versions: Sequence[dict[str, Any]]) -> str:
    lines = ["【游戏版本（Wiki 数据库）】"]
    for v in versions[:5]:
        mark = " ← 当前数据" if v.get("is_default") else ""
        lines.append(f"· {v.get('code')}（{_date(v.get('released_at'))}）{mark}")
    lines.append("PTU 测试服版本以官网公告为准")
    return "\n".join(lines)


def _purchase_lines(uex_prices: dict[str, Any] | None, limit: int = 3) -> list[str]:
    rows = [r for r in (uex_prices or {}).get("purchase") or [] if r.get("price_buy")]
    rows.sort(key=lambda r: r["price_buy"])
    lines = []
    for r in rows[:limit]:
        loc = r.get("starmap_location") or {}
        where = " · ".join(x for x in (loc.get("star_system_name"), loc.get("name")) if x)
        lines.append(f"  {num(r['price_buy'])} aUEC  {r.get('terminal_name')}" + (f"（{where}）" if where else ""))
    if len(rows) > limit:
        lines.append(f"  ……共 {len(rows)} 处有售")
    return lines


def vehicle(v: dict[str, Any], zh_name: str | None, show_links: bool) -> str:
    game_name = v.get("game_name") or v.get("name")
    title = f"【{zh_name}】{game_name}" if zh_name else f"【{game_name}】"
    manu = v.get("manufacturer") or {}
    crew = v.get("crew") or {}
    speed = v.get("speed") or {}
    quantum = v.get("quantum") or {}
    shield = v.get("shield") or {}
    weapons = v.get("weaponry") or {}
    insurance = v.get("insurance") or {}
    foci = "、".join(filter(None, (_zh(f) for f in v.get("foci") or [])))

    crew_text = f"{crew.get('min')}" if crew.get("min") == crew.get("max") else f"{crew.get('min')}-{crew.get('max')}"
    lines = [
        title,
        f"厂商：{manu.get('name', '-')}（{manu.get('code', '-')}）",
        f"类型：{_zh(v.get('size')) or '-'} · {_zh(v.get('type')) or '-'}" + (f" · {foci}" if foci else ""),
        f"状态：{_zh(v.get('production_status')) or '-'}",
        f"船员：{crew_text} 人　货舱：{num(v.get('cargo_capacity'))} SCU",
        f"速度：SCM {num(speed.get('scm'))} / 最大 {num(speed.get('max'))} m/s",
    ]
    if quantum.get("quantum_speed"):
        lines.append(
            f"量子：{num(quantum['quantum_speed'] / 1000)} km/s，"
            f"航程 {num((quantum.get('quantum_range') or 0) / 1e9, 1)} Gm"
        )
    lines.append(f"船体：{num(v.get('health'))} HP　护盾：{num(shield.get('hp') or v.get('shield_hp'))} HP")
    firepower = []
    # 和卡片一样：归副驾驶 / 舰桥席位的可接管炮塔不算进主驾驶 DPS
    from .cards import pilot_dps

    pilot, _ = pilot_dps(v)
    if pilot:
        firepower.append(f"主驾驶 DPS {num(pilot)}")
    if weapons.get("turret_dps"):
        firepower.append(f"炮塔 DPS {num(weapons['turret_dps'])}")
    if missiles := (weapons.get("missiles") or {}).get("count"):
        firepower.append(f"导弹 {missiles} 枚")
    if firepower:
        lines.append("火力：" + "　".join(firepower))
    if insurance.get("claim_time") is not None:
        lines.append(
            f"保险：理赔 {insurance['claim_time']:.1f} 分钟，加急 {insurance.get('expedite_time', 0):.1f} 分钟"
            f"（{num(insurance.get('expedite_cost'))} aUEC）"
        )
    if v.get("msrp"):
        lines.append(f"官网价格：${num(v['msrp'])}")
    purchase = _purchase_lines(v.get("uex_prices"))
    lines += ["游戏内购买："] + purchase if purchase else ["游戏内购买：暂无售卖记录"]
    if version := v.get("version"):
        # 4.10.1-LIVE.12660092 → 4.10.1-LIVE，构建号对群友没意义
        lines.append(f"数据版本：{version.rsplit('.', 1)[0] if '-' in version else version}")
    if show_links and v.get("class_name"):
        lines.append(f"配装计算：{ERKUL_SHIP_URL.format(class_name=v['class_name'])}")
    return "\n".join(lines)


def _item_stats(item: dict[str, Any]) -> list[str]:
    if w := item.get("vehicle_weapon"):
        mode = (w.get("modes") or [{}])[0]
        lines = [f"武器：{w.get('type', '-')}　单发 {num(w.get('damage_per_shot'), 1)}　射速 {num(w.get('rpm'))} rpm"]
        lines.append(f"DPS：{num(mode.get('damage_per_second'), 1)}　射程 {num(w.get('range'))} m")
        return lines
    if w := item.get("personal_weapon"):
        dps = (w.get("damage_per_shot") or 0) * (w.get("pellets_per_shot") or 1) * (w.get("rpm") or 0) / 60
        return [
            f"武器：{w.get('class', '-')} {w.get('type', '-')}",
            f"单发 {num(w.get('damage_per_shot'), 1)}　射速 {num(w.get('rpm'))} rpm　理论 DPS {num(dps, 1)}",
            f"弹匣 {num(w.get('magazine_size'))}　有效射程 {num(w.get('effective_range'))} m",
        ]
    if s := item.get("shield"):
        return [f"护盾：{num(s.get('max_health'))} HP　回复 {num(s.get('regen_rate'))}/s　满充 {s.get('regen_time', '-')} s"]
    if q := item.get("quantum_drive"):
        jump = q.get("standard_jump") or {}
        return [f"量子速度：{num((jump.get('drive_speed') or 0) / 1000)} km/s　油耗 {q.get('quantum_fuel_requirement', '-')}"]
    if c := item.get("cooler"):
        return [f"冷却：{num(c.get('coolant_segment_generation'))} 段"] if c.get("coolant_segment_generation") else []
    if a := item.get("suit_armor") or item.get("clothing"):
        temp = item.get("temperature_resistance") or {}
        lines = [f"护甲部位：{a.get('slot', '-')}"]
        if temp:
            lines.append(f"耐温：{temp.get('min')}℃ ~ {temp.get('max')}℃")
        return lines
    return []


def item(data: dict[str, Any], zh_name: str | None) -> str:
    name = data.get("name")
    title = f"【{zh_name}】{name}" if zh_name and zh_name != name else f"【{name}】"
    manu = (data.get("manufacturer") or {}).get("name")
    kind = data.get("classification_label") or data.get("type_label") or data.get("type") or "-"
    meta = [f"类别：{_ITEM_KINDS.get(kind, kind)}"]
    if data.get("size") is not None:
        meta.append(f"尺寸 S{data['size']}")
    if data.get("grade"):
        meta.append(f"等级 {data['grade']}")
    if data.get("class"):
        meta.append(f"{data['class']}")
    lines = [title, "　".join(meta)]
    if manu:
        lines.append(f"厂商：{manu}")
    lines += _item_stats(data)
    purchase = _purchase_lines(data.get("uex_prices"))
    lines += ["购买地点："] + purchase if purchase else ["购买地点：暂无售卖记录（可能只能任务/拾取获得）"]
    return "\n".join(lines)


def _terminal(row: dict[str, Any], prefix: str = "") -> str:
    name = place_zh(row.get(f"{prefix}terminal_name")) or "-"
    system = place_zh(row.get(f"{prefix}star_system_name"))
    return f"{name}（{system}）" if system else name


def _market(row: dict[str, Any], side: str) -> str:
    """「（库存 1,200 SCU 充足，5 分钟前）」「（需求 924 SCU 很高，2 小时前）」。"""
    from .panels import _DEMAND_LEVEL, _STOCK_LEVEL, _ago, _level

    scu = row.get("scu_buy" if side == "buy" else "scu_sell")
    level = _level(_STOCK_LEVEL if side == "buy" else _DEMAND_LEVEL, row.get(f"status_{side}"))
    parts = [f"{'库存' if side == 'buy' else '需求'} {num(scu)} SCU{' ' + level if level else ''}" if scu else None,
             _ago(row.get("date_modified")) if row.get("date_modified") else None]
    parts = [x for x in parts if x]
    return f"（{'，'.join(parts)}）" if parts else ""


def commodity_prices(
    label: str, rows: Sequence[dict[str, Any]], limit: int = 5, sides: tuple[str, ...] = ("buy", "sell")
) -> str:
    buy = sorted((r for r in rows if r.get("price_buy")), key=lambda r: r["price_buy"])[:limit]
    sell = sorted((r for r in rows if r.get("price_sell")), key=lambda r: -r["price_sell"])[:limit]
    lines = [f"【{label}】单位：aUEC/SCU"]
    if "buy" in sides:
        lines.append("最便宜的买入点：" if buy else "买入：暂无数据")
        lines += [f"  {num(r['price_buy'])}  {_terminal(r)}{_market(r, 'buy')}" for r in buy]
    if "sell" in sides:
        lines.append("出价最高的卖出点：" if sell else "卖出：暂无数据")
        lines += [f"  {num(r['price_sell'])}  {_terminal(r)}{_market(r, 'sell')}" for r in sell]
    lines.append("数据：UEX 实时（玩家上报，括号里是库存 / 需求和多久前上报）")
    return "\n".join(lines)


def commodity_routes(label: str, rows: Sequence[dict[str, Any]], limit: int = 5) -> str:
    routes = sorted(rows, key=lambda r: -(r.get("score") or 0))[:limit]
    if not routes:
        return f"【{label}】暂时没有可用的贸易路线数据"
    lines = [f"【{label} 贸易路线】按 UEX 综合评分排序"]
    for i, r in enumerate(routes, 1):
        lines.append(f"{i}. {_terminal(r, 'origin_')} → {_terminal(r, 'destination_')}")
        lines.append(
            f"   买 {num(r.get('price_origin'))} 卖 {num(r.get('price_destination'))}"
            f"　利润率 {num(r.get('price_roi'), 1)}%　可买 {num(r.get('scu_origin'))} SCU"
        )
    lines.append("数据：UEX（玩家上报，可能有延迟）")
    return "\n".join(lines)


def citizen(c: Citizen, show_links: bool) -> str:
    lines = [f"【公民档案】{c.moniker or c.handle}", f"ID：{c.handle}"]
    if c.record:
        lines.append(f"公民编号：{c.record}")
    if c.badge:
        lines.append(f"徽章：{c.badge}")
    if c.enlisted:
        lines.append(f"注册时间：{c.enlisted}")
    if c.location:
        lines.append(f"所在地：{c.location}")
    if c.fluency:
        lines.append(f"语言：{c.fluency}")
    if c.main_org:
        rank = f"，{c.main_org.rank}" if c.main_org.rank else ""
        lines.append(f"主舰队：{c.main_org.name} [{c.main_org.sid}]{rank}")
    elif c.org_hidden:
        lines.append("主舰队：已隐藏")
    else:
        lines.append("主舰队：无")
    if show_links:
        lines.append(c.url)
    return "\n".join(lines)


def organization(o: Organization, show_links: bool) -> str:
    focus = " / ".join(x for x in (o.primary_focus, o.secondary_focus) if x)
    lines = [f"【舰队】{o.name} [{o.sid}]"]
    if o.members is not None:
        lines.append(f"成员：{num(o.members)} 人")
    tags = [x for x in (o.model, o.commitment, "独占" if o.exclusive else None) if x]
    if tags:
        lines.append(f"类型：{' · '.join(tags)}")
    if focus:
        lines.append(f"主攻方向：{focus}")
    if show_links:
        lines.append(o.url)
    return "\n".join(lines)


def beacon_roster(b: Beacon) -> list[str]:
    names = [f"{i} 号 {member.name}" for i, member in enumerate(b.everyone, 1)]
    names[0] += "（队长）"
    return names


def beacon_card(b: Beacon) -> str:
    joined = len(b.members)
    quota = f"招募 {b.size} 人（已报名 {joined}/{b.size}）" if b.size else f"人数不限（已报名 {joined} 人）"
    lines = [f"【集结 #{b.id}】{b.kind}　{quota}"]
    if b.note:
        lines.append(f"说明：{b.note}")
    lines.append(f"开始时间：{when_text(b.start_at) if b.start_at else '未定，人齐就出发'}")
    lines.append("队员：" + "、".join(beacon_roster(b)))
    if b.waitlist:
        lines.append("候补：" + "、".join(f"候补 {i} · {m.name}" for i, m in enumerate(b.waitlist, 1)))
    if b.status == "full":
        lines.append(f"✅ 已满员，再报名会进候补：/加入 {b.id}")
    else:
        lines.append(f"报名：/加入 {b.id}　退出：/退出 {b.id}")
    lines.append(f"结束：/结束 {b.id}")
    if b.members:
        lines.append(f"队长移交并退出：/集结队长退出并移交 #{b.id} <队员编号>")
    return "\n".join(lines)


def beacon_list(beacons: Sequence[Beacon]) -> str:
    if not beacons:
        return "本群现在没有进行中的集结\n发起：/集结 <类型> [人数] [时间] [说明]\n例：/集结 采矿 3 今晚21:00 Daymar 缺两个打手"
    lines = ["【进行中的集结】"]
    for b in beacons:
        quota = f"{len(b.members)}/{b.size}" if b.size else f"{len(b.members)} 人"
        note = f"　{b.note[:20]}" if b.note else ""
        start = f"　{when_text(b.start_at)}" if b.start_at else ""
        wait = f" +{len(b.waitlist)} 候补" if b.waitlist else ""
        lines.append(f"#{b.id} {b.kind}（{quota}{wait}）队长 {b.creator.name}{start}{note}")
    lines.append("报名：/加入 <集结编号>　查看队员：/集结名单 #集结编号")
    return "\n".join(lines)


def _rental_lines(uex_prices: dict[str, Any] | None, limit: int = 3) -> list[str]:
    rows = [r for r in (uex_prices or {}).get("rental") or [] if r.get("price_rent")]
    rows.sort(key=lambda r: r["price_rent"])
    lines = []
    for r in rows[:limit]:
        loc = r.get("starmap_location") or {}
        where = " · ".join(x for x in (loc.get("star_system_name"), loc.get("name")) if x)
        lines.append(f"  {num(r['price_rent'])} aUEC/天  {r.get('terminal_name')}" + (f"（{where}）" if where else ""))
    if len(rows) > limit:
        lines.append(f"  ……共 {len(rows)} 处可租")
    return lines


def vehicle_where(v: dict[str, Any], label: str, act: str) -> str:
    """自然语言问法的简短回答：在哪买 / 在哪租 / 多少钱。"""
    uex = v.get("uex_prices")
    lines = [f"【{label}】"]
    if act in ("买", "价格"):
        if v.get("msrp"):
            lines.append(f"官网价格：${num(v['msrp'])}")
        purchase = _purchase_lines(uex, limit=5 if act == "买" else 2)
        lines += ["游戏内购买："] + purchase if purchase else ["游戏内购买：暂无售卖记录"]
    if act in ("租", "价格"):
        rental = _rental_lines(uex, limit=5 if act == "租" else 2)
        lines += ["游戏内租赁："] + rental if rental else ["游戏内租赁：暂无租赁记录"]
    if act == "卖":
        lines.append("游戏里不能把船卖给商店，可以问它在哪买或在哪租")
    return "\n".join(lines)


def concept_where(v: dict[str, Any], label: str) -> str:
    """概念船还没进游戏，只能在官网买。"""
    if v.get("npc"):
        lines = [f"【{label}】", "NPC 舰船，玩家买不到也开不了", f"出现在：{v.get('seen') or '-'}"]
        return "\n".join(lines + [x for x in (v.get("story") or "").splitlines() if x.strip()])
    price = f"官网价格：${num(v['msrp'])}" if v.get("msrp") else "官网暂未开售"
    return "\n".join([f"【{label}】", "还在概念阶段，游戏里买不到也租不到", price])


def item_where(data: dict[str, Any], label: str) -> str:
    purchase = _purchase_lines(data.get("uex_prices"), limit=5)
    return "\n".join([f"【{label}】"] + (["购买地点："] + purchase if purchase else ["暂无售卖记录（可能只能任务/拾取获得）"]))
