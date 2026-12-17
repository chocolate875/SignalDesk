# 本机 Agent 脱敏接口与策略工作台使用指南（`agent-api-1.1.0` / `v1.7.4`）

本文档面向本机运行的外部 AI Agent（如 Antigravity、Codex、Claude Code 或自定义 Python 脚本），说明如何通过 `127.0.0.1` 独立脱敏会话读取实盘行情/指标/宏观数据、编写并验证 Python 策略脚本，以及实时操控 SignalDesk「策略与回测」工作台并同步展示到浏览器。

---

## v1.7.4 开发版的回测约束

- 通过工作台发起单次或矩阵回测时，`capital_currency` 默认 `USD`。港股和沪深 A 股分别指定 `HKD` 和 `CNY`。混币、币种错配或 `session_mode="extended_24h"` 会返回 `available=false` 和原因。仅支持常规盘日线。
- 同一计算最多执行一次，重复订阅共享结果。后台最多受理 32 个活跃任务，最多并行计算 4 项，脚本和独立因果检查共用 2 个沙箱槽位。任务列表按 `offset`、`limit` 分页返回最近 25 条完成历史，每页附上全部运行任务。取消时先显示“取消中”，最后一位订阅者退出后回收工作进程。
- 在具有脚本运行权限的入口，`save_experiment=true` 命中缓存时仍能归档。同一计算、脚本文件、发起人和假设重复提交会复用实验 ID。直接调用脚本运行接口时可用不同的 `experiment_key` 显式另存。
- 因果检查使用评价窗口内的多个截点与尾部量价扰动。请同时读取 `checked`、`passed`、`first_diff` 与 `limitations`，样本不足时无法验证。

### 工作台同步与冲突处理

1. 用独立客户端获取 Agent Cookie，再读 `GET /api/backtest/workbench/schema`。13 个动作各自列出 `fields`、`required` 和目标页。双页动作在脚本页使用 `script_fields`。完整枚举与范围见 `request`，初始值见 `execution_defaults` 和 `matrix_defaults`。基点为万分之一，`qty_step` 单位为股，嵌套费率的单位和上限见 `custom_fee_fields`。
2. 内置和脚本页各有一份配置。未指定脚本来源的 `run_horizons` 默认使用内置页。续跑上一份脚本时传 `target_view="scripts"`。重新传入 `script_file` 或 `script_code` 会重置脚本覆盖，两者只能选一个。只改基点可单传 `cost_bps`，恢复跟随可在脚本页传 `cost_bps=null`。运行结果中的 `effective_config` 与 `config_sources` 分别记录生效值与来源。
3. 读取 `GET /api/backtest/workbench` 的 `revision`，可在下一次提交时传 `expected_revision`。每次新操作选择独立的 `request_id`，最多 80 个字母、数字、下划线或连字符。原样重试复用同一结果。编号冲突、版本已变化或并发超过 16 个返回 HTTP 409。字段校验失败返回 422，动作不适用的字段返回 400，均检查 `detail`。HTTP 200 仍应检查 `ok`、`stale` 和 `result.reason`。
4. 运行期间浏览器从 WebSocket 的 `workbench_meta.pending` 获取来源和目标。完成时，仅最新且版本仍匹配的操作可更新当前配置。过期结果标记 `stale=true`，按 `GET /api/backtest/workbench?request_id=...` 查原响应。最近 20 次完成的操作保留在服务进程内，移出或重启后返回 404。该机制不撤销已写入的实验。
5. `navigate_to_backtest=false` 允许更新目标页，保留当前导航。用户编辑期间，页面提供“应用最新操作并继续同步”。局域网看板不接收工作台信息。浏览器后台任务的恢复参数只对本机管理会话开放。

## 1. 鉴权与最小权限安全边界

- **独立 Agent 会话（`GET /api/agent/bootstrap`）**：
  - 仅允许本机 `127.0.0.1` / `localhost` 同源访问（局域网一律 `403`）；
  - 受「设置 → Agent 接口」总开关控制：关闭保存后立即拒绝新鉴权并作废存量 Agent Cookie；
  - 持有 Agent Cookie 时禁止访问 `/api/bootstrap` 提权为浏览器管理会话（返回 `403`）。
- **允许范围**：
  - **全量脱敏实盘只读**：`GET /api/dashboard`、`GET /api/macro`、`GET /api/stock/{symbol}`、`GET /api/stock/{symbol}/live-eval`、`GET /api/history/status`；
  - **全量策略与回测工作台**：`/api/backtest/*` 与 `/api/strategy-portfolios/*`（含单次回测、多起点矩阵、16 因子体检、本地 `.py` 策略读写、子进程沙箱运行、零未来函数体检、实验账本与实时驱动浏览器画布）。
- **硬性隔离（零隐私泄露、禁改设置、绝不下单）**：
  - 所有实盘只读响应均经 `_for_agent()` 自动剥离 `broker_quantity`、`available_quantity`、`long_quantity`、`short_quantity`、`cost_price`、`weight_percent`、`pnl_percent`、`net_assets`、`cash`、`summary.sleeve_weights`、`channels` 及账户标识；
  - 下列管理端点对 Agent 会话统一返回 **`403`**：`/api/settings`、`/api/credentials`、`/api/broker/oauth/*`、`/api/startup`、`/api/lan/*`、`/api/allocations`、`/api/watchlist/*`、`/api/favorites/*`、`/api/channels/*`、`/api/deliveries`。
  - 回测临时标的（`backtest-live-fwd-v3`）强制仅走东财/腾讯免代理公开源，绝不消耗长桥月度历史 K 线额度。

---

## 2. 端点一览

默认服务地址为 `http://127.0.0.1:8765`（若启动时指定了 `--port`，请替换为对应端口）。

| 方法与路径 | 用途 |
|---|---|
| `GET /api/agent/bootstrap` | **鉴权前置**：签发独立脱敏 `agent` 作用域 `signaldesk_session` Cookie 并返回权限与端点清单 |
| `GET /api/dashboard` | 读取脱敏自选股实时报价、日线评分、筹码/波浪/买卖评级与宏观全景 |
| `GET /api/macro` | 读取 16 条 FRED 序列、11 大 GICS 板块热力与跨资产冲击雷达 |
| `GET /api/stock/{symbol}` | 读取个股前复权 K 线、技术指标、筹码分布、波浪通道与学术因子（已脱敏） |
| `GET /api/stock/{symbol}/live-eval` | 读取盘中最新价零写库实时试算结果（已脱敏） |
| `GET /api/history/status` | 读取本月长桥历史额度治理与分层状态（零隐私） |
| `GET /api/backtest/workbench/schema` | 工作台动作契约、费率表、默认值与示例自描述 |
| `GET /api/backtest/workbench` | 读取工作台最新状态（配置、回测、多起点、PK、因子体检、实验账本） |
| `POST /api/backtest/workbench/action` | **核心动作 URL**：执行 13 类工作台操控并经 WebSocket 实时同步到浏览器 |
| `GET /api/backtest/scripts` | 列出本地 `strategies/*.py` 脚本文件、声明的 `UNIVERSE/CONFIG` 与示范模板 |
| `POST /api/backtest/scripts/cached-lookup` | 零网络、零沙箱探测当前脚本与参数是否命中本地历史持久化仿真缓存 |
| `GET / POST / DELETE /api/backtest/scripts/{filename}` | 读取、保存（`POST /api/backtest/scripts`）或删除本地 `.py` 脚本 |
| `POST /api/backtest/run-python` | 在三层隔离沙箱运行本地 `.py` 或内联脚本（未传字段自动按「脚本 `CONFIG` > 系统默认 `$5,000 / longbridge / lot`」解析） |
| `POST /api/backtest/check-causality` | 对 Python 脚本执行多点截断与尾部扰动体检 |
| `POST /api/backtest/horizons` | 运行内置策略或 Python 脚本的多起点多周期矩阵 |
| `POST /api/backtest/factor-audit` | 执行 16 项因子横截面 RankIC 与分板块集中度（HHI）归因 |
| `GET / DELETE /api/backtest/experiments` & `POST /api/backtest/experiments/compare` | 查询/删除实验账本或拉起 2–4 轮实验同屏 PK |
| `GET /api/backtest/docs/python-guide` | 离线获取 `docs/python-strategy-guide.md` 完整策略开发手册 |

---

## 3. 快速开始（已接入自动化回归测试）

### 3.1 读取脱敏实盘行情与宏观环境

```python agent-api-example:read_live
import httpx

BASE = "http://127.0.0.1:8765"

with httpx.Client(base_url=BASE, timeout=30, trust_env=False) as client:
    boot = client.get("/api/agent/bootstrap")
    boot.raise_for_status()
    assert boot.json()["scope"] == "agent"

    dash = client.get("/api/dashboard").json()
    macro = client.get("/api/macro").json()
    nvda = client.get("/api/stock/NVDA.US").json()
    print("标的数:", len(dash["stocks"]), "宏观象限:", macro["quadrant"]["label"])
    print("NVDA 最新收盘:", nvda["stock"]["quote"]["last"])
```

### 3.2 Agent 完整迭代研究闭环：编写 `.py` → 因果体检 → 沙箱运行 → 读取结果与实验账本

> 注意：`BarContext` 的实际字段为 **`ctx.index`**、**`ctx.symbols`**，而 **`ctx.close(sym)` 返回单个浮点数**（如需历史价格序列请调用 **`ctx.history(sym, window=65, cols=["close"])`**）。详细 API 见 [docs/python-strategy-guide.md](python-strategy-guide.md)。

```python agent-api-example:iterate_script
import httpx

CODE = '''"""60日动量月度 Top2 轮动（示范）"""

UNIVERSE = ["NVDA.US", "AAPL.US", "MSFT.US"]
WARMUP_BARS = 65
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
}


def on_bar(ctx):
    if ctx.index % 21 != 0:
        return None
    scores = {}
    for sym in ctx.available_symbols:
        hist = ctx.history(sym, window=65, cols=["close"])
        if len(hist) >= 60:
            c = hist["close"].to_numpy(dtype=float)
            if c[-1] > c[-60]:
                scores[sym] = float(c[-1] / c[-60] - 1.0)
    top = sorted(scores, key=scores.get, reverse=True)[:2]
    return {s: (1.0 / len(top) if s in top else 0.0) for s in ctx.symbols}
'''

with httpx.Client(base_url="http://127.0.0.1:8765", timeout=90, trust_env=False) as c:
    c.get("/api/agent/bootstrap").raise_for_status()

    # 1. 保存本地策略文件（写入 strategies/demo_mom.py）
    c.post("/api/backtest/scripts", json={"filename": "demo_mom.py", "code": CODE}).raise_for_status()

    # 2. 先做多点截断与尾部扰动体检
    chk = c.post(
        "/api/backtest/workbench/action",
        json={
            "action": "check_causality",
            "actor": "Agent",
            "script_file": "demo_mom.py",
        },
    ).json()
    assert chk["result"]["passed"], chk["result"]

    # 3. 不传资金/费率覆写时自动遵循脚本 CONFIG（或系统默认 $5,000 + 长桥费率 + 整股/整手）
    run = c.post(
        "/api/backtest/workbench/action",
        json={
            "action": "run_python_script",
            "actor": "Agent",
            "note": "验证 60 日动量月度 Top2 轮动",
            "script_file": "demo_mom.py",
            "hypothesis": "60日动量月度Top2在核心科技池控制回撤",
        },
    ).json()
    assert run["ok"] and run["result"]["available"]
    print("生效配置:", run["result"]["effective_config"])
    print("累计收益:", run["result"]["headline"]["total_return_pct"])

    # 4. 读取实验账本留痕
    exps = c.get("/api/backtest/experiments").json()
    print("累计实验数:", len(exps["experiments"]))
```

### 3.3 幂等配置与版本检查

```python agent-api-example:workbench_revision
from uuid import uuid4
import httpx

with httpx.Client(base_url="http://127.0.0.1:8765", trust_env=False) as c:
    c.get("/api/agent/bootstrap").raise_for_status()
    path = "/api/backtest/workbench"
    rev = c.get(path).json()["revision"]
    body = dict(action="configure", actor="Demo", expected_revision=rev, request_id=uuid4().hex,
                symbols=["NVDA.US"], initial_capital=5000, fee_model="fixed_bps",
                cost_bps=25, navigate_to_backtest=False)
    first = c.post(path + "/action", json=body)
    first.raise_for_status()
    assert first.json()["ok"] and not first.json()["stale"]
    assert c.post(path + "/action", json=body).json()["revision"] == rev + 1
```

### 3.4 `curl` 最小验证命令

```bash
# 1. 申请独立脱敏 agent 会话 Cookie（--noproxy 避免本机代理干扰 127.0.0.1）
curl -s --noproxy 127.0.0.1 -c sd_agent.cookie "http://127.0.0.1:8765/api/agent/bootstrap"

# 2. 读取脱敏实盘行情与回测工作台契约
curl -s --noproxy 127.0.0.1 -b sd_agent.cookie "http://127.0.0.1:8765/api/dashboard"
curl -s --noproxy 127.0.0.1 -b sd_agent.cookie "http://127.0.0.1:8765/api/backtest/workbench/schema"
```

---

## 4. 支持的 13 类工作台动作（`POST /api/backtest/workbench/action`）

| `action` | 作用 | 页面实时联动效果 |
|---|---|---|
| `configure` | 更新标的、策略、参数、时间区间、资金/费率/滑点或增强开关 | 左侧配置栏立即同步，顶部弹出状态条 |
| `run_backtest` | 应用配置并执行内置策略单次回测 | 更新 4 张成绩单、收益/权重堆叠图与 K 线复盘 |
| `run_horizons` | 执行多起点多周期回测矩阵（支持内置策略与 Python 脚本） | 自动切至「多起点回测（`horizons`）」并渲染矩阵 |
| `add_to_compare` | 将当前配置加入多方案 PK 队列（最多 4 套） | 满 2 套自动对比并切至「多方案 PK（`compare`）」 |
| `clear_compare` | 清空多方案 PK 队列 | 清空 PK 列表并回到 `curve` |
| `switch_tab` | 切换右侧分析页签或复盘标的 | 右侧画布即时切换 |
| `save_portfolio` | 保存当前配置为本地模拟策略组合 | 刷新「已保存组合」下拉（与实盘隔离） |
| `load_portfolio` | 按 `portfolio_id` 加载模拟策略组合 | 左侧立即载入标的与分股策略 |
| `list_scripts` | 列出本地 `strategies/*.py` 与内置模板 | 返回脚本清单并更新顶部状态条 |
| `run_python_script` | 在三层隔离子进程运行 `script_file` / `script_code`（含逐日成交反馈、自动因果体检与实验入账） | 切至脚本回测页，刷新收益/资金/权重/批次与自定义曲线 |
| `check_causality` | 对脚本执行多点截断与尾部扰动体检 | 返回 `passed` / 首次偏移日期与标的 |
| `run_factor_audit` | 运行 16 因子横截面 RankIC 与分板块集中度（HHI）体检 | 自动切至「因子体检（`factors`）」页签 |
| `compare_experiments` | 传入 `experiment_ids`（2–4 条）同屏 PK 对比 | 切至「实验 PK（`compare`）」并画图 |

---

## 5. 请求关键字段参考（严格 `StrictModel(extra="forbid")`）

- **默认执行参数**：未指定 `initial_capital` / `fee_model` / `share_rounding` 时，内置策略采用系统默认 **`5000` 美元 / `longbridge` / `lot`（不买碎股）**；Python 脚本优先遵循脚本 `CONFIG`，未声明项再回退系统默认。
- **可选执行字段**：`initial_capital`（`100–1e8`）、`fee_model`（`longbridge` / `longbridge_promo` / `fixed_bps` / `auto` / `us_tiered` / `hk_tiered` / `cn_a_share` / `custom`）、`cost_bps`（`0–100`）、`custom_fee`（嵌套自定义费率字典）、`share_rounding`（`lot` / `whole` / `fractional`）、`qty_step`（`0–1`）、`slippage_mode`（`none` / `fixed_bps` / `amihud`）、`slippage_bps`（`0–50`）、`use_dtb3_rf`、`cash_interest`、`check_causality`、`save_experiment`。
- **迁移说明（从旧版 `/api/bootstrap` 迁移）**：旧版内置「AI 复核」（`/api/analysis/*`）已在阶段 6 彻底移除。外部 Agent 请统一改用 `GET /api/agent/bootstrap` 获取脱敏只读 + 全量回测作用域会话。
