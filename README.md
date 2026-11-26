# 星际公民 QQ 群机器人（守岸人号舰载AI）

给《星际公民》（Star Citizen）QQ 群用的查询机器人。基于 [NoneBot2](https://nonebot.dev/)，主要通过 **QQ 官方机器人** 接入：群友在群里 @ 机器人发指令，机器人把查到的数据画成图片卡片回复。

可选再接一个 [NapCat](https://napneko.github.io/) 登录的 QQ 小号，用来做官方机器人在平台上做不到的事（主动推送、集结开始提醒）。

> 这是一个玩家自制的粉丝项目，和 Cloud Imperium Games / Roberts Space Industries 没有任何关系。Star Citizen®、Roberts Space Industries® 是 Cloud Imperium 的商标。

## 能做什么

**查询（都回复图片卡片）**

| 指令 | 说明 |
|---|---|
| `/船 <船名> [详细] [背景]` | 舰船卡片：性能（同尺寸排名）、武器、官网价格、游戏内购买和租赁地点；「详细」再出战斗篇和系统篇两张图 |
| `/物品 <名称>` | 组件、武器、护甲：详细属性、同尺寸对比、购买地点、蓝图材料和解锁任务 |
| `/<类别> [分组]` | 某一类的全部型号，例如 `/护盾`、`/舰炮 S3`、`/手持武器 狙击` |
| `/价格 <商品>`、`/路线 <商品>` | 商品实时买卖价和库存、利润最高的贸易路线（UEX 数据） |
| `/维克洛 [名称]` | 维克洛交换合约要带的材料 |
| `/玩家 <RSI 用户名>`、`/舰队 <SID>` | RSI 公民档案、舰队卡片 |
| `/ccu [起点船 目标船]` | 官网现在能升级过去的船；带两艘船时算升级差价 |
| `/wb`、`/wbccu` | 官网此刻真在卖的战争债券（WB）升级和整船 |
| `/船厂 [名字]` | 舰船制造商和旗下全部舰船（含概念船） |
| `/更新`、`/补丁总结` | 最新补丁说明和官方新闻；补丁的中文翻译总结（本机 AI） |
| `/节日`、`/机库` | 游戏内节日倒计时、行政机库开放时间 |
| `/邀请奖励`、`/礼宾` | 邀请奖励、礼宾奖励档位 |
| `/状态`、`/版本`、`/众筹` | RSI 服务器状态、游戏数据版本、众筹总额 |

名称支持中英文、模糊搜索和常见简称（「黑弯刀」「战神地狱火」都能找到）；匹配到多个结果时列出候选，`@机器人 1` 选第几个。

**群聊**

- 集结：`/集结 采矿 3 今晚21:00 缺打手` 发起，`/加入`、`/退出`、`/结束`；可以约开始时间、满员后排候补，开始前 10 分钟提醒
- 新人进群欢迎、退群 o7；`@机器人 o7` 这类梗词回表情卡片
- 官方机器人的指令面板（群里 @ 机器人后输入 `/` 弹出）：`scripts/qq_panel.py` 维护
- 自动推送（要 NapCat 小号）：B 站新视频、新补丁说明（附中文总结和原文链接）、新 Comm-Link

## 数据来源

[Star Citizen Wiki](https://starcitizen.tools/) 和 [api.star-citizen.wiki](https://api.star-citizen.wiki/)、[UEX](https://uexcorp.space/)、RSI 官网公开接口（舰船矩阵、升级商店、商店、Comm-Link、Spectrum 补丁说明）、[星际公民汉化组](https://github.com/StarCitizenToolBox/LocalizationData) 的中文翻译。

## 部署

需要 Python 3.10 以上。卡片用 Chromium 截图，Linux 服务器要装中文字体（例如 Ubuntu 的 `fonts-noto-cjk`）。

```bash
git clone <本仓库地址> && cd <仓库目录>
python -m venv .venv && source .venv/bin/activate      # Windows：.venv\Scripts\activate
pip install -e .
python -m playwright install --with-deps chromium     # Windows 不需要 --with-deps
cp .env.example .env.dev                               # 按里面的说明填写
python bot.py
```

第一次启动会在后台下载游戏数据、建本地数据库，要几分钟；期间查询可能较慢。

### QQ 官方机器人

1. 在 [QQ 开放平台](https://q.qq.com) 创建机器人，拿到 AppID 和 AppSecret，填进 `.env.dev` 的 `QQ_BOTS`（不要提交到 git）
2. 在开放平台的「开发设置 → IP 白名单」里加上运行机器人的服务器 IP
3. 把机器人拉进群。官方接口不给真实群号，给的是加密过的群 ID：机器人在群里被 @ 一次后，日志里 `[Group:……]` 那串就是，照着填进 `data/social.yaml` 的 `official_groups`
4. 可选：`python scripts/qq_panel.py apply` 设置指令面板

官方机器人的限制：只能收到 @ 它的消息；同一条消息最多回复 5 次；没有开通主动消息时不能主动发群消息（推送要靠 NapCat 小号）；消息里不能放未登记的链接。

### NapCat 小号（可选）

装好 NapCat 并登录小号后，在 NapCat 里加一个反向 WebSocket：`ws://127.0.0.1:18080/onebot/v11/ws`，token 填 `.env.dev` 里的 `ONEBOT_ACCESS_TOKEN`。`SC_OFFICIAL_PRIMARY=true` 时小号在群里基本不说话，只负责推送、欢迎兜底和主人私聊管理，降低被风控的概率。

### Linux 后台运行

用 systemd 托管，掉线自动重启，例如 `/etc/systemd/system/sc-bot.service`：

```ini
[Unit]
Description=Star Citizen QQ bot
After=network-online.target

[Service]
WorkingDirectory=/opt/sc-bot
ExecStart=/opt/sc-bot/.venv/bin/python bot.py
Restart=always
RestartSec=10
Environment=TZ=Asia/Shanghai

[Install]
WantedBy=multi-user.target
```

## 配置文件

| 文件 | 内容 |
|---|---|
| `.env.dev` / `.env.prod` | 机器人账号、开关、推送目标（从 `.env.example` 复制） |
| `data/social.yaml` | 舰队群、官方机器人群 ID 对照、欢迎词、梗词表情、KOOK 信息 |
| `data/aliases.yaml` | 船名和物品的别名、简称 |
| `data/sc_festivals.yaml`、`data/sc_exec_hangar.yaml`、`data/sc_rewards.yaml` | 节日日期、行政机库周期、邀请和礼宾奖励 |
| `scdata/brand.py` | 卡片上的舰队名、机器人名和徽标 |

## 图片素材

仓库里不带角色立绘和表情包图片（版权原因）。不放图也能正常运行，卡片上只是没有角色图。想要的话自己准备图片放进 `scdata/assets/`，文件名见那里的 `README.md`。

## 开发

```bash
pip install -e ".[dev]"
pytest
```

`scdata/` 是不依赖 NoneBot 的数据层（数据源、搜索、卡片渲染），`src/plugins/` 是机器人插件。
