> generated_by: nexus-mapper v2
> verified_at: 2026-12-16
> provenance: AST-backed for external/absolute imports; internal relative Python imports (signaldesk/*) and TSX imports (frontend/src/*) inferred from file tree and manual inspection.

# 系统依赖与核心流向（Dependencies）

## 1. 系统级依赖拓扑（Mermaid）

```mermaid
flowchart LR
    UI["frontend-ui (React 19 + ECharts 6)"] -->|"REST + WS /api/stream"| WEB["web-runtime (app.py / lan.py)"]
    AGENT["External Local Agent (HTTP 127.0.0.1)"] -->|"POST /api/backtest/workbench/action"| WEB
    WEB --> MON["monitor-data (Monitor / service.py)"]
    MON --> QUANT["quant-research (indicators / factors / forecast / macro)"]
    MON --> BT["backtest-studio (execution / backtest / script_runner / factor_eval)"]
    MON --> AN["agent-notify (agent_bridge / codex_bridge / notifications)"]
    BT --> QUANT
    BT -->|"isolated subprocess + audithook"| WORKER["_script_worker.py"]
    MON -->|"read-only"| EXT["LongPort / EastMoney / Tencent / FRED / Treasury"]
```

## 2. 策略工作台与 Agent 实时联动时序（inferred from manual inspection）

```mermaid
sequenceDiagram
    participant Agent as 本机 Agent / 浏览器
    participant App as app.py (FastAPI)
    participant Mon as Monitor (service.py)
    participant Engine as backtest.py / script_runner.py
    participant WS as /api/stream 浏览器客户端

    Agent->>App: POST /api/backtest/workbench/action (同源 Cookie)
    App->>Mon: execute_workbench_action(req)
    Mon->>Engine: 零未来函数回测 / 子进程沙箱 / 因子体检
    Engine-->>Mon: 回测结果 + 因果体检 + 实验记录
    Mon->>Mon: workbench_revision += 1, _wake_all_sockets()
    Mon-->>WS: 推送轻量 workbench_meta (revision/actor/tab)
    WS->>App: GET /api/backtest/workbench
    App-->>WS: 完整状态同步渲染图表与状态条
```

## 3. 核心数据契约枢纽（AST-backed fan-in）
- **`signaldesk/models.py`**（21 个测试模块直接引用，全后端共用）：修改字段须严格保持向后兼容默认值（`StrictModel(extra="forbid")`）。
- **`signaldesk/service.py` ↔ `frontend/src/types.ts`**（90 天共变 26 次，耦合度 `0.90`）：任何 `/api/dashboard`、`/api/settings`、`/api/backtest/*` 字段变更均需双端同步。
- **`signaldesk/app.py` ↔ `signaldesk/service.py`**（90 天共变 20 次，耦合度 `0.87`）：路由层保持薄封装，业务逻辑归 `Monitor`。
- **关键分层边界（零逆向依赖）**：
  - `quant-research` 与 `backtest-studio` 绝不反向导入 `app.py` 或 `service.py`；
  - `_script_worker.py` 为独立标准库+科学计算子进程入口，绝不导入 `Vault`、`Store` 或网络模块。
