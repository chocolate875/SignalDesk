> generated_by: nexus-mapper v2
> verified_at: 2026-12-16
> provenance: AST-backed static test inventory (26 test files + conftest.py, 7,395 lines); static scan only (does not substitute for running pytest in each change).

# 静态测试面与证据缺口（Test Coverage）

## 1. 测试文件分布（26 个测试模块）

| 测试归属系统 | 测试文件 | 核心覆盖面 |
|---|---|---|
| `backtest-studio` | `test_backtest.py`, `test_bt_v2_and_factors.py`, `test_strategy_dsl_and_horizons.py` | 10 套内置策略与 7 项增强层尾部篡改零未来函数门禁、多起点矩阵、多市场费率/整手/Amihud/DTB3、16 因子板块体检、三层 Python 沙箱安全拦截与因果门禁、自定义策略目录、实验账本与 13 类 Agent 动作 |
| `quant-research` | `test_engine.py`, `test_academic_factors.py`, `test_forecast.py`, `test_wave_trend.py`, `test_instruments.py`, `test_macro.py`, `test_long_research.py`, `test_extended_hours.py`, `test_splits_and_live_eval.py` | `fusion-2.0.0` 算子与断档预热、学术因子、筹码与 5 级评级/亏损分层/冷静期、波浪通道、ETF 分流、宏观 16 序列与板块/跨资产冲击、前复权拆股与实时试算 |
| `monitor-data` | `test_history_sources.py`, `test_markets.py`, `test_broker_oauth.py`, `test_connectivity.py`, `test_runtime.py` | T0–T3 历史预算、东财/腾讯免代理源与切源原子替换、三市场日历、长桥 OAuth 与双网关测速 |
| `web-runtime` | `test_api.py`, `test_lan.py`, `test_desktop_and_gaps.py`, `test_launcher.py`, `test_cleanup.py` | 同源会话鉴权、局域网只读 `403` 与配对记忆、托盘启停守护与清理脚本 |
| `agent-notify` | `test_agent_bridge.py`, `test_events.py`, `test_integrations.py` | 官方 `agy acp` / `codex exec` 协议与只读权限拒绝、事件冷却、QQ 模拟投递、DPAPI/Fernet 加密与 `.gitignore` 隐私文件追踪检查 |
| 工程规范 | `test_commit_titles.py` | 中文提交标题钩子校验 |

## 2. 明确证据缺口（Evidence Gaps）
1. **静态测试面未包含前端单元测试套件**：`frontend/` 目前通过 `tsc -b && vite build` 类型构建、CSS 最小字号审计脚本与手工/Agent 驱动的浏览器多视口实测把关，缺少 Vitest/Jest 独立组件单测。
2. **三项外部/真机联调尚未完成端到端真机实测**（已同步标注于 `README.md` 与 `TODO.md`）：
   - 真实局域网多设备（电脑主机 + 真实手机扫码配对与重启免重连）；
   - 真实登录态 `agy acp` 与 `codex exec` CLI 端到端长期复核；
   - 真实 QQ 官方机器人账号与消息投递通道。
3. **沙箱环境网络隔离测试**：`test_installed_sdk_sends_vault_bearer_without_hmac` 依赖本机环回 socket 监听，在受限网络沙箱内需单独在宿主机复核。
