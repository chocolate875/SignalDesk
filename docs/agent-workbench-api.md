# 策略与回测工作台 · 本机 Agent 操控接口使用指南

本文档面向本地运行的 AI Agent（如 Antigravity、Codex、Claude Code 或自定义 Python 脚本），说明如何通过本地 HTTP+JSON 接口直接操控 SignalDesk 的「**策略与回测**」工作台，并将每一步操作**实时同步展示到用户打开的浏览器界面**。

---

## 1. 工作原理与安全边界

- **实时联动**：每次调用动作接口后，后端执行严格因果计算并递增工作台版本号（`workbench_meta.revision`），同时按动作类型设置 `workbench_meta.target_view`（`"builtin"` 策略回测 或 `"scripts"` 脚本回测），通过 WebSocket（`/api/stream`）即时唤醒本机已打开的浏览器：
  - 若 `navigate_to_backtest` 为 `true`（默认），浏览器自动跳转至 `#/backtest/builtin`（「策略回测」）或 `#/backtest/scripts`（「脚本回测」），两页状态物理隔离互不串态；
  - 对应工作台的标的/策略/脚本/时间区间与右侧收益曲线、K 线复盘、多起点矩阵、PK 队列、因子体检或实验账本全量同步更新；
  - 工作台顶部实时显示「**Agent 操控状态条**」与可展开的历史操作时间线（最近 20 条）。
- **本机隔离（LAN 403）**：所有工作台操控端点仅允许 `127.0.0.1` / `localhost` 本机同源访问，局域网只读客户端一律返回 `403`，且 `_for_lan` 会自动剥离 `workbench_meta`。
- **零实盘污染 & 零交易权限**：全部操作仅作用于模拟回测与本地模拟组合（`strategy_portfolios`），绝不读取/修改券商持仓、远端自选列表或执行任何下单行为。

---

## 2. 端点一览

默认服务地址为 `http://127.0.0.1:8765`（若启动时指定了 `--port`，请替换为对应端口）。

| 方法与路径 | 用途 |
|---|---|
| `GET /api/bootstrap` | **鉴权前置**：获取本机 `signaldesk_session` Cookie（所有后续请求需携带该 Cookie） |
| `GET /api/backtest/workbench/schema` | 自描述接口清单：返回全部 13 类动作名、10 套内置策略 ID、增强开关、费率/滑点选项与调用示例 |
| `GET /api/backtest/workbench` | 读取当前工作台完整状态（`config`、最新单次回测、多起点矩阵、PK 队列、因子体检、实验账本与操作记录） |
| `POST /api/backtest/workbench/action` | **核心动作 URL**：执行操控动作并实时推送到浏览器页面 |
| `POST /api/backtest/workbench/clear-log` | 清空页面顶部 Agent 操作时间线 |
| `GET /api/backtest/strategies` | （只读辅助）获取 10 套内置策略说明与 7 项学术/宏观增强层定义 |
| `GET /api/backtest/scripts` | 列出本机 `strategies/*.py` 脚本文件与 3 套内置起步模板（LAN `403`） |
| `GET / POST / DELETE /api/backtest/scripts/{filename}` | 读取、保存（`POST /api/backtest/scripts`）或删除本地 `.py` 策略脚本（LAN `403`） |
| `POST /api/backtest/run-python` | 在三层隔离沙箱中直接运行本地 `.py` 脚本或内联代码并落盘实验账本（LAN `403`） |
| `POST /api/backtest/check-causality` | 对 Python 策略脚本执行尾部截断/暴涨/暴跌零未来函数体检（LAN `403`） |
| `POST /api/backtest/factor-audit` | 执行 16 项现役/经典因子横截面因果体检与分板块 RankIC / Top-20% 板块集中度（HHI）归因（LAN `403`） |
| `GET / DELETE /api/backtest/experiments` & `POST /api/backtest/experiments/compare` | 查询、删除本地研究实验账本或一键拉取 2–4 条实验进行同屏 PK 对比（LAN `403`） |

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

# 2. 运行多起点多周期回测矩阵（波浪回踩策略）
curl -s --noproxy 127.0.0.1 -b sd.cookie \
  -X POST "http://127.0.0.1:8765/api/backtest/workbench/action" \
  -H "Content-Type: application/json" \
  -d '{
    "action": "run_horizons",
    "actor": "Agent",
    "note": "验证波浪回踩在核心科技股上的 12 个月多起点稳健性",
    "symbols": ["NVDA.US", "AAPL.US", "MSFT.US"],
    "strategy_id": "wave_pullback",
    "horizon_months": 12,
    "horizon_window_mode": "rolling",
    "cost_bps": 10
  }'
```

---

## 4. 支持的 13 类动作（`action`）

每次请求携带的配置字段会自动**增量合并**到当前工作台配置中，未提供的字段沿用上一次配置。

| `action` | 作用 | 页面实时联动效果 |
|---|---|---|
| `configure` | 更新标的、策略、参数、时间区间、资金/费率/滑点或增强开关（不立刻重跑） | 左侧配置栏立即同步，顶部弹出状态条 |
| `run_backtest` | 应用配置并执行零未来函数内置策略单次回测 | 更新 4 张成绩单、收益/权重堆叠图与 K 线复盘；未指定 `active_tab` 时自动切回 `curve` |
| `run_horizons` | 应用配置并执行多起点多周期回测矩阵（支持内置策略与 Python 脚本） | 自动切换至「多起点回测（`horizons`）」并直接渲染矩阵 |
| `add_to_compare` | 将当前配置加入多方案 PK 队列（最多保留 4 套） | 满 2 套自动计算同屏对比并切换至「多方案 PK（`compare`）」 |
| `clear_compare` | 清空多方案 PK 队列 | 清空 PK 列表；若当前在 `compare` 页签则切回 `curve` |
| `switch_tab` | 切换右侧分析页签；若 `active_tab="replay"` 且指定 `include_replay_symbol` 会同步切换复盘标的 | 右侧画布即时切换到目标页签 |
| `save_portfolio` | 将当前配置保存为本地模拟策略组合 | 刷新顶栏「已保存组合」下拉菜单（严格不触碰实盘自选） |
| `load_portfolio` | 按 `portfolio_id` 加载已保存的模拟策略组合 | 左侧配置栏立即载入该组合的标的与分股策略 |
| `list_scripts` | 列出本机 `strategies/*.py` 策略脚本与内置模板 | 返回脚本清单并更新顶部状态条 |
| `run_python_script` | 在子进程沙箱中运行 `script_file` 或 `script_code`（支持自动因果体检与实验账本记录） | 左侧切至 Python 脚本模式，右侧刷新收益/资金/堆叠权重与自定义 `plot_series` 曲线 |
| `check_causality` | 对指定 Python 脚本执行尾部截断/暴涨 10 倍/暴跌 90% 未来函数体检 | 返回 `passed` / 首次偏移日期与标的，并在前端展示绿/红灯徽章 |
| `run_factor_audit` | 对标的池运行 16 因子横截面体检与分板块 RankIC / HHI 集中度诊断 | 自动切至「因子体检（`factors`）」页签并实时渲染表格与图表 |
| `compare_experiments` | 传入 `experiment_ids`（2–4 条）从实验账本拉起多轮迭代同屏 PK | 自动切至「多方案 PK（`compare`）」或刷新实验账本对比视图 |

---

## 5. 请求字段完整参考（`POST /api/backtest/workbench/action`）

严格采用 `StrictModel(extra="forbid")`，传入未定义字段会返回 HTTP `422`。

### 5.1 通用控制字段

| 字段 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `action` | `string`（必填） | — | 见第 4 节 13 类动作之一 |
| `actor` | `string` | `"Agent"` | 操作者名称（1–40 字符），会作为标签显示在界面状态条与时间线 |
| `note` | `string` | `""` | 本次操作意图说明（最多 240 字符），直接显示在状态条第二行 |
| `navigate_to_backtest` | `bool` | `true` | 是否自动将浏览器切至「策略与回测（`#/backtest`）」；设为 `false` 仅静默同步数据不强制跳页 |

### 5.2 标的与策略配置字段（均可选，传入即覆写）

| 字段 | 类型 | 可选值 / 约束 | 说明 |
|---|---|---|---|
| `symbols` | `string[]` | 最多 24 只，如 `["NVDA.US", "AAPL.US"]` | 简写传入标的列表，自动设为等权（美股可简写 `"NVDA"`，后端自动规范化为 `"NVDA.US"`） |
| `items` | `object[]` | 最多 20 只 | 精细组合项：`{symbol, weight, strategy_id?, strategy_version?, effective_start_date?, effective_end_date?}`；优先级高于 `symbols`，支持按标的分配不同策略 |
| `strategy_id` | `string` | 见下方列表 | 切换策略且未显式传 `strategy_params` 时自动重置为该策略默认参数 |
| `strategy_params` | `object` | `dict[str, number \| bool]` | 内置策略参数覆写（如 `{"channel_buy_pct": 30, "atr_stop_mult": 2.5}`） |
| `overlays` | `object` | 7 个布尔开关（默认全 `false`） | `residual_mom_positive`、`avoid_fip_jump`、`avoid_max5_lottery`、`avoid_tug_of_war`、`vol_target_sizing`、`atr_trailing_stop`、`macro_headwind_defense` |
| `weight_mode` | `string` | `"equal"` / `"custom"` / `"inv_vol"` | 组合配权方式 |
| `rebalance` | `string` | `"none"` / `"monthly"` / `"quarterly"` | 再平衡周期 |
| `cost_bps` | `number` | `0.0` – `100.0`（默认 `10.0`） | 单边交易费率（基点，用于 `fixed_bps` 模式） |
| `initial_capital` | `number` | `100` – `1e10`（默认 `100000`） | 真实初始资金量 |
| `fee_model` | `string` | `"fixed_bps"` / `"us_tiered"` / `"hk_tiered"` / `"cn_a_share"` / `"auto"` / `"custom"` | 市场阶梯费率模板 |
| `share_rounding` | `string` | `"fractional"` / `"whole"` / `"lot"` | 股数取整方式（碎股 / 整股 / 港A股整手） |
| `slippage_model` | `string` | `"none"` / `"fixed_bps"` / `"amihud"` | 滑点与流动性冲击模型 |
| `slippage_bps` | `number` | `0.0` – `100.0`（默认 `0.0`） | 固定滑点（基点） |
| `use_dtb3_rf` | `bool` | `false` | 是否使用 FRED `DTB3` 3 个月美债实际无风险利率计算 Sharpe/Sortino/CAPM |
| `cash_interest_dtb3` | `bool` | `false` | 闲置现金是否按 `DTB3` 计息（默认关闭保持纯价格对照） |
| `benchmark` | `string` | `"SPY.US"` / `"QQQ.US"` / `"60_40"` | 参照基准 |
| `start_date` / `end_date` | `string \| null` | `YYYY-MM-DD`，且 `start_date < end_date` | 自定义回测起止区间；传 `null` 表示恢复全部可用样本 |
| `include_replay_symbol` | `string` | 如 `"NVDA.US"` | K 线买卖复盘展示的标的 |
| `compute_robustness` | `bool` | `false` | 是否同时计算关键参数 ±20% 稳健性敏感度 |
| `active_tab` | `string` | `"curve"` / `"replay"` / `"horizons"` / `"compare"` / `"factors"` / `"experiments"` / `"report"` | 右侧分析画布目标页签 |
| `horizon_months` | `int` | `0`（完整样本）或 `3 / 6 / 12 / 24 / 36 / 60 / 120` | 多起点回测评价期限（个月） |
| `horizon_window_mode` | `string` | `"rolling"` / `"disjoint"` | 多起点窗口切分方式（逐月滚动 / 首月锚定不重叠） |
| `min_warmup_bars` | `int` | `60` – `504`（默认 `252`） | 多起点回测最小前置预热交易日数 |
| `script_file` / `script_code` | `string` | 如 `"dual_momentum_rotation.py"` 或 Python 源码 | `run_python_script` / `check_causality` / `run_horizons` 使用的本地脚本或内联代码 |
| `hypothesis` | `string` | 最多 400 字符 | 本轮 Python 策略迭代的研究假设（记入实验账本） |
| `run_causality_gate` | `bool` | `true` | `run_python_script` 运行前是否自动执行尾部篡改零未来函数体检 |
| `experiment_ids` | `string[]` | 2–4 个实验 ID | `compare_experiments` 指定的实验账本 ID 列表 |
| `portfolio_id` / `name` / `description` | `string` | — | 用于 `save_portfolio` / `load_portfolio` 或给 `add_to_compare` / `run_backtest` 命名 |

#### 内置 `strategy_id` 列表（10 套）

- `wave_pullback`（波浪顺势 · 通道回踩）
- `level_band`（点位区间 · 支撑低吸压力止盈）
- `wave_breakout`（主升突破 · 波浪前高 + 移动止损）
- `fusion_score`（融合评分 · SignalDesk 全维择时）
- `ma200_trend`（经典防守 · 年线牛熊切换）
- `rsi_bb_pullback`（超跌反弹 · 强趋势回调低吸）
- `cross_section_rotation`（多股轮动 · 横截面动量/低波排序，可选双动量过滤）
- `macd_cross`（经典对照 · MACD 趋势交叉）
- `donchian_20_10`（经典对照 · 唐奇安 20/10 突破）
- `buy_and_hold`（一直拿着不动 · 买入持有）

#### 本地自由 Python 策略脚本协议（`strategies/*.py`）

- 默认脚本目录位于**项目根目录 `strategies/*.py`**（已被 `.gitignore` 忽略，不入 Git），也可在「设置 → 运行方式 → Python 策略脚本目录」或通过 `SIGNALDESK_STRATEGIES_DIR` 自定义任意本地目录（使用 `SIGNALDESK_DATA_DIR` 隔离运行时自动隔离在 `<data_dir>/strategies/`）；Agent 可先调用 `GET /api/backtest/scripts` 获取当前生效绝对路径 `directory`，然后通过 `POST /api/backtest/scripts` 写入或直接编辑目录内 `.py` 文件并用 `run_python_script` 运行。
- 可定义 `UNIVERSE = [...]`、`WARMUP_BARS = 126`、可选 `compute_indicators(data)` 及必需 `on_bar(ctx)`：`ctx` 为物理切片后的只读 `BarContext`（仅含 `<= T` 数据），返回 `None`（保持当前仓位自然漂移）、`{symbol: target_weight}` 或 `{"weights": {...}, "reasons": {...}, "plot_series": {...}}`。
- 安全与因果红线：在剥离凭据与 API Key 环境变量 + AST 白名单 + CPython `sys.addaudithook` 的独立子进程沙箱中执行，默认自动执行尾部篡改零未来函数体检。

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

    # 方案 1：波浪回踩
    c.post("/api/backtest/workbench/action", json={
        "action": "add_to_compare",
        "actor": "Agent",
        "name": "波浪回踩",
        "symbols": ["NVDA.US"],
        "strategy_id": "wave_pullback",
    })

    # 方案 2：年线牛熊切换（加入第 2 套后页面自动切至「多方案 PK」同屏画图）
    r = c.post("/api/backtest/workbench/action", json={
        "action": "add_to_compare",
        "actor": "Agent",
        "note": "对比波浪回踩与 MA200 在 NVDA 上的收益和回撤",
        "name": "MA200 防守",
        "symbols": ["NVDA.US"],
        "strategy_id": "ma200_trend",
    })
    print(r.json()["action_record"]["summary"])
```

### 6.3 Agent 迭代研究闭环示例：写 `.py` 策略 → 未来函数体检 → 真实资金回测 → 因子体检

```python
import httpx

CODE = """
UNIVERSE = ["NVDA.US", "AAPL.US", "MSFT.US"]
WARMUP_BARS = 60

def on_bar(ctx):
    if ctx.day_index % 21 != 0:
        return None  # 非调仓日保持自然仓位漂移
    scores = {}
    for sym in ctx.universe:
        c = ctx.close(sym)
        if len(c) >= 60 and c.iloc[-1] > c.iloc[-60]:
            scores[sym] = float(c.iloc[-1] / c.iloc[-60] - 1.0)
    top = sorted(scores, key=scores.get, reverse=True)[:2]
    return {s: 0.5 for s in top}
"""

with httpx.Client(base_url="http://127.0.0.1:8765", timeout=90, trust_env=False) as c:
    c.get("/api/bootstrap").raise_for_status()

    # 1. 保存本地策略文件（默认 <项目目录>/strategies/demo_mom.py，可在设置中自定义）
    c.post("/api/backtest/scripts", json={"filename": "demo_mom.py", "code": CODE}).raise_for_status()

    # 2. 先做尾部篡改零未来函数体检
    chk = c.post("/api/backtest/workbench/action", json={
        "action": "check_causality",
        "actor": "Antigravity",
        "script_file": "demo_mom.py",
        "symbols": ["NVDA.US", "AAPL.US", "MSFT.US"],
    }).json()
    assert chk["result"]["passed"], chk["result"]

    # 3. 按真实资金 $100,000 + 美股阶梯费率 + DTB3 运行并自动记入实验账本
    run = c.post("/api/backtest/workbench/action", json={
        "action": "run_python_script",
        "actor": "Antigravity",
        "note": "验证 60 日动量月度 Top2 轮动（美股真实费率 + 整股取整）",
        "script_file": "demo_mom.py",
        "hypothesis": "60日动量月度Top2在核心科技池降低回撤",
        "symbols": ["NVDA.US", "AAPL.US", "MSFT.US"],
        "initial_capital": 100000,
        "fee_model": "us_tiered",
        "share_rounding": "whole",
        "use_dtb3_rf": True,
    }).json()
    print("实验摘要:", run["action_record"]["summary"])

    # 4. 顺手跑 16 因子板块集中度体检并同步切至「因子体检」页签
    fa = c.post("/api/backtest/workbench/action", json={
        "action": "run_factor_audit",
        "actor": "Antigravity",
        "symbols": ["NVDA.US", "AAPL.US", "MSFT.US", "SPY.US", "QQQ.US"],
    }).json()
    print("因子体检:", fa["action_record"]["summary"])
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
> 2. 读取 `GET /api/backtest/workbench/schema` 与 `GET /api/backtest/strategies` 了解 13 类动作、10 套内置策略、7 项增强层、本地 Python 脚本沙箱与真实资金/费率参数；
> 3. 向 `POST /api/backtest/workbench/action` 发送动作（填写清晰的 `actor` 和 `note`），页面会自动同步刷新收益/权重堆叠图、因子体检、实验账本与操作时间线。详细字段见仓库 `docs/agent-workbench-api.md`。
