> generated_by: nexus-mapper v2
> verified_at: 2026-12-16
> provenance: Git-forensics backed by raw/git_stats.json (108 commits, 2 authors, 90-day window).

# Git 热点与高耦合风险分析（Git Forensics）

## 1. 近 90 天高频变更代码热点（排除纯文档）

| 排名 | 文件路径 | 90 天变更次数 | 风险级别 | 工程含义与改造注意 |
|---|---|---:|---|---|
| 1 | `frontend/src/style.css` | 40 | high | 全局单文件样式表（~12,000 行）；每次样式变更必须执行最小字号审计（`>= 12.0px, bad=0`） |
| 2 | `signaldesk/service.py` | 33 | high | 全局编排中枢（~4,450 行）；与 `types.ts`/`app.py` 强耦合，改动需警惕缓存失效与线程锁顺序 |
| 3 | `frontend/src/types.ts` | 29 | high | 前后端 JSON 契约镜像；与 `service.py` 共变 26 次（耦合度 `0.90`） |
| 4 | `frontend/src/App.tsx` | 26 | high | 顶层导航、WebSocket 状态流与双工作台托管 |
| 5 | `frontend/src/StockInspector.tsx` | 26 | high | 右栏 7 模块研判、AI 复核与提醒动态 |
| 6 | `signaldesk/app.py` | 23 | high | FastAPI 路由与本机/局域网安全中间件（与 `service.py` 共变 20 次，耦合度 `0.87`） |
| 7 | `signaldesk/security.py` | 22 | high | 脱敏白名单、凭据库与子进程隔离边界（安全红线高敏区） |
| 8 | `signaldesk/models.py` | 17 | high | `StrictModel` 数据契约枢纽（21 个测试模块直接依赖），新增字段必带默认值 |
| 9 | `frontend/src/Chart.tsx` | 17 | high | ECharts 主副图、筹码与盘中实时 K 线 |
| 10 | `frontend/src/Settings.tsx` | 15 | high | 7 板块系统设置与局域网配对面板 |
| 11 | `frontend/src/StrategyLab.tsx` | 12 | medium | 快速膨胀至 3,000+ 行（同时耦合内置策略与 Python 脚本），高优先级重构目标（方案 B 拆分为独立双页） |

## 2. 强耦合文件对（Co-Change Coupling）
- **文档同步强纪律**：`docs/signals.md` ↔ `docs/verification.md`（`1.00`）、`README.md` ↔ `docs/signals.md`（`0.91`）、`README.md` ↔ `TODO.md`（`0.89`）——印证团队严格执行 `AGENTS.md` 每次交付同步文档规范。
- **跨端契约强耦合**：`frontend/src/types.ts` ↔ `signaldesk/service.py`（`0.90`，26 次）、`signaldesk/app.py` ↔ `signaldesk/service.py`（`0.87`，20 次）、`frontend/src/App.tsx` ↔ `frontend/src/style.css`（`0.92`，24 次）。
- **重构建议**：将 `StrategyLab.tsx` 中的 Python 脚本回测与实验账本拆分为独立 `ScriptLab.tsx`，同时在 `service.py` 拆分 `last_builtin_backtest` 与 `last_script_backtest`，可显著降低前端单文件复杂度与模式串态风险。
