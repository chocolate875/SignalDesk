> generated_by: nexus-mapper v2
> verified_at: 2026-12-16
> provenance: AST-backed module inventory (86 source files, 53,537 lines); sub-system groupings verified against module imports and AGENTS.md.

# 系统边界与代码位置（Systems）

## 1. Web 运行时与局域网网关（`signaldesk.web-runtime`）
- **核心文件**：`signaldesk/app.py`、`signaldesk/lan.py`、`signaldesk/desktop.py`、`signaldesk/launcher.py`、`signaldesk/startup.py`、`signaldesk/cleanup.py`
- **边界与职责**：
  - `app.py` 暴露全部 REST API、WebSocket `/api/stream` 与静态前端托管（`frontend/dist/`），通过中间件执行本机 `127.0.0.1` 同源 Cookie（`signaldesk_session`）与局域网只读 `403` 拦截；
  - `lan.py` 管理私有 IPv4 网段热启停监听、6 位 3 分钟一次性配对码、5 次错码限流与 30 天滑动设备令牌（仅存 SHA-256 哈希）；
  - `desktop.py` / `launcher.py` / `startup.py` 负责 Windows 托盘驻留、单实例防双开健康探测与开机自启；`cleanup.py` 提供 `cache` / `all` 安全清理（不删 `strategies/`）。

## 2. 核心编排、多源历史与安全存储（`signaldesk.monitor-data`）
- **核心文件**：`signaldesk/service.py`、`signaldesk/models.py`、`signaldesk/storage.py`、`signaldesk/security.py`、`signaldesk/providers.py`、`signaldesk/market_flow.py`、`signaldesk/broker_oauth.py`、`signaldesk/history_sources.py`、`signaldesk/calendar.py`、`signaldesk/markets.py`、`signaldesk/demo.py`
- **边界与职责**：
  - `Monitor`（`service.py`）是全局唯一中枢：维护行情缓存、拆股自愈、后台调度、实时试算 `live_evaluation_for`、工作台状态 `workbench_state` 与冷启动 `ensure_strategies_directory()`；
  - `app.py` 对同轮 WebSocket 共享在途基础快照，按本机和局域网分别脱敏。脚本结果查找复用 `computation.py` 的调度器，`storage.py` 只探测仿真缓存键即可跳过空库的行情读取。
  - `market_flow.py` 复用长桥行情连接，通过 `GET /api/market-flow` 和 `GET /api/market-flow/{symbol}` 向 `MarketFlow.tsx` 提供自选池与个股盘中数据，按可见性请求，资金读取与逐笔、深度订阅独立排队，不进入全局快照与 Agent 白名单。
  - `models.py` 定义全部 `StrictModel(extra="forbid")` 契约（高扇入 21）；
  - `storage.py` 提供线程安全 SQLite WAL 持久化（`kv`、`bars`、`events`、`outbox`、`analyses`、`backtest_experiments`）及批量读库 `bars_batch()`；
  - `security.py` 掌管 DPAPI/Fernet `Vault`、`safe_snapshot()` 脱敏白名单、`safe_child_environment()`、`strategy_worker_environment()` 与策略目录解析（默认项目内 `strategies/`）；
  - `providers.py` + `history_sources.py` 实现长桥只读行情/OAuth 与 T0–T3 额度预算 + 东方财富/腾讯免代理直连前复权源。

## 3. 因果量化研判与宏观风控引擎（`signaldesk.quant-research`）
- **核心文件**：`signaldesk/operators.py`、`signaldesk/indicators.py`、`signaldesk/factors.py`、`signaldesk/wave_trend.py`、`signaldesk/forecast.py`、`signaldesk/instruments.py`、`signaldesk/extended_hours.py`、`signaldesk/macro.py`、`signaldesk/research.py`
- **边界与职责**：纯函数/无副作用因果计算层，零账户隐私接触；涵盖 `fusion-2.0.0` 技术评分、学术因子面板、126 日筹码分布与中级波浪、正股 vs ETF/亏损分层、16 条 FRED 宏观序列（含 `VXVCLS` 与 `DTB3`）、11 大 GICS 板块轮动与跨资产黑天鹅冲击诊断。

## 4. 策略回测、因子体检与 Python 脚本沙箱（`signaldesk.backtest-studio`）
- **核心文件**：`signaldesk/execution.py`、`signaldesk/backtest.py`、`signaldesk/script_runner.py`、`signaldesk/_script_worker.py`、`signaldesk/factor_eval.py`、`signaldesk/replay.py`
- **边界与职责**：
  - v1.7.4 起，`signaldesk/workbench.py` 定义各动作的字段与目标，`Monitor` 负责版本和幂等检查，`frontend/src/useWorkbenchSync.ts` 负责浏览器工作台同步和草稿保护。接口回归测试见 `tests/test_workbench_sync.py`。
  - `execution.py` 提供通用目标权重撮合 `simulate_target_weights()`、真实资金、美/港/A 股阶梯费率、整股/整手取整与 `Amihud` 滑点；
  - `backtest.py` 实现 10 套内置策略（含 `cross_section_rotation`）、7 项学术/宏观增强层与多起点多周期矩阵；
  - `script_runner.py` + `_script_worker.py` 实现本地 `.py` 策略读写、AST 白名单、三层隔离短生命周期子进程沙箱（`sys.addaudithook` + 闭包切片 `BarContext`）与尾部篡改零未来函数体检；
  - `factor_eval.py` 实现纯 NumPy 矩阵化 16 因子横截面 RankIC、衰减、五分位、换手与分板块 HHI 集中度归因。

## 5. 官方本地 Agent 与通知通道（`signaldesk.agent-notify`）
- **核心文件**：`signaldesk/agent_bridge.py`、`signaldesk/codex_bridge.py`、`signaldesk/events.py`、`signaldesk/notifications.py`
- **边界与职责**：`OfficialAgentBridge` 协议封装官方 `agy acp`（JSON-RPC 2.0 over stdio，禁读写终端）与 `codex exec --output-schema`，强制纯手动触发、持仓无关输出；`events.py` + `notifications.py` 负责状态转移冷却去重与桌面/QQ 脱敏发送。

## 6. 多端前端工作台（`signaldesk.frontend-ui`）
- **核心文件**：`frontend/src/App.tsx`、`WatchlistRail.tsx`、`Chart.tsx`、`StockInspector.tsx`、`WaveTrendSection.tsx`、`MacroRegimePanel.tsx`、`StrategyLab.tsx`、`ScriptLab.tsx`、`PythonScriptPanel.tsx`、`BacktestChart.tsx`、`WeightStackChart.tsx`、`SignalReplayChart.tsx`、`HorizonMatrixView.tsx`、`FactorAuditView.tsx`、`ExperimentLedgerView.tsx`、`Settings.tsx`、`types.ts`、`style.css`
- **边界与职责**：单页 React 19 应用，打包至 `frontend/dist/`；通过 `types.ts` 与后端 JSON 契约强耦合（高共变 `0.90`）。回测工作台采用方案 B 一级独立双页架构（`#/backtest/builtin` `<StrategyLab />` 与 `#/backtest/scripts` `<ScriptLab />`），两页状态彻底隔离保活。

## 7. 规划中的策略跟踪工作台

- **路线图**：[v1.7.8](../../TODO.md#v178-多渠道提醒) 扩展已有通知通道。[阶段 8](../../TODO.md#阶段-8-资金与盘口) 沿用现有资金与盘口模块，待开市核验。
- **计划边界**：[阶段 9](../../TODO.md#阶段-9-策略跟踪) 从脚本回测接入独立工作台，分开记录理论结果和人工确认的实际成交。行情与持仓接口保持只读。
- **索引说明**：机器生成的概念图保留生成时的历史规划，后续阶段以 `TODO.md` 为准。
