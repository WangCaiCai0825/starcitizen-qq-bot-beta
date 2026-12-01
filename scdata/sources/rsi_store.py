"""RSI 官网公开（不用登录）的数据：舰船升级（CCU）商店、商店整船、Comm-Link 新闻、Spectrum 补丁说明、舰船矩阵。

- 升级商店：先 POST /api/ship-upgrades/setContextToken 拿到上下文 cookie，再查 graphql 的 ships。
  每艘船的 skus 是「现在能升级到这艘船」的版本：Standard Edition 是普通升级价，Warbond Edition 是战争债券（WB）价。
  价格单位是美分。
- Comm-Link：POST /api/hub/getCommlinkItems 返回一段 HTML，逐条解析标题、链接、配图和简介。
- 补丁说明：Spectrum 的 Patch Notes 板块（频道 190048）按发布时间排序的帖子。
"""

import re
from dataclasses import dataclass
from typing import Any

import httpx
from bs4 import BeautifulSoup

from ..errors import DataSourceError

SOURCE = "RSI 官网"
BASE = "https://robertsspaceindustries.com"
PATCH_NOTES_CHANNEL = "190048"
_JSON = {"Content-Type": "application/json"}


async def _post(client: httpx.AsyncClient, path: str, body: Any) -> Any:
    try:
        resp = await client.post(BASE + path, json=body, headers=_JSON)
    except httpx.TimeoutException as e:
        raise DataSourceError(SOURCE, "请求超时") from e
    except httpx.HTTPError as e:
        raise DataSourceError(SOURCE, "网络错误") from e
    if resp.status_code >= 400:
        raise DataSourceError(SOURCE, f"HTTP {resp.status_code}")
    try:
        return resp.json()
    except ValueError as e:
        raise DataSourceError(SOURCE, "返回数据格式异常") from e


# ---------- 升级商店 ----------

@dataclass(frozen=True)
class UpgradeShip:
    id: int
    name: str
    msrp: float  # 美元
    standard: float | None  # 现在能买到的普通升级目标价（美元）；None = 现在不能升级到这艘船
    warbond: float | None  # 战争债券（WB）价
    limited: bool  # 限量库存
    stock: int | None
    flyable: str | None


_SHIPS_QUERY = ("query initShipUpgrade { ships { id name msrp flyableStatus "
                "skus { id title available price unlimitedStock availableStock } } }")
# 官网升级工具选好起点船后列出的「能升级到哪些船」。初始化的 ships 列表里留着很多早就下架的旧 WB / 旧升级
# （available 还是 true），只有这里列出来的才是此刻真能买的。
_FILTER_QUERY = """query filterShips($fromId: Int, $toFilters: [FilterConstraintValues]) {
  to(from: $fromId, filters: $toFilters) { ships { id skus { id price available unlimitedStock availableStock } } }
}"""


def _rows(data: Any, key: str) -> Any:
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        return None
    result = data[0]
    if result.get("errors") or not isinstance(result.get("data"), dict):
        return None
    return result["data"].get(key)


def live_skus(data: Any) -> dict[int, dict[str, Any]]:
    """filterShips 的结果 → {sku id: sku}（此刻真在卖的升级）。"""
    to = _rows(data, "to") or {}
    return {int(k["id"]): k for s in to.get("ships") or [] for k in s.get("skus") or []
            if k.get("id") is not None and k.get("available") is not False}


def parse_upgrade_ships(data: Any, live: dict[int, dict[str, Any]] | None = None) -> list[UpgradeShip]:
    """live 是此刻真在卖的升级（live_skus 的结果）；不给时只看 available（会混进下架的旧升级）。"""
    ships = []
    for s in _rows(data, "ships") or []:
        if live is None:
            skus = [k for k in s.get("skus") or [] if k.get("available")]
        else:
            skus = [{**k, **live[int(k["id"])]} for k in s.get("skus") or []
                    if k.get("id") is not None and int(k["id"]) in live]
        std = next((k for k in skus if "warbond" not in str(k.get("title")).lower()), None)
        wb = next((k for k in skus if "warbond" in str(k.get("title")).lower()), None)
        limited = any(not k.get("unlimitedStock") for k in skus)
        stock = next((k.get("availableStock") for k in skus if not k.get("unlimitedStock")), None)
        ships.append(UpgradeShip(
            id=int(s["id"]), name=str(s.get("name") or ""), msrp=(s.get("msrp") or 0) / 100,
            standard=std["price"] / 100 if std else None, warbond=wb["price"] / 100 if wb else None,
            limited=limited, stock=stock, flyable=s.get("flyableStatus"),
        ))
    return ships


async def _upgrade_catalog(client: httpx.AsyncClient) -> tuple[list, list]:
    """从同一公开商店会话获取型号表和可见的升级目标，供查询、监控共用。"""
    await _post(client, "/api/ship-upgrades/setContextToken", {})
    data = await _post(client, "/pledge-store/api/upgrade/graphql",
                       [{"operationName": "initShipUpgrade", "variables": {}, "query": _SHIPS_QUERY}])
    ships = _rows(data, "ships")
    if not isinstance(ships, list) or not all(isinstance(s, dict) and s.get("id") is not None for s in ships):
        raise DataSourceError(SOURCE, "升级商店没有返回有效的舰船列表")
    rows = [s for s in ships if s.get("msrp")]
    if not rows:
        raise DataSourceError(SOURCE, "升级商店没有返回舰船列表")
    cheapest = min(rows, key=lambda s: s["msrp"])
    filtered = await _post(client, "/pledge-store/api/upgrade/graphql", [{
        "operationName": "filterShips", "query": _FILTER_QUERY,
        "variables": {"fromId": int(cheapest["id"]), "toFilters": []}}])
    targets = _rows(filtered, "to")
    if not isinstance(targets, dict) or not isinstance(targets.get("ships"), list) or not targets["ships"]:
        raise DataSourceError(SOURCE, "升级商店没有返回可升级的舰船")
    return data, filtered


async def upgrade_ships(client: httpx.AsyncClient) -> list[UpgradeShip]:
    """官网升级商店此刻可购买的普通升级与 WB 升级。"""
    data, filtered = await _upgrade_catalog(client)
    return parse_upgrade_ships(data, live_skus(filtered))


@dataclass(frozen=True)
class WarbondUpgrade:
    sku_id: int
    name: str
    price: float  # 目标舰 WB 估值，购买升级的差额另取决于起点舰
    status: str


def warbond_offers(data: Any, filtered: Any) -> list[WarbondUpgrade]:
    """仅采纳升级工具列出的 SKU，拿初始化目录补足名称，不能用历史条目判断在售。"""
    ships = _rows(data, "ships")
    targets = _rows(filtered, "to")
    incomplete = DataSourceError(SOURCE, "升级商品清单不完整")
    if not isinstance(ships, list) or not ships or not isinstance(targets, dict) or not isinstance(targets.get("ships"), list) or not targets["ships"]:
        raise incomplete
    known = {}
    for ship in ships:
        if not isinstance(ship, dict) or ship.get("id") is None or not ship.get("name") or not isinstance(ship.get("skus"), list):
            raise incomplete
        for sku in ship["skus"]:
            if not isinstance(sku, dict) or sku.get("id") is None or not sku.get("title") or sku["id"] in known:
                raise incomplete
            known[sku["id"]] = ship["id"], ship["name"], sku["title"]
    offers = []
    seen = set()
    for target in targets["ships"]:
        if not isinstance(target, dict) or not isinstance(target.get("skus"), list) or not target["skus"]:
            raise incomplete
        for sku in target["skus"]:
            sku_id = sku.get("id") if isinstance(sku, dict) else None
            if sku_id not in known or sku_id in seen or known[sku_id][0] != target.get("id"):
                raise incomplete
            seen.add(sku_id)
            _, name, title = known[sku_id]
            if "warbond" not in title.casefold():
                continue
            if (type(sku.get("available")) is not bool or type(sku.get("unlimitedStock")) is not bool
                    or type(sku.get("price")) is not int or sku["price"] <= 0):
                raise incomplete
            stock = sku.get("availableStock")
            status = "available" if sku["available"] else "unavailable"
            if not sku["unlimitedStock"] and stock == 0:
                status = "sold_out"
            offers.append(WarbondUpgrade(sku_id, name, sku["price"] / 100, status))
    return offers


async def warbond_upgrades(client: httpx.AsyncClient) -> list[WarbondUpgrade]:
    return warbond_offers(*await _upgrade_catalog(client))


# ---------- 官网商店的整船（Standalone Ships）----------
# 官网前端用的查询（GetBrowseSkusStandaloneShipByFilter），只取用得到的字段。
# products 72 是「Standalone Ships」这一类；同一艘船的 WB 版和普通版是两个商品（WB 版 isWarbond = true）。

STANDALONE_PRODUCT = "72"
_STORE_PAGE = 100
_STANDALONE_QUERY = """query GetBrowseSkusStandaloneShipByFilter($query: SearchQuery, $storeFront: String = "pledge") {
  store(browse: true, name: $storeFront) {
    listing: search(query: $query) {
      resources {
        id name url
        media { thumbnail { storeSmall } }
        price { amount discounted discountDescription }
        stock { unlimited available level }
        ... on TySku { isWarbond }
      }
      totalCount
    }
  }
}"""


@dataclass(frozen=True)
class StoreShip:
    id: str
    name: str  # 官网商品名，如「890 Jump - 10 Year」
    url: str
    price: float  # 美元，不含税
    warbond: bool
    unlimited: bool
    available: bool
    level: str | None  # 限量时官网给的库存档位：high / medium / low …
    image: str | None


def parse_standalone_ships(data: Any) -> tuple[list[StoreShip], int]:
    """返回（这一页的整船商品，官网说总共有多少个）。"""
    listing = ((((data or [{}])[0].get("data") or {}).get("store") or {}).get("listing")
               if isinstance(data, list) else None) or {}
    ships = []
    for r in listing.get("resources") or []:
        price = (r.get("price") or {}).get("amount")
        if price is None or not r.get("name"):
            continue
        stock = r.get("stock") or {}
        url = str(r.get("url") or "")
        ships.append(StoreShip(
            id=str(r.get("id")), name=str(r["name"]).strip(), url=BASE + url if url.startswith("/") else url,
            price=price / 100, warbond=bool(r.get("isWarbond")),
            unlimited=bool(stock.get("unlimited")), available=stock.get("available") is not False,
            level=stock.get("level"), image=((r.get("media") or {}).get("thumbnail") or {}).get("storeSmall"),
        ))
    return ships, int(listing.get("totalCount") or 0)


async def standalone_ships(client: httpx.AsyncClient) -> list[StoreShip]:
    """官网商店现在在卖的全部整船（普通版和 WB 版都有）。"""
    ships: list[StoreShip] = []
    seen = set()
    expected = None
    page = 1
    while True:
        data = await _post(client, "/graphql", [{
            "operationName": "GetBrowseSkusStandaloneShipByFilter", "query": _STANDALONE_QUERY,
            "variables": {"storeFront": "pledge", "query": {
                "page": page, "limit": _STORE_PAGE, "skus": {"products": [STANDALONE_PRODUCT]},
                "sort": {"field": "weight", "direction": "desc"}}},
        }])
        store = _rows(data, "store")
        listing = store.get("listing") if isinstance(store, dict) else None
        raw = listing.get("resources") if isinstance(listing, dict) else None
        if not isinstance(raw, list) or not raw or type(listing.get("totalCount")) is not int:
            raise DataSourceError(SOURCE, "商店没有返回完整的整船列表")
        for entry in raw:
            stock = entry.get("stock") if isinstance(entry, dict) else None
            if (not isinstance(stock, dict) or not entry.get("id") or type(entry.get("isWarbond")) is not bool
                    or type(stock.get("available")) is not bool or type(stock.get("unlimited")) is not bool):
                raise DataSourceError(SOURCE, "整船商品缺少有效的型号或库存信息")
        rows, total = parse_standalone_ships(data)
        ids = {s.id for s in rows}
        if len(rows) != len(raw) or len(ids) != len(rows) or seen.intersection(ids) or (expected is not None and total != expected):
            raise DataSourceError(SOURCE, "整船商店在分页时发生变化")
        expected = total
        seen.update(ids)
        ships += rows
        if len(ships) == expected:
            break
        if len(ships) > expected:
            raise DataSourceError(SOURCE, "整船商品数与目录总数不符")
        page += 1
    return ships


# ---------- Comm-Link 新闻 ----------

@dataclass(frozen=True)
class CommLink:
    id: str
    title: str
    url: str
    kind: str | None  # post / video …
    image: str | None
    summary: str | None
    ago: str | None


def parse_commlinks(html: str) -> list[CommLink]:
    soup = BeautifulSoup(html or "", "html.parser")
    items = []
    for a in soup.select("a.content-block2"):
        href = a.get("href") or ""
        m = re.search(r"/comm-link/[^/]+/(\d+)", href)
        title = a.select_one(".title")
        if not m or title is None:
            continue
        bg = a.select_one(".background")
        img = re.search(r"url\('([^']+)'\)", bg.get("style", "")) if bg else None
        body = a.select_one(".body")
        ago = a.select_one(".time_ago .value")
        kind = a.select_one(".type span")
        items.append(CommLink(
            id=m.group(1), title=title.get_text(strip=True), url=BASE + href, kind=kind.get_text(strip=True) if kind else None,
            image=img.group(1) if img else None,
            summary=" ".join(body.get_text().split())[:160] if body else None,
            ago=ago.get_text(strip=True) if ago else None,
        ))
    return items


async def commlinks(client: httpx.AsyncClient, page: int = 1, text: str = "") -> list[CommLink]:
    """最新的 Comm-Link；text 是官网的标题搜索。"""
    data = await _post(client, "/api/hub/getCommlinkItems",
                       {"channel": "", "series": "", "type": "", "text": text, "sort": "publish_new", "page": page})
    if not data or not data.get("success"):
        raise DataSourceError(SOURCE, "Comm-Link 没有返回内容")
    return parse_commlinks(data.get("data") or "")


# ---------- Spectrum 补丁说明 ----------

@dataclass(frozen=True)
class PatchNote:
    id: str
    title: str
    url: str
    created: int  # 时间戳
    version: str | None  # 4.10.3
    channel: str | None  # LIVE / PTU / EPTU / Hotfix …


_VERSION_RE = re.compile(r"Alpha\s+(\d+\.\d+(?:\.\d+)?[a-z]?)", re.I)
_CHANNEL_RE = re.compile(r"\b(EPTU|PTU|LIVE|Evocati|Hotfix|Tech-Preview|Preview)\b", re.I)


def parse_patch_notes(data: Any) -> list[PatchNote]:
    threads = ((data or {}).get("data") or {}).get("threads") or []
    notes = []
    for t in threads:
        subject = str(t.get("subject") or "")
        v, c = _VERSION_RE.search(subject), _CHANNEL_RE.search(subject)
        notes.append(PatchNote(
            id=str(t.get("id")), title=subject,
            url=f"{BASE}/spectrum/community/SC/forum/{PATCH_NOTES_CHANNEL}/thread/{t.get('slug')}",
            created=int(t.get("time_created") or 0), version=v.group(1) if v else None,
            channel=(c.group(1).upper() if c and c.group(1).upper() in ("PTU", "EPTU", "LIVE") else c.group(1).title()) if c else None,
        ))
    return sorted(notes, key=lambda n: -n.created)


async def patch_notes(client: httpx.AsyncClient, page: int = 1) -> list[PatchNote]:
    data = await _post(client, "/api/spectrum/forum/channel/threads",
                       {"channel_id": PATCH_NOTES_CHANNEL, "page": page, "sort": "newest", "label_id": None})
    if not data or not data.get("success"):
        raise DataSourceError(SOURCE, "补丁说明没有返回内容")
    return parse_patch_notes(data)


def thread_text(data: Any) -> str:
    """Spectrum 帖子（thread/nested 的 data）→ 纯文本：正文是 draft.js 的一段段 blocks。"""
    lines = []
    for block in (data or {}).get("content_blocks") or []:
        body = block.get("data") or {}
        blocks = (body.get("blocks") or []) if isinstance(body, dict) else []
        for b in blocks:
            lines.append(str(b.get("text") or "").rstrip())
    text = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", text)


async def patch_note_text(client: httpx.AsyncClient, note: PatchNote) -> str:
    """补丁说明的英文全文。"""
    slug = note.url.rstrip("/").rsplit("/", 1)[-1]
    data = await _post(client, "/api/spectrum/forum/thread/nested",
                       {"slug": slug, "sort": "oldest", "target_reply_id": None})
    if not data or not data.get("success"):
        raise DataSourceError(SOURCE, "补丁说明正文没有返回")
    text = thread_text(data.get("data"))
    if not text:
        raise DataSourceError(SOURCE, "补丁说明正文是空的")
    return text


# ---------- 官网舰船矩阵（包括还没进游戏的概念船的设计武器、组件和图片）----------


async def ship_matrix(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    try:
        resp = await client.get(BASE + "/ship-matrix/index", headers={"Accept": "application/json"})
    except httpx.HTTPError as e:
        raise DataSourceError(SOURCE, "网络错误") from e
    if resp.status_code >= 400:
        raise DataSourceError(SOURCE, f"HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as e:
        raise DataSourceError(SOURCE, "舰船矩阵格式异常") from e
    ships = data.get("data") if isinstance(data, dict) else None
    if not ships:
        raise DataSourceError(SOURCE, "舰船矩阵是空的")
    return ships


def matrix_image(entry: dict[str, Any]) -> str | None:
    """舰船矩阵里的官网商店配图（取最大的一张）。"""
    for media in entry.get("media") or []:
        images = media.get("images") or {}
        for size in ("store_large", "store_hub_large", "store_slideshow_large", "store_small"):
            url = images.get(size)
            if url:
                return url if url.startswith("http") else BASE + url
        if media.get("source_url"):
            url = media["source_url"]
            return url if url.startswith("http") else BASE + url
    return None
