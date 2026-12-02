"""从同一份播报生成 QQ 图片下方的短摘要。"""

import re

_URL = re.compile(r"https?://[^\s<>，。；！？、）】]+", re.I)
_SOURCE_LABEL = re.compile(r"^(?:官方原文|原文链接|原文|来源|链接)\s*[：:]?\s*$")
_STORE_ROW = re.compile(r"^(整船 WB|WB CCU) (上架|下架|恢复销售|售罄|暂不可购)｜(.+)")


def brief_body(message: str) -> str:
    lines = (_URL.sub("", line).strip() for line in message.splitlines())
    return "\n".join(line for line in lines if line and not _SOURCE_LABEL.fullmatch(line))


def _store_caption(lines):
    groups = {}
    for line in lines:
        match = _STORE_ROW.fullmatch(line)
        if match:
            kind, action, item = match.groups()
            groups.setdefault((kind, action), []).append(item.partition(" · ")[0])
    if not groups:
        return ""
    changes = []
    for (kind, action), items in groups.items():
        name = "整船 WB " if kind == "整船 WB" else " WB 升级包"
        changes.append(f"{len(items)} 款{name}{action}")
    names = list(dict.fromkeys(items[0] for items in groups.values()))
    examples = "、".join(names[:2])
    return f"本条商店变动中，{'，'.join(changes)}。" + (f"涉及商品有 {examples}。" if len(examples) <= 105 else "")


def _sentence(text):
    text = re.sub(r"(?<=[A-Za-z0-9])(?=[\u3400-\u9fff])|(?<=[\u3400-\u9fff])(?=[A-Za-z0-9])", " ", text)
    return text if text.endswith(("。", "！", "？", ".", "!", "?", "…")) else text + "。"


def _news_excerpt(text):
    # 周报常用两句介绍同一节目，图下直接保留节目、时间和它明确列出的主题。
    program = re.match(r"^(周[一二三四五六日天])[，,]\s*(《[^》]+》)", text)
    if program and "包括" in text:
        topics = re.split(r"[。！？]", text.rpartition("包括")[2], maxsplit=1)[0]
        if topics:
            return f"{program[1]}的{program[2]}将介绍{topics}。"
    text = re.sub(r"[，,]\s*(?:您|你)(?:可以|可)在\s*Spectrum\s*上查看最新的补丁说明[。！]?$", "。", text, flags=re.I)
    return re.sub(r"(^|[：:])至此[，,]\s*", r"\1", text)


def _caption_priority(point, category):
    label, _, detail = point.partition("｜")
    if category == "游戏补丁":
        if label in ("测试重点", "已知问题"):
            return 0
        return 2 if ("修复" in label or label == "适用范围") else 1
    text = detail or point
    if re.search(r"开放|报名|截止|限时|上线", text):
        return 0
    if re.search(r"调整|改进|修复|改动|锁定|实装", text):
        return 1
    return 2


def brief_caption(body: str) -> str:
    lines = body.splitlines()
    if not lines:
        return "RSI 官方动态已更新。"
    heading = lines[0]
    category, sep, title = heading.removeprefix("【").partition("】")
    if category == "RSI 商店变动" and (caption := _store_caption(lines[1:])):
        return caption
    title = title.strip() if sep else heading
    points = []
    labels = set()
    bullets = [line[2:] for line in lines[1:] if line.startswith("• ")]
    # MOTD frequently keeps an older release underneath today's tentative plans.
    ordered = bullets if category == "测试服公告" else sorted(bullets, key=lambda s: _caption_priority(s, category))
    for point in ordered:
        label, split, detail = point.partition("｜")
        detail = (detail if split else label).strip()
        if not detail or (split and label in labels):
            continue
        if not re.search(r"[\u3400-\u9fff]", detail):
            continue
        if category == "测试服公告":
            if detail.startswith("原文 · "):
                if not points:
                    return "Spectrum 测试频道公告已更新，本条内容见卡片内的官方原文。"
                continue
            if label and label != "频道动态":
                detail = f"{label}公告：{detail}"
        elif category == "官网资讯":
            detail = _news_excerpt(detail)
        elif split and "已知" in label:
            detail = "已知问题包括" + detail
        elif split and ("尝试" in label or "潜在" in label):
            detail = "官方列为尝试修复的问题包括" + detail
        sentence = detail if len(detail) <= 100 else re.split(r"(?<=[。！？])", detail, maxsplit=1)[0]
        if len(sentence) > 118:
            continue
        if points and sum(map(len, points)) + len(sentence) > 145:
            continue
        points.append(_sentence(sentence))
        if split:
            labels.add(label)
        if len(points) == 2:
            break
    if points:
        return "".join(points)
    if bullets:
        return f"{title or category}已发布，卡片收录了本次更新的原文要点。"
    return " ".join([title or category, *[s for s in lines[1:] if not s.startswith("原题：")][:1]]).strip()
