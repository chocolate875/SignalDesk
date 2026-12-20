# 算子、因子与提醒口径

本文适用于 SignalDesk v1.7.5 正式版。

CI 触发时机、分支保护及协作流程调整不改变本文的指标、因子或提醒口径。

当前规则版本为 `fusion-2.0.0`（升级自 `fusion-1.1.0`，经本地 75 股 / 9,307 截面严格因果回放验证），使用交易日日历检查日线缺口。输出附加当前规则配置的 SHA-256 短指纹，每个事件记录公式版本、数据时间和维度证据。分数描述客观技术结构与学术因子特征。

## 数据前提

- 本地清理脚本的缓存模式清空 SQLite 的 `bars` 表，下一次启动演示模式会重建合成行情，实盘连接后会重新补齐历史。已保存的设置、计划和提醒记录随原数据库保留。

- 港股数字代码内部以五位存储，例如 `00700.HK`。长桥请求转换成其使用的 `700.HK`，返回数据再归一。升级时一次性清理港股与沪深 K 线缓存，并在实盘同步时重新拉取。
- 港股及沪深名称优先使用长桥静态资料的中文字段。标的类型结合券商板块、交易所代码范围和名称识别。指数、衍生品与类型待确认的证券提供行情与技术结构观察。基金类使用基金指标，杠杆和反向类型启用相应评级护栏。[长桥证券基本信息](https://open.longbridge.com/zh-CN/docs/quote/pull/static) · [港交所代码分配](https://www.hkex.com.hk/-/media/HKEX-Market/Products/Securities/Stock-Code-Allocation-Plan/scap.pdf) · [深交所 ETF 代码区间](https://www.szse.cn/marketServices/technicalservice/notice/t20230825_602945.html)
- 左栏代码旁的首行标签在美股、港股与沪深 A 股三市场统一显示同源行动状态标签（如「关注买点」「未盈利·观察」「亏损警示」等），次行保留市场徽章、非正股证券类型标记、名称、涨跌幅与买卖评级。标签过长时显示省略号，悬停可查看全文。

- OHLCV按UTC时间排序并去重；只使用明确已确认且结束时间不晚于当前时刻的K线。
- 实盘标的当地常规交易时段，图表接口（`detail_for`）及前端 K 线会在末尾附加一根标记为 `intraday_forming = True` 的**当日盘中实时 K 线**（由实时常规报价与推送中的当日 `open/high/low/last/volume/turnover` 实时合成，图面以半透明虚线与 `盘中` 胶囊区分）；该未收盘 K 线**仅用于实时视觉看图**，绝不进入 MA/EMA/MACD/RSI/ATR、日线评分、波浪拐点或 5 级买卖评级计算。
- 当前工作台只采集常规交易时段日线。兼容回放的15分钟序列按 regular/pre/post/overnight 独立计算，避免把薄弱盘外量与盘中混算。
- 指标口径采用ta 0.11.0、fillna=False。ATR的前13根库前置零值额外屏蔽，零ATR视为不可用。
- 无效OHLCV和缺失的整交易日日线及同交易日内分时缺口会切断计算段并重新预热。缺数据不前向填充、不补零、不重新分配缺失维度权重。
- 美股使用 XNYS、港股使用 XHKG、沪深 A 股共用 XSHG 常规交易日历。最晚应完成 K 线按对应市场的时段、午休和提前收盘计算；超过90秒容差的缺口标为过期。实时关键价还要求报价时间在最近120秒内。
- 港股日线保守等待收市竞价窗口结束后确认，全日为香港时间 16:10，半日为 12:10。竞价期间仍可显示最新报价。[港交所交易时段](https://www.hkex.com.hk/Services/Trading-hours-and-Severe-Weather-Arrangements/Trading-Hours/Securities-Market?sc_lang=zh-HK)
- 超出已发布日历范围时显示「日历待更新」。当前锁定版本的沪深日历覆盖至 2026 年底，后续交易日需更新日历数据。
- 价格及计划点位以证券报价币种表示。港股币种取自券商静态资料或持仓；币种未知时只显示数值。持仓占比使用券商同币种折算的总净资产，缺少分母则留空。
- SPY 相对因子、美国国债利差、美国宏观风险折扣、盘外预警及 SPY 横截面离线评测限美股。美元成交额门槛仅用于美元报价。各市场独立生成长期仓收盘摘要。
- 美股半日盘盘后采用纽约时间 17:00 的本机保守日历边界。具体证券可用性以长桥推送与权限为准。

## 长桥数据刷新

- **实时报价**使用批量初始快照和增量订阅。活动时段某标的 120 秒未收到同一交易时段的推送，或者缺少报价时，只将该标的纳入下一批快照。同一标的常规补查间隔至少 5 分钟。队列溢出可提前补查掉队标的。
- **账户与自选**独立调度。活跃交易时段账户每 5 分钟同步，所有受监控市场休市时每 30 分钟同步。长桥自选开启自动同步时每 15 分钟刷新，手动同步立即拉取自选，新增标的由后台接续处理。
- **估值与证券资料**按标的缓存。新标的、最近一次市场收盘后尚未更新或估值已缓存 3 天时刷新估值。港股和沪深证券静态资料缓存 7 天，下次请求估值时按需更新。估值请求失败后等待 30 分钟。
- **历史日线**在对应市场常规盘收盘约 30 秒后核对本地缓存。连续且覆盖最近收盘的日线直接复用。小缺口获取最近 5 根日线，冷启动、较大缺口或除权校正时获取至多 1,000 根。自选和宏观基准重叠时共用行情。历史请求串行执行，两次请求至少间隔 550 毫秒。遇到 `301606` 后等待 30 秒，遇到 `301607` 后记下本月被拒绝的标的，跨自然月再尝试。[长桥历史 K 线频率与额度](https://open.longbridge.com/zh-CN/docs/quote/pull/history-candlestick)

## 白名单算子

`delay(x,n)`、`delta(x,n)`、`returns(x,n)`只允许正整数历史窗口；`mean/std/min/max`要求完整窗口，标准差使用ddof=0；`ts_rank`采用平均秩百分位；`zscore`在零方差时返回NaN；`corr`按相同时间索引对齐；`clip`限制输出范围。不提供eval、动态导入和任意脚本执行。

## 默认融合公式（`fusion-2.0.0`）

记 `clip(x)=min(1,max(-1,x))`，每个原始维度位于[-1,1]，映射为 `D=50*(1+d)`（剔除高度共线的 `zscore20`、`rank20`、`corr20`，并将单日量价脉冲改为 10 日平滑资金顺向度）：

```
t1 = clip((EMA20 - EMA50) / (1.5 * ATR14))
t2 = clip((EMA50 - MA200) / (3.0 * ATR14))
t3 = clip((close - MA200) / (3.0 * ATR14))
trend_raw = (t1 + t2 + t3) / 3

m_ts60 = clip(delta(close, 60) / (ATR14 * sqrt(60)))
m_macd = clip(MACD_hist / ATR14)
m_rsi  = clip((RSI14 - 50) / 35)
momentum_raw = 0.50 * m_ts60 + 0.30 * m_macd + 0.20 * m_rsi

signed_flow = clip(returns(close, 1) / (ATR14 / close), -1, 1) * clip(RVOL, 0.5, 2.5)
volume_raw = mean(signed_flow, 10) / mean(|signed_flow|, 10)   # 满10日全平盘分母为0时回退 0.0

score = 0.45 * trend + 0.40 * momentum + 0.15 * volume_score
```

RVOL日线基准为此前20个已完成交易日的成交量均值；分时基准为同一交易时段、纽约本地相同15分钟位置、此前最多20个交易日的成交量均值，至少10个有效历史样本。当前K线不进入自身基准。

分时VWAP按交易日和时段重置，用累计成交额/累计成交量；没有成交额的回放CSV只能得到近似值。日线单根OHLC不被冒充为盘中VWAP，显示为空。

默认70及以上为偏强、30及以下为偏弱，其余为中性。融合区间变化还要求至少两个维度同向确认：偏强对应维度>=60，偏弱对应<=40。同类指标先汇总，不为多条均线重复计票。

## 长期估值与宏观

估值与流动性指标来自 LongPort 的 `PeTtmRatio`、`PbRatio`、`DividendRatioTtm`、`TurnoverRate`（换手率 `turnover_rate_pct`）和 `TotalMarketValue`（总市值 `market_cap`，随同一次 `CalcIndex` 批量请求零额外开销获取）。股息率与换手率字段按百分数展示，接口未提供财报观察时点，因此页面显示取数时间。正市盈率可换算成盈利收益率。负市盈率提示复核盈利情况，未返回的数据展示为空。[LongPort 计算指标](https://open.longportapp.com/docs/quote/pull/calc-index)

取美国财政部同一观察日的 3 个月（`BC_3MONTH`）、2 年期（`BC_2YEAR`）和 10 年期（`BC_10YEAR`）国债平价收益率。期限利差 `10Y-2Y = (10 年期 − 2 年期) × 100 bp`，`10Y-3M = (10 年期 − 3 个月) × 100 bp`，未来 12 个月衰退参考概率采用纽约联储单变量 Probit 基准公式 `Φ(-0.5333 - 0.6330 × (10Y - 3M))`（Estrella & Mishkin 1998），比较窗口为向前 21 个有效观测。个股估值除名义股债利差（盈利收益率 − 10Y 名义美债）外，还同时对照扣除通胀后的 10Y TIPS 实际利率利差（盈利收益率 − `DFII10`，回应 Asness 2003 对 Fed Model 通胀错配批评），两者均仅作收益率水平参照、不充当预期回报。当月样本不足时向前取月度记录，最多读取三个月，刷新失败时显示缓存日期及失败状态。[财政部数据接口](https://home.treasury.gov/treasury-daily-interest-rate-xml-feed)

同步接入免 API Key 的 **COMEX 黄金主力公开双源行情**（`signaldesk/research.py`：`fetch_comex_gold` / `gold_context`）：主源为 Yahoo Finance `GC=F`（`query1`/`query2` 主备节点，近 2 个月日线与最新价；昨收严格取 `previousClose` 或倒数第二根有效收盘价，绝不误用 2 个月前的 `chartPreviousClose`），热备源为东方财富 `101.GC00Y`（`COMEX黄金` 日线回退）。实盘每 5 分钟异步更新并缓存至 `comex_gold:live`（失败保留缓存并标 `refresh_failed = True`），结合 10Y TIPS 实际利率与近 21 日金价变动输出客观联动标签，并在 `snapshot()["gold"]` 与 `safe_snapshot()["research"]["gold"]` 脱敏透传。

### 宏观水位、流动性、板块轮动与跨资产黑天鹅冲击诊断（`macro-1.2.0`）

`signaldesk/macro.py` 定位为**市场整体的风险环境底色**，不做择时信号、不输出 0–100 黑箱总分、不预测指数点位；常规宏观红灯不自动篡改个股客观评分，仅在极端跨资产「全面流动性挤兑」时联动触发防接飞刀冷静期评级封顶。

1. **数据源与发布时间严格对齐**：免 API Key 拉取 16 条 FRED 公开序列（`WALCL`、`WTREGEN`、`RRPONTSYD`、`WRESBAL`、`SOFR`、`IORB`、`NFCI`、`ANFCI`、`BAMLH0A0HYM2`、`BAA10Y`、`VIXCLS`、`VXVCLS`、`DTWEXBGS`、`DFII10`、`T10Y3M`、`DTB3`），所有缺失标记（`.`）直接剔除、绝不前向填充。每条观测按官方发布时刻截断（`release_at <= now`）：H.4.1（`WALCL`/`WTREGEN`/`WRESBAL`）周三观测于周四 16:30 ET 才可见；`NFCI`/`ANFCI` 周五观测于次周周三 09:30 ET 才可见；`IORB` 当日 09:00 ET；其余日频序列（含 `VXVCLS` 3 个月波动率 `VIX3M` 与 `DTB3` 3 个月美债二级市场收益率）次日 09:00 ET。10 年历史分位仅使用截至当日的因果滚动窗口，样本不足返回空值；`dtb3_daily_rate_map()` 按严格发布时刻对齐输出逐日无风险利率，供回测引擎超额指标与可选闲置现金计息使用。
2. **六分项指示灯与阈值**：
   - **① 央行与财政水位**：按周三同日合成 `净流动性 = WALCL/1000 − WTREGEN/1000 − RRPONTSYD`（十亿美元，实测单位：`WALCL`/`WTREGEN` 为百万美元，`RRPONTSYD` 为十亿美元，不跨周前向填充；页面明确标注为「从业者经验口径」），配合银行准备金（`WRESBAL`）与货币市场管道利差（`SOFR − IORB`）。`SOFR > IORB` 或净流动性 13 周收缩超历史滚动 `-1σ` 亮红灯，13 周回升且管道平稳亮绿灯，其余标黄。
   - **② 金融条件（NFCI / ANFCI）**：`NFCI > 0` 且 13 周上行 `>= +0.15` 亮红灯；`NFCI > 0` 或 13 周快速上行标黄；`NFCI <= 0` 且 13 周平稳/转松亮绿灯。
   - **③ 信用利差（ICE 高收益 OAS + Moody's BAA10Y）**：因 FRED 上 `BAMLH0A0HYM2` 授权窗口仅近 3 年，样本不足 2,200 日时自动以 40 年完整的 `BAA10Y` 计算 10 年因果分位并透明标注。13 周走阔 `>= +100bp` 或 10 年分位 `>= 80%` 亮红灯；10 年分位 `< 10%` 标黄警示信用过热（López-Salido et al. 2017）；其余亮绿灯。
   - **④ 利率与曲线**：10Y 实际利率 `DFII10` 近 21 日急升 `>= +50bp` 亮红灯；`10Y − 3M < 0` 或近 6 个月内曾倒挂（提醒「倒挂解除≠风险解除」）或实际利率 21 日上行 `>= +25bp` 标黄；其余亮绿灯。
   - **⑤ 趋势与广度（全市场基准与 11 大 GICS 板块 ETF）**：通过 LongPort 只读获取 6 只核心基准（`SPY`/`QQQ`/`RSP`/`IWM`/`HYG`/`IEF`）以及美股 11 大标普一级行业 ETF（`XLK`/`XLY`/`XLC`/`XLF`/`XLI`/`XLE`/`XLB`/`XLRE`/`XLV`/`XLP`/`XLU`）与 `SOXX` 半导体前瞻日线，统一独立存于 `macro-live-fwd-v3` 缓存分区（绝不混入用户 `portfolio:live`，也不拿自选池冒充全市场广度）。将 **11 大板块站上 MA50/MA200 与跑赢 SPY 广度**（大盘多头但 `<= 40%` 板块站上 MA50 时判定「窄幅抱团背离」触发黄灯与警报）及 **进攻/防御风格比值**（`XLY/XLP`、`XLK/XLU` 与 `HYG/IEF` 共振判定「进攻扩散 / 结构分化 / 防御避险」）严格因果并入本项。`SPY` 跌破 MA200 且 `HYG/IEF` 13 周下行或 `QQQ` 同步跌破 MA200 亮红灯；`SPY >= MA200` 且广度与风险偏好无显著背离亮绿灯；其余标黄。
   - **⑥ 波动与美元**：除 `VIX > 25` 或方差风险溢价 `VRP = VIX² − (SPY HV20)² < 0` 外，新增期权波动率期限结构比值 `VIX / VIX3M`（`VIXCLS / VXVCLS`）：`VIX / VIX3M > 1.0`（近月恐慌倒挂）直接亮红灯并触发警报，`>= 0.95`（趋平警戒）或广义美元 `DTWEXBGS` 13 周急涨 `>= +5%` 或 `VIX >= 20` 标黄，其余亮绿灯。当信用利差与波动双红灯时额外触发流动性螺旋提示（Brunnermeier & Pedersen 2009）。
3. **跨资产共振雷达与黑天鹅冲击诊断（`compute_cross_asset_shock`）**：
   - 在独立分区 `macro-live-fwd-v3` 扩展 `IBIT.US`（比特币现货 ETF）、`TLT.US`（长期美债）、`GLD.US`（黄金 ETF）与 `COPX.US`（铜矿/工业金属参照），与 `SPY`/`SOXX`/`HYG`/`DTWEXBGS` 按共同交易日交集严格对齐（绝不前向填充，绝不混入自选池）。
   - 计算 **Kritzman et al. (2011) 跨资产主成分吸收率（Absorption Ratio）**（20 日 vs 60 日标准化相关矩阵前 2 主成分方差解释占比；`>= 80%` 或 20 日较 60 日骤升 `>= +12pp` 且 `>= 72%` 标为高脆弱共振）、4 组关键跨资产 20/60 日滚动相关性突变及 BTC / AI / 黄金专属叙事锚（净流动性、`SOXX/SPY`、实际利率、金股比 `GLD/SPY`、金铜比 `GLD/COPX` 与黄金-实际利率背离）。
   - 按客观跨资产方向指纹将剧烈波动定性为 4 种冲击场景：`liquidity_crunch`（全面流动性挤兑：股/币/金同跌）、`risk_off_flight`（避险/地缘衰退：金债同涨而风险资产回撤）、`reflation_rate_shock`（再通胀利率杀估值：实际利率急升或长债抛售压制长久期成长）与 `crowded_unwind`（局部拥挤度踩踏：仅 AI 或 BTC 急跌且信用与市场广度未失控），其余为 `calm` 平稳态。
4. **四象限与红灯水位**：由「流动性轴（①+②+③ 任一红灯或净得分为负判定偏紧）× 趋势轴（⑤ SPY 相对 MA200）」合成「顺风 / 背离 · 警惕见顶 / 修复 · 观察见底 / 逆风」四象限，并以「红灯数 / 6」展示下行风险水位。刻意不纳入 2020 年口径断点的 M2 与滞后近 1 个月的 FINRA 融资余额。
5. **脱敏边界**：`safe_snapshot()` 白名单仅透传脱敏 `macro_regime`（版本、来源、观测日、四象限、红灯计数、警报、实际利率、`vix_term` 期限结构、`sectors` 板块摘要、`cross_asset` 冲击诊断与六分项灯色/主指标/分位），不含账户与持仓隐私；官方本地 Agent 保持纯手动触发。

### 夜盘、盘前与盘后独立行情及跳空预警（`ext-1.0.0`）

`signaldesk/extended_hours.py` 融合 LongPort 只读 `enable_overnight=True` 推送与 `SecurityQuote` 中的 `overnight_quote`、`pre_market_quote`、`post_market_quote` 分段行情，严格遵循「展示与前置预警融合、常规日线计算隔离」原则：

1. **常规盘绝对隔离**：盘外实时推送走独立的 `extended_quote` 通道（仅更新 `quote["extended"][session]` 并防乱序旧时间戳回退），**绝不覆盖常规盘主价 `quote["last"]`**，也不混入日线 K 线、均线/MACD/ATR、波浪拐点、`forecast` 点位与 5 级买卖评级或常规盘 `EventEngine.price()` 触发。
2. **活跃盘外时段筛选**：仅采用时间戳严格晚于最近一次常规收盘且不晚于当前时刻（允许 120 秒钟差）的分段作为活跃盘外行情；盘中常规交易时段（`market.session == "regular"`）自动抑制盘外实时预警，仅保留参考记录。
3. **流动性门控与前置预警**：
   - 成交额 `>= 2,000 万美元` 标为「放量充分」，`>= 100 万美元` 标为「成交活跃」，`< 100 万美元` 标为「成交偏薄」。
   - 相对最近常规收盘涨跌幅 `>= ±3%` 为显著跳空、`>= ±6%` 为大幅跳空，并同步预检个人计划失效价/目标价、波浪前低失效位/前高反转位与参考买卖点穿越。
   - 若盘外成交额 `< 100 万美元`（流动性偏薄），预警级别强制降级为 `info` 并显式提示谨防小单虚晃。
4. **近 20 日隔夜 vs 日内拉锯联动（`tug_of_war`）**：结合前复权日线统计近 20/60 日累计隔夜收益（昨收→今开）与盘中收益（今开→今收，Lou, Polk & Skouras 2019）。当标的呈现「高开低走特征」（近 20 日隔夜累计 `>= +4%` 且盘中累计 `<= -4%`）并在当前盘外高开 `>= +1.5%` 时，自动追加防追高预警并将 `positive` 收敛为 `warning`。
5. **脱敏透传**：`safe_snapshot()` 白名单透传独立的 `extended_hours` 摘要（时段、价格、跳空%、成交额、流动性分级、触发明细与 `tug_of_war`），供手动复核在开盘前结合跳空做预案参考。

### 严格因果学术因子组（`factors.py`）

`signaldesk/factors.py` 仅使用本机已确认前复权日线与 `macro-live-fwd-v3` 中的 `SPY` 基准日线进行零未来函数计算：

1. **残差动量信息比（`residual_mom_z`）**：对齐近 `60–252` 个共同交易日，采用 Blitz et al. (2011) 扣市场 `Beta` 不扣自身 `Alpha` 的特质超额收益口径，剔除近 `21` 日短期反转窗口后输出标准化信息比（$\sum (r_i - \hat{\beta} r_m) / (\sigma_e \sqrt{L})$）。
2. **蛙跳动量 / 信息离散度（`info_discreteness` / `id_label`）**：按 Da, Gurun & Warachka (2014) 计算 $ID = \text{sign}(R) \times (\%\text{下跌日} - \%\text{上涨日})$，在正收益时区分「连续慢牛」（`ID <= -0.10`）、「节奏均衡」与「脉冲跳涨」（`ID >= +0.05`），负收益且 `ID <= -0.10` 标为「持续阴跌」。
3. **52 周高点比（`high_52w_ratio`）**：George & Hwang (2004) `close / high_52w` 锚定比，统一覆盖个股与 ETF。
4. **三维尾部、波动跃升与组合隐形同源风险**：融合隔夜跳空与日内振幅的 **Yang-Zhang 10/20/60 日无偏年化波动率**（`yang_zhang_hv10_pct` / `yang_zhang_hv20_pct` / `yang_zhang_hv60_pct`）及 **短长波动加速比 `vol_accel_ratio = HV10 / HV60`**（`>= 1.6` 标记 `vol_regime_shift` 波动状态切换）、`SPY` 下跌日条件敏感度 **下行 Beta**（`downside_beta`）、近 21 日最大 5 日均值涨幅 **`MAX5` 彩票过热**（`max5_21d_pct` / `lottery_overheated`）、**近 60 日已实现偏度**（`realized_skew_60d`）与 **20 日 `Amihud` 非流动性冲击**（`amihud_20d`）。另提供 `compute_portfolio_correlation_risk()` 基于看板内标的（前 24 只）近 60 个交易日前复权收益率相关性矩阵特征值计算**有效独立风险因子数**（Participation Ratio，$(\sum \lambda_i)^2 / \sum \lambda_i^2$）与高相关聚簇配对（`r >= 0.72`），严格零持仓股数与成本隐私输入。

日线图、评分及发给模型的技术证据共用同一条**前复权（`AdjustType.ForwardAdjust`）**计算序列：最新收盘价与真实市场价、持仓成本、计划止损/目标价完全同口径，同时历史拆股、合股与除息自动平滑回溯，消除虚假断崖跳空。增量拉取如检测到重叠交易日收盘价变动超过 `0.5%`（发生新拆股/合股/大额除权），系统自动触发全量前复权重写并重建指标。盘口报价可能比最近的日线收盘更新，两者分别标时。

## 最新行情实时试算（Live Evaluation）

默认「收盘确认」口径严格锚定已确认收盘日线，用于长期复核、事件告警与历史归档，避免盘中毛刺污染纪律。同时看板提供「**最新行情试算**」一键切换（`GET /api/stock/{symbol}/live-eval`）：将当前最新盘中实时 OHLCV（或非盘中的盘前/盘后/夜盘有效价格）临时追加为未收盘试算 K 线，复用完全同一套 `enrich → summarize → compute_wave_trend → compute_fund_metrics → compute_forecast` 规则引擎实时评估日线评分变化、5 级评级变化、参考买卖点、止损位、波浪通道与当日均线/RSI/MACD 预览。试算结果仅存内存缓存，绝不写入数据库或触发正式告警。

## 独立风险与通知

波动偏高(ATR/price>4%)、偏离MA20超过2ATR、RSI极值、停牌、数据缺失和盘外流动性分别展示。盘外机会额外要求价差<=0.5%、完整15分钟成交额>=100万美元；缺盘口不能自动通过。风险事件不会被机会过滤器压掉。

普通融合事件按同股/仓位类别/周期/时段状态变化产生，同类冷却30分钟，状态及冷却跨重启保存。首次加载建立基线；重连补齐的旧K线标为历史事件，不作为新机会。当前工作台只对纳入长期计划且数量已核对的股票产生提醒。混合仓原有关键价仍归原短线部分，长期复核使用单独设定的价格。

长期仓普通变化进入收盘后10分钟摘要，结构转弱和关键价风险及时处理。盘中使用新鲜的常规时段报价检查长期计划价，收盘复核使用最近完成日线的收盘价。QQ 普通事件等待 30 秒合并，重要风险优先发送。暂停普通提醒后重要风险仍继续。

## 证券分类与 ETF/指数基金专属口径（instruments）

`signaldesk/instruments.py` 通过精确代码映射表与券商名称/代码规则确定性区分单一上市公司（`stock`）与各类基金/ETF：

- **宽基 / 风格 / 区域 / 多资产指数 ETF**（`broad_etf`，如 `QQQ`、`SPY`、`DIA`、`EWT`、`ALLW`）与 **行业/主题 ETF**（`sector_etf`，如 `SOXX`、`XME`、`COPX`、`DRAM`、`SHLD`）及 **商品/债基 ETF**（`commodity_etf`，如 `GLD`、`SLV`、`USO`、`TLT`）：持有成分股篮子或实物/期货资产，券商接口对基金主体计算的 `PE TTM` / `PB` 极易失真（例如实盘中 `QQQ` 返回 `-6.88x`、`SOXX` 返回 `0.79x`、`GLD` 返回 `18.44x`）。系统自动停用单股 PE/盈利收益率/股债利差与「亏损警示」逻辑，改用严格因果计算的**近 1 年（252 日）距 52 周高点回撤**、**近 1 年价格分位**、**20/60 日年化历史波动率（HV20/HV60）**、**近 1 年最大回撤**、**相对 MA200 偏离**及**美国财政部 10Y 美债 21 日变动**进行评估（权重：`技术结构 40%`、`回撤与宏观 25%`、`点位赔率 25%`、`风险控制 10%`）。
- **杠杆与反向 ETF**（`leveraged_etf`，如 `TQQQ`、`QLD`、`SOXL`、`SQQQ`、`SOXS`、`SNXX`、`MUU`、`YINN`、`YANG`）：权重调整为 `技术结构 45%`、`波动与回撤 20%`、`点位赔率 20%`、`杠杆风控 15%`（按年化波动率扣分体现每日再平衡损耗）。其中**反向做空 ETF** 触发专属护栏：行动标签标为「对冲观察」，评级上限封顶 `hold`（不输出长期买入评级）；**正向杠杆 ETF** 评级上限封顶 `buy`（不出 `strong_buy`）并附带复利波动损耗警示。
- **Codex 脱敏隔离**：对 `is_fund = True` 的标的，`safe_snapshot()` 显式透传 `instrument` 与 `fund_metrics`，并将失真的基金主体 `pe_ttm`/`pb`/`earnings_yield_pct`/`yield_gap_pp` 置为 `None`，防止误导模型按公司财报分析 ETF。
- **前复权拆股消除**：自 `live-fwd-v3` 起日线统一采用 `AdjustType.ForwardAdjust`（前复权）口径，自动平滑消除拆股（如 `SOXX`、`NVDA`、`SNDK`、`AVGO`）与合股（如 `SQQQ`、`SOXS`、`YANG`）造成的虚假跳空，并在后续除权日自动触发全量重对齐。

## 综合研判状态（verdict）与官方本地 Agent 分工

每只股票在 `Monitor.stock()` 实时汇总生成确定性的 `verdict` 结构，用于在看板直观回答「当前怎么看、下一步看什么」：

1. **行动标签与优先级（0–9，大白话直译 + `action_meaning` 悬浮释义）**：`0` 跌破止损（已确认收盘 <= 长期失效价）→ `1` 触及目标（收盘 >= 长期目标价）→ `2` 仓位待核（券商股数与本地分类不一致）→ `3` 亏损警示（有效 PE TTM <= 0）→ `4` 转弱警惕（持仓且日线偏弱或风险 >= 2 项）→ `5` 关注买点（观察股且偏强无风险）→ `6` 趋势向好（持仓且偏强无风险）→ `7` 持有观察 → `8` 弱势观望 / 震荡观望 → `9` 数据不足 / 未入长期。
2. **三支柱与通俗维度说明**：同步输出「计划价位」「估值利率」「日线结构」三项紧凑状态，并将趋势（MA200 与 EMA20/50 相对位置）、动量（RSI14 区间与 MACD 柱方向）、量价（RVOL 倍数与涨跌）翻译为直白中文短语。
3. **与多 Agent 长期复核（`agent_bridge` / `codex_bridge`）的职责分工**：
   - 仅采用**官方公开支持的本地调用协议**，严禁使用任何非官方包装器、屏幕抓取或未公开接口：
     - **Google Antigravity CLI（`antigravity`）**：通过官方 `agy acp` 子命令启动 **Agent Client Protocol (ACP)** JSON-RPC 2.0 over stdio 会话（`initialize` → `session/new` → `session/prompt`），握手时显式声明 `clientCapabilities.fs = {readTextFile: false, writeTextFile: false}` 与 `terminal: false`，并对任何 `session/request_permission` 请求自动返回 `reject_once` / `cancelled`，确保 100% 零副作用只读运行。
     - **OpenAI Codex CLI（`codex`）**：通过官方非交互 `codex exec` 子命令配合 `--ignore-user-config --ephemeral --output-schema` 与最小隔离只读目录权限运行（不使用第三方社区 `codex-acp` 适配器）。
   - 所有 Agent 复核均强制为**纯手动触发**（`automatic = False`），仅在用户主动点击「生成复核」时发送经 `safe_snapshot()` 白名单过滤的脱敏快照。自阶段 3 起 AI 复核严格采用**持仓无关（`position_agnostic: true`）精简标准化输出**（`stance_tag` 立场标签 + `<= 95` 字精炼结论 + 2–3 条关键价格锚位 `key_levels` + 3 条量化证据 + 2–3 条核心风险 + 2–3 条可验证确认条件），不再向模型传入或讨论持仓仓位比例与模拟账户持仓状态，且通过 `AnalysisResult.strict_output_schema()` 兼容 OpenAI Structured Outputs 严格模式。

## 波浪理论与趋势交易结构（wave_trend）

每只股票由 `signaldesk/wave_trend.py` 的 `compute_wave_trend()` 基于连续已确认常规时段日线尾部序列（要求 `>= 60` 根且收盘价与 `ATR14` 有效）执行严格因果计算，输出 `trend`（道氏结构与线性回归平行趋势通道）与 `wave`（艾略特波浪识别与斐波那契测算）：

1. **严格因果摆动拐点（中级波浪 ATR 自适应 ZigZag）**：仅按时间从左到右顺序扫描已确认 K 线，反转阈值采用面向美股中长期复核的中级波浪滤网 `max(2.8 × ATR14_i, 6.5% × close_i)`（参考 Frost & Prechter 中级浪尺度、Lunde & Timmermann 2004 与 Pagan & Sossounov 2003 股市拐点过滤实证，有效滤除 4%–5% 的次级毛刺震荡；ATR14 预热期内使用截至当日的因果滚动波幅均值）。只有当后续 K 线反向突破阈值时才确认拐点（`confirmed = True`），当前尚未反转的末端极值单独标记为 `confirmed = False`（图上以虚线与 `*` 区分），严禁未来数据泄露；对相邻同向确认拐点标注道氏结构 `HH` / `HL` / `LH` / `LL`，最多保留最近 `16` 个拐点并输出实际自然日跨度（`span_days`）与波浪级别标签（`degree_label`）。
2. **线性回归平行趋势通道与方向判定**：对最近 `min(len, 126)` 根（约 6 个月，与 K 线默认看盘视图及 126 日筹码分布同频）连续有效常规日线拟合普通最小二乘回归中轨 `mid(t)`，取 `max(1.75 × σ_resid, P88(|resid|), 1.25 × ATR14, 2% × close)` 作为平行通道半宽，确保上下轨满足 `lower < mid < upper`；综合道氏高低点偏向、`MA20/MA50/MA200` 排列与 20 日通道斜率判定 `上升趋势` / `下降趋势` / `箱体震荡`，计算收盘价在通道内的相对分位 `channel_position_pct`、突破确认位 `breakout_level`（前高）与趋势结构防守/反转位 `invalidation_level`（多头前低 / 空头前高）。
3. **艾略特波浪铁律校验与诚实降级**：从尾部因果拐点匹配上升/下降推动浪（`0→1→2→3→4→5` 或进行中的 2/3/4 浪）及三浪调整结构（`0→A→B→C`），严格校验三条核心规则（浪 2 不破浪 1 起点、浪 3 非最短推动浪、浪 4 不与浪 1 价格区间重叠），并输出关键斐波那契测算位（`0.618 / 1.0 / 1.618`）。若近期拐点未形成清晰浪型，绝不强行套用 1–5 浪，诚实标记为 `箱体整理 / 待定浪` 并仅展示客观高低点结构与趋势通道。
4. **脱敏边界与免责属性**：`safe_snapshot()` 仅透传脱敏的 `wave_trend` 方向、浪型阶段与结构位摘要，不含账户与仓位隐私；所有波浪与趋势通道结果仅作客观结构复核参考，不构成投资建议。

## 点位预测、5 级买卖评级与动态风险预算（forecast）

每只股票由 `signaldesk/forecast.py` 的 `compute_forecast()` 基于已确认日线序列、技术摘要、严格因果学术因子、波浪结构位、估值/美债研究上下文、宏观大势与长期计划价进行确定性因果计算，输出 `levels`（参考买卖点与防守止损）、`rating`（5 级综合评级）与 `risk_budget`（波动率与宏观联动风险预算及 60 日移动保护）。

1. **前置因果条件**：仅截取最近一段无中断的连续有效常规时段（`regular`）日线尾部序列，要求连续有效常规日线 `>= 60` 根、`summary.valid == True`、`summary.confirmed_price_available == True`、`close >= 0.05` 且 `ATR14 > 0`。历史不足、缺交易日断档切断预热或行情失效时，诚实返回 `levels.available = False` 与 `rating.code = "unavailable"`（`暂不评级`）。
2. **严格因果 126 日筹码分布（`volume_profile`）与共振防守/突破点位**：
   - 基于最近 `min(len, 126)` 根有效有量常规日线（最少 40 根、无量时诚实返回 `available = False`）划为 28 档价格桶，每根 K 线成交量按以典型价 `(H + L + 2C) / 4` 为峰值的三角核分配至 `[low, high]` 覆盖桶并施加 90 交易日半衰期温和衰减；计算主筹码峰 **`POC`**、70% 价值区 **`VAL–VAH`**、局部高量支撑/压力峰 **`support_hvn / resistance_hvn`**、低量真空 **`lvn_price`**、筹码集中度及获利/套牢盘占比。
   - **去重锚点与严格单调约束**：在均线（`MA20 / MA50 / MA200`）、布林带、20/60 日高低点、波浪前高/前低与枢轴位基础上，高优先级融入筹码锚点（`POC / VAL / VAH / 上下筹码峰`），经 `math.floor(close * 100) / 100` 与两位小数舍入后强制满足：
     `0 < stop_loss < buy_low < buy_high <= close < sell_low < sell_high`
   - **核心突破位（`breakout_level`）与核心防守位（`defense_level`）**：分别综合「波浪前高 + 筹码价值区上沿 VAH / 上方筹码峰 + 箱体上沿」与「筹码价值区下沿 VAL / 下方筹码峰 + 波浪前低 + 60 日移动保护位」计算，并在近距（`<= max(0.85×ATR14, 1.8%×close)`）多维重合时显式标记为「共振突破 / 共振防守」；同时在 `safe_snapshot()["forecast"]["volume_profile"]` 与 `levels` 中脱敏透传摘要。
3. **正交四维加权 5 级评级（消除二次扣分）**：
   - 维度与基准权重：`技术结构`（个股/普通 ETF 40%，杠杆 ETF 45%：在日线 `summary.score` 基础上叠加残差动量 `residual_mom_z`、FIP 趋势连续度 `id_label` 与 `52W` 高点比 `high_52w_ratio` 修正）、`估值利率`（个股 30%，融合名义股债利差 `yield_gap_pp` 与 10Y TIPS 实际利率利差 `real_yield_gap_pp`；ETF 改为近 1 年回撤分位与 10Y 变动）、`点位赔率`（个股 20%，普通 ETF 25%，杠杆 ETF 20%）、`风险控制`（个股/普通 ETF 10%，杠杆 ETF 15%：彻底移除对日线已计入的 `RSI`/`MA20 偏离` 的重复扣分，正交评估 `MAX5` 彩票过热、`downside_beta`、Yang-Zhang 60 日年化波动率、`Amihud` 非流动性与高换手拥挤）。若估值数据缺失或过期，其余有效维度权重自动归一化至 100%。
   - 五级映射：`>= 78` `strong_buy`（强烈买入，5 星）、`>= 64` `buy`（建议买入，4 星）、`>= 46` `hold`（中性观望，3 星）、`>= 32` `reduce`（谨慎减持，2 星）、`< 32` `sell`（建议卖出，1 星），并依估值/利率新鲜度与独立风险数给出置信度（`高` / `中` / `低`）。
4. **保守风控护栏（评级上限封顶）**：
   - 跌破个人计划失效价（`close <= long_plan.stop`）：评级上限封顶为 `reduce`（谨慎减持）。
   - 有效滚动市盈率为负（`pe_ttm <= 0`）：停用失真的负 PE 盈利收益率与股债利差算式，执行严格因果分层（`classify_unprofitable_profile`）：
     - **困境亏损警示（`distressed`）**：负净资产、弱势趋势、小市值/低流动性或高尾部波动，估值分保持低位，行动标签标为红色 `亏损警示`；一般封顶 `hold`，严重困境（负净资产或空头弱势）封顶收紧至 `reduce`。
     - **未盈利·趋势观察（`growth_observing`）**：净资产为正、大市值或高流动性、日线趋势偏强且无彩票过热，估值切换至低权替代口径（PB/总市值/52W 高点比/波动/残差动量），行动标签细化为琥珀色 `未盈利·观察`；默认保持 `hold` 上限，仅在「设置 → 融合规则」手动开启 `allow_unprofitable_growth_buy` 后最高评至 `buy`，且任何未盈利公司**永不输出 `strong_buy`**，并在估值卡与 `safe_snapshot()` 中显式提示核对财报营收增速、现金跑道与稀释风险。
   - 技术处于空头弱势结构（`state == "weak"` 且 `trend < 25`）：评级上限封顶为 `hold`（中性观望），暂停给出买入提示。
   - 近月单日急涨彩票过热（`lottery_overheated == True` 且 `close > MA20 + 2 × ATR14`）：评级上限封顶为 `hold`（中性观望），防止追高回落。
   - **极端波动「防接飞刀」冷静期护栏（`cooling_off`）**：近 3 个交易日出现单日跌幅 `>= 3.0 × 前一日ATR14` 且尚未反包暴跌日最高价、`vol_regime_shift == True` 叠加近 5 日跌 `<= -4%`，或全市场触发 `liquidity_crunch`（全面流动性挤兑）时，均将评级上限封顶至 `hold` 并追加冷静期警示（绝不篡改客观 `rating.score` 与参考买卖价位），并引导用户手动触发官方本地 Agent 辨析一次性流动性错杀还是长期基本面范式拐点；其中 `cooling_off` 显式区分个股级冲击（`stock_shock`）与仅宏观红灯（`macro_only`）——左栏仅对 `stock_shock == True` 的观察标的标为 `巨震冷静`，仅宏观挤兑红灯时保留各标的原本的 `弱势观望`/`震荡观望`/`持有观察` 结构差异，仅将原本 `关注买点` 的强趋势观察股转为 `暂缓低吸`。
5. **波动率参考敞口与 60 日峰值移动保护（`risk_budget`）**：
   - 基于目标 `20%` 年化波动率与个股 Yang-Zhang 波动率测算波动率缩放系数 `vol_scale = clip(20% / YangZhangHV, 0.25, 1.25)`，联动 `macro-1.0.0` 红灯计数（红灯 `>= 4/6` 乘 `0.70`、红灯 `3/6` 乘 `0.85`）输出纯参考性的建议敞口系数 `suggested_exposure_ratio`（绝不篡改客观买卖点或方向）。
   - 同时输出近 60 日客观峰值 `peak_60d` 与 `2.5 × ATR14` 动态回撤保护位 `trailing_stop = max(0.01, peak_60d - 2.5 × ATR14)`，仅作防盈利回吐参考，不替代个人长期固定失效价。
6. **脱敏边界与参考属性**：`safe_snapshot()` 白名单透传脱敏的 `academic_factors`、`rating`、`levels` 与 `risk_budget`，严禁包含股数、成本、资产净值与账户标识。输出均带免责说明，仅供复核参考，不构成投资建议。

## 回测一致性与缓存

- 内置单次、增强层对照、参数扰动和多起点的策略与买入持有基准共用逐日账本。每个窗口重新初始化现金和持仓。超额买入按整股、整手或显式步长求含费后能负担的最大数量。卖出净额允许为负，现金不足以补差时整笔拒绝。
- 本金及费用按 `capital_currency` 计，默认 USD。港股需明确选 HKD，沪深 A 股需选 CNY。不同币种分开核算，缺少历史汇率时不生成合并净值。盘外请求在读取缓存前拒绝。
- 检测到复权漂移时隔离增量。完整重拉须覆盖旧交易日、末日不倒退且无未复权断点，日线与来源在同一事务内替换。失败时保留原数据，后台按重试周期补取。
- 结果键覆盖行情及基准历史内容、来源、宏观序列、撮合与策略配置、脚本摘要和规则版本。脚本在受理时固定源码。历史实验与当前输入不一致时只能回看，`date_diff` 和 `stale_bars` 均不算精确命中。
- 内置、矩阵、脚本三类磁盘缓存分别保留至多 40、30、60 条，每类另限 256 MiB，读取更新最近使用顺序。回测日线、仿真快照和索引按已存 JSON 的 UTF-8 字节数合计，达到 512 MiB 提醒。判断使用原始字节数，看板摘要最多复用 20 秒。SQLite 文件、WAL、内存缓存及实验账本元数据不计入。自动淘汰不动已保存实验，设置页和清理工具手动清理会删除实验完整快照并保留元数据。清理前已受理的任务不能将旧结果写回缓存。

## 策略与回测引擎口径（`bt-2.0.1`，含 `bt-1.2.0` 横截面轮动与开放式 Python 策略引擎）

`signaldesk/backtest.py`、`signaldesk/execution.py`、`signaldesk/script_runner.py`、`signaldesk/_script_worker.py` 与 `signaldesk/factor_eval.py` 协同提供彻底独立于看盘页的纯只读历史策略回测与因子体检引擎（模拟组合存储于 `strategy_portfolios:{mode}`，回测临时历史日线独立缓存于 `backtest-live-fwd-v3` / `backtest-demo`，实验记录存于 SQLite `backtest_experiments`，绝不污染实盘持仓、自选与告警）。

### 1. 内置 10 套策略与 7 项学术/宏观增强层

- 内置 6 套精选实战策略（`wave_pullback`、`level_band`、`wave_breakout`、`fusion_score`、`ma200_trend`、`rsi_bb_pullback`）+ **进阶横截面轮动策略 `cross_section_rotation`**（按月/季/周期以 `mom_12_1` 12-1 动量 / `low_vol_60d` 60 日低波动 / `residual_mom` 残差动量对标的池横截面排名持有前 `top_n` 只，可选 Antonacci 双动量绝对趋势过滤）+ 基线 `buy_and_hold` + 2 套经典对照（`macd_cross`、`donchian_20_10`），配套 7 项默认关闭的学术/宏观增强层。

### 2. 逐日成交反馈账本、真实资金与长桥官方费率/滑点（`execution.py`）

- **撮合与逐日反馈规则（`PortfolioLedger`）**：支持全组合目标权重 `{symbol: weight}`（纯多头零杠杆：`0 <= w <= 1`、`sum(w) <= 1.0`，非调仓日传 `None` 保持自然漂移）与显式单标的分批建仓/退出指令 `{"orders": [...]}`（未提及标的保持原有股数不动）；统一在 **`T` 日开盘**撮合 `T-1` 日收盘指令（先卖后买），收盘后向脚本 `BarContext` 暴露截至当日的模拟现金、持仓、均价、实际权重、`last_fills`、`unfilled_orders` 与 `tranches`；
- **默认资金与股数取整**：新回测统一默认 **`initial_capital = 5,000` 美元** 与 **`share_rounding = "lot"`**（美股 1 股、港/A 股整手，**默认不买碎股**；扣费后不足 1 股/1 手保留现金并记录未成交原因，绝不自动切换碎股）；显式启用 `fractional` 时支持 `Decimal` 精确 `qty_step` 向下量化；常规盘日线为默认且唯一支持的 `session_mode = "regular_daily"`（免代理免费源缺少历史 23h 分时数据，`extended_24h` 诚实返回不可用）；
- **长桥香港官方费率与自定义费率**：默认采用 `longbridge`（长桥香港官方标准费率 `lb-hk-2026.1`：美股 `$0.0049/股` 最低 `$0.99` + 平台 `$0.005/股` 最低 `$1.00` + 交收 `$0.003/股` + 卖出 SEC/TAF；港股 0.03% 最低 `HK$3` + 平台 `HK$15` + 双边 0.10% 向上取整印花税 + 结算/监管费；A 股 0.03% + 平台 `¥15` + 卖出 0.05% 印花税 + 过户/经手证管费）与 `longbridge_promo`（终生免佣档，佣金 `0`、平台费与第三方规费照常），同时保留 `fixed_bps` / `us_tiered` / `hk_tiered` / `cn_a_share` / `auto` 及脚本/面板非对称 `custom_fee`；滑点支持 `none` / `fixed_bps` / `amihud`；
- **FRED `DTB3` 无风险利率**：启用 `use_dtb3_rf` 后，Sharpe / Sortino / CAPM Alpha 使用按官方发布时间严格因果对齐的 `DTB3` 3 个月美债日化利率作为无风险基准；启用 `cash_interest` 后闲置现金按 `DTB3` 计息（默认关闭以保持纯价格对比）。

### 3. 16 因子横截面体检与板块集中度归因（`factor_eval.py`）

- 剔除早期 `fusion-1.1.0` 已淘汰的 4 项冗余指标（`zscore20`、`rank20`、`corr20`、`volume_v1_1d`），统一归类为 `技术:`（3 项）、`学术:`（8 项）与 `经典:`（5 项：`mom_12_1`、`rev_1m`、`neg_low_vol_60d`、`neg_beta_126d`、`ma200_dist_pct`）共 16 项因子，采用纯 NumPy 矩阵化与 SQLite 批量读取加速计算，对每项因子输出 5/10/20/40/60 日 RankIC 衰减曲线、20 日 ICIR / t 统计量 / 胜率、Q1–Q5 五分位年化收益与 Q5−Q1 多空价差、20 日秩自相关与换手率；
- 结合 `instruments.py` 的 GICS 板块映射（`SYMBOL_SECTOR_MAP` / `sector_for_symbol`）输出**按板块拆解的板块内 RankIC** 及 **Top-20% 高分池板块集中度（HHI、主导板块占比、相对全池超配倍数 `overweight_ratio` 与扎堆告警）**。

### 4. 开放式本地 Python 策略引擎、三层安全沙箱与因果抽查（`script_runner.py` / `_script_worker.py`）

- **脚本目录与协议**：默认位于**项目根目录 `strategies/*.py`**（已被 `.gitignore` 忽略，不入 Git），支持在「设置 → 运行方式」或 `SIGNALDESK_STRATEGIES_DIR` 自定义本地目录（使用 `SIGNALDESK_DATA_DIR` 或测试临时目录隔离运行时自动落在 `<data_dir>/strategies/`），亦支持通过 HTTP 提交内联代码；内置 4 套模板（含 `staged_tranche_entry.py` 分批建仓/退出模板）与编辑器离线[开发手册](python-strategy-guide.md)；配置遵循逐字段优先级 `手动覆盖 > 脚本 CONFIG > 系统默认`，面板默认「根据脚本」并完整保留嵌套 `custom_fee`；两段式接口包含 `UNIVERSE` / `WARMUP_BARS` / `CONFIG`、可选 `compute_indicators(data)` 与 `on_bar(ctx)`（物理闭包切片 `BarContext` 仅暴露 `<= T` 数据与当日模拟账本，支持权重字典与显式 `orders` 分批指令）；
- **三层隔离沙箱**：① 独立短生命周期子进程（超时强杀单次 `15s` / 多起点 `45s`），环境变量经 `strategy_worker_environment()` 彻底剥离券商/QQ/Vault、全部 LLM API Key 及 `APPDATA`/`LOCALAPPDATA`/`USERPROFILE`；② AST 白名单校验拦截所有双下划线属性、帧逃逸、`pd.io`/`np.ctypeslib`/IO 调用与非白名单导入；③ 子进程在 `exec()` 前安装不可撤销的 CPython `sys.addaudithook`，运行时阻断 `subprocess.*`/`socket.*`/`ctypes.*`/`os.system`、文件写入与非标准库文件读取；
- **因果抽查**（`run_causality_check`）在评价窗口内多次截断并扰动未来量价，比较自定义指标、指令、成交、现金及持仓。结果报告截点、首个偏差及未覆盖范围，详见[脚本手册](python-strategy-guide.md)。
- **实验台账（`backtest_experiments`）**：自动落盘脚本代码哈希、假设说明、资金费率配置、因果体检状态、全区间/样本外绩效与同标的池试错轮次（Trial Count 多重检验过拟合预警）。

### 5. 六条零未来函数铁律

所有内置策略、增强层与 Python 脚本均遵循以下 6 条零未来函数铁律：

1. **信号与执行隔日解耦**：`T` 日收盘后仅用 `<= T` 的已确认 OHLCV 计算目标仓位，统一按 `T+1` 开盘价 `open[T+1]` 成交并扣除交易成本与滑点；跨市场节假日停市时采用生存区间掩码保留原持仓股数不误清仓。
2. **因果滚动波浪状态机（`wave_trend.py::rolling_wave_trend_signals`）**：单遍前向扫描并记录每个拐点的实际确认交易日 `confirmed_at_idx`，`T` 日仅读取 `confirmed_at_idx <= T` 的已确认拐点与显式 `last_confirmed_low`、`O(W)` 滚动 126 日通道；末行与 `compute_wave_trend()` 完全一致。
3. **纯价格因果点位与滚动筹码（`forecast.py::rolling_price_levels`）**：`level_band` 与 `donchian_20_10` 等区间比较门槛严格 `shift(1)`（使用 `T-1` 收盘算出的支撑/压力/止损），绝不引用券商无时间戳的当前截面基本面快照（PE/PB/市值）。
4. **因果滚动学术因子面板（`factors.py::rolling_academic_panel`）**：仅用 `[T-W+1, T]` 窗口计算残差动量（前向分段对齐 `SPY` 收益率，免疫未来 `SPY` 缺口）、FIP、Yang-Zhang 波动率、`MAX5` 与日夜拉锯；缺日断档切断预热，严禁 `ffill`/`bfill`。
5. **宏观发布时刻截断（`macro.py::rolling_macro_regime`）**：按官方 `release_datetime <= T 16:00 ET` 严格截断并做 `VIX/VIX3M` 同日交集对齐，透明标明 FRED 最新修订版本边界（`MACRO_VINTAGE_NOTE`）。
6. **破坏性前缀不变量门禁（`tests/test_backtest.py` + `tests/test_bt_v2_and_factors.py`）**：对全量 10 套内置策略、7 项增强层及 Python 脚本执行尾部截断、暴涨 10 倍、暴跌 90% 扰动测试，逐日断言截断点前信号、交易记录与策略净值 100% 一致；同步输出样本内（前 2/3）与样本外（近 1/3）对照、各增强层边际贡献、CAPM、Sortino（全样本 `T` 分母）、95% VaR/CVaR、PSR 与关键参数 ±20% 稳健性体检。

## 长桥历史额度治理与免代理多源底座（`hist-1.0.0`）

针对长桥 OpenAPI `301607` 按自然月去重历史 K 线标的数量计费的限制，`signaldesk/history_sources.py` 与 `signaldesk/service.py` 协同实现四级预算调度与大陆免代理直连多源分流：

1. **四级分层调度与 14 天半衰期查看热度**：
   - **T0 必保层**：实盘持仓（`broker_quantity > 0` / `long_quantity > 0`）、`★ 收藏` 或已设止损/目标计划价标的，自动后台维护；
   - **T1 常看层**：有效停留 `>= 2` 秒（前端 60 秒节流防刷分，仅实盘可见页写入 `history-views:live`）按 14 天半衰期衰减排名前 `hot_top_n`（默认 `25`）且符合自选分组白名单的观察标的，自动后台维护；
   - **T2 普通自选懒加载层**：启动绝不自动拉取历史 K 线，仅通过实时报价展示价格/涨跌幅，用户手动点击「加载历史 K 线」按需落盘；
   - **T3 跨月冷标的冻结层**：上月已缓存且本月未查看的普通自选跨月后自动冻结只读展示并提示「点击更新」，避免月初白耗新月长桥名额（即使用户点开停留 2 秒转为 T2，在未更新至最新应收盘日线前始终保留手动更新入口）。
2. **自然月已用名额复用与软上限**：持久化 `history-used:{YYYY-MM}`；本月已用集合内标的增量更新 0 额外名额消耗；集合外新标的受后台自动拉新软上限（默认 `80` 只）保护，手动点击或满额时可自动降级至公开源。
3. **大陆免代理直连前复权源与混合分流**：
   - **主公共源**：东方财富 `push2his.eastmoney.com`（`fqt=1` 原生前复权，`trust_env=False` 直连，搜索解析 `em-secid-map` 兼容 `BRK.B`/`BF.B` 与补零港股，A 股手数 `×100` 转股，`0.9s` 串行节流）；
   - **热备公共源**：腾讯证券 `web.ifzq.gtimg.cn`（`qfq` 原生前复权，长周期带重叠 2 年分段拼接且强制近期窗口成功才有效，A 股 `×100` 转股）；
   - **混合职责**：默认将 **22 只宏观基准 ETF**、**沪深 A 股与港股日线** 及长桥 `301607` 满额降级分流至公开直连源；**回测临时试测标的（`backtest-live-fwd-v3`）强制锁定仅走东财/腾讯免代理源（绝不回退长桥）**；长桥专精实时报价、夜盘/盘外、持仓/自选、估值与 T0/T1 核心美股（长桥偶发 `301606` 临时限流对已有同源缓存等待冷却不震荡切源）。
4. **两条数据一致性红线与未复权拆股断点检测**：
   - **严禁单标跨源混拼**：按 `(resolved_source, symbol)` 持久化记录 `history_provider`（`history-providers:live`）；同源增量仅拉取增量；一旦切源强制全量拉取、校验最小有效样本数与末日不显著倒退后原子 `replace_bars()` 整段替换；
   - **严格因果收盘门禁**：所有公开直连源日线均经 `calendar.py` 校验 `ts in cal.sessions` 与 `bar_end(open_utc, "day", market) <= now`，当日盘中未收盘 K 线与日历越界日期绝不落盘；
   - **未复权拆股断点检测（`detect_unadjusted_split_gaps`）**：对已确认常规日线检测贴近常见拆股/合股比例（`1/2, 1/3, ..., 2, 3, ...`）且隔夜跳断平滑、盘中波幅温和（`<= 8%`）、前后 3 日中位数台阶持续的未复权断点（如 2025-12-05 `XLK/XLY/XLU/XLB` 2:1 未复权台阶，绝不误判已连续复权的 `XLE` 或盘中巨震）；拉取阶段自动跳过带断点候选源，回测与多起点矩阵对受影响窗口显式告警/标为数据不足。

## 回测口径统一、多起点矩阵与 Agent 工作台接口（`bt-2.0.1`）

> 注：早期受限的 3 行表达式 `custom_script` DSL 已移除（历史 SQLite 中的旧组合读取时自动回退至 `wave_pullback`），全面升级为 `bt-2.0.0` 开放式本地 Python 策略引擎与实验研究平台。

1. **看板与回测核心口径统一与边界**：
   - **波浪趋势投票**：`wave_trend.py` `compute_wave_trend()` 趋势投票仅取最后 4 个已确认拐点（与 `rolling_wave_trend_signals()` 完全一致），同时保留末端未确认拐点用于图表绘制；
   - **宏观看板与滚动回放统一**：`rolling_macro_regime()` 与 `compute_macro_regime()` 共用同一套六分项亮灯规则（含 `WALCL−TGA−RRP` `-1σ` 与 `SOFR−IORB > 0`、`NFCI`、`HY OAS / BAA10Y` 10 年分位与 `<10%` 过热、`DFII10` 与 `T10Y3M` 倒挂、`SPY/QQQ/RSP/IWM/HYG/IEF` + 11 板块广度与进攻防御风格、`VIX/VIX3M` 与 `SPY HV20` VRP）；缺数项显式计入 `unavailable_count` 与 `missing_pillars`，禁止将缺数判为风险解除；
   - **满 252 日预热与 `SPY` 残差说明**：`high_52w_ratio` 在看板与滚动面板均要求满 252 根连续已确认常规日线（不足诚实返回 `None`/`NaN`，绝不填零）；`SPY.US` 对自身无残差动量（`residual_mom_z` 恒缺失），开启「残差动量 > 0」过滤开关时在回测结果 `data_notes` 显式提示；
   - **本地与第三方云端绩效隔离**：MACD 等递归 EMA 指标在区间起算预热深度不同（如 2023-01-01 截断后需等待 34 根预热），严禁混用长桥云端与本项目本地回测绩效；
   - **仿真结果持久化缓存与 512 MiB 治理**：内置策略单次回测（`bt-sim-cache:*`）、Python 脚本单次回测（`python-sim-cache:*` + `python-sim-cache-index`，实验归档独立保存为 `exp-result:*` + 切脚本自动零网络查回 `/api/backtest/scripts/cached-lookup`）与双方多起点矩阵（`horizon-cache:*`）均持久化至本机 SQLite `kv`（实盘宏观签名 `fred_sig` 采用观测内容摘要而非抓取时间戳 `fetched_at`）；设置页「清理缓存」与 `Clean-SignalDesk.cmd` 一并彻底清理，且总占用达到 `512 MiB` 时主动提示清理。
2. **多起点、多时间尺度回测矩阵（`run_horizon_matrix` / `run_python_horizon_matrix`）**：
   - 同时支持内置策略与自由 Python 脚本；一次固定同一套策略与参数（切换评价期限 `3/6/12/24/36/60/120` 个月或完整样本绝不重选参），支持逐月滚动（`rolling`）与首月锚定不重叠（`disjoint`）；
   - 每格以该月首个交易日收盘为首次决策点、次日开盘执行（同标的/同池基准次日开盘买入），仅使用窗口前历史预热指标，绝不继承前序持仓、成本、峰值或待执行指令，期末按收盘净值结算；
   - 只展示完整窗口，预热不足（默认 `< 252` 根）、未复权拆股断点或超 18 天数据断档标记为 `missing` 排除分母并注明原因；未入场（`no_entry`）计入可比窗口分母且不算双达标；按 7 状态区分 `dual_pass`（跑赢收益且回撤不加深）、`beat_return_only`、`lower_dd_only`、`flat`、`worse`、`no_entry`、`missing`，禁止将各格最优策略拼接成单一收益曲线。
3. **本机 Agent 脱敏接口与策略工作台操控（`agent-api-1.0.0`）**：
   - 旧版内置「AI 复核」CLI 子系统已在阶段 6 彻底移除，全面转向统一本机 Agent 接口：通过 `GET /api/agent/bootstrap`（仅 `127.0.0.1` 同源，受「设置 → Agent 接口」开关控制，关闭即时轮换令牌作废旧会话）签发独立 `agent` 作用域 Cookie（禁止逆向访问 `/api/bootstrap` 提权）；
   - 允许读取脱敏实盘只读端点（`/api/dashboard`、`/api/macro`、`/api/stock/{symbol}`、`/api/stock/{symbol}/live-eval`、`/api/history/status`，自动剥离持仓股数、成本、资产、现金与账户标识）并全量操控 `/api/backtest/*` 与 `/api/strategy-portfolios`（13 类动作 + 脚本管理 + 因果/因子体检 + 离线手册 `GET /api/backtest/docs/python-guide`）；设置、凭据、OAuth、局域网管理、自选/收藏写接口对 Agent 统一返回 `403`；
   - 界面联动：每次工作台动作递增 `workbench_meta.revision` 并即时唤醒 `/api/stream`，浏览器收到递增版本号后自动切至对应策略/脚本工作台并实时刷新状态条与操作时间线。

## 回放

```
.venv\Scripts\python.exe -m signaldesk.replay --output .runtime\replay-demo.json
.venv\Scripts\python.exe -m signaldesk.replay --input data\bars.csv --symbol AAPL.US --timeframe 15m --session regular --output .runtime\replay.json
```

CSV必需列：timestamp(带时区ISO8601)、open、high、low、close、volume；可选turnover、session、confirmed。JSON使用相同字段的数组。文件始终本机读取。报告包含有效窗口与事件列表，不生成账户收益或策略收益结论。


## v1.7.6 回测结果展示（开发版）

持仓图按回测全期累计权重排序，保留中途清仓和后续换入的标的。权重视图单列现金，股数视图在悬停明细中列出现金。图例仅控制曲线显隐，不重新分配权重。各项按回测记录的精度显示，合计可能因逐项四舍五入略偏离 100%。

内置回测的日期按“年.月.日”显示两位年份，日数指交易日。悬停可查看完整日期、费率或配权与再平衡说明。「免重算」仅在命中缓存时显示，计费和缓存判定规则不变。

## v1.7.5 脚本因果检查

每次体检只转换一次指标列。截断样本按各标的交易日分别切片，扰动只写入该组的独立副本。基准、截断和扰动的成交、净值与账本对照规则不变。

## v1.7.4 回测参数与结果归属

本金、基点、滑点和权重在提交时统一校验。数值草稿无效时保留原文，定位首个错误，阻止沿用之前的值。脚本单次与多起点按字段采用手动覆盖、脚本声明、系统默认的顺序。显式填入与脚本相同的数字仍算手动覆盖，恢复跟随后省略该字段。模型跟随脚本时也可单独指定基点。常规盘日线与资金账本的计算口径不变。

工作台区分内置与脚本配置。每次提交绑定目标页、起始版本、配置摘要和请求编号。过期操作只保留查询结果，不更新工作台。页面有本地输入时暂缓应用外部变更，用户确认后再同步。详见[工作台契约](agent-workbench-api.md)。

收益页的模拟成交明细按撮合记录展示最近最多 160 笔买卖，包括尚未平仓的买入。内置策略的已平仓笔数、胜率和盈亏比按完成的交易统计。新配置与上次结果不匹配时，工作台清除旧图表和成交明细，等待新回测。
