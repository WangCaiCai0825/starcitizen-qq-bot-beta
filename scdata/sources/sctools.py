"""Star Citizen Tools 维基（https://starcitizen.tools）：给游戏数据里没有图片的概念船找配图。"""

import httpx

from ..http import get_json

SOURCE = "Star Citizen Tools"
API = "https://starcitizen.tools/api.php"


async def page_image(client: httpx.AsyncClient, title: str, width: int = 1440) -> str | None:
    """维基页面的主图（缩略到 width 像素宽）；页面不存在或没有图时返回 None。"""
    data = await get_json(
        client,
        SOURCE,
        API,
        params={
            "action": "query",
            "titles": title,
            "prop": "pageimages",
            "piprop": "thumbnail",
            "pithumbsize": width,
            "redirects": 1,
            "format": "json",
        },
    )
    for page in ((data or {}).get("query") or {}).get("pages", {}).values():
        if source := (page.get("thumbnail") or {}).get("source"):
            return source
    return await _search_image(client, title, width)


async def _search_image(client: httpx.AsyncClient, title: str, width: int) -> str | None:
    """页面标题和官网船名不一致时（Genesis → Genesis Starliner），用站内搜索找。

    只接受标题和船名有共同单词的结果，避免配上无关页面的图。
    """
    data = await get_json(
        client,
        SOURCE,
        API,
        params={
            "action": "query",
            "generator": "search",
            "gsrsearch": title,
            "gsrlimit": 3,
            "prop": "pageimages",
            "piprop": "thumbnail",
            "pithumbsize": width,
            "format": "json",
        },
    )
    words = set(title.casefold().split())
    pages = sorted(((data or {}).get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    for page in pages:
        source = (page.get("thumbnail") or {}).get("source")
        if source and words & set(page.get("title", "").casefold().split()):
            return source
    return None
