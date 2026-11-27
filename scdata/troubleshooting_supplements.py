"""把手册的分类标题和待核实线索转成可单独查看的补充卡。"""

from collections import defaultdict

ISSUE_COUNCIL_GUIDE = "https://support.robertsspaceindustries.com/hc/en-us/articles/115009643527"
FALLBACK = "如能复现，请记录版本、发生时间、所在窗口和完整弹窗，向 Issue Council 反馈。"


def supplemental_entries(data: dict) -> list[dict]:
    sources = [
        source["url"] for source in data.get("reference_sources", ())
        if "LocalizationData" in source["url"] or "scunpacked-data" in source["url"]
    ]
    # 中文固定版本将全部 ui_error_title_* 标题集中在这段。
    sources = [
        url + "#L87933-L87951" if "94e9f51747d96049465cf5e9008d67d9ac7336bb" in url else url
        for url in sorted(sources, key=lambda url: "LocalizationData" not in url)
    ]
    rows = []
    for code, title in data.get("family_titles", {}).items():
        rows.append({
            "id": f"FAMILY-{code}", "codes": [code], "search_terms": [code, title],
            "group": "错误分类", "context": f"分类标题 · {title}",
            "meaning": f"客户端用「{title}」标记这一类故障。仅凭分类标题无法确定具体原因。",
            "action": "找到弹窗里的完整数字代码或英文提示，再用 /排障 查询。若窗口只显示标题，可保留整张截图供核对。",
            "next": FALLBACK, "evidence": "中英文客户端资源中的分类标题",
            "urls": [*sources, ISSUE_COUNCIL_GUIDE],
        })

    aliases = defaultdict(list)
    mentions = data.get("unverified_community_mentions", {})
    for code in mentions:
        # 十进制和十六进制写法对应同一数值时共用一张卡。
        number = str(int(code, 16)) if code.lower().startswith("0x") else code
        aliases[number].append(code)

    for number, codes in aliases.items():
        rows.append({
            "id": f"PENDING-{number}", "codes": codes, "search_terms": codes.copy(),
            "group": "待核实线索", "context": "社区提及 · 尚待核实",
            "meaning": "社区资料中出现过这个编号。现有证据不足以确认它在《星际公民》中的含义和专属处理方法。",
            "action": "核对弹窗标题和全部文字，记录发生在游戏、启动器还是系统窗口。可用提示原文再查询。",
            "next": FALLBACK, "evidence": "社区线索。暂无已核实的专属处置",
            "urls": list(dict.fromkeys([*(mentions[c] for c in codes), ISSUE_COUNCIL_GUIDE])),
        })
    return rows
