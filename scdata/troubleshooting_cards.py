"""为已核对的单条错误资料排版，使用舰队版 /KOOK 面板。"""

import base64
import io
import re
from pathlib import Path
from urllib.parse import urlsplit

import segno

from .brand import AI_NAME, FLEET_NAME
from .panels import render_panel

PROJECT = Path(__file__).resolve().parents[1]
CARD_DIR = PROJECT / "data" / "troubleshooting_cards"

SOURCE_TITLES = {
    "support.robertsspaceindustries.com": "RSI 官方说明",
    "status.robertsspaceindustries.com": "RSI 服务公告",
    "robertsspaceindustries.com": "CIG 官方公告",
    "issue-council.robertsspaceindustries.com": "Issue Council 记录",
    "www.easy.ac": "Easy Anti-Cheat 厂商说明",
    "web.archive.org": "历史网页存档",
    "star-citizen.wiki": "CIG 旧文的社区存档",
    "api.star-citizen.wiki": "CIG 旧文的社区存档",
    "www.reddit.com": "玩家当时的反馈",
    "github.com": "客户端文本的社区存档",
    "raw.githubusercontent.com": "客户端文本的社区存档",
    "starcitizen.fandom.com": "待核实的社区线索",
    "www.fixverse.space": "待核实的社区线索",
    "fixverse.space": "待核实的社区线索",
    "www.starcitizen-community.de": "待核实的社区线索",
}


def _png_uri(content):
    return "data:image/png;base64," + base64.b64encode(content).decode("ascii")


def source_for(entry):
    urls = entry["urls"]
    if entry["group"] == "客户端提示文本":
        # 中英文资源交叉核对。中文网页链接带行号，便于玩家直接找原文。
        return next((url for url in urls if "github.com/" in url and "#L" in url), urls[0])
    if entry["group"] == "启动器" and "官方专项处置" in entry["evidence"]:
        return next((url for url in urls if urlsplit(url).hostname == "support.robertsspaceindustries.com"), urls[0])
    if "社区保存正文" in entry["evidence"]:
        return next((url for url in urls if urlsplit(url).hostname == "api.star-citizen.wiki"), urls[0])
    return urls[0]


def card_html(entry, checked_at):
    source = source_for(entry)
    heading = SOURCE_TITLES.get(urlsplit(source).hostname, "资料出处")
    qr = io.BytesIO()
    segno.make_qr(source, error="m").save(qr, kind="png", scale=8, border=4)
    sentences = re.split(r"(?<=。)(?=.)", entry["action"].strip())
    instructions = (
        [f"{i}. {sentence}" for i, sentence in enumerate(sentences, 1)]
        if len(sentences) > 1 else sentences
    )
    sections = [
        {"kind": "text", "title": {"错误分类": "分类说明", "待核实线索": "核实情况"}.get(entry["group"], "错误含义"), "paragraphs": [entry["meaning"]]},
        {"kind": "text", "title": "排查方法", "paragraphs": instructions},
    ]
    if entry.get("next"):
        sections.append({"kind": "text", "title": "进一步处理", "paragraphs": [entry["next"]]})
    sections.append({
        "kind": "qr", "title": heading, "src": _png_uri(qr.getvalue()),
        "lines": ["长按识别二维码，查看这条资料的出处。", entry["evidence"]],
    })
    context = {
        "brand": {"fleet": FLEET_NAME, "ai": AI_NAME},
        "title": entry["context"],
        "subtitle": "星际公民 · " + entry["group"],
        "caption": "查询命令　/排障 " + entry["codes"][0],
        "facts": [{
            "k": "错误代码 / 提示" if len(entry["codes"]) == 1 else "相关代码 / 提示",
            "v": " / ".join(c.upper() if re.fullmatch(r"\d+k", c, re.I) else c for c in entry["codes"]),
            "stars": None,
            "wide": sum(map(len, entry["codes"])) > 25,
        }],
        "sections": sections,
        "source": f"资料核对 {checked_at}　·　{entry['id']}",
    }
    style = """
    .footer { align-items: center; }
    .header > div, .fact, .qr-text { min-width: 0; overflow-wrap: anywhere; }
    .qr { flex: none; image-rendering: pixelated; }
    """
    return render_panel(context).replace("</style>", style + "</style>", 1)
