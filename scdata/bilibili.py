"""B 站网页接口：首页推荐、热门、视频详情、弹幕、热门评论；登录小号后还能搜索、读字幕和 AI 总结。

登录凭证由 scdata.bili_login 扫码得到，存在 data/bili_cookies.json（只在本机）。
登录后会上报观看记录（让推荐更懂她）；点赞、投币、分享计数由上层按她的意愿和每日上限调用。
不评论、不发弹幕、不发动态。

B 站会拦截不像浏览器的请求（412），所以按网页的方式来：先领 buvid3/buvid4 设备标识，
需要签名的接口按 WBI 规则签名（密钥每天从 nav 接口刷新）。只读公开信息，请求频率很低。
"""

import hashlib
import logging
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any

import httpx

from .errors import DataSourceError

logger = logging.getLogger("scdata")
SOURCE = "B站"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0 Safari/537.36")
_MIXIN = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38,
          41, 13, 37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20,
          34, 44, 52]
WBI_TTL = 12 * 3600


def mixin_key(img_key: str, sub_key: str) -> str:
    raw = img_key + sub_key
    return "".join(raw[i] for i in _MIXIN)[:32]


def sign_wbi(params: dict[str, Any], key: str, now: int | None = None) -> dict[str, Any]:
    """按 B 站网页的 WBI 规则给参数签名（加 wts 和 w_rid）。"""
    signed = {**params, "wts": int(now if now is not None else time.time())}
    signed = {k: "".join(ch for ch in str(v) if ch not in "!'()*") for k, v in sorted(signed.items())}
    signed["w_rid"] = hashlib.md5((urllib.parse.urlencode(signed) + key).encode()).hexdigest()
    return signed


def video_url(bvid: str) -> str:
    return f"https://www.bilibili.com/video/{bvid}"


def _brief(item: dict[str, Any]) -> dict[str, Any]:
    owner = item.get("owner") or {}
    stat = item.get("stat") or {}
    return {
        "bvid": item.get("bvid"),
        "title": item.get("title"),
        "up": owner.get("name"),
        "views": stat.get("view"),
        "duration": item.get("duration"),
        "pic": (item.get("pic") or "").replace("http://", "https://", 1) or None,
        "face": (owner.get("face") or "").replace("http://", "https://", 1) or None,
    }


def top_danmaku(xml: bytes, limit: int = 8) -> list[tuple[str, int]]:
    """弹幕里刷得最多的几句（去掉空白和标点后合并）。"""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    texts = [(d.text or "").strip() for d in root.iter("d")]
    counts = Counter(re.sub(r"[\s!！?？.。~～,，]+", "", t) for t in texts if t)
    return [(t, n) for t, n in counts.most_common(limit) if t]


class BiliClient:
    def __init__(self, timeout: float = 15) -> None:
        self._client = httpx.AsyncClient(
            headers={"User-Agent": UA, "Referer": "https://www.bilibili.com/", "Origin": "https://www.bilibili.com"},
            timeout=timeout, follow_redirects=True, trust_env=False)
        self._key = ""
        self._key_at = 0.0
        from .bili_login import load_cookies

        self.cookies = load_cookies()
        for name, value in self.cookies.items():
            self._client.cookies.set(name, value, domain=".bilibili.com")

    @property
    def logged_in(self) -> bool:
        return bool(self.cookies.get("SESSDATA"))

    async def login_status(self) -> tuple[bool, str]:
        """(是否登录有效, 用户名)；凭证过期时 B 站返回 isLogin=false。"""
        try:
            resp = await self._client.get("https://api.bilibili.com/x/web-interface/nav")
            data = resp.json().get("data") or {}
        except (httpx.HTTPError, ValueError) as e:
            raise DataSourceError(SOURCE, "网络错误") from e
        return bool(data.get("isLogin")), str(data.get("uname") or "")

    async def close(self) -> None:
        await self._client.aclose()

    async def _get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        try:
            resp = await self._client.get(url, params=params)
        except httpx.HTTPError as e:
            raise DataSourceError(SOURCE, "网络错误") from e
        if resp.status_code != 200:
            raise DataSourceError(SOURCE, f"HTTP {resp.status_code}")
        try:
            data = resp.json()
        except ValueError as e:
            raise DataSourceError(SOURCE, "返回数据格式异常") from e
        if data.get("code") != 0:
            raise DataSourceError(SOURCE, data.get("message") or f"code {data.get('code')}")
        return data.get("data")

    async def _ensure_session(self) -> None:
        if self._key and time.time() - self._key_at < WBI_TTL:
            return
        try:
            await self._client.get("https://www.bilibili.com/")
        except httpx.HTTPError as e:
            raise DataSourceError(SOURCE, "网络错误") from e
        spi = await self._get_json("https://api.bilibili.com/x/frontend/finger/spi")
        self._client.cookies.set("buvid3", spi["b_3"], domain=".bilibili.com")
        self._client.cookies.set("buvid4", spi["b_4"], domain=".bilibili.com")
        # nav 没登录时 code 是 -101，但照样带着 wbi 密钥
        try:
            resp = await self._client.get("https://api.bilibili.com/x/web-interface/nav")
            img = resp.json()["data"]["wbi_img"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            raise DataSourceError(SOURCE, "拿不到签名密钥") from e
        name = lambda url: url.rsplit("/", 1)[-1].split(".")[0]  # noqa: E731
        self._key = mixin_key(name(img["img_url"]), name(img["sub_url"]))
        self._key_at = time.time()

    async def _signed(self, url: str, params: dict[str, Any]) -> Any:
        await self._ensure_session()
        return await self._get_json(url, sign_wbi(params, self._key))

    async def feed(self, count: int = 10) -> list[dict[str, Any]]:
        """首页推荐（没登录时是通用推荐，每次刷新都不一样）。"""
        data = await self._signed("https://api.bilibili.com/x/web-interface/wbi/index/top/feed/rcmd",
                                  {"ps": count, "fresh_type": 4, "fresh_idx": int(time.time()) % 50 + 1})
        return [_brief(i) for i in (data or {}).get("item") or [] if i.get("goto") == "av" and i.get("bvid")]

    async def popular(self, count: int = 10) -> list[dict[str, Any]]:
        await self._ensure_session()
        data = await self._get_json("https://api.bilibili.com/x/web-interface/popular", {"ps": count, "pn": 1})
        return [_brief(i) for i in (data or {}).get("list") or []]

    async def search(self, keyword: str, count: int = 10) -> list[dict[str, Any]]:
        """按关键词搜视频（游客容易触发验证码，登录后基本可用）。"""
        data = await self._signed("https://api.bilibili.com/x/web-interface/wbi/search/type",
                                  {"search_type": "video", "keyword": keyword.strip()[:40], "page": 1})
        results = []
        for item in ((data or {}).get("result") or [])[:count]:
            if not item.get("bvid"):
                continue
            results.append({"bvid": item["bvid"], "title": re.sub(r"<[^>]+>", "", item.get("title") or ""),
                            "up": item.get("author"), "views": item.get("play") if isinstance(item.get("play"), int) else None,
                            "duration": None, "pic": ("https:" + item["pic"]) if str(item.get("pic", "")).startswith("//") else item.get("pic")})
        if not results and (data or {}).get("v_voucher"):
            raise DataSourceError(SOURCE, "搜索被要求验证，换个时间再试")
        return results

    async def _subtitle(self, bvid: str, cid: Any) -> str:
        """字幕（含 AI 字幕）的前一段，需要登录。"""
        player = await self._signed("https://api.bilibili.com/x/player/wbi/v2", {"bvid": bvid, "cid": cid})
        subs = ((player or {}).get("subtitle") or {}).get("subtitles") or []
        if not subs:
            return ""
        sub = next((x for x in subs if "zh" in str(x.get("lan"))), subs[0])
        url = sub.get("subtitle_url") or ""
        if url.startswith("//"):
            url = "https:" + url
        if not url:
            return ""
        body = (await self._client.get(url)).json().get("body") or []
        return "".join(str(line.get("content") or "") + "，" for line in body)[:600]

    async def _summary(self, bvid: str, cid: Any, mid: Any) -> str:
        """B 站的 AI 视频总结，需要登录；没有总结时返回空。"""
        data = await self._signed("https://api.bilibili.com/x/web-interface/view/conclusion/get",
                                  {"bvid": bvid, "cid": cid, "up_mid": mid})
        return str((((data or {}).get("model_result") or {}).get("summary")) or "").strip()[:300]

    async def _report_history(self, aid: Any, cid: Any) -> None:
        """记一条观看记录（只有自己看得到），推荐会慢慢按她的口味来。"""
        if not self.cookies.get("bili_jct"):
            return
        try:
            await self._client.post("https://api.bilibili.com/x/v2/history/report",
                                    data={"aid": aid, "cid": cid, "progress": 30, "csrf": self.cookies["bili_jct"]})
        except httpx.HTTPError:
            pass

    async def _action(self, url: str, data: dict[str, Any]) -> None:
        """需要登录的写操作（点赞、投币、分享计数）；失败时抛出带原因的 DataSourceError。"""
        if not self.cookies.get("bili_jct"):
            raise DataSourceError(SOURCE, "小号没有登录")
        await self._ensure_session()
        try:
            resp = await self._client.post(url, data={**data, "csrf": self.cookies["bili_jct"]})
            result = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            raise DataSourceError(SOURCE, "网络错误") from e
        if result.get("code") != 0:
            raise DataSourceError(SOURCE, result.get("message") or f"code {result.get('code')}")

    async def like(self, aid: Any) -> None:
        await self._action("https://api.bilibili.com/x/web-interface/archive/like", {"aid": aid, "like": 1})

    async def coin(self, aid: Any) -> None:
        await self._action("https://api.bilibili.com/x/web-interface/coin/add", {"aid": aid, "multiply": 1, "select_like": 0})

    async def add_share(self, aid: Any) -> None:
        await self._action("https://api.bilibili.com/x/web-interface/share/add", {"aid": aid})

    async def uploads(self, mid: int, count: int = 5) -> list[dict[str, Any]]:
        """某个 UP 主最新投稿的视频（按发布时间从新到旧）：bvid、标题、发布时间。"""
        await self._ensure_session()
        data = await self._signed("https://api.bilibili.com/x/space/wbi/arc/search",
                                  {"mid": mid, "ps": count, "pn": 1, "order": "pubdate"})
        vlist = ((data or {}).get("list") or {}).get("vlist") or []
        return [{"bvid": v.get("bvid"), "title": re.sub(r"<[^>]+>", "", v.get("title") or ""), "pubdate": v.get("created"),
                 "up": v.get("author")} for v in vlist if v.get("bvid")]

    async def video(self, bvid: str, record: bool = True) -> dict[str, Any]:
        """视频详情 + 刷得最多的弹幕 + 几条热门评论；登录后再加字幕片段和 AI 总结，并记观看记录。"""
        v = await self._signed("https://api.bilibili.com/x/web-interface/wbi/view", {"bvid": bvid})
        info = {
            **_brief(v),
            "desc": (v.get("desc") or "").strip()[:200],
            "category": v.get("tname_v2") or v.get("tname"),
            "likes": (v.get("stat") or {}).get("like"),
            "pubdate": v.get("pubdate"),
            "aid": v.get("aid"),
            "url": video_url(bvid),
            "danmaku": [],
            "comments": [],
        }
        try:
            resp = await self._client.get(f"https://comment.bilibili.com/{v['cid']}.xml")
            info["danmaku"] = top_danmaku(resp.content)
        except (httpx.HTTPError, KeyError) as e:
            logger.info("弹幕获取失败 %s：%s", bvid, e)
        try:
            replies = await self._signed("https://api.bilibili.com/x/v2/reply/wbi/main",
                                         {"type": 1, "oid": v["aid"], "mode": 3, "ps": 5})
            for r in ((replies or {}).get("replies") or [])[:5]:
                text = ((r.get("content") or {}).get("message") or "").strip()
                if text:
                    info["comments"].append(text[:80])
        except (DataSourceError, KeyError) as e:
            logger.info("评论获取失败 %s：%s", bvid, e)
        if self.logged_in:
            for key, fetch in (("summary", self._summary(bvid, v.get("cid"), (v.get("owner") or {}).get("mid"))),
                               ("subtitle", self._subtitle(bvid, v.get("cid")))):
                try:
                    info[key] = await fetch
                except (DataSourceError, httpx.HTTPError, ValueError, KeyError) as e:
                    logger.info("%s获取失败 %s：%s", "AI 总结" if key == "summary" else "字幕", bvid, e)
            if record:
                await self._report_history(v.get("aid"), v.get("cid"))
        return info


def describe_list(videos: list[dict[str, Any]]) -> str:
    lines = []
    for i, v in enumerate(videos, 1):
        views = f"{v['views'] / 10000:.1f}万播放" if isinstance(v.get("views"), int) and v["views"] >= 10000 else f"{v.get('views') or 0}播放"
        lines.append(f"{i}. 《{v['title']}》 UP：{v.get('up') or '?'}，{views}（{v['bvid']}）")
    return "\n".join(lines) or "（什么也没刷到）"


def describe_video(v: dict[str, Any]) -> str:
    parts = [f"《{v['title']}》 UP：{v.get('up')}，分区：{v.get('category') or '?'}，"
             f"播放 {v.get('views')}，点赞 {v.get('likes')}，时长 {v.get('duration')} 秒",
             f"链接：{v['url']}"]
    if v.get("desc"):
        parts.append(f"简介：{v['desc']}")
    if v.get("summary"):
        parts.append(f"B 站 AI 总结：{v['summary']}")
    if v.get("subtitle"):
        parts.append(f"字幕开头：{v['subtitle']}")
    if v.get("danmaku"):
        parts.append("弹幕刷得最多的：" + "；".join(f"{t}（{n}条）" for t, n in v["danmaku"]))
    if v.get("comments"):
        parts.append("热门评论：" + " | ".join(v["comments"]))
    return "\n".join(parts)
