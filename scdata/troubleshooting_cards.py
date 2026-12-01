"""为已核对的单条错误资料排版，使用舰队版 /KOOK 面板。"""

import base64
import io
import json
import re
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

import segno

from .brand import card_brand
from .panels import render_panel

PROJECT = Path(__file__).resolve().parents[1]
CARD_DIR = PROJECT / "data" / "troubleshooting_cards"
APPROVED_30000 = "0555be3c7771e2091f795307e929bc0e51b073be40c5c47fd3b85977b06a5d20"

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


def _approved_copy(context, entry, checked_at, qr_uri):
    """保留已确认的 30000 样张文案，始终用当前模板绘制。"""
    if entry["id"] != "SC-002" or checked_at != "2026-11-27":
        return
    fingerprint = sha256(json.dumps(entry, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if fingerprint != APPROVED_30000:
        return
    code, alias = entry["codes"][:2]
    context.update({
        "title": "游戏服务器连接超时",
        "subtitle": "星际公民 · 游戏内断线排查",
        "caption": f"查询命令　/排障 {code}",
        "facts": [{"k": "错误代码 / 常用简称", "v": f"{code} / {alias.upper()}", "stars": None}],
        "sections": [
            {"kind": "text", "title": "为什么会掉线", "paragraphs": [
                "游戏服务器崩溃，或客户端等待服务器回应超时，都可能导致连接中断。"
            ]},
            {"kind": "text", "title": "按顺序排查", "paragraphs": [
                "1. 在群里发 /状态 查看 RSI 服务状态。如果有故障公告，等服务恢复后再进游戏。",
                "2. 如果服务正常，从系统托盘退出 RSI 启动器，再打开一次并重新登录。",
                "3. 若仍掉线，在启动器设置里选中当前游戏版本，点 Verify 校验文件。如果开着 VPN，可暂时关闭后重试。",
            ]},
            {"kind": "qr", "title": "RSI 官方说明", "src": qr_uri, "lines": [
                "长按识别二维码，查看 30000 官方排障原文。",
                "若反复出现，记下报错时间和游戏版本，",
                "附上 Game.log 向 Issue Council 反馈。",
            ]},
        ],
        "source": "RSI 客服知识库　·　资料核对 " + checked_at,
    })


def card_html(entry, checked_at, generated_at):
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
    qr_uri = _png_uri(qr.getvalue())
    sections.append({
        "kind": "qr", "title": heading, "src": qr_uri,
        "lines": ["长按识别二维码，查看这条资料的出处。", entry["evidence"]],
    })
    context = {
        "brand": card_brand(),
        "kook_panel": True,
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
        "generated_at": generated_at,
    }
    _approved_copy(context, entry, checked_at, qr_uri)
    style = """
    .header > div, .fact, .qr-text { min-width: 0; overflow-wrap: anywhere; }
    .qr { flex: none; image-rendering: pixelated; }
    """
    return render_panel(context).replace("</style>", style + "</style>", 1)
