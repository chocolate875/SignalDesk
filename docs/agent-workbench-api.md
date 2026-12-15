# 策略与回测工作台 · 本机 Agent 操控接口使用指南

本文档面向本地运行的 AI Agent（如 Antigravity、Codex、Claude Code 或自定义 Python 脚本），说明如何通过本地 HTTP+JSON 接口直接操控 SignalDesk 的「**策略与回测**」工作台，并将每一步操作**实时同步展示到用户打开的浏览器界面**。

---

## 1. 工作原理与安全边界

- **实时联动**：每次调用动作接口后，后端执行严格因果计算并递增工作台版本号（`workbench_meta.revision`），通过 WebSocket（`/api/stream`）即时唤醒本机已打开的浏览器：
  - 若 `navigate_to_backtest` 为 `true`（默认），浏览器即使停留在「看盘与指标」也会自动跳转至 `#/backtest`；
  - 左侧标的/策略/脚本/时间区间与右侧收益曲线、K 线复盘、多起点矩阵、PK 队列全量同步更新；
  - 工作台顶部实时显示「**Agent 操控状态条**」与可展开的历史操作时间线（最近 20 条）。
- **本机隔离（LAN 403）**：所有工作台操控端点仅允许 `127.0.0.1` / `localhost` 本机同源访问，局域网只读客户端一律返回 `403`，且 `_for_lan` 会自动剥离 `workbench_meta`。
- **零实盘污染 & 零交易权限**：全部操作仅作用于模拟回测与本地模拟组合（`strategy_portfolios`），绝不读取/修改券商持仓、远端自选列表或执行任何下单行为。

---

## 2. 端点一览

默认服务地址为 `http://127.0.0.1:8765`（若启动时指定了 `--port`，请替换为对应端口）。

| 方法与路径 | 用途 |
|---|---|
| `GET /api/bootstrap` | **鉴权前置**：获取本机 `signaldesk_session` Cookie（所有后续请求需携带该 Cookie） |
| `GET /api/backtest/workbench/schema` | 自描述接口清单：返回全部动作名、内置策略 ID、增强开关、因子/函数数量与调用示例 |
| `GET /api/backtest/workbench` | 读取当前工作台完整状态（`config`、最新单次回测、多起点矩阵、脚本校验、PK 队列与操作记录） |
| `POST /api/backtest/workbench/action` | **核心动作 URL**：执行操控动作并实时推送到浏览器页面 |
| `POST /api/backtest/workbench/clear-log` | 清空页面顶部 Agent 操作时间线 |
| `GET /api/backtest/strategies` | （只读辅助）获取内置策略说明、67 个开放因果因子与 13 个因果函数完整字典 |

---

## 3. 快速开始

### 3.1 Python 示例（推荐，内置 `trust_env=False` 避免本机代理干扰 `127.0.0.1`）

```python
import httpx

BASE = "http://127.0.0.1:8765"

with httpx.Client(base_url=BASE, timeout=60, trust_env=False) as client:
    # 第 1 步：获取本机会话 Cookie
    client.get("/api/bootstrap").raise_for_status()

    # 第 2 步：发送动作（例：回测 NVDA 波浪回踩，并自动切到「K 线买卖复盘」）
    resp = client.post(
        "/api/backtest/workbench/action",
        json={
            "action": "run_backtest",
            "actor": "Antigravity",
            "note": "回测 NVDA 波浪回踩并查看历史买卖点",
            "symbols": ["NVDA.US"],
            "strategy_id": "wave_pullback",
            "start_date": "2024-01-01",
            "active_tab": "replay",
        },
    )
    resp.raise_for_status()
    data = resp.json()
    print("动作记录:", data["action_record"])
    print("核心指标:", data["result"]["headline"])
```

### 3.2 `curl` 示例（Windows PowerShell / Bash）

```bash
# 1. 获取本机会话 Cookie（--noproxy 防止系统代理拦截 127.0.0.1）
curl -s --noproxy 127.0.0.1 -c sd.cookie "http://127.0.0.1:8765/api/bootstrap" > /dev/null

# 2. 运行多起点多周期回测矩阵（自定义脚本：通道回归 30/70）
curl -s --noproxy 127.0.0.1 -b sd.cookie \
  -X POST "http://127.0.0.1:8765/api/backtest/workbench/action" \
  -H "Content-Type: application/json" \
  -d '{
    "action": "run_horizons",
    "actor": "Agent",
    "note": "验证通道 30/70 在核心科技股上的 12 个月多起点稳健性",
    "symbols": ["NVDA.US", "AAPL.US", "MSFT.US"],
    "strategy_id": "custom_script",
    "custom_script": {
      "buy_expr": "channel_pos_pct <= 30",
      "sell_expr": "channel_pos_pct >= 70",
      "stop_expr": ""
    },
    "horizon_months": 12,
    "horizon_window_mode": "rolling",
    "cost_bps": 10
  }'
```

---

## 4. 支持的 9 类动作（`action`）

每次请求携带的配置字段会自动**增量合并**到当前工作台配置中，未提供的字段沿用上一次配置。

| `action` | 作用 | 页面实时联动效果 |
|---|---|---|
| `configure` | 更新标的、策略、参数、脚本、时间区间、费率或增强开关（不立刻重跑） | 左侧配置栏立即同步，顶部弹出状态条 |
| `validate_script` | AST 校验 `custom_script` 安全性与引用因子 | 脚本编辑器同步表达式，并在校验区显示通过/报错原因 |
| `run_backtest` | 应用配置并执行零未来函数单次回测 | 更新 4 张成绩单、收益曲线与 K 线复盘；若未指定 `active_tab` 且当前在 `horizons`/`compare`，自动切回 `curve` |
| `run_horizons` | 应用配置并执行多起点多周期回测矩阵 | 自动切换至「多起点回测（`horizons`）」并直接渲染矩阵（前端不会重复发请求） |
| `add_to_compare` | 将当前配置加入多方案 PK 队列（最多保留 4 套） | 满 2 套自动计算同屏对比并切换至「多方案 PK（`compare`）」 |
| `clear_compare` | 清空多方案 PK 队列 | 清空 PK 列表；若当前在 `compare` 页签则切回 `curve` |
| `switch_tab` | 切换右侧分析页签；若 `active_tab="replay"` 且指定 `include_replay_symbol` 会同步切换复盘标的 | 右侧画布即时切换到目标页签 |
| `save_portfolio` | 将当前配置保存为本地模拟策略组合 | 刷新顶栏「已保存组合」下拉菜单（严格不触碰实盘自选） |
| `load_portfolio` | 按 `portfolio_id` 加载已保存的模拟策略组合 | 左侧配置栏立即载入该组合的标的、策略与脚本 |

---

## 5. 请求字段完整参考（`POST /api/backtest/workbench/action`）

严格采用 `StrictModel(extra="forbid")`，传入未定义字段会返回 HTTP `422`。

### 5.1 通用控制字段

| 字段 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `action` | `string`（必填） | — | 见第 4 节 9 类动作之一 |
| `actor` | `string` | `"Agent"` | 操作者名称（1–40 字符），会作为标签显示在界面状态条与时间线 |
| `note` | `string` | `""` | 本次操作意图说明（最多 240 字符），直接显示在状态条第二行 |
| `navigate_to_backtest` | `bool` | `true` | 是否自动将浏览器切至「策略与回测（`#/backtest`）」；设为 `false` 仅静默同步数据不强制跳页 |

### 5.2 标的、策略与脚本配置字段（均可选，传入即覆写）

| 字段 | 类型 | 可选值 / 约束 | 说明 |
|---|---|---|---|
| `symbols` | `string[]` | 最多 24 只，如 `["NVDA.US", "AAPL.US"]` | 简写传入标的列表，自动设为等权（美股可简写 `"NVDA"`，后端自动规范化为 `"NVDA.US"`） |
| `items` | `object[]` | 最多 20 只 | 精细组合项：`{symbol, weight, strategy_id?, strategy_version?, effective_start_date?, effective_end_date?}`；优先级高于 `symbols` |
| `strategy_id` | `string` | 见下方列表 | 切换策略且未显式传 `strategy_params` 时自动重置为该策略默认参数 |
| `strategy_params` | `object` | `dict[str, number \| bool]` | 内置策略参数覆写（如 `{"channel_buy_pct": 30, "atr_stop_mult": 2.5}`） |
| `custom_script` | `object` | `{buy_expr, sell_expr, stop_expr?}` | 因果 AST 策略脚本；传入时若未指定 `strategy_id` 会自动切为 `"custom_script"` |
| `overlays` | `object` | 7 个布尔开关（默认全 `false`） | `residual_mom_positive`、`avoid_fip_jump`、`avoid_max5_lottery`、`avoid_tug_of_war`、`vol_target_sizing`、`atr_trailing_stop`、`macro_headwind_defense` |
| `weight_mode` | `string` | `"equal"` / `"custom"` / `"inv_vol"` | 组合配权方式 |
| `rebalance` | `string` | `"none"` / `"monthly"` / `"quarterly"` | 再平衡周期 |
| `cost_bps` | `number` | `0.0` – `100.0`（默认 `10.0`） | 单边交易费率（基点） |
| `benchmark` | `string` | `"SPY.US"` / `"QQQ.US"` / `"60_40"` | 参照基准 |
| `start_date` / `end_date` | `string \| null` | `YYYY-MM-DD`，且 `start_date < end_date` | 自定义回测起止区间；传 `null` 表示恢复全部可用样本 |
| `include_replay_symbol` | `string` | 如 `"NVDA.US"` | K 线买卖复盘展示的标的 |
| `compute_robustness` | `bool` | `false` | 是否同时计算关键参数 ±20% 稳健性敏感度 |
| `active_tab` | `string` | `"curve"` / `"replay"` / `"horizons"` / `"compare"` / `"report"` | 右侧分析画布目标页签 |
| `horizon_months` | `int` | `0`（完整样本）或 `3 / 6 / 12 / 24 / 36 / 60 / 120` | 多起点回测评价期限（个月） |
| `horizon_window_mode` | `string` | `"rolling"` / `"disjoint"` | 多起点窗口切分方式（逐月滚动 / 首月锚定不重叠） |
| `min_warmup_bars` | `int` | `60` – `504`（默认 `252`） | 多起点回测最小前置预热交易日数 |
| `portfolio_id` / `name` / `description` | `string` | — | 用于 `save_portfolio` / `load_portfolio` 或给 `add_to_compare` / `run_backtest` 命名 |

#### 内置 `strategy_id` 列表

- `wave_pullback`（波浪顺势 · 通道回踩）
- `level_band`（点位区间 · 支撑低吸压力止盈）
- `wave_breakout`（主升突破 · 波浪前高 + 移动止损）
- `fusion_score`（融合评分 · SignalDesk 全维择时）
- `ma200_trend`（经典防守 · 年线牛熊切换）
- `rsi_bb_pullback`（超跌反弹 · 强趋势回调低吸）
- `macd_cross`（经典对照 · MACD 趋势交叉）
- `donchian_20_10`（经典对照 · 唐奇安 20/10 突破）
- `buy_and_hold`（一直拿着不动 · 买入持有）
- `custom_script`（自定义因果因子脚本）

---

## 6. 响应结构与常用场景模板

### 6.1 标准响应结构

```json
{
  "ok": true,
  "revision": 2,
  "action_record": {
    "id": "wb-2",
    "revision": 2,
    "timestamp": "2026-12-15T09:32:54.510123+00:00",
    "actor": "Codex",
    "action": "run_horizons",
    "status": "ok",
    "summary": "完成多起点回测（12个月滚动 · NVDA、AAPL、MSFT）：双达标 4/72",
    "tab": "horizons",
    "duration_ms": 452,
    "note": "验证通道 30/70 多起点稳健性"
  },
  "workbench_meta": {
    "revision": 2,
    "last_actor": "Codex",
    "last_action": "run_horizons",
    "active_tab": "horizons",
    "navigate_requested": true
  },
  "result": { "... 对应动作的完整结果 ..." }
}
```

### 6.2 常见多步编排示例：两套策略同屏 PK

```python
import httpx

with httpx.Client(base_url="http://127.0.0.1:8765", timeout=60, trust_env=False) as c:
    c.get("/api/bootstrap").raise_for_status()

    # 先清空旧 PK 队列
    c.post("/api/backtest/workbench/action", json={"action": "clear_compare", "actor": "Agent"})

    # 方案 1：通道回归 30/70
    c.post("/api/backtest/workbench/action", json={
        "action": "add_to_compare",
        "actor": "Agent",
        "name": "通道回归 30/70",
        "symbols": ["NVDA.US"],
        "strategy_id": "custom_script",
        "custom_script": {"buy_expr": "channel_pos_pct <= 30", "sell_expr": "channel_pos_pct >= 70", "stop_expr": ""},
    })

    # 方案 2：年线牛熊切换（加入第 2 套后页面自动切至「多方案 PK」同屏画图）
    r = c.post("/api/backtest/workbench/action", json={
        "action": "add_to_compare",
        "actor": "Agent",
        "note": "对比通道回归与 MA200 在 NVDA 上的收益和回撤",
        "name": "MA200 防守",
        "symbols": ["NVDA.US"],
        "strategy_id": "ma200_trend",
    })
    print(r.json()["action_record"]["summary"])
```

---

## 7. 常见错误排查

| 状态码 | 常见原因与解决办法 |
|---|---|
| `400 Bad Request` | 本机开启了系统代理（如 Clash/V2Ray）拦截了 `127.0.0.1`。Python 中请传 `httpx.Client(..., trust_env=False)`，`curl` 请加 `--noproxy 127.0.0.1`。 |
| `401 Unauthorized` | 尚未获取或未携带 `signaldesk_session` Cookie。请用同一个 Session/CookieJar 先调用一次 `GET /api/bootstrap`。 |
| `403 Forbidden` | 通过局域网 IP（如 `192.168.x.x`）或跨源 `Origin` 访问了本机专用接口。请仅从主机本机 `127.0.0.1` 调用且不要附带跨站 `Origin` 请求头。 |
| `422 Unprocessable Entity` | 请求体包含未知字段（如把 `horizon_window_mode` 误写为 `window_mode`），或 `start_date >= end_date`、非法 `horizon_months`。可先调 `GET /api/backtest/workbench/schema` 核对字段名。 |

---

## 8. 附：可直接交给外部 Agent 的简短指令模板

如果你想让任意本机编程 Agent 自动帮你操控 SignalDesk 策略与回测界面，可以直接把下面这段话发给它：

> 你可以通过本机 SignalDesk 工作台接口直接操作「策略与回测」页面并实时展示结果（默认地址 `http://127.0.0.1:8765`，仅限本机访问，Python 请使用 `httpx.Client(trust_env=False)`）：
> 1. 先 `GET /api/bootstrap` 获取会话 Cookie；
> 2. 读取 `GET /api/backtest/workbench/schema` 与 `GET /api/backtest/strategies` 了解所有动作、策略与 67 个开放因果因子；
> 3. 向 `POST /api/backtest/workbench/action` 发送动作（填写清晰的 `actor` 和 `note`），页面会自动同步刷新图表与操作时间线。详细字段见仓库 `docs/agent-workbench-api.md`。
