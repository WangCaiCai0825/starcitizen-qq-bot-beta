# 守岸人号舰载 AI（测试版）

这是给《星际公民》玩家使用的 QQ 官方群机器人。群友可以 @ 机器人查询游戏资料、组队，管理员可以订阅 RSI 官方动态。代码由上游 `blackshoretuner/starcitizen-qq-bot` 的公开版本（`a0d6375`）发展而来。项目由玩家维护，与 CIG、RSI 无官方关联。[上游仓库](https://github.com/blackshoretuner/starcitizen-qq-bot)

## 常用功能

| 群内指令 | 机器人会返回什么 |
|---|---|
| `/帮助` | 当前版本的完整指令图 |
| `/船 北极星` | 舰船战斗篇、系统篇两张卡，以及可查到的获取方式 |
| `/船 银河` | 舰船卡内列出已收录的可换模块、用途和实装状态 |
| `/物品 <名称>`、`/蓝图 <名称>` | 装备、购买地点、制造材料及可用的解锁信息 |
| `/查地点 弧光L1` | 地点介绍、设施、资料来源。支持查询斯坦顿、派罗和尼克斯空间站 |
| `/查任务 蓝图 Omnisky III`、`/查声望 InterSec` | 搜索蓝图奖励来源、任务声望门槛和报酬 |
| `/制造 FR-66 3件`、`/品质预览 FR-66 500 500 1000` | 计算材料采购量，并按各槽位的材料品质预览成品属性 |
| `/查矿 量子矿 斯坦顿 Q900`、`/查地点 戴玛尔 矿产` | 筛选已知品质范围能达到目标的采点，或查看一个地点可采哪些矿物 |
| `/更新 资料` | 对照本机和 SCMDB 网页的 LIVE、PTU 资料版本 |
| `/价格 <商品>`、`/路线 <商品>` | UEX 报价、库存和贸易路线 |
| `/玩家 <RSI用户名>`、`/舰队 <SID>` | 从 RSI 官网获取的公民档案和舰队资料 |
| `/排障 30000` | 对应错误码的适用情况、排查步骤和来源 |
| `/wb`、`/wbccu`、`/ccu` | RSI 商店整船 Warbond、折扣升级包及舰船升级查询 |
| `/更新`、`/官网新闻`、`/补丁总结 PTU` | Spectrum 补丁列表、Comm-Link 新闻和指定渠道的补丁要点 |
| `/状态`、`/版本`、`/众筹`、`/节日`、`/机库` | 服务状态、数据版本、众筹金额、活动和机库时间 |
| `/集结 采矿 3 今晚21:00`、`/加入`、`/退出` | 发起、报名和退出集结。有开始时间的集结到点五小时后静默解散 |
| `/集结名单`、`/集结队长退出并移交 2` | 查看成员编号，把队长移交给指定正式队员并退出 |
| `/kook` | 在本地配置的群语音服务器信息 |

名称支持中文、英文和已收录的别名。出现多个搜索结果时，可以按卡片提示回复序号。数据来自 RSI、UEX、Star Citizen Wiki 和星际公民汉化组等来源。

## 在 Windows 上启动

推荐 Python 3.12（64 位）。在仓库目录执行以下 PowerShell 命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -B bot.py --check
Copy-Item .env.example .env.dev
Copy-Item data/social.yaml data/social.local.yaml
```

`--check` 会在本机加载 QQ 适配器和全部四个业务插件，无需机器人账号。后两条复制命令仅在新部署时执行。将 QQ 开放平台的 AppID 和 AppSecret 填入自己电脑上 `.env.dev` 的 `QQ_BOTS`。打开群聊事件和回复权限，将机器人加入服务范围内的群，再执行 `.\.venv\Scripts\python.exe -B bot.py`。首次启动会在后台下载公开游戏资料并建立索引。[QQ 开放平台](https://q.qq.com/)

程序使用 QQ 官方 WebSocket 接收事件，并通过官方 API 回复。连接中断或心跳超时会重新连接。Windows 可在任务计划程序中创建「启动时」任务，使用安装虚拟环境的 Windows 账号，程序填 `powershell.exe`，参数填 `-NoProfile -File "仓库的绝对路径\scripts\start_beta.ps1"`。运行日志保存在 `data/logs/`。

Linux 可使用 `python3 -m venv .venv`、`.venv/bin/python -m pip install -e .`、`.venv/bin/python -m playwright install --with-deps chromium`。按上面的说明复制本地配置后，用 `.venv/bin/python bot.py` 启动；系统需要安装可用的中文字体。下文所列离线翻译工具的目录布局针对 Windows。

## 群聊设置

在 `data/social.local.yaml` 的 `official_groups` 中将 Beta 收到事件时的群 openid 映射到该群实际群号。按需填写 `fleet_groups`、KOOK 服务信息、进退群设置。该文件是仓库内示例配置的完整本机副本。修改后重启生效。群标识、用户标识、权限名单和聊天数据由各部署者自行维护。

在 QQ 开放平台的「高级设置 → 菜单与指令 → 群聊场景」里可以依次登记 `/船`、`/版本`、`/节日`、`/wb`、`/kook`、`/机库`、`/集结`、`/更新`、`/玩家`、`/舰队`。保存后，群友 @ 机器人即可使用。完整命令请发送 `/帮助`。

## 开启群内自动播报

1. 在 `.env.dev` 的 `SC_NEWS_PUSH_GROUPS` 填写目标群号的 JSON 整数数组，并为每个群填写上述 openid 对照。群内主动发送权限由 QQ 开放平台控制。
2. 按需设置 `SC_NEWS_PUSH_MINUTES`，默认每 10 分钟检查一次，最短间隔为 5 分钟。启动后首次读取作为基线。之后发现的 LIVE、PTU 等补丁和官方新闻会生成带来源的图片，并在图下附上文字摘要。
3. 整船 WB 和 WB CCU 的上架、下架、售罄及恢复销售按商品分别比对。商店变化经连续两次完整采集确认后加入待发队列。程序每分钟处理队列，重启后会继续投递。以上播报独立于主机器人的在线状态。
4. Spectrum 测试频道每日公告通过 SC Feed 读取。机器人比较公告正文，推送新增或改写的内容，并附官方频道出处。
5. 每月自动查找 RSI 订阅月报。若月初尚未发布，现有的官网新闻监控会在发现月报后生成卡片，按 Centurion 和 Imperator 分列赠品、月度体验载具及官网注明的领取期限。月中出现有官方依据的新载具七天体验时会单独推送。卡片生成和投递均由本机服务完成。

任务、制造和矿产的结构化资料来自 Star Citizen Wiki，SCMDB 提供版本对照和交互查询入口。机器人按资料渠道保存最近一次通过校验的版本。启动时补查，每天 05:17（部署在北京时间的主机上）例行检查，发现新补丁后追加检查。新版完整并校验通过才替换旧资料；查询卡会标注可用的数据版本。

运行入口默认在未设置 `NO_PROXY` 时启用直连。若电脑已有系统代理且希望维持实机的直连设置，可在启动前设置 `$env:NO_PROXY = '*'`。需要显式代理的数据源可在 `.env.dev` 填写 `SC_HTTP_PROXY`。

### 本机翻译

游戏与官网动态可以直接读取英文原文。要在 Windows 生成离线中文翻译，将工具放到 `SC_NEWS_TRANSLATION_DIR` 指定的目录，默认使用仓库中的 `tools/news-translation/`。

- 主译器使用 llama.cpp。取适合本机的 Windows 压缩包，将包含 `llama-completion.exe` 和配套 DLL 的目录内容解压到 `llama/`。实机使用的版本为 build 12844。[llama.cpp 发行包](https://github.com/ggml-org/llama.cpp/releases/tag/b12844)
- 下载腾讯 HY-MT1.5-1.8B 的 Q4_K_M 量化文件，将它保存为翻译目录中的 `HY-MT1.5-1.8B-Q4_K_M.gguf`。[腾讯模型文件及许可](https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF/tree/main)
- 可选备用译器使用 Argos 的 English → Chinese 模型。下载该语言对的 1.9 软件包，按 ZIP 解压，将 `model/` 和 `sentencepiece.model` 所在目录命名为 `translate-en_zh-1_9/`，放在翻译目录中。在同一翻译目录执行 `py -3.12 -m venv venv` 和 `.\venv\Scripts\python.exe -m pip install ctranslate2 sentencepiece`。[Argos 官方模型索引](https://github.com/argosopentech/argospm-index)
- `/补丁总结` 还可接入自己的 Ollama。先在 Ollama 拉取准备使用的模型，再设置 `SC_PATCH_SUMMARY=true`、`SC_PATCH_SUMMARY_MODEL` 和 `SC_OLLAMA_URL`。本机模型暂不可用时，群播可保留官方原文要点。

### 可选的主备监控

本功能适合同时管理正式版「守岸人号舰载AI」和 Beta 的群管理员。请使用有权在 QQ 开放平台查看正式版的账号。先运行 `.\.venv\Scripts\python.exe scripts\primary_dashboard.py --login`，在打开的专用窗口登录，回到「我的机器人」，等待验证完成。该会话使用独立目录 `data/private/primary-dashboard/`。若需复用自己的部署目录，可为桌面登录和后台服务设置同一个系统环境变量 `SC_DASHBOARD_PROFILE_DIR` 指向该目录。

在本机创建 `data/failover-config.json`，填入自己的信息。只有配置有效且开启时，Beta 才会启动主备监控。

```json
{
  "enabled": true,
  "beta_app_id": "你的Beta机器人AppID",
  "group_openid": "你的目标群openid",
  "primary_name": "守岸人号舰载AI"
}
```

重启 Beta 后，后台约每 22 秒观察一次正式版状态。确认离线后在指定群接管进退群通知，确认上线后回到待机。普通查询和资讯播报继续工作。授权过期时可再次执行上述登录命令。Windows 也可用登录桌面的账号周期执行 `scripts/primary_dashboard_prompt.py`，它检测到会话需要更新时会打开登录窗口。只有在私有目录中自行写入 `quick-login-account.json`（格式 `{"qq":"有授权的QQ号"}`）时，才会选择官方快捷登录页面中完全匹配的账号。

## 卡片和游戏资料

`scdata/templates/` 保存卡片模板。`data/troubleshooting_catalog.json` 保存排障正文。需要用自己的样式重建排障卡时，运行 `.\.venv\Scripts\python.exe scripts\render_troubleshooting.py`。其他常用图片由 Chromium 本地生成。要显示自有或获授权的立绘、头像、徽标和蝴蝶装饰，可放入 `scdata/assets/`，对应文件名为 `persona.jpg`、`persona-avatar.png`、`fleet-logo.png`、`butterfly-header.png`、`butterfly-signature.png`。

公开代码使用示例配置。浏览器会话、私有账号、模型权重、游戏数据库、群聊记录、日志和发送队列均在本机管理。

## 开发与验证

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
```

`scdata/` 负责资料读取、搜索和制图，`src/plugins/` 处理群查询、集结与消息事件，`src/qq_gateway.py` 负责官方连接恢复。
