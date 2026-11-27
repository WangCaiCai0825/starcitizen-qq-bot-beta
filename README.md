# 守岸人号舰载AI（测试版）

给《星际公民》（Star Citizen）QQ 群用的查询机器人。基于 [NoneBot2](https://nonebot.dev/)，主要通过 **QQ 官方机器人** 接入：群友在群里 @ 机器人发指令，机器人把查到的数据画成图片卡片回复。

本仓库发布面向 QQ 官方机器人沙箱的测试版。原作者为 **blackshoretuner**，本版在上游首个公开版本 `a0d6375` 的基础上开发。[上游源码](https://github.com/blackshoretuner/starcitizen-qq-bot)

> 这是一个玩家自制的粉丝项目，和 Cloud Imperium Games / Roberts Space Industries 没有任何关系。Star Citizen®、Roberts Space Industries® 是 Cloud Imperium 的商标。

## 能做什么

**查询（都回复图片卡片）**

| 指令 | 说明 |
|---|---|
| `/船 <船名>` | 直接发送战斗篇和系统篇两张卡，涵盖价格、购买租赁地点、武器、防护、飞行性能和组件。有背景资料时附在系统篇。概念船和 NPC 舰船返回各自的专属资料卡。 |
| `/物品 <名称>` | 组件、武器、护甲：详细属性、同尺寸对比、购买地点、蓝图材料和解锁任务 |
| `/<类别> [分组]` | 某一类的全部型号，例如 `/护盾`、`/舰炮 S3`、`/手持武器 狙击` |
| `/价格 <商品>`、`/路线 <商品>` | 商品实时买卖价和库存、利润最高的贸易路线（UEX 数据） |
| `/维克洛 [名称]` | 维克洛交换合约要带的材料 |
| `/玩家 <RSI 用户名>`、`/舰队 <SID>` | RSI 公民档案、舰队卡片 |
| `/排障 <错误码>` | 查看错误原因、处置步骤和资料来源，例如 `/排障 30000` |
| `/ccu [起点船 目标船]` | 官网现在能升级过去的船；带两艘船时算升级差价 |
| `/wb`、`/wbccu` | 官网此刻真在卖的战争债券（WB）升级和整船 |
| `/船厂 [名字]` | 舰船制造商和旗下全部舰船（含概念船） |
| `/更新`、`/补丁总结` | 最新补丁说明和官方新闻；补丁的中文翻译总结（本机 AI） |
| `/节日`、`/机库` | 游戏内节日倒计时、行政机库开放时间 |
| `/邀请奖励`、`/礼宾` | 邀请奖励、礼宾奖励档位 |
| `/状态`、`/版本`、`/众筹` | RSI 服务器状态、游戏数据版本、众筹总额 |

名称支持中英文、模糊搜索和常见简称（「黑弯刀」「战神地狱火」都能找到）；匹配到多个结果时列出候选，`@机器人 1` 选第几个。

**群聊**

- 用 `/集结 采矿 3 今晚21:00 缺打手` 发起活动，群友用 `/加入` 报名，满员后排候补，用 `/退出` 取消报名。
- 已约定开始时间的集结会在开始 5 小时后自动解散，解散时不发群消息。例如今晚 21:00 开始的集结会在次日 02:00 自动解散。未约定开始时间的集结由现任队长或群管理用 `/结束` 手动结束。
- 队长交接：用 `/集结名单` 查看当前队员编号，1 号是队长，2 号起为正式队员。队长发 `/集结队长退出并移交 2` 后，2 号接任，原队长离队，集结继续。群里有多个集结时可指定活动，例如 `/集结名单 #12` 和 `/集结队长退出并移交 #12 2`。候补按队列递补，移交后以新名单上的编号为准。
- 进群欢迎默认关闭，可在 `data/social.yaml` 的 `welcome.enabled` 中开启。退群时发送 o7，`@机器人 o7` 等梗词会返回表情卡片。
- 群内 @ 机器人后输入 `/` 可选快捷指令，`/帮助` 显示完整命令。游戏新闻和补丁通过 `/更新` 查询。

## 数据来源

[Star Citizen Wiki](https://starcitizen.tools/) 和 [api.star-citizen.wiki](https://api.star-citizen.wiki/)、[UEX](https://uexcorp.space/)、RSI 官网公开接口（舰船矩阵、升级商店、商店、Comm-Link、Spectrum 补丁说明）、[星际公民汉化组](https://github.com/StarCitizenToolBox/LocalizationData) 的中文翻译。

## 部署

需要 Python 3.10 以上。先从本仓库拉取代码，进入仓库目录。卡片用 Chromium 截图，Linux 服务器要装中文字体（例如 Ubuntu 的 `fonts-noto-cjk`）。

Windows PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m playwright install chromium
Copy-Item .env.example .env.dev
```

Linux：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m playwright install --with-deps chromium
cp .env.example .env.dev
```

使用该虚拟环境的 Python 执行 `python bot.py --check` 可离线检查插件加载。Windows 执行 `.\.venv\Scripts\python.exe bot.py --check`。完成下方 QQ 配置后，去掉 `--check` 启动机器人。第一次启动会在后台下载游戏数据、建本地数据库，期间查询可能较慢。

### QQ 官方机器人

1. 在 QQ 开放平台创建或选择测试机器人，将 AppID 和 AppSecret 填进本机 `.env.dev` 的 `QQ_BOTS`。在沙箱配置里添加测试群或成员。[QQ 开放平台](https://q.qq.com)
2. 在开放平台的「开发设置 → IP 白名单」里加上运行机器人的服务器 IP
3. 把机器人拉进群。官方接口不给真实群号，给的是加密过的群 ID：机器人在群里被 @ 一次后，日志里 `[Group:……]` 那串就是，照着填进 `data/social.yaml` 的 `official_groups`
4. 在「高级设置 → 菜单与指令 → 群聊场景」选择「添加指令」，触发方式选「发送指令」，保持全体群成员可见。按下面顺序添加十条后，点击面板右上角的「保存」。

   `/船`、`/版本`、`/节日`、`/wb`、`/kook`、`/机库`、`/集结`、`/更新`、`/玩家`、`/舰队`。

   `/船` 需要船名，`/玩家` 需要 RSI 用户名，例如 `/船 黑弯刀`。机器人代码可直接处理这些命令，开放平台另外保存每个机器人的面板配置。

机器人通过官方 WebSocket 接收群内 @ 和私聊。消息使用的外部链接需符合该机器人在开放平台的配置。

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
| `.env.dev` | 本机沙箱账号、数据源和查询开关，从 `.env.example` 复制 |
| `data/social.yaml` | 舰队群、官方机器人群 ID 对照、欢迎词、梗词表情、KOOK 信息 |
| `data/aliases.yaml` | 船名和物品的别名、简称 |
| `data/sc_festivals.yaml`、`data/sc_exec_hangar.yaml`、`data/sc_rewards.yaml` | 节日日期、行政机库周期、邀请和礼宾奖励 |
| `scdata/brand.py` | 卡片上的舰队名、机器人名和徽标 |

## 图片素材

公开版可直接生成带标题、文字和内置装饰的帮助卡；`data/troubleshooting_cards/` 提供可直接回复的排障图卡。若要在自己的部署中显示立绘和头像，可将自有或获授权的图片放到以下位置。

| 仓库内的本地文件 | 用途 |
|---|---|
| `scdata/assets/persona.jpg` | 帮助卡右侧的角色立绘 |
| `预览/模板素材/persona-avatar.png` | 机器人名称旁的头像 |
| `预览/模板素材/fleet-logo.png` | 舰队徽标的备用图 |
| `预览/模板素材/butterfly-header.png` | 卡头装饰 |
| `预览/模板素材/butterfly-signature.png` | 签名装饰 |

按需创建目录并重启机器人，再发送 `/帮助` 查看效果。这些本地素材已加入 Git 忽略规则。其他可选素材见[素材说明](scdata/assets/README.md)。

## 开发

```bash
pip install -e ".[dev]"
pytest
```

`scdata/` 是不依赖 NoneBot 的数据层（数据源、搜索、卡片渲染），`src/plugins/` 是机器人插件。
