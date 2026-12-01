"""独立子进程：仅翻译传入的公开英文摘句；不联网、不常驻显存。"""

import json
from pathlib import Path
import re
import sys


TERMS = {
    "IAE": "星际航空航天博览会", "guild": "公会", "reputation": "声望", "Rep reward": "声望奖励",
    "mobiGlas": "mobiGlas", "PTU": "PTU 测试服", "quantum travel": "量子航行",
    "Star Citizen": "星际公民", "ships": "舰船", "bounty": "赏金", "server meshing": "服务器网格",
    "points of interest": "兴趣点", "FPS": "FPS", "VOIP": "语音通讯", "Nyx": "尼克斯",
    "issue": "问题", "exploit": "可被玩家利用的漏洞",
    "Kruger": "克鲁格", "Consolidated Outland": "联合外域", "Grey's Market": "格雷黑市",
    "Greycat": "灰猫", "Drake": "德雷克", "Anvil": "铁砧", "MISC": "MISC", "Aegis": "圣盾",
    "Origin": "起源", "Crusader": "十字军", "Banu": "巴努",
    "Vehicle Combat Balance Pass": "载具战斗平衡调整", "Committed": "已确定",
    "a dozen": "十二", "Best in Show": "最佳展示", "Coin Display Case": "纪念币展示盒",
    "hangar": "机库", "any of": "其中任意一个",
    "RSI Perseus": "RSI 英仙座", "Drake Corsair": "德雷克海盗船", "Drake Ironclad Assault": "德雷克铁甲突袭型",
    "SCU": "SCU（标准货物单位）", "pledges": "赞助项目", "location inventory": "地点库存",
    "freight elevator": "货运电梯", "minimap": "小地图", "courier contracts": "快递合约",
    "notice board": "任务公告板", "biome": "生物群系", "deadlock": "死锁",
    "tiles": "地块", "fully baked": "完成预计算", "courier contract": "快递合约",
    "rain sheets": "雨幕", "rain refraction": "雨水折射效果", "stretched": "拉伸变形",
    "server deadlock": "服务器死锁", "destructible elements": "可破坏物体", "vehicle": "载具",
    "Patch Watch": "补丁前瞻", "Roadmap Update": "路线图更新", "Roadmap Roundup": "路线图解读", "Behind the Ships": "《舰船幕后》",
    "Subscriber Comm-Link": "订阅者专栏", "Newsletter": "通讯简报", "all waves": "所有测试批次",
    "Salvage": "打捞", "Missile Lock": "导弹锁定", "ground vehicles": "地面载具",
    "handling improvements": "操控改进", "medical gameplay": "医疗玩法",
}


def hunyuan_command(root, lines):
    """腾讯 HY-MT1.5 的术语干预提示；逐行编号，避免将不同条目的译文串在一起。"""
    sources = "\n".join(f"{i}. {line}" for i, line in enumerate(lines, 1))
    glossary = [f"{en} 翻译成 {zh}" for en, zh in TERMS.items()
                if re.search(r"\b" + re.escape(en) + r"s?\b", sources, re.I)]
    instructions = ("参考下面的游戏术语翻译：\n" + "\n".join(glossary) + "\n\n") if glossary else ""
    prompt = instructions + "将以下游戏资讯逐行翻译为简体中文，保留编号、数字和专有名词，只输出对应的译文：\n" + sources
    return [
        str(root / "llama" / "llama-completion.exe"), "-m", str(root / "HY-MT1.5-1.8B-Q4_K_M.gguf"),
        "-t", "6", "-c", "2048", "-n", "850", "--temp", "0", "--conversation", "--single-turn",
        "--no-display-prompt", "--color", "off", "-p", prompt,
    ]


def translated_lines(output, count):
    text = output.decode("utf-8").replace("[end of text]", "").strip()
    if count == 1 and len(text.splitlines()) == 1 and re.search(r"[\u3400-\u9fff]", text):
        if not re.match(r"^\d+[.、)．]\s*", text):
            return [text]
    rows = re.findall(r"(?m)^\s*(\d+)[.、)．]\s*(.+?)\s*$", text)
    if [i for i, _ in rows] != [str(i) for i in range(1, count + 1)]:
        raise ValueError("译文缺行")
    return [row for _, row in rows]


def argos(root, lines):
    import ctranslate2
    import sentencepiece

    pkg = root / "translate-en_zh-1_9"
    pieces = sentencepiece.SentencePieceProcessor(model_file=str(pkg / "sentencepiece.model"))
    model = ctranslate2.Translator(str(pkg / "model"), device="cpu", compute_type="int8", intra_threads=2)
    results = model.translate_batch([pieces.encode(s, out_type=str) for s in lines],
                                   beam_size=4, max_decoding_length=240, replace_unknowns=True)
    return ["".join(row.hypotheses[0]).replace("▁", " ").strip() for row in results]


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    sources = json.load(sys.stdin)
    print(json.dumps(argos(directory, sources), ensure_ascii=False))
