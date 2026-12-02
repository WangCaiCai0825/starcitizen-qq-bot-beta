"""从 RSI 正文提取可核对的要点，通过本机离线译器生成群消息。"""

import asyncio
import json
import logging
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import getproxies_environment

import httpx
from bs4 import BeautifulSoup
from playwright.async_api import Error as BrowserError
from playwright.async_api import async_playwright

from .errors import DataSourceError
from .news_translate import hunyuan_command, translated_lines

log = logging.getLogger(__name__)
_TRANSLATION = Path(os.environ.get("SC_NEWS_TRANSLATION_DIR") or Path(__file__).resolve().parents[1] / "tools" / "news-translation")
_TRANSLATION_LOCK = asyncio.Lock()
_ARTICLE_BODY = ".g-article__body p, .g-article__body li"
_PARAGRAPHS = "article p, .g-header__content-body p, .g-markdown p, .g-rich-text p, .segment .body p, .segment .body .text, main .content-body p, #post .content p"
_SECTIONS = {
    "testing/feedback focus": "测试重点", "testing focus": "测试重点",
    "feature updates": "功能更新", "new features": "新增内容", "gameplay updates": "玩法更新",
    "features and gameplay": "玩法更新", "bug fixes and technical updates": "修复",
    "bug fixes": "修复", "bug fixes & technical": "修复", "technical": "技术更新",
    "known issues": "已知问题", "bug fixes and technical": "修复",
}
_CHANNELS = {"LIVE": "正式服", "PTU": "测试服 PTU", "EPTU": "早期测试服 EPTU",
             "HOTFIX": "热修复", "EVOCATI": "Evocati 测试", "TECH-PREVIEW": "技术预览服"}
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9‘“])")


def _clean(text):
    return " ".join(text.split()).strip(" •\t")


def _article_paragraphs(html, editorial_only=False):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.select("nav, footer, header nav, .g-disclaimer, .c-disclaimer, script, style"):
        tag.decompose()
    for selector in ((_ARTICLE_BODY,) if editorial_only else (_ARTICLE_BODY, _PARAGRAPHS)):
        paragraphs = (_clean(p.get_text(" ", strip=True)) for p in soup.select(selector))
        lines = list(dict.fromkeys(t for t in paragraphs if len(t) >= 30))
        if lines:
            return lines
    return []


def _article_browser_options(http_proxy):
    # HTTPX 识别启动项的 NO_PROXY=*；Chromium 在 Windows 默认读取系统代理。
    if http_proxy:
        url = httpx.URL(http_proxy)
        proxy = {"server": str(url.copy_with(userinfo=b""))}
        if url.username:
            proxy.update(username=url.username, password=url.password)
        return {"proxy": proxy}
    if getproxies_environment().get("no", "").strip() == "*":
        return {"args": ["--no-proxy-server"]}
    return {}


async def _rendered_paragraphs(url, http_proxy=None):
    # 新版活动页通过 JavaScript 加载新闻正文；不从导航、页脚或其他活动的推荐卡取材。
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(**_article_browser_options(http_proxy))
        try:
            page = await browser.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=16000)
            read = """selectors => {
                for (const selector of selectors) {
                    const lines = [...document.querySelectorAll(selector)].filter(e =>
                        e.offsetHeight && !e.closest("nav,footer,.g-disclaimer,.c-disclaimer")
                    ).map(e => e.innerText.trim()).filter(t => t.length >= 30);
                    if (lines.length) return lines;
                }
                return false;
            }"""
            for attempt in range(2):
                try:
                    selectors = [_ARTICLE_BODY, _PARAGRAPHS]
                    if attempt == 0 and "this-week-in-star-citizen" in urlsplit(url).path.casefold():
                        selectors = [_ARTICLE_BODY]
                    handle = await page.wait_for_function(read, arg=selectors, timeout=11000)
                    raw = await handle.json_value()
                    break
                except BrowserError:
                    if attempt:
                        raise
            if urlsplit(page.url).hostname != "robertsspaceindustries.com":
                return []
            # 活动页可能预载其他展区的隐藏分栏，只使用用户当前能看到的正文。
            return list(dict.fromkeys(t for line in raw if len(t := _clean(line)) >= 30))
        finally:
            await browser.close()


async def article_paragraphs(client, url, http_proxy=None):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != "robertsspaceindustries.com" or "/comm-link/" not in parsed.path:
        return []
    try:
        response = await client.get(url, timeout=15.0)
        response.raise_for_status()
        weekly_shell = ("platform-client-root" in response.text and
                        "this-week-in-star-citizen" in parsed.path.casefold())
        paragraphs = _article_paragraphs(response.text, editorial_only=weekly_shell)
        if paragraphs or "platform-client-root" not in response.text:
            return paragraphs
        final_url = str(response.url)
        if urlsplit(final_url).hostname != "robertsspaceindustries.com":
            return []
        return await asyncio.wait_for(_rendered_paragraphs(final_url, http_proxy), timeout=35)
    except (httpx.HTTPError, BrowserError, OSError, asyncio.TimeoutError) as exc:
        log.info("官网文章正文未取得，将使用官方导语：%s", type(exc).__name__)
        return []


_WEEKDAY = re.compile(r"\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b", re.I)
_ARTICLE_FILLER = re.compile(
    r"^(?:thank you|welcome back|happy (?:monday|friday)|click here|learn more|find out more|watch now|"
    r"read more|good luck|we look forward|if you're not subscribed|lots of changes big and small)\b|"
    r"\b(?:each year we celebrate|something for everyone|MVP badge|immortalized in our MVP|"
    r"submit your content to our Community Hub|every week.{0,65}(?:community hub|select|feature))\b",
    re.I,
)


def _article_points(paragraphs):
    # 每个正文段落先取一个有实质内容的原句，周报同一天的预告和细节一起保留。
    candidates = {}
    for index, paragraph in enumerate(paragraphs):
        sentences = _SENTENCE.split(re.sub(r"\s+([,.;:!?])", r"\1", paragraph))
        if (len(sentences) > 1 and _WEEKDAY.search(sentences[0]) and
                re.match(r"^(?:This time|Following|Specifically|Among them)\b", sentences[1], re.I)
                and len(sentences[0]) + len(sentences[1]) < 355):
            sentences[:2] = [" ".join(sentences[:2])]
        for sentence in sentences:
            if (not 24 <= len(sentence) <= 360 or sentence in candidates or
                    _ARTICLE_FILLER.search(sentence) or re.search(r"https?://|\bwww\.", sentence)):
                continue
            event = re.search(r"\b(?:launch\w*|releas\w*|debut\w*|introduc\w*|open(?:s|ed)?|clos(?:e[sd]?)?|start(?:s|ed)?|end(?:s|ed)?|availab\w*|add(?:s|ed)?|expand\w*|remov\w*|chang\w*|replac\w*|improv\w*|returns?)\b", sentence, re.I)
            when = re.search(r"\b(?:\d+(?:\.\d+)*|January|February|March|April|May|June|July|August|September|October|November|December|UTC)\b", sentence)
            scope = re.search(r"\b(?:including|includes?|lineup|eligib\w*|applies to|available to|ranging from|access to)\b", sentence, re.I)
            score = 3 * bool(event) + 2 * bool(when) + 2 * bool(scope) + 4 * bool(_WEEKDAY.search(sentence))
            score += 3 * bool(re.search(r"\b(?:PTU|EPTU|all waves|roadmap update)\b", sentence, re.I))
            score += 4 * (sentence.count(",") >= 3 and len(sentence) >= 80)
            if re.search(r"\b(?:we hope|we believe|nostalgic|look forward to in the year ahead)\b", sentence, re.I):
                continue
            candidates[sentence] = (score, index)
    ranked = sorted(candidates, key=lambda s: candidates[s][0], reverse=True)
    meaningful = [s for s in ranked if candidates[s][0] > 0] or ranked[:3]
    selected = []
    covered = set()
    for sentence in meaningful:
        paragraph = candidates[sentence][1]
        if paragraph not in covered:
            selected.append(sentence)
            covered.add(paragraph)
    selected.extend(s for s in meaningful if s not in selected)
    chosen = set(selected[:6])
    return [s for s in candidates if s in chosen]


_PATCH_TOPICS = {
    "contracts": "合约", "missions": "任务", "audio": "音效", "eye tracking": "眼动追踪",
    "ships and vehicles": "舰船与载具", "locations": "地点", "starchitect locations": "地点设施",
    "genesis and nyx i": "创世纪与尼克斯 I", "weapons": "武器", "vehicles": "载具",
    "arena commander": "竞技场指挥官", "user interface": "操作界面",
}
_PATCH_CHANGE = re.compile(
    r"\b(?:add(?:ed)?|increased?|reduced?|improved?|adjusted?|updated?|removed?|retuned?|fixed|"
    r"addressed|corrected|reworked|resolved|changed|raised|lowered|limited|before|now)\b", re.I
)
_PATCH_GAMEPLAY = re.compile(
    r"\b(?:cargo|freight|missions?|courier|contracts?|inventory|quantum|performance|stability|deadlock|"
    r"hangars?|crash|low and medium settings|accessibility|progress(?:ion)?)\b", re.I
)


def _patch_scope(body):
    fields = {}
    for line in body.splitlines():
        match = re.fullmatch(r"(Audience|Server Info|Long[- ]Term Persistence)\s*:\s*(.{1,90})", _clean(line), re.I)
        if match:
            fields[match[1].lower().replace("-", " ")] = match[2].strip()
    parts = []
    if audience := fields.get("audience"):
        translation = {"all backers": "全体支持者", "all waves": "各批次测试玩家", "evocati": "Evocati 测试玩家"}
        parts.append("面向" + translation.get(audience.casefold(), audience))
    if server := fields.get("server info"):
        region = re.fullmatch(r"(\w+)\s+Channel\s*[-–—]\s*(US|EU|AU|ASIA)\s+Only", server, re.I)
        regions = {"US": "美国", "EU": "欧洲", "AU": "澳大利亚", "ASIA": "亚洲"}
        parts.append(f"{region[1].upper()} 仅开放{regions[region[2].upper()]}区服务器" if region else "服务器为 " + server)
    if persistence := fields.get("long term persistence"):
        state = {"enabled": "已启用", "disabled": "已关闭"}
        parts.append("长期持久化（LTP）" + state.get(persistence.casefold(), "为 " + persistence))
    return "，".join(parts) + "。" if parts else ""


def _patch_reward(source):
    match = re.fullmatch(
        r"(\d+(?:\.\d+)?)\s*[x×]\s+(rep(?:utation)?|xp)\s+reward multiplier is "
        r"(?:currently )?active on (PTU|EPTU|LIVE)[.!]?", source, re.I,
    )
    if match:
        reward = "经验" if match[2].casefold() == "xp" else "声望"
        return f"本轮 {match[3].upper()} 的{reward}奖励为通常的 {match[1]} 倍。"
    return ""


def patch_points(body, limit=3):
    """按章节挑选有独立含义的原文条目，优先覆盖不同玩法和问题类型。"""
    candidates = []
    seen = set()
    section = ""
    topic = ""
    for raw in body.splitlines():
        line = _clean(raw)
        heading = line.strip(":").casefold()
        if heading in _SECTIONS or heading in {"crash fixes", "crash fixes and stability"}:
            section = _SECTIONS.get(heading, "崩溃修复")
            topic = section
            continue
        # 正式服公告会把新增任务、装备等写成简短的三角项目符号列表。
        feature_bullet = section in {"新增内容", "功能更新", "玩法更新"} and line.startswith("►")
        if feature_bullet:
            line = line.lstrip("► ").strip()
        if not line or re.search(r"https?://", line) or re.match(
            r"^(?:audience|server info|long term persistence|patch should now show|version\s+\d|alpha patch|character (?:copy|reset))", line, re.I
        ):
            continue
        if not feature_bullet and section and section != "测试重点" and re.fullmatch(
            r"[A-Z][\w'-]*(?: (?:[A-Z][\w'-]*|and|of|the|&)){0,6}", line
        ):
            topic = line.casefold()
            continue
        tagged = re.match(r"^(Potential Fix|Fixed(?: an issue)?|Fixed issue|Known Issue)\s*[:–-]\s*(.+)", line, re.I)
        label = _PATCH_TOPICS.get(topic, section or "更新")
        if tagged:
            label = {"potential fix": "尝试修复", "known issue": "已知问题"}.get(tagged[1].casefold(), "修复")
            if section == "崩溃修复" and label == "尝试修复":
                label = "稳定性·尝试修复"
            line = tagged[2]
        min_length = 10 if tagged or section == "测试重点" or _PATCH_CHANGE.search(line) else 30
        if not line or (not feature_bullet and len(line) < min_length):
            continue
        if not section and not tagged and not _PATCH_CHANGE.search(line):
            continue
        for sentence in _SENTENCE.split(line):
            # A second sentence may contain the actionable change after a general introductory sentence.
            if not sentence or len(sentence) > 300 or sentence in seen or re.match(
                r"^(?:this means|these include|they also|\d+ of these)\b", sentence, re.I
            ):
                continue
            seen.add(sentence)
            measurable = re.search(r"\b\d[\d,.]*(?:x\b|\s*(?:SCU|%|times|seconds|minutes)\b)", sentence, re.I)
            changes = {word.lower() for word in _PATCH_CHANGE.findall(sentence)}
            gameplay = {word.lower() for word in _PATCH_GAMEPLAY.findall(sentence)}
            score = 3 * bool(measurable) + 2 * min(len(changes), 2) + 2 * min(len(gameplay), 2)
            # Prefer a clearly scoped fix to a line combining a symptom and a separate change of limit.
            if tagged and re.search(r",\s*which\b", sentence, re.I):
                score -= 7
            if len(sentence) > 140 and re.search(r"\b(?:baked|imposters?|specular|shader)\b", sentence, re.I):
                score -= 3
            if 45 <= len(sentence) <= 160:
                score += 1
            if feature_bullet:
                score = 0  # Preserve the publisher's order for short named features.
            if section == "崩溃修复" and re.search(r"\b(?:cargo|inventory|mission|hangar)\b", sentence, re.I):
                score += 2
            candidates.append((section, topic, label, sentence, score))
    # Pick one key change, repair and testing item first, then cover remaining sections before repeats.
    ranked = sorted(candidates, key=lambda candidate: -candidate[4])
    features = {"新增内容", "功能更新", "玩法更新", ""}
    selected = []
    groups = [
        [row for row in ranked if row[0] in features and row[2] not in {"尝试修复", "已知问题", "修复"}],
        [row for row in ranked if row[0] == "修复"] or [row for row in ranked if row[2] in {"尝试修复", "修复"}],
        [row for row in ranked if row[0] == "测试重点"],
        [row for row in ranked if row[2] == "已知问题"],
        [row for row in ranked if row[0] == "崩溃修复"],
    ]
    for rows in groups:
        if rows and rows[0] not in selected:
            selected.append(rows[0])
    for row in ranked:
        if row[1] not in {previous[1] for previous in selected}:
            selected.append(row)
    selected.extend(row for row in ranked if row not in selected)
    return [(label, sentence) for _, _, label, sentence, _ in selected[:limit]]


async def _run_child(args, data, timeout):
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(data), timeout)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        raise ValueError("本地翻译未正常结束")
    return out


async def _translated(lines):
    if not lines:
        return []
    async with _TRANSLATION_LOCK:
        try:
            raw = await _run_child(hunyuan_command(_TRANSLATION, lines), b"", 60)
            return translated_lines(raw, len(lines))
        except (OSError, ValueError, asyncio.TimeoutError) as exc:
            log.warning("主翻译器不可用，将调用本地备用模型：%s", type(exc).__name__)
        worker = _TRANSLATION / "venv" / "Scripts" / "python.exe"
        args = [str(worker), "-B", "-X", "utf8", str(Path(__file__).with_name("news_translate.py")), str(_TRANSLATION)]
        try:
            rows = json.loads(await _run_child(args, json.dumps(lines).encode(), 20))
            if len(rows) == len(lines) and all(isinstance(s, str) and s.strip() for s in rows):
                return rows
        except (OSError, ValueError, asyncio.TimeoutError) as exc:
            log.warning("本地备用翻译不可用：%s", type(exc).__name__)
        return []


def _message(lines, url):
    # 保留原题和可点的整条链接；极长的译文优先去掉次要要点。
    while len(lines) > 1 and lines[-1].startswith("• ") and len(("\n".join([*lines, url])).encode()) > 1850:
        lines.pop()
    return "\n".join([*lines, url])


_MOTD_DAYS = {
    "mánadagr": "周一", "tysdagr": "周二", "monday": "周一", "tuesday": "周二",
    "wednesday": "周三", "thursday": "周四", "friday": "周五", "saturday": "周六", "sunday": "周日",
}
_MOTD_PLAN = re.compile(
    r"we are (?:currently )?putting together a new build for a potential "
    r"(?P<version>\d+(?:\.\d+)+) (?P<channel>PTU|EPTU|LIVE) release(?P<today> later today)?[.!]?", re.I,
)
_MOTD_RELEASE = re.compile(
    r"a new (?P<version>\d+(?:\.\d+)+) (?P<channel>PTU|EPTU|LIVE) update is now available to all backers"
    r"[.!]?(?:\s+(?:version\s*:?\s*)(?P<build>\d+(?:\.\d+)+[-.](?:EPTU|PTU|LIVE)[.-]\d+)[.!]?)?", re.I,
)


def _motd_wording(source):
    # Match the complete statement so exceptions or qualifications cannot get lost.
    if match := _MOTD_PLAN.fullmatch(source):
        when = "公告当天晚些时候" if match["today"] else "后续"
        return f"团队正在准备 {match['version']} {match['channel'].upper()} 的新构建，可能在{when}发布。"
    if match := _MOTD_RELEASE.fullmatch(source):
        build = f"，版本号为 {match['build']}" if match["build"] else ""
        return f"{match['version']} {match['channel'].upper()} 更新已向全体支持者开放{build}。"
    return ""


def _motd_translation_ok(source, translated):
    if not re.search(r"[\u3400-\u9fff]", translated):
        return False
    tokens = re.findall(r"\b(?:\d+(?:\.\d+)*(?:[-.](?:EPTU|PTU|LIVE)[.-]\d+)?|EPTU|PTU|LIVE)\b", source, re.I)
    if any(not re.search(r"(?<![A-Za-z0-9.])" + re.escape(token) + r"(?![A-Za-z0-9]|\.\d)", translated, re.I)
           for token in tokens):
        return False
    qualifiers = (
        (r"\b(?:potential(?:ly)?|might|may|could|hope|hoping|aiming|targeting|tentative|if)\b", "可能|或许|希望|预计|有望|暂定|争取|计划|目标|如果|若"),
        (r"\b(?:no|not|never|cannot|won't|isn't|aren't|delayed|postponed|cancelled|canceled)\b", "不|未|没|推迟|延期|取消|延后|延迟"),
    )
    return all(not re.search(pattern, source, re.I) or re.search(expected, translated) for pattern, expected in qualifiers)


async def motd_brief(lines: list[str], url: str) -> str:
    """Format the changed Spectrum notices in source order, keeping their day and release certainty."""
    rows = []
    for line in lines:
        line = _clean(line).lstrip("☁️ ").removeprefix(":cloud:").strip()
        day = re.match(r"^\(([^()]{1,24})\)\s*", line)
        label = _MOTD_DAYS.get(day[1].casefold(), day[1]) if day else "频道动态"
        for part in (line[day.end():] if day else line).split("|"):
            source = _clean(part)
            if source:
                rows.append((label, source, _motd_wording(source)))
    originals = list(dict.fromkeys(source for _, source, text in rows if not text))
    translations = dict(zip(originals, await _translated(originals))) if originals else {}
    message = ["【测试服公告】Spectrum 测试频道每日公告"]
    for label, source, text in rows:
        if not text:
            candidate = translations.get(source, "")
            text = candidate if _motd_translation_ok(source, candidate) else "原文 · " + source
        point = f"• {label}｜{text}"
        # A long single paragraph must still leave room for the heading and the official source.
        if len(point.encode()) > 1300:
            point = point.encode()[:1297].decode(errors="ignore").rstrip() + "…"
        message.append(point)
    return _message(message, url)


async def patch_brief(svc, note):
    channel = _CHANNELS.get((note.channel or "").upper(), note.channel or "")
    try:
        body = await svc.patch_note_text(note)
    except (DataSourceError, httpx.HTTPError):
        body = ""
    build = re.search(r"\b\d+(?:\.\d+){1,3}[-.](?:EPTU|PTU|LIVE|HOTFIX|EVOCATI)[.-]\d{5,}\b", body + "\n" + note.title, re.I)
    heading = " · ".join(x for x in (channel, build[0] if build else note.version or note.title) if x)
    points = patch_points(body, limit=7)
    points.sort(key=lambda row: (row[0] != "测试重点", "修复" in row[0] or row[0] == "已知问题"))
    rendered = {source: _patch_reward(source) for _, source in points}
    originals = [source for source, text in rendered.items() if not text]
    # Keep unrelated items out of the same model prompt: a glossary term or a number from one
    # sentence may otherwise be inserted into another. Stop retrying if the local translators fail.
    for source in originals:
        translated = await _translated([source])
        if not translated:
            break
        rendered[source] = translated[0]
    lines = [f"【游戏补丁】{heading}"]
    if build:
        from .production_data import catalog_meta
        meta = catalog_meta(svc, (note.channel or "").upper())
        if meta.get("delta") and meta["version"].upper() == build[0].upper():
            lines.append("• 游戏资料变化｜" + meta["delta"])
    if scope := _patch_scope(body):
        lines.append(f"• 适用范围｜{scope}")
    for label, source in points:
        text = rendered[source] or "原文要点 · " + source
        units = re.findall(r"\b([\d,]+(?:[./]\d+)?)\s*(SCU|aUEC|UEC|Hz|FPS)\b", source, re.I)
        if rendered[source] and any(
            not re.search(r"(?<![\d./])" + re.escape(number.replace(",", "")) + r"\s*" + re.escape(unit) + r"(?![a-z])",
                          text.replace(",", ""), re.I)
            for number, unit in units
        ):
            text = "官方原文 · " + source
        if rendered[source] and re.search(r"[\u3400-\u9fff]", text) and text[-1].isalnum() and not text.startswith("官方原文"):
            text += "。"
        if label in {"合约", "任务"}:
            text = re.sub(r"在[你您]接受之前", "在接取前", text).replace("他们的目标", "任务目标")
        lines.append(f"• {label}｜{text}")
    if not points:
        lines.append("补丁说明已发布，可查看官方原文。")
    return _message(lines, note.url)


async def commlink_brief(svc, link):
    paragraphs = await article_paragraphs(svc.client, link.url, svc.settings.http_proxy)
    points = _article_points(paragraphs)
    if not points and link.summary:
        # 列表的导语可能停在半个英文单词上，只取完整句。
        points = [s for s in _SENTENCE.split(link.summary)
                  if s.rstrip().endswith((".", "!", "?")) and not _ARTICLE_FILLER.search(s)][:4]
    # 列表会给周报栏目名追加日期，有时和正文中实际的排期不符。
    weekly = re.fullmatch(r"(This Week in Star Citizen)(?:\s*[-–—|:].*)?", link.title, re.I)
    source_title = weekly[1] if weekly else link.title
    translated = await _translated([source_title, *points])
    title = translated[0] if translated else source_title
    if weekly:
        title = "星际公民本周动态"
    elif not re.search(r"[A-Za-z\u3400-\u9fff]", re.sub(r"[年月日星期周]", "", title)):
        title = source_title
    lines = [f"【官网资讯】{title}"]
    if title.casefold() != source_title.casefold():
        lines.append(f"原题：{source_title}")
    if points:
        if not translated:
            lines.append("原文要点")
        for source, text in zip(points, translated[1:] if translated else points):
            if translated:
                # 离线译器偶尔会省略测试服标识，或混淆同句出现的两个栏目名称。
                if re.search(r"\bPTU\b", source) and not re.search(r"PTU|测试服", text, re.I):
                    text = "PTU 测试服：" + text
                if re.search(r"Roadmap Update and Roadmap Roundup", source, re.I):
                    text = re.sub(r"(路线图(?:更新|解读|汇总))(?:和|与|及|、)\1", "路线图更新和路线图解读", text)
                if re.search(r"handling improvements", source, re.I):
                    text = text.replace("处理功能的改进", "载具操控方面的改进")
            lines.append(f"• {text}")
    else:
        lines.append("官方文章已发布，可查看官方原文。")
    return _message(lines, link.url)
