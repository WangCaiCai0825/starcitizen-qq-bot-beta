"""给 QQ 官方机器人设置群聊的指令面板（群里 @ 机器人后输入「/」弹出的列表）。

面板登记在 QQ 开放平台的账号上，后台没有设置界面，只能调接口（/v2/panels）。
改完对所有群立即生效。用法（在项目根目录）：
    .venv\\Scripts\\python.exe scripts\\qq_panel.py          看现在的面板
    .venv\\Scripts\\python.exe scripts\\qq_panel.py apply    按下面的 ITEMS 创建或更新
AppID / AppSecret 从 .env.dev 的 QQ_BOTS 读取，不会打印出来。
"""

import json
import sys
import unicodedata
from pathlib import Path

import httpx

API = "https://api.bot.qq.com"
REMARK = "守岸人号舰载AI 群聊指令（scripts/qq_panel.py 维护）"
# 顺序就是面板里的显示顺序；名字不用写「/」，QQ 会自己加上
ITEMS = [
    ("帮助", "全部指令说明"),
    ("船", "舰船卡片：性能、价格、购买地点"),
    ("物品", "组件、武器、护甲卡片"),
    ("价格", "商品实时买卖价、库存需求"),
    ("路线", "利润最高的贸易路线"),
    ("维克洛", "维克洛交换合约材料"),
    ("玩家", "RSI 公民档案"),
    ("舰队", "舰队卡片"),
    ("集结", "查看或发起集结"),
    ("加入", "报名集结"),
    ("状态", "RSI 服务器状态"),
    ("kook", "KOOK 语音服务器"),
    ("邀请奖励", "邀请奖励档位，可带人数查进度"),
    ("礼宾", "礼宾档位，可带累计消费查档位"),
    ("节日", "星际公民节日倒计时"),
    ("机库", "行政机库开放时间和指示灯"),
    ("ccu", "官网在售的船，可算升级差价"),
    ("wb", "官网实时 WB CCU"),
    ("船厂", "舰船制造商和旗下舰船"),
    ("更新", "最新补丁说明和官方新闻"),
]


def width(text: str) -> int:
    """QQ 按显示宽度算长度：中文等宽字符算 2。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def credentials() -> tuple[str, str]:
    for line in Path(".env.dev").read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("QQ_BOTS"):
            value = line.split("=", 1)[1].strip()
            if value[:1] in "'\"" and value[-1:] == value[:1]:
                value = value[1:-1]
            bot = json.loads(value)[0]
            return str(bot["id"]), str(bot["secret"])
    raise SystemExit(".env.dev 里没有 QQ_BOTS")


def call(client: httpx.Client, method: str, path: str, **kwargs) -> dict:
    resp = client.request(method, API + path, **kwargs)
    try:
        data = resp.json() if resp.content else {}
    except ValueError:
        data = {"raw": resp.text[:300]}
    if resp.status_code >= 400:
        raise SystemExit(f"{method} {path} 失败：HTTP {resp.status_code} {data}")
    return data


def main() -> None:
    for name, desc in ITEMS:
        assert width(name) <= 14 and width(desc) <= 30, f"太长了：{name} {desc}（{width(name)}/{width(desc)}）"
    app_id, secret = credentials()
    token = httpx.post("https://bots.qq.com/app/getAppAccessToken", json={"appId": app_id, "clientSecret": secret},
                       timeout=15).json().get("access_token")
    if not token:
        raise SystemExit("拿不到 access_token，检查 AppID / AppSecret")
    headers = {"Authorization": f"QQBot {token}", "X-Union-Appid": app_id}
    with httpx.Client(headers=headers, timeout=15) as client:
        listing = call(client, "GET", "/v2/panels", params={"scope": "group", "limit": 50})
        panels = listing.get("records") or []
        mine = [p for p in panels if (p.get("panel") or {}).get("remark", p.get("remark")) == REMARK]
        print(f"现有群聊面板 {len(panels)} 个，其中本脚本建的 {len(mine)} 个")
        for p in panels:
            items = (p.get("panel") or p).get("items") or []
            print(" -", p.get("panel_id"), p.get("target_type"), [i.get("name") for i in items])
        if sys.argv[1:] != ["apply"]:
            return
        body_panel = {"items": [{"name": n, "desc": d, "type": "command", "only_admin": False} for n, d in ITEMS],
                      "remark": REMARK}
        if mine:
            result = call(client, "PUT", f"/v2/panels/{mine[0]['panel_id']}", json={"panel": body_panel})
            print("更新好了，版本", result.get("version"))
        else:
            result = call(client, "POST", "/v2/panels", json={"scope": "group", "target_type": "all", "panel": body_panel})
            print("创建好了，panel_id", result.get("panel_id"))


if __name__ == "__main__":
    main()
