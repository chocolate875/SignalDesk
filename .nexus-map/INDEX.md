> generated_by: nexus-mapper v2
> verified_at: 2026-12-16
> provenance: AST-backed for Python/TS/TSX/JS (86 files, 53,537 lines, 0 parse errors); relative imports within signaldesk/ and frontend/src/ verified via manual inspection because extract_ast.py does not resolve relative edges.

# SignalDesk 架构冷启动索引（INDEX）

## 项目一句话定位
本地优先（Local-First）、严格只读的美股/港股/沪深 A 股长期复核、宏观与学术因子研判及策略回测工作台。技术栈：**Python 3.12 (`uv` + FastAPI + SQLite WAL)** + **React 19 + TypeScript + Vite 6 + ECharts 6**。

## 6 大已实现系统 + 1 个规划中系统
| 系统 ID | 位置 | 核心职责 | 风险/热度 |
|---|---|---|---|
| `signaldesk.web-runtime` | `signaldesk/app.py`, `lan.py`, `desktop.py`, `launcher.py` | FastAPI HTTP/WS 路由、本机同源鉴权、局域网只读配对与托盘守护 | 高热点 (`app.py` 23次) |
| `signaldesk.monitor-data` | `signaldesk/service.py`, `providers.py`, `history_sources.py`, `storage.py`, `security.py`, `models.py` | 核心 `Monitor` 编排、长桥只读/OAuth、T0–T3 额度治理、东财/腾讯免代理源、SQLite 与 DPAPI 脱敏边界 | 最高热点 (`service.py` 33次) |
| `signaldesk.quant-research` | `signaldesk/indicators.py`, `factors.py`, `forecast.py`, `wave_trend.py`, `macro.py`, `research.py`, `instruments.py`, `extended_hours.py` | `fusion-2.0.0` 评分、学术因子、126日筹码/波浪、亏损分层、16条 FRED 宏观与跨资产冲击防御 | 中高热点 (`forecast.py` 14次) |
| `signaldesk.backtest-studio` | `signaldesk/backtest.py`, `execution.py`, `script_runner.py`, `_script_worker.py`, `computation.py`, `factor_eval.py` | `bt-2.0.1` 回测调度与取消、因果抽查、逐日成交反馈账本（`PortfolioLedger`）、长桥香港官方费率与自定义费率、16 因子矩阵化板块体检、三层隔离本地 `.py` 沙箱 | 快速演进区 |
| `signaldesk.agent-notify` | `signaldesk/events.py`, `notifications.py`（原内置 AI 复核桥接已于阶段 6 移除，全面转向 `app.py` 本机 `/api/agent/bootstrap` 脱敏接口） | 事件冷却状态机、桌面/QQ 通知与本机脱敏 Agent 只读+回测作用域 | 稳定 |
| `signaldesk.frontend-ui` | `frontend/src/`（含 `BufferedNumberInput.tsx`、双独立回测工作台、设置页「Agent 接口」） | 16:9 三栏与手机竖屏看盘、策略/脚本双独立回测工作台、宏观板块热力与设置页 | 高热点 (`style.css`, `types.ts`, `App.tsx`) |
| 策略跟踪工作台 | *planned*（见 [阶段 9](../TODO.md#阶段-9-策略跟踪)） | 从脚本回测生成跟踪计划，人工记录成交并对照理论账本。复用 v1.7.8 规划的多渠道提醒 | 规划中 |

## 五条不可逾越的工程红线（摘要）
1. **严格只读，绝不下单**：严禁向券商适配器加写/交易接口。
2. **零隐私泄露**：`safe_snapshot()` 与 `strategy_worker_environment()` 严禁放行股数、成本、净资产、账户号或 API Key。
3. **最小权限本机 Agent 接口**：旧内置 `agy acp` / `codex exec` 已移除；外部本机 Agent 经 `GET /api/agent/bootstrap` 获取独立 `agent` 作用域（读脱敏实盘 + 操作全部回测，严禁资金隐私与设置写权限）。
4. **严格因果零未来函数**：`T` 日收盘信号 → `T+1` 开盘成交，强制尾部篡改不变量门禁。
5. **CSS 字号底线 & 兼容**：全站 `font-size >= 12.0px`（`bad=0`）；`models.py` 新增字段必带默认值；私人策略默认落项目内 `.gitignore` 忽略的 `strategies/`（冷启动自动建目录）。

## 已知边界与证据缺口
- **未真机端到端实测项**（`evidence gap`，已列于 `TODO.md`）：局域网手机配对、真实 QQ 官方机器人通道目前仅通过单测/模拟校验。
- **AST 截断提示**：`ast_nodes.json` 触发 `--max-nodes 500` 截断（丢弃 685 个 Function 节点，Module/Class 完整）。

## [操作指南] 强制执行步骤

> 本节是对所有读取本文件的 AI 发出的硬性操作指令，不是建议。

### 步骤1 — 必须先读完以下所有文件（顺序不限）

读完本文件后，在执行任何任务之前，必须依次 read 以下文件完整内容：

- `.nexus-map/arch/systems.md` — 系统边界与代码位置
- `.nexus-map/arch/dependencies.md` — 系统间依赖关系与 Mermaid 图
- `.nexus-map/arch/test_coverage.md` — 测试面与证据缺口
- `.nexus-map/hotspots/git_forensics.md` — Git 热点与耦合风险
- `.nexus-map/concepts/domains.md` — 核心领域概念

> 这些文件均为高密度摘要，总量通常 < 5000 tokens，是必要的上下文成本。
> 不得以"任务简单"或"只改一个文件"为由跳过。

### 步骤2 — 按任务类型追加操作（步骤1 完成后执行）

- 若任务涉及**接口修改、新增跨模块调用、删除/重命名公共函数**：
  → 必须运行 `query_graph.py --impact <目标文件>` 确认影响半径后再写代码。
- 若任务需要**判断某文件被谁引用**：
  → 运行 `query_graph.py --who-imports <模块名>`。
- 若仓库结构已发生重大变化（新增系统、重构模块边界）：
  → 任务完成后评估是否需要重新运行 nexus-mapper 更新知识库。
