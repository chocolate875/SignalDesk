# SignalDesk Python 策略开发手册（`bt-2.0.1` / `v1.7.3` 开发版）

> 本手册可在 SignalDesk「脚本回测」编辑区点击 **「开发文档」** 离线查阅。所有策略代码均运行于独立短生命周期三层安全沙箱中，**仅使用本地模拟账本，严禁且无法访问真实券商账户或下单**。

---

## 1. 最小可运行策略（30 秒上手）

新建或保存至策略目录（默认项目根目录下被 `.gitignore` 忽略的 `strategies/*.py`，可在「设置 → 运行方式」自定义）的文件，只需声明 `UNIVERSE` 与 `on_bar(ctx)` 即可运行：

```python strategy-example:minimal_ma
"""最小可运行策略：收盘站上 50 日均线持有，跌破空仓。"""

UNIVERSE = ["NVDA.US"]
WARMUP_BARS = 60
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "benchmark": "SPY.US",
}


def on_bar(ctx):
    c = ctx.close("NVDA.US")
    ma50 = ctx.indicator("NVDA.US", "ma50")
    if c is None or ma50 is None:
        return None
    return {"NVDA.US": 1.0 if c > ma50 else 0.0}
```

### 保存与运行流程

1. **保存**：在前端「脚本回测」页点击「保存 .py」，或由本机 IDE / Agent 直接写入 `strategies/*.py`（面板会自动探测磁盘变更并同步），也可调用 `POST /api/backtest/scripts`。
2. **前置审查**：保存与运行前自动执行 AST 静态安全审查与 `CONFIG` 字段校验（存在无效或引擎不支持的声明会立即标出具体字段并阻止运行）。
3. **运行与体检**：点击「运行脚本」（或 `Ctrl+Enter`）启动独立隔离子进程，逐日执行 `T 日开盘成交 → T 日收盘调用 on_bar(ctx)`，并默认自动执行多点截断与尾部扰动抽查。

---

## 2. 生命周期、作用域、预热与 `CONFIG` 覆盖优先级

### 2.1 执行生命周期

1. **加载数据**：引擎从本地前复权缓存或东财/腾讯免代理公开源（绝不消耗长桥历史月度额度）加载 `UNIVERSE` 日线，计算内置指标、波浪通道、学术因子与宏观历史四象限。
2. **可选预计算 `compute_indicators(data)`**：在主循环前仅调用一次。`data` 为 `{symbol: pd.DataFrame}` 副本；**必须使用严格单向滚动窗口**（严禁 `.shift(-k)`、全样本均值或 `center=True`），返回 `{symbol: {col_name: array_like}}` 或 `{symbol: pd.DataFrame}`。
3. **逐日主循环（`T = eval_start_idx .. eval_end_idx`）**：
   - **T 日开盘**：`PortfolioLedger` 执行 `T-1` 日收盘提交的权重或 `orders` 指令（先卖后买），更新模拟现金、持仓、均价、费用、滑点、成交记录与未成交原因。
   - **T 日收盘**：按 `close[T]` 盯市，若 `T >= WARMUP_BARS` 则构造只读 `BarContext` 并调用 `on_bar(ctx)`。
   - **指令落袋**：`on_bar(ctx)` 返回的新指令最早于 **`T+1` 日开盘价**撮合；末日收盘指令不产生成交。

### 2.2 `UNIVERSE`、`WARMUP_BARS` 与 `CONFIG` 声明规范

| 顶层变量 / `CONFIG` 字段 | 类型 | 系统默认值 | 允许范围 / 可选值 | 说明 |
|---|---|---|---|---|
| `UNIVERSE` | `list[str]` | 无（必填） | 1–30 只代码 | 美股可写 `NVDA` 或 `NVDA.US`；港股 `00700.HK`；A 股 `600519.SH` / `000001.SZ` |
| `WARMUP_BARS` | `int` | `0` | `>= 0` | 全局索引 `< WARMUP_BARS` 期间跳过 `on_bar(ctx)` |
| `initial_capital` | `float` | `5000` | `100` – `100,000,000` | 模拟初始资金，单位由下项指定 |
| `capital_currency` | `str` | `"USD"` | `USD` / `HKD` / `CNY` | 本金与费用币种，须匹配全部标的 |
| `fee_model` | `str` | `"longbridge"` | `longbridge` / `longbridge_promo` / `fixed_bps` / `auto` / `us_tiered` / `hk_tiered` / `cn_a_share` / `custom` | 费率模型 |
| `cost_bps` | `float` | `10.0` | `0` – `100` | 仅 `fee_model == "fixed_bps"` 生效，允许 `0` |
| `custom_fee`（别名 `fee`） | `dict[str, float]` | `None` | 见第 5.3 节字段表 | 仅 `fee_model == "custom"` 生效；声明即自动激活 `custom` |
| `share_rounding` | `str` | `"lot"` | `lot` / `whole` / `fractional` | 默认 `lot`（美股 1 股、港/A 股整手，**默认不买碎股**） |
| `qty_step` | `float` | `0.0` | `0` – `1` | 仅 `fractional` 模式下可选数量步长（如 `0.001`） |
| `slippage_mode` | `str` | `"none"` | `none` / `fixed_bps` / `amihud` | 滑点模型 |
| `slippage_bps` | `float` | `0.0` | `0` – `50` | 仅 `slippage_mode == "fixed_bps"` 生效 |
| `benchmark` | `str` | `"SPY.US"` | `SPY.US` / `QQQ.US` / `60_40` | 对照基准 |
| `use_dtb3_rf` | `bool` | `False` | `True` / `False` | Sharpe / Sortino / CAPM 是否采用 FRED `DTB3` 无风险利率 |
| `cash_interest` | `bool` | `False` | `True` / `False` | 闲置现金是否按前一日 `DTB3` 日化计息 |
| `session_mode` | `str` | `"regular_daily"` | `regular_daily` | 当前免费公开源无历史 23h 分时数据，`extended_24h` 将诚实返回不可用 |

### 2.3 面板「根据脚本」与手动覆盖规则

- 脚本面板全部执行参数默认处于 **「根据脚本」** 状态，运行时只提交用户显式设为 **「手动」** 的覆盖字段，后端按以下优先级逐字段解析：
  $$\text{用户本次手动覆盖} \;>\; \text{脚本 } \texttt{CONFIG} \text{ 声明} \;>\; \text{系统默认值（\$5,000 / longbridge / lot）}$$
- 来源按字段独立记录，不以数值是否相等推断。例如手动将资金覆盖为与脚本相同的值 `5000` 后，外部把脚本改为 `8000` 时资金仍保持手动 `5000`，而仍处于「根据脚本」的费率会自动跟随最新脚本。
- 点击单项 **「恢复」** 或顶部 **「全部根据脚本」** 仅恢复面板状态，绝不改写 `.py` 源文件；切换脚本文件时自动清空上一份脚本的临时覆盖。
- 若脚本声明了面板下拉框外但引擎支持的嵌套配置（如 `custom_fee`），面板以只读摘要完整透传，绝不覆写丢弃。

---

## 3. `on_bar(ctx)` 返回格式与 Context API 完整字典

### 3.1 `on_bar(ctx)` 支持的 4 种返回格式

1. **`None`**：当日不调仓，维持既有持仓股数自然漂移。
2. **`{symbol: weight}`**（全组合目标权重）：权重范围 `[0, 1]`，总和超过 `1.0` 时按纯多头零杠杆等比归一化；**未列出的标的视作目标权重 `0.0`（将清仓）**。
3. **`{"weights": {...} | None, "reasons": {sym: str}, "plot": {name: float}}`**：带成交原因与最多 6 条自定义副图曲线（兼容 `"plot_series"` 别名）。
4. **`{"orders": [order, ...], "plot": {...}}`**（阶段 7.2 显式单标的分批建仓/退出指令）：
   - **未出现在 `orders` 中的标的保持原有股数完全不动**，不会误清其他持仓。
   - 每条 `order` 字典字段：
     - `symbol`（必填）：标的代码
     - `side`（必填）：`"BUY"` 或 `"SELL"`
     - 数量/预算声明（四选一，买入支持 `amount` / `equity_pct` / `cash_pct` / `shares`；卖出支持 `position_pct` / `shares` / `amount`）：
       - `amount`：固定金额预算（买入时含显性费用不超支）
       - `equity_pct`：占 `T+1` 开盘模拟总净值比例（`0..1`）
       - `cash_pct`：占当时模拟可用现金比例（`0..1`）
       - `position_pct`：卖出当前该标的持仓股数的比例（`0.5` 卖一半，`1.0` 清仓含尾数）
       - `shares`：指定股数（受取整与可用资金/持仓约束）
     - `tranche_id`（可选）：批次标识（如 `"NVDA-B1"`），留空自动编号
     - `reason` / `trigger`（可选）：触发说明，记录在成交流水与批次明细中

### 3.2 `BarContext`（`ctx`）完整 API 参考

> 所有字段与方法严格基于 **`<= T` 日已确认收盘数据** 及 **`T` 日开盘模拟账本结果**。

| 属性 / 方法 | 返回类型 | 单位与口径 | 缺失值处理 | 说明 |
|---|---|---|---|---|
| `ctx.index` | `int` | `0..N-1` 整数索引 | — | 当前交易日在对齐日历中的序号（注意：不是 `day_index`） |
| `ctx.date` | `str` | `YYYY-MM-DD` | — | 当前收盘交易日 |
| `ctx.symbols` | `list[str]` | 规范代码列表 | — | 本次运行的全部有效标的（注意：不是 `universe`） |
| `ctx.available_symbols` | `list[str]` | 规范代码列表 | — | 当日未停牌、有有效收盘价的标的列表 |
| `ctx.close(sym)` / `open` / `high` / `low` / `volume` | `float \| None` | 前复权价 / 股数 | 无数据返回 `None` | 返回单日标量浮点值（**不是 Series**，需历史序列请用 `ctx.history`） |
| `ctx.history(sym, window=60, cols=None)` | `pd.DataFrame` | 最多 `window` 行 | 无数据返回空 `DataFrame` | 截至 `T` 日的切片副本，可传 `cols=["close", "volume"]` |
| `ctx.indicator(sym, name)` | `float \| str \| bool \| None` | 见下表 | 预热不足返回 `None` | 优先读 `compute_indicators` 自建指标，其次读内置指标列 |
| `ctx.indicator_series(sym, name, window=60)` | `np.ndarray` | 长度 `<= window` | 无数据返回空数组 | 返回最近 `window` 根该指标的一维 NumPy 副本 |
| `ctx.macro` | `dict` | 严格按发布时刻对齐 | `macro_available=False` | 含 `quadrant_code`、`red_count`、`macro_headwind_flag`、`macro_exposure_multiplier` |
| `ctx.state` | `dict` | 策略私有持久化状态 | 初始 `{}` | 跨交易日保持，多起点矩阵每格独立初始化 |
| `ctx.prev_weights` | `dict[str, float]` | `0..1` | 初始全 `0.0` | 上一次权重模式提交的目标权重 |
| `ctx.cash` | `float` | 模拟账户币种 | `>= 0` | 截至 `T` 日收盘的真实模拟可用现金 |
| `ctx.equity` | `float` | 模拟账户币种 | `> 0` | 截至 `T` 日收盘的模拟总净值（现金 + 持仓市值） |
| `ctx.positions` | `dict[str, dict]` | 按标的索引 | 无持仓 `shares=0` | 含 `shares`、`avg_cost`、`last_price`、`market_value`、`weight`、`unrealized_pnl`、`unrealized_pnl_pct`、`filled_buy_tranches`、`filled_sell_tranches` |
| `ctx.position(sym)` | `dict` | 同上 | 返回零持仓字典 | 单个标的的只读持仓快照 |
| `ctx.shares(sym)` | `float` | 股 | `0.0` | 当前实际模拟持有股数 |
| `ctx.avg_cost(sym)` | `float` | 含买入手续费均价 | `0.0` | 当前持仓平均成本 |
| `ctx.actual_weight(sym)` | `float` | `0..1` | `0.0` | 当前持仓市值占总净值的实际比例 |
| `ctx.last_fills` | `list[dict]` | 当日开盘成交列表 | 无成交为 `[]` | 含 `date`、`symbol`、`side`、`shares`、`price`、`fee`、`tranche_id`、`status` |
| `ctx.unfilled_orders` | `list[dict]` | 当日开盘未成交列表 | 无拒单为 `[]` | 含 `symbol`、`side`、`tranche_id`、`unfilled_reason` |
| `ctx.tranches(sym=None)` | `list[dict]` | 累计批次账本 | `[]` | 每条含 `tranche_id`、`signal_date`、`exec_date`、`side`、`trigger`、`requested_qty`、`filled_qty`、`remaining_qty`、`fill_price`、`fee`、`status`、`unfilled_reason` |

### 3.3 内置预计算指标列一览（`ctx.indicator(sym, name)` 直接读取）

| 类别 | 列名 | 单位 / 取值 | 预热期 | 说明 |
|---|---|---|---|---|
| 均线与趋势 | `ma20` / `ma50` / `ma200`、`ema20` / `ema50` | 价格 | 20 / 50 / 200 日 | 严格滚动简单/指数移动平均 |
| 动量与波动 | `rsi`、`macd`、`macd_signal`、`macd_hist`、`atr` | 0–100 / 价格差 / 价格 | 14 / 26 日 | RSI14、MACD(12,26,9)、ATR14 |
| 布林带与量能 | `bb_lower` / `bb_middle` / `bb_upper`（兼容 `bb_low`/`bb_mid`/`bb_high`）、`vwap`、`rvol` | 价格 / 比率 | 20 日 | 20 日 ±2σ 布林轨道与量比 |
| 融合评分 | `score` | 0–100 | 60 日 | `fusion-2.0.0` 日线结构分 |
| 波浪通道 | `channel_pos_pct`、`channel_upper`/`channel_mid`/`channel_lower`、`trend_direction`、`breakout_level`、`last_confirmed_low`、`invalidation_level`（兼容 `invalidation_price`） | `%` / 价格 / `uptrend\|downtrend\|sideways` | 126 日 | 仅使用截至 `T` 日已确认拐点与滚动 126 日通道 |
| 学术因子 | `high_52w_ratio`、`residual_mom_z`、`yang_zhang_hv60_pct`（兼容小数别名 `yang_zhang_hv60`）、`yang_zhang_hv10_pct`、`yang_zhang_hv20_pct`、`vol_accel_ratio`、`info_discreteness`、`max5_21d_pct`、`realized_skew_60d`、`amihud_20d` | 比例 / z 分 / 年化波动(%) / 冲击 | 60–252 日 | 严格因果学术因子面板 |

---

## 4. 算子边界与自定义指标写法

- **脚本可直接导入**：`math`、`statistics`、`decimal`、`numpy`、`pandas`、`ta`、`typing`、`dataclasses`、`collections`、`itertools`、`functools`、`datetime`，以及 `from signaldesk.operators import REGISTRY`。
- **`signaldesk.operators` 白名单算子**：`delay(s, n)`、`delta(s, n)`、`returns(s, n)`、`mean(s, w)`、`std(s, w)`、`zscore(s, w)`、`ts_rank(s, w)`、`corr(x, y, w)`、`clip(s, lo, hi)`、`ema(s, w)`、`rsi(s, w)`（仅允许正整数历史窗口）。
- **仅供引擎内部使用（沙箱禁止导入）**：`signaldesk.storage`、`signaldesk.service`、`signaldesk.security`、`signaldesk.providers`、`signaldesk.execution`、`os`、`subprocess`、`socket`、`httpx`、`pathlib` 等。
- **NumPy / Pandas 等价写法（推荐在 `compute_indicators` 中使用）**：
  - 指数均线：`c.ewm(span=20, adjust=False).mean()`
  - 滚动波动率：`c.pct_change().rolling(20, min_periods=15).std(ddof=1) * np.sqrt(252.0)`
  - 20 日突破前高（严格防穿越）：`h.rolling(20).max().shift(1)`

---

## 5. 资金、取整精度、时段边界与费率细则

### 5.1 默认口径与币种说明

- **初始资金**默认 5,000 美元。港股可在脚本中写 `CONFIG = {"initial_capital": 5000, "capital_currency": "HKD"}`，此处的 5,000 表示港元。沪深 A 股使用 `"CNY"`。没有可靠历史汇率时，混合币种、未确认当地币种和盘外请求会返回不可用。请拆成各自币种的标的池。
- **取整精度与默认禁买碎股**：
  - `lot`（默认）：美股按 `1` 股整股向下取整，港股按标的 `lot_size`（默认 100 股），A 股按 `100` 股。扣费后资金不足 1 股/1 手时**保留现金并记录未成交原因，绝不自动切换为碎股**。
  - `whole`：全市场按 1 股向下取整。
  - `fractional`：仅在用户或脚本显式启用时生效，支持 `qty_step`（如 `0.001`）经 `Decimal` 向下精确量化，杜绝负现金、超卖与浮点尾差。
- **交易时段与数据边界**：
  - 免费免代理公开源（东方财富/腾讯）仅提供常规盘前复权日线，**缺少历史美股 23h/盘前/盘后/夜盘分时 K 线**。
  - 系统默认并仅支持 `session_mode = "regular_daily"`（T 日收盘信号 → T+1 开盘撮合）；若显式请求 `extended_24h` 会直接返回不可用说明，严禁用日线或实时快照伪造盘外成交。

### 5.2 长桥香港官方费率标准（`longbridge` 默认 / `longbridge_promo` 免佣档）

- **来源与计费口径**：长桥证券（香港）官方公开收费标准（`lb-hk-2026.1`，按每笔独立成交单计费；分批建仓每笔分别计收最低收费与第三方规费）：
  - **美股（USD）**：佣金 `$0.0049/股`（最低 `$0.99/笔`；`longbridge_promo` 为 `$0`）+ 平台费 `$0.005/股`（最低 `$1.00/笔`）+ 交收费 `$0.003/股`（最低 `$0.01/笔`）；卖出另收 SEC 规费 `0.00206%`（最低 `$0.01`）与 FINRA TAF `$0.000166/股`（最低 `$0.01`，上限 `$8.30`）。
  - **港股（HKD）**：佣金 `0.03%`（最低 `HK$3`；免佣档为 `0`）+ 平台费 `HK$15/笔` + 买卖双边印花税 `0.10%`（向上取整至 `HK$1`）+ 结算费 `0.002%`（`HK$2–100`）+ 联交所/证监会/会财局征费合计 `0.0085%`。
  - **A 股（沪深港通，CNY）**：佣金 `0.03%`（免佣档 `0`）+ 平台费 `¥15/笔` + 卖出印花税 `0.05%` + 过户与经手证管费 `0.00641%`。

### 5.3 脚本自定义费率（`fee_model = "custom"` + `custom_fee`）

| 字段名 | 单位 | 范围 | 说明 |
|---|---|---|---|
| `commission_bps` / `buy_commission_bps` / `sell_commission_bps` | bps | `0–200` | 按成交额佣金（支持买卖分开，允许 `0`） |
| `per_share_fee` / `buy_per_share_fee` / `sell_per_share_fee` | 货币/股 | `0–5` | 按股佣金 |
| `min_fee` / `buy_min_fee` / `sell_min_fee` | 货币/笔 | `0–200` | 单笔最低佣金 |
| `platform_fee_per_order` / `platform_fee_per_share` / `platform_min_fee` | 货币/笔或股 | `0–200` / `0–5` | 平台费及最低额 |
| `buy_stamp_bps` / `sell_stamp_bps` | bps | `0–200` | 买/卖方向印花税或规费 |
| `settlement_per_share` / `settlement_min_fee` | 货币/股或笔 | `0–5` / `0–50` | 交收费及最低额 |

---

## 6. 未来函数反例、沙箱红线与常见排查

体检在指定区间内选取约 65%、95% 和倒数第二个交易日，分别截断重跑，再保留总长度并扰动第一处截点之后的 OHLC 和成交量。对比自定义指标、指令、成交、现金及持仓。参数 `cut_dates`、`perturbed_after`、`objects` 和 `first_diff` 说明抽查范围和首个发现的偏差。扣除预热后不足 30 个交易日，或全程空仓且无有效指标时，结果为无法验证。通过抽查仍需自行检查其他执行路径。

### 常见未来函数反例

- **反例 1**：在 `compute_indicators` 中写 `df["close"].shift(-1)` 或 `df["close"].rolling(20, center=True).mean()` → 截断未来数据后指标数值改变，立刻触发红灯。
- **反例 2**：在 `compute_indicators` 中用全样本 `df["close"].mean()` / `df["close"].max()` 做归一化 → 截断后均值变化，触发红灯。

### 常见报错排查

| 报错关键词 | 原因与解决办法 |
|---|---|
| `安全沙箱禁止导入模块` | 仅允许白名单科学计算库与 `signaldesk.operators`，删除 `os`/`requests`/`pathlib` 等导入 |
| `脚本 CONFIG 声明存在无效配置` | 检查具体报错字段的拼写、类型或数值范围（如 `fee_model` 拼错或 `initial_capital < 100`） |
| `扣费后资金不足最小交易单位` | 默认 `lot` 不买碎股且本金 `$5,000`；可提高预算、减少同时持有标的数，或显式设 `"share_rounding": "fractional"` |
| `同日同标的买卖指令冲突` | 同一 `on_bar` 中不要对同一只股票同时下 `BUY` 和 `SELL` 指令 |

---

## 7. 六套完整可运行策略示例

### 示例 1：均线趋势（自建 EMA20 / EMA60 双均线）

```python strategy-example:ma_trend
"""示例 1：自建 EMA20/EMA60 趋势跟随策略。"""

UNIVERSE = ["SPY.US", "QQQ.US"]
WARMUP_BARS = 65
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "benchmark": "SPY.US",
}


def compute_indicators(data):
    out = {}
    for sym, df in data.items():
        c = df["close"].astype(float)
        out[sym] = {
            "ema20": c.ewm(span=20, adjust=False).mean().to_numpy(),
            "ema60": c.ewm(span=60, adjust=False).mean().to_numpy(),
        }
    return out


def on_bar(ctx):
    active = []
    for sym in ctx.available_symbols:
        e20 = ctx.indicator(sym, "ema20")
        e60 = ctx.indicator(sym, "ema60")
        if e20 is not None and e60 is not None and e20 > e60:
            active.append(sym)
    w = {s: (1.0 / len(active) if s in active else 0.0) for s in ctx.symbols}
    return {"weights": w, "plot": {"持仓数": len(active)}}
```

### 示例 2：双动量多股轮动（月频调仓 + 绝对动量避险）

```python strategy-example:dual_momentum
"""示例 2：每 21 个交易日按 6-1 动量择优持有前 2 只。"""

UNIVERSE = ["NVDA.US", "MSFT.US", "AAPL.US", "QQQ.US"]
WARMUP_BARS = 130
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge_promo",
    "share_rounding": "lot",
    "benchmark": "SPY.US",
}


def on_bar(ctx):
    if ctx.index % 21 != 0:
        return None
    ranked = []
    for sym in ctx.available_symbols:
        hist = ctx.history(sym, window=130, cols=["close"])
        if len(hist) < 126:
            continue
        c = hist["close"].to_numpy(dtype=float)
        mom = c[-21] / c[-126] - 1.0
        abs_ret = c[-1] / c[-126] - 1.0
        if mom > 0 and abs_ret > 0:
            ranked.append((mom, sym))
    ranked.sort(reverse=True)
    picks = [sym for _, sym in ranked[:2]]
    return {s: (1.0 / len(picks) if s in picks else 0.0) for s in ctx.symbols}
```

### 示例 3：波浪通道回踩低吸（复用内置 126 日因果通道）

```python strategy-example:wave_channel
"""示例 3：上升趋势中回踩波浪通道下沿介入，跌破失效位或贴近上轨止盈。"""

UNIVERSE = ["NVDA.US", "AAPL.US"]
WARMUP_BARS = 130
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "benchmark": "QQQ.US",
}


def on_bar(ctx):
    w = {}
    for sym in ctx.symbols:
        c = ctx.close(sym)
        ma200 = ctx.indicator(sym, "ma200")
        ch = ctx.indicator(sym, "channel_pos_pct")
        inv = ctx.indicator(sym, "invalidation_level")
        held = ctx.shares(sym) > 0
        if c is None or ma200 is None:
            w[sym] = 0.0
            continue
        if not held:
            enter = c > ma200 and ch is not None and ch <= 40.0
            w[sym] = 0.5 if enter else 0.0
        else:
            stop_hit = (inv is not None and c < inv) or c < ma200
            overheat = ch is not None and ch >= 92.0
            w[sym] = 0.0 if (stop_hit or overheat) else 0.5
    return {"weights": w}
```

### 示例 4：宏观红灯动态控仓（读取 `ctx.macro` 四象限水位）

```python strategy-example:macro_timing
"""示例 4：根据宏观红灯数动态缩放股票仓位，逆风期自动留现金。"""

UNIVERSE = ["SPY.US", "QQQ.US"]
WARMUP_BARS = 60
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "use_dtb3_rf": True,
    "cash_interest": True,
    "benchmark": "60_40",
}


def on_bar(ctx):
    red = int(ctx.macro.get("red_count", 0) or 0)
    headwind = bool(ctx.macro.get("macro_headwind_flag", False))
    target_total = 0.40 if (headwind or red >= 4) else (0.75 if red >= 3 else 1.0)
    per_sym = target_total / len(ctx.symbols)
    return {
        "weights": {s: per_sym for s in ctx.symbols},
        "plot": {"宏观红灯": red, "目标仓位%": round(target_total * 100.0, 1)},
    }
```

### 示例 5：多因子横截面轮动（残差动量 + 低波动 + 自定义费率）

```python strategy-example:multifactor_rotation
"""示例 5：月度结合残差动量、52W 强度与低波动打分轮动，演示 custom_fee 写法。"""

UNIVERSE = ["NVDA.US", "MSFT.US", "AAPL.US", "META.US", "AMZN.US"]
WARMUP_BARS = 130
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "custom",
    "custom_fee": {
        "buy_commission_bps": 3.0,
        "sell_commission_bps": 3.0,
        "min_fee": 1.0,
        "sell_stamp_bps": 0.2,
    },
    "share_rounding": "lot",
    "benchmark": "SPY.US",
}


def on_bar(ctx):
    if ctx.index % 21 != 0:
        return None
    scored = []
    for sym in ctx.available_symbols:
        rm = ctx.indicator(sym, "residual_mom_z")
        hv = ctx.indicator(sym, "yang_zhang_hv60")  # 小数口径（或读 yang_zhang_hv60_pct 百分比口径）
        h52 = ctx.indicator(sym, "high_52w_ratio")
        if rm is None or hv is None or hv <= 0:
            continue
        score = float(rm) + (float(h52) if h52 is not None else 0.0) - 0.5 * float(hv)
        scored.append((score, sym))
    scored.sort(reverse=True)
    picks = [sym for _, sym in scored[:2]]
    return {s: (1.0 / len(picks) if s in picks else 0.0) for s in ctx.symbols}
```

### 示例 6：显式分批建仓与分批退出（`orders` + 成交反馈）

```python strategy-example:staged_tranches
"""示例 6：按 30%/30%/40% 预算对目标股分 3 批建仓，同时保持底仓股数不变，再分 2 批退出。"""

UNIVERSE = ["NVDA.US", "AAPL.US"]
WARMUP_BARS = 50
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "benchmark": "SPY.US",
}


def on_bar(ctx):
    a, b = "NVDA.US", "AAPL.US"
    orders = []

    # 1) 底仓 B 首次投入 1200 美元后长期持有，后续仅操作 A 不会影响 B 的股数
    if ctx.shares(b) <= 0 and ctx.close(b) is not None and not ctx.state.get("b_init"):
        orders.append({"symbol": b, "side": "BUY", "amount": 1200, "tranche_id": "B-INIT", "reason": "底仓建仓"})
        ctx.state["b_init"] = True

    c = ctx.close(a)
    ma20 = ctx.indicator(a, "ma20")
    if c is None or ma20 is None:
        return {"orders": orders} if orders else None

    # 2) 按已成交买单批次数推进 A 的 3 批建仓（30%/30%/40% of 3000 = 900/900/1200）
    a_buys = [tr for tr in ctx.tranches(a) if tr["side"] == "BUY" and tr["filled_qty"] > 0]
    offset = int(ctx.state.get("a_buy_offset", 0))
    filled_stage = len(a_buys) - offset
    last_bar = int(ctx.state.get("a_last_bar", -99))

    if c > ma20 and filled_stage < 3 and (ctx.index - last_bar) >= 8:
        budgets = [900.0, 900.0, 1200.0]
        orders.append({
            "symbol": a,
            "side": "BUY",
            "amount": budgets[filled_stage],
            "tranche_id": f"A-B{filled_stage + 1}",
            "reason": f"第{filled_stage + 1}批建仓",
        })
        ctx.state["a_last_bar"] = ctx.index
    elif ctx.shares(a) > 0 and c < ma20:
        if not ctx.state.get("a_half_sold"):
            orders.append({"symbol": a, "side": "SELL", "position_pct": 0.5, "tranche_id": "A-S1", "reason": "跌破MA20先减半仓"})
            ctx.state["a_half_sold"] = True
            ctx.state["a_last_bar"] = ctx.index
        elif (ctx.index - last_bar) >= 5:
            orders.append({"symbol": a, "side": "SELL", "position_pct": 1.0, "tranche_id": "A-S2", "reason": "继续弱势清仓"})
            ctx.state["a_half_sold"] = False
            ctx.state["a_buy_offset"] = len(a_buys)
            ctx.state["a_last_bar"] = ctx.index

    return {"orders": orders} if orders else None
```
