# 版本验收记录

## v1.8.0 资金与盘口

全量回归 247 项通过（276.32 秒），Ruff、前端类型检查和生产构建通过。612 处 CSS 固定像素字号最小 12px。仍有 Starlette 测试客户端弃用提示和图表分包体积警告。

2026-12-29 上午，使用长桥只读行情抽查。港股、沪市、深市各选一只样本。先核对逐笔与分时成交额，再用新连接复测。未查询账户、持仓或订单。

| 市场 | 观察结果 |
| --- | --- |
| 沪市 | 10:32 的逐笔价乘原始量合计 16,518.06 元，分时成交额 1,651,806 元。按每手 100 股换算后，第二轮 5 个完整分钟的最大相对差约 0.064%。 |
| 深市 | 同一分钟原始计算为 26,215.07 元，分时成交额 2,621,058 元。换算后第二轮 5 个完整分钟的最大相对差约 0.026%。 |
| 港股 | 按股计算，第二轮 5 个完整分钟的估算额与分时成交额之比保留五位小数均为 1.00000。 |
| 美股 | 抽查时为纽约夜盘。可查看常规盘收盘资金快照与 391 个全单曲线点，盘口和逐笔提示时段限制。常规盘成交额与深度仍待核对。 |

- 港沪深样本均取得资金分布、全单曲线、逐笔方向和五档盘口。大单流入减流出与卡片净额一致。检查 1 / 5 / 15 分钟窗口、同标的并发读取、收起曲线和空闲退订，停止读取 17 秒后剩余订阅为 0。
- 第二轮 21 次不带曲线的个股读取耗时中位数约 0.57 毫秒，含缓存命中。资金时间与读取时刻在三个样本中相差约 4 至 6 秒。以上仅反映当次连接及缓存状态。
- Edge 演示库在 1440×810 和 1280×720 检查 15 分钟窗口、五档、盘口单位和末笔时间。资金、成交、挂单分开标时。自动回放覆盖延迟、断线、权限不足和窗口积累。
- 逐笔金额仍是估算值。分时对照使用同一行情源，独立终端核对、美股常规盘、真实重连与限频等另见[未完成项](../TODO.md#阶段-8-资金与盘口)。

## v1.7.8 多渠道提醒

2026-12-29，隔离临时库。通知、API、Agent、局域网、清理、事件和集成测试共 38 项通过。模拟 Server酱与 Bark 的成功、业务失败和结果未知，检查密钥不回显、隐私模式、停用和换密钥取消、按渠道过滤及同时调度去重。8 条普通技术信号分别汇总为 1 条或逐条发出，紧急事件独立发送。

使用 Edge 演示页面检查推送矩阵、Bark 类型勾选、隐私与合并设置。在 390×844、1280×720、1440×810 检查布局和保存后重载。未向实际账号或设备发送通知，平台与终端真机核验仍待完成。[验收清单](../TODO.md#v178-多渠道提醒) · [后续策略跟踪](../TODO.md#阶段-9-策略跟踪)。

v1.8.0 补验时，在隔离演示库对同一看板各读取 12 次快照。空闲时中位数 2.52 毫秒，阻塞模拟 Bark 回执期间 2.54 毫秒。此时模拟 Server酱已受理，释放阻塞后待发送数归零。另覆盖重启时取消未知渠道及跳过格式无效的旧提醒。

## v1.7.7 看板响应与盘口性能

2026-12-26，Windows 隔离演示库。使用本地旧提交 `2eaa1a6`、模拟行情和 Edge，不读取真实账户或修改真实自选。计时包含运行环境波动，不能推算实盘延迟。[优化前问题记录](#看板响应与资金模块审查)保留供复查。

最终版本通过 245 项全量测试（380.54 秒）、Ruff、前端生产构建、字号审计（601 处，最低 12 px）和私有文件检查。测试仍有 Starlette 的 TestClient 依赖弃用警告，构建仍提示图表包体积较大。

### 缓存查找与后台任务

- `POST /api/backtest/scripts/cached-lookup` 在工作线程中查找、清洗并编码响应，重复查找共享不可变响应字节。四个计算槽位占满时仍允许一个只读查找，共用 32 个在途任务上限。四个相同查找只执行一次，取消一方后其余继续。清缓存期间完成的旧结果按未命中返回。空库跳过日线和指纹计算，独立实验及旧版无索引仿真结果仍可找到。
- 6 只演示美股各 1,000 根日线，每组 30 次，发起查找 5 ms 后请求看板。空库查找中位数 10.1 ms、P95 37.0 ms。另放入无关仿真快照以强制检查完整指纹，内存日线查找 P95 95.2 ms，从 SQLite 读取时为 741.7 ms。两组看板 P95 分别为 38.0 和 144.3 ms，60 次看板都先于查找完成。该对照测量查询耗时，不包含实际回测。
- 四个不同回测并发时，初版共用计算槽会让空库查找排队。单独限流前、后各做两轮，每轮切换 6 次脚本。最慢查找从 3,560 ms 降至 457 ms，四个不同回测仍可同时执行。取消、重试、缓存代次、并发上限和只读查找见 `tests/test_simulation_integrity.py`。

### 同机混合负载对照

每组取 30 次 `/api/dashboard` 响应和 30 次唤醒到收到相应工作台版本的时延。每 5 次并发发起一次无已存仿真的脚本查找和一次股票详情查询，轮换 AAPL、MSFT、NVDA。后台用 NVDA 的 `ma200_trend` 连续提交一批或多批冷回测，直到采样结束。相同请求资金为 5,000，四个不同请求为 5,100 至 5,400。左侧为旧提交，右侧为开发版，耗时单位为毫秒。峰值为各进程截至该组的工作集高水位。

| 后台负载 | 每批实际计算 | 看板 P95 | 工作台推送 P95 | 脚本查找中位数 | 混合负载每批耗时中位数 | 峰值 MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 空闲 | 0 → 0 | 38.0 → 35.9 | 21.8 → 22.0 | 276.5 → 172.5 | — | 141.2 → 139.4 |
| 单任务 | 1 → 1 | 118.4 → 42.3 | 27.8 → 36.0 | 398.5 → 180.0 | 2,411 → 3,225 | 144.7 → 140.1 |
| 四个相同 | 1 → 1 | 115.8 → 41.0 | 31.6 → 29.0 | 397.0 → 171.5 | 2,454 → 3,148 | 148.2 → 141.1 |
| 四个不同 | 4 → 4 | 118.0 → 74.6 | 51.9 → 50.6 | 1,200.0 → 212.5 | 5,837 → 6,271 | 166.9 → 151.3 |

四任务下，6 次股票详情查询中位数从 1,189.5 ms 降至 192.5 ms。单任务推送 P95 在这一轮有所增加。混合负载中旧版每组运行 2 批，新版在 1 批内完成页面采样，每批耗时上升。测试期间另有回归进程运行，不能据此认定计算加速或稳定回退。

为排除页面采样批次差异，再单独跑固定 3 批冷回测，每批先清缓存，取耗时中位数。单任务为 578 → 489 ms，四个相同请求为 618 → 595 ms，四个不同请求为 3,307 → 2,838 ms。两版三组实际计算次数分别为 3、3、12。未复现计算本身持续变慢，样本不足以判断长期吞吐量。

### 多窗口与前端

- 同时打开 3 个 WebSocket，首包共享一次基础快照。随后 4.65 秒内快照构建从 6 次降到 2 次。5 次同时唤醒只构建 5 次，3 个窗口均收到目标工作台版本。静态载荷下两次同内容推送间隔约 20.1 秒。混合本机与局域网连接分别检查持仓字段、工作台字段、设备撤销及断开重连。
- Edge 1280×720 下，刷新到首个股票行可见并经过两次绘制回调，去掉首次后 5 次热刷新中位数为 429 → 305 ms。首次分别为 1,004 和 1,571 ms，单次冷加载波动较大。
- 在 Edge 中快速切换脚本，最后返回的旧请求没有改变选中的脚本。另延迟模拟命中响应 900 ms，在响应前修改源码，确认编辑内容保留且没有显示旧结果。
- 隔离服务多次刷新后按桌面入口调用 `begin_shutdown`，正常退出，无残留测试监听。临时 Uvicorn 直接设置 `should_exit` 的对照组触发了 Windows 连接重置及 8 秒优雅关闭超时日志，随后进程退出。该启动方式未走桌面入口，不能将其视为已修复。正式入口保留原有 5 秒退出上限。

### 资金与盘口

- 模拟 200 ms 慢读取时另一标的有效缓存从约 201 ms 降至不足 1 ms。受阻读取期间仍可读取已有盘口、到期退订。并发读同一标的只请求一次，断线后丢弃未完成结果。
- 两个窗口同时请求 40 只模拟自选，只推进轮询时钟，保留实际资金请求间隔。前 5 轮覆盖 8、16、24、32、40 只，之后 3 轮保持 40/40。累计 64 次读取，没有按窗口重复拉取。校验缺权限、超前时间、跨日、过期、真实零净额与未覆盖数，不放宽 120 秒有效期。
- 浏览器依次切换 NVDA、MSFT、AAPL，折叠时三次均未返回全单走势。展开后切换五档和 15 分钟，曲线可用。再次收起停止取曲线，滚出视口后超过一个刷新周期没有新请求。模拟休市 5.8 秒内只有首个请求，滚回可见区立即刷新。
- 待开市后再对照长桥的真实权限、回调时延、限频、行情金额与终端走势。未将模拟样本记为实盘验收。

## 看板响应与资金模块审查

2026-12-26，在 `78c51bc` 的后端上使用临时 SQLite、演示日线、进程内 TestClient 及模拟行情。以下为优化前的复现记录，样本较少，不代表券商网络或生产性能。方案和验收条件见 [v1.7.7 计划](../TODO.md#v177-看板响应与脚本缓存读取已发布) 与 [阶段 8 资金与盘口](../TODO.md#阶段-8-资金与盘口)。

| 场景 | 结果与判断 |
| --- | --- |
| 脚本自动查找 | 选 6 只演示美股，各 1,000 根日线，使用同一内联策略查找未命中的仿真结果。日线在内存中时三次耗时 131、213、177 ms。只移除这 6 个内存日线条目后，三次耗时 838、779、918 ms，合计 18 次 `enrich`。这里区分日线读取路径，不是比较仿真结果命中与未命中。 |
| 同期接口 | 每轮以首次进入 `enrich` 为信号，另一线程立即发起 `/api/health`。三次为 818、772、908 ms，空闲对照为 6.2、5.8、5.6 ms。同步查找会阻塞事件循环，与后台回测本身分开处理。 |
| 多窗口 | 3 个本机 WebSocket 各收到首包后，4.65 秒内又调用 6 次 `Monitor.snapshot`。这记录的是快照构建次数，实际发送还会按业务指纹去重。 |
| 资金缓存锁 | 在同一行情连接上模拟一笔 200 ms 的资金请求，另一标的已有有效缓存，读取仍等待约 201 ms。 |
| 自选池覆盖 | 使用模拟时钟，每 15 秒触发 1 轮，每轮最多更新 4 只，40 只全部有权限且时间戳比当前时间早 1 秒。第 8 轮覆盖 32 只，第 10 轮已访问全部标的，至第 15 轮仍只同时覆盖 32 只。另测在请求发出后生成快照的情况，按请求前时刻校验会误拒刚生成的数据。 |

**界面验收**　Edge 下检查 1280×720 及 390×844。新布局、尚无盘口的旧布局、末尾自动追加布局和原默认第三位布局均迁移到第二位。自定义中间位置及隐藏项保留。用「模块」按钮连续下移到末尾，刷新页面后仍为末位。手机卡片可用宽度和内容宽度均为 346 像素。生产构建、Ruff、字号审计及 209 项快速回归通过，跳过 31 项慢测。

**待复现**　一次多次刷新后的临时 Uvicorn 服务仅设置 `server.should_exit`，监听停止后进程未自行退出，已结束隔离进程。该测试未调用项目的 `begin_shutdown`，需要与正式启动流程分开验证。

## 资金与盘口开发预览

2026-12-21 至 22，在临时数据库、合成行情与模拟长桥回调上验收。原有全量回归 234 项通过，新模块另有 6 项离线测试。新增用例可通过 `uv run --frozen pytest -q tests/test_market_flow.py tests/test_lan.py` 单独复核。

- **计算**　买向 60、卖向 40、中性 20，方向差额比为 +20%，中性占比约 16.7%。买一 300、卖一 100 得到 +50%。覆盖相反走势、零净额、方向未知、五档回退、撤单、跨日与重复快照、历史截断和同秒多笔成交。
- **连接和边界**　模拟午休、延迟、深度无权限、行情重建、并发访问及订阅到期。验证同一标的共用订阅、旧连接回调失效、资金池去重与分币种统计。原看板快照未附加逐笔字段，本机 Agent 无新访问权限。
- **前端**　Edge 隔离演示环境检查 1440×810、1280×720、390×844 和 360×640，覆盖明暗主题、涨跌色切换、三个成交窗口和盘口档数。修正市场概览展开后内容重叠，以及窄屏深滚动时切换档数导致卡片退出视口。在 360 像素宽度反复切换五档、一档、五档，明细持续展开，卡片内容宽与可用宽均为 316 像素。主样式和模块样式字号审计均为 `bad=0`。
- **待核验**　未使用真实券商账户。美股、港股、沪深 A 股的实盘权限、单位、数据延迟、全单曲线口径、实际断线重连、请求限频和盘中性能对比仍需对照长桥终端。

## v1.7.6 回测结果展示（随 v1.7.7 发布）

2026-12-19 至 20，在隔离演示库用 Edge 验证脚本与内置回测。

- 脚本分别回测 7、8、20 只标的，包含中途清仓和换入。两种模式下标的数量和颜色一致，权重另列现金。对照 20 只样本换仓前后的持仓记录，悬停权重、股数和现金均匹配。内置回测用 20 只标的复核通过。
- 1440×810、1280×720 和 390×844 下图例自然换行，持仓绘图区高度 262px，自定义指标图保持 230px。检查浅色、深色、日期边距和图例切换，未发现持仓图或明细标题横向溢出。
- 两栏标题均为 14.5px、字重 700。默认显示「展开」，点击、Enter 和空格可独立切换，箭头和文字同步。内置回测的成交明细也通过开合检查。

2026-12-19，Edge 隔离演示环境连续运行相同的双标的组合。第二次命中缓存，标题、252 个交易日、长桥标准、自定权重与季度调仓、现金比例和「免重算」在 1440、1280、1200、1100、1025 和 848 像素窗口下均为一行。390 像素下自然分两行，标题栏无横向溢出。前端生产构建通过，最小字号 12px。

## v1.7.5 测试精简与基础性能优化

本次正式版合并交付 v1.7.2 至 v1.7.5 的修复。发布前 [Windows CI](https://github.com/chocolate875/SignalDesk/actions/runs/50251150968) 完整回归通过 234 项，用时 322.24 秒。Python 包、运行时、前端包和两个锁文件统一为 `1.7.5`。

2026-12-18，Windows 本机，冻结依赖，临时 SQLite 和离线演示行情。以下均为本机测量。回测与推送没有接入真实账户，QQ 测试仅使用模拟响应。

### 日常与完整回归

- 改动前 `71fb3d1` 全量 232 项通过，用时 493.16 秒。两组文档示例分别占 48.79 和 47.44 秒，全策略公共准备占 25.91 秒。改后增加字节边界测试，并拆开沙箱安全与实际计算。按节点核对，快速集 203 项，慢集 31 项，交集为空，并集与默认收集的 234 项一致。
- 改后默认全量 234 项全部通过，用时 419.72 秒。慢项仍以真实脚本示例（59.96 秒）、脚本与实验 API（49.28 秒）及 Agent 文档（45.61 秒）为主。两轮全量均伴随专项测量，时间仅供参考。Ruff、隐私文件检查和生产构建通过，598 处字号最小 12px。仍有 Starlette TestClient 弃用提示与 Vite 图表包体积提示。
- 连续三次独立运行 `uv run --frozen pytest -q -m "not slow"`，分别为 61.91、69.60、66.19 秒，中位数 66.19 秒。保留权限与脱敏、因果性、资金守恒、缓存失效、任务冲突和工作台推送检查。
- `test_agent_all_documented_actions` 接替旧工作台联测的动作、看板同步、双方案对比、日志和组合隔离断言，以及另一组重复的因子体检。工作台因子体检从两次降到一次。`test_workbench_schema_initial_state_and_lan_403` 集中验证工作台、矩阵、脚本和实验权限，三组 LAN 额外启动合并到已有应用。
- 工作流 YAML 解析通过。用模拟事件、差异和历史结果执行内联选择逻辑 19 次，覆盖普通说明、两种示例、代码、关键文件、删除与重命名两侧路径、混改、发布、手动触发、空差异、读取失败和 PR 编辑。分支与检查规则见[协作指南](../CONTRIBUTING.md#本地与-ci-验证范围)。

### 容量、脚本与启动

- 16 份各 4 MiB 的 ASCII 字符串存为实验快照，强制重算 7 次，冷统计中位数从 169.61 ms 降至 0.06 ms。SQLite 3.45.3 用 `octet_length` 从记录头取字节数。替换其中一份后，20 秒内摘要复用，等待 20.1 秒后从 64 更新为 60 MiB，三条聚合 SQL 共用 0.69 ms。旧版 SQLite 分支用版本模拟核对字节，仍需读取正文。
- 空库、中文与 emoji、覆盖、淘汰、清理、重启和阈值前后均核对原始字节。脚本体检的三组截断、扰动和基准共用一次列转换，原先为 5 次，已有基准时从 4 次降至 1 次。不同日期长度和独立扰动副本有断言。
- 一次启动采样中 `Monitor` 初始化 1.07 秒，约 0.98 秒用于加载未启用的 QQ 通道证书。延迟到首次投递后，五次初始化为 4.81–6.28 ms。关闭状态不创建客户端，两次模拟投递仅创建一个客户端并复用令牌。

### 后台计算与看板

用 NVDA.US 的 `ma200_trend`，每组清缓存后运行三轮，每轮至少 30 个样本。相同请求资金均为 5000，不同请求为 5100、5200、5300、5400。下表为各轮 P95 的中位数，单位 ms。推送准备计入快照、JSON 清洗和指纹计算。

| 负载 | 每轮实际计算 | 快照前 → 后 | 推送准备前 → 后 |
|---|---:|---:|---:|
| 空闲 | 0 | 8.51 → 10.91 | 18.19 → 21.95 |
| 单任务 | 1 | 43.98 → 59.91 | 50.63 → 64.42 |
| 四个相同 | 1 | 72.75 → 51.46 | 82.66 → 66.62 |
| 四个不同 | 4 | 112.77 → 84.61 | 119.34 → 89.78 |

全量测试同时运行，进程峰值工作集从 156.4 到 155.1 MiB，无任务超时。空闲与单任务部分样本变慢，另一次复测的单任务快照 P95 为 50.08 ms。将新旧统计路径放在同一进程交替运行，各 6 组、每组 50 次，空闲快照 P95 中位数分别为旧版 6.59、新版 6.19 ms，波动范围重叠。没有稳定证据支持更改调度架构。

用 TestClient 另测真实路由与应用内 WebSocket，每种负载各 30 次。按上表顺序，`GET /api/dashboard` 的 P95 为 27.0、88.8、75.1、192.5 ms。提交配置到收到对应版本推送的 P95 为 19.3、45.3、35.1、61.2 ms。全部收到，无超时。并发上限、取消最后一个订阅者、清理期间拒绝旧结果写回和重试由独立测试覆盖。数据不包含浏览器绘制和外部网络延迟。

## v1.7.4 工作台联动

2026-12-17，在临时 SQLite、独立策略目录和演示行情下，用正式的本机 Agent Cookie 和独立浏览器会话验证。没有接入真实账户或调用外部模型。

| 项目 | 自动验证结果 |
|---|---|
| 数值提交 | Edge 在首次配置后直接进入多起点。输入 `abc`、空白、99 或 100000001，提交时都保留原文、聚焦错误输入框，新增计算请求为 0。Esc 恢复，Enter 校准，编辑中的 `5000.` 保留尾点。直接点击计算能提交 0 bps。 |
| 脚本覆盖 | 脚本声明固定 10 bps。只手动改为 25 后，快捷键单次请求和矩阵均传 25，均省略模型。恢复跟随后矩阵省略基点。后端分别返回 25 / override 和 10 / script。 |
| 会话恢复 | 首次初始化延迟 1 秒，任务探测没有提前发出。脚本矩阵运行中刷新，再注入一次 401，浏览器重新建立会话，按 ID 读取结果一次，恢复脚本矩阵并清除待恢复编号。 |
| 接口契约 | 隔离会话逐一执行 13 个动作并检查拒绝不适用字段。自定义费率、0.1 股步长的常规盘样本在直接、工作台和异步入口成交明细相同。盘外请求明确失败，禁用、越权和 LAN 限制由权限测试覆盖。 |
| 并发与推送 | 先暂停 NVDA / 5,000 单次或矩阵，再将工作台改为 MSFT / 9,999。放行后旧请求标为过期，重复请求只算一次。WebSocket 推送来源、请求编号和跳转意图。连续提交 MSFT 回测与切换复盘，随后才打开浏览器，也能从最后一个快照恢复复盘结果。浏览器断言覆盖禁止跳转、允许跳转、保留本地输入及显式恢复同步。 |

### C06 浏览器验收记录

一次性演示脚本已在验收后移除。接口回归可运行 `uv run --frozen pytest tests/test_workbench_sync.py -q`。以下是当时的八步浏览器检查流程。

- 前三步检查 MSFT、9,999 美元、25 bps、内置曲线和 K 线复盘。资金与费率在“参数、基准与增强开关”中。
- 第四、五步检查脚本的字段来源、收益与成交明细，再核对多起点矩阵。观察操作来源、运行状态、完成提示与页签切换。
- 第六、七步应留在脚本页。禁止跳转时只更新目标配置，盘外回测应显示失败原因。
- 第八步先在脚本页输入未提交的草稿，再通过工作台接口发送配置。检查草稿和焦点保留，确认后点击“应用最新操作并继续同步”。

**2026-12-17 受托验收通过。** 在无头 Edge 的 1440×810 与 1280×720 桌面视口检查八步操作及截图。演示行情下，MSFT 内置收益 +42.33%，1 笔买入、0 笔已平仓。NVDA 脚本收益 +223.27%，基点手动覆盖为 25。两页共 4 笔成交的日期、标的、方向、数量、价格、费用、原因与接口逐行一致。12 个月滚动矩阵显示 0/24 双达标，与返回值一致。页面无整体横向溢出。

首轮发现成功浮层遮挡曲线与成交行、失败沿用绿色图标、已平仓笔数标签含义不清，以及恢复同步时 NVDA 配置下仍能看到 MSFT 复盘。修复后复测确认成功提示不重复，盘外错误在页内显示，编辑时焦点和草稿保留，确认同步后本金为 7,500，旧复盘已清除。本次使用本机接口客户端模拟外部 Agent，未测试真实模型决策或移动端。

## 开发版回测和调度验收

2026-12-17，`develop` 上的 `v1.7.2` 和 `v1.7.3`，回测规则号 `bt-2.0.1`。对照两轮审查的离线样本，使用临时 SQLite、可控行情和本机 Edge。未连接真实券商，未调用真实 Agent。

| 范围 | 样本与结果 |
|---|---|
| A01、A07 | 演示 AAPL 最低开盘价 140.7344。100 美元整股、无计息，策略和持有基准均零成交、零敞口，剩余现金 100。1,234 美元的固定费率和长桥费率样本逐窗与单跑核对收益、回撤、成交数和费用。增强层、全关基线和稳健性分析使用相同执行配置，无作用增强层的年化收益和回撤差值均为零。 |
| A02 | 500 根既有日线，分别给出 120 根公开源和 5 根长桥模拟增量，重拉超时、空、缺头和末日倒退均保留原数据与来源。完整重试后整体替换。 |
| A03、A04 | 100 美元买卖 1 股、成交价均为 1 美元，费用 2 和 2.02，最终现金 95.98。余额不足拒卖，现金和持仓不变。申请 10,000 股、单价 10，实际 9 股，含费 92.017。整股、整手和碎股步长与枚举结果相同。 |
| A05、A06 | 混币、默认 USD 与港股或沪深股票不匹配时拒绝汇总。浏览器给美股选择 HKD，页面显示单位变化并拒绝回测。内置、脚本、矩阵及工作台的盘外请求均返回缺少 23h 历史的原因。 |
| A08 | 仅在 2026-03-01 后读取次日收盘价的脚本，原 2025-07-14 单截点漏检。新增截点在 2026-09-22 发现指标偏差。分别只改成交、现金、持仓，也能识别。预热后样本不够时无法验证。抽查结果仅覆盖报告中的截点与扰动。 |
| B01、B02 | 第二根开盘价与最高价上调 8% 后，旧结果 227.16% 不再命中，重算与清缓存单跑均为 203.74%。覆盖成交量、宏观历史、重启读盘、单独切换费用和数量步长及调整费用字典键顺序。 |
| B03–B05 | 受理时文件本金为 5,000，排队或取数时改为 7,500。单次与矩阵按各自源码执行，恢复原文件时正确命中。3 个相同脚本订阅只执行一次。先不存再保存，3 个重试得到同一个实验，另存使用独立 ID。失败后可立即重试。 |
| B06、B07 | 排队后立即清理、暂停运算后清理再恢复，均无旧快照回填。实测取消共享订阅不会误杀其他订阅，取消最后一个订阅后沙箱进程已退出。关闭 Monitor 后无在途计算、脚本子进程或异步任务登记。 |
| B08 | 32 个不同任务同时挂起，峰值 4 个计算，额外请求明确队满。终态历史保留 25 条，支持分页。Edge 刷新找回全部 26 个测试任务，另有页面自动运行的 1 项。取消其中 1 项，其余均完成。另一次断网时 2 项保持运行状态，联网后均取回结果。 |
| B09 | 容量为 2 时写 A、B，读 A，再写 C，淘汰 B。写入 63 个脚本快照后重启，60 条缓存和另存实验均可读取。另测超字节预算。模拟总占用从 489 MB 升至 540 MB 只提示一次，回落后再次越线可再提示。 |

### 同请求并发对照

本机 HTTP 任务接口，NVDA 演示行情，波浪回踩策略，2025-01-02 至 2026-06-30。每轮更换本金制造冷请求，随后复用相同参数。计时到任务列表首次确认完成，不含单独下载结果。用调用计数和净值曲线逐点相等作为验收条件。

| 请求 | 第 1 轮 | 第 2 轮 | 每轮完整计算次数 |
|---|---:|---:|---:|
| 1 个冷请求 | 2.806 s | 1.602 s | 1 |
| 4 个相同冷请求 | 1.931 s | 1.765 s | 1 |
| 4 个相同热请求 | 0.188 s | 0.193 s | 0 |

原审查 4 个相同冷请求执行 4 次，用时 3.59 s。本轮两组 4 份曲线各自完全相同。全量测试同时运行，样本较少，耗时用于复现和观察。冷算期间看板请求仍有 143.7–207.7 ms 的峰值，后续对照见 [v1.7.5 并发验收](#后台计算与看板)。

### 验证命令与边界

- `uv run --frozen ruff check signaldesk tests`、`git diff --check` 通过。扫描前端 CSS 共 598 处 px 字号，最小值 12 px，违规 0。
- `frontend` 下执行 `npm run build` 通过。图表包约 1,128 kB，仍有体积警告。Edge 在 1440×810 和 1280×720 下检查页面宽度，无横向溢出。
- `uv run --frozen pytest -q --tb=short` 全量 224 项通过，耗时 429.14 秒，另有 Starlette 测试客户端弃用提醒。随后补充 WebSocket 断开、矩阵源码冻结和重启缓存三例，`uv run --frozen pytest -q tests/test_simulation_integrity.py` 的 22 项专项测试全部通过。断开监听、局域网与隐私文件检查另跑 5 项通过。矩阵首次计算显式返回 `cached=false`，再次运行返回 `true`。
- 裸 Uvicorn 临时验证进程在 Windows 浏览器连接重置且未设置退出时限时曾停留在退出流程。已补 WebSocket 断开监听和专门回归，按项目实际 `DesktopServer` 与停止文件流程重测，进程正常退出，待处理计算为 0。
- v1.7.4 的联动复测见上文，未做真实交易或生产性能承诺。

## 2026-12-17 `v1.7.1` 发布准备：README 界面预览截图与统一版本号

- **README 界面预览与截图入库（[README.md](../README.md)、[docs/screenshots/](screenshots/)）**：将本地 `output/screenshot/{1,2,3}.png` 复制为语义文件名 `dashboard.png`（看盘与指标 QQQ 三栏研判）、`backtest.png`（策略与回测内置组合回测）、`script-lab.png`（脚本回测分批建仓脚本）存入 `docs/screenshots/` 并在 README 新增「界面预览」章节逐图配文；三张截图已逐一人工核查，仅含行情/指标与策略回测结果，不含持仓数量、成本价、资产金额或账户标识，符合零隐私泄露红线（`output/` 仍被 Git 忽略，不入仓库）。
- **统一版本号 `1.0.0` → `1.7.1` 并同步文档口径（[pyproject.toml](../pyproject.toml)、[signaldesk/__init__.py](../signaldesk/__init__.py)、[frontend/package.json](../frontend/package.json)、[frontend/package-lock.json](../frontend/package-lock.json)、[uv.lock](../uv.lock)、[docs/signals.md](signals.md)、[TODO.md](../TODO.md)）**：阶段 1–7（`v1.1.0`–`v1.7.0`）已全部完成开发，阶段 7.6 全量持久化仿真缓存补丁按版本号规范为 `v1.7.1`；本次正式发布将 `develop`（含阶段 1–7 与 7.6）经 PR 以合并提交合入 `main` 并在验收通过的 `main` 提交上打 `v1.7.1` 标签。
- **发布门禁全量复验**：`ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`598` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、全量 `pytest -q` **205 passed**（1 个既有 StarletteDeprecationWarning）、`signaldesk.__version__ == "1.7.1"` 冒烟通过、README 三张截图相对路径存在性校验通过。

## 2026-12-16 阶段 6（`v1.6.0` / `agent-api-1.0.0`）与阶段 7（`v1.7.0`）：本机 Agent 脱敏接口、脚本「根据脚本」与长桥官方费率、逐日分批账本及开发手册

- **阶段 6：移除旧内置 AI 复核、落地本机 Agent 脱敏接口与回测零长桥补数（[app.py](../signaldesk/app.py)、[service.py](../signaldesk/service.py)、[models.py](../signaldesk/models.py)、[history_sources.py](../signaldesk/history_sources.py)、[Settings.tsx](../frontend/src/Settings.tsx)、[StockInspector.tsx](../frontend/src/StockInspector.tsx)）**：
  - 彻底删除 `agent_bridge.py`、`codex_bridge.py`、`test_agent_bridge.py` 及 `/api/analysis/*`，`Settings` 新增 `AgentApiSettings(enabled=True)` 并兼容剥离旧库残留字段；右栏收敛为「综合研判 + 提醒动态」双页签，设置页原「Agent 复核」重构为「Agent 接口」（含一键启停、权限边界速览、核心端点与 Python/`curl` 模板复制）；
  - 新增仅限本机同源的 `GET /api/agent/bootstrap` 独立 `agent` 作用域（关闭即轮换令牌作废、禁访 `/api/bootstrap` 提权），放行全量 `_for_agent()` 脱敏实盘只读与全部 `/api/backtest/*`、`/api/strategy-portfolios` 工作台端点，对设置/凭据/OAuth/局域网/自选写端点统一 `403`；`history_sources.py` 将 `backtest-live-fwd-v3` 锁死为 `["eastmoney", "tencent"]`，彻底不消耗长桥月度历史额度。
- **阶段 7：数值输入、统一默认口径、长桥官方费率、逐日分批成交账本与离线开发手册（[execution.py](../signaldesk/execution.py)、[script_runner.py](../signaldesk/script_runner.py)、[_script_worker.py](../signaldesk/_script_worker.py)、[BufferedNumberInput.tsx](../frontend/src/BufferedNumberInput.tsx)、[ScriptLab.tsx](../frontend/src/ScriptLab.tsx)、[StrategyLab.tsx](../frontend/src/StrategyLab.tsx)、[docs/python-strategy-guide.md](python-strategy-guide.md)、[docs/agent-workbench-api.md](agent-workbench-api.md)）**：
  - 统一默认执行参数为 **`5,000` 美元 / `longbridge`（长桥香港官方标准费率 `lb-hk-2026.1`，另配 `longbridge_promo` 终生免佣档）/ `lot`（整股/整手，默认不买碎股）**，并打通脚本非对称 `custom_fee` 与 `Decimal` 精确 `qty_step` 显式碎股；遵循 7.3 约束（免代理公开源缺少历史 23h 分时数据），请求 `session_mode="extended_24h"` 诚实返回不可用说明，绝不伪造盘外成交；
  - `ScriptLab` 实现逐字段独立来源追踪（`fieldModes: "script" | "override"`）、只读透传嵌套 `custom_fee`、「全部根据脚本」与非法 `CONFIG` 阻断；全站核心数值框统一接入 `<BufferedNumberInput />` + `NumericFieldRegistry`（输入完成后校验、支持全选清空/小数 `0.`/合法 `0`/`Esc` 恢复与非法值阻断提交）；
  - 实现 `PortfolioLedger` 逐日成交反馈账本（暴露 `ctx.cash`/`equity`/`positions`/`shares`/`avg_cost`/`actual_weight`/`last_fills`/`unfilled_orders`/`tranches`）与显式单标的分批指令 `{"orders": [...]}`（底仓零干扰、停牌不推进、部分成交续补、冲突拒绝、单次与多起点一致）；新增示范模板 `staged_tranche_entry.py`、完整离线手册 `docs/python-strategy-guide.md`（编辑器内「开发文档」一键查阅）及重写后的 `docs/agent-workbench-api.md`。
- **全量自动化验证与多视口实机浏览器验收**：
  - 新增 [test_agent_api.py](../tests/test_agent_api.py) 与 [test_stage7_execution_and_docs.py](../tests/test_stage7_execution_and_docs.py)（含长桥标准/免佣档美港 A 股逐项对账、分批 3 买 2 卖停牌与部分成交、显式碎股精确 `0.125 × 3 = 0.375` 对账及 **Docs-as-Tests** 自动抽取并真实执行两份文档全部策略与 Agent API 示例，期间一并捕获并修复了 worker 指标列映射 `yang_zhang_hv60_pct`/`bb_lower`/`invalidation_level` 及 `service.py` 提前合并导致 `config_sources` 误标 `override` 两项隐蔽缺陷）；
  - 隔离演示服务完成 `1440×810`（亮色）与 `390×844`（手机深色）实机验收：去除旧 AI 复核入口、设置「Agent 接口」、`BufferedNumberInput` 清空/`Esc`/`0.25`/`0` 交互、脚本「根据脚本」覆盖与恢复、离线「开发文档」弹窗、`staged_tranche_entry.py` 分批 16 笔运行与结果渲染全部 `PASS`，并顺手修复 `.task-dock` `z-index` 压过设置弹窗的小瑕疵；
  - 最终门禁：`ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`578` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、全量 `pytest -q` **全部通过**、`test_no_private_runtime_files_tracked` 通过。

## 2026-12-16 方案 B 独立拆分「策略回测」与「脚本回测」双工作台、16 因子提速与自定义策略目录

- **独立双工作台彻底防串态（[App.tsx](../frontend/src/App.tsx)、[ScriptLab.tsx](../frontend/src/ScriptLab.tsx)、[StrategyLab.tsx](../frontend/src/StrategyLab.tsx)、[HorizonMatrixView.tsx](../frontend/src/HorizonMatrixView.tsx)、[service.py](../signaldesk/service.py)、[style.css](../frontend/src/style.css)）**：
  - 后端 `workbench_state` / `workbench_meta` 将 `last_builtin_backtest` 与 `last_script_backtest`、`last_horizons` 与 `last_script_horizons`、`last_compare` 与 `last_script_compare` 及 `target_view`（`"builtin" | "scripts"`）解耦，Agent 动作自动跳转对应独立工作台；
  - 前端在「策略与回测」顶部新增一级双页切换条 **`[ 策略回测 | 脚本回测 ]`**（URL hash 同步 `#/backtest/builtin` ↔ `#/backtest/scripts`，双页懒加载且切页保活状态）：`<StrategyLab />` 剥离全部脚本/实验账本代码并收敛为 6 个内置页签；新建独立 `<ScriptLab />` 按脚本文件名隔离缓存各自回测与因果体检结果，切换脚本绝不残留旧结果或串入内置策略，并补齐 3 套示范模板默认 `UNIVERSE` 与 `<HorizonMatrixView />` 脚本模式支持。
- **因子体检向量化提速、项目内 `strategies/` 目录与 `.nexus-map/` 冷启动架构索引（[factor_eval.py](../signaldesk/factor_eval.py)、[storage.py](../signaldesk/storage.py)、[security.py](../signaldesk/security.py)、[scripts/setup.ps1](../scripts/setup.ps1)、[Settings.tsx](../frontend/src/Settings.tsx)）**：
  - 清理 4 项淘汰旧指标并将前缀规范为 `技术:`/`学术:`/`经典:`（16 因子），纯 NumPy 矩阵化 + `Store.bars_batch()` 将 150 股 × 1,000 根日线压至 `~7.6s`（演示环境实测 `0.81s`）；
  - 默认策略目录迁移至项目根目录被 `.gitignore` 忽略的 `strategies/`（冷启动在 `setup.ps1` 与 `Monitor.__init__` 自动建目录，并在「设置 → 运行方式」支持自定义目录），同步补全冷启动文档与 `.nexus-map/` 架构知识库。
- **全量验证与两轮三视口浏览器实机验收**：
  - `ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`545` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、`test_bt_v2_and_factors.py` + `test_strategy_dsl_and_horizons.py` + `test_integrations.py` **24 passed**（含 `strategies/` Git 忽略与冷启动建目录断言）；
  - 隔离演示服务完成 `1440×810`（浅色）、`1280×720`（深色）与 `390×844`（手机深色）两轮实机验收：首轮定位并修复了脚本页桌面双栏类名对齐、4 卡网格排布、`+ 添加` 按钮防折行/顶栏间距及 `vol_managed_trend.py` 默认 `UNIVERSE` 防 400；复测全部 **`PASS`**，全程 **Console errors = 0、HTTP >= 400 = 0、三视口零横向溢出**。

## 2026-12-16 阶段 3 三期（`bt-1.2.0`）与阶段 5（`bt-2.0.0`）：多股横截面轮动、20 因子板块体检与开放式 Python 策略研究平台

- **阶段 3 三期（`bt-1.2.0`）与阶段 5（`bt-2.0.0`）全栈交付**
  - **通用目标权重撮合、真实资金与多市场费率/滑点（[execution.py](../signaldesk/execution.py)、[macro.py](../signaldesk/macro.py)、[providers.py](../signaldesk/providers.py)）**：实现 `simulate_target_weights()`（支持非调仓日 `None` 自然仓位漂移、纯多头零杠杆约束、跨市场节假日停市顺延、每日标的/现金堆叠权重 `weights_history` 与真实资金费用统计 `capital_summary`）；支持真实 `initial_capital`、碎股/整股/港A整手（`fractional`/`whole`/`lot`，缓存券商 `lot_size`）、多市场费率模板（`fixed_bps`/`us_tiered`/`hk_tiered`/`cn_a_share`/`auto`/`custom`）与 `Amihud` 动态流动性冲击滑点；FRED 扩至 16 条序列接入 `DTB3` 3 个月美债实际无风险利率（`dtb3_daily_rate_map()` 严格按发布时刻对齐，用于 Sharpe/Sortino/CAPM 及可选闲置现金生息）。
  - **多股横截面轮动与 16 因子纯 NumPy 矩阵化板块体检（[backtest.py](../signaldesk/backtest.py)、[factor_eval.py](../signaldesk/factor_eval.py)、[storage.py](../signaldesk/storage.py)、[instruments.py](../signaldesk/instruments.py)）**：`BACKTEST_VERSION` 升至 `bt-2.0.0`，内置策略扩至 10 套，新增 `cross_section_rotation`（12-1 动量 / 60 日低波动 / 残差动量横截面排序 + 可选 Antonacci 双动量绝对趋势过滤）；[factor_eval.py](../signaldesk/factor_eval.py) 剔除早期已淘汰的 `zscore20`/`rank20`/`corr20`/`volume_v1_1d` 并将前缀规范为 `技术:`/`学术:`/`经典:`（共 16 项，含 `mom_12_1`、`rev_1m`、`neg_low_vol_60d`、`neg_beta_126d`、`ma200_dist_pct`），通过纯 NumPy 矩阵化、向量化 Wilder ATR14 / Yang-Zhang 波动率、BLAS 相关性矩阵与 `Store.bars_batch()` 批量 SQLite 读取大幅提速（60 股×1000 根 `step=5` 约 `3.5s`、150 股×1000 根约 `7.6s`，彻底消除大数据量超时），输出 5 点 IC 衰减（5/10/20/40/60d）、Q1–Q5 五分位与 Q5−Q1 多空价差、20 日秩换手，以及基于 GICS 板块映射的板块内 RankIC 与 Top-20% 板块集中度（HHI / 超配倍数）。
  - **开放式本地 `.py` 策略引擎、三层隔离沙箱与实验账本（[script_runner.py](../signaldesk/script_runner.py)、[_script_worker.py](../signaldesk/_script_worker.py)、[security.py](../signaldesk/security.py)、[storage.py](../signaldesk/storage.py)、[service.py](../signaldesk/service.py)、[app.py](../signaldesk/app.py)）**：默认策略目录落在项目根目录被 `.gitignore` 忽略的 `strategies/*.py`（支持在「设置 → 运行方式」或 `SIGNALDESK_STRATEGIES_DIR` 自定义目录，测试/隔离模式自动隔离在 `<data_dir>/strategies/`），亦支持内联代码运行（内置 3 套模板）；子进程经 `strategy_worker_environment()` 彻底剥离券商/QQ/Vault、全部 LLM API Key 与用户目录环境变量 + AST 白名单拦截 + CPython `sys.addaudithook` 阻断系统命令/网络/写盘/非标准库读盘 + 闭包私有 `BarContext`；实现自动尾部截断/暴涨/暴跌零未来函数体检 `run_causality_check()`（同时比对每日权重与 `compute_indicators` 摘要防假绿灯）与 Python 多起点矩阵 `run_python_horizon_matrix()`；在 SQLite 新增 `backtest_experiments` 实验台账（含多重检验试错次数预警、一键 PK 与回滚）；扩展 10 个本机专用 REST 端点与 5 类新 Agent 动作（总计 13 类，全部 LAN `403`）。
  - **前端升级与浮亏配色修复（[PythonScriptPanel.tsx](../frontend/src/PythonScriptPanel.tsx)、[WeightStackChart.tsx](../frontend/src/WeightStackChart.tsx)、[FactorAuditView.tsx](../frontend/src/FactorAuditView.tsx)、[ExperimentLedgerView.tsx](../frontend/src/ExperimentLedgerView.tsx)、[StrategyLab.tsx](../frontend/src/StrategyLab.tsx)、[App.tsx](../frontend/src/App.tsx)、[style.css](../frontend/src/style.css)）**：同步修复看板顶部负收益标签显示为绿色「浮亏」（跟随红涨绿跌配色）；策略区新增 `[ 内置 (10) | Python 脚本 ]` 切换、真实资金/市场费率/取整/滑点/`DTB3` 控件与独立「未来函数体检」徽章；右侧主画布扩展至 7 个分页（新增「因子体检」「实验账本」并在曲线页集成真实资金费用条、每日权重堆叠图与脚本 `plot_series` 副图）。
- **独立安全/因果审计修复与三视口浏览器实机验收**
  - 独立只读审计子智能体检出并全部修复 5 项高/中风险缺陷：沙箱防逃逸与 LLM Key/用户目录环境变量剥离 + `sys.addaudithook`、跨市场节假日停市零价格防误清仓、非调仓日 `None` 保持自然漂移与真实买入持有对照、`causality_check` 防假绿灯 + 多起点 12 个月窗口边界与独立起算重置、残差动量轮动预热开关与零波动率除零保护。
  - 新增 [test_bt_v2_and_factors.py](../tests/test_bt_v2_and_factors.py)（5 项专项测试覆盖多市场费率/整手/Amihud/DTB3、横截面轮动零未来函数、20 因子板块体检、三层沙箱安全阻断与 `.shift(-5)` 未来函数捕获、全量 API/Agent 动作与 LAN `403`）；全量门禁通过：`ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`532` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、全量 `pytest`（196 passed，沙箱外 `test_installed_sdk_sends_vault_bearer_without_hmac` 单独保留）及 `test_no_private_runtime_files_tracked` 通过。
  - 在隔离演示服务完成 `1440×810`（亮色）、`1280×720`（深色）与 `390×844`（手机深色）三视口浏览器实机验收：首轮实测捕获 `/api/backtest/check-causality` 中 pandas DataFrame `or` 真值歧义 400、切页重置因子体检结果与 1280px 窄输入占位符微截断，修复并重建后复测全部 `PASS`，全程 **Console errors = 0、HTTP >= 400 = 0、三视口零横向溢出**。

## 2026-12-16 左栏「巨震冷静」标签与全市场宏观挤兑红灯分层解耦

- **问题根因与分层修复（[forecast.py](../signaldesk/forecast.py)、[security.py](../signaldesk/security.py)、[service.py](../signaldesk/service.py)、[types.ts](../frontend/src/types.ts)、[WatchlistRail.tsx](../frontend/src/WatchlistRail.tsx)、[StockInspector.tsx](../frontend/src/StockInspector.tsx)）**：
  - 原逻辑在全市场触发 `liquidity_crunch`（近 20 日 `SPY`/`GLD`/`IBIT` 同跌且 `VIX >= 22`）时将所有未持仓标的左栏行动标签一刀切覆盖为 `巨震冷静`，遮蔽个股自身强弱差异；
  - 在 `rating.cooling_off` 新增向后兼容字段 `stock_shock` 与 `macro_only`（同步加入 `safe_snapshot` 白名单）：
    - **顶栏宏观红灯 + 右栏评级封顶至 `hold` 与警示横幅保持不变**（右栏横幅按 `macro_only` 区分「宏观流动性挤兑警戒」与「防接飞刀冷静期生效」）；
    - **左栏行动标签解耦**：仅当个股自身触发单日跌超 `3.0×ATR14` 或 `HV10/HV60` 波动跃升急跌（`stock_shock=True`）时标为 **`巨震冷静`**；仅宏观红灯生效（`macro_only=True`）时保留每只股票原本的 `弱势观望` / `震荡观望` / `持有观察` 等状态，仅将原本 `关注买点` 的强趋势观察股转为 **`暂缓低吸`**（并在图例补充说明）。
- **验证与文档同步**：
  - 更新 [docs/signals.md](../docs/signals.md) 与 [test_forecast.py](../tests/test_forecast.py)（新增 `stock_shock`/`macro_only` 与 `Monitor._build_verdict()` 4 场景断言）；
  - 全量检查通过：`ruff check signaldesk tests` 0 告警、前端 `tsc -b && vite build` 零错误构建、`test_forecast.py` + `test_macro.py` 18 passed、`test_no_private_runtime_files_tracked` 通过。

## 2026-12-15 规划 `bt-2.0.0` 自由 Python 策略引擎、移除旧版 3 行表达式脚本与分股组合标题优化

- **路线图升级（[TODO.md](../TODO.md)）**：
  - 新增 **阶段 5（`v1.5.0` / `bt-2.0.0`）**：规划面向 Agent 迭代研究的自由 Python 策略脚本引擎，支持直接编写与运行本地 `.py` 策略文件（`%LOCALAPPDATA%\SignalDesk\strategies\*.py`）及 HTTP 内联代码、自由调用内置或自建因果指标、动态控制标的池与连续仓位权重（默认纯多头零杠杆）、真实资金量（`initial_capital`）与美/港/A 股真实多市场费率/印花税/整手取整/滑点建模、子进程沙箱隔离与自动尾部篡改未来函数自检（`causality_check`）、实验台账与仓位堆叠图。
- **移除旧版 `custom_script` 3 行表达式 DSL（保持历史 SQLite 100% 兼容）**：
  - 删除 `signaldesk/strategy_dsl.py`，清理 [models.py](../signaldesk/models.py)、[app.py](../signaldesk/app.py)、[backtest.py](../signaldesk/backtest.py)、[service.py](../signaldesk/service.py)、[types.ts](../frontend/src/types.ts)、[HorizonMatrixView.tsx](../frontend/src/HorizonMatrixView.tsx)、[StrategyLab.tsx](../frontend/src/StrategyLab.tsx) 与 [style.css](../frontend/src/style.css)（同时清理 248 行冗余脚本样式）中的 `custom_script`、`POST /api/backtest/validate-script` 及 `validate_script` 动作，内置策略收敛为 9 套，Agent 工作台动作收敛为 8 类；
  - 在 `Monitor.strategy_portfolios()` 增加向后兼容清洗逻辑，自动剥离旧 SQLite 中残留的 `custom_script` 字段并将旧 `default_strategy_id: "custom_script"` 平滑回退至 `wave_pullback`，并补充单元测试锁定该兼容性。
- **分股策略组合抬头标题优化（[backtest.py](../signaldesk/backtest.py)、[service.py](../signaldesk/service.py)、[StrategyLab.tsx](../frontend/src/StrategyLab.tsx)）**：
  - 当组合中各标的分配了不同策略时，结果顶部抬头不再误显示全局主策略名称：已加载或新保存的组合优先显示**组合名称**（保存组合后抬头即刻刷新），未保存的临时分股组合统一显示 **`分股策略组合（N只）`**，多方案 PK 标签亦同步使用组合名或 `分股组合 · N股组合`。
- **文档与自动化验证**：
  - 同步更新 [README.md](../README.md)、[TODO.md](../TODO.md)、[docs/signals.md](../docs/signals.md)、[docs/agent-workbench-api.md](../docs/agent-workbench-api.md) 与 [docs/verification.md](../docs/verification.md)；
  - 全量门禁通过：`ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`503` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、`test_no_private_runtime_files_tracked` 通过；回归测试 `test_backtest.py`、`test_strategy_dsl_and_horizons.py`（7 passed，含旧版 `custom_script` SQLite 兼容与分股混合策略命名校验）、`test_api.py`、`test_lan.py`、`test_integrations.py` 全部通过（49 passed）。

## 2026-12-15 策略回测方案配方速览条、主分页归属解耦与多方案 PK 卡片升级

- **前端交互与可读性精修（[StrategyLab.tsx](../frontend/src/StrategyLab.tsx)、[StockInspector.tsx](../frontend/src/StockInspector.tsx)、[GuidePopover.tsx](../frontend/src/GuidePopover.tsx)、[style.css](../frontend/src/style.css)、[backtest.py](../signaldesk/backtest.py)、[forecast.py](../signaldesk/forecast.py)）**
  - **顶部主分页归属与单次方案配方速览条（`.bt-recipe-strip`）**：将 5 个主分页签提至右侧主区顶部，单次抬头与 4 张白话成绩单卡仅在「收益曲线 / K 线复盘 / 专业报告」视角显示，彻底消除切至「多方案 PK」或「多起点回测」时上下区间与指标打架的问题；在单次方案标题下方新增「成分配方速览条」，直观展示配权方式、再平衡周期及每只标的的权重与对应策略（超 5 只可一键展开）。
  - **多方案 PK 卡片化与一键「载入深挖」**：PK 页签顶部醒目展示共同对比起止区间与不裁切的「+ 加入当前配置 / 清空队列」按钮；折线图上方新增与曲线 1:1 同色的 `.bt-pk-card` 方案卡，支持展开查看每套方案的完整标的/权重/策略/脚本明细，并支持点击「载入深挖」一键回填左侧配置并跳回单次详情与 K 线复盘；同步更新 PK 指标对照表。
  - **白话指标与研究对齐**：优化 4 张成绩单卡文案（第 4 卡改为「近期是否依然有效」并直出前段 → 近段年化对比）、统一 10 张策略卡片等高无折行、在看盘页补充融合分「状态分」诚实提示并放开策略实验参数滑块范围（保留稳健默认值 + 一键恢复默认）。
- **构建、字号审计与三视口实机验收**
  - 前端 `tsc -b && vite build` 零错误通过，CSS 最小字号审计 **`515` 处全达标（`min=12.0px, bad=0`）**；
  - 在隔离演示服务完成 `1440×810`（亮色）、`1280×720`（深色）与 `390×844`（手机深色）三视口浏览器验收：10 套策略卡片实测等高 `285×58.45px`、3 股分股策略配方条实时联动、多方案 PK 隐藏单次 4 卡、展开成分配方与「载入深挖」回跳单次视图全部 `PASS`，全程 **Console errors = 0、HTTP >= 400 = 0、零横向溢出**。

## 2026-12-15 策略与回测工作台本机 Agent 实时操控接口与界面联动展示

- **本机 Agent 工作台操控接口与即时推送（[models.py](../signaldesk/models.py)、[service.py](../signaldesk/service.py)、[app.py](../signaldesk/app.py)）**
  - 新增 `BacktestWorkbenchActionRequest(StrictModel)`，支持 `configure` / `validate_script` / `run_backtest` / `run_horizons` / `add_to_compare` / `clear_compare` / `switch_tab` / `save_portfolio` / `load_portfolio` 共 9 类操控动作，并向本机暴露 `GET /api/backtest/workbench/schema`、`GET /api/backtest/workbench`、`POST /api/backtest/workbench/action` 与 `POST /api/backtest/workbench/clear-log`（均限 `127.0.0.1` + `signaldesk_session` Cookie，局域网一律返回 `403`）。
  - 在 `/api/stream` 新增事件唤醒机制（`socket_wake_events` + `_wake_all_sockets()`），Agent 执行动作后 `< 20 ms` 推送轻量 `workbench_meta`（仅含版本号、执行者、动作摘要、目标页签与近期记录，零大数据负载，`_for_lan()` 自动剥离），并保证对实盘/演示自选池 `portfolio:{mode}` 零修改。
- **前端工作台双向同步、实时状态条与接口抽屉（[types.ts](../frontend/src/types.ts)、[App.tsx](../frontend/src/App.tsx)、[StrategyLab.tsx](../frontend/src/StrategyLab.tsx)、[HorizonMatrixView.tsx](../frontend/src/HorizonMatrixView.tsx)、[style.css](../frontend/src/style.css)）**
  - `App.tsx` 监听 `data.workbench_meta.revision` 递增后自动切换至 `#/backtest` 并弹出操作提示；`StrategyLab.tsx` 拉取完整状态回填全部标的、策略、参数、自定义脚本、时间区间、增强开关、单次回测、K 线复盘、多起点矩阵与 PK 对比结果（消除首次挂载自动回测与多起点矩阵重复请求竞态）；
  - 在工作台顶部新增「Agent 实时操控状态条（`.bt-agent-live-bar`）+ 可展开操作时间线（`.bt-agent-timeline`）+ 一键清空」以及顶栏「Agent 接口」抽屉（一键复制动作 URL / `trust_env=False` Python 示例 / `curl` 示例）。
- **自动化验证与跨进程浏览器实机验收**
  - 在 [test_strategy_dsl_and_horizons.py](../tests/test_strategy_dsl_and_horizons.py) 新增 `test_workbench_agent_control_api_sync_and_lan_403`（覆盖全部 9 类动作、`/api/dashboard` `workbench_meta` 递增、实盘/演示自选零污染及 4 个端点 LAN `403` + 配对后 `_for_lan` 剥离）；
  - 全量门禁通过：`ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`502` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、私有运行文件追踪检查通过；
  - 在隔离演示服务完成**真实跨进程外部 Agent 操控 + 浏览器实时联动实测**：浏览器停留在 `1440×810`「看盘与指标」页、全程不点击任何按钮，外部进程依次发送 `run_backtest`（`Antigravity` · NVDA 波浪回踩 → `replay`）与 `run_horizons`（`Codex` · 3 股通道脚本 12M 滚动），页面即时自动跳转 `#/backtest`、实时渲染 `.bt-agent-live-bar` / K 线复盘 / 多起点矩阵（72 格）及 `#2` / `#1` 操作时间线，并在 `1440×810`（亮色）、`1280×720`（深色）与 `390×844`（手机深色）全部验证零横向溢出、**Console errors = 0、HTTP >= 400 = 0**。

## 2026-12-15 开放因子脚本化、看板/回测口径统一修复与「多起点回测」多周期矩阵看板

- **三轮回测研究结论落地与核心口径修复**
  - **波浪未确认拐点投票修复（[wave_trend.py](../signaldesk/wave_trend.py)）**：合并 `review.patch`，将道氏结构趋势投票严格收敛至最后 4 个已确认拐点（保留末端未确认拐点用于图表绘制），消除看板 `compute_wave_trend()` 与滚动 `rolling_wave_trend_signals()` 的方向与防守位差异并新增回归单测。
  - **宏观六分项口径统一与缺数诚实处理（[macro.py](../signaldesk/macro.py)、[strategy_dsl.py](../signaldesk/strategy_dsl.py)、[backtest.py](../signaldesk/backtest.py)）**：重构 `rolling_macro_regime()`，完整对齐 `compute_macro_regime()` 的全部六分项规则（含 `WALCL−TGA−RRP` 10 年 `-1σ` 与 `SOFR−IORB > 0`、`NFCI`、`HY OAS/BAA10Y` 10 年分位与 `<10%` 过热、`DFII10` 与 `T10Y3M` 倒挂、`SPY/QQQ/RSP/IWM/HYG/IEF` + 11 板块广度与进攻防御风格、`VIX/VIX3M` 与 `SPY HV20` VRP）；在真实 35 个月末研究样本（`2024-01` 至 `2026-11`，含 `2024-04-30`）上验证 `16:00 ET` 与 `16:30 ET` 两种截断下 **红灯差异 = `0/35`、象限差异 = `0/35`**（修复前为 `13/35` 与 `7/35`）；新增 `unavailable_count`/`missing_pillars` 及 `macro_available` 因子，宏观缺失时 `not macro_headwind` 返回 `False`，绝不把未知当成风险解除。
  - **未复权拆股断点检测与 252 日预热收紧（[history_sources.py](../signaldesk/history_sources.py)、[service.py](../signaldesk/service.py)、[factors.py](../signaldesk/factors.py)）**：实现 `detect_unadjusted_split_gaps()` 并接入多源拉取与回测质检，实测精准捕获 2025-12-05 `XLK/XLY/XLU/XLB` 2:1 未复权台阶，对已连续复权的 `XLE`、16 只新组实盘样本及盘中暴跌零误报；`high_52w_ratio` 在看板与滚动面板均强制要求满 `252` 根连续已确认日线预热；在 `run_backtest()` 中透出 `SPY.US` 自身残差缺失差异说明与稀疏成交在场比例提示。
- **开放因子安全脚本工作室、组合层契约预留与「多起点回测」多周期矩阵**
  - **安全 AST 脚本引擎与前端工作室（[strategy_dsl.py](../signaldesk/strategy_dsl.py)、[models.py](../signaldesk/models.py)、[app.py](../signaldesk/app.py)、[StrategyLab.tsx](../frontend/src/StrategyLab.tsx)）**：开放 67 个严格因果因子与 13 个因果函数，支持 `POST /api/backtest/validate-script`（LAN 返回 `403`）、点击字典光标处插入、4 项低参数独立基础规则（通道回归 `30/70`、年度高点 `0.80/0.75`、波浪前高、波动加速，未经稳健性验收的多因子模板独立折叠标注为实验）；实测 MA200 / 金叉 / MACD / 唐奇安 20-10 内置策略与同规则 DSL 净值最大差 `<= 1e-12`；组合层 `StrategyPortfolioItem` 向后兼容预留 `strategy_version`、`effective_start_date`、`effective_end_date` 与 `custom_script`。
  - **多起点多周期回测矩阵（[backtest.py](../signaldesk/backtest.py)、[service.py](../signaldesk/service.py)、[HorizonMatrixView.tsx](../frontend/src/HorizonMatrixView.tsx)、[style.css](../frontend/src/style.css)）**：新增 `run_horizon_matrix()` 与本地专用 `POST /api/backtest/horizons`（LAN `403`）及因果复用缓存；在研究新组 16 股（`2024-07` 至 `2026-11`，通道 `30/70`，单边 `10 bp`）上精确复现 **12 月滚动 `16 × 18` 双达标 `129/288`**、**12 月不重叠 `16 × 2` 双达标 `14/32`**，且与单次 `run_single_asset_strategy()` 逐格 `0.00` 误差对齐；前端提供 `3/6/12/24/36/60/120` 月与完整样本切换、逐月滚动/不重叠切换、7 状态明暗高对比度色块与图例、单格详情条、一键跳转同窗 K 线复盘与前瞻组合草稿预填。
- **全量自动化门禁与四视口浏览器实机验收**
  - 新增 [test_strategy_dsl_and_horizons.py](../tests/test_strategy_dsl_and_horizons.py)（8 大核心场景全覆盖）；全量门禁通过：`ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`488` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、私有运行文件追踪检查通过、全量 `pytest -q` **193 项全部通过**（`192 passed` + 沙箱外 `test_installed_sdk_sends_vault_bearer_without_hmac` 通过）。
  - 在隔离演示服务完成 **`1440×810`（亮色）、`1280×720`（深色）、`390×844`（深色）与 `360×640`（深色）** 四视口浏览器实机验收：脚本编辑器、67 因子/13 函数字典、语法校验、多起点矩阵滚动/不重叠与期限切换、单格详情与同窗 K 线复盘跳转、窄屏固定首列与矩阵内部横滑全部 `PASS`，全程 **Console errors = 0、Page errors = 0、HTTP >= 400 = 0**；并根据实测反馈即刻修复 `.hm-scroll` 横滑左侧 `5px` 首列漏边与窄侧栏搜索占位符微截断后重新构建审计通过。

## 2026-12-15 策略与回测工作台 UX 易用性重构（自定义时间区间、智能选股与紧凑策略排版）

- **参考主流专业量化平台（TradingView Strategy Tester / Portfolio Visualizer / Composer / Koyfin）完成交互重构**
  - **后端自定义时间区间与零未来函数因果校验（[models.py](../signaldesk/models.py)、[backtest.py](../signaldesk/backtest.py)、[service.py](../signaldesk/service.py)）**：为 `BacktestRequest` 与 `StrategyPortfolio` 增加严格 `YYYY-MM-DD` 与 `start_date < end_date` 校验，在保持前置指标/MA200/波浪/筹码完整预热的前提下精确切分模拟区间；透传 `available_start_date` / `available_end_date` / `date_adjusted_note`，请求起点早于标的最早日线时自动对齐并给出透明提示；[test_backtest.py](../tests/test_backtest.py) 新增自定义区间预热、越界提示与尾部篡改零未来函数不变量回归测试（18 项全部通过）。
  - **前端全量交互重构（[StrategyLab.tsx](../frontend/src/StrategyLab.tsx)、[BacktestChart.tsx](../frontend/src/BacktestChart.tsx)、[App.tsx](../frontend/src/App.tsx)、[types.ts](../frontend/src/types.ts)、[style.css](../frontend/src/style.css)）**：
    - 顶部新增全宽**全局回测控制栏**：快捷时间区间胶囊（`近6月 / 近1年 / 近2年 / 近3年 / 今年 / 全部`，点击即刻重算）+ 原生双日期框自定义起止日 + 常驻 `运行回测`（支持 `Ctrl+Enter` 快捷键）与 `PK` 按钮 + 已保存模拟组合快速下拉切换；
    - 重构「标的与组合」：新增支持中文名/代码/ETF 联想、键盘导航与逗号/空格批量粘贴的智能搜索框、一键「从自选勾选」可视化多选抽屉（支持按全部/持仓/★收藏/热门ETF/自选分组过滤及单股一键「单测」）、一键导入本人当前持仓/★收藏以及自定义权重 `均分 / 归一 100%` 与可选「分股独立策略」开关；
    - 重构「选择策略」：由易拥挤折行的 2 列大卡片墙改为分类筛选（`全部 / 趋势波浪 / 点位/评分 / 经典对照`）+ 紧凑单列策略清单 + 可折叠「当前规则速览」；
    - 重构右侧主画布为 **4 大主分析分页**（`收益与回撤曲线` | `K 线买卖复盘` | `多方案 PK` | `专业量化报告`），免去多屏纵向滚动；修复冷启动直达 `#/backtest` 会话建立前提前请求 401、移动端 CSS 层叠顺序及 `360px` 窄屏图例顶距细节。
- **全量回归与四视口明暗双主题实机验收**
  - `ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`453` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、全量 `pytest` **184 项全部通过**（含测试提速改造后全量回归压至 ~1m25s）；
  - 浏览器实测覆盖 `1440×810`（亮色）、`1280×720`（深色）、`390×844`（深色）与 `360×640`（深色）四视口，时间区间快选与自定义起止、中文搜索联想、自选勾选器、经典 60/40、多方案 PK、4 大主分析分页及手机单列堆叠全部 `PASS`，Console error = 0、HTTP >= 400 = 0。

## 2026-12-15 阶段 4（`v1.4.0` / `hist-1.0.0`）：长桥历史 K 线额度治理与免代理直连多源历史底座

- **四级分层历史预算与免代理直连多源引擎**
  - **统一只读多源底座与四级调度（[history_sources.py](../signaldesk/history_sources.py)、[models.py](../signaldesk/models.py)、[service.py](../signaldesk/service.py)、[app.py](../signaldesk/app.py)）**：新增向后兼容的 `Settings.history`（`HistorySettings`）与 `ReadOnlyHistorySource` 协议；实现中国大陆免代理直连前复权适配器 `EastMoneyHistorySource`（`push2his.eastmoney.com`，`fqt=1`，`trust_env=False`，兼容 `BRK.B`/`BF.B` 搜索解析并持久化 `em-secid-map`，A 股手数 `×100`，`0.9s` 节流）与 `TencentHistorySource`（`web.ifzq.gtimg.cn`，`qfq`，带 10 天重叠的 2 年分段拼接且强制近期窗口成功校验，持久化 `tx-secid-map`）；全部公开源日线统一经 `calendar.py` `ts in cal.sessions` 与 `bar_end(open_utc, "day", market) <= now` 严格因果过滤。
  - **四级分层与两条一致性红线**：实现线程安全的 `HistoryBudgetManager`（`T0` 持仓/收藏/设价必保、`T1` 14 天半衰期查看热度 Top-N + 分组白名单、`T2` 普通自选懒加载、`T3` 跨月冷标的只读冻结；持久化 `history-used:{YYYY-MM}` 实现本月已用标的 0 额外消耗复用与自动拉新软上限）；混合分流将 22 只宏观 ETF、港/A 股日线、回测临时标的（`backtest-live-fwd-v3`）及 `301607` 满额降级导入公开源，`301606` 临时限流立即冷却不切源震荡；按 `(source, symbol)` 串行拉取锁并持久化 `history-providers:live`，严格执行同源增量、切源最小样本数与末日不倒退校验后原子 `replace_bars()`，杜绝跨源混拼。
  - **前端交互与「历史与额度」设置页（[Settings.tsx](../frontend/src/Settings.tsx)、[App.tsx](../frontend/src/App.tsx)、[types.ts](../frontend/src/types.ts)、[style.css](../frontend/src/style.css)）**：新增实盘可见页 2 秒停留上报（60 秒前端节流）、T2/T3 按需加载与跨月冻结提示条（防切股竞态、即时回写股票状态）、设置页「历史与额度」配置标签（月度额度进度条、T0–T3 与缓存来源统计、一键刷新、分层/分流开关、分组白名单芯片与回测临时缓存清理，移除「融合规则」页重复缓存块），并修复移动端 `.toast` 缺少 `transform: none` 导致的左侧裁切问题。
- **独立代码审计、全量回归与双视口浏览器验收**
  - 独立审计子智能体检出并一次性修复全部 18 项问题（含增量 `need_full` 恒真、日历越界 `DateOutOfBounds`、快照分层 $O(N^2)$、`HistoryBudgetManager` 线程安全、切源最小样本安全阀、腾讯近期窗口拒截断、T3 转 T2 保活更新入口等），同时修复全量回归中暴露的 `301606` 回填中止与本月已激活缓存恢复边界；
  - 新增 [test_history_sources.py](../tests/test_history_sources.py)（9 项单测）；全量门禁全部通过：`ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`431` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、私有运行文件追踪检查通过、全量 `pytest -q` **182 passed**（含 `test_installed_sdk_sends_vault_bearer_without_hmac` 沙箱外复核通过）。
  - 在隔离演示服务完成 `1440×810`（亮/深色）与 `390×844`（深色）双视口实机浏览器验收：额度进度条、分层统计、一键「刷新」按钮（`GET /api/history/status` 与 `GET /api/cache/backtest` 均 `200`）、白名单分组芯片、保存设置无转圈卡死以及手机端 `.toast` 居中完整展示（`left=10, right=365 <= 390`）全部 `PASS`，全程 **Console errors = 0、Page errors = 0、HTTP >= 400 = 0**。

## 2026-12-14 阶段 3（`v1.3.0` / `bt-1.1.0`）：独立「策略与回测」工作台、AI 复核持仓无关标准化与详情圆角精修

- **独立策略与回测工作台（一期 + 二期核心）**
  - **因果策略与增强引擎（[backtest.py](../signaldesk/backtest.py)、[wave_trend.py](../signaldesk/wave_trend.py)、[forecast.py](../signaldesk/forecast.py)、[factors.py](../signaldesk/factors.py)、[macro.py](../signaldesk/macro.py)、[service.py](../signaldesk/service.py)、[app.py](../signaldesk/app.py)、[demo.py](../signaldesk/demo.py)）**：扩展演示基准日线至 `1,000` 根；新增 `rolling_wave_trend_signals()`（单遍前向因果 ZigZag 状态机 + `last_confirmed_low` + 滚动 126 日通道）、`rolling_price_levels()`（纯价格因果点位与 126 日滚动筹码）、`rolling_academic_panel()`（前向分段对齐 `SPY` 残差动量等）与 `rolling_macro_regime()`（按发布时刻严格截断）；实现 9 套策略 + 7 项学术/宏观增强层 + 样本内外边际归因 + 多模拟组合管理与同屏 PK 对比（`strategy_portfolios:{mode}` 与 `backtest-live-fwd-v3` 彻底隔离实盘，全部局域网 `403`）；统一收口 `ensure_backtest_frame()` 并对长桥 `301607`/`301606` 返回可读前端提示。
  - **独立前端页面与交互打磨（[StrategyLab.tsx](../frontend/src/StrategyLab.tsx)、[BacktestChart.tsx](../frontend/src/BacktestChart.tsx)、[SignalReplayChart.tsx](../frontend/src/SignalReplayChart.tsx)、[App.tsx](../frontend/src/App.tsx)、[style.css](../frontend/src/style.css)）**：顶栏新增 `[ 看盘与指标 | 策略与回测 ]` 保活切换（`#/monitor` ↔ `#/backtest`），手机底栏升级为 4-Tab（新增「回测」）；提供 3 步极简选策/选股/复盘、4 张白话成绩单、净值与回撤曲线、单股 K 线 B/S/X 信号复盘、配置变更脏状态提示条与二级折叠专业量化体检报告；修复主题切换瞬间按钮闪白（`html.theme-switching`）并补齐深色模式芯片/按钮高对比度样式。
- **AI 复核标准化（持仓无关）与「详情」按钮圆润化**
  - [models.py](../signaldesk/models.py)、[security.py](../signaldesk/security.py)、[agent_bridge.py](../signaldesk/agent_bridge.py)、[codex_bridge.py](../signaldesk/codex_bridge.py)、[StockInspector.tsx](../frontend/src/StockInspector.tsx)：新增 `stance_tag` 与 `key_levels` 字段及 `AnalysisResult.strict_output_schema()`，从 `safe_snapshot()` 移除 `position_weight_percent`/`long_position_assigned`/`long_plan.watch_only/status` 并显式标注 `position_agnostic: true`，输出压缩为立场标签 + `<= 95` 字精炼结论 + 关键价位 + 3 条量化证据；补齐 `:root` 缺失的 `--radius-controls: 8px` 并将 `.verdict-expand-btn` 调整为 `999px` 胶囊圆角。
- **独立量化因果审计、测试与四视口浏览器实测**
  - 独立审计子智能体查出并修复全部 6 项严重 + 7 项中等问题（含 `SPY` 前向分段对齐、跨市场休市生存掩码、部分仓位零幽灵换手、无量纲 `cost_drag` 与全样本 Sortino 分母、隔夜/日内再平衡拆分、OOS 一致性门控与手机底栏避让）；
  - 新增 [test_backtest.py](../tests/test_backtest.py)（17 项测试，含全部 9 套策略与 7 项增强层的破坏性尾部截断/暴涨 10 倍/暴跌 90% 零未来函数不变量门禁）；完成 `1440×810`、`1280×720`、`390×844`、`360×640` 四视口明暗双主题浏览器验收与复测，全部 `PASS`。

## 2026-12-07 阶段 2（`v1.2.0` / `macro-1.2.0`）：跨资产黑天鹅冲击诊断、波动率期限与状态切换、防接飞刀冷静期与组合隐形同源风险

- **后端因果引擎与白名单脱敏升级**
  - **跨资产共振雷达与 VIX 期限结构（[macro.py](../signaldesk/macro.py)、[demo.py](../signaldesk/demo.py)）**：`MACRO_RULE_VERSION` 升至 `macro-1.2.0`；FRED 序列扩至 15 条，新增 `VXVCLS`（`VIX3M`）并在第 ⑥ 项「波动与美元」接入 `VIX / VIX3M` 期权期限结构（`> 1.0` 倒挂红灯与警报、`>= 0.95` 趋平黄灯）；独立基准分区 `macro-live-fwd-v3` 扩展 `IBIT.US`、`TLT.US`、`GLD.US`、`COPX.US`（严禁混入自选池）；实现 `compute_cross_asset_shock()`（严格按共同交易日交集对齐，计算 1/5/20/60 日联动矩阵、Kritzman 20/60 日主成分吸收率 Absorption Ratio、4 组滚动相关性突变、BTC/AI/黄金专属叙事锚及 4 类黑天鹅冲击指纹定性）。
  - **波动率跃升、防接飞刀冷静期与组合同源风险（[factors.py](../signaldesk/factors.py)、[forecast.py](../signaldesk/forecast.py)、[service.py](../signaldesk/service.py)）**：`compute_academic_factors()` 新增 `yang_zhang_hv10_pct`、`vol_accel_ratio`（`HV10/HV60`）与 `vol_regime_shift`（`>= 1.6`）；新增 `compute_portfolio_correlation_risk()` 基于 60 日前复权收益率相关性矩阵特征值测算有效独立风险因子数 $N_{\text{eff}}$ 与高相关聚簇配对（零股数/成本隐私输入）；`compute_forecast()` 新增极端波动 `cooling_off` 冷静期护栏（近 3 日单日暴跌 `>= 3.0×前日ATR14` 且未反包、`vol_regime_shift` 叠加 5 日跌 `<= -4%` 或全市场 `liquidity_crunch` 时仅封顶评级 `hold` 并追加护栏说明，绝不篡改客观 `score` 与参考买卖价位），左栏同步透出 `巨震冷静` 行动标签。
  - **定量触发 + 官方 Agent 归因分工（[security.py](../signaldesk/security.py)、[agent_bridge.py](../signaldesk/agent_bridge.py)）**：`safe_snapshot()` 白名单透传脱敏后的 `vix_term`、`cross_asset`、`vol_accel_ratio` 与 `cooling_off`；`build_analysis_prompt()` 增加引导 Antigravity ACP / Codex exec 聚焦辨析「一次性流动性/情绪错杀 vs 破坏盈利/CapEx/货币信用假设的范式拐点」的归因提示，纯手动触发与零隐私边界不变。
- **前端界面升级**
  - [MacroRegimePanel.tsx](../frontend/src/MacroRegimePanel.tsx) 新增第 3 页签「跨资产冲击与共振」（顶栏危机态自动警示、冲击定性双卡、吸收率进度条与 `VIX/VIX3M` 3 格、跨资产联动矩阵可横滑表、4 组相关性突变卡、BTC/AI/黄金三列叙事锚、组合隐形同源风险卡与聚簇标的点击跳转）并完善「口径与学术依据」第三节；[StockInspector.tsx](../frontend/src/StockInspector.tsx) 新增「防接飞刀冷静期生效」警示条（附一键切至「AI 复核」归因按钮）与波动跃升角标；[WatchlistRail.tsx](../frontend/src/WatchlistRail.tsx) 补齐「巨震冷静」标签图例。
- **自动化门禁与四视口浏览器实测（含实测缺陷即修即验）**
  - 新增 VIX 期限结构倒挂/趋平、4 类跨资产冲击定性、吸收率、`HV10/HV60` 跃升、组合高同源 vs 独立分散、单日 `3×ATR` / 短波急跌 / 流动性挤兑冷静期（并同步修正单日暴跌 ATR 取暴跌前一日基线的因果细节）及 Agent 脱敏归因专项单测；全量门禁全部通过：`ruff check signaldesk tests` 0 告警、CSS 最小字号审计 **`366` 处全达标（`min=12.0px, bad=0`）**、前端 `tsc -b && vite build` 零错误构建、全量 `pytest -q` **156 passed**。
  - 在隔离演示目录启动无界面服务，使用浏览器实测 **`1440×810`、`1280×720` 桌面 16:9** 与 **`390×844`、`360×640` 手机竖屏** 四种视口：首轮实测捕获 `.wt-modal-tabs` 在高受限视口下因缺少 `flex-shrink: 0` 出现垂直压缩裁切（`1280×720` 为 `22.30px`、`390×844` 为 `15.38px`），立即为 `.wt-modal-tabs` 补齐 `flex-shrink: 0; overflow-y: hidden;` 及 `.macro-modal-body` `flex: 1 1 auto; min-height: 0;` 后重建复核：`1280×720` 恢复 `49.80px`、`390×844` 恢复 `47.80px`，4 个页签按钮稳定 `38.80px` 无任何裁切，四视口零横向溢出，表格容器横滑顺畅，全程 **Console errors = 0、Page errors = 0、HTTP >= 400 = 0**。

## 2026-12-02 阶段 1（`v1.1.0`）：手机竖屏适配、设置页局域网配对记忆、亏损分层估值、11 大 GICS 板块热力与三市场标签统一

- **后端与安全架构升级**
  - **局域网热启停与设备记忆（[lan.py](../signaldesk/lan.py)、[app.py](../signaldesk/app.py)、[desktop.py](../signaldesk/desktop.py)）**：新增 `Settings.lan`（默认关闭、向后兼容）与同事件循环二级私有网卡监听控制器 `LanListenerController`（主端口冲突时自动递增探测）；实现 3 分钟用完即焚的 6 位一次性短码（连续输错 5 次触发 `429` 限流）、30 天滑动有效期高熵设备令牌（`HttpOnly; SameSite=Strict` Cookie，SQLite 仅存 SHA-256 哈希，服务重启免重连）、设备改名/单踢/全吊销（WebSocket 同步感知并即时断开），保留 `--lan` CLI 参数兼容与私有 IPv4/只读脱敏硬红线。
  - **亏损公司（`PE <= 0`）分层估值与差异化风控（[forecast.py](../signaldesk/forecast.py)、[service.py](../signaldesk/service.py)、[security.py](../signaldesk/security.py)）**：新增 `classify_unprofitable_profile()` 区分「未盈利·趋势观察（`growth_observing`）」与「困境亏损警示（`distressed`）」；停用失真负 PE 利差算式，成长观察层切换至低权替代口径（PB / 总市值 / 52W 高点比 / 波动率 / 残差动量），默认全量未盈利公司封顶 `hold` 且永不输出 `strong_buy`；在 `RuleSettings` 新增默认关闭的进阶开关 `allow_unprofitable_growth_buy`（满足大市值、非负净资产、强趋势且尾部可控时最高评至 `buy`）；严重困境（负净资产或弱势）封顶收紧至 `reduce`；`verdict` 与 `safe_snapshot()` 同步透传 `loss_profile`。
  - **全市场 11 大 GICS 板块热力与宏观风格轮动（[macro.py](../signaldesk/macro.py)、[demo.py](../signaldesk/demo.py)、[security.py](../signaldesk/security.py)）**：扩展独立基准池至 18 只（6 只核心基准 + 11 大 GICS 一级行业 ETF + `SOXX` 半导体前瞻，独立缓存于 `macro-live-fwd-v3` 绝不混入自选）；新增 `compute_sector_rotation()` 计算 `1/5/20/60日` 表现、相对 `SPY` 超额强弱（RS）、站上 `MA50/MA200` 板块广度（`narrow_leadership` 窄幅抱团背离触发第 ⑤ 项黄灯与警报）以及 `XLY/XLP`、`XLK/XLU`、`HYG/IEF` 进攻/防御风格比值，并纳入 `safe_snapshot()` 白名单。
- **前端界面、移动端适配与本机二维码**
  - 新增零依赖纯 TypeScript QR Code 编码器（[qr.ts](../frontend/src/qr.ts)）；「设置 → 局域网配对」支持一键热启停、多网卡地址切换、大号短码倒计时、SVG 二维码扫码直连、设备改名与单踢/全吊销；手机配对页支持 `?pair=` 扫码自动回填并记忆设备。
  - 「市场大势」弹窗新增「板块热力与轮动」页签（支持 `1/5/20/60日` 周期与「全市场 11 大板块 / 我的自选聚合」双视角，7 档热力色阶适配深浅双主题与红绿涨跌反转）；左栏三市场首行统一展示行动状态标签、次行保留市场与非正股类型徽章；右栏估值卡适配未盈利替代维度与风险提示条。
  - 完整实现平板（`<= 1024px`）与手机竖屏（`<= 768px` / `<= 430px`）响应布局：`viewport-fit=cover` + `100dvh` + 安全区、底部固定 3-Tab 单栏导航（`自选` | `K线` | `研判`）、全宽 Bottom Sheet 弹层、移动端 K 线默认收起右侧筹码柱（可一键展开）并优化 `touch-action: pan-y` 与点选查价。
- **自动化验证与四视口浏览器实测**
  - 后端 `ruff check signaldesk tests` 零告警；全量 `pytest -q` **153 项全部通过**（含新增的局域网热启停/跨重启记忆/限流/吊销、亏损分层估值与开关、11 板块广度/窄幅抱团/风格轮动、设置差量保存防阻塞以及私有运行文件追踪检查）；CSS 最小字号审计 `334` 处全部达标（`min=12.0px, bad=0`）；前端 `tsc -b && vite build` 零错误构建通过。
  - **保存设置防长阻塞修复**：修复 `PUT /api/settings` 原本无条件同步串行重建全池标的且与 WebSocket `snapshot()` 争抢主事件循环导致实盘大自选池下按钮长时间转圈的问题（改为精准差量重建 + 大池后台异步刷新 + `snapshot()` 移入工作线程 + 局域网多网卡并发快速停服 + 前端 `api()` 20s 超时兜底）；实测 95 股场景下切换模式/通知/未盈利开关/融合权重响应均压至 `31–57ms`。
  - 在隔离演示目录启动无界面服务，使用浏览器实测 **`1440×810`、`1280×720` 桌面 16:9** 与 **`390×844`（9:19.5）、`360×640`（9:16）手机竖屏** 四种比例：零横向溢出、Console errors = 0、Page errors = 0、HTTP >= 400 = 0；实测通过三市场状态标签对齐、12 板块热力矩阵周期/视角切换、局域网热启停与 SVG 二维码配对、融合规则开关、手机 3-Tab 单栏切换、Bottom Sheet 弹层与 K 线默认收起筹码柱，并根据 `360×640` 实测截图顺手精修了极窄屏标的胶囊、点位换行与移动端买卖色带重叠文字后重新完成构建审计。

## 2026-11-26 精简发布 CI

- 保留 `develop` 推送以及面向 `develop`、`main` 的 PR 检查，取消 `main` 推送时的重复工作流；检查任务和 `main` PR 保护不变。实际合并提交或绕过 PR 的 `main` 推送不再触发该工作流。变更须随发布 PR 合入 `main` 后，才对其后续推送生效。
- 工作流 YAML 解析及四种 PR/推送分支触发情况核对通过；私有运行文件隔离测试通过。本次未修改应用代码，未在本地重跑全量测试和前端构建。

## 2026-11-26 Git 协作说明

- 明确个人未共享分支可使用 rebase，涉及多人协作或共享分支时优先使用 merge，保留共同历史；补充 merge 仍可能产生冲突及冲突后重新验证的说明。贡献 PR 默认改用合并提交，并提醒合并标题须符合中文规范。
- 本次仅调整文档；检查文档差异及私有运行文件隔离，未改动程序、CI 配置或指标口径。

## 2026-11-26 恢复分支保护

- 恢复 Agent 临时分支的本地推送限制和 PR 来源限制；`main` 的 PR 须来自本仓库的 `develop`、`release/*` 或 `hotfix/*`，中文标题沿用放宽后的格式。`main` 现有的保护规则和工作流在发布 PR 合入前仍按其现有版本生效。
- 从实际工作流提取来源检查脚本，验证 9 种本仓库、外部仓库、白名单分支和 Agent 分支组合；验证本地钩子拒绝临时分支推送、允许删除远端旧分支。YAML 解析及中文标题、私有文件专项测试（10 项）通过。

## 2026-11-26 CI 流程调整

- 保留构建、测试和敏感文件检查，移除 CI 对 PR 来源分支及本地 pre-push 的分支名称限制。提交和 PR 标题仍须包含中文摘要，类型、可选范围、冒号和空格的写法更灵活；`main` 的 PR 审查流程不变。
- 原有全量测试 140 项通过；新增标题规则与私有文件专项测试 10 项通过。Ruff、前端生产构建、工作流 YAML 解析和最小字号审计通过（301 处，最小 12px）。全量测试有 1 条既有 Starlette 弃用提示。GitHub 托管运行及独立配置的保护规则需在推送后核验。

## v1.0.0 首个正式大版本

- 发布范围包括多市场自选与证券类型、长桥调用调度、日线缓存、局域网只读访问及本地数据清理。下方各项记录覆盖本版本的功能验收。

## 2026-11-26 左栏行情对齐

- Playwright 在 1440×810 和 1280×720 下检查 10 个美股、港股和 A 股样例，包含 BRK.B、MSFT、AMZN、带后缀的五位港股代码和杠杆 ETF。首行标签、价格以及次行涨跌幅和评级均按列对齐，验证键盘选股可用。
- 用六位数价格验证窄栏的标签省略交互。长标签保留全文提示。生产构建、140 项 pytest、Ruff 和 CSS 字号审计通过，最小字号 12px。

## 2026-11-26 长桥调用调度与看板布局

- 使用模拟长桥接口验证 137 个跨市场标的合并为一次报价请求，已订阅标的保留订阅。推送正常时无需定时重拉，报价缺失、停更、队列溢出时按标的补查。
- 测试覆盖日线缓存命中、休眠后的缺口补齐、同步期间继续消费行情，以及触及历史频率与月度额度后的退避。真实长桥账号的调用量留待实盘观察。
- Playwright 在 1440×810 与 1280×720 下验证自选同步占一行，高 23px，最小字号 12px。风控警示和采纳计划价并排，可用键盘展开警示或打开已预填计划价的弹窗。
- 全量 pytest 140 项、Ruff、前端生产构建与私有运行文件审计通过。CSS 字号审计共 301 处，均达到 12px。

## 本地数据清理脚本

- 在独立演示目录启动 Windows 无托盘服务，再用 `Clean-SignalDesk.cmd cache` 确认清理。服务正常退出，SQLite 的 K 线记录从 10,985 条降到 0。
- 测试覆盖缓存模式保留设置与凭据、重置模式删除指定数据库及应用生成文件、保留同目录其他文件，以及取消清理时保留运行中的实例。

## 2026-11-26 证券资料与局域网访问

- Chromium 使用隔离演示库，从私有 IPv4 登录。尝试错误访问码后用正确访问码进入，收到 WebSocket 快照，设置接口返回 403，快照省略账户数量。1440×810 与 1280×720 下验证五位港股编号、中文名称、分类标记、市场切换及 K 线。
- 全量 pytest 133 项通过。前端生产构建、Ruff 和私有运行文件审计通过。
- 本机数据库迁移后港股和沪深 K 线行数为 0，美股缓存保留。新版服务在原端口恢复实盘同步，内网未登录的看板请求返回 401。
- 迁移测试覆盖旧港股代码、分组与估值键、只清理指定市场的 K 线及重复启动保留新缓存。分类测试区分上证指数和平安银行，覆盖港股指数、港股和沪深 ETF、杠杆及反向产品、权证。

## 2026-11-25 多市场选股栏本地验收

- 使用独立演示库验证 8 只美股、1 只港股和 2 只沪深 A 股。Chromium 在 1440×810、1280×720 下切换市场、选择标的并核对对应 K 线与计价币种。市场按钮和价格行均通过边界检查，页面无横向溢出。
- 自选分组和市场条件取交集。港股支持补零搜索 `00700`，深市搜索 `000001` 保留前导零。API 测试覆盖手动添加、收藏与移除港股，以及模拟券商混合市场持仓、自选合并和分市场估值权限错误。
- 日期用例覆盖香港和沪深当地午夜日线、午休、节假日、半日市及港股收市竞价。仓位用例覆盖同币种净资产、缺少换算分母和人民币港股柜台的报价币种。
- 前端生产构建与 Ruff 通过。CSS 字号审计共 301 处，最小值 12px。券商接口使用测试替身验证，真实长桥账号的数据权限和行情需要在验收账户中核对。

## 2026-11-25 GitHub 多人协作基线

- **发布内容**。在临时目录用 `git clone --no-local` 复现 Git 传输。克隆内的分支与标签历史中无 `.agents/skills/` 路径，逐一查询原目录的 19 个文件对象均返回 `missing`。本机原始提交历史已归档至 `refs/archive/before-skill-cleanup`。
- **中文提交**。在临时克隆启用钩子后，实际提交 `fix(chart): 修复缩放范围丢失` 成功，纯英文摘要被拒绝。PR 校验接受规范的中文标题，拒绝英文摘要和缺少类型的标题。历史检查能够发现先添加、后移除的技能文件，普通合并可通过。
- **全新安装**。Windows 临时克隆执行 `uv sync --frozen`、Ruff、`pytest -q`、`npm ci` 与前端生产构建成功。111 项测试通过，依赖产生 1 条 Starlette TestClient 弃用提示。项目 CSS 共 299 处显式像素字号，最小值为 12px。
- **远程启用**。GitHub Actions 工作流已通过本地 YAML 解析。GitHub 托管运行和保护规则在首次推送后按 [协作指南](../CONTRIBUTING.md) 验收。

## 2026-11-25 交接清单 5 项界面精修、COMEX 黄金双源、因果筹码分布与中级波浪升级

- **5 项交接清单落地与顶栏/K 线交互精修。**
  - **K 线默认视图与跨股缩放保持（[Chart.tsx](../frontend/src/Chart.tsx)）**：将默认范围由 `252` 根改为「近6月」（`DEFAULT_RANGE_BARS = 126`），默认关闭 `MACD` 副图（`showMacd = false`，并在 [GuidePopover.tsx](../frontend/src/GuidePopover.tsx) 标明 `动能强弱 · 默认关闭`）；移除与「近3月（63根）」重复的「最新（60根）」按钮（精简为 `近3月 / 近6月 / 近1年 / 全部`）；建立跨标的共享的视图窗口与二分日期映射（`sharedViewWindow` + `resolveViewWindow`），切换不同标的时严格保持当前缩放跨度与历史时间位置一致。
  - **顶栏去重与外置三态主题（[App.tsx](../frontend/src/App.tsx)、[style.css](../frontend/src/style.css)）**：精简 `TopbarMoreMenu` 移除重复的连接状态、外观主题与市场大势入口（仅留京/纽双时钟、涨跌配色、通知投递记录）；新增 `ThemeModeSwitch`（`role="radiogroup"` 支持方向键导航，`height: 32px`）外置顶栏右侧，支持 `light / dark / system` 三态并实时监听 `prefers-color-scheme`，同步更新 `document.documentElement`、`meta[name="theme-color"]` 与 ECharts 配色。
  - **COMEX 黄金公开双源接入（[research.py](../signaldesk/research.py)、[demo.py](../signaldesk/demo.py)、[service.py](../signaldesk/service.py)、[security.py](../signaldesk/security.py)、[GuidePopover.tsx](../frontend/src/GuidePopover.tsx)）**：实现 `parse_yahoo_comex_gold()` / `parse_eastmoney_comex_gold()` / `fetch_comex_gold()`（Yahoo `query1`/`query2` `GC=F` → 东方财富 `101.GC00Y` 热备，避免将 2 个月前 `chartPreviousClose` 误作昨收）与 `gold_context()`（联动 10Y TIPS 实际利率解读）；`Monitor.refresh_macro()` 每 5 分钟刷新并缓存 `comex_gold:live`；`snapshot()` 顶层输出 `gold` 并纳入 `safe_snapshot()` 白名单透传；顶栏胶囊并列展示 `美债10Y · COMEX金`（`<=1360px` 隐藏涨跌幅后缀），二级弹层新增通栏「COMEX 黄金主力与 10Y TIPS 实际利率联动」卡片。
- **因果筹码分布（Volume Profile）、核心突破/防守位与中级波浪升级。**
  - **因果筹码引擎与点位呈现（[forecast.py](../signaldesk/forecast.py)、[Chart.tsx](../frontend/src/Chart.tsx)、[StockInspector.tsx](../frontend/src/StockInspector.tsx)）**：新增 `compute_volume_profile()`（126 日三角典型价核 + 90 日半衰期，提取 `POC`、`VAL–VAH`、上下筹码峰 `HVN`、低量真空 `LVN` 与获利/套牢占比），将其与波浪前高/前低和 60 日移动保护共振提炼 `breakout_level`（主要突破位）与 `defense_level`（主要防守位）；K 线主图升级为动态可见窗口紧密 Y 轴（`computeTightPriceBounds` + `datazoom` 实时贴合，显著消除大片上下留白）、买卖区半透明色带（`markArea`）、防重叠碰撞调度的 `▲ 突破 / ▼ 防守` 主线与右侧可一键开关的半透明水平筹码直方图（`custom` series）。
  - **中级波浪回溯时长升级（[wave_trend.py](../signaldesk/wave_trend.py)、[WaveTrendSection.tsx](../frontend/src/WaveTrendSection.tsx)）**：依据 Frost & Prechter、Lunde & Timmermann (2004) 与 Pagan & Sossounov (2003) 文献，将趋势通道窗口由 `90` 日升至 `126` 日、因果拐点滤网由 `max(2.2×ATR14, 4.5%)` 升至 `max(2.8×ATR14, 6.5%)`、可见拐点上限扩至 `16` 个并输出波浪跨度 `span_days` 与 `degree_label`；顺手修复 [test_desktop_and_gaps.py](../tests/test_desktop_and_gaps.py) 在开盘首小时因依赖墙上时钟偶发的 flaky 边界。
- **自动化验证与双分辨率浏览器复核。**
  - 新增 COMEX 黄金双源解析/降级/联动、筹码分布双峰识别/零量降级及中级波浪 126 日通道单元测试；`ruff check signaldesk tests` 零告警，全量 `pytest -q` **111 项全部通过**，全站 CSS `299` 处 `font-size` 最小值保持 `12.0px`（`bad = 0`），`tsc -b && vite build` 零错误构建通过；
  - 在 `1440×810` 与 `1280×720` 双视口下完成隔离演示实例端到端浏览器复核与两轮细节打磨：顶栏 `52px` 单行零溢出、三态主题与「更多」精简菜单正常、`美债10Y · COMEX金` 弹层完整、`1280×720` 自动隐藏黄金涨跌后缀、主图 Y 轴紧密贴合 K 线、突破/防守/POC/持仓成本/计划失效标签自动错位零重叠、波浪低点胶囊不被底边裁切，全程控制台 **0 errors**。

## 2026-11-24 项目区前端设计技能（`.agents/skills/`）安装与安全审查

- 当日在开发机安装了 `frontend-design`、`web-design-guidelines`、`vercel-composition-patterns` 和 `emil-design-eng`。技能文件仅保存在开发者本机。
- **安全审查与仓库验证**：逐一审查各 `SKILL.md` 及关联文件（无敏感路径读取、无外传命令、无提示词注入）；运行 `ruff check signaldesk tests` 零警告、`pytest tests/test_integrations.py -k test_no_private_runtime_files_tracked -q` 通过、全量 `pytest -q` **108 项全部通过**。

## 2026-11-24 多 Agent 长期复核泛化、Google Antigravity CLI 官方 ACP 接入与 Codex 官方接口核查

- **官方协议合规核查（严格拒绝一切非官方调用方式）。**
  - **OpenAI Codex CLI 核查结论**：确认现有 [codex_bridge.py](../signaldesk/codex_bridge.py) 使用的是 OpenAI 官方公开支持的非交互命令 `codex exec`（配合 `--ignore-user-config --ephemeral --skip-git-repo-check --output-schema -o` 及最小目录只读权限 `-c permissions=...`），不含任何屏幕抓取、伪终端注入或私有 API；鉴于 OpenAI 官方原生不含 `codex acp`（社区 `codex-acp` 为第三方适配器），Codex 严格保持官方原生 `codex exec` 通道。
  - **Google Antigravity CLI 官方 ACP 接入**：依据官方文档 [Agent 客户端协议 (ACP)](https://antigravity.google/docs/cli/acp/) 新建 [agent_bridge.py](../signaldesk/agent_bridge.py)，实现标准 `AcpStdioClient`、`AntigravityAcpBridge` 与多引擎协调器 `AgentHub`：
    - 通过官方 `agy acp` 子命令执行标准 JSON-RPC 2.0 over stdio 生命周期（`initialize` → `session/new` → `session/prompt`）并聚合 `session/update`（`agent_message_chunk`）；
    - 协议层硬隔离：`initialize` 显式声明 `clientCapabilities = {fs: {readTextFile: false, writeTextFile: false}, terminal: false}`，`session/new` 设 `mcpServers = []`，遇到任何 `session/request_permission` 工具授权请求一律自动回复 `reject_once` / `cancelled`，遇到反向能力调用一律返回 `-32601` 拒绝；
    - [security.py](../signaldesk/security.py) 子进程环境白名单扩展 `GEMINI_API_KEY` / `GOOGLE_API_KEY` / Vertex AI 官方认证变量，继续严格屏蔽 `LONGPORT_*`、`QQ_*` 与 `SIGNALDESK_VAULT_KEY`；
    - [models.py](../signaldesk/models.py) 与 [app.py](../signaldesk/app.py) 限定 `AgentProviderId = Literal["codex", "antigravity"]`，任何非官方 Agent 参数一律返回 HTTP `422` 拒绝。
- **前端多 Agent 泛化与配置面板升级。**
  - 更新 [types.ts](../frontend/src/types.ts)、[App.tsx](../frontend/src/App.tsx)、[StockInspector.tsx](../frontend/src/StockInspector.tsx)、[Settings.tsx](../frontend/src/Settings.tsx) 与 [style.css](../frontend/src/style.css)：将入口与面板升级为「`AI 复核` / `智能体长期复核`」，支持 `Antigravity CLI (官方 ACP · agy acp)` 与 `Codex CLI (官方 · codex exec)` 双引擎切换、跨引擎已有复核结论对照、脱敏发送预览动态标注及「设置 → Agent 复核」默认首选引擎与独立超时配置；全量 `288` 条 CSS `font-size` 最小值为 `12.0px`（`bad = 0`）。
- **自动化测试与双分辨率实盘验收（`http://127.0.0.1:8765/`）。**
  - 新增 [test_agent_bridge.py](../tests/test_agent_bridge.py)（真实子进程 stdio ACP 握手、流式分片、思考分片隔离、`session/request_permission` 自动拒绝、超时强杀、未登录路径脱敏与非官方 Agent `422` 拦截）；全量 `ruff check signaldesk tests` 零警告，`pytest -q` **108 项全部通过**，前端 `tsc -b && vite build` 零错误通过（产物 `index-Dn5f2ae8.js`、`index-DzCbu28j.css`）。
  - 完成 `1440×810` 与 `1280×720` 双分辨率浏览器验收：`AI 复核` 双引擎卡片切换、协议说明、`agy acp --login` 引导、「Agent 脱敏发送预览」（确认含学术因子与风险预算、零股数/成本泄露）、「设置 → Agent 复核」与「提醒动态 → 接入与通道状态」全部渲染正常，全程控制台 **0 errors**，`.error-fallback = 0`。

## 2026-11-24 Phase 0–4 学术因子升级、`fusion-2.0.0` 规则降噪浓缩与 16:9 界面全链路验收

- **Phase 0 本机因果回放实证基准（`75` 只非杠杆美股 / `9,307` 观测 / `138` 截面）。**
  - 新建严格因果评测脚本 [factor_eval.py](../signaldesk/factor_eval.py)（只读读取 `live-fwd-v3` 与 `macro-live-fwd-v3` `SPY` 基准，严禁读取账户与持仓表），实证结果归档于 [research.md](./research.md)：
    - 原短窗口指标高度共线：`zscore20 <-> rank20` Spearman 达 `0.947`，`rsi14 <-> zscore20` 达 `0.866`，`macd_hist_atr <-> zscore20` 达 `0.724`；
    - 原 30% 权重单日量价分 `volume_v1_1d` 未来 5/20/60d RankIC 全负（`-0.0087 / -0.0103 / -0.0029`），升级为 10 日平滑资金顺向度 `volume_v2_flow10` 后 20/60d RankIC 转正至 `+0.0309 (ICIR +0.173) / +0.0294`；
    - 新学术因子 `residual_mom_z`（扣 `SPY` Beta 不扣自身 Alpha，剔除近 21 日）5/20/60d RankIC 全正（`+0.0272 / +0.0458 / +0.0309`），`neg_info_discreteness` 5/20d 为正（`+0.0209 / +0.0131`），`overnight_20d_pct` 20d 达 `+0.0423`；
    - 近 60 日峰值 `2.5×ATR14` 移动保护（`4,656` 样本）将 20d 平均最大回撤由 `-10.59%` 压至 `-8.63%`、60d 平均最大回撤由 `-19.03%` 压至 `-10.21%`（仅作盈利保护参考，不替代固定长期失效价）。
- **Phase 1–3 后端引擎升级与风险预算闭环。**
  - 新建 [factors.py](../signaldesk/factors.py) 实现 `compute_academic_factors()` 与 `compute_yang_zhang_hv()`；升级 [indicators.py](../signaldesk/indicators.py) 至 `RULE_VERSION = "fusion-2.0.0"`（默认权重平滑迁移为 `趋势 45% / 动量 40% / 量价 15%`，移除 `zscore20 / rank20 / corr20`）；[providers.py](../signaldesk/providers.py) 零额外请求追加 `TurnoverRate` 与 `TotalMarketValue`；[instruments.py](../signaldesk/instruments.py) 优先采用 Yang-Zhang 波动率；[extended_hours.py](../signaldesk/extended_hours.py) 新增 `tug_of_war` 日夜拉锯拆解与高开低走防追高预警；[forecast.py](../signaldesk/forecast.py) 去重 20 日均线/布林中轨锚点、消除 `RSI/MA20 偏离` 二次扣分、新增 `MAX5` 彩票过热护栏及顶层 `risk_budget`（含 `suggested_exposure_ratio` 与 `trailing_stop`）；[security.py](../signaldesk/security.py) 白名单扩展脱敏学术字段且零持仓隐私泄露；[service.py](../signaldesk/service.py) 消除 `verdict.headline` 多分数冲突并支持 `live-eval` 全链路试算联动。
- **Phase 4 前端浓缩升级、自动化测试与双分辨率实盘验收（`http://127.0.0.1:8765/`）。**
  - 更新 [types.ts](../frontend/src/types.ts)、[App.tsx](../frontend/src/App.tsx)、[StockInspector.tsx](../frontend/src/StockInspector.tsx)、[WaveTrendSection.tsx](../frontend/src/WaveTrendSection.tsx)、[Settings.tsx](../frontend/src/Settings.tsx)、[GuidePopover.tsx](../frontend/src/GuidePopover.tsx)、[inspectorModules.ts](../frontend/src/inspectorModules.ts) 与 [style.css](../frontend/src/style.css)（全量 `281` 条 `font-size` 最小值 `12.0px`，`bad = 0`）。
  - 新增 [test_academic_factors.py](../tests/test_academic_factors.py)（5 项因果/慢牛vs脉冲/日夜拉锯/Yang-Zhang+宏观风险预算/脱敏隔离测试）；后端 `ruff check signaldesk tests` 全通过，`pytest -q` **104 项全部通过**，前端 `tsc -b && vite build` 零错误通过（产物 `index-DWwJOYUJ.js`、`index-D3dNbbfp.css`）。
  - **`1440×810` 与 `1280×720` 双分辨率浏览器终验**：
    - `NVDA` 评级卡渲染 `敞口 0.20x` 胶囊，底部操作行弹性折行无竖压、零右侧裁切；波浪计数默认折叠在二级 `<details>` 内；盘外动态呈现 `近20日 隔夜 +15.0% · 盘中 -33.5% 高开低走特征`；长期计划价位呈现 `60日峰值 $243.37 · 移动保护 $210.31` 且一键「采纳保护」准确预填弹窗；「结构评分与学术因子」2 列×3 行网格完整展示 6 项核心学术因子无省略截断，展开抽屉显示 `近60日偏度 / 相对SPY Beta / Amihud冲击`；估值注脚展示 `总市值 $3.98T · 换手率 3.35%`；切换「最新试算 ↔ 收盘确认」全模块实时联动，全程控制台 **0 errors**，`.error-fallback = 0`。

## 2026-11-24 网页品牌图标补齐与右侧研判栏模块化自定义排序重构

- **网页图标（Favicon）补齐与静态路由修复。**
  - 新增与 SignalDesk 品牌视觉一致的多格式图标：[favicon.svg](../frontend/public/favicon.svg)（矢量深蓝渐变圆角 + 上升信号脉搏线 + 翠绿信号点）、[favicon.ico](../frontend/public/favicon.ico)（16/32/48px 多尺寸超采样抗锯齿）与 [apple-touch-icon.png](../frontend/public/apple-touch-icon.png)（180×180px）。
  - 在 [index.html](../frontend/index.html) 补全 `icon (svg/ico)`、`apple-touch-icon` 与 `theme-color` 声明；在 [app.py](../signaldesk/app.py) 的 SPA 兜底路由前增加图标静态白名单，避免浏览器请求 `/favicon.*` 被兜底返回 `text/html`。
- **右侧研判栏全面模块化与自定义显隐/排序。**
  - 新建 [inspectorModules.ts](../frontend/src/inspectorModules.ts) 建立 7 大研判模块注册表（`forecast`、`wave_trend`、`extended_hours`、`plan_range`、`daily_score`、`valuation_profile`、`risk_check`）、本地持久化 Hook（`localStorage` 键 `signaldesk:inspector-layout:v1`，带非法数据自动清洗与新模块补齐）及显隐/上下移/拖拽重排/恢复默认纯函数。
  - 重构 [StockInspector.tsx](../frontend/src/StockInspector.tsx)：将原内联大区块全部抽离为独立模块组件（`DailyScoreCard`、`ValuationOrFundCard`、`RiskCheckCard` 等），默认按 **`买卖点位评级 → 波浪与趋势分析 → 盘外动态 → 长期计划价位 → 日线结构评分 → 估值与资产特征 → 独立风险检查`** 置顶排布；顶部改为 `32px` 单行控制栏（左侧紧凑双口径切换 `收盘确认 | 最新试算`，右侧 `模块` 自定义入口），点击展开 `InspectorModuleManager` 支持**拖拽排序、上/下移箭头微调、拨动开关显隐、隐藏数角标提示与一键恢复默认**。
  - 更新 [style.css](../frontend/src/style.css) 新增控制栏、开关、拖拽落点高亮及空态引导样式，全量 `275` 条 CSS `font-size` 最小值保持 `12.0px`（`bad = 0`）。
- **自动化测试与实盘浏览器端到端验收（`http://127.0.0.1:8765/`）。**
  - 在 [test_api.py](../tests/test_api.py) 新增 `test_favicon_routes_return_icon_media_types`；后端全量 `pytest -q` **99 项全部通过**，`ruff check signaldesk tests` 全通过，前端 `tsc -b && vite build` 零错误通过（产物 `index-CSO5TDmU.js`、`index-oo_w2t_2.css`）。
  - 重启本地实盘服务并完成双分辨率浏览器端到端验收：
    - **图标响应**：`/favicon.svg`（`image/svg+xml`, `1511B`）、`/favicon.ico`（`image/x-icon`, `6616B`）、`/apple-touch-icon.png`（`image/png`, `19405B`）均返回 HTTP `200`；
    - **`1440×810` 默认首屏**：`.inspector-ctrl-bar` 仅 `32px` 高，首屏无需滚动即完整呈现「买卖评级与点位预测」（`forecast`, `y=162`）与「波浪与趋势结构」（`wave_trend`, `y=493.8`，直览趋势结论与 3 条波浪拐点明细）；
    - **自定义显隐、调序与刷新持久化**：隐藏 `extended_hours` 与 `plan_range` 并上移 `wave_trend` 后，顶部实时亮出 `模块 5/7`、列表顺序即刻变为 `wave_trend → forecast → daily_score → valuation_profile → risk_check`；刷新页面后配置 100% 持久保持；点击「恢复默认」精确还原 7 模块默认排序；
    - **`1280×720` 与双口径回归**：整页无水平溢出，`.inspector-ctrl-bar` 单行无折行，切换「最新试算 ↔ 收盘确认」实时联动无异常，全程控制台 **0 errors**，`.error-fallback = 0`。

## 2026-11-24 16:9 界面视野减负、顶栏精简与二级菜单收纳重构

- **16:9 拥挤痛点诊断（覆盖 `1440×810` 与 `1280×720`）。**
  - 原顶栏高度 `64px` 挤满 11 个平铺元素（含 ~380px 四段美债长条、独立时钟/连线/配色/主题/通知胶囊），中栏 Hero 与多层结论卡纵向占用过高导致 K 线主图区在 `1440×810` 下仅约 `430px`；右栏首屏平铺大量护栏警示全文、点位依据、评分细则、维度长注脚与底部免责声明，干扰核心决策信息阅读。
- **核心改动（纯前端视觉与信息层级重构，零后端侵入）。**
  - **顶栏极简化与「更多」二级菜单**：[App.tsx](../frontend/src/App.tsx) 新增 `TopbarMoreMenu` 二级下拉面板，集中收纳实时连线状态、京/纽双时钟、涨跌配色切换、明暗主题切换、通知投递记录与市场大势全景入口；将左区模式/时段/连线合并为单个 `.status-pill-merged`（如 `实盘 · 夜盘`），顶栏由 11 项精简至 6 项，高度由 `64px` 压至 `52px`。
  - **美债看板紧凑化**：[GuidePopover.tsx](../frontend/src/GuidePopover.tsx) 将顶栏美债长条精简为单个胶囊 `美债10Y 4.92%`（异常/过期时显示微圆点提示），点击展开原完整 6 项美债二级解读弹层与宏观大势直达入口。
  - **中栏 Hero 与紧凑结论卡**：[App.tsx](../frontend/src/App.tsx) 精简按钮为 `计划` / `Codex` 并避免持仓/ETF 徽章挤压截断；将 `.verdict-banner` 压缩为双行精简卡（第 1 行徽章 + 单行结论 + `详情 ▾`；第 2 行买点/卖点/止损/赔率快捷条），下一步行动建议与三支柱拆解收纳进默认折叠的 `.verdict-drawer`（切股自动收起）。
  - **右侧详细说明、风控警示与免责声明全部入二级区**：[StockInspector.tsx](../frontend/src/StockInspector.tsx) 重构 `ForecastCard`，一级仅展示评级、3 格点位、位置/置信度、琥珀色 `风控警示 N` 胶囊按钮与 `采纳计划价`，将全部护栏警示全文、买卖/止损依据、四维评分拆解与免责声明统一收进 `<details className="insp-sub-details">`；压缩「最新行情试算」提示横幅为单行；将「日线结构评分」的 3 条维度长注脚与 6 项原始技术指标合并折叠；[WaveTrendSection.tsx](../frontend/src/WaveTrendSection.tsx) 将底部两行免责声明移入二级弹窗 `modal-footer`，标题旁按钮精简为 `说明`。
  - **16:9 三栏比例与 `1280×720` 紧凑断点**：[style.css](../frontend/src/style.css) 优化三栏宽度为 `268px / 1fr / 340px`（`<=1360px` 降至 `248px / 1fr / 312px`，`>=1680px` 扩至 `304px / 1fr / 380px`），并在文件尾部新增 `@media (max-width: 1360px)` 紧凑规则（收紧 `.chart-toolbar` / `.toolbar-group button` / `.toolbar-help-btn` / `.toolbar-fs-btn` / `.rail-subbar` 间距与单行锁定）及 `.wt-head-left h3` 单行防折行。
- **构建审计与双分辨率实盘浏览器验收（`http://127.0.0.1:8765/`）。**
  - CSS 最小字号全量审计：`263` 处 `font-size` 声明最小值为 `12.0px`（`bad = 0`）；`tsc -b && vite build` 生产构建零错误通过（产物 `index-DJ949_F_.js`、`index-DNgDQQVT.css`）。
  - **`1440×810` 实盘验收**：`.desk-topbar` 稳定 `52px`；`.chart-panel-card` 高度由改造前 `~430px` 提升至 **`549.8px`**（`.price-chart` 画布达 **`790 × 473.4px`**），图顶 HUD `MA20 / MA50 / MA200` 完整无截断；右侧首屏直览「双口径切换」「盘外动态」「买卖评级与点位预测」「波浪与趋势结构」；「波浪与趋势结构」标题（`25.6px` 高）与「说明」按钮单行工整；顶栏「更多」下拉、美债六项弹层、中栏「详情」抽屉、右侧点位/评分/风控折叠区交互全部流畅正常。
  - **`1280×720` 紧凑 16:9 实盘验收**：整页宽度严格 `1280px` 无水平溢出；`.chart-panel-card` 高度 `463.8px`（`.price-chart` `686 × 391.4px`）；`.chart-toolbar` 最右「全屏」按钮完全可见且距右缘留白 `+8px`；左栏 `.rail-subbar` 的「共 93 只」单行高度 `19.2px` 不折行；右栏「波浪与趋势结构」标题单行 `25.6px`；全程控制台 **0 errors**，`.error-fallback = 0`。

## 2026-11-24 SOXL 等 10 股波浪断档修复、全量前复权升级与「最新行情试算」双口径引擎

- **根因排查（全库 94 只实盘日线诊断）。**
  - **波浪待确认（10 股 `swings = 0`）**：[forecast.py](../signaldesk/forecast.py) 中 `_contiguous_regular_tail()` 仅用 `breaks == breaks.iloc[-1]` 切片而未叠加 `valid` 掩码，导致历史中存在 1 根无效 `NaN` 断档行（例如 `2023-06-05`）时把该 `NaN` 行本身误包含在了连续尾部第 0 行；`_causal_swings()` 初始化 `hi_val = highs[0] = NaN`，造成后续全部 870 根比较恒为 `False`，使 `SOXL`、`BRK.B`、`APH`、`COPX`、`GLW`、`SOXS`、`SPOT`、`TTE`、`USO`、`WOLF` 共 10 只标的拐点归零、波浪长期显示「待确认」。
  - **拆股与合股断崖（22 股受不复权扭曲）**：此前拉取 `AdjustType.NoAdjust`（不复权）导致 `SOXX`（`2026-11-05` 3:1 `-70.7%` 与 `2024-03-07` 3:1 `-65.5%`）、`NVDA`（10:1）、`SNDK`（`2026-11-20` 10:1）、`AVGO`、`NFLX`、`MSTR`、`APH`、`TQQQ`、`QLD`、`SQQQ`、`SOXS`、`YANG` 等 22 只标的均线、ATR、回撤与波浪受虚假除权悬崖严重扭曲。
- **核心改动。**
  - **波浪断档根治**：[forecast.py](../signaldesk/forecast.py) 修复 `_contiguous_regular_tail()` 为 `reg[valid & (breaks == breaks.iloc[-1])]` 并严格校验 OHLC 有限正数；[wave_trend.py](../signaldesk/wave_trend.py) 在 `_causal_swings()` 增加前置有限数防御过滤。
  - **全量前复权与除权自动自愈**：[providers.py](../signaldesk/providers.py) 将历史 K 线升级为 `lp.AdjustType.ForwardAdjust`（前复权，最新价与真实市场价一致且平滑消除拆股/合股跳空）；[storage.py](../signaldesk/storage.py) 升级缓存分桶至 `live-fwd-v3` / `macro-live-fwd-v3` 并新增原子重写方法 `replace_bars()`；[service.py](../signaldesk/service.py) 新增 `_detect_split_adjustment()`，增量拉取若检测到重叠交易日收盘价变动 `> 0.5%` 自动触发全量前复权重写并重建指标。
  - **「最新行情试算」双口径引擎**：[service.py](../signaldesk/service.py) 新增 `live_evaluation_for()` 与 [app.py](../signaldesk/app.py) 新增只读端点 `GET /api/stock/{symbol}/live-eval`（仅对当前选中个股按需计算，优先使用盘中实时 OHLCV、非盘中回退盘前/盘后/夜盘有效价格并标注流动性），100% 复用同一套 `enrich → summarize → compute_wave_trend → compute_fund_metrics → compute_forecast` 引擎产出临时试算结果，绝不写入数据库或触发正式告警；[types.ts](../frontend/src/types.ts)、[App.tsx](../frontend/src/App.tsx)、[StockInspector.tsx](../frontend/src/StockInspector.tsx)、[Chart.tsx](../frontend/src/Chart.tsx)、[style.css](../frontend/src/style.css) 新增右侧顶部「收盘确认 / 最新行情试算」双口径分段切换、实时对比横幅、4 秒节流重算及整页（结论卡 / K 线参考线与当日均线 / 波浪 / 买卖评级）一键联动预览，并将全屏标题更新为「常规时段 · 前复权」。
- **自动化测试、构建与 1440×810 实盘复验。**
  - 新增 `tests/test_splits_and_live_eval.py`（4 项测试，覆盖 `NaN` 断档后波浪恢复、3 拆 1 因子漂移检测与 `replace_bars`、盘中实时试算零污染、盘前低流动性回退试算）；全量 `pytest -q` **98 项全部通过**，`ruff check signaldesk tests` 通过，CSS 全部 `250` 条 `font-size` 最小值为 `12.0px`，前端 `tsc -b && vite build` 生产构建通过（产物 `index-DqIVxcQ_.js`）。
  - 重启本地实盘服务并完成 `1440×810` 浏览器全量复验（`http://127.0.0.1:8765/`）：
    - `93` 只自选「待更新」为 `0`，控制台 **0 errors**，`.error-fallback = 0`；
    - **`SOXL`**：波浪恢复为 `下降趋势 · 下降五浪推动 · 下跌第5浪`（置信度高，清晰标出 `起 $169.83 → 1浪 $80.22 → 2浪 $108.60 → 3浪 $40.59 → 4浪 $69.73 → 5浪* $29.82`，反转位 `$69.73`）；
    - **`SOXX`**：`2026-11-05` 与 `2024-03-07` 两次 3 拆 1 断崖彻底消除，近 1 年（`60–240`）与全部（`0–250`）走势连续平滑，准确识别 `下降趋势 · 下跌第3浪`（`起 $174.63 → 1浪 $130.75 → 2浪 $158.58 → 3浪* $122.20`）；
    - **`NVDA`**：4 年「全部」视图 10 拆 1 断崖彻底消除（Y 轴 `0–300`）；一键切换「最新行情试算」后，蓝底横幅呈现 `盘中实时试算 · $165.42 (+31.78%) · 日线分 +35.5 · 谨慎减持 → 中性观望`，中栏亮出 `实时试算 · 未收盘` 胶囊，日线评分由 `6.5` 联动试算至 `42.1`、评级升至 `中性观望 51.3分`、波浪实时演进为 `潜在下跌第2浪反抽（2浪* $171.50）`；点击「重算」`GET /api/stock/NVDA.US/live-eval` 返回 HTTP `200`；切回「收盘确认」所有基准数值精确还原零污染。

## 2026-11-24 最新盘中 K 线选中交互稳定性与图面边缘渲染修复

- **问题复现与根因定位。**
  - 在实盘盘中（`http://127.0.0.1:8765/`，`1440×810`）对 `NVDA`（「近1年」「最新」「全部」）、`ADT`、`SQQQ`、`ANT` 的最右侧当日实时 K 线（`2026-11-23`）执行逐像素悬停、点击及多轮 WebSocket 实时推送复测，定位出 6 项直接导致「选上去出问题、最右侧渲染异常」的根因：
    1. WebSocket 每秒推来新报价时 `Chart.tsx` 对整图执行 `setOption(..., { notMerge: true })`，强行销毁重建坐标系、Tooltip 与十字准星，导致悬停最新 K 线 1 秒内浮窗即消失；
    2. ECharts 默认 `tooltip.triggerOn: "mousemove|click"` 且有过渡动画延迟，点击最新 K 线柱体上下空白区时直接触发 `hideTip` 关闭弹窗；
    3. `candlestick` 数据中对 `intraday_forming` 混入 `{ value, itemStyle: { opacity: 0.78, borderType: "dashed" } }` 与纯数组，且默认启用 `large: true`（阈值 `600`），导致实体与上下影线被切碎发虚，且在「全部」1001 根视图下与普通系列索引错位；
    4. 所有子图 `xAxis.axisPointer` 默认同时渲染日期浮标，悬停最右侧 K 线时 3 个子图在右下角垂直叠加 3 个蓝色 `2026-11-23` 标签盖死 Y 轴数字；
    5. 多子图垂直间距过窄（~7px）且主图价格轴未限制非负下限，造成主图底刻度与成交量 `900.0M` 撞车重叠，以及「全部」视图下出现 `-300.00` 负股价刻度；
    6. 右侧靠边波浪拐点胶囊向右溢出遮挡最新 K 线与 Y 轴，且窄屏下 `.ohlc-hud` 折行易引发画布高度抖动。
- **修复内容。**
  - [Chart.tsx](../frontend/src/Chart.tsx)：① 拆分「结构性重建（`notMerge: true`）」与「盘中实时价格/成交量增量刷新（`notMerge: false` 仅更新 `price`/`volume` 两个 series 的 `data`）」；② 统一全部 K 线为纯数组 `[open, close, low, high]` 并关闭 `large`、`selectedMode`、限制 `barMaxWidth: 28`，成交量实时柱去除虚线毛边；③ `tooltip` 设为 `triggerOn: "mousemove"`、`transitionDuration: 0`，`formatter` 通过 ref 读取最新行情并加全量边界校验与 `try/catch` 兜底；④ 仅最底部子图显示 `xAxis.axisPointer.label`，重排 2/3/4 窗格垂直槽位间距（每层留白 25px+），主图价格 Y 轴钳制下限 `>= 0`、`grid.right = 80`、`yAxis.axisLabel.margin = 12`；⑤ 右边缘波浪拐点标签改为 `align: "right"` 向左展开，`dataZoom` 统一传安全整数索引；⑥ 精简 HUD 盘中提示为 `未收盘 · 指标按已收盘计` 并复用单例 `Intl.DateTimeFormat`。
  - [style.css](../frontend/src/style.css)：固定 `.ohlc-hud` 最小高度 `28px`、`.hud-forming-note` 右对齐与常规均线区位置一致，移除窄屏媒体查询中对 `.ohlc-hud` 的 `flex-wrap: wrap` 以消除高度跳动。
- **自动化测试、构建与 1440×810 盘中实盘复验。**
  - 全量 `pytest -q` **94 项通过**，`ruff check signaldesk tests` 全通过，CSS 全部 `243` 条 `font-size` 最小值为 `12.0px`，前端 `tsc -b && vite build` 构建通过（产物 `index-BSlXdylC.js`）。
  - 实盘 `1440×810` 浏览器终验：
    - `NVDA`「最新」（60 根）悬停最右侧 `2026-11-23` K 线（`x=961, y=571`）：不点击停留 4 秒（每秒采样）与**直接点击该 K 线后再停留 3 秒**，Tooltip 全程保持可见不消失（`tipLen = 133`）且内部现价（`166.02 → 165.99 → 166.02 → 166.05 → 166.04 → 166.02 → 166.01 → 165.38`）与 `.ohlc-hud` 同帧实时同步；
    - 图面核验：最右侧 `2026-11-23` 为实心锐利 K 线，仅底部 X 轴有 1 个蓝色 `2026-11-23` 浮标，`低低* $124.50` 胶囊向左收拢不遮挡最新 K 线和 Y 轴，3 窗格与 4 窗格（同时开启 `MACD + RSI`）全部标题与 Y 轴刻度零叠字；
    - `NVDA`「全部」（1001 根）主图价格轴下限修正为 `0.00`（消除 `-300.00` 负数），`x=962..966` 连续扫描 HUD 与 Tooltip 同步无错位（注：1001 根全历史下每根 K 线宽度不足 0.7px，最右侧第 1001 根位于整数像素边界 `966~967` 交界处，放大至「近1年 / 近6月 / 近3月 / 最新」即可宽裕精准点选）；
    - `ANT`（3 根短历史）与 `SQQQ` 回归验证均渲染正常、WS 推送期间 Tooltip 稳定；全程控制台 **0 errors**，`.error-fallback = 0`，`.chart-error-overlay = 0`。

## 2026-11-24 当日盘中实时 K 线展示与精简盘外动态结论卡

- **盘中实时 K 线接入（零污染正式收盘指标）。**
  - [providers.py](../signaldesk/providers.py) 在常规 `quotes()` 与 `_on_quote()` 同步提取当日 `open/high/low/volume/turnover`；[service.py](../signaldesk/service.py) 在同交易日内保持 `high = max` / `low = min` / `volume = max` 合并、跨交易日自动清零旧 OHLCV，并在 `detail_for()` 为美股盘中实盘追加标记 `intraday_forming = True` 的当日实时 K 线（不生成未收盘均线/MACD/RSI，不修改 `summary`/`wave_trend`/`forecast`）。
  - [Chart.tsx](../frontend/src/Chart.tsx) 接收 WebSocket 实时 `liveQuote` 原地刷新当日实时 K 线，HUD 显示 `2026-11-23 盘中` 胶囊与「开/高/低/现/量 · 盘中实时K线（指标以已收盘日线计）」，蜡烛与成交量柱采用半透明虚线区分，Tooltip 显式注明未收盘且不计入正式指标。
- **精简「盘外动态」结论卡。**
  - 重构 [StockInspector.tsx](../frontend/src/StockInspector.tsx) 的 `ExtendedHoursCard` 为紧凑结论卡（仅展示标题、状态胶囊与一句大白话结论，三段明细默认折叠于 `<details>` 内可按需展开）；常规盘中时段自动将「买卖评级与点位预测」置于右侧第 1 顺位、精简「盘外动态」收至其下方。
- **自动化测试、构建与 1440×810 盘中实盘复验。**
  - 新增 2 项盘中实时 K 线零污染与同日/跨日 OHLCV 合并单测，全量 `pytest -q` **94 项通过**，`ruff check signaldesk tests` 全通过，CSS 全部 `243` 条 `font-size` 最小值为 `12.0px`，前端 `tsc -b && vite build` 构建通过。
  - 美股盘中 `1440×810` 浏览器实盘核验（`http://127.0.0.1:8765/`）：顶栏确认自动选连 **`longbridge.cn`** 加速节点，左侧 `93` 只自选与整页 **0 处「待更新」**；`NVDA` 图面最右侧实时渲染 `2026-11-23` 盘中 K 线与放量成交量柱，HUD 实时跳动（`开 167.08 高 171.50 低 156.93 现 164.39 +30.95% 量 485.4M`）；右侧第 1 顺位为「买卖评级与点位预测」，第 2 顺位为折叠态精简「盘外动态」（`121px` 高，点击展开三段明细正常）；全程控制台 **0 errors**，7 个请求全部 HTTP `200`。

## 2026-11-24 非代理国内加速路由、秒出报价与盘中「待更新」根因修复

- **网络实测与根因定位。**
  - 实测本机连接长桥节点耗时：`longbridge.cn` 行情耗时 **`608 ms`**，较此前硬编码的 `longbridge.com`（**`2,560 ms`**）快 **4.2 倍**；美国财政部 `home.treasury.gov` 在弱网/直连下易 `ReadTimeout`；并确认造成界面长时间或反复显示「待更新」的三个直接原因：① `_connect()` 在拉取首次 `quotes()` 前串行逐只拉取 93 只标的 1,000 根历史日线阻塞 ~2 分钟；② 盘中实时 `PushQuote` 不含 `prev_close`，跨交易日时 `_quote()` 主动 `pop("prev_close")` 导致涨跌幅清空；③ 盘中 `_poll()` 每分钟串行轮询 93 只未收盘日线堵塞实时推送消费。
- **修复内容。**
  - [providers.py](../signaldesk/providers.py) 新增 `probe_fastest_broker_domain()`（端到端 TLS 握手测速，避免本机 TUN Fake-IP 代答 TCP ACK 误判）与同品牌 `.cn`/`.com` 白名单校验，[broker_oauth.py](../signaldesk/broker_oauth.py) 增加 `.cn` OAuth 网络故障容错回退，[research.py](../signaldesk/research.py) 为财政部接口增加单次网络重试。
  - [service.py](../signaldesk/service.py) 改造启动与轮询管线：实盘启动从 SQLite 已确认日线预填参考价与昨收（`_seed_quote_from_frame`）；`_connect()` 优先 1 秒内批量拉取全部 `quotes()` 再 `subscribe()` 并刷新估值，缺失日线与基准 ETF 交由后台 `Semaphore(5)` 异步补齐；盘中例行 `_poll(skip_synced_daily=True)` 自动跳过已对齐最近已完成交易日的标的；跨交易日无 `prev_close` 实时推送自动以本机已确认上一交易日收盘兜底并在 5 秒内快刷校对精确昨收；断连时自动排除故障节点切换同品牌备用网关。
- **自动化测试与实盘盘中核验。**
  - 新增 `tests/test_connectivity.py`（5 项测试），全量 `pytest -q` **92 项全部通过**，`ruff check signaldesk tests` 全通过，私密文件隔离测试通过。
  - 美股常规盘中实盘核验（`http://127.0.0.1:8765`）：左侧 `93` 只自选与整页 **0 处「待更新」**；`NVDA` 5 秒连续盘中推送（`$166.22 → $166.18 → $166.27 → $165.79`）涨跌幅稳定无闪回，右侧估值 `LongPort · 有效`；盘中自动抑制中栏 `.ext-hours-strip`，右侧 `.ext-card` 三段轨迹两行显示无省略号；控制台 **0 errors**，无 `4xx/5xx` 错误请求；并实测复验 TLS 握手探测在 TUN 环境下精准选中 `longbridge.cn`。
- **未验证项。** 彻底关闭代理软件 TUN 网卡后的纯运营商宽带 24 小时断线重连压测仍需在实际离线网络下观察；美国财政部 `home.treasury.gov` 无代理超时仍依赖 6 小时本机缓存降级。

## 2026-11-23 夜盘、盘前与盘后独立行情融合及流动性过滤跳空预警（方案 A）

- **LongPort 实盘接口实测。** 以只读方式启用 `enable_overnight=True` 并探测 `NVDA.US`/`AAPL.US`/`QQQ.US`/`SPY.US`/`TSLA.US`，核实账号可完整返回 `pre_market_quote`、`overnight_quote` 与 `post_market_quote`（含 `last_done`、`high`、`low`、`prev_close`、`volume`、`turnover`、`timestamp`，且三段 `prev_close` 均锚定最近常规收盘价）。
- **前后端实现与隔离设计。**
  - 新增 `signaldesk/extended_hours.py`（规则 `ext-1.0.0`），修改 `signaldesk/providers.py`（开启 `enable_overnight=True`、独立 `extended_quote` 推送通道、`quotes()` 提取三段盘外字段）、`signaldesk/service.py`（独立合并与乱序保护，绝不覆写常规 `last` 或触发常规盘止损事件）、`signaldesk/demo.py`（确定性合成盘外数据）、`signaldesk/security.py` 与 `signaldesk/codex_bridge.py`（白名单透传脱敏 `extended_hours` 并约束不可混同常规收盘）。
  - 严格流动性门控：盘外成交额 `< $100万` 标为「成交偏薄」并将高危预警强制降级为 `info`；放量盘外同步预检 `±3% / ±6%` 跳空及个人计划价、波浪失效/反转位与参考买卖点穿越；常规盘中自动抑制盘外实时预警。
  - 前端新增中栏单行 `.ext-hours-strip`（盘前/夜盘现价、跳空%、成交额/流动性、夜盘连续对比与异动徽章）、左侧列表「盘外异动」正交排序与按需单行盘外跳空提示、以及右侧「夜盘 / 盘前 / 盘后动态」卡片（展示三段轨迹、预警明细与隔离免责声明）。
- **自动化测试与构建。** 新增 `tests/test_extended_hours.py`（6 项测试，覆盖盘前优先于过期盘后/夜盘、薄流动性强制降级、放量触及止损/目标/波浪反转位预警、盘中抑制预警、乱序推送不覆盖常规主价及不污染日线评分与 5 级评级、API 与脱敏白名单隐私）；全量 `pytest -q` **87 项通过**（存在 1 条既有 Starlette httpx 兼容弃用提示）；`ruff check signaldesk tests` 全通过；`frontend/src/style.css` 全部 `238` 条 `font-size` 声明最小值为 `12.0px`；前端 `tsc -b && vite build` 生产构建通过。
- **16:9 浏览器实盘核验（`1440×810`，`http://127.0.0.1:8765` 盘前时段）。**
  - `NVDA` 中栏 `.ext-hours-strip` 严格单行（`699×33.2px`）实时呈现 `盘前 $136.50 +8.74% · 额 $5.90亿 · 放量充分 · 夜盘 $135.39 (+7.9%) · 盘前异动 1条`，下方 `.chart-panel-card` 保留 `428px` 高度；常规主价（`$125.53 / -14.01%`）、日线评分（`6.5分`）与 5 级评级（`谨慎减持 43.1分`）零污染。
  - 右侧 `.ext-card` 展示盘前/夜盘/盘后三段轨迹与跳空预警；发现 3 列小格内「百分比 + 成交额」同行出现轻微省略号截断，随即拆分为两行（涨跌幅行 + 成交额行）并将非当前段角标改为美东日期，重新构建确认彻底消除省略号。
  - 左侧切换「盘外异动」排序后按放量盘外跳空准确降序展示（`SOXS -18.5% / $2.42亿`、`SOXL +18.1% / $4.13亿`、`RAM +16.5% / $263万`、`MUU +14.0% / $1230万`、`SNXX +13.7% / $683万`），28 只「成交偏薄」标的自动排后并标「偏薄」，行内无溢出；全程控制台 **0 errors**，无 `4xx/5xx` 错误请求。
- **未验证项。** 常规盘中时段自动隐藏实时盘外预警条与盘后时段切换依赖实时交易时段推进（已由单元测试覆盖）；本轮未执行真实 Codex CLI 手动推理。

## 2026-11-23 宏观水位、流动性与「市场大势」面板（P0 数据底座 + P1 市场大势面板）

- **FRED 数据源实测与口径核验。**
  - 实测 FRED `fredgraph.csv?id=...` 公开直链免 API Key 可稳定拉取全部目标序列（`WALCL`、`WTREGEN`、`RRPONTSYD`、`WRESBAL`、`SOFR`、`IORB`、`NFCI`、`ANFCI`、`BAMLH0A0HYM2`、`BAA10Y`、`VIXCLS`、`DTWEXBGS`、`DFII10`、`T10Y3M`，均返回 HTTP `200`）。
  - 核实关键单位与窗口边界：`WALCL` / `WTREGEN` / `WRESBAL` 为**百万美元**（须 `÷ 1000`），`RRPONTSYD` 直接为**十亿美元**（严禁再除 `1000`）；`BAMLH0A0HYM2` 在 FRED 受 3 年授权限制（约 `794` 条），不足以算 10 年历史分位，故引擎在样本 `< 2,200` 时自动采用 40 年完整的 `BAA10Y` 计算 10 年因果分位并透明说明；核实纽约联储 `10Y-3M` 单变量 Probit 12 个月衰退概率公式 `Φ(-0.5333 - 0.6330 × spread)`。
- **前后端实现与隐私边界。**
  - 新增 `signaldesk/macro.py`（规则 `macro-1.0.0`）：严格按官方发布时刻截断（H.4.1 周四 16:30 ET、NFCI 次周周三 09:30 ET）、剔除缺失值 `.` 不前向填充、严格因果 10 年滚动分位；合成六分项指示灯、「流动性方向 × 指数趋势」四象限（顺风/背离/修复/逆风）、「红灯数 / 6」下行风险水位与联动警报；演示模式提供确定性离线合成宏观数据与 6 只基准 ETF 合成日线。
  - 升级 `signaldesk/research.py` 解析美国财政部 `BC_3MONTH`、计算 `10Y-3M` 利差与 NY Fed Probit 衰退概率，同时补充扣除通胀的 10Y TIPS 实际利率股债利差（`real_yield_gap_pp`）；保留 `treasury_observations()` 原二元组返回以完全向后兼容。
  - `signaldesk/service.py` 接入 `refresh_macro()` 独立 6 小时/15 分钟重试策略与独立只读缓存分区 `macro-live`（拉取 `SPY`/`QQQ`/`RSP`/`IWM`/`HYG`/`IEF` 基准日线，绝不写入或污染用户 `portfolio:live`）；第一阶段市场大势仅作底色展示，**不修改个股买卖评级**。
  - 新增 `GET /api/macro`，升级 `safe_snapshot()` 白名单透传脱敏 `macro_regime`（不含持仓/资金/账户标识），Codex 仍保持纯手动触发。
  - 前端新增 `frontend/src/MacroRegimePanel.tsx`（顶栏紧凑触发胶囊「大势·四象限 + 红灯 X/6」+ `createPortal` 全屏居中 960px 宽双标签全景弹窗「大势全景与六分项 / 口径与学术依据」），升级 `GuidePopover.tsx` 美债解读浮层与 `StockInspector.tsx` 个股实际利率利差展示。
- **自动化测试与构建。** 全量 `pytest -q` **81 项通过**（含新建 `tests/test_macro.py` 8 项测试，覆盖 CSV 缺失值不前向填充、H.4.1/NFCI 发布日对齐、净流动性单位换算与不跨周填充、严格因果分位、BAA10Y 回退与信用 `<10%` 过热黄灯、3M Probit 与实际利率利差、四象限与流动性螺旋/管道/倒挂解除警报、`/api/macro` 与脱敏白名单隐私及个股评级零干扰；存在 1 条既有 Starlette httpx 兼容弃用提示）；`ruff check signaldesk tests` 全通过；`frontend/src/style.css` 全部 `219` 条 `font-size` 声明最小值为 `12.0px`；前端 `tsc -b && vite build` 构建通过。
- **16:9 浏览器实盘核验（`1440×810` 亮色三栏，同步 93 只美股自选）。**
  - 顶栏 `.desk-topbar`（`1440×64`）中 `大势·逆风 红灯 3/6` 胶囊与 `美债2Y 4.63% / 10Y 4.92% / 10Y-2Y +29bp / 10Y近21日 -21bp` 严格单行无换行、无遮挡、无溢出。
  - 点击美债条展开解读浮层，正确展示 `10Y-3M +60bp · NY Fed 12M 衰退概率 18.1%`（3M `4.32%`）、`10Y 实际利率 2.88%` 及快捷入口；点击进入「市场大势与宏观流动性全景」弹窗，视口严格居中（`960×712.8`，左右各留 `240px`），实盘读数完整呈现 `逆风（3/6 红灯：绿2 黄1 红3）` 与六分项（①净流动性 `$5,825B` 且 `SOFR−IORB +1.0bp` 红灯及资金管道提醒、②`NFCI -0.48` 黄灯、③`HY OAS 3.52%` / `BAA10Y` 10 年分位 `10.5%` 绿灯、④`实际10Y 2.88%` 绿灯、⑤`SPY 相对 MA200 -5.9%` 红灯、⑥`VIX 28.44` 红灯），「口径与学术依据」Tab 完整无溢出；并顺手修正了进度条与明细在 `10.5%` 处的舍入显示一致性（统一保留 1 位小数）。
  - 右侧个股 `NVDA`「估值与美债对照」底部明确展示 `实际利率利差（减 10Y TIPS 2.88%）+4.60pp`；左侧自选池 93 只标的中 `RSP`/`IWM`/`HYG`/`IEF` 均未混入（仅用户自选原有的 `SPY`/`QQQ` 存在）；控制台 **0 errors**，无非 `200` HTTP 错误请求。
- **未验证项。** P2 阶段 ALFRED 历史版本回放与样本内外条件分布回测尚未实施（当前灯色阈值仍为基于文献的初版规则）；本轮未执行真实 Codex CLI 手动推理，未执行 24 小时断网压测。

## 2026-11-23 宏观水位、流动性与「市场大势」调研（仅文档）

- **范围。** 在 [docs/research.md](research.md) 新增宏观水位、流动性与市场大势调研（19 项文献证据地图、六分项 + 四象限面板草案、数据源与发布时间口径、不建议纳入项），在 [TODO.md](../TODO.md) 新增 P0–P3 路线图。本轮**未修改任何代码**。
- **验证。** 仅运行 `pytest tests/test_integrations.py -k test_no_private_runtime_files_tracked -q` 确认无运行时/私密文件进入跟踪区；因无代码改动，未重跑全量 pytest、Ruff 与前端构建。
- **未验证项。** 未实测 FRED `fredgraph.csv` 免 key 可用性、ICE 高收益 OAS 在 FRED 上的历史年限、长桥 VIX/指数行情可用性；文献结论来自公开摘要与检索综述，未逐篇核对全文；所有灯色阈值均为未回测草案。

## 2026-11-21 波浪理论一级简洁视图、明确波浪点位与二级参数说明弹窗

- **波浪板块分层与点位清晰化。**
  - 新建 `frontend/src/WaveTrendSection.tsx` 替换原冗长术语化卡片：一级窗口收敛为「一句话直观定位（浪型 + 通道位置）」「波浪各点位明细（节点标号、中文名称、形成日期、确切价位、相对前段涨跌幅与进行中标记）」「关键观察与测算点位（前高突破位、前低失效位/前高反转位、各条斐波那契测算位均标明确切价位与距现价%，并直接显示通道下/中/上轨数字）」与「一句话行动参考」。
  - 在卡片右上角与底部新增「详解与参数」二级弹窗（`WaveTrendGuideModal`），分三栏解释「当前参数与校验（通道分位、20日斜率、通道边界、ATR 因果反转阈值、道氏高低结构、均线排列与已通过的艾略特铁律）」「波浪与点位怎么看（四大关键点位与 ATR 参考止损区别 + 0–5 / A-C 浪与 `*` 虚线含义）」「斐波那契与纪律（0.618 / 1.0 / 1.618 与顺势通道原则）」。
  - `frontend/src/Chart.tsx` 主图波浪胶囊同步显示确切价位（如 `起 $36.20`、`1浪 $49.63`、`2浪 $39.53`、`3浪* $58.43`），并配合 `labelLayout: { hideOverlap: true }` 避免叠压；`signaldesk/wave_trend.py` 文案术语统一为「前低失效位」。
- **自动化测试与构建。** 全量 `pytest -q` **73 passed**，`ruff check signaldesk tests` 通过，`frontend/src/style.css` 全部 `193` 条 `font-size` 最小值为 `12.0px`；`tsc -b && vite build` 通过。
- **16:9 浏览器实盘核验与精修（`1440×810`）。** 首轮实测发现二级弹窗因右侧卡片层叠上下文被限制在 340px 右栏内、标题「通道上/中/下轨」与数值（下/中/上）顺序相反，以及 `SQQQ` 图面 `起 $36.20` 与 `2浪 $39.53` 胶囊叠压；随即使用 `createPortal(..., document.body)` 挂载弹窗至全屏视口居中（680px 宽）、修正标题为「通道下 / 中 / 上轨」、精简进行中浪名并采用相邻同侧拐点错位 + ECharts `labelLayout: { moveOverlap: "shiftY" }` 防重叠，重新构建并复测通过，控制台 **0 errors**。

## 2026-11-21 防白屏稳定性加固与 ETF/指数基金专属分析框架

- **白屏排查与稳定性修复。**
  - 根因定位：前端全局缺少 React `ErrorBoundary`（React 19 在渲染或 `useEffect` 抛异常时会直接卸载整棵树变为纯白屏）；实盘 92 只标的未缓存 `wave_trend`/`forecast`，导致每次 `Monitor.snapshot()` 阻塞主事件循环 `670.9 ms` 并每 2 秒向浏览器无条件推送 `~660 KB` 重复 JSON；`index.html` 缺少 `Cache-Control: no-store` 易在重新构建前端后因缓存旧 HTML 请求已删旧 hash JS 造成白屏；`Chart.tsx` 缺少 `dates` 非法时间、`zoom.start/end` 非有限数、`0×0` 容器 resize 与 `setOption` 异常保护，多处组件缺少深层字段空值防御。
  - 修复落地：新增 `frontend/src/ErrorBoundary.tsx` 包裹顶层 `<App />` 及左/中（K线）/右三块区域；加固 `Chart.tsx`、`App.tsx`、`WatchlistRail.tsx`、`StockInspector.tsx`、`Settings.tsx` 与 `types.ts`（WebSocket 载荷校验 + 非 JSON 报错兼容）；后端 `Monitor` 在 `rebuild()` 中缓存 `wave_trend`/`fund_metrics` 并按指纹缓存 `forecast`（92 只实盘标的稳态 `stocks()` 耗时由 `670.9 ms` 降至 **`16.5 ms`**，提速 40 倍），`/api/stream` 改为按业务指纹去重推送（静止时 20 秒心跳）并递归清洗非有限浮点（`_sanitize_json` + `allow_nan=False`），`GET /` 返回的 `index.html` 显式增加 `Cache-Control: no-cache, no-store, must-revalidate`。
- **ETF/指数基金与个股分流分析。**
  - 实盘核查确认券商 `calc_indexes` 对基金主体返回的 PE/PB 严重失真（如 `QQQ` `-6.88x` 被误判为「亏损警示 / 建议卖出」、`SOXX` `0.79x` 被算出 `126.6%` 假盈利收益率、`GLD`/`SLV`/`USO` 商品信托无公司盈利却被套算股债利差、`SQQQ`/`YANG` 3X 反向做空 ETF 被打出「建议买入」）。
  - 新增 `signaldesk/instruments.py`（精确代码映射 + 名称/组合规则），实盘 92 只标的自动区分为 **27 只 ETF/基金** 与 **65 只个股**；对 ETF/基金自动停用公司 PE/PB 与「亏损警示」，改用严格因果的 52 周高点回撤、近 1 年价格分位、20/60 日年化波动率、近 1 年最大回撤与 10Y 美债 21 日变动评估；反向做空杠杆 ETF 启用「对冲观察」与评级封顶 `hold` 护栏，正向高倍杠杆 ETF 封顶 `buy` 并附波动复利损耗警示；右侧自动切换为「基金与指数特征」卡片；`safe_snapshot()` 与 Codex prompt 同步隔离失真基金 PE 并切换基金复核口径；顺便排查到 `SOXX` 在 `2026-11-05` 存在一次不复权拆股跳空（`450.41 → 131.90`，`-70.7%`），已记录在说明文档中。
- **自动化测试与构建。** 全量 pytest **73 项通过**（含新建 `tests/test_instruments.py` 7 项测试，存在 1 条既有 Starlette httpx 兼容弃用提示）；`ruff check signaldesk tests` 全通过；`test_no_private_runtime_files_tracked` 通过；`frontend/src/style.css` 全部 `163` 条 `font-size` 声明最小值为 `12.0px`；前端 `tsc -b && vite build` 通过。
- **16:9 浏览器实盘核验（`1440×810` 亮色三栏，同步 92 只美股自选）。**
  - 页面加载、切换 `QQQ`/`SOXX`/`SQQQ`/`NVDA`/`ANT`（2 根极短 K 线）及反复开关 `RSI`/`MACD` 全程无白屏、控制台 **0 errors**、无 `4xx/5xx` 失败请求。
  - `QQQ` 正常显示「宽基指数 ETF」、第二支柱「回撤波动」与右侧「基金与指数特征」（追踪纳斯达克 100、回撤 `-20.2%`、分位 `26%`、60日波动 `27.4%`、最大回撤 `-19.9%`），不再有「亏损警示」或公司财报话术；`SOXX` 显示「行业主题 ETF」与半导体基金特征，不再出现 `0.79x PE`；`SQQQ` 显示「3X 反向 ETF」、行动标签「对冲观察」、风控护栏封顶「中性观望」与反向波动损耗警示条；`NVDA` 对照个股仍正常显示「估值与美债对照」；并同步过滤 `.stock-hero` 中冗余的 `us` 市场分组胶囊、精简反向 ETF 副标题，以及将主图波浪摘要中易混淆的「防守 $xx」升级为按方向直译的「破前低 $xx 失效 / 站上前高 $xx 反转」可点击说明胶囊（点击可看拐点来源日期、浪号及与左侧 ATR「参考止损」的区别），同时扩充 `signaldesk/instruments.py` 中英文通用 ETF 分类规则以自动覆盖任意未入表新标的。
- **未验证项。** 本轮未执行真实 Codex CLI 手动分析推理；未对照长桥 App 同屏历史逐笔读数；未执行 24 小时持续挂机与断网恢复压测；不复权拆股（如 `SOXX 2026-11-05`）的自动前复权切换留待后续按需评估。

## 2026-11-21 16:9 界面精简、大白话状态标签与波浪趋势 K 线可视化

- **功能与界面变更。**
  - 新增 `frontend/src/GuidePopover.tsx`：顶栏美债利率条改为可点击按钮并弹出实时大白话解读卡片（美债 2Y/10Y、10Y-2Y 期限利差、10Y 近 21 日变动与对美股估值影响）；K 线工具栏右侧新增 `? 指标` 二级分类菜单（「均线与布林」「MACD与RSI」「波浪与趋势」「点位与评分」），并在右侧原始技术算子列表中补充悬浮说明；`.stock-hero` 自动过滤 `all`/`全部`/`全部自选` 等无意义系统分组胶囊。
  - 按用户反馈精简左侧自选列表：移除无用的 `.source-pill`（`自选·us`）胶囊以完整显示公司名称；将后端 `verdict` 行动标签升级为大白话（`跌破止损`、`触及目标`、`仓位待核`、`亏损警示`、`转弱警惕`、`关注买点`、`趋势向好`、`持有观察`、`弱势观望`、`震荡观望`、`数据不足`），补充 `action_meaning` 悬浮释义，并在左侧排序栏新增可收起的「标签说明」图例卡片；将原本重叠混乱的 6 项排序精简为 4 项正交排序（默认 `买卖评级`、`风险预警`、`今日涨幅`、`今日跌幅`）。
  - 默认关闭 `RSI` 副图（`showRsi = false`，工具栏可随时一键开启），按 16:9 比例将主 K 线窗格扩展至 `58%` 高度并留足上下安全边距（`top: 32`、`boundaryGap: ["10%", "12%"]`），同时将预测点位文字标注移至左侧空白区（`insideStartTop`），把右侧视野完全让给最新 K 线与波浪标号。
  - 新增严格因果波浪与趋势分析引擎 `signaldesk/wave_trend.py`（`compute_wave_trend()`）：基于 ATR 自适应因果拐点识别道氏结构（`HH/HL/LH/LL`）、拟合近 90 日线性回归平行趋势通道、遵循艾略特波浪铁律识别 1–5 浪推动与 A-B-C 调整并测算斐波那契目标位，未形成标准浪型时诚实降级为「结构整理」不强行标浪；接入 `Monitor.stock()` 与 `safe_snapshot()` 隐私白名单；在 K 线主图叠加平行趋势通道、波浪折线、胶囊标号与顶栏单行状态摘要，并在右侧「综合研判」新增「波浪与趋势结构」卡片。
- **自动化测试与构建。** 全量 pytest **66 项通过**（含新建 `tests/test_wave_trend.py` 5 项因果/5 浪推动/ABC 调整/通道单调/缺数据降级测试、更新后的 `tests/test_long_research.py` 与 `tests/test_api.py` 隐私白名单断言；存在 1 条既有 Starlette httpx 兼容弃用提示）；`ruff check signaldesk tests` 全通过；`frontend/src/style.css` 正则检查全部 `148` 条 `font-size` 声明最小值为 `12.0px`；前端 `tsc -b` 与 `vite build`（沙箱外执行绕过 Windows `realpath EPERM`）构建通过（5.03s，产出 `index-BpZt9579.js`、`index-C4O8RbIv.css`）。
- **16:9 浏览器实盘核对（`1440×810` 亮色三栏，同步 92 只美股自选）。**
  - 左侧列表无任何 `.source-pill` 残留，点击「标签说明」展开/收起正常，各行大白话标签与悬浮 `title` 完整；`.stock-hero`、`.forecast-strip`、`.chart-toolbar`（`RSI` 默认未激活，`MACD`/`点位`/`波浪` 默认开启）与 `.ohlc-hud` 均保持严格单行无截断。
  - `NVDA` 展示红色虚线下降通道、波浪轨迹、`高抬/低抬/高低/低低*` 胶囊与「下降趋势 · 结构整理 · 跌破通道下轨 · 防守 $243.37」；`KO` 展示绿色虚线上升通道、`起 / 1浪 / 2浪*` 胶囊、左侧对齐的 `目标卖点`/`参考卖点`/`参考买点`/`参考止损`（与顶栏和右侧波浪零遮挡），右侧「波浪与趋势结构」卡片中 `突破确认`/`反转阻力`/`结构防守` 单行无折字且无横向溢出；控制台 **0 errors**，全部 8 个资源/API 请求均返回 HTTP **200**。
- **未验证项。** 本轮未执行真实 Codex CLI 手动分析推理；未对照长桥 App 同屏历史逐笔读数；未执行 24 小时断网与长时间挂机监控压测。

## 2026-11-21 Git 仓库根目录迁移

- 已核对原仓库全部 329 个 Git 元数据文件的 SHA-256，`git fsck --full` 完整性检查通过。迁移前的 `main` 提交为 `4d708cf`。
- 在 `SignalDesk` 中执行 `git rev-parse --show-toplevel` 返回项目目录，在 `Finance` 和同级插件目录执行均返回“非 Git 仓库”。两份 Pine 脚本与外层目录说明的 SHA-256 与迁移前一致。
- Git 索引包含原项目子树及两份 Git 配置，共 57 个文件。私密运行文件隔离测试通过，另用 `git check-ignore` 确认前端构建、虚拟环境、数据库等七个样例路径均被忽略。本次仅调整仓库范围，验证集中在 Git 与文件隔离。

## 2026-11-21 项目目录迁移

- 从 `Finance/SignalDesk/` 按锁文件离线重建 Python 环境，核对新旧 44 个已安装包的名称和版本一致。前端生产构建和 Ruff 检查通过。
- 原后台实例正常停止后，从 `Finance` 调用 `SignalDesk\Start-SignalDesk.cmd --background --port 8765` 恢复服务。新目录的 Python 进程已启动，`/api/health` 返回应用名 `SignalDesk`，首页返回 HTTP 200。
- 在当前 Windows 用户权限下运行全量 pytest，61 项通过，测试客户端报告 1 条弃用提示。沙箱内首次运行受 pytest 临时目录权限限制。
- 已核对两份 Pine 脚本与迁移前的 Git 版本一致。本轮未在 TradingView 中运行脚本，也未复测券商登录。

## 2026-11-21 长桥 OAuth 2.0

- **官方服务。** 本机客户端向长桥完成动态注册，客户端 ID 已保存在本机加密目录。真实授权请求携带 PKCE S256 及账户读取、自选股范围，长桥返回 HTTP 302，目标为官方授权确认页。真实账户的令牌兑换、持仓和自选同步、行情推送及到期续期待账户持有人登录后验证。
- **协议与 SDK。** 使用合成凭据测试注册复用、浏览器绑定、state 校验、单次回调、超时、授权失败保留旧凭据、并发续期、刷新令牌轮换与撤销。通过本地 HTTP 服务捕获实际 `longbridge 5.5.0` 的合成请求，验证 Bearer 请求头、区域路由及省略 HMAC 签名。Windows DPAPI 加密文件与设置返回值均通过隔离检查。
- **界面。** Edge 在 1440 × 810 演示工作区验收亮色、深色、默认 OAuth 选项和旧版三凭据表单。模拟授权站点在新标签页返回本机回调，结果页和原设置页均显示授权完成，过程中未发生页面脚本错误。
- **构建与回归。** 前端 TypeScript 检查及 Vite 生产构建通过，Ruff 通过，本机全量 pytest 61 项通过。测试收集时 Starlette 提示现有 TestClient 的 httpx 依赖将弃用。

## 2026-11-21 Windows 启动与停止脚本

- 在路径含空格和方括号的临时项目副本中，从其他工作目录调用 `Start-SignalDesk.cmd --background --port <空闲端口>`。首次启动完成 `uv sync --frozen`、`npm ci` 和前端生产构建，演示服务的 `/api/health` 返回 `SignalDesk`，随后 `Stop-SignalDesk.cmd` 正常退出。
- 在独立演示数据目录实测两个 CMD。其他程序占用端口时，启动返回退出码 1，原监听仍可连接。重复启动复用已有实例，连续停止两次均返回 0，原端口可立即重启。
- 新增回归覆盖服务就绪后才打开正确端口、等待停止超时、无界面服务完整退出及端口释放。隔离检出全量 56 项通过，共享工作区最终复跑 61 项通过，均有一条既有的 Starlette 弃用提示。Ruff 与 Git 私密文件隔离专项检查通过。
- 此次脚本验收使用后台托盘和无界面模式。浏览器打开动作通过测试替身核对目标 URL，未手动点验默认浏览器和托盘菜单。

## 2026-11-20 16:9 桌面紧凑排版与单行对齐修复

- **排版与文案收紧。** 针对 16:9 桌面视口（`1440×810`）中个股抬头、`采纳为计划价`、`全屏`、OHLC 均线行及右栏中枢价/锚点文本各自单独折行占用垂直空间的问题，调整 `.terminal-grid` 默认列宽至 `296px / 1fr / 372px`（为中栏释放 `+50px` 横向空间），收敛 `.stock-hero`（自选分组标签上限 2 个、持仓上限 1 个并以 `+N` 提示完整分组）、`.verdict-banner` 与 `.forecast-strip`、`.chart-toolbar`（`近3月..最新` / `MA/BOLL/净图` / `MACD/RSI/点位` + `全屏`）、`.ohlc-hud`（合并均线色块间距并收敛大成交量位数）、右栏 `.forecast-level-cell`（改为首行标题+价位、次行通栏副说明避免 3 行折断）、`.button.forecast-apply-btn` 紧凑高度与 `.rating-factors` 2×2 网格；同步修复 `signaldesk/forecast.py` 卖出锚点重复价位并精简防守依据。
- **实盘浏览器与自动检查（`1440×810` 企业简洁风亮色）。** 重启服务并重新构建生产包（`vite build` 6.13s，产出 `index-BYCPZQAs.js` / `index-BGQYuUa-.css`）后核对：
  - `.stock-hero` 总高 `60px`（报价与按钮同处单行）；`.verdict-badges` 两枚徽章同行并排；`.forecast-strip`（`买点`/`卖点`/`止损`/`盈亏比`/`采纳计划价`）单行无折行；`.chart-toolbar`（含 `全屏`）单行无折行；`.ohlc-hud` 单行且最右侧 `MA200 203.58` 距容器右边界留有 `10px` 余量无截断；`.chart-plot` 首屏高度达 `393px`。
  - 右栏 `买卖评级与点位预测` 标题与评级徽章单行对齐、三张价位卡严格 2 行（`距买点 -0.2% · 中枢 $141.74` 不再折行）、`采纳为计划价` 按钮高度 `29.2px`、四因子 2×2 网格清晰无截断；控制台 **0 errors**，全部 7 个资源/API 请求均返回 HTTP **200**。
  - CSS 字号正则检查全部 133 条 `font-size` 声明最小值为 `12.0px`；全量 pytest **53 项通过**，`ruff check signaldesk tests` 全通过，无私密/运行产物进入 Git 跟踪。
- **未验证项。** 同本轮此前说明（真实 Codex CLI 手动推理、长桥 App 同屏历史逐笔对账与 24 小时断网压测尚未实测）。

## 2026-11-20 买卖点位预测与 5 级综合评级

- **功能与架构变更。** 新增因果点位预测与 5 级评级引擎 `signaldesk/forecast.py`（`compute_forecast()`），并在 `signaldesk/service.py`（`Monitor.stock()` 与 `Monitor.snapshot()["summary"]` 聚合统计 `buy_rated` / `hold_rated` / `sell_rated`）与 `signaldesk/security.py`（`safe_snapshot()` 白名单透传脱敏 `rating`/`levels`）接入；前端新增 `frontend/src/StockInspector.tsx` 的「买卖评级与点位预测」卡片、中栏结论条 `forecast-strip` 点位速览、K 线工具栏 `预测点位` 虚线标注层、左侧列表 `买卖评级优先` 排序，以及一键「采纳为计划价」预填 `AllocationEditor`（由用户确认保存）。
- **自动化测试与构建。** 全量 pytest **53 项通过**（含新建 `tests/test_forecast.py` 5 个测试与 `tests/test_api.py` 的 `/api/bootstrap` + `/api/analysis/preview` 隐私/单调断言，存在 1 条既有的 Starlette httpx 兼容弃用提示）；`ruff check signaldesk tests` 全通过；`frontend` 下 `tsc -b` 与 `vite build`（Windows 沙箱外执行以绕过 Vite `realpath` `EPERM`）生产构建通过（4.93s，输出 `index-CVSb66da.js`、`index-9abtaCjD.css`）；样式字号正则检查确认 `frontend/src/style.css` 共 131 条 `font-size` 声明，最小值为 `12.0px`，无低于 `12px` 字号。
- **实盘看盘浏览器核对。** 重启本机无界面服务至最新构建后访问 `http://127.0.0.1:8765`（实盘只读模式，同步 92 只美股自选、自动忽略 44 只非美股），在 `1423×1269` 企业简洁风亮色桌面三栏视图核对通过：
  - 左侧支持切换 `买卖评级优先` 并按分数降序重排；对盈利为负或缺有效评级标的（如 `ANT`/`SPCX`）诚实回落显示 PE，其余标的显示 `建议买入`/`中性观望`/`谨慎减持`/`建议卖出` 等迷你评级。
  - 选中 `NVDA`（`$145.98 -3.30%`）：中栏显示 `● 暂缓观察` + `● 中性观望 48分` 与 `.forecast-strip`（买点 `$137.77 – $145.71`、卖点 `$163.76 – $195.41`、止损 `$129.86`、现价盈亏比 `1.10:1`），K 线工具栏开启 `预测点位` 后在图面右侧渲染对应虚线标注。
  - 右栏「综合研判」中「买卖评级与点位预测」卡片单行对齐标题、`置信度 低` 与 `● 中性观望 47.5分`，三条水平价位行卡、锚点依据、空头弱势风控护栏与四因子明细完整无横向溢出；点击「采纳为计划价」正确预填失效价 `129.86` 与目标价 `163.76` 并通过「取消」关闭未改写实盘计划；最终重载检查控制台 **0 errors**，全部 7 个资源/API 请求均返回 HTTP **200**。
- **未验证项。** 本轮未执行真实 Codex CLI 手动分析推理；未对照长桥 App 同屏历史分时/日线逐笔读数；未执行 24 小时断网与长时间挂机监控压测。

## 2026-11-20 桌面看盘重构、企业简洁风、自选同步与手动 Codex

- **功能与架构变更。** 重构前端为三栏桌面看盘工作台并采用「企业简洁风」默认亮色主题（`#f8fafc` 浅灰蓝画布 + 白卡 `1px #e5e7eb` 描边 + 单一企业蓝 `#1e40af`，最小字号 `12px`）；新增后端确定性 `verdict` 研判结论条与右栏三标签；新增 LongPort 只读自选同步（`LongPortFeed.watchlist` + `POST /api/watchlist/sync`）、本地收藏（`PUT /api/favorites/{symbol}`）；关闭事件自动触发 Codex（`CodexSettings.automatic = False` 并在 `Monitor.on_events()` 移除自动调用）。
- **自动化测试与构建。** 全量 pytest **47 项通过**（新增 API 收藏/自选同步、mock LongPort 自选分组合并与 `verdict`、Codex 默认纯手动及事件不自动触发测试）；`ruff check signaldesk tests` 全通过；`frontend` 目录下 `tsc -b` 与 `vite build` 生产构建通过（在 Windows 沙箱外执行以绕过 Vite `realpath` 的 `EPERM` 限制）；正则表达式核对 `frontend/src/style.css` 全部 115 处 `font-size` 声明最小值为 `12px`。
- **实盘自选同步与浏览器视觉核对。** 启动本机无界面服务（`127.0.0.1:8765`）并通过浏览器查看：实盘模式成功只读同步 LongPort 账号的 **92 只美股自选标的**（自动忽略 44 只非美股标的）与分组标签，展示美国国债 2Y/10Y 收益率及最新收盘价/涨跌幅；企业简洁风亮色主题下三栏卡片、状态圆点徽章、日线 K 线/成交量/MACD/RSI 图表以及「综合研判」「Codex 总结（含手动触发模式标记）」「提醒动态」标签页均渲染清晰，控制台 **0 errors**，网络请求全部 200。
- **未验证项。** 本轮未实际触发真实 Codex CLI 推理（因 Windows 查找 `codex.exe` 与 npm 全局 `codex.cmd` 差异，界面状态提示 `unavailable`）；未在实盘环境核对特定股票的历史长桥 App 同屏读数与 24 小时断网连续运行。

## 2026-11-20 长期计划与日线补数

- **长期计划。** 在独立 SQLite 演示库中用 Edge 保存 NVDA 失效价 135 美元、目标价 142 美元。演示日线在纽约时间 11 月 19 日 16:00 收于 142.80 美元，持仓列表显示“复核计划目标价”。分析预览显示收盘价高于目标价约 0.56%、高于失效价约 5.78%。刷新页面、重启服务后再次打开，两个计划价和目标价提示均可读回。
- **图表。** 在 1440 × 900 和 390 × 844 的浏览器窗口核对全屏日线，图面完整显示，标题可识别标的、来源及纽约收盘日期。两条水平线标出 135.00 和 142.00 美元。在三个月区间内向前拖动，定位至 8 月 5 日，再模拟定时刷新移除最早一根、增加最新一根日线，光标仍对应 8 月 5 日。本机截图见[全屏日线](../output/playwright/long-plan-chart-1120.png)和[持仓看板](../output/playwright/long-plan-dashboard-1120.png)。
- **日线恢复。** 用模拟行情源执行监控轮询，覆盖正常新增一个交易日、漏掉 12 个交易日、历史请求暂缺一根日线三种情况。出现断档后回补已收盘日线，缺失仍在时评分保持不可用，后续请求取回该记录后恢复。反复轮询同一批记录不会重复触发事件或通知。
- **自动检查。** 全量 pytest 41 项通过，有一条现有的 Starlette 测试客户端弃用提示。Ruff 和前端 TypeScript、Vite 生产构建通过。本轮使用演示库和模拟行情源，真实券商权限及连续运行仍待实盘核验。

## 2026-11-19 长期复核版本

**公开行情对账。** 以 SPY.US 在 2025-11-28 的常规时段、不复权历史日线为例，长桥返回开 680.86、高 683.665、低 680.50、收 683.39、成交量 49,973,521 股、成交额 34,098,587,619.881 美元。日线日期标记是纽约 00:00（05:00 UTC），当天提前于纽约 13:00（18:00 UTC）收盘。同一历史接口的 14 根常规时段 15 分钟线，末根收 683.34、合计成交 9,262,237 股。这里记录两个接口的实际差异，原因尚未获得供应商确认。长期工作台直接采用日线接口。[长桥历史 K 线接口](https://open.longportapp.com/docs/quote/pull/history-candlestick)

**本机复现。** `tests/test_long_research.py` 使用上述公开记录，按 SDK 的本机无时区时间输入，经转换、缓存、指标和图表序列化核对结果。另测收盘前排除、历史回补不覆盖已确认记录、缺交易日后的指标重新预热，以及旧混合仓的计划价归属。SDK 在输出方向调用本机 `fromtimestamp`；旧实盘缓存保留在原分区，重新连接后回补新分区。[锁定版本的 SDK 时间实现](https://github.com/longportapp/openapi/blob/v4.3.7/python/src/time.rs)

**宏观对账。** 实际读取财政部月度 XML。2025-11-28 的 2 年期为 3.47%、10 年期为 4.02%，期限利差 55 bp。之前第 21 个有效观测日为 2025-10-28，10 年期变动 +3 bp。测试还覆盖非正 PE、缺失与过期数据。该日期仅用于验收。[美国财政部 2025 年 11 月利率表](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve&field_tdr_date_value_month=202511)

真实账户的行情权限、长桥 App 同屏数值、连续监控和真实通知仍需在对应环境验收。

## v0.1.0 历史验收记录


核验日期：2026-10-28。环境：Windows、Python 3.12.9、Node.js 24.22.1；运行依赖以 `uv.lock`、`frontend/package-lock.json` 为准。全部样例、截图和测试持仓为合成数据。

## 已完成的验收

| 范围 | 结果与证据 |
|---|---|
| 自动化测试 | `python -m pytest -q`：**33 passed**，7.50秒。`ruff check signaldesk tests`：通过。测试覆盖完整窗口、缺失值、零方差、负窗口拒绝、已确认K线、日历/DST/提前收盘、断档重新预热、停牌、异常/过期/乱序报价。 |
| 独立数值 | 用独立循环/数组公式核对SMA、EMA、RSI、MACD及信号线、ATR、布林带和日线RVOL；核对融合权重、历史前缀与完整数据计算一致，未来记录不改变既有结果。 |
| 融合事件 | 覆盖同类指标归组后的维度确认、冷却跨重启、去重、机会流动性门控、下行风险继续提醒、关键价穿越、演示/实盘状态分离。首次加载建立基线。 |
| QQ官方通道 | HTTP模拟覆盖官方URL与鉴权、token缓存、401强制刷新、token端HTTP 200业务失败、主动权限不足、限流、平台消息回执、失败健康状态；持久队列最多3次尝试，重启不盲发未知结果。普通事件合并与重要风险优先通过测试。未向真实QQ目标发送测试消息。 |
| Codex | 使用本机已有CLI登录、模型和推理强度，**真实执行合成快照分析成功**，结果通过JSON Schema/Pydantic校验并展示于页面，重启后保留。180秒首次超时后，以600秒等待完成；默认已相应调整。另有自动预算/同股冷却、超时杀进程和环境变量隔离测试。演示模式不自动调用。 |
| 前端 | `npm run build`：TypeScript与Vite生产构建通过。真实Chromium验收1600×1100、1280×900、1024×768；明暗主题、长短线筛选、盘前/盘中图表、BOLL切换、分仓编辑取消、凭据向导及脱敏预览可用，无整页横向溢出。最终新会话console为0 errors/0 warnings，页面、JS、CSS、API请求全部来自127.0.0.1并返回200。 |
| Windows运行 | 已通过交付的 `Start-SignalDesk.cmd` 启动pythonw程序，API返回demo、8只示例资产、本地通知ready；修复并回归验证无控制台时Uvicorn日志初始化问题。关闭测试浏览器后服务仍响应。登录自启真实状态保持关闭，开关注册表行为通过mock测试，未修改用户真实启动项。 |
| 隔离 | Windows DPAPI加密回读测试通过；凭据API只写不回显。Codex专用配置关闭插件/工具/记忆/钩子，仅给快照目录及最小系统读取权限。输入白名单和子进程环境测试证明不含账户ID、股数、金额、成本、流水、券商或QQ凭据。Git忽略规则验证通过，无远程仓库。 |

测试框架出现一条Starlette关于httpx兼容层的弃用提示，不影响上述通过结果；运行看板的新浏览器会话没有该提示。

## 回放

实际运行：

```powershell
.venv\Scripts\python.exe -m signaldesk.replay --output .runtime\replay-demo.json
```

本次15分钟合成序列为3023根K线，常规时段546个有效评分快照、51个历史融合事件。时间推进后生成器长度和事件数量会变化；指定同一时间/输入时结果可复现。报告只包含技术事件，不能解释为回测收益。

回放、实时共用 `enrich → summarize → EventEngine`，CSV/JSON入口共享字段默认值并强制要求带时区时间。缺口/过期/无效窗口不生成新评分，历史事件不进入实盘新机会通知。趋势、反向趋势与量能变化由演示生成器提供；流动性不足与数据丢失边界由自动测试约束。

## 本机验收产物

截图在 `output/playwright/`，回放报告在 `.runtime/replay-demo.json`，均被Git忽略：

- `dashboard-release.png`：最终深色看板，包含真实Codex对合成快照的结构化判断。
- `dashboard-light-1280.png`：浅色笔记本窗口。
- `qq-settings.yml`、`allocation.yml`、`preview.yml`：接入、分仓与发送预览的浏览器快照。

## 尚需本机真实配置的部分

1. LongPort需填写自己的OpenAPI凭据并获得对应时段行情权限，再切换实盘、核对实际持仓分类。已核对安装版SDK签名及公开日线时间戳口径；**未读取用户真实账户，未完成实盘长时间联调**。
2. QQ需配置本AppID对应的user_openid/group_openid及平台主动消息/订阅权限，再在设置中点击测试，以平台回执和接收端为准。消息、频率和授权受官方平台约束，首版没有公网回调/OpenID自动采集服务。接口与错误码依据[官方访问凭证文档](https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/access-token.html)及[调用指南](https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/api-call-guide.html)核对。
3. Linux无界面路径已保留，尚未在Linux/ARM64目标机器实测。尚未完成连续24小时实盘和断网恢复压力验收。

这些限制在界面和使用说明中保留明确状态。无行情、QQ受限或Codex失败不会变成“没有风险”的结论。
