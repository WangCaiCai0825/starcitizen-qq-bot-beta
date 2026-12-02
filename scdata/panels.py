"""通用信息卡片（templates/panel.html）：玩家、舰队、服务器状态、众筹、版本、商品价格、贸易路线、集结。

这里只把数据整理成模板变量，不访问网络；图片地址由调用方换成 data URI 后传进来。
"""

import re
from collections import Counter
import time
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from .beacons import FULL, TZ, Beacon, when_text
from .cards import _env
from .formatters import beacon_roster, num
from .places import place_zh
from .service import CommodityRef
from .sources.rsi_status import ServerStatus
from .sources.rsi_web import Citizen, Organization

UEX_SOURCE = "数据：UEX（玩家上报，可能有延迟）"
RSI_SOURCE = "数据：RSI 官网"


def render_panel(context: dict[str, Any]) -> str:
    return _env.get_template("panel.html").render(**context)


def _fact(k: str, v: Any, **extra: Any) -> dict[str, Any]:
    return {"k": k, "v": v if v not in (None, "") else "-", "stars": None, **extra}


def _cell(v: Any, sub: str | None = None, cls: str | None = None) -> dict[str, Any]:
    return {"v": v, "sub": sub, "cls": cls}


def _ago(ts: float | int | None) -> str:
    if not ts:
        return "-"
    minutes = max(0, int((time.time() - ts) / 60))
    if minutes < 60:
        return f"{minutes} 分钟前"
    if minutes < 48 * 60:
        return f"{minutes // 60} 小时前"
    return f"{minutes // 1440} 天前"


# UEX 的库存状态（1～7）：买入时库存越高越好买；卖出时终端库存越低、越缺货，说明需求越大
_STOCK_LEVEL = {1: "缺货", 2: "很少", 3: "偏少", 4: "一般", 5: "充足", 6: "很多", 7: "满仓"}
_DEMAND_LEVEL = {1: "极高", 2: "很高", 3: "偏高", 4: "一般", 5: "偏低", 6: "很低", 7: "饱和"}
# 超过这么久没人上报的价格，标成「可能过时」
STALE_SECONDS = 3 * 86400


def _level(table: dict[int, str], status: Any) -> str | None:
    try:
        return table.get(int(status))
    except (TypeError, ValueError):
        return None


def _avg(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _fresh(row: dict[str, Any]) -> tuple[str, str | None]:
    """更新时间那一格：多久前上报的；太久没更新的标出来。"""
    ts = row.get("date_modified")
    stale = bool(ts) and time.time() - float(ts) > STALE_SECONDS
    return _ago(ts), ("可能过时" if stale else None)


def _rsi_date(text: str | None) -> str | None:
    """官网的「Oct 23, 2024」→「2024-10-23」，格式不认识时原样返回。"""
    if not text:
        return None
    try:
        return datetime.strptime(text, "%b %d, %Y").strftime("%Y-%m-%d")
    except ValueError:
        return text


# ---------- 玩家与舰队 ----------

_LANGUAGES = {
    "Chinese": "中文",
    "English": "英语",
    "Japanese": "日语",
    "Korean": "韩语",
    "German": "德语",
    "French": "法语",
    "Spanish": "西班牙语",
    "Russian": "俄语",
    "Portuguese": "葡萄牙语",
    "Italian": "意大利语",
}
_COUNTRIES = {
    "China": "中国",
    "Taiwan": "台湾",
    "Hong Kong": "香港",
    "Macau": "澳门",
    "Japan": "日本",
    "Korea, Republic of": "韩国",
    "Singapore": "新加坡",
    "United States": "美国",
    "Canada": "加拿大",
    "United Kingdom": "英国",
    "Germany": "德国",
    "France": "法国",
    "Australia": "澳大利亚",
}
_ORG_MODEL = {
    "Organization": "组织",
    "Corporation": "公司",
    "PMC": "私人军事公司",
    "Faith": "信仰团体",
    "Syndicate": "地下集团",
}
_COMMITMENT = {"Casual": "休闲", "Regular": "常规", "Hardcore": "硬核"}
_FOCUS = {
    "Bounty Hunting": "赏金狩猎",
    "Engineering": "工程",
    "Exploration": "探索",
    "Freelancing": "自由职业",
    "Infiltration": "渗透",
    "Piracy": "海盗",
    "Resources": "资源采集",
    "Scouting": "侦察",
    "Security": "安保",
    "Smuggling": "走私",
    "Social": "社交",
    "Trading": "贸易",
    "Transport": "运输",
    "Medical": "医疗",
}
# 舰队页的几段文字：键 → 标题
ORG_SECTIONS = (("description", "舰队介绍"), ("history", "历史"), ("manifesto", "宣言"), ("charter", "章程"))
# 不加「介绍」时，舰队介绍最多显示这么多字
ORG_INTRO_LIMIT = 260


def _languages(text: str | None) -> str | None:
    if not text:
        return None
    return "、".join(_LANGUAGES.get(x.strip(), x.strip()) for x in text.split(",") if x.strip())


def _location(text: str | None) -> str | None:
    if not text:
        return None
    parts = [x.strip() for x in text.split(",") if x.strip()]
    if parts and parts[0] in _COUNTRIES:
        parts[0] = _COUNTRIES[parts[0]]
    return " · ".join(parts)


def citizen_context(c: Citizen, avatar: str | None, badge_icon: str | None, org_logo: str | None) -> dict[str, Any]:
    facts = [
        _fact("公民编号", c.record),
        _fact("注册时间", _rsi_date(c.enlisted)),
        _fact("所在地", _location(c.location)),
        _fact("语言", _languages(c.fluency)),
    ]
    if c.badge:
        facts.append(_fact("徽章", c.badge, icon=badge_icon, wide=True))
    if c.main_org:
        org = c.main_org
        facts.append(_fact("主舰队", org.name, icon=org_logo, small=f"SID {org.sid}", wide=True))
        if org.rank:
            facts.append(_fact("舰队职位", org.rank, stars=org.stars, wide=True))
    else:
        facts.append(_fact("主舰队", "已隐藏" if c.org_hidden else "无", wide=True))
    sections = [{"title": "个人简介", "kind": "text", "paragraphs": [c.bio]}] if c.bio else []
    return {
        "title": c.moniker or c.handle,
        "subtitle": f"@{c.handle}",
        "caption": "星际公民 · 公民档案",
        "avatar": avatar,
        "facts": facts,
        "sections": sections,
        "source": RSI_SOURCE + f"　{c.url.removeprefix('https://')}",
    }


def _shorten(paragraphs: list[str], limit: int) -> list[str]:
    """按段落截取到大约 limit 个字，截断处加省略号。"""
    out, used = [], 0
    for p in paragraphs:
        if used + len(p) > limit:
            if limit - used > 40:
                out.append(p[: limit - used].rstrip() + "……")
            elif out:
                out[-1] = out[-1].rstrip("。") + "……"
            break
        out.append(p)
        used += len(p)
    return out


def org_context(o: Organization, logo: str | None, banner: str | None, full: bool = False,
                *, background: str | None = None) -> dict[str, Any]:
    tags = [{"text": _ORG_MODEL.get(o.model or "", o.model)} if o.model else None]
    tags.append({"text": _COMMITMENT.get(o.commitment or "", o.commitment)} if o.commitment else None)
    tags.append({"text": "角色扮演"} if o.roleplay else None)
    tags.append({"text": "独占（成员不能加入其他舰队）", "level": "warn"} if o.exclusive else None)

    sections = []
    for key, title in ORG_SECTIONS:
        text = o.sections.get(key) or []
        if not text:
            continue
        if not full:
            # 默认只放一段简短介绍，完整内容用「/舰队 SID 介绍」查看
            if key != "description":
                continue
            short = _shorten(text, ORG_INTRO_LIMIT)
            hint = "发 /舰队 {} 介绍 查看完整介绍、历史、宣言和章程".format(o.sid) if short != text or len(o.sections) > 1 else None
            sections.append({"title": title, "kind": "text", "paragraphs": short, "hint": hint, "indent": True})
            continue
        sections.append({"title": title, "kind": "text", "paragraphs": text, "indent": key != "history"})
    if not full and "description" not in o.sections and len(o.sections) > 0:
        sections.append({"title": "舰队介绍", "kind": "text", "paragraphs": ["（舰队没有填写介绍）"],
                         "hint": f"发 /舰队 {o.sid} 介绍 查看历史、宣言和章程"})

    return {
        "title": o.name,
        "subtitle": f"SID：{o.sid}",
        "caption": "星际公民 · 舰队",
        "avatar": logo,
        "avatar_style": "contain",
        "banner": banner,
        "org_background": background,
        "tags": [t for t in tags if t],
        "facts": [
            _fact("成员", f"{num(o.members)} 人" if o.members is not None else None),
            _fact("主要方向", _FOCUS.get(o.primary_focus or "", o.primary_focus)),
            _fact("次要方向", _FOCUS.get(o.secondary_focus or "", o.secondary_focus)),
        ],
        "facts_class": "cols-3",
        "sections": sections,
        "source": RSI_SOURCE + f"　{o.url.removeprefix('https://')}",
    }


# ---------- 服务器状态、众筹、版本 ----------

_STATUS = {
    "operational": ("正常", "good"),
    "ok": ("正常", "good"),
    "degraded": ("性能下降", "warn"),
    "disrupted": ("部分异常", "warn"),
    "partial": ("部分异常", "warn"),
    "down": ("中断", "bad"),
    "major": ("中断", "bad"),
    "maintenance": ("维护中", "warn"),
    "notice": ("公告", "warn"),
}
_SYSTEM_NAMES = {
    "Platform": "官网平台",
    "Persistent Universe": "持久宇宙 PU",
    "Arena Commander": "竞技场指挥官 AC",
    "Star Marine": "星际陆战队 SM",
    "Electronic Access": "电子通行证",
}


def status_context(status: ServerStatus) -> dict[str, Any]:
    text, level = _STATUS.get(status.summary, (status.summary, "warn"))
    return {
        "title": "RSI 服务器状态",
        "subtitle": f"总体：{text}",
        "tags": [{"text": f"总体{text}", "level": level}],
        "sections": [
            {
                "title": "各项服务",
                "kind": "status",
                "entries": [
                    {
                        "name": _SYSTEM_NAMES.get(s.name, s.name),
                        "state": _STATUS.get(s.status, (s.status, "warn"))[0],
                        "level": _STATUS.get(s.status, (s.status, "warn"))[1],
                        "issues": [i for i in s.issues if i],
                    }
                    for s in status.systems
                ],
            }
        ],
        "source": "数据：status.robertsspaceindustries.com",
    }


def funding_context(stats: dict[str, Any]) -> dict[str, Any]:
    funds = float(stats.get("funds") or 0)
    stamp = stats.get("timestamp")
    try:
        stamp = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M") if stamp else None
    except ValueError:
        pass
    return {
        "title": "星际公民众筹",
        "caption": "Roberts Space Industries 公开的众筹统计",
        "big": {"value": f"${num(funds)}", "unit": f"约 {funds / 1e8:.2f} 亿美元"},
        "facts": [_fact("公民（账号）数", num(stats.get("fans"))), _fact("统计时间", stamp)],
        "sections": [],
        "source": "数据：Star Citizen Wiki（转自 RSI 官网）",
    }


def versions_context(versions: Sequence[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for v in versions[:8]:
        released = str(v.get("released_at") or "")[:10] or "-"
        rows.append([
            _cell(v.get("code") or "-", cls="good" if v.get("is_default") else None),
            _cell(released),
            _cell("当前数据" if v.get("is_default") else ""),
        ])
    return {
        "title": "游戏版本",
        "caption": "机器人查询用的游戏数据版本",
        "sections": [{"title": "最近版本", "kind": "table", "headers": ["版本", "发布日期", ""], "num": [], "rows": rows}],
        "notice": "PTU / EPTU 测试服版本以官网公告为准。",
        "source": "数据：Star Citizen Wiki",
    }


# ---------- 商品价格与贸易路线 ----------

def _place(row: dict[str, Any], prefix: str = "") -> tuple[str, str]:
    """终端名 + 「星系 · 行星/卫星 · 城市/空间站」。"""
    name = row.get(f"{prefix}terminal_name") or "-"
    if prefix:
        parts = [row.get(f"{prefix}star_system_name"), row.get(f"{prefix}planet_name")]
    else:
        parts = [
            row.get("star_system_name"),
            row.get("moon_name") or row.get("planet_name"),
            row.get("city_name") or row.get("space_station_name") or row.get("outpost_name"),
        ]
    seen: list[str] = []
    for p in parts:
        if p and p not in seen and p not in name:
            seen.append(p)
    return place_zh(name) or "-", " · ".join(place_zh(p) or p for p in seen)


def prices_context(
    ref: CommodityRef, rows: Sequence[dict[str, Any]], sides: tuple[str, ...] = ("buy", "sell"), limit: int = 8
) -> dict[str, Any]:
    buy = sorted((r for r in rows if r.get("price_buy")), key=lambda r: r["price_buy"])[:limit]
    sell = sorted((r for r in rows if r.get("price_sell")), key=lambda r: -r["price_sell"])[:limit]
    sections = []
    if "buy" in sides:
        sections.append({
            "title": "最便宜的买入点", "note": "aUEC/SCU", "kind": "table",
            "headers": ["地点", "买入价", "库存", "更新"], "num": [1, 2, 3],
            "rows": [
                [_cell(*_place(r)), _cell(num(r["price_buy"]), cls="price"),
                 # 没人报过数量时，状态只是默认值，不显示
                 _cell(f"{num(r.get('scu_buy'))} SCU", _level(_STOCK_LEVEL, r.get("status_buy"))) if r.get("scu_buy") else _cell("-"),
                 _cell(*_fresh(r))]
                for r in buy
            ],
            "empty": "暂无买入记录（可能只能采矿或打捞获得）",
        })
    if "sell" in sides:
        sections.append({
            "title": "出价最高的卖出点", "note": "aUEC/SCU", "kind": "table",
            "headers": ["地点", "卖出价", "需求", "更新"], "num": [1, 2, 3],
            "rows": [
                [_cell(*_place(r)), _cell(num(r["price_sell"]), cls="good"),
                 _cell(f"{num(r.get('scu_sell'))} SCU",
                       f"需求{level}" if (level := _level(_DEMAND_LEVEL, r.get("status_sell"))) else None)
                 if r.get("scu_sell") else _cell("-"),
                 _cell(*_fresh(r))]
                for r in sell
            ],
            "empty": "暂无卖出记录",
        })
    # 均价用这次实时拿到的各终端价格算（商品列表一天才更新一次，那里的均价会滞后）
    avg_buy = _avg([float(r["price_buy"]) for r in rows if r.get("price_buy")]) or ref.price_buy
    avg_sell = _avg([float(r["price_sell"]) for r in rows if r.get("price_sell")]) or ref.price_sell
    latest = max((float(r.get("date_modified") or 0) for r in rows), default=0)
    return {
        "title": ref.zh or ref.name,
        "subtitle": ref.name if ref.zh else None,
        "caption": (f"商品 · {ref.code}" if ref.code else "商品") + f" · 实时数据，查询于 {datetime.now(TZ).strftime('%H:%M')}（北京时间）"
        + (f"，最近一次上报 {_ago(latest)}" if latest else ""),
        "facts": [
            _fact("平均买入价", f"{num(avg_buy)} aUEC" if avg_buy else None),
            _fact("平均卖出价", f"{num(avg_sell)} aUEC" if avg_sell else None),
        ],
        "sections": sections,
        "notice": f"想跑商？发 /路线 {ref.zh or ref.name} 查看利润最高的路线。" if "sell" in sides and "buy" in sides else None,
        "source": UEX_SOURCE,
    }


def routes_context(ref: CommodityRef, rows: Sequence[dict[str, Any]], limit: int = 8) -> dict[str, Any]:
    routes = sorted(rows, key=lambda r: -(r.get("score") or 0))[:limit]
    table = []
    for i, r in enumerate(routes, 1):
        origin, origin_where = _place(r, "origin_")
        dest, dest_where = _place(r, "destination_")
        unit = (r.get("price_destination") or 0) - (r.get("price_origin") or 0)
        where = f"{origin_where or '-'}  →  {dest_where or '-'}"
        table.append([
            _cell(i, cls="rank"),
            _cell(f"{origin}  →  {dest}", where),
            _cell(num(r.get("price_origin")), f"卖 {num(r.get('price_destination'))}"),
            _cell(f"+{num(unit)}", f"{num(r.get('price_roi'), 1)}%", cls="good"),
            _cell(num(r.get("scu_reachable") or r.get("scu_origin")), f"总利润 {num(r.get('profit'))}" if r.get("profit") else None),
        ])
    return {
        "title": f"{ref.zh or ref.name} 贸易路线",
        "subtitle": ref.name if ref.zh else None,
        "caption": f"按 UEX 综合评分排序（利润、距离、库存）· 实时数据，查询于 {datetime.now(TZ).strftime('%H:%M')}（北京时间）",
        "sections": [{
            "title": "推荐路线", "note": "价格单位 aUEC/SCU", "kind": "table",
            "headers": ["", "路线（买入 → 卖出）", "买入价", "单位利润", "可买 SCU"], "num": [2, 3, 4],
            "rows": table, "empty": "暂时没有这个商品的贸易路线数据",
        }],
        "source": UEX_SOURCE,
    }


# ---------- 集结 ----------

def beacon_context(b: Beacon, notice: str | None = None) -> dict[str, Any]:
    joined = len(b.members)
    full = b.status == FULL
    open_slots = max(0, (b.size or 0) - joined)
    quota = f"{joined} / {b.size}" if b.size else f"{joined} 人（不限）"
    facts = [_fact("已报名", quota), _fact("开始时间", when_text(b.start_at) if b.start_at else "未定，人齐就出发")]
    if b.waitlist:
        facts.append(_fact("候补", f"{len(b.waitlist)} 人"))
    sections = [{
        "title": "队员", "kind": "chips", "placeholder": "空位",
        "entries": beacon_roster(b) + ["空位"] * open_slots,
        "hint": (f"已满员，再报名会进候补：/加入 {b.id}" if full else f"报名：/加入 {b.id}　退出：/退出 {b.id}")
        + f"　结束：/结束 {b.id}",
    }]
    if b.members:
        sections[0]["hint"] += f"　队长移交并退出：/集结队长退出并移交 #{b.id} <队员编号>"
    if b.waitlist:
        sections.append({
            "title": "候补", "kind": "chips", "placeholder": "",
            "entries": [f"候补 {i} · {m.name}" for i, m in enumerate(b.waitlist, 1)],
            "hint": "有人退出时按顺序自动转正",
        })
    return {
        "title": f"集结 #{b.id} · {b.kind}",
        "subtitle": b.note or None,
        "tags": [{"text": "已满员", "level": "good"} if full else {"text": "招募中", "level": "warn"}],
        "facts": facts,
        "sections": sections,
        "notice": notice,
        "notice_level": "good" if notice else None,
        "source": "舰队集结",
    }


def beacon_list_context(beacons: Sequence[Beacon], group_names: dict[str, str] | None = None) -> dict[str, Any]:
    """集结列表；给了 group_names 时是私聊管理用的「全部群」列表，多一列群名。"""
    rows = []
    for b in beacons:
        quota = f"{len(b.members)}/{b.size}" if b.size else f"{len(b.members)} 人"
        if b.waitlist:
            quota += f" +{len(b.waitlist)} 候补"
        row = [
            _cell(f"#{b.id}", cls="price"),
            _cell(b.kind, b.note[:24] if b.note else None),
            _cell(b.creator.name),
            _cell(quota, cls="good" if b.status == FULL else None),
            _cell(when_text(b.start_at) if b.start_at else "未定"),
        ]
        if group_names is not None:
            row.insert(1, _cell(group_names.get(b.group_id) or b.group_id))
        rows.append(row)
    headers = ["编号", "类型", "队长", "已报名", "开始"]
    num = [3, 4]
    hint = "报名：/加入 <集结编号>　查看队员：/集结名单 #集结编号　发起：/集结 <类型> [人数] [时间] [说明]"
    if group_names is not None:
        headers.insert(1, "群")
        num = [4, 5]
        hint = "/集结 <编号> 详情　/结束 <编号|全部>　/改时间 <编号> <时间|取消>　/移出 <编号> <名字或QQ>"
    return {
        "title": "进行中的集结" if group_names is None else "全部群的集结",
        "caption": f"共 {len(beacons)} 个",
        "sections": [{
            "title": "集结列表", "kind": "table", "headers": headers, "num": num,
            "rows": rows, "empty": "本群现在没有进行中的集结" if group_names is None else "现在没有进行中的集结",
            "hint": hint,
        }],
        "source": "舰队集结",
    }


# ---------- KOOK 语音服务器 ----------

def kook_context(cfg: dict[str, Any], qr: str | None = None) -> dict[str, Any]:
    """/kook 的卡片：服务器名、服务器号 / 邀请码、邀请链接（有的话附二维码）、怎么加入。"""
    server_id = str(cfg.get("server_id") or "").strip()
    invite = str(cfg.get("invite") or "").strip()
    how = [str(x) for x in cfg.get("lines") or []] or [
        "打开 KOOK（电脑、手机都行），点左侧的「+」→「加入服务器」",
        f"输入邀请码 {server_id}" if server_id else "输入邀请码",
        "进去之后挑个语音频道就能开黑",
    ]
    sections: list[dict[str, Any]] = []
    if qr:
        sections.append({"title": "扫码加入", "kind": "qr", "src": qr, "lines": ["用 KOOK 手机版扫一扫", invite]})
    sections.append({"title": "怎么加入", "kind": "text", "paragraphs": how})
    facts = [_fact("服务器号 / 邀请码", server_id or None)]
    if invite:
        facts.append(_fact("邀请链接", invite))
    return {
        "title": str(cfg.get("name") or "KOOK 语音"),
        "subtitle": "KOOK 语音服务器",
        "caption": str(cfg.get("caption") or "组队开黑、跑任务上语音"),
        "facts": facts,
        "sections": sections,
        "source": "KOOK",
    }


# ---------- 邀请奖励 / 礼宾奖励（data/sc_rewards.yaml） ----------

def _progress_rows(tiers: list[tuple[float, list[dict[str, Any]]]], have: float | None) -> list[list[dict[str, Any]]]:
    """每档一行；给了当前进度时，达到的标「已达成」，下一档标还差多少。"""
    rows, marked_next = [], False
    for need, cells in tiers:
        if have is None:
            rows.append(cells)
            continue
        if have >= need:
            state = _cell("已达成", cls="good nowrap")
        elif not marked_next:
            state, marked_next = _cell("下一档", cls="price nowrap"), True
        else:
            state = _cell("")
        rows.append(cells + [state])
    return rows


def _pic(images: dict[str, str] | None, rest: list[Any]) -> dict[str, Any]:
    """配图那一格（每档最后一项是 Wiki 图片文件名，images 是文件名 → data URI）。"""
    uri = (images or {}).get(str(rest[0])) if rest else None
    return {"v": "", "sub": None, "cls": "pic", "img": uri}


def reward_images(data: dict[str, Any]) -> list[str]:
    """邀请 / 礼宾数据里所有的配图文件名（每档最后一项是图片文件名时）。"""
    return [str(row[-1]) for key in ("tiers", "legacy") for row in data.get(key) or []
            if str(row[-1]).lower().endswith((".jpg", ".jpeg", ".png", ".webp"))]


def referral_context(data: dict[str, Any], recruits: int | None = None, images: dict[str, str] | None = None) -> dict[str, Any]:
    tiers = [(int(n), [_pic(images, rest), _cell(f"{n} 人", cls="price nowrap"), _cell(str(reward))])
             for n, reward, *rest in data.get("tiers") or []]
    headers = ["", "邀请人数", "奖励"] + (["进度"] if recruits is not None else [])
    facts = [_fact("奖励档位", f"{len(tiers)} 档"), _fact("资料更新", data.get("updated"))]
    notice = None
    if recruits is not None:
        nxt = next((n for n, _ in tiers if n > recruits), None)
        facts.insert(0, _fact("已邀请", f"{recruits} 人"))
        notice = f"再邀请 {nxt - recruits} 人到下一档（{nxt} 人）" if nxt else "所有档位都拿满了"
    since = data.get("legacy_since") or "2025-07-02"
    sections = [
        {"title": "新版奖励", "note": f"{since} 起", "kind": "table", "headers": headers, "num": [],
         "rows": _progress_rows(tiers, recruits), "hint": "查自己的进度：/邀请奖励 <已邀请人数>"},
    ]
    if legacy := data.get("legacy"):
        old = [(int(n), [_pic(images, rest), _cell(f"{n} 人", cls="price nowrap"), _cell(str(zh), str(en)), _cell(str(reward))])
               for n, en, zh, reward, *rest in legacy]
        sections.append({
            "title": "旧版奖励（军衔制）", "note": f"{since} 前成功邀请过人的玩家保留", "kind": "table",
            "headers": ["", "邀请人数", "军衔", "奖励"] + (["进度"] if recruits is not None else []), "num": [],
            "rows": _progress_rows(old, recruits), "hint": "老玩家之后的新邀请，新旧两套同时计数",
        })
    sections.append({"title": "规则", "kind": "text", "paragraphs": [str(x) for x in data.get("rules") or []]})
    return {
        "title": "邀请奖励",
        "subtitle": "Referral Program",
        "caption": "邀请新玩家加入星际公民，按成功邀请的人数解锁奖励；分新版和旧版两套",
        "facts": facts,
        "sections": sections,
        "notice": notice,
        "source": f"数据：{data.get('source') or 'Star Citizen Wiki'}（以 RSI 官网为准）",
    }


def concierge_context(data: dict[str, Any], spent: float | None = None, images: dict[str, str] | None = None) -> dict[str, Any]:
    tiers = [
        (float(usd), [_pic(images, rest), _cell(f"${num(usd)}", cls="price nowrap"), _cell(str(zh), str(en)), _cell(str(reward))])
        for usd, en, zh, reward, *rest in data.get("tiers") or []
    ]
    headers = ["", "累计消费", "称号", "奖励"] + (["进度"] if spent is not None else [])
    facts = [_fact("入门门槛", f"${num(tiers[0][0])}" if tiers else None), _fact("资料更新", data.get("updated"))]
    notice = None
    if spent is not None:
        reached = [t for t in data.get("tiers") or [] if spent >= float(t[0])]
        nxt = next((t for t in data.get("tiers") or [] if spent < float(t[0])), None)
        facts.insert(0, _fact("当前称号", f"{reached[-1][2]}（{reached[-1][1]}）" if reached else "还没进礼宾"))
        notice = (f"再消费 ${num(float(nxt[0]) - spent)} 升到{nxt[2]}（{nxt[1]}）" if nxt else "已经是最高档了")
    return {
        "title": "礼宾奖励",
        "subtitle": "Concierge · Chairman's Club",
        "caption": "按 RSI 官网累计消费升级的礼宾档位和奖励",
        "facts": facts,
        "sections": [
            {"title": "礼宾档位", "kind": "table", "headers": headers, "num": [], "rows": _progress_rows(tiers, spent),
             "hint": "查自己的档位：/礼宾 <累计消费美元>"},
            {"title": "说明", "kind": "text", "paragraphs": [str(x) for x in data.get("rules") or []]},
        ],
        "notice": notice,
        "source": f"数据：{data.get('source') or 'Star Citizen Wiki'}（以 RSI 官网为准）",
    }


# ---------- 节日倒计时（data/sc_festivals.yaml） ----------

def _span(start: Any, end: Any) -> str:
    week = "一二三四五六日"
    if start == end:
        return f"{start.month}月{start.day}日 周{week[start.weekday()]}"
    return f"{start.month}/{start.day} ~ {end.month}/{end.day}"


def festivals_context(items: Sequence[Any], today: Any, images: dict[str, str] | None = None, query: str = "") -> dict[str, Any]:
    rows = []
    for o in items:
        f = o.festival
        status = o.status(today)
        rows.append([
            _pic(images, [f.get("image")] if f.get("image") else []),
            _cell(str(f.get("name") or ""), str(f.get("en") or "")),
            _cell(str(f.get("desc") or "")),
            {**_cell(_span(o.start, o.end), ("农历新年" if f.get("when") == "lunar" else "固定日期") if o.exact and o.start == o.end
                                         else ("官方公布" if o.exact else "往年时间，待官宣")),
             "cls": "nowrap"},
            _cell(status, cls=("good nowrap" if "进行中" in status or "今天" in status else "price nowrap")),
        ])
    nxt = items[0] if items else None
    facts = [_fact("最近的节日", str(nxt.festival.get("name")) if nxt else None), _fact("倒计时", nxt.status(today) if nxt else None)]
    return {
        "title": "节日倒计时" if not query else f"节日倒计时 · {query}",
        "subtitle": "星际公民 · UEE 节日与 RSI 活动",
        "caption": f"按北京时间计算 · 今天是 {today.month}月{today.day}日",
        "facts": facts,
        "sections": [{
            "title": "接下来的节日", "kind": "table", "headers": ["", "节日", "简介", "日期", "倒计时"], "num": [],
            "rows": rows, "empty": f"没有找到「{query}」" if query else "暂无节日数据",
            "hint": "查某个节日：/节日 <名字>，例如 /节日 航空航天博览会",
        }],
        "source": "数据：Star Citizen Wiki、RSI 官网公告（官方公布了当年日期的自动用官方日期，其余按往年时间估计）",
    }


# ---------- 行政机库（data/sc_exec_hangar.yaml） ----------

def _mins(delta: Any) -> str:
    total = max(0, int(delta.total_seconds() // 60))
    return f"{total // 60} 小时 {total % 60} 分钟" if total >= 60 else f"{total} 分钟"


def exec_hangar_context(state: Any, now: Any, windows: list[tuple[Any, Any]], cfg: dict[str, Any]) -> dict[str, Any]:
    bj = lambda d: d.astimezone(TZ)  # noqa: E731
    left = state.next_change - now
    greens = state.lights.count("green")
    if state.online:
        light_text = f"{greens} 盏绿灯，每 12 分钟灭一盏" if greens else "绿灯已全灭，马上关闭"
    else:
        light_text = f"{greens} 盏变绿，每 24 分钟再亮一盏，5 盏全绿时开放"
    rows = []
    for i, (start, end) in enumerate(windows):
        current = state.online and i == 0
        rows.append([
            _cell(f"{when_text(start.timestamp())} ~ {bj(end):%H:%M}"),
            _cell("开放中" if current else f"{_mins(start - now)}后", cls="good nowrap" if current else "price nowrap"),
        ])
    return {
        "title": "行政机库",
        "subtitle": "PYAM Executive Hangar · 派罗星系",
        "caption": f"按北京时间 · 查询于 {bj(now):%H:%M}",
        "tags": [{"text": "开放中", "level": "good"} if state.online else {"text": "已关闭", "level": "warn"}],
        "facts": [
            _fact("距离关闭" if state.online else "距离开放", _mins(left)),
            _fact("关闭时间" if state.online else "开放时间", f"{bj(state.next_change):%H:%M:%S}"),
        ],
        "sections": [
            {"title": "指示灯", "kind": "lights", "lights": list(state.lights), "text": light_text},
            {"title": "接下来的开放时间", "kind": "table", "headers": ["开放时段", "还有"], "num": [], "rows": rows},
            {"title": "说明", "kind": "text", "paragraphs": [
                f"周期：开放 {cfg['online_minutes']} 分钟 → 关闭 {cfg['offline_minutes']} 分钟，循环往复",
                "开放时把在争夺区拿到的 7 块电脑板插进管道上的插槽，就能领取机库里的行政版舰船",
                "领船后 10 分钟机库门会关上，门关时还在里面的人和船都会被摧毁",
            ]},
        ],
        "source": f"按 {cfg.get('game_version') or ''} 版本的周期推算，实际可能有几分钟误差；对不上时可以私聊守岸人校准",
    }


# ---------- 官网舰船升级（CCU / WB）----------

def _usd(v: float | None) -> str:
    return f"${v:,.0f}" if v is not None and float(v).is_integer() else (f"${v:,.2f}" if v is not None else "-")


def _ship_cell(ship: Any, zh: dict[str, str]) -> dict[str, Any]:
    name = zh.get(ship.name)
    return _cell(name or ship.name, ship.name if name else None)


def _stock(ship: Any) -> dict[str, Any]:
    if not ship.limited:
        return _cell("不限量")
    return _cell(f"限量 {ship.stock}" if ship.stock else "限量", cls="warn nowrap")


def ccu_wb_context(ships: Sequence[Any], zh: dict[str, str], now: Any) -> dict[str, Any]:
    wb = sorted((s for s in ships if s.warbond), key=lambda s: (-(s.msrp - s.warbond), s.msrp))
    targets = sum(1 for s in ships if s.standard or s.warbond)
    rows = [[
        _ship_cell(s, zh),
        {**_cell(_usd(s.msrp)), "cls": "nowrap"},
        {**_cell(_usd(s.warbond)), "cls": "good nowrap"},
        {**_cell(f"省 {_usd(s.msrp - s.warbond)}", f"{(s.msrp - s.warbond) / s.msrp:.0%}" if s.msrp else None), "cls": "good nowrap"},
        _cell("可以" if s.standard else "只有 WB"),
        _stock(s),
    ] for s in wb]
    return {
        "title": "官网实时 WB CCU",
        "subtitle": "RSI 舰船升级商店 · 战争债券（Warbond）价",
        "caption": f"实时查询于 {now:%H:%M:%S}（北京时间）· 只列官网此刻真能买的 · 美元，不含税",
        "facts": [_fact("WB 在售", f"{len(wb)} 艘"), _fact("能升级过去的船", f"{targets} 艘")],
        "sections": [{
            "title": "WB 升级目标", "note": "按省得多少排序", "kind": "table",
            "headers": ["目标舰船", "官网估值", "WB 估值", "比原价", "普通升级", "库存"], "num": [],
            "rows": rows, "empty": "官网此刻没有 WB 升级在卖",
            "hint": "全部在售的船：/ccu　算两艘船之间的升级差价：/ccu <起点船> <目标船>，例如 /ccu 300i 卡拉克",
        }, {
            "title": "说明", "kind": "text", "paragraphs": [
                "升级差价 = 目标船的升级价 − 起点船的官网价；只能往更贵的船升",
                "WB（战争债券）价只能用新钱（信用卡等）买，不能用商店积分，比普通升级便宜",
            ],
        }],
        "source": "数据：RSI 官网舰船升级商店（实时，以官网结算价为准）",
    }


_STORE_LEVEL = {"high": "充足", "medium": "一般", "low": "紧张", "very_low": "快没了", "out": "售罄"}


def store_base_name(name: str) -> str:
    """官网商品名去掉保险后缀：「890 Jump - 10 Year」→「890 Jump」。"""
    return re.sub(r"\s+-\s+(?:\d+\s*(?:Year|Month)s?|LTI|Lifetime.*)\s*$", "", name, flags=re.I).strip()


def _insurance(name: str) -> str | None:
    if re.search(r"\bLTI\b|Lifetime", name, re.I):
        return "终身保险"
    m = re.search(r"(\d+)\s*(Year|Month)", name, re.I)
    return f"{m.group(1)} {'年' if m.group(2).lower() == 'year' else '个月'}保险" if m else None


def _store_stock(ship: Any) -> dict[str, Any]:
    if not ship.available:
        return _cell("售罄", cls="bad nowrap")
    if ship.unlimited:
        return _cell("不限量")
    return _cell("限量", _STORE_LEVEL.get(str(ship.level or "").lower()), cls="warn nowrap")


def warbond_context(store: Sequence[Any], upgrades: Sequence[Any], zh: dict[str, str],
                    images: dict[str, str], now: Any) -> dict[str, Any]:
    """/wb：官网现在的战争债券（WB）—— 整船 WB 和 WB 升级两部分。"""
    normal = {s.name.casefold(): s.price for s in store if not s.warbond}
    msrp = {u.name.casefold(): u.msrp for u in upgrades if u.msrp}

    def original(s: Any) -> float | None:
        return normal.get(s.name.casefold()) or msrp.get(store_base_name(s.name).casefold())

    ships = []
    for s in (s for s in store if s.warbond):
        orig = original(s)
        ships.append((s, orig if orig and orig > s.price else None))
    ships.sort(key=lambda p: (-((p[1] or p[0].price) - p[0].price), -p[0].price))
    ship_rows = []
    for s, orig in ships:
        base = store_base_name(s.name)
        name = zh.get(base)
        sub = " · ".join(x for x in (s.name if name else None, _insurance(s.name)) if x)
        ship_rows.append([
            {"v": "", "sub": None, "cls": "pic", "img": images.get(s.image or "")},
            _cell(name or s.name, sub or None),
            {**_cell(_usd(s.price)), "cls": "good nowrap"},
            {**_cell(_usd(orig) if orig else "-"), "cls": "nowrap"},
            _cell(f"省 {_usd(orig - s.price)}", f"{(orig - s.price) / orig:.0%}", "good nowrap") if orig else _cell("-"),
            _store_stock(s),
        ])
    wb_up = sorted((u for u in upgrades if u.warbond), key=lambda u: (-(u.msrp - u.warbond), u.msrp))
    up_rows = [[
        _ship_cell(u, zh),
        {**_cell(_usd(u.msrp)), "cls": "nowrap"},
        {**_cell(_usd(u.warbond)), "cls": "good nowrap"},
        {**_cell(f"省 {_usd(u.msrp - u.warbond)}", f"{(u.msrp - u.warbond) / u.msrp:.0%}" if u.msrp else None),
         "cls": "good nowrap"},
        _stock(u),
    ] for u in wb_up]
    best = max([(o - s.price) for s, o in ships if o] + [(u.msrp - u.warbond) for u in wb_up], default=0)
    facts = [_fact("WB CCU 在售", f"{len(wb_up)} 个"), _fact("整船 WB 在售", f"{len(ships)} 个")]
    if best > 0:
        facts.append(_fact("最多省", _usd(best)))
    return {
        "title": "官网 WB 整船与升级",
        "subtitle": "RSI 商店 · 战争债券（Warbond）",
        "caption": f"查询于 {now:%H:%M:%S}（北京时间）· 美元，税费以结算为准",
        "facts": facts,
        "sections": [{
            "title": "WB CCU（WB 升级）", "note": "从便宜的船升级过去，按省得多少排", "kind": "table",
            "headers": ["目标舰船", "官网估值", "WB 估值", "比原价", "库存"], "num": [],
            "rows": up_rows, "empty": "官网此刻没有 WB 升级在卖",
            "hint": "算从你的船升过去要补多少：/ccu <起点船> <目标船>，例如 /ccu 黑弯刀 银河",
        }, {
            "title": "同时在卖的整船 WB", "note": "直接买整艘船（带保险）", "kind": "table",
            "headers": ["", "舰船", "WB 价", "普通价", "比普通价", "库存"], "num": [],
            "rows": ship_rows, "empty": "官网此刻没有 WB 整船在卖",
        }, {
            "title": "说明", "kind": "text", "paragraphs": [
                "WB（战争债券）只能用新钱（信用卡、PayPal 等）买，不能用商店积分，所以比普通价便宜",
                "整船 WB 是一艘新船带保险；WB 升级是把已有的船换成目标船，保险跟着原来那艘船走",
                "限量的卖完就没了，库存档位是官网给的大概数字",
            ],
        }],
        "source": "数据：RSI 官网舰船升级商店和商店整船（每次现查，以官网结算价为准）",
    }


def ccu_path_context(src: Any, dst: Any, zh: dict[str, str], now: Any) -> dict[str, Any]:
    name = lambda s: zh.get(s.name) or s.name  # noqa: E731
    facts = [_fact("起点", f"{name(src)}（{_usd(src.msrp)}）"), _fact("目标", f"{name(dst)}（{_usd(dst.msrp)}）")]
    lines, notice, level = [], None, None
    if dst.msrp <= src.msrp:
        notice, level = "升级只能往更贵的船升：目标船的价格要比起点船高", "bad"
    elif not (dst.standard or dst.warbond):
        notice, level = f"{name(dst)} 现在不能通过升级获得（官网没有开放升级到这艘船）", "bad"
    else:
        if dst.standard:
            facts.append(_fact("普通升级", _usd(dst.standard - src.msrp)))
        if dst.warbond:
            facts.append(_fact("WB 升级", _usd(dst.warbond - src.msrp)))
            if dst.standard:
                lines.append(f"WB 比普通升级省 {_usd(dst.standard - dst.warbond)}，但只能用新钱买")
        if dst.limited:
            lines.append(f"目标船的升级是限量的{f'（剩 {dst.stock}）' if dst.stock else ''}，卖完就没了")
        notice, level = "可以直接升级", "good"
    return {
        "title": f"{name(src)} → {name(dst)}",
        "subtitle": "舰船升级（CCU）差价",
        "caption": f"实时查询于 {now:%H:%M}（北京时间）· 价格为美元，不含税",
        "facts": facts,
        "sections": [{"title": "说明", "kind": "text", "paragraphs": lines + [
            "差价 = 目标船的升级价 − 起点船的官网价；起点船当初的购买价不影响升级差价"]}],
        "notice": notice,
        "notice_level": level,
        "source": "数据：RSI 官网舰船升级商店（实时，以官网结算价为准）",
    }


# ---------- 官方更新：补丁说明和 Comm-Link ----------

_CHANNEL_ZH = {"LIVE": "正式服", "PTU": "测试服", "EPTU": "测试服（早期）", "Evocati": "内测", "Hotfix": "热修复"}


def official_brief_context(message: str) -> dict[str, Any]:
    """从队列中保留的完整文字恢复卡片，重试和升级前的消息也能绘制。"""
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    heading = lines.pop(0) if lines else ""
    category, separator, title = heading.removeprefix("【").partition("】")
    if not separator:
        category, title = "RSI 官网资讯", heading
    url = lines.pop() if lines and lines[-1].startswith("https://") else ""
    original = lines.pop(0) if lines and lines[0].startswith("原题：") else ""
    sections = []
    if category == "RSI 商店变动":
        url = url or "https://robertsspaceindustries.com/pledge/"
        # 每个商品行已经使用官方商店快照生成的状态与价格。分列前先区分整船和升级目标估值。
        body = []
        for kind in ("整船 WB", "WB CCU"):
            rows = []
            for line in lines:
                if line.startswith(kind + " "):
                    status, sep, label = line[len(kind) + 1:].partition("｜")
                    if sep:
                        rows.append([_cell(status), _cell(label)])
                        body.append(line)
            if rows:
                sections.append({"kind": "table", "title": kind, "headers": ["变动", "商品"],
                                 "rows": rows, "num": []})
        lines = [line for line in lines if line not in body]
    body_title = ""
    if lines[:1] == ["原文要点"] and len(lines) > 1:
        body_title = lines.pop(0)
    if category in ("游戏补丁", "官网资讯", "测试服公告") and lines and all(line.startswith("• ") for line in lines):
        groups = []
        for line in lines:
            point = line.removeprefix("• ").strip()
            label, divider, detail = point.partition("｜")
            if not (divider and detail.strip() and 0 < len(label.strip()) <= 12):
                label, detail = "", point
            label = label.strip()
            if not groups or groups[-1]["label"] != label:
                groups.append({"label": label, "points": []})
            groups[-1]["points"].append(detail.strip())
        sections.append({"kind": "brief", "title": body_title, "groups": groups})
    elif lines:
        sections.append({"kind": "text", "title": body_title, "paragraphs": [line.removeprefix("• ") for line in lines]})
    source = {"游戏补丁": "RSI Spectrum", "测试服公告": "CIG Spectrum · SC Feed 转录",
              "官网资讯": "RSI Comm-Link", "RSI 商店变动": "RSI 公开商店"}
    return {"title": title.strip() or category, "subtitle": original or (category if title.strip() else ""),
            "sections": sections, "source": source.get(category, "RSI 官网"), "official_url": url,
            "url_label": "官方商店" if category == "RSI 商店变动" else "官方原文"}


def official_query_text(context: dict[str, Any]) -> str:
    """渲染不可用时，从刚查询的同一批字段构建可在群内发送的文字。"""
    lines = [context["title"]]
    for section in context.get("sections", []):
        if section.get("title"):
            lines.append(section["title"])
        if section["kind"] == "table":
            lines.append(" · ".join(x for x in section["headers"] if x))
            rows = section["rows"]
            lines.extend(" · ".join(str(cell["v"]) for cell in row if cell.get("v")) for row in rows)
            if not rows and section.get("empty"):
                lines.append(section["empty"])
        elif section["kind"] == "brief":
            for group in section["groups"]:
                if group["label"]:
                    lines.append(group["label"])
                lines.extend(group["points"])
        else:
            lines.extend(section.get("paragraphs", []))
    output = []
    used = 0
    for line in lines:
        size = len(line.encode("utf-8")) + 1
        if used + size > 1840:
            output.append("篇幅所限，其余内容请查看 RSI 官网。")
            break
        used += size
        output.append(line)
    return "\n".join(output)


def patch_summary_context(note: Any, summary: Any, now: Any) -> dict[str, Any]:
    """一篇补丁说明的中文翻译总结（本机大模型写的）。"""
    channel = _CHANNEL_ZH.get(note.channel or "", note.channel or "")
    sections = []
    if summary.overview:
        sections.append({"title": "概括", "kind": "text", "paragraphs": [summary.overview]})
    for title, items in summary.sections:
        sections.append({"title": title, "kind": "text", "paragraphs": [f"· {x}" for x in items]})
    return {
        "title": f"补丁 {note.version or ''} {channel}".strip() + " · 中文总结",
        "subtitle": note.title,
        "caption": f"发布于 {_ago(note.created)} · 查询于 {now:%m-%d %H:%M}（北京时间）",
        "sections": sections,
        "notice": "由守岸人用本机 AI 翻译总结，只挑了重点，细节和准确说法以官方原文为准",
        "source": f"原文：{note.url}",
    }


def news_context(notes: Sequence[Any], links: Sequence[Any], images: dict[str, str], now: Any, title: str = "官方更新") -> dict[str, Any]:
    note_rows = [[
        _cell(f"{n.version or '-'}", _CHANNEL_ZH.get(n.channel or "", n.channel)),
        _cell(n.title),
        {**_cell(_ago(n.created)), "cls": "nowrap"},
    ] for n in notes]
    link_rows = [[
        _pic(images, [l.image] if l.image else []),
        _cell(l.title, l.summary[:60] + "…" if l.summary and len(l.summary) > 60 else l.summary),
        {**_cell(_ago_text(l.ago)), "cls": "nowrap"},
    ] for l in links]
    live = next((n for n in notes if n.channel == "LIVE"), None)
    ptu = next((n for n in notes if n.channel in ("PTU", "EPTU")), None)
    sections = []
    if note_rows:
        sections.append({"title": "补丁说明", "kind": "table", "headers": ["版本", "标题", "发布"], "num": [], "rows": note_rows})
    if link_rows:
        sections.append({"title": "Comm-Link 新闻", "kind": "table", "headers": ["", "标题", "发布"], "num": [], "rows": link_rows})
    return {
        "title": title,
        "subtitle": "RSI 补丁说明 · Comm-Link 新闻",
        "caption": f"查询于 {now:%H:%M}（北京时间）",
        "facts": [_fact("正式服", live.version if live else None), _fact("测试服", ptu.version if ptu else None)],
        "sections": sections,
        "source": "数据：RSI 官网 Spectrum 补丁说明板块、Comm-Link",
    }


def _ago_text(text: str | None) -> str:
    """官网的「12 hours ago」「1 day ago」→「12 小时前」「1 天前」。"""
    if not text:
        return "-"
    units = {"second": "秒", "minute": "分钟", "hour": "小时", "day": "天", "week": "周", "month": "个月", "year": "年"}
    m = re.match(r"(\d+|an?)\s+(second|minute|hour|day|week|month|year)s?\s+ago", text.strip(), re.I)
    if not m:
        return text
    n = "1" if m.group(1).lower() in ("a", "an") else m.group(1)
    return f"{n} {units[m.group(2).lower()]}前"


def ccu_sale_context(ships: Sequence[Any], zh: dict[str, str], now: Any) -> dict[str, Any]:
    """官网现在能升级过去（在售）的船，按官网价分档；有 WB 价的标出来。"""
    sale = sorted((s for s in ships if s.standard or s.warbond), key=lambda s: (s.msrp, s.name))
    bands = [(0, 100, "$100 以下"), (100, 200, "$100 ~ $200"), (200, 400, "$200 ~ $400"), (400, 10 ** 9, "$400 以上")]
    sections = []
    for low, high, title in bands:
        entries = []
        for s in sale:
            if not (low <= s.msrp < high):
                continue
            tag = f"{zh.get(s.name) or s.name} {_usd(s.msrp)}"
            if s.warbond:
                tag += f"（WB {_usd(s.warbond)}）"
            if s.limited:
                tag += " 限量"
            entries.append(tag)
        if entries:
            sections.append({"title": title, "note": f"{len(entries)} 艘", "kind": "chips", "placeholder": "", "entries": entries})
    if sections:
        sections[-1]["hint"] = "算升级差价：/ccu <起点船> <目标船>　打折的 WB 升级：/wbccu"
    return {
        "title": "官网在售的舰船",
        "subtitle": "RSI 舰船升级商店 · 现在能升级过去的船",
        "caption": f"实时查询于 {now:%H:%M}（北京时间）· 价格为美元，不含税",
        "facts": [_fact("在售", f"{len(sale)} 艘"), _fact("其中有 WB 价", f"{sum(1 for s in sale if s.warbond)} 艘")],
        "sections": sections or [{"title": "在售舰船", "kind": "text", "paragraphs": ["现在官网没有开放升级的船"]}],
        "source": "数据：RSI 官网舰船升级商店（实时，以官网结算价为准）",
    }


# ---------- 船厂 ----------

_SIZE_NAMES = {0: "载具", 1: "小型（1 级）", 2: "小型（2 级）", 3: "中型（3 级）", 4: "大型（4 级）", 5: "主力舰（5 级）", 6: "主力舰（6 级）"}


def manufacturer_list_context(makers: Sequence[dict[str, Any]]) -> dict[str, Any]:
    entries = [f"{m.get('zh') or m.get('en') or m['code']} {len(m['ships'])} 艘"
               + (f"（+{len(m.get('concepts') or [])} 概念）" if m.get("concepts") else "")
               for m in makers if m["ships"] or m.get("concepts")]
    return {
        "title": "船厂",
        "subtitle": "星际公民的舰船制造商",
        "caption": f"共 {len(entries)} 家，按旗下舰船数量排序",
        "sections": [{"title": "全部船厂", "kind": "chips", "placeholder": "", "entries": entries,
                      "hint": "查某一家：/船厂 <名字>，例如 /船厂 铁砧、/船厂 德雷克、/船厂 RSI"}],
        "source": "数据：Star Citizen Wiki · 游戏简体中文翻译",
    }


def _store_price(prices: dict[str, float], name: str) -> float | None:
    """官网升级商店里的价格；游戏数据里有的船名带厂商前缀（「MISC Prospector」），商店里没有，去掉再找一次。"""
    key = name.casefold()
    return prices.get(key) or (prices.get(key.split(" ", 1)[1]) if " " in key else None)


def manufacturer_context(maker: dict[str, Any], prices: dict[str, float]) -> dict[str, Any]:
    ships = maker["ships"]
    # 中文名开头一般带着厂商简称（「德雷克 黑弯刀」），在船厂卡片里去掉；简称取最常见的那个开头词，
    # 别的船名里的空格（「黑弯刀 焰火联合 行政版」）不动
    firsts = Counter(x["zh"].split(" ", 1)[0] for x in ships if x["zh"] and " " in x["zh"])
    short = firsts.most_common(1)[0][0] if firsts and firsts.most_common(1)[0][1] >= 2 else None
    groups: dict[str, list[str]] = {}
    for s in ships:
        label = "地面载具" if s["ground"] else _SIZE_NAMES.get(s["size"] or 0, f"{s['size']} 级")
        name = s["zh"] or s["name"]
        if short and name.startswith(short + " "):
            name = name[len(short) + 1:]
        price = _store_price(prices, s["name"])
        groups.setdefault(label, []).append(f"{name} ${price:,.0f}" if price else name)
    on_sale = sum(1 for s in ships if _store_price(prices, s["name"]))
    sections: list[dict[str, Any]] = []
    if maker.get("desc"):
        sections.append({"title": "简介", "kind": "text", "indent": True, "paragraphs": [p for p in maker["desc"].split("\n") if p.strip()]})
    order = list(_SIZE_NAMES.values()) + ["地面载具"]
    for label in sorted(groups, key=lambda g: order.index(g) if g in order else 99):
        sections.append({"title": label, "note": f"{len(groups[label])} 艘", "kind": "chips", "placeholder": "", "entries": groups[label]})
    concepts = maker.get("concepts") or []
    if concepts:
        chips = []
        for c in concepts:
            name = c["zh"] or c["name"]
            if short and name.startswith(short + " "):
                name = name[len(short) + 1:]
            chips.append(f"{name} ${c['msrp']:,.0f}" if c.get("msrp") else f"{name}（未开售）")
        sections.append({"title": "概念船", "note": f"{len(concepts)} 艘，还没进游戏", "kind": "chips", "placeholder": "", "entries": chips})
    sections[-1]["hint"] = "价格是官网现在的售价；查某艘船（包括概念船）：/船 <船名>"
    facts = [_fact("游戏里的舰船", f"{len(ships)} 艘"), _fact("官网在售", f"{on_sale} 艘")]
    if concepts:
        facts.append(_fact("概念船", f"{len(concepts)} 艘"))
    return {
        "title": maker.get("zh") or maker.get("en") or maker["code"],
        "subtitle": f"{maker.get('en') or ''} · {maker['code']}".strip(" ·"),
        "caption": f"旗下 {len(ships)} 艘舰船和载具" + (f"，另有 {len(concepts)} 艘概念船" if concepts else ""),
        "facts": facts,
        "sections": sections,
        "source": "数据：Star Citizen Wiki · 游戏简体中文翻译 · RSI 官网升级商店",
    }
