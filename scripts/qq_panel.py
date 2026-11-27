"""给 QQ 官方机器人设置群聊的指令面板（群里 @ 机器人后输入「/」弹出的列表）。

本测试版通过 QQ 开放平台「高级设置 → 菜单与指令 → 群聊场景」配置菜单。
这是可选的沙箱 /v2/panels 工具，具体可用性取决于账号权限。用法（在项目根目录）：
    .venv\\Scripts\\python.exe scripts\\qq_panel.py          看现在的面板
    .venv\\Scripts\\python.exe scripts\\qq_panel.py apply    按下面的 ITEMS 创建或更新
AppID / AppSecret 从 .env.dev 的 QQ_BOTS 读取，不会打印出来。
"""

import json
import sys
import unicodedata
from pathlib import Path

import httpx

API = "https://sandbox.api.sgroup.qq.com"
REMARK = "守岸人号舰载AI 群聊指令（scripts/qq_panel.py 维护）"
# 顺序就是面板里的显示顺序；名字不用写「/」，QQ 会自己加上
ITEMS = [
    ("船", "按船名查询舰船资料"),
    ("版本", "查询游戏数据版本"),
    ("节日", "查看游戏节日倒计时"),
    ("wb", "查看在售WB船与升级"),
    ("kook", "查看KOOK语音加入方式"),
    ("机库", "查询行政机库时间"),
    ("集结", "查看或发起本群集结"),
    ("更新", "查看官方补丁和新闻"),
    ("玩家", "按RSI用户名查档案"),
    ("舰队", "查询舰队资料"),
]


def width(text: str) -> int:
    """QQ 按显示宽度算长度：中文等宽字符算 2。"""
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def credentials() -> tuple[str, str]:
    for line in Path(".env.dev").read_text(encoding="utf-8-sig").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "QQ_BOTS":
            value = value.strip()
            if value[:1] in "'\"" and value[-1:] == value[:1]:
                value = value[1:-1]
            bot = json.loads(value)[0]
            app_id, secret = str(bot["id"]).strip(), str(bot["secret"]).strip()
            if not app_id.isdecimal() or not secret or secret == "YOUR_APP_SECRET":
                raise SystemExit("请在 .env.dev 填入测试机器人的 AppID 和 AppSecret")
            return app_id, secret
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
