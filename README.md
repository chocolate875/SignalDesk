# SignalDesk

**当前正式版 [v1.7.7](https://github.com/chocolate875/SignalDesk/releases/tag/v1.7.7)** · 2026-12-26 · [查看自 v1.7.5 以来的全部改动](https://github.com/chocolate875/SignalDesk/compare/v1.7.5...v1.7.7)

**开发版 v1.8.0** 已加入多渠道提醒，修正沪深逐笔成交额的单位，并分别显示末笔成交时间和盘口接收时间。[查看盘中核验记录](docs/verification.md#v180-资金与盘口)

### v1.7.7 正式版更新

- **资金与盘口（预览）**　在「看盘与指标 → 综合研判」对照当日大单净流向、近 1、5 或 15 分钟成交方向与实际涨跌。展开可查看全单资金走势和一档或五档挂单。卡片默认紧跟买卖点位评级，支持移动和隐藏。
- **自选池资金概览**　在「市场大势 → 全景与六分项」按市场、币种和行业查看大单净额、净流入家数和数据覆盖情况。展开可查看未覆盖原因。
- **看板与脚本响应**　切换脚本时在后台查找已有结果，多个窗口共享同轮快照。盘口明细收起时不请求全单曲线，休市降低刷新频率。
- **回测结果展示**　合并 v1.7.6 的展示改进。内置与脚本回测的持仓图逐只展示全部历史持仓，点击图例可隐藏或恢复曲线。脚本成交及分批建仓明细提供明确的展开提示。

资金数据按行情权限显示，大单无法识别机构身份。该模块不参与长期评级或历史回测。

[资金与盘口口径](docs/signals.md#资金与盘口) · [回测与缓存口径](docs/signals.md#回测一致性与缓存) · [v1.7.7 验收记录](docs/verification.md#v177-看板响应与盘口性能)

### 开发进度

| 版本 | 范围 | 进度 |
| --- | --- | --- |
| [v1.7.8 多渠道提醒](TODO.md#v178-多渠道提醒) | 为现有点位和技术提醒增加 Server酱、Bark，按类型选渠道，按渠道设置内容和合并方式 | 开发版已实现，真机待验 |
| [阶段 8 · v1.8.0 资金与盘口](TODO.md#阶段-8-资金与盘口) | 校准沪深逐笔估算金额，标注盘口量单位、资金时间和末笔时间 | 开发版已实现，港沪深已盘中抽查，美股常规盘待验 |
| [阶段 9 · v1.9.0 至 v1.9.4 策略跟踪](TODO.md#阶段-9-策略跟踪) | 从脚本回测加入跟踪，查看操作计划，手动记录成交并对照理论收益 | 规划中，券商接口保持只读 |

以上版本按[版本号规范](TODO.md#版本号规范)排列。正式发布以 `main` 上的 Git 标签为准。

> [!IMPORTANT]
> SignalDesk 是一个完全使用 AI Agent 开发的个人项目。**本项目仅供学习与研究，不提供任何投资意见。** 界面中的评级、参考价位和风险预算均为模型输出。

本地优先（Local-First）的美股、港股与沪深 A 股长期持仓与自选股桌面复核与量化回测工作台。默认采用克制清晰的「企业简洁风」16:9 三栏布局（支持深浅色与红绿涨跌切换），集成宏观流动性与美国国债曲线、个股估值 / ETF 专属特征、前复权日线与实时试算、严格因果学术因子（`fusion-2.0.0`）、动态风险预算、开放式本地 Python 策略沙箱回测与**本机脱敏 Agent 接口（`agent-api-1.0.0`）**。

默认启动完全合成的演示行情与示例持仓，开箱即用。系统**严格只读**，不含任何自动下单、撤单、做空或期权交易执行接口。评分、点位与风险预算用于描述价格结构与历史波动特征。

---

## 界面预览

![看盘与指标：QQQ 三栏研判](docs/screenshots/dashboard.png)
*看盘与指标：自选列表、K 线与筹码/波浪通道、右栏买卖评级与点位预测（实盘行情；截图不含持仓数量、成本价或资产金额）。*

![策略与回测：内置策略组合回测](docs/screenshots/backtest.png)
*策略与回测：10 套内置策略、多起点矩阵与多方案 PK，以及累计收益与最大回撤对照。*

![脚本回测：Python 自定义分批建仓脚本](docs/screenshots/script-lab.png)
*脚本回测：本地 `.py` 策略三层隔离沙箱运行、因果抽查与逐日分批成交反馈。*

---

## 核心特性

- **多市场看盘与多端适配**：美股 / 港股 / 沪深 A 股只读看盘（支持浅色 / 深色 / 跟随系统与红绿涨跌切换），顶栏一键切换 **`[ 看盘与指标 | 策略与回测 ]`**，移动端自动切换底部导航与抽屉弹层；前复权 K 线内置 126 日筹码分布、中级波浪通道、共振突破/防守位与「收盘确认 ↔ 最新行情试算」双口径切换，右栏 7 大研判模块支持自定义显隐与拖拽排序。
- **因果指标与多维研判（`fusion-2.0.0`）**：融合趋势/动量/平滑量价、残差动量、FIP、Yang-Zhang 波动率、`MAX5`、Amihud 等严格因果学术因子；支持正股 vs ETF/杠杆基金智能分流、亏损公司（`PE <= 0`）分层估值风控与动态风险预算（完整公式见 [docs/signals.md](docs/signals.md)）。
- **宏观水位、板块热力与黑天鹅防御（`macro-1.2.0`）**：免 Key 接入 16 条 FRED 序列（含 `VIX/VIX3M` 与 `DTB3`）、11 大 GICS 板块热力轮动、跨资产冲击定性与组合同源风险诊断，叠加盘外动态（`ext-1.0.0`）与单日巨震冷静期护栏。
- **独立「策略与回测」工作台与自由 Python 引擎（`bt-2.0.1`）**：分为「策略回测」与「脚本回测」双独立子工作台，默认统一采用 **\$5,000 初始资金、长桥香港官方费率（`longbridge` / `longbridge_promo`）与整股/整手取整（`lot`，默认不买碎股）**；内置 10 套策略、7 项增强层、多起点矩阵、多方案 PK 与 **16 因子分板块集中度体检**；支持直接编写本地 `.py` 策略（`strategies/`），提供「根据脚本」逐字段配置、自定义费率、逐日成交反馈分批建仓/退出（`orders` + `ctx.tranches`）、三层隔离沙箱、多点截断与量价扰动抽查、实验账本与编辑器内置离线[开发手册](docs/python-strategy-guide.md)。
- **长桥额度治理与免代理多源历史底座（`hist-1.0.0`）**：T0–T3 四级历史预算与跨月冷标的冻结，内置东方财富主 + 腾讯热备免代理前复权源分流宏观 ETF、港/A 股与全部回测临时标的（`backtest-live-fwd-v3` 彻底零长桥消耗），严守单标不跨源混拼与收盘因果门禁。
- **本机 Agent 脱敏接口与可选扩展**：提供独立 `GET /api/agent/bootstrap` 脱敏作用域（在「设置 → Agent 接口」一键启停），允许本机外部 Agent 读取实盘行情/指标/宏观与操控全部回测工作台，同时彻底屏蔽资金量/持仓隐私并拦截设置/自选/下单写操作（详见 [docs/agent-workbench-api.md](docs/agent-workbench-api.md)）；另可选开启局域网只读配对与 多渠道消息推送。

> [!NOTE]
> **设备验收**　局域网真实设备配对、QQ、Server酱和 Bark 的真实消息投递仍待核验。自动化测试使用本地模拟回执。

---

## 仓库目录结构

```text
SignalDesk/
├── signaldesk/              # Python 后端核心包（FastAPI + 因果量化引擎 + 本机 Agent 脱敏接口）
│   ├── desktop.py           # 桌面托盘与无界面服务入口（CLI: signaldesk）
│   ├── launcher.py          # Windows 单实例启停与健康探测守护器
│   ├── app.py               # FastAPI 路由、WebSocket 即时推送、本机 Agent 脱敏作用域与策略工作台接口
│   ├── lan.py               # 局域网私有网卡热启停监听、一次性短码配对与 30 天设备记忆
│   ├── computation.py       # 计算并发上限、相同请求合并与取消信号
│   ├── service.py           # 核心监控服务 Monitor、缓存协同与实时试算引擎
│   ├── models.py            # StrictModel 数据契约与配置模型
│   ├── security.py          # DPAPI/Fernet 加密凭据库与 safe_snapshot 脱敏白名单
│   ├── storage.py           # SQLite WAL 持久化存储
│   ├── providers.py         # LongPort 只读行情/持仓/自选接口与双网关测速回退
│   ├── history_sources.py   # hist-1.0.0 长桥四级额度治理与东方财富/腾讯免代理前复权历史源（回测强制零长桥）
│   ├── execution.py         # bt-2.0.1 逐日成交反馈账本（PortfolioLedger）、长桥官方费率、自定义费率、整手/精确碎股与 Amihud 滑点
│   ├── backtest.py          # bt-2.0.1 零未来函数策略回测（10 套内置策略含横截面轮动）、多起点矩阵、7 项增强层与多组合 PK
│   ├── script_runner.py     # bt-2.0.1 本地 .py 策略脚本管理、「根据脚本」配置解析、AST 白名单、因果体检与多起点调度
│   ├── _script_worker.py    # bt-2.0.1 隔离短生命周期子进程沙箱（sys.addaudithook + 逐日反馈 BarContext）
│   ├── indicators.py        # fusion-2.0.0 技术指标与三维平滑结构评分
│   ├── factors.py           # 严格因果学术因子引擎（残差动量 / FIP / Yang-Zhang / MAX5 等）
│   ├── factor_eval.py       # 16 因子纯 NumPy 矩阵化因果体检与分板块 RankIC / HHI 集中度归因（CLI: signaldesk-eval）
│   ├── forecast.py          # 去重锚点买卖区间、正交四维 5 级评级与 risk_budget
│   ├── wave_trend.py        # 因果 ZigZag 拐点、平行趋势通道与波浪校验
│   ├── instruments.py       # 个股 vs ETF/杠杆基金分类与基金特征计算
│   ├── extended_hours.py    # ext-1.0.0 夜盘/盘前/盘后独立行情与日夜拉锯预警
│   ├── macro.py             # macro-1.2.0 FRED 宏观六分项、11 板块轮动与跨资产黑天鹅冲击引擎
│   ├── research.py          # 美国财政部国债收益率曲线与名义/实际股债利差
│   ├── events.py            # 事件状态机与冷却去重
│   ├── notifications.py     # 桌面、QQ、Server酱与 Bark 通知
│   └── replay.py            # 历史 CSV/JSON 离线回放工具（CLI: signaldesk-replay）
├── frontend/                # React 19 + TypeScript + Vite 6 + ECharts 6 前端工程
│   ├── public/              # 多尺寸品牌图标（favicon.svg / .ico / apple-touch-icon.png）
│   ├── src/                 # 前端组件、BufferedNumberInput、双独立回测页与企业简洁风样式
│   └── package.json         # 前端依赖声明（由 package-lock.json 锁定）
├── tests/                   # 200+ 项全栈自动化单测（含本机 Agent 脱敏隔离、长桥官方费率对账、分批建仓账本、Docs-as-Tests 文档即测试等）
├── scripts/
│   └── setup.ps1            # 一键初始化 uv 锁定环境并构建前端静态资源
├── docs/
│   ├── screenshots/           # README 界面预览截图（看盘 / 策略回测 / 脚本回测）
│   ├── python-strategy-guide.md # bt-2.0.1 Python 策略开发手册（含 6 套可运行示例，编辑器内可离线查阅）
│   ├── agent-workbench-api.md # agent-api-1.0.0 本机 Agent 脱敏接口与策略工作台操控指南
│   ├── signals.md           # 算子、fusion-2.0.0 公式、学术因子、宏观与回测口径字典
│   ├── research.md          # 量化文献调研与本机 75 股 / 9,307 截面因果回放实证报告
│   └── verification.md      # 历次自动化测试与多视口实盘验收记录
├── AGENTS.md                # 协作者与 AI 智能体架构交接规范及工程红线
├── TODO.md                  # 版本号规范、里程碑归档与路线图
├── .python-version          # Python 解释器版本锁定（3.12）
├── pyproject.toml           # Python 项目元数据、依赖与命令入口定义
├── uv.lock                  # uv 精确跨平台依赖锁文件
├── Start-SignalDesk.cmd     # Windows 一键启动脚本
├── Stop-SignalDesk.cmd      # Windows 一键停止脚本
└── Clean-SignalDesk.cmd     # Windows 本地数据清理脚本
```

---

## 环境管理与冷启动完整流程（全新环境 / 重置后首次启动）

本项目采用 **[uv](https://docs.astral.sh/uv/)** 管理 Python `3.12+` 虚拟环境与精确依赖锁（`uv.lock`），前端由 Node.js `20.19+ / 22+`（`npm ci`）构建静态产物至 `frontend/dist/`（不入 Git，由 FastAPI 直接托管，零外部 CDN），日常运行仅需本机 Python 进程。

### 1. 前置依赖（全新机器一次性安装）

- **Git**
- **uv**（管理 Python `3.12+` 与 `.venv`，安装参考 [uv 官方文档](https://docs.astral.sh/uv/getting-started/installation/)）
- **Node.js `20.19+` / `22+`**（含 `npm`，仅在构建或更新前端静态资源时需要）

### 2. 首次克隆冷启动步骤

#### 方式 A：Windows 一键冷启动（推荐）
克隆或进入 `SignalDesk` 根目录后，直接双击 [Start-SignalDesk.cmd](Start-SignalDesk.cmd)（或终端执行 `.\Start-SignalDesk.cmd`）：
1. 若检测到 `.venv` 或 `frontend/dist/index.html` 缺失，自动调用 [scripts/setup.ps1](scripts/setup.ps1) 执行 `uv sync --frozen` 与 `npm --prefix frontend ci && npm --prefix frontend run build`；
2. 自动在后台启动本机服务（默认 `http://127.0.0.1:8765`）并轮询 `/api/health` 直到就绪，随后自动在默认浏览器打开看板；
3. 需要退出托盘并彻底停止后台进程时，双击 [Stop-SignalDesk.cmd](Stop-SignalDesk.cmd)。

#### 方式 B：手动 / 跨平台冷启动（Windows PowerShell / macOS / Linux）
```powershell
# 1. 同步锁定的 Python 3.12+ 虚拟环境（含 pytest / ruff）
uv sync --frozen

# 2. 构建前端静态资源（首次冷启动必须执行，生成 frontend/dist/）
npm --prefix frontend ci
npm --prefix frontend run build

# 3. 启动无界面本机服务（浏览器打开 http://127.0.0.1:8765）
uv run signaldesk --headless --port 8765
```
> 若仅需先完成初始化不立即启动，Windows 也可执行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1`。

### 3. 首次运行自动初始化内容（零手工建库）

首次启动时程序会自动完成以下初始化，无需手动建库或创建文件夹：
- **默认演示模式（Demo）开箱即用**：离线合成持仓、行情与 1,000 根前复权基准日线，不要求任何券商账号或 API Key；
- **运行期数据目录自动创建**：默认 Windows 为 `%LOCALAPPDATA%\SignalDesk`、Linux/macOS 为 `$XDG_DATA_HOME/signaldesk`（未设时 `~/.local/share/signaldesk`，可通过 `SIGNALDESK_DATA_DIR` 覆盖），自动初始化 SQLite WAL 数据库 `signaldesk.sqlite3` 与加密凭据目录 `credentials/`；
- **本地 Python 策略目录自动创建**：默认位于**项目根目录 `SignalDesk/strategies/`**（已在 `.gitignore` 中忽略，绝不入 Git，方便 IDE 与外部 Agent 直接读写）；可在看板 **「设置 → 运行方式 → Python 策略脚本目录」** 自定义任意本地路径（支持绝对路径或相对项目根目录的路径），或通过环境变量 `SIGNALDESK_STRATEGIES_DIR` 覆盖（使用 `SIGNALDESK_DATA_DIR` 或测试隔离运行时自动隔离在 `<data_dir>/strategies/`）。

### 4. 从演示模式切到实盘的冷启动流程

1. 打开看板 **「设置 → 长桥数据」**，使用默认的 **OAuth 2.0** 点击「登录长桥」完成只读授权（或录入只读 API Key）；
2. 在 **「设置 → 运行方式」** 将行情模式切换为 **「实盘 · LongPort 只读数据」** 并保存；
3. 后台会自动完成实盘冷启动初始化：测速择优 `.cn/.com` 网关 → 同步持仓与自选分组 → 按四级历史额度治理（T0 持仓/收藏与 T1 常看自动拉取，T2 普通自选懒加载）及免代理公开源（东方财富主 + 腾讯热备）补齐 22 只宏观基准 ETF、A/港股与核心美股前复权日线。首次实盘冷启动约需 15–40 秒，后续重启将秒级复用本地 SQLite 缓存。

### 5. 重置后重新冷启动与常见排查

- **重置缓存 / 全部数据**：运行 [Clean-SignalDesk.cmd](Clean-SignalDesk.cmd)（`cache` 只清 K 线保留设置与凭据；`all` 清库与凭据回到演示模式），**两种模式均不会删除用户自写的 `strategies/` 策略脚本**。
- **前端未构建提示**：若直接运行 `uv run signaldesk` 看到页面空白或缺少静态资源，执行 `npm --prefix frontend ci && npm --prefix frontend run build` 即可。
- **本机代理拦截 `127.0.0.1`**：终端或脚本访问本机接口时，Python 请传 `httpx.Client(trust_env=False)`，`curl` 请加 `--noproxy 127.0.0.1`。
- **端口占用**：默认使用 `8765`，如需换端口可运行 `uv run signaldesk --headless --port 8766`。

---

## 外部通道接入说明（全部可选）

### 1. 长桥（LongPort / Longbridge）只读行情与自选
- 在看板「设置 → 长桥数据」选择默认的 **OAuth 2.0**，点击「登录长桥」并在浏览器完成只读授权（`account.read` 与 `watchlist`）。SignalDesk 自动注册客户端，将令牌加密保存在本机并按需续期。也可在同一设置页手动录入 API Key。
- 连接时自动测速优选 `.cn` / `.com` 网关，支持断线自动回退、盘前/盘后/夜盘实时报价及前复权日线自动对齐。
- 启动时批量获取报价，随后优先接收实时推送。缺价、推送停更或队列溢出时，按受影响标的合批补查。账户在活跃交易时段每 5 分钟同步，各市场均休市时每 30 分钟同步。长桥自选每 15 分钟同步，也可在设置中立即同步。左栏显示简短的同步时间，悬停可查看完整时间。
- 日线优先读取本地 SQLite 缓存，收盘后按缺口限速补齐。证券资料和估值各有缓存与刷新周期，详见[长桥数据刷新口径](docs/signals.md#长桥数据刷新)。

### 2. 本机脱敏 Agent 接口（`agent-api-1.0.0`）
- 在看板 **「设置 → Agent 接口」** 可一键启停本机外部 Agent 接入（支持 Antigravity、Codex、Claude Code 或自定义 Python 脚本），页面提供核心端点一览、权限边界速览及 Python / `curl` 最小示例一键复制。
- 外部 Agent 调用 `GET /api/agent/bootstrap` 仅限本机 `127.0.0.1` 同源访问，签发独立 `agent` 作用域会话：可读取全量**脱敏实盘行情、指标、宏观大势与个股详情**（彻底剥离持仓股数、成本、资产与现金），并全量操控「策略与回测」工作台及本地 `.py` 策略脚本；设置、凭据、自选增删、局域网管理等端点一律返回 `403`。详见 [docs/agent-workbench-api.md](docs/agent-workbench-api.md)。

### 3. 消息推送（开发版 v1.7.8 起）

1. 在本机「设置 → 消息推送」启用所需渠道，按行选择目标观察价、计划失效价、技术信号、收盘摘要的接收渠道。
2. 在表格下方选择渠道。桌面需启动托盘。QQ 使用官方机器人 AppID、AppSecret 和绑定的用户或群 OpenID。[Server酱 Turbo](https://sct.ftqq.com/) 填 SendKey，[Bark](https://bark.day.app/) 填官方 `api.day.app` 设备密钥，均只填密钥，不粘贴完整网址。
3. 分渠道选择详细、精简或隐私模式及合并方式。点击「保存设置」只保存配置。点击「保存设置并测试」会向所选目标发一条合成消息，演示模式也允许手动测试。平台受理后仍需在设备上核对是否收到。

新渠道默认关闭。启用第三方渠道会把所选提醒摘要发送给相应平台。隐私模式隐藏标的和方向，全部模式均排除账户、股数、成本和资产。自动提醒仅用于实盘模式。[查看触发和投递规则](docs/signals.md#独立风险与通知)。

---

## 开发、测试与因果评测命令

```powershell
# 同步锁定环境（含 pytest / ruff 开发工具组）
uv sync --frozen

# 构建前端静态资源，供 API 图标路由测试和本机服务使用
npm --prefix frontend ci
npm --prefix frontend run build

# 静态检查与日常快速回归
uv run --frozen ruff check signaldesk tests scripts/check_commits.py
uv run --frozen pytest -q -m "not slow"

# 发布或高风险改动直接运行全量，包含快速集
uv run --frozen pytest -q

# 启动无界面本机开发/实盘服务
uv run signaldesk --headless --port 8765

# 运行离线多股因果因子回放评测或单标的回放
uv run signaldesk-eval --output .runtime\factor_eval.json
uv run signaldesk-replay --output .runtime\replay-demo.json
```

---

## 清理本地数据

在 Windows 双击 [Clean-SignalDesk.cmd](Clean-SignalDesk.cmd)，也可在终端指定 `Clean-SignalDesk.cmd cache` 或 `Clean-SignalDesk.cmd all`。脚本显示当前数据目录，包含 `SIGNALDESK_DATA_DIR` 覆盖设置。

- **只清 K 线缓存**（`cache`）删除所有市场的日线、分时与宏观基准 K 线。设置、持仓分类、自选和凭据保留。下次实盘同步会重新拉取行情。
- **重置全部本地数据**（`all`）删除 SignalDesk 数据库、长桥及所有通知渠道凭据和 AI 复核导出。下次启动会进入默认演示模式，再使用实盘时需重新接入。

输入 `CLEAN` 后，脚本会停止该数据目录中运行的 SignalDesk 再清理。完成后可重新运行启动脚本。其他平台可用 `uv run python -m signaldesk.cleanup` 打开同一个菜单。

## 局域网只读看板与手机配对（待真机实测）

> 注：目前仅完成本地自动化测试与浏览器视口检查，尚未在真实局域网多设备（电脑主机 + 真实手机扫码）环境下进行端到端实测。

在主机的本机看板打开 **「设置 → 局域网配对」**，直接开启「启用局域网只读访问」即可实时在私有局域网网卡监听（无需重启软件，亦兼容原有 `Start-SignalDesk.cmd --lan` / `--lan` 启动参数）。点击「生成配对码」获取 3 分钟有效、用完即焚的 6 位一次性短码与本机 SVG 二维码；同一 Wi-Fi 下的手机或平板扫码或输入短码即可一步配对，成功后签发 30 天滑动有效期 `HttpOnly; SameSite=Strict` 设备令牌（后端仅存 SHA-256 哈希，服务重启免重连）。可在设置页随时给设备改备注名、单台踢出或一键全部吊销。

局域网页面严格仅放行 RFC 1918 私有 IPv4 网段且完全只读，可查看行情、手机竖屏 K 线、板块热力与脱敏技术结构；持仓股数、成本价、资产金额、券商凭据、设置与任何写操作均保留在主机本机。连续输错 5 次配对码触发 5 分钟限流保护。服务使用 HTTP，适合可信私有局域网。

## 数据安全与文档索引

- **本机数据目录**默认为 Windows 的 `%LOCALAPPDATA%\SignalDesk` 或 Linux 的 `$XDG_DATA_HOME/signaldesk`（未设置时为 `~/.local/share/signaldesk`）。需要更换目录时，在启动进程的环境中设置 `SIGNALDESK_DATA_DIR`。
- **凭据加密**在 Windows 上由当前用户的 DPAPI 完成。Linux 用户如需保存或读取长桥及通知渠道凭据，须在启动进程的环境中设置 `SIGNALDESK_VAULT_KEY`，并在后续启动时使用同一把 Fernet 密钥。服务默认绑定 `127.0.0.1` 并校验同源会话令牌。
- **延伸文档**：
  - 个人 rebase、协作 merge、主分支保护与精简后的 GitHub 检查：[CONTRIBUTING.md](CONTRIBUTING.md)
  - 工程规范与模块交接字典：[AGENTS.md](AGENTS.md)
  - 算子、公式与风控口径：[docs/signals.md](docs/signals.md)
  - 学术文献与因果回放实证：[docs/research.md](docs/research.md)
  - Python 策略开发手册：[docs/python-strategy-guide.md](docs/python-strategy-guide.md)
  - 本机 Agent 脱敏接口与策略工作台指南：[docs/agent-workbench-api.md](docs/agent-workbench-api.md)
  - [测试与实盘验收记录](docs/verification.md)
