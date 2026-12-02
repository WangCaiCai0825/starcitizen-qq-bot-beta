"""生成图片卡片（带当日缓存），以及每天预先生成全部卡片。

指令和定时任务共用这里的函数，保证群里发出的图和预先生成的是同一张。
"""

import asyncio
from pathlib import Path
import logging
from datetime import datetime
from typing import Any

import segno

from .blueprints import blueprint_context
from .brand import card_brand, variant
from .card_cache import CardCache
from .cards import _env, concept_card_context, npc_card_context, render_catalog_card, render_item_card, render_ship_card, ship_card_context
from .catalog import CATEGORIES, MAX_ROWS, Category, Group, build_rows, catalog_entries, paginate
from .item_cards import item_card_context
from .ship_detail import render_ship_detail, ship_detail_context
from .ship_modules import modules_for
from . import panels
from .beacons import Beacon
from .panels import render_panel
from .renderer import DEFAULT_SCALE, get_renderer
from .errors import DataSourceError
from .sources import rsi_store, rsi_web
from .service import CommodityRef, ItemRef, SCService, VehicleRef
from .sources.rsi_status import ServerStatus
from .sources.rsi_web import Citizen, Organization

logger = logging.getLogger("scdata")

# 清单图很长，用 1.5 倍像素密度控制体积
CATALOG_SCALE = 1.5
CITIZEN_NOT_FOUND = "未查询到该玩家，请检查输入的ID"


def _generated_at() -> str:
    """卡片页脚的生成时间，按北京时间（电脑本地时区不一定是北京）。"""
    from .beacons import TZ

    return datetime.now(TZ).strftime("%m-%d %H:%M")


async def _brand(svc: SCService | None = None, *, local_only: bool = False) -> dict | None:
    """黑海岸 · 守岸人主题的素材；设置成原样式时返回 None（模板按原来的样子画）。"""
    if svc is None:
        from . import get_service

        svc = get_service()
    if svc.settings.card_theme != "shore":
        return None
    return card_brand()


def card_cache(svc: SCService) -> CardCache:
    return svc.card_cache


async def ship_card(svc: SCService, ref: VehicleRef, story: bool = False) -> bytes | None:
    """一艘船的卡片图片；Wiki 没有这艘船的数据时返回 None。"""

    async def render() -> list[bytes]:
        detail = await svc.vehicle_detail(ref)
        if not detail:
            return []
        loc = await svc.localization()
        if ref.concept:
            return [await get_renderer().screenshot(render_ship_card(await _concept_context(svc, ref, detail, story)))]
        background = None
        if story:
            # 优先用汉化组的游戏内介绍，没有时退回 Wiki 的中文介绍
            background = loc.vehicle_desc(ref.class_name) or (detail.get("game_description") or {}).get("zh_CN")
        context = ship_card_context(detail, ref.zh, await svc.size_class_stats(), loc.zh_for_en, background)
        context["mission_modules"] = modules_for(ref)
        images = detail.get("images") or []
        context["image"] = await svc.image_data_uri(images[0].get("original_url") if images else None)
        context["generated_at"] = _generated_at()
        context["brand"] = await _brand(svc)
        return [await get_renderer().screenshot(render_ship_card(context))]

    pages = await card_cache(svc).get_or_create(f"ship_{ref.slug}{'_story' if story else ''}{variant()}", render)
    return pages[0] if pages else None


async def _loaner_names(svc: SCService, detail: dict) -> list[str]:
    """借用船列表，能找到中文名的用中文名（去掉厂商）。"""
    names: list[str] = []
    for loaner in detail.get("loaner") or []:
        found = await svc.vehicle_by_id(loaner.get("slug") or "")
        name = (found.zh.split(" ", 1)[-1] if found and found.zh else None) or loaner.get("name")
        if name and name not in names:
            names.append(name)
    return names


async def ship_detail_cards(svc: SCService, ref: VehicleRef, story: bool = False) -> list[bytes]:
    """舰船详细资料（两张图：战斗篇、系统篇）；Wiki 没有数据或是概念船时返回空列表。"""

    async def render() -> list[bytes]:
        if ref.concept:
            return []
        detail = await svc.vehicle_detail(ref)
        if not detail:
            return []
        loc = await svc.localization()
        background = None
        if story:
            description = detail.get("game_description") or {}
            background = loc.vehicle_desc(ref.class_name) or description.get("zh_CN") or description.get("en_EN")
        context = ship_detail_context(detail, ref.zh, loc.zh_for_en, background, await _loaner_names(svc, detail))
        context["mission_modules"] = modules_for(ref)
        images = detail.get("images") or []
        context["image"] = await svc.image_data_uri(images[0].get("original_url") if images else None)
        context["generated_at"] = _generated_at()
        context["brand"] = await _brand(svc)
        return [await get_renderer().screenshot(render_ship_detail(context, part)) for part in (1, 2)]

    return await card_cache(svc).get_or_create(f"ship_{ref.slug}_detail{'_story' if story else ''}{variant()}", render)


async def _concept_context(svc: SCService, ref: VehicleRef, detail: dict, story: bool) -> dict:
    if ref.npc:
        # NPC 舰船没有别的数据，介绍总是显示
        context = npc_card_context(detail)
        context["image"] = await svc.image_data_uri(await svc.concept_image(ref))
        context["generated_at"] = _generated_at()
        context["brand"] = await _brand(svc)
        return context
    loc = await svc.localization()
    background = None
    if story:
        # 汉化组的介绍优先；Wiki 的中文介绍是机翻，最后才用英文原文
        desc = detail.get("description") or {}
        background = loc.vehicle_desc(ref.class_name) or desc.get("zh_CN") or desc.get("en_EN")
    matrix = await svc.matrix_entry(str(detail.get("name") or ref.name), detail.get("slug"))
    context = concept_card_context(detail, ref.zh, background, await _loaner_names(svc, detail), matrix)
    context["mission_modules"] = modules_for(ref)
    # 维基配图优先，没有就用官网商店图
    image = await svc.concept_image(ref) or (rsi_store.matrix_image(matrix) if matrix else None)
    context["image"] = await svc.image_data_uri(image)
    context["generated_at"] = _generated_at()
    context["brand"] = await _brand(svc)
    return context


async def item_card(svc: SCService, ref: ItemRef) -> bytes | None:
    """一件物品的卡片图片；查不到数据时返回 None。"""

    async def render() -> list[bytes]:
        item = await svc.item_detail(ref)
        if not item:
            return []
        peers = await svc.items_of_type(item["type"]) if item.get("type") else []
        context = item_card_context(item, ref.zh, peers)
        loc = await svc.localization()
        blueprint, missions = svc.blueprint_info(item)
        context["blueprint"] = blueprint_context(
            blueprint, missions, lambda name: loc.zh_for_en(name) or loc.commodity_zh(name) or loc.phrase_zh(name)
        )
        images = item.get("images") or []
        context["image"] = await svc.image_data_uri(images[0].get("original_url") if images else None)
        context["generated_at"] = _generated_at()
        context["brand"] = await _brand(svc)
        return [await get_renderer().screenshot(render_item_card(context))]

    size = f"_s{ref.size}" if ref.size is not None else ""
    pages = await card_cache(svc).get_or_create(f"item_{ref.en.casefold()}{size}{variant()}", render)
    return pages[0] if pages else None


async def catalog_cards(svc: SCService, category: Category, group: Group | None) -> list[bytes]:
    """某类物品的清单图片（可能多张）；没有符合条件的条目时返回空列表。"""

    async def render() -> list[bytes]:
        loc = await svc.localization()
        entries = catalog_entries(category, await svc.items_of_type(category.item_type), loc.zh_for_en, group)
        if not entries:
            return []
        labels = [s.label for s in category.stats]
        pages = paginate(build_rows(category, entries))
        generated_at = _generated_at()
        brand = await _brand(svc)
        tag_label = "等级" if category.show_grade else "配色"
        return [
            await get_renderer().screenshot(
                render_catalog_card(
                    category.name, group.label if group else None, labels, rows,
                    len(entries), n, len(pages), generated_at, tag_label,
                    order_note="同组内按名称排列" if category.sort_by_name else None,
                    brand=brand,
                ),
                scale=CATALOG_SCALE,
            )
            for n, rows in enumerate(pages, 1)
        ]

    key = f"catalog_{category.item_type}_{group.key if group else 'all'}"
    return await card_cache(svc).get_or_create(key + variant(), render)


async def prerender_all(svc: SCService) -> None:
    """生成当天全部清单图、组件卡片和船卡片（已经有的跳过）。逐张生成，不抢占正常查询。"""
    cache = card_cache(svc)
    cache.prune()
    done = failed = 0
    for category in CATEGORIES:
        try:
            loc = await svc.localization()
            entries = catalog_entries(category, await svc.items_of_type(category.item_type), loc.zh_for_en)
            groups = sorted({e.group for e in entries}, key=lambda g: g.order)
            targets: list[Group | None] = ([None] if len(entries) <= MAX_ROWS else []) + groups
            for group in targets:
                await catalog_cards(svc, category, group)
                done += 1
            # 清单里的每一行也生成单独的卡片（合并了配色的只生成代表款）
            for entry in entries:
                await item_card(svc, ItemRef(entry.item["name"], loc.zh_for_en(entry.item["name"])))
                done += 1
        except Exception:
            failed += 1
            logger.exception("预生成清单失败：%s", category.name)
    for ref in (await svc.vehicle_index()).items():
        try:
            await ship_card(svc, ref, story=ref.concept)
            done += 1
            if not ref.concept:
                await ship_detail_cards(svc, ref, story=True)
                done += 1
        except Exception:
            failed += 1
            logger.exception("预生成船卡片失败：%s", ref.slug)
    logger.info("图片预生成完成：%d 张（组）成功，%d 个失败", done, failed)


# ---------- 实时数据的信息卡片（玩家、舰队、状态、价格……），每次现查现画，不缓存 ----------


async def _panel(context: dict, scale: float = DEFAULT_SCALE, *, lossless: bool = False) -> bytes:
    context.setdefault("generated_at", _generated_at())
    if "brand" not in context:
        context["brand"] = await _brand()
    return await get_renderer().screenshot(render_panel(context), scale=scale, lossless=lossless)


async def _kook_panel(context: dict) -> bytes:
    return await _panel(context)


async def _official_panel(context: dict) -> bytes:
    """官网播报和查询共用本机模板、品牌图片及北京时间页脚。"""
    from .beacons import TZ

    brand = await _brand(local_only=True)
    context.update(official_panel=True,
                   generated_at=f"{datetime.now(TZ):%Y-%m-%d %H:%M} 北京时间",
                   brand=brand)
    return await _panel(context)


async def official_brief_card(message: str) -> bytes:
    return await _official_panel(panels.official_brief_context(message))


QueryCard = bytes | str | tuple[bytes | None, str]


async def _official_query(context: dict, *, with_text: bool = False) -> QueryCard:
    try:
        image = await _official_panel(context)
    except Exception:
        logger.exception("官网查询卡片渲染失败，返回已取得的数据")
        image = None
    if with_text:
        return image, panels.official_query_text(context)
    return image if image is not None else panels.official_query_text(context)


async def citizen_not_found_card() -> bytes:
    return await _kook_panel({
        "title": "玩家查询",
        "sections": [{"kind": "text", "paragraphs": [CITIZEN_NOT_FOUND]}],
    })


async def citizen_card(svc: SCService, c: Citizen) -> bytes:
    org_logo = c.main_org.logo if c.main_org else None
    avatar, badge, logo = await asyncio.gather(
        svc.image_data_uri(c.avatar), svc.image_data_uri(c.badge_icon), svc.image_data_uri(org_logo)
    )
    return await _panel(panels.citizen_context(c, avatar, badge, logo))


async def citizen_link_card(handle: str, url: str, reason: str) -> bytes:
    return await _rsi_entry_card("RSI 公民档案", "查询的玩家 Handle", handle, url, reason)


async def org_link_card(sid: str, url: str, reason: str) -> bytes:
    return await _rsi_entry_card("RSI 舰队档案", "舰队 SID", sid, url, reason)


async def _rsi_entry_card(title: str, label: str, value: str, url: str, reason: str) -> bytes:
    qr = segno.make_qr(url, error="m").png_data_uri(scale=6, border=4)
    return await _panel({
        "title": title,
        "subtitle": reason,
        "facts": [
            {"k": label, "v": value, "wide": True, "stars": None},
            {"k": "官网地址", "v": url, "wide": True, "stars": None},
        ],
        "sections": [{
            "title": "在官网查看",
            "kind": "qr",
            "src": qr,
            "lines": ["点开图片，长按识别二维码，进入 RSI 官网。"],
        }],
        "source": "Roberts Space Industries",
    })


async def _org_logo(svc: SCService, url: str | None) -> str | None:
    original = rsi_web.org_logo_original(url)
    if original:
        image = await svc.image_data_uri(original)
        if image:
            return image
    return await svc.image_data_uri(url)


async def org_card(svc: SCService, o: Organization, full: bool = False, notice: str | None = None) -> bytes:
    logo, banner, background = await asyncio.gather(
        _org_logo(svc, o.logo), svc.image_data_uri(o.banner), svc.image_data_uri(o.background),
    )
    context = panels.org_context(o, logo, banner, full, background=background)
    if notice:
        context.update(notice=notice, notice_level="good")
    return await _panel(context, scale=2, lossless=True)


async def status_card(status: ServerStatus) -> bytes:
    return await _panel(panels.status_context(status))


async def funding_card(stats: dict) -> bytes:
    return await _panel(panels.funding_context(stats))


async def versions_card(versions: list[dict]) -> bytes:
    return await _panel(panels.versions_context(versions))


async def prices_card(svc: SCService, ref: CommodityRef, sides: tuple[str, ...] = ("buy", "sell")) -> bytes:
    return await _panel(panels.prices_context(ref, await svc.commodity_prices(ref), sides))


async def routes_card(svc: SCService, ref: CommodityRef) -> bytes:
    return await _panel(panels.routes_context(ref, await svc.commodity_routes(ref)))


async def beacon_card(beacon: Beacon, notice: str | None = None) -> bytes:
    return await _panel(panels.beacon_context(beacon, notice))


async def beacon_list_card(beacons: list[Beacon], group_names: dict[str, str] | None = None) -> bytes:
    return await _panel(panels.beacon_list_context(beacons, group_names))


async def kook_card(cfg: dict) -> bytes:
    """KOOK 服务器卡片；配置了邀请链接时附上二维码。"""
    qr = None
    if invite := str(cfg.get("invite") or "").strip():
        qr = segno.make(invite, error="m").png_data_uri(scale=6, border=1)
    return await _kook_panel(panels.kook_context(cfg, qr))


REWARDS_FILE = Path("data/sc_rewards.yaml")


def load_rewards(path: Path = REWARDS_FILE) -> dict:
    import yaml

    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


async def _reward_images(data: dict) -> dict[str, str]:
    """把每档的 Wiki 配图下载下来（本地缓存 30 天），文件名 → data URI；下载不了的就不显示。"""
    from scdata import get_service

    files = panels.reward_images(data)
    uris = await asyncio.gather(*(get_service().wiki_file_image(f) for f in files))
    return {f: u for f, u in zip(files, uris) if u}


async def referral_card(recruits: int | None = None) -> bytes:
    data = load_rewards().get("referral") or {}
    return await _panel(panels.referral_context(data, recruits, await _reward_images(data)))


async def concierge_card(spent: float | None = None) -> bytes:
    data = load_rewards().get("concierge") or {}
    return await _panel(panels.concierge_context(data, spent, await _reward_images(data)))


async def festivals_card(query: str = "") -> bytes:
    """节日倒计时卡片；query 不为空时只列名字对得上的节日。"""
    from scdata import get_service

    from .beacons import TZ
    from .festivals import find, load_festivals, search_key, upcoming, with_announced

    data = load_festivals()
    keys = sorted({k for f in data.get("festivals") or [] if (k := search_key(f))})
    if keys:  # 当年官网公告里写了日期的，用官方日期
        data = with_announced(data, await get_service().festival_posts(keys), datetime.now(TZ).date())
    items = upcoming(data)
    if query:
        items = find(items, query)
    files = [str(o.festival["image"]) for o in items if o.festival.get("image")]
    uris = await asyncio.gather(*(get_service().wiki_file_image(f) for f in files))
    images = {f: u for f, u in zip(files, uris) if u}
    return await _panel(panels.festivals_context(items, datetime.now(TZ).date(), images, query))


async def exec_hangar_card() -> bytes:
    """行政机库开关时间卡片。"""
    from .beacons import TZ
    from .exec_hangar import durations, load_hangar, state_at

    cfg = load_hangar()
    now = datetime.now(TZ)
    state = state_at(now, cfg)
    cycle, open_len, _ = durations(cfg)
    return await _panel(panels.exec_hangar_context(state, now, state.windows(4, cycle, open_len), cfg))


async def _upgrade_zh(svc: SCService, ships: list) -> dict[str, str]:
    names = {s.name for s in ships}
    try:
        zh = await asyncio.gather(*(svc.ship_zh(n) for n in names))
    except DataSourceError:
        # RSI 商品已有英文原名，中文名称索引暂不可用时仍能列出报价。
        return {}
    return {n: z for n, z in zip(names, zh) if z}


async def resolve_upgrade_ship(svc: SCService, ships: list, text: str):
    """群友打的船名（中文、英文、简称）→ 升级商店里的那艘船；对不上返回 None。"""
    text = text.strip()
    if not text:
        return None
    by_name = {s.name.casefold(): s for s in ships}
    if (hit := by_name.get(text.casefold())) is not None:
        return hit
    for m in (await svc.find_vehicles(text))[:5]:
        if m.score < 85:
            break
        for cand in (m.item.name, m.item.game_name, m.item.game_name.split(" ", 1)[-1]):
            if (hit := by_name.get(str(cand).casefold())) is not None:
                return hit
    contains = [s for s in ships if text.casefold() in s.name.casefold()]
    return min(contains, key=lambda s: len(s.name)) if contains else None


async def wbccu_card(svc: SCService, *, with_text: bool = False) -> QueryCard:
    """/wbccu：官网在售的打折战争债券（WB）升级。"""
    from .beacons import TZ

    ships = await svc.upgrade_ships()
    wb = [s for s in ships if s.warbond]
    return await _official_query(panels.ccu_wb_context(ships, await _upgrade_zh(svc, wb), datetime.now(TZ)),
                                 with_text=with_text)


# 官网套装名里常见的版本词（前面的船名查得到中文、后面这个词查不到时用）
_STORE_WORD_ZH = {"complete": "全模块套装", "hospital": "医疗版", "refinery": "精炼版", "freighter": "货运版",
                  "medic": "医疗版", "cargo": "货运版", "explorer": "探索版", "touring": "旅行版"}


async def store_ship_zh(svc: SCService, name: str) -> str | None:
    """官网商品的船名 → 中文；整个名字查不到时，取最长的能查到的前缀，后面的版本词照译或保留英文。"""
    try:
        if zh := await svc.ship_zh(name):
            return zh
        words = name.split()
        for i in range(len(words) - 1, 0, -1):
            if zh := await svc.ship_zh(" ".join(words[:i])):
                return f"{zh} " + " ".join(_STORE_WORD_ZH.get(w.casefold(), w) for w in words[i:])
    except DataSourceError:
        return None
    return None


async def warbond_card(svc: SCService, *, with_text: bool = False) -> QueryCard:
    """/wb：官网现在的战争债券 —— 整船 WB 和 WB 升级，两边都现查。"""
    from .beacons import TZ

    store, upgrades = await asyncio.gather(svc.store_ships(), svc.upgrade_ships())
    wb_store = [s for s in store if s.warbond]
    wb_up = [u for u in upgrades if u.warbond]
    names = {panels.store_base_name(s.name) for s in wb_store} | {u.name for u in wb_up}
    zh_list = await asyncio.gather(*(store_ship_zh(svc, n) for n in names))
    urls = list({s.image for s in wb_store if s.image})
    uris = await asyncio.gather(*(svc.image_data_uri(u) for u in urls))
    return await _official_query(panels.warbond_context(
        store, upgrades, {n: z for n, z in zip(names, zh_list) if z},
        {u: d for u, d in zip(urls, uris) if d}, datetime.now(TZ)), with_text=with_text)


async def ccu_card(svc: SCService, query: str = "") -> bytes | str:
    """/ccu：不带参数列出官网现在在售（能升级过去）的船；带两艘船时算升级差价。返回卡片，或者一句说明。"""
    import re as _re

    from .beacons import TZ

    ships = await svc.upgrade_ships()
    now = datetime.now(TZ)
    query = query.strip()
    if not query:
        sale = [s for s in ships if s.standard or s.warbond]
        return await _panel(panels.ccu_sale_context(ships, await _upgrade_zh(svc, sale), now))
    parts = [p for p in _re.split(r"\s*(?:->|→|到|升到|升级到|to)\s*", query) if p.strip()]
    pairs = [(parts[0], parts[1])] if len(parts) == 2 else []
    if not pairs:
        tokens = query.split()
        pairs = [(" ".join(tokens[:i]), " ".join(tokens[i:])) for i in range(1, len(tokens))]
    for left, right in pairs:
        src, dst = await resolve_upgrade_ship(svc, ships, left), await resolve_upgrade_ship(svc, ships, right)
        if src and dst:
            return await _panel(panels.ccu_path_context(src, dst, await _upgrade_zh(svc, [src, dst]), now))
    return "没认出这两艘船，写成「/ccu 起点船 目标船」，比如 /ccu 300i 卡拉克，或者 /ccu 黑弯刀 到 自由枪骑兵MAX"


async def news_card(svc: SCService, notes_limit: int = 5, links_limit: int = 5, title: str = "官方更新",
                    notes: list | None = None, links: list | None = None, *, with_text: bool = False) -> QueryCard:
    """官方更新卡片：最近的补丁说明和 Comm-Link；推送时传入新出的那几条。"""
    from .beacons import TZ

    notes = (await svc.patch_notes())[:notes_limit] if notes is None else notes
    links = (await svc.commlinks())[:links_limit] if links is None else links
    uris = await asyncio.gather(*(svc.image_data_uri(l.image) for l in links))
    images = {l.image: u for l, u in zip(links, uris) if l.image and u}
    from .production_data import catalog_meta
    ctx = panels.news_context(notes, links, images, datetime.now(TZ), title)
    for channel in ("LIVE", "PTU"):
        meta = catalog_meta(svc, channel)
        if meta.get("delta"):
            ctx["sections"].append(dict(kind="text", title=f"{channel} 游戏资料变化",
                                        paragraphs=[f"{meta['previous']} → {meta['version']}", meta["delta"]]))
    return await _official_query(ctx, with_text=with_text)


async def patch_summary_card(note: Any, summary: Any, *, with_text: bool = False) -> QueryCard:
    """补丁说明的中文翻译总结卡片。"""
    from .beacons import TZ

    return await _official_query(panels.patch_summary_context(note, summary, datetime.now(TZ)), with_text=with_text)


async def manufacturer_card(svc: SCService, query: str = "") -> bytes | str:
    """/船厂：不带参数列出全部船厂；带名字时出这家的介绍和旗下舰船（附官网现价）。"""
    makers = await svc.manufacturers()
    if not query.strip():
        return await _panel(panels.manufacturer_list_context(makers))
    maker = svc.find_manufacturer(makers, query)
    if maker is None:
        return f"没有找到「{query.strip()}」这家船厂，发 /船厂 看全部船厂"
    try:
        prices = {s.name.casefold(): s.msrp for s in await svc.upgrade_ships() if s.standard or s.warbond}
    except DataSourceError:
        prices = {}  # 官网查不到价格时只列船
    return await _panel(panels.manufacturer_context(maker, prices))


# ---------- 守岸人表情回复（找不到、出错、候选列表、集结……） ----------

MOODS = (
    "think", "angry", "cry", "shock", "smug", "sleepy",
    # 舰娘表情包合集里的社交表情
    "welcome", "o7", "30k", "claim", "qt", "elevator", "medbed",
)
# 深夜（1 点到 6 点）找不到、候选这类平常的回复换成犯困的表情
_NIGHT_MOODS = {"think", "cry"}


def mood_for(mood: str, now: datetime | None = None) -> str:
    hour = (now or datetime.now()).hour
    return "sleepy" if mood in _NIGHT_MOODS and 1 <= hour < 6 else mood


async def say_card(
    mood: str,
    title: str,
    lines: list[str] | None = None,
    items: list[str] | None = None,
    hint: str | None = None,
) -> bytes:
    """用统一卡片显示成员动态、操作提示和候选列表，保留相应的守岸人表情。"""
    from .brand import asset_uri

    mood = mood_for(mood if mood in MOODS else "think")
    html = _env.get_template("say.html").render(
        mood=mood,
        chibi=asset_uri(f"chibi_{mood}.png"),
        title=title,
        lines=lines or [],
        items=items or [],
        hint=hint,
        brand=await _brand(local_only=True),
        generated_at=_generated_at(),
    )
    return await get_renderer().screenshot(html)


# ---------- 维克洛交换合约 ----------


async def wikelo_contracts(svc: SCService) -> list:
    from .wikelo import build_contracts

    loc = await svc.localization()
    vehicle_names = {n.casefold() for ref in (await svc.vehicle_index()).items() for n in (ref.name, ref.game_name) if n}
    db = svc.database()

    def item_type(name: str) -> str | None:
        found = db.items_by_name(name) if db is not None else []
        return found[0].get("type") if found else None

    return build_contracts(await svc.wikelo_contracts(), loc, vehicle_names, item_type)


async def wikelo_list_cards(svc: SCService, category: str | None = None) -> list[bytes]:
    """维克洛合约清单，每个分类一张图（指定分类时只出那一张）。"""
    from .wikelo import CATEGORIES, LIST_PAGE, list_context

    contracts = await wikelo_contracts(svc)
    pages = []
    for cat in [category] if category else CATEGORIES:
        rows = [c for c in contracts if c.category == cat]
        chunks = [rows[i:i + LIST_PAGE] for i in range(0, len(rows), LIST_PAGE)]
        for n, chunk in enumerate(chunks, 1):
            pages.append(await _panel(list_context(cat, chunk, n, len(chunks), len(rows)), scale=CATALOG_SCALE))
    return pages


async def wikelo_detail_card(contract) -> bytes:
    from .wikelo import detail_context

    return await _panel(detail_context(contract))


# ---------- B 站分享卡片 ----------


def _count(n: Any) -> str:
    if not isinstance(n, int):
        return "-"
    return f"{n / 10000:.1f}万" if n >= 10000 else str(n)


def bili_card_context(video: dict[str, Any], comment: str = "", speaker: str = "守岸人") -> dict[str, Any]:
    duration = video.get("duration")
    stats = [f"播放 {_count(video.get('views'))}"]
    if video.get("likes") is not None:
        stats.append(f"点赞 {_count(video.get('likes'))}")
    if video.get("pubdate"):
        stats.append(datetime.fromtimestamp(video["pubdate"]).strftime("%Y-%m-%d 发布"))
    return {
        "title": video.get("title") or "",
        "up": video.get("up"),
        "category": video.get("category"),
        "duration": f"{duration // 60}:{duration % 60:02d}" if isinstance(duration, int) else None,
        "stats": stats,
        "danmaku": list(video.get("danmaku") or [])[:6],
        "comment": comment.strip(),
        "speaker": speaker,
        "bvid": video.get("bvid"),
        "url": video.get("url"),
    }


async def bili_card(svc: SCService, video: dict[str, Any], comment: str = "") -> bytes:
    """B 站分享整合图（B 站风格，不用舰队主题）：封面、标题、UP、数据、刷屏弹幕、她的评论和视频二维码。"""
    import base64
    import io

    import segno

    from .brand import asset_uri

    context = bili_card_context(video, comment)
    context["cover"], context["face"] = await asyncio.gather(svc.image_data_uri(video.get("pic")), svc.image_data_uri(video.get("face")))
    context["avatar"] = asset_uri("persona_avatar.jpg")
    if video.get("url"):
        buf = io.BytesIO()
        segno.make(video["url"], error="m").save(buf, kind="png", scale=6, border=1)
        context["qr"] = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    return await get_renderer().screenshot(_env.get_template("bili.html").render(**context))
