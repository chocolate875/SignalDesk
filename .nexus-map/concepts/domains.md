> generated_by: nexus-mapper v2
> verified_at: 2026-12-16
> provenance: Synthesized from AST modules, signaldesk/models.py, and docs/signals.md.

# 核心领域概念（Domains）

## 1. 三市场只读行情与前复权日线（`live-fwd-v3`）
- 覆盖美股（`XNYS`）、港股（`XHKG`，内部统一 5 位数字如 `00700.HK`）与沪深 A 股（`XSHG`）。
- 历史日线全量采用前复权（`ForwardAdjust`），按数据源隔离存储（`live-fwd-v3` 自选/持仓、`macro-live-fwd-v3` 22 只宏观基准 ETF、`backtest-live-fwd-v3` 回测临时标的），严禁对同一只标的跨源混拼 K 线。
- 盘中实时 K 线（`intraday_forming = True`）仅用于看图，绝不污染正式日线指标；实时预览走零写库的「最新行情试算（`live-eval`）」。

## 2. 因果量化研判与护栏体系
- **`fusion-2.0.0` 结构评分**：`45% 连续趋势 + 40% 多周期动量 + 15% 10日平滑量价`，无未来函数、缺交易日切断预热不前向填充。
- **正交 5 级评级与亏损/ETF 分流**：结合 126 日筹码分布（`POC / VAL-VAH`）、中级波浪通道与学术因子输出严格单调价位 `0 < stop_loss < buy_low < buy_high <= close < sell_low < sell_high`；ETF 停用失真 PE/PB；亏损股（`PE <= 0`）区分「困境亏损警示」与「未盈利·趋势观察」；个股单日巨震或短波跃升触发「防接飞刀」冷静期封顶。
- **宏观四象限与黑天鹅冲击（`macro-1.2.0`）**：16 条 FRED 序列按官方发布时刻严格截断，联合 11 大 GICS 板块广度与跨资产（`SPY`/`SOXX`/`GLD`/`TLT`/`IBIT`/`COPX`）吸收率定性 4 类冲击场景。

## 3. 策略回测、因子体检与开放式 Python 脚本（`bt-2.0.0`）
- **零未来函数铁律**：`T` 日收盘信号 → `T+1` 开盘成交；支持真实资金量、美/港/A 股分级费率、整手取整、`Amihud` 滑点与 FRED `DTB3` 无风险利率。
- **16 因子横截面体检**：纯 NumPy 矩阵化计算 `技术:`（3）/`学术:`（8）/`经典:`（5）16 项因子的 5 点 IC 衰减、Q1–Q5 五分位、20 日换手及分板块 RankIC / Top-20% 板块集中度（HHI）。
- **本地 `.py` 策略与三层安全沙箱**：默认目录为项目内被 `.gitignore` 忽略的 `strategies/`（冷启动自动建目录，支持设置页自定义）；经环境变量剥离 + AST 白名单 + CPython `sys.addaudithook` 隔离子进程执行，并强制尾部篡改因果体检与实验账本试错次数防过拟合预警。

## 4. 本机安全与脱敏边界
- 凭据仅通过 DPAPI/Fernet 加密存于本地数据目录 `credentials/`；任何出站通道（官方 Agent、QQ、局域网只读看板、子进程沙箱）严格剥离账户号、股数、成本价、净资产与密钥。
- 本机 Agent 工作台操控接口（13 类动作）严格限 `127.0.0.1`（局域网一律 `403`）。
