# SignalDesk

首个正式大版本为 **v1.0.0**，包含美股、港股和沪深 A 股看板、本地缓存及局域网只读访问。

> [!IMPORTANT]
> SignalDesk 是一个完全使用 AI Agent 开发的个人项目。**本项目仅供学习与研究，不提供任何投资意见。** 界面中的评级、参考价位和风险预算均为模型输出。

本地优先（Local-First）的美股、港股与沪深 A 股长期持仓与自选股桌面复核工作台。默认采用克制清晰的「企业简洁风」16:9 三栏布局（支持深浅色与红绿涨跌切换），集成宏观流动性与美国国债曲线、个股估值 / ETF 专属特征、前复权日线与实时试算、严格因果学术因子（`fusion-2.0.0`）、动态风险预算以及手动触发的**本地官方多 Agent 长期复核（Google Antigravity CLI 官方 ACP / OpenAI Codex CLI 官方 exec）**。

默认启动完全合成的演示行情与示例持仓，开箱即用。系统**严格只读**，不含任何自动下单、撤单、做空或期权交易执行接口。评分、点位与风险预算用于描述价格结构与历史波动特征。

---

## 核心特性

- **16:9 三栏桌面看盘、独立策略与回测工作台、手机竖屏适配与右侧模块化定制**：
  - **多工作台顶栏切换与多端响应**：桌面端采用 `52px` 单行顶栏，内置 **`[ 看盘与指标 | 策略与回测 ]`** 独立页面切换（`#/monitor` 与 `#/backtest` 状态保活，互不混杂），浓缩运行状态、「大势 · 四象限 / 红灯数」全景入口、`美债10Y · COMEX金` 速览胶囊、外置三态外观切换（浅色 / 深色 / 跟随系统）与「更多」二级辅助菜单；手机竖屏（`<= 768px`，覆盖 `9:16` / `9:19.5` / `9:20`）自动切换为安全区紧凑顶栏 + 底部 4-Tab 导航（`自选` | `K线` | `研判` | `回测`）、全宽 Bottom Sheet 弹层与触控友好 K 线（默认收起筹码柱，一键展开）。
  - **左栏三市场自选与收藏**：支持长桥美股/港股/沪深 A 股持仓与自选分组只读同步、本机 `★ 收藏`、4 维排序与行动标签图例；三市场首行统一展示同源行动状态标签，次行保留市场徽章、非正股证券类型标记、名称、涨跌幅及评级。手动添加支持 `AAPL`、`00700.HK`、`600519.SH`、`000001.SZ`。
  - **中栏 K 线与双口径联动**：前复权日线（`ForwardAdjust` 自动平滑拆股/合股跳空并具备除权漂移自愈）默认展示「近6月」（`126` 根）且默认关闭 `MACD` 副图、切换不同标的严格保持当前缩放比例与日期区间；支持动态可见窗口紧密 Y 轴缩放、右侧 126 日筹码分布直方图（`POC / 70% 价值区`）、主要突破/防守共振主线、买卖区半透明色带与中级波浪趋势通道；支持一键切换 **「收盘确认（正式基准） ↔ 最新行情试算（盘中/盘外实时重算预览，零数据库污染）」**。
  - **右栏可自定义研判面板**：7 大独立研判模块支持自由拖拽排序与显隐开关。
- **`fusion-2.0.0` 降噪规则、亏损分层风控与严格因果学术因子（`factors.py` / `forecast.py`）**：
  - 经本地多股横截面因果回放验证，剔除短周期高共线冗余指标，采用 `45% 连续趋势 + 40% 多周期动量 + 15% 10日平滑资金顺向度`；
  - 零付费数据源计算 6 组核心学术因子：**残差动量信息比**（vs `SPY` 扣 Beta 不扣自身 Alpha）、**FIP 信息离散度**、**52 周高点锚定比**、**Yang-Zhang 无偏波动率**、**下行 Beta** 与 **近月 `MAX5` 彩票过热护栏**，辅以 60 日已实现偏度、`Amihud` 流动性冲击与换手率/总市值；
  - **亏损公司（`PE <= 0`）分层估值**：停用失真负 PE 利差算式，区分为「困境亏损警示」与「未盈利·趋势观察」并启用低权替代观测维度（PB/市值/52W 高点比/波动/残差动量）；默认永不给 `strong_buy` 且封顶 `hold`，设置页提供默认关闭的进阶开关允许大市值强趋势未盈利标的最高评至 `buy`。
- **宏观水位（`macro-1.2.0`）、全市场 11 大板块热力、跨资产黑天鹅冲击诊断、盘外动态（`ext-1.0.0`）与动态风险预算**：
  - 免 Key 拉取 16 条公开 FRED 宏观序列（按官方发布时间严格对齐，含 `VXVCLS` 监测 `VIX/VIX3M` 期权期限结构倒挂与 `DTB3` 3 个月美债无风险利率基准）、6 只核心基准 ETF、美股 **11 大 GICS 一级行业 ETF + `SOXX` 半导体前瞻** 及跨资产基准（`IBIT`/`TLT`/`GLD`/`COPX`，全部独立存于 `macro-live-fwd-v3`，绝不混入自选池），合成六分项指示灯、四象限底色、「板块热力与轮动」面板与 **「跨资产冲击与共振」** 视图（联动矩阵、Kritzman 吸收率、相关性突变、4 种冲击定性、BTC/AI/黄金叙事锚及基于 60 日相关性矩阵的**组合隐形同源风险 / 有效独立风险因子**诊断）；
  - 融合夜盘 / 盘前 / 盘后独立行情、`$100万` 流动性门控及**近 20 日隔夜 vs 日内拉锯诊断**；
  - 新增 Yang-Zhang 短长波动加速比 **`HV10/HV60`** 与极端波动 **「防接飞刀」冷静期护栏**（单日暴跌 `>= 3.0×前日ATR14` 未反包、短波跃升急跌或全面流动性挤兑时封顶评级上限至 `hold` 并引导手动触发官方 Agent 做事件归因）；配合目标波动率与宏观红灯水位给出纯参考性的**建议敞口系数（`suggested_exposure_ratio`）**与**近 60 日峰值 `2.5×ATR14` 移动保护位（`trailing_stop`）**。
- **个股与 ETF / 指数基金智能分流（`instruments.py`）**：
  - 自动识别宽基、行业、商品及杠杆/反向 ETF，停用易失真的基金主体 PE/PB，改用近 1 年高点回撤、价格分位、Yang-Zhang 波动率与美债变动评估，并对反向/高倍杠杆 ETF 施加专属复利损耗风控护栏。
- **独立「策略与回测」工作台与开放式 Python 策略引擎（`bt-2.0.0`，`execution.py` / `backtest.py` / `script_runner.py` / `StrategyLab.tsx`）**：
  - 彻底独立于看盘页、支持 `[ 内置 (10) | Python 脚本 ]` 双模式与 7 大主分析分页（`收益与回撤` | `K 线买卖复盘` | `多起点回测` | `多方案 PK` | `因子体检` | `实验账本` | `专业量化报告`）：内置 **10 套策略**（6 套精选实战策略 + `cross_section_rotation` 多股横截面轮动 + 基线买入持有 + 2 套经典对照）、**7 项学术/宏观增强层**与自定义起止区间；
  - **开放式本地 `.py` 自由策略引擎与三层安全沙箱**：用户与本机 Agent 可直接在项目根目录被 `.gitignore` 忽略的 `strategies/*.py`（支持在「设置 → 运行方式」或 `SIGNALDESK_STRATEGIES_DIR` 自定义目录）编写，或通过 HTTP 提交 Python 策略脚本（内置 3 套模板，自由选标的、调用/新建指标、输出连续目标权重与自定义绘图线）；在剥离凭据/密钥环境变量 + AST 白名单 + 不可撤销 CPython `sys.addaudithook` 的独立短生命周期子进程沙箱中执行，配套**自动尾部篡改零未来函数体检门禁（`causality_check`）**与「**实验账本（`backtest_experiments`）**」（自动记录假设、多重检验试错次数防过拟合提醒、一键 PK 与回滚）；
  - **真实资金量、多市场精细费率与堆叠仓位图（`execution.py` / `WeightStackChart.tsx`）**：通用 `simulate_target_weights` 撮合器支持真实 `initial_capital`、美/港/A 股真实阶梯费率模板（`us_tiered` / `hk_tiered` / `cn_a_share` / `auto` / `fixed_bps` / `custom`）、碎股/整股/整手取整、`Amihud` 动态流动性冲击滑点、FRED `DTB3` 实际无风险利率与可选闲置现金生息，并直观呈现每日标的权重/现金堆叠面积图与费用明细；
  - **「多起点回测」与「因子体检（16 因子分板块集中度）」**：多起点矩阵同时支持内置与 Python 策略，每格从 100% 现金独立起算、7 状态色块透明呈现；「因子体检」采用纯 NumPy 矩阵化加速，覆盖现役 11 项技术/学术因子与 5 项经典因子（12-1 动量、1 月反转、低波动、低 Beta、MA200 距离），输出 RankIC / ICIR / 5 点 IC 衰减 / Q1–Q5 五分位与多空价差 / 20 日秩换手，并按 GICS 板块拆解 RankIC 与 Top-20% 板块集中度（HHI / 超配倍数）；
  - 全部回测、脚本、因子体检与 13 类 Agent 操控动作严格限 `127.0.0.1` 本机（局域网一律 `403`），严格执行 **`T` 日收盘信号 → `T+1` 开盘成交**、破坏性尾部篡改不变量门禁与实盘零污染。
- **长桥历史 K 线额度治理与免代理直连多源底座（`hist-1.0.0`，`history_sources.py`）**：
  - 针对长桥 `301607` 月度去重历史 K 线名额，实现 **T0 必保 / T1 常看 Top-N / T2 普通自选懒加载 / T3 跨月冷标的冻结** 四级分层预算（14 天半衰期查看热度、本月已用名额复用 0 额外消耗、自动拉新软上限、自选分组白名单）；
  - 内置免代理免 Key 大陆直连公开前复权历史源（**东方财富主 + 腾讯证券热备**），默认分流 **22 只宏观基准 ETF**、**沪深 A 股与港股日线**、**回测临时标的**及长桥 `301607` 满额无感降级；严守「单标绝不跨源混拼（切源全量校验后原子 `replace_bars`）」与「严格因果收盘门禁（`bar_end <= now`）」。
- **多 Agent 官方本地协议长期复核（`agent_bridge.py` / `codex_bridge.py`）**：
  - **仅支持官方原生协议，拒绝一切非官方第三方包装器**，且强制纯手动触发、零副作用只读隔离运行：
    - **Google Antigravity CLI**：通过官方 [Agent 客户端协议 (ACP)](https://antigravity.google/docs/cli/acp/)（`agy acp`，JSON-RPC 2.0 over `stdio`）通信，握手关闭文件读写与终端能力并自动拒绝一切工具权限请求；
    - **OpenAI Codex CLI**：通过官方 `codex exec --output-schema` 最小目录只读权限运行；
  - 采用**持仓无关（`position_agnostic`）标准化精简输出**（立场标签 + 精炼结论 + 2–3 条关键价格锚位 + 3 条量化证据 + 风险与确认条件），发送前可通过「查看脱敏预览」逐字核对白名单 JSON（绝不含账户标识、持仓股数、成本价、仓位比例、金额或流水）。

---

## 仓库目录结构

```text
SignalDesk/
├── signaldesk/              # Python 后端核心包（FastAPI + 因果量化引擎 + 多 Agent 桥接）
│   ├── desktop.py           # 桌面托盘与无界面服务入口（CLI: signaldesk）
│   ├── launcher.py          # Windows 单实例启停与健康探测守护器
│   ├── app.py               # FastAPI 路由、WebSocket 即时推送（含策略工作台 Agent 操控接口）与本地会话安全校验
│   ├── lan.py               # 局域网私有网卡热启停监听、一次性短码配对与 30 天设备记忆
│   ├── service.py           # 核心监控服务 Monitor、缓存协同与实时试算引擎
│   ├── models.py            # StrictModel 数据契约与配置模型
│   ├── security.py          # DPAPI/Fernet 加密凭据库与 safe_snapshot 脱敏白名单
│   ├── storage.py           # SQLite WAL 持久化存储
│   ├── providers.py         # LongPort 只读行情/持仓/自选接口与双网关测速回退
│   ├── history_sources.py   # hist-1.0.0 长桥四级额度治理与东方财富/腾讯免代理前复权历史源
│   ├── execution.py         # bt-2.0.0 通用目标权重撮合、真实资金量、美/港/A 股费率、整手取整与 Amihud 滑点引擎
│   ├── backtest.py          # bt-2.0.0 零未来函数策略回测（10 套内置策略含横截面轮动）、多起点矩阵、7 项增强层与多组合 PK
│   ├── script_runner.py     # bt-2.0.0 本地 .py 策略脚本管理、AST 白名单校验、尾部篡改因果体检与多起点执行调度
│   ├── _script_worker.py    # bt-2.0.0 隔离短生命周期子进程沙箱（sys.addaudithook + 物理切片 BarContext）
│   ├── indicators.py        # fusion-2.0.0 技术指标与三维平滑结构评分
│   ├── factors.py           # 严格因果学术因子引擎（残差动量 / FIP / Yang-Zhang / MAX5 等）
│   ├── factor_eval.py       # 16 因子纯 NumPy 矩阵化因果体检与分板块 RankIC / HHI 集中度归因（CLI: signaldesk-eval）
│   ├── forecast.py          # 去重锚点买卖区间、正交四维 5 级评级与 risk_budget
│   ├── wave_trend.py        # 因果 ZigZag 拐点、平行趋势通道与波浪校验
│   ├── instruments.py       # 个股 vs ETF/杠杆基金分类与基金特征计算
│   ├── extended_hours.py    # ext-1.0.0 夜盘/盘前/盘后独立行情与日夜拉锯预警
│   ├── macro.py             # macro-1.2.0 FRED 宏观六分项、11 板块轮动与跨资产黑天鹅冲击引擎
│   ├── research.py          # 美国财政部国债收益率曲线与名义/实际股债利差
│   ├── agent_bridge.py      # OfficialAgentBridge 协议、Antigravity ACP 客户端与 AgentHub
│   ├── codex_bridge.py      # OpenAI Codex CLI 官方 codex exec 桥接器
│   ├── events.py            # 事件状态机与冷却去重
│   ├── notifications.py     # 桌面通知与 QQ 官方机器人出站通知通道
│   └── replay.py            # 历史 CSV/JSON 离线回放工具（CLI: signaldesk-replay）
├── frontend/                # React 19 + TypeScript + Vite 6 + ECharts 6 前端工程
│   ├── public/              # 多尺寸品牌图标（favicon.svg / .ico / apple-touch-icon.png）
│   ├── src/                 # 前端组件、模块化右栏配置与企业简洁风样式
│   └── package.json         # 前端依赖声明（由 package-lock.json 锁定）
├── tests/                   # 197 项后端因果性、bt-2.0.0 多市场费率/横截面轮动/16因子板块体检/Python子进程沙箱与零未来函数门禁、本机 Agent 工作台操控接口、历史多源治理、筹码分布、局域网配对、板块轮动、跨资产黑天鹅防御、安全隔离、API 与多 Agent 协议单元测试
├── scripts/
│   └── setup.ps1            # 一键初始化 uv 锁定环境并构建前端静态资源
├── docs/
│   ├── agent-workbench-api.md # 策略与回测工作台本机 Agent 操控接口使用指南与调用示例
│   ├── signals.md           # 算子、fusion-2.0.0 公式、学术因子、宏观与多 Agent 口径字典
│   ├── research.md          # 量化文献调研与本机 75 股 / 9,307 截面因果回放实证报告
│   └── verification.md      # 历次自动化测试与双分辨率实盘验收记录
├── AGENTS.md                # 协作者与 AI 智能体架构交接规范及工程红线
├── TODO.md                  # 里程碑归档与下一阶段路线图（选股推荐工作台等）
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

### 2. 本地官方 Agent 长期复核（Antigravity CLI / Codex CLI）
在看板「设置 → Agent 复核」或右侧「AI 复核」面板可随时切换默认首选引擎：
- **Google Antigravity CLI（官方 ACP 协议）**：按官方文档安装 `agy` 后，在本机终端运行一次 `agy acp --login` 完成登录（或配置 `GEMINI_API_KEY`），SignalDesk 即通过官方 `agy acp` 标准协议调用。
- **OpenAI Codex CLI（官方非交互模式）**：安装 Codex CLI 后运行 `codex login` 登录，SignalDesk 通过 `codex exec --output-schema` 隔离只读调用。
- 若已为 Agent CLI 配置 API Key，SignalDesk 可从启动进程的环境向子进程传递 `GEMINI_API_KEY` 或 `OPENAI_API_KEY`。
- 本地 CLI 执行时，脱敏分析文本会发送至对应模型服务商（Google / OpenAI）完成推理；本工具所有复核均为用户手动点击触发，后台绝不自动消耗额度。

### 3. QQ 官方机器人通知
- 在「设置 → QQ官方机器人」填入官方平台 AppID、AppSecret 与绑定的 `user_openid` / `group_openid` 即可测试发送；通知内容经严格脱敏，不含持仓数量与金额。

---

## 开发、测试与因果评测命令

```powershell
# 同步锁定环境（含 pytest / ruff 开发工具组）
uv sync --frozen

# 构建前端静态资源，供 API 图标路由测试和本机服务使用
npm --prefix frontend ci
npm --prefix frontend run build

# 运行代码静态检查与全量单元测试
uv run ruff check signaldesk tests
uv run pytest -q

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
- **重置全部本地数据**（`all`）删除 SignalDesk 数据库、长桥及 QQ 凭据和 AI 复核导出。下次启动会进入默认演示模式，再使用实盘时需重新接入。

输入 `CLEAN` 后，脚本会停止该数据目录中运行的 SignalDesk 再清理。完成后可重新运行启动脚本。其他平台可用 `uv run python -m signaldesk.cleanup` 打开同一个菜单。

## 局域网只读看板与手机配对

在主机的本机看板打开 **「设置 → 局域网配对」**，直接开启「启用局域网只读访问」即可实时在私有局域网网卡监听（无需重启软件，亦兼容原有 `Start-SignalDesk.cmd --lan` / `--lan` 启动参数）。点击「生成配对码」获取 3 分钟有效、用完即焚的 6 位一次性短码与本机 SVG 二维码；同一 Wi-Fi 下的手机或平板扫码或输入短码即可一步配对，成功后签发 30 天滑动有效期 `HttpOnly; SameSite=Strict` 设备令牌（后端仅存 SHA-256 哈希，服务重启免重连）。可在设置页随时给设备改备注名、单台踢出或一键全部吊销。

局域网页面严格仅放行 RFC 1918 私有 IPv4 网段且完全只读，可查看行情、手机竖屏 K 线、板块热力与脱敏技术结构；持仓股数、成本价、资产金额、券商凭据、设置与任何写操作均保留在主机本机。连续输错 5 次配对码触发 5 分钟限流保护。服务使用 HTTP，适合可信私有局域网。

## 数据安全与文档索引

- **本机数据目录**默认为 Windows 的 `%LOCALAPPDATA%\SignalDesk` 或 Linux 的 `$XDG_DATA_HOME/signaldesk`（未设置时为 `~/.local/share/signaldesk`）。需要更换目录时，在启动进程的环境中设置 `SIGNALDESK_DATA_DIR`。
- **凭据加密**在 Windows 上由当前用户的 DPAPI 完成。Linux 用户如需保存或读取长桥、QQ 凭据，须在启动进程的环境中设置 `SIGNALDESK_VAULT_KEY`，并在后续启动时使用同一把 Fernet 密钥。服务默认绑定 `127.0.0.1` 并校验同源会话令牌。
- **延伸文档**：
  - 个人 rebase、协作 merge、主分支保护与精简后的 GitHub 检查：[CONTRIBUTING.md](CONTRIBUTING.md)
  - 工程规范与模块交接字典：[AGENTS.md](AGENTS.md)
  - 算子、公式与风控口径：[docs/signals.md](docs/signals.md)
  - 学术文献与因果回放实证：[docs/research.md](docs/research.md)
  - 策略与回测工作台 Agent 操控接口指南：[docs/agent-workbench-api.md](docs/agent-workbench-api.md)
  - 测试与实盘验收记录：[docs/verification.md](docs/verification.md)
  - 迭代归档与路线图：[TODO.md](TODO.md)