"""阶段 7（v1.7.0）全量验收测试：
1. 脚本面板「根据脚本」逐字段来源追踪、嵌套 custom_fee 透传、非法 CONFIG 阻断与 extended_24h 诚实降级；
2. 统一默认口径（$5,000 / longbridge / lot）、长桥香港官方标准/免佣档逐项对账、脚本自定义费率与精确 Decimal 碎股；
3. 逐日成交反馈账本（PortfolioLedger）、分批 3 买 2 卖（含停牌延期、部分成交、底仓零干扰、同日冲突与资金竞争）及因果/多起点一致性；
4. 文档即测试（Docs-as-Tests）：自动抽取并真实执行 docs/python-strategy-guide.md 与 docs/agent-workbench-api.md 全部代码示例。
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from signaldesk.app import create_app
from signaldesk.demo import make_bars, make_benchmark_bars
from signaldesk.execution import (
    DEFAULT_FEE_MODEL,
    DEFAULT_INITIAL_CAPITAL,
    DEFAULT_SHARE_ROUNDING,
    ExecutionConfig,
    PortfolioLedger,
    estimate_trade_fee,
    estimate_trade_fee_detail,
    simulate_target_weights,
)
from signaldesk.indicators import enrich
from signaldesk.macro import demo_fred_bundle
from signaldesk.markets import US
from signaldesk.models import (
    BacktestRequest,
    HorizonMatrixRequest,
    PythonStrategyRunRequest,
    RuleSettings,
)
from signaldesk.script_runner import (
    extract_script_metadata,
    resolve_script_config_with_sources,
    run_python_horizon_matrix,
    run_python_strategy,
)

NOW = datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)
REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_synthetic_frame(dates: list[str], prices: list[float], *, vol: float = 1_000_000.0) -> pd.DataFrame:
    rows = []
    for d, p in zip(dates, prices, strict=True):
        if p is None or (isinstance(p, float) and not math.isfinite(p)):
            continue
        rows.append(
            {
                "time": f"{d}T21:00:00+00:00",
                "open": float(p),
                "high": float(p) * 1.01,
                "low": float(p) * 0.99,
                "close": float(p),
                "volume": float(vol),
            }
        )
    df = pd.DataFrame(rows)
    df["ma20"] = df["close"].rolling(20, min_periods=5).mean()
    df["ma50"] = df["close"].rolling(50, min_periods=10).mean()
    df["ma200"] = df["close"].rolling(200, min_periods=20).mean()
    df["score"] = 60.0
    return df


def _demo_frames(symbols: list[str]) -> tuple[dict[str, pd.DataFrame], pd.DataFrame, dict[str, Any]]:
    rules = RuleSettings()
    frames = {s: enrich(make_bars(s, "day", NOW), "day", NOW, rules, US) for s in symbols}
    spy = enrich(make_benchmark_bars("SPY.US", NOW), "day", NOW, rules, US)
    fred = demo_fred_bundle(NOW)
    return frames, spy, fred


# ---------------------------------------------------------------------------
# 1. 默认口径统一（$5,000 / longbridge / lot）与长桥香港官方费率逐项对账
# ---------------------------------------------------------------------------
def test_unified_stage7_defaults_across_models_and_execution():
    assert DEFAULT_INITIAL_CAPITAL == 5_000.0
    assert DEFAULT_FEE_MODEL == "longbridge"
    assert DEFAULT_SHARE_ROUNDING == "lot"

    bt_req = BacktestRequest()
    assert bt_req.initial_capital == 5_000.0
    assert bt_req.fee_model == "longbridge"
    assert bt_req.share_rounding == "lot"
    assert bt_req.session_mode == "regular_daily"

    hm_req = HorizonMatrixRequest()
    assert hm_req.initial_capital == 5_000.0
    assert hm_req.fee_model == "longbridge"
    assert hm_req.share_rounding == "lot"

    py_req = PythonStrategyRunRequest(script_code="def on_bar(ctx):\n    return None\n")
    assert py_req.initial_capital == 5_000.0
    assert py_req.fee_model == "longbridge"
    assert py_req.share_rounding == "lot"

    ex_cfg = ExecutionConfig()
    assert ex_cfg.initial_capital == 5_000.0
    assert ex_cfg.fee_model == "longbridge"
    assert ex_cfg.share_rounding == "lot"


def test_longbridge_official_hk_fee_schedule_line_by_line_reconciliation():
    std_cfg = ExecutionConfig(fee_model="longbridge")
    promo_cfg = ExecutionConfig(fee_model="longbridge_promo")

    # 美股小单（10 股 @ $100 = $1,000）：触发最低佣金 $0.99 + 最低平台费 $1.00 + 交收费 $0.03
    us_buy = estimate_trade_fee_detail("NVDA.US", "BUY", 10, 100.0, std_cfg)
    assert us_buy["currency"] == "USD"
    assert us_buy["commission"] == pytest.approx(0.99, abs=1e-4)
    assert us_buy["platform_fee"] == pytest.approx(1.00, abs=1e-4)
    assert us_buy["settlement_fee"] == pytest.approx(0.03, abs=1e-4)
    assert us_buy["regulatory_fee"] == pytest.approx(0.0, abs=1e-6)
    assert us_buy["total"] == pytest.approx(2.02, abs=1e-4)

    # 美股免佣档（同 10 股 @ $100）：佣金 $0，平台费 $1.00 + 交收费 $0.03 = $1.03
    us_buy_promo = estimate_trade_fee_detail("NVDA.US", "BUY", 10, 100.0, promo_cfg)
    assert us_buy_promo["commission"] == pytest.approx(0.0, abs=1e-6)
    assert us_buy_promo["platform_fee"] == pytest.approx(1.00, abs=1e-4)
    assert us_buy_promo["settlement_fee"] == pytest.approx(0.03, abs=1e-4)
    assert us_buy_promo["total"] == pytest.approx(1.03, abs=1e-4)

    # 美股大单卖出（1,000 股 @ $50 = $50,000）：按股计费 + SEC 0.00206% + FINRA TAF
    us_sell = estimate_trade_fee_detail("AAPL.US", "SELL", 1000, 50.0, std_cfg)
    expected_comm = 1000 * 0.0049  # 4.90
    expected_plat = 1000 * 0.0050  # 5.00
    expected_settle = 1000 * 0.0030  # 3.00
    expected_sec = 50_000.0 * 0.0000206  # 1.03
    expected_taf = 1000 * 0.000166  # 0.166
    assert us_sell["commission"] == pytest.approx(expected_comm, abs=1e-4)
    assert us_sell["platform_fee"] == pytest.approx(expected_plat, abs=1e-4)
    assert us_sell["settlement_fee"] == pytest.approx(expected_settle, abs=1e-4)
    assert us_sell["regulatory_fee"] == pytest.approx(expected_sec + expected_taf, abs=1e-4)
    assert us_sell["total"] == pytest.approx(
        expected_comm + expected_plat + expected_settle + expected_sec + expected_taf, abs=1e-3
    )

    # 港股（100 股 @ HK$350.5 = HK$35,050）：双边 0.10% 印花税向上取整到 HK$1 (=36) + 平台 HK$15 + 佣金 0.03% (=10.515)
    hk_buy = estimate_trade_fee_detail("00700.HK", "BUY", 100, 350.5, std_cfg)
    assert hk_buy["currency"] == "HKD"
    assert hk_buy["commission"] == pytest.approx(35_050 * 0.0003, abs=1e-3)
    assert hk_buy["platform_fee"] == pytest.approx(15.0, abs=1e-4)
    assert hk_buy["stamp_duty"] == pytest.approx(36.0, abs=1e-4)
    assert hk_buy["settlement_fee"] == pytest.approx(2.0, abs=1e-4)  # 0.701 < 最低 2.0
    assert hk_buy["regulatory_fee"] == pytest.approx(35_050 * (0.0000565 + 0.000027 + 0.0000015), abs=1e-3)

    hk_buy_promo = estimate_trade_fee_detail("00700.HK", "BUY", 100, 350.5, promo_cfg)
    assert hk_buy_promo["commission"] == pytest.approx(0.0, abs=1e-6)
    assert hk_buy_promo["platform_fee"] == pytest.approx(15.0, abs=1e-4)
    assert hk_buy_promo["stamp_duty"] == pytest.approx(36.0, abs=1e-4)

    # A 股（沪深港通，100 股 @ ¥150 = ¥15,000）：买无印花税，卖 0.05% 印花税
    cn_buy = estimate_trade_fee_detail("600519.SH", "BUY", 100, 150.0, std_cfg)
    cn_sell = estimate_trade_fee_detail("600519.SH", "SELL", 100, 150.0, std_cfg)
    assert cn_buy["currency"] == "CNY"
    assert cn_buy["commission"] == pytest.approx(4.5, abs=1e-4)
    assert cn_buy["platform_fee"] == pytest.approx(15.0, abs=1e-4)
    assert cn_buy["stamp_duty"] == pytest.approx(0.0, abs=1e-6)
    assert cn_sell["stamp_duty"] == pytest.approx(7.5, abs=1e-4)
    assert cn_sell["total"] > cn_buy["total"]

    # 自定义零费率显式保留 0，不被当成空值回退
    zero_custom = ExecutionConfig(
        fee_model="custom",
        custom_fee={"buy_commission_bps": 0.0, "sell_commission_bps": 0.0, "min_fee": 0.0},
    )
    assert estimate_trade_fee("NVDA.US", "BUY", 50, 120.0, zero_custom) == pytest.approx(0.0, abs=1e-9)

    # 非对称自定义费率（含面板未列出字段：platform_fee_per_order + sell_stamp_bps）
    asym_custom = ExecutionConfig(
        fee_model="custom",
        custom_fee={
            "buy_commission_bps": 2.0,
            "sell_commission_bps": 5.0,
            "platform_fee_per_order": 3.0,
            "sell_stamp_bps": 10.0,
        },
    )
    ab = estimate_trade_fee_detail("NVDA.US", "BUY", 100, 100.0, asym_custom)
    as_ = estimate_trade_fee_detail("NVDA.US", "SELL", 100, 100.0, asym_custom)
    assert ab["commission"] == pytest.approx(2.0, abs=1e-4)
    assert ab["platform_fee"] == pytest.approx(3.0, abs=1e-4)
    assert ab["stamp_duty"] == pytest.approx(0.0, abs=1e-6)
    assert as_["commission"] == pytest.approx(5.0, abs=1e-4)
    assert as_["platform_fee"] == pytest.approx(3.0, abs=1e-4)
    assert as_["stamp_duty"] == pytest.approx(10.0, abs=1e-4)


# ---------------------------------------------------------------------------
# 2. 「根据脚本」逐字段优先级、嵌套 custom_fee 透传、非法 CONFIG 阻断与 23h 诚实降级
# ---------------------------------------------------------------------------
def test_follow_script_config_sources_custom_fee_and_invalid_config(tmp_path):
    code = '''"""带自定义嵌套费率的示范脚本"""
UNIVERSE = ["NVDA.US", "AAPL.US"]
WARMUP_BARS = 30
CONFIG = {
    "initial_capital": 8000,
    "fee_model": "custom",
    "custom_fee": {
        "buy_commission_bps": 2.5,
        "sell_commission_bps": 4.0,
        "platform_fee_per_order": 1.5,
        "sell_stamp_bps": 1.0,
    },
    "share_rounding": "lot",
}

def on_bar(ctx):
    return {"NVDA.US": 0.5, "AAPL.US": 0.5}
'''
    meta = extract_script_metadata(code)
    assert meta["declared_config_errors"] == []
    declared = meta["declared_config"]
    assert declared["fee_model"] == "custom"
    assert declared["custom_fee"]["platform_fee_per_order"] == 1.5

    # 1) 仅覆盖 initial_capital（即使覆盖值与脚本 8000 相同，来源也应独立记录为 override）
    req_override = PythonStrategyRunRequest(script_code=code, initial_capital=8000.0)
    merged, eff, sources = resolve_script_config_with_sources(req_override, declared)
    assert sources["initial_capital"] == "override"
    assert sources["fee_model"] == "script"
    assert sources["custom_fee"] == "script"
    assert sources["share_rounding"] == "script"
    assert sources["benchmark"] == "default"
    assert eff["custom_fee"]["platform_fee_per_order"] == 1.5
    assert merged.fee_model == "custom"

    # 2) 用户显式把 fee_model 覆盖为 longbridge 时，不再携带脚本残留 custom_fee
    req_switch_fee = PythonStrategyRunRequest(script_code=code, fee_model="longbridge")
    merged2, eff2, sources2 = resolve_script_config_with_sources(req_switch_fee, declared)
    assert merged2.fee_model == "longbridge"
    assert merged2.custom_fee is None
    assert sources2["fee_model"] == "override"

    # 3) 非法 CONFIG 字段（未知字段 + 资金超界 + 错误 fee_model）显式报错阻断运行
    bad_code = '''
UNIVERSE = ["NVDA.US"]
CONFIG = {
    "initial_capital": 50,
    "fee_model": "non_existent_broker",
    "unknown_magic_param": 123,
}
def on_bar(ctx):
    return None
'''
    bad_meta = extract_script_metadata(bad_code)
    err_fields = {e["field"] for e in bad_meta["declared_config_errors"]}
    assert {"initial_capital", "fee_model", "unknown_magic_param"}.issubset(err_fields)

    frames, spy, fred = _demo_frames(["NVDA.US"])
    res_bad = run_python_strategy(
        PythonStrategyRunRequest(script_code=bad_code, check_causality=False),
        tmp_path,
        frames,
        benchmark_frames={"SPY.US": spy},
        fred_bundle=fred,
    )
    assert res_bad["available"] is False
    assert len(res_bad.get("config_errors", [])) >= 3

    # 4) 请求 extended_24h 时诚实返回不可用（绝不拿日线伪造 23h 盘外成交）
    res_24h = run_python_strategy(
        PythonStrategyRunRequest(
            script_code='UNIVERSE = ["NVDA.US"]\ndef on_bar(ctx):\n    return {"NVDA.US": 1.0}\n',
            session_mode="extended_24h",
            check_causality=False,
        ),
        tmp_path,
        frames,
        benchmark_frames={"SPY.US": spy},
        fred_bundle=fred,
    )
    assert res_24h["available"] is False
    assert "23h" in res_24h["reason"] or "盘外" in res_24h["reason"]


# ---------------------------------------------------------------------------
# 3. 整股资金不足不转碎股 + 显式 fractional Decimal 精确量化
# ---------------------------------------------------------------------------
def test_lot_insufficient_cash_never_switches_to_fractional_and_explicit_fractional_exact():
    dates = [f"2026-02-{d:02d}" for d in range(1, 8)]
    open_m = {"EXPENSIVE.US": np.full(len(dates), 200.0)}
    close_m = {"EXPENSIVE.US": np.full(len(dates), 200.0)}
    valid_m = {"EXPENSIVE.US": np.ones(len(dates), dtype=bool)}

    # 默认 lot 模式下，本金 $200 扣长桥最低手续费 ($2.02) 后不足买 1 股 $200 → 成交 0 股、现金完好且记录未成交
    sim_lot = simulate_target_weights(
        dates,
        ["EXPENSIVE.US"],
        open_m,
        close_m,
        valid_m,
        [{"EXPENSIVE.US": 1.0} for _ in dates],
        ExecutionConfig(initial_capital=200.0, fee_model="longbridge", share_rounding="lot"),
    )
    assert sim_lot["available"] is True
    assert len(sim_lot["open_positions"]) == 0
    assert sim_lot["capital_summary"]["ending_cash"] == pytest.approx(200.0, abs=1e-6)
    assert len(sim_lot["unfilled_orders"]) > 0

    # 显式 fractional + qty_step=0.001：价格 80，分 3 笔每次投入 10（0 费率 0 滑点）→ 每笔 0.125 股，累计 0.375 股
    ledger = PortfolioLedger(
        dates=dates,
        symbols=["FRAC.US"],
        cfg=ExecutionConfig(
            initial_capital=100.0,
            fee_model="fixed_bps",
            cost_bps=0.0,
            share_rounding="fractional",
            qty_step=0.001,
            slippage_mode="none",
        ),
    )
    for t in range(len(dates)):
        ledger.step_open(t, {"FRAC.US": 80.0}, {"FRAC.US": True})
        ledger.step_close(t, {"FRAC.US": 80.0}, {"FRAC.US": True})
        if t in (0, 1, 2):
            ledger.submit_orders(
                dates[t],
                [{"symbol": "FRAC.US", "side": "BUY", "amount": 10.0, "tranche_id": f"F-B{t + 1}"}],
            )
        elif t == 4:
            ledger.submit_orders(
                dates[t],
                [{"symbol": "FRAC.US", "side": "SELL", "position_pct": 0.5, "tranche_id": "F-S1"}],
            )
        elif t == 5:
            ledger.submit_orders(
                dates[t],
                [{"symbol": "FRAC.US", "side": "SELL", "position_pct": 1.0, "tranche_id": "F-S2"}],
            )

    buy_trs = [tr for tr in ledger.tranches if tr["side"] == "BUY"]
    assert len(buy_trs) == 3
    for tr in buy_trs:
        assert tr["filled_qty"] == pytest.approx(0.125, abs=1e-9)
    assert sum(tr["filled_qty"] for tr in buy_trs) == pytest.approx(0.375, abs=1e-9)

    sell_trs = [tr for tr in ledger.tranches if tr["side"] == "SELL"]
    assert len(sell_trs) == 2
    assert sell_trs[0]["filled_qty"] == pytest.approx(0.187, abs=1e-9)  # floor(0.375 * 0.5 / 0.001) * 0.001
    assert sell_trs[1]["filled_qty"] == pytest.approx(0.188, abs=1e-9)  # 全清包含全部尾数
    assert ledger.shares["FRAC.US"] == pytest.approx(0.0, abs=1e-9)
    assert ledger.cash == pytest.approx(100.0, abs=1e-6)


# ---------------------------------------------------------------------------
# 4. 分批 3 买 2 卖（含停牌不推进、部分成交续补、底仓 B 零干扰、冲突与资金竞争）
# ---------------------------------------------------------------------------
def test_staged_3_buy_2_sell_with_suspension_partial_fill_and_untouched_base_holding():
    dates = [f"2026-03-{d:02d}" for d in range(1, 16)]
    ledger = PortfolioLedger(
        dates=dates,
        symbols=["A.US", "B.US"],
        cfg=ExecutionConfig(
            initial_capital=5_000.0,
            fee_model="fixed_bps",
            cost_bps=0.0,
            share_rounding="lot",
            slippage_mode="none",
        ),
    )

    # 状态机由策略依据真实成交反馈（ctx.tranches / ctx.shares）驱动
    stage_budget = [900.0, 900.0, 1200.0]  # 30% / 30% / 40% of 3000
    stage_filled_qty = [0.0, 0.0, 0.0]
    stage_target_qty = [9.0, 9.0, 12.0]  # price = 100
    b_bought = False
    b_shares_after_init = 0.0

    for t in range(len(dates)):
        # 第 3 天（t=3）让 A.US 停牌（B2 原计划在 t=3 开盘成交）
        a_valid = t != 3
        open_row = {"A.US": 100.0 if a_valid else 0.0, "B.US": 100.0}
        close_row = {"A.US": 100.0 if a_valid else 0.0, "B.US": 100.0}
        valid_row = {"A.US": a_valid, "B.US": True}

        ledger.step_open(t, open_row, valid_row)
        ledger.step_close(t, close_row, valid_row)

        if t == 1:
            b_shares_after_init = ledger.shares["B.US"]
            assert b_shares_after_init == 10.0  # $1000 / $100 = 10 股

        # 记录最新成交反馈到阶段累计
        for fill in ledger.last_fills:
            tid = str(fill.get("tranche_id") or "")
            if tid.startswith("A-B1"):
                stage_filled_qty[0] += fill["shares"]
            elif tid.startswith("A-B2"):
                stage_filled_qty[1] += fill["shares"]
            elif tid.startswith("A-B3"):
                stage_filled_qty[2] += fill["shares"]

        orders = []
        if t == 0 and not b_bought:
            orders.append({"symbol": "B.US", "side": "BUY", "amount": 1000.0, "tranche_id": "B-INIT"})
            b_bought = True
        elif t == 1:
            # 批 1：正常成交 9 股
            orders.append({"symbol": "A.US", "side": "BUY", "amount": stage_budget[0], "tranche_id": "A-B1"})
        elif t == 2:
            # 批 2：次日 t=3 A 停牌 → 必记 unfilled 且阶段不推进
            orders.append({"symbol": "A.US", "side": "BUY", "amount": stage_budget[1], "tranche_id": "A-B2"})
        elif t == 3:
            # t=3 停牌导致批 2 未成交，t=3 收盘检测未成交后重提，并模拟次日仅部分成交 50%
            assert any(u["tranche_id"] == "A-B2" and "停牌" in u["unfilled_reason"] for u in ledger.last_unfilled)
            assert stage_filled_qty[1] == 0.0
            orders.append(
                {
                    "symbol": "A.US",
                    "side": "BUY",
                    "amount": stage_budget[1],
                    "max_fill_ratio": 0.5,
                    "tranche_id": "A-B2-RETRY",
                }
            )
        elif t == 4:
            # t=4 部分成交 floor(9 * 0.5) = 4 股，剩余 5 股续补，绝不提前跳到批 3
            assert stage_filled_qty[1] == 4.0
            rem = stage_target_qty[1] - stage_filled_qty[1]
            orders.append({"symbol": "A.US", "side": "BUY", "shares": rem, "tranche_id": "A-B2-REM"})
        elif t == 5:
            # t=5 批 2 满额 9 股后，才推进到批 3（12 股）
            assert stage_filled_qty[1] == 9.0
            orders.append({"symbol": "A.US", "side": "BUY", "amount": stage_budget[2], "tranche_id": "A-B3"})
        elif t == 8:
            # 3 批满额 30 股后，分 2 批退出：先卖 50%（15 股）
            assert ledger.shares["A.US"] == 30.0
            orders.append({"symbol": "A.US", "side": "SELL", "position_pct": 0.5, "tranche_id": "A-S1"})
        elif t == 10:
            # 再清仓剩余 15 股
            assert ledger.shares["A.US"] == 15.0
            orders.append({"symbol": "A.US", "side": "SELL", "position_pct": 1.0, "tranche_id": "A-S2"})

        if orders:
            ledger.submit_orders(dates[t], orders)

        # 全程 B 底仓股数零干扰
        if t >= 1:
            assert ledger.shares["B.US"] == b_shares_after_init

    assert ledger.shares["A.US"] == 0.0
    assert ledger.shares["B.US"] == 10.0
    assert ledger.cash == pytest.approx(4_000.0, abs=1e-6)
    assert stage_filled_qty == [9.0, 9.0, 12.0]
    assert any(tr["status"] == "partial" for tr in ledger.tranches)
    assert any(tr["status"] == "unfilled" for tr in ledger.tranches)


def test_order_conflict_cash_competition_and_last_bar_no_fill():
    dates = ["2026-04-01", "2026-04-02", "2026-04-03"]
    ledger = PortfolioLedger(
        dates=dates,
        symbols=["A.US", "B.US"],
        cfg=ExecutionConfig(
            initial_capital=1_000.0,
            fee_model="fixed_bps",
            cost_bps=0.0,
            share_rounding="lot",
        ),
    )
    # t=0: 对 A 同日同时下 BUY + SELL（冲突拦截）；对 B 下 $700，再对另一个正常单竞争现金
    ledger.step_open(0, {"A.US": 100.0, "B.US": 100.0}, {"A.US": True, "B.US": True})
    ledger.step_close(0, {"A.US": 100.0, "B.US": 100.0}, {"A.US": True, "B.US": True})
    ledger.submit_orders(
        dates[0],
        [
            {"symbol": "A.US", "side": "BUY", "amount": 500.0, "tranche_id": "CONFLICT-B"},
            {"symbol": "A.US", "side": "SELL", "shares": 1.0, "tranche_id": "CONFLICT-S"},
            {"symbol": "B.US", "side": "BUY", "amount": 700.0, "tranche_id": "COMP-1"},
            {"symbol": "B.US", "side": "BUY", "amount": 500.0, "tranche_id": "COMP-2"},
        ],
    )
    ledger.step_open(1, {"A.US": 100.0, "B.US": 100.0}, {"A.US": True, "B.US": True})
    ledger.step_close(1, {"A.US": 100.0, "B.US": 100.0}, {"A.US": True, "B.US": True})

    # 冲突单被拒绝，COMP-1 拿到 7 股，COMP-2 按剩余 $300 部分成交 3 股
    assert ledger.shares["A.US"] == 0.0
    assert ledger.shares["B.US"] == 10.0
    assert ledger.cash == pytest.approx(0.0, abs=1e-6)
    assert any("冲突" in u["unfilled_reason"] for u in ledger.last_unfilled)
    comp2 = [tr for tr in ledger.tranches if tr["tranche_id"] == "COMP-2"][0]
    assert comp2["status"] == "partial"
    assert comp2["filled_qty"] == 3.0

    # 末日收盘提交的指令不产生成交
    ledger.step_open(2, {"A.US": 100.0, "B.US": 100.0}, {"A.US": True, "B.US": True})
    ledger.step_close(2, {"A.US": 100.0, "B.US": 100.0}, {"A.US": True, "B.US": True})
    trades_before = len(ledger.trades)
    ledger.submit_orders(dates[2], [{"symbol": "B.US", "side": "SELL", "position_pct": 1.0}])
    assert len(ledger.trades) == trades_before


# ---------------------------------------------------------------------------
# 5. 分批策略零未来函数体检 + 单次运行与多起点矩阵同窗口完全一致
# ---------------------------------------------------------------------------
@pytest.mark.slow
def test_staged_script_causality_and_horizon_consistency(tmp_path):
    script = '''"""分批策略一致性与因果测试"""
UNIVERSE = ["NVDA.US", "AAPL.US"]
WARMUP_BARS = 50
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "benchmark": "SPY.US",
}

def on_bar(ctx):
    a = "NVDA.US"
    c = ctx.close(a)
    ma20 = ctx.indicator(a, "ma20")
    if c is None or ma20 is None:
        return None
    orders = []
    a_buys = [tr for tr in ctx.tranches(a) if tr["side"] == "BUY" and tr["filled_qty"] > 0]
    stage = len(a_buys) - int(ctx.state.get("offset", 0))
    last = int(ctx.state.get("last", -99))
    if c > ma20 and stage < 3 and (ctx.index - last) >= 10:
        orders.append({"symbol": a, "side": "BUY", "amount": [1000.0, 1000.0, 1500.0][stage], "tranche_id": f"B{stage + 1}"})
        ctx.state["last"] = ctx.index
    elif ctx.shares(a) > 0 and c < ma20:
        orders.append({"symbol": a, "side": "SELL", "position_pct": 1.0, "tranche_id": "S-ALL"})
        ctx.state["offset"] = len(a_buys)
        ctx.state["last"] = ctx.index
    return {"orders": orders} if orders else None
'''
    frames, spy, fred = _demo_frames(["NVDA.US", "AAPL.US"])
    req = PythonStrategyRunRequest(script_code=script, check_causality=True)
    res = run_python_strategy(req, tmp_path, frames, benchmark_frames={"SPY.US": spy}, fred_bundle=fred)
    assert res["available"] is True
    assert res["causality_check"]["passed"] is True
    assert res["effective_config"]["initial_capital"] == 5000.0
    assert res["effective_config"]["fee_model"] == "longbridge"
    assert res["config_sources"]["fee_model"] == "script"
    assert len(res.get("tranches", [])) > 0

    # 与多起点矩阵中同一窗口结果严格一致（无覆写时均遵循脚本 CONFIG）
    mat = run_python_horizon_matrix(
        base_dir=tmp_path,
        script_file=None,
        script_code=script,
        symbols=["NVDA.US", "AAPL.US"],
        frames_by_symbol=frames,
        benchmark_frames={"SPY.US": spy},
        fred_bundle=fred,
        horizon_months=6,
        min_warmup_bars=60,
    )
    assert mat["available"] is True
    comp_cells = [c for c in mat["rows"][0]["cells"] if c["status"] != "missing"]
    assert len(comp_cells) > 0
    w0 = comp_cells[0]
    res_same = run_python_strategy(
        PythonStrategyRunRequest(
            script_code=script,
            start_date=w0["start_date"],
            end_date=w0["end_date"],
            check_causality=False,
        ),
        tmp_path,
        frames,
        benchmark_frames={"SPY.US": spy},
        fred_bundle=fred,
    )
    assert res_same["available"] is True
    assert res_same["headline"]["total_return_pct"] == pytest.approx(w0["strategy_return_pct"], abs=0.05)
    assert res_same["headline"]["max_drawdown_pct"] == pytest.approx(w0["strategy_max_dd_pct"], abs=0.05)


# ---------------------------------------------------------------------------
# 6. Docs-as-Tests：抽取并真实执行 docs/python-strategy-guide.md 全部策略示例
# ---------------------------------------------------------------------------
def _extract_tagged_blocks(md_path: Path, prefix: str) -> list[tuple[str, str]]:
    text = md_path.read_text(encoding="utf-8")
    pattern = re.compile(rf"```python\s+{re.escape(prefix)}:([A-Za-z0-9_\-]+)\r?\n(.*?)```", re.DOTALL)
    return [(m.group(1), m.group(2).strip()) for m in pattern.finditer(text)]


@pytest.mark.slow
def test_docs_python_strategy_guide_all_examples_run_and_pass_causality(tmp_path):
    guide_path = REPO_ROOT / "docs" / "python-strategy-guide.md"
    assert guide_path.exists()
    blocks = _extract_tagged_blocks(guide_path, "strategy-example")
    assert len(blocks) >= 6, f"期望至少 6 个策略示例，实际仅找到 {len(blocks)} 个"

    all_syms = ["NVDA.US", "MSFT.US", "AAPL.US", "META.US", "AMZN.US", "SPY.US", "QQQ.US"]
    frames, spy, fred = _demo_frames(all_syms)

    for name, code in blocks:
        meta = extract_script_metadata(code)
        assert meta["declared_config_errors"] == [], f"文档示例 {name} CONFIG 报错: {meta['declared_config_errors']}"
        res = run_python_strategy(
            PythonStrategyRunRequest(script_code=code, check_causality=True),
            tmp_path,
            frames,
            benchmark_frames={"SPY.US": spy},
            fred_bundle=fred,
        )
        assert res["available"] is True, f"文档示例 {name} 运行失败: {res.get('reason')}"
        assert res["causality_check"]["passed"] is True, f"文档示例 {name} 因果体检未通过: {res['causality_check']}"


# ---------------------------------------------------------------------------
# 7. Docs-as-Tests：抽取并真实执行 docs/agent-workbench-api.md 全部 Agent 示例 + 文档端点
# ---------------------------------------------------------------------------
@pytest.mark.slow
def test_docs_agent_workbench_api_examples_execute_against_live_app(tmp_path, monkeypatch):
    doc_path = REPO_ROOT / "docs" / "agent-workbench-api.md"
    assert doc_path.exists()
    blocks = _extract_tagged_blocks(doc_path, "agent-api-example")
    assert len(blocks) >= 2, f"期望至少 2 个 Agent API 示例，实际仅找到 {len(blocks)} 个"

    app = create_app(tmp_path, background=False)
    with TestClient(app) as admin_client:
        # 校验离线文档 API 端点
        admin_client.get("/api/bootstrap")
        doc_resp = admin_client.get("/api/backtest/docs/python-guide")
        assert doc_resp.status_code == 200
        doc_data = doc_resp.json()
        assert doc_data["path"] == "docs/python-strategy-guide.md"
        assert "BarContext" in doc_data["content"]

        # 将文档中的 httpx.Client(base_url="http://127.0.0.1:8765", ...) 路由到本进程隔离 TestClient（不重复触发 lifespan）
        class _DocClientProxy:
            def __init__(self, *args, **kwargs):
                base_url = str(kwargs.get("base_url") or "http://127.0.0.1:8765")
                self._tc = TestClient(app, base_url=base_url)

            def __enter__(self):
                return self._tc

            def __exit__(self, exc_type, exc, tb):
                return False

        monkeypatch.setattr(httpx, "Client", _DocClientProxy)

        for name, code in blocks:
            ns: dict[str, Any] = {}
            exec(compile(code, f"agent-workbench-api.md:{name}", "exec"), ns, ns)

        # 端到端校验：通过 HTTP /api/backtest/run-python 不传覆写时，脚本 CONFIG 来源必须为 'script' 而非 'override'
        r_follow = admin_client.post(
            "/api/backtest/run-python",
            json={
                "script_code": (
                    'UNIVERSE = ["NVDA.US"]\n'
                    'CONFIG = {"initial_capital": 5000, "fee_model": "longbridge", "share_rounding": "lot"}\n'
                    'def on_bar(ctx):\n    return {"NVDA.US": 1.0}\n'
                ),
                "check_causality": False,
                "save_experiment": False,
            },
        )
        assert r_follow.status_code == 200
        d_follow = r_follow.json()
        assert d_follow["available"] is True
        assert d_follow["config_sources"]["initial_capital"] == "script"
        assert d_follow["config_sources"]["fee_model"] == "script"
        assert d_follow["config_sources"]["share_rounding"] == "script"
        assert d_follow["config_sources"]["benchmark"] == "default"

        # 端到端校验：相同时间区间相同仿真直读缓存（免重算 + 不重复入账）+ 实验账本回看快照与清理
        py_body = {
            "script_code": (
                'UNIVERSE = ["NVDA.US"]\n'
                'CONFIG = {"initial_capital": 5000, "fee_model": "longbridge", "share_rounding": "lot"}\n'
                'def on_bar(ctx):\n    return {"NVDA.US": 0.8}\n'
            ),
            "start_date": "2025-01-02",
            "end_date": "2026-06-30",
            "check_causality": False,
            "save_experiment": True,
        }
        r1 = admin_client.post("/api/backtest/run-python", json=py_body)
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["available"] is True
        assert not d1.get("cached_hit")
        assert d1.get("weights_history")
        assert "shares" in d1["weights_history"][-1] and "cash" in d1["weights_history"][-1]
        assert isinstance(d1["weights_history"][-1]["shares"], dict)
        exp_id = d1["experiment"]["id"]

        # 第二次相同仿真直接命中缓存且不新增重复实验记录
        r2 = admin_client.post("/api/backtest/run-python", json=py_body)
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["available"] is True
        assert d2.get("cached_hit") is True
        assert d2["headline"]["total_return_pct"] == d1["headline"]["total_return_pct"]
        assert d2["experiment"]["id"] == exp_id

        # 实验账本标记 has_snapshot 并支持 GET /api/backtest/experiments/{id}/result 直接回看
        exp_list = admin_client.get("/api/backtest/experiments").json()["experiments"]
        matched = [e for e in exp_list if e["id"] == exp_id]
        assert len(matched) == 1
        assert matched[0]["has_snapshot"] is True
        assert matched[0]["start_date"] == d1["start_date"]
        assert matched[0]["end_date"] == d1["end_date"]

        r_view = admin_client.get(f"/api/backtest/experiments/{exp_id}/result")
        assert r_view.status_code == 200
        d_view = r_view.json()
        assert d_view["available"] is True
        assert d_view["cached_hit"] is True
        assert d_view["headline"]["total_return_pct"] == d1["headline"]["total_return_pct"]

        # 删除实验同步清理归档快照
        assert admin_client.delete(f"/api/backtest/experiments/{exp_id}").status_code == 200
        assert admin_client.get(f"/api/backtest/experiments/{exp_id}/result").status_code == 404

        # 内置策略相同仿真同样命中缓存直读，同时校验股数时间序列、复盘买卖股数与成交明细股数
        bt_body = {
            "strategy_id": "ma200_trend",
            "items": [{"symbol": "NVDA.US", "weight": 1.0}],
            "start_date": "2025-01-02",
            "end_date": "2026-06-30",
            "include_replay_symbol": "NVDA.US",
        }
        b1 = admin_client.post("/api/backtest", json=bt_body).json()
        assert b1["available"] is True and not b1.get("cached_hit")
        assert b1.get("weights_history")
        assert "shares" in b1["weights_history"][-1] and "cash" in b1["weights_history"][-1]
        assert b1.get("replay") and b1["replay"].get("bars")
        assert "shares" in b1["replay"]["bars"][-1]
        if b1["replay"].get("events"):
            assert any((ev.get("shares") or 0) > 0 for ev in b1["replay"]["events"])
        if b1.get("trades"):
            assert all("shares" in tr for tr in b1["trades"])
        b2 = admin_client.post("/api/backtest", json=bt_body).json()
        assert b2["available"] is True and b2.get("cached_hit") is True
        assert b2["headline"]["total_return_pct"] == b1["headline"]["total_return_pct"]

        # 内置策略多起点矩阵支持「当前整个组合对比」首行 + 重复请求命中缓存 + 清理缓存后重算
        hm_body = {
            "symbols": ["NVDA.US", "AAPL.US"],
            "items": [
                {"symbol": "NVDA.US", "weight": 0.6, "strategy_id": "ma200_trend"},
                {"symbol": "AAPL.US", "weight": 0.4, "strategy_id": "buy_and_hold"},
            ],
            "weight_mode": "custom",
            "rebalance": "quarterly",
            "include_portfolio_row": True,
            "strategy_id": "ma200_trend",
            "horizon_months": 12,
            "window_mode": "disjoint",
        }
        h1 = admin_client.post("/api/backtest/horizons", json=hm_body).json()
        assert h1["available"] is True
        assert h1["rows"][0]["symbol"] == "PORTFOLIO"
        assert h1["rows"][0]["is_portfolio"] is True
        assert h1["portfolio_summary"]["comparable_count"] > 0
        assert len(h1["rows"]) == 3  # PORTFOLIO + NVDA + AAPL

        h2 = admin_client.post("/api/backtest/horizons", json=hm_body).json()
        assert h2["available"] is True and h2.get("cached") is True

        # 阶段 7.6：清空仅内存缓存模拟重启服务，内置单次与多起点仍应直接从 SQLite 持久化缓存命中
        monitor = app.state.monitor
        monitor.backtest_result_cache.clear()
        monitor.horizon_result_cache.clear()
        b_disk = admin_client.post("/api/backtest", json=bt_body).json()
        assert b_disk["available"] is True and b_disk.get("cached_hit") is True
        assert b_disk["headline"]["total_return_pct"] == b1["headline"]["total_return_pct"]

        h_disk = admin_client.post("/api/backtest/horizons", json=hm_body).json()
        assert h_disk["available"] is True and h_disk.get("cached") is True

        # Python 脚本多起点同样具备 SQLite 持久化缓存（清内存后仍直接命中）
        py_hm_body = {
            "script_code": py_body["script_code"],
            "horizon_months": 12,
            "window_mode": "disjoint",
        }
        ph1 = admin_client.post("/api/backtest/horizons", json=py_hm_body).json()
        assert ph1["available"] is True
        monitor.horizon_result_cache.clear()
        ph2 = admin_client.post("/api/backtest/horizons", json=py_hm_body).json()
        assert ph2["available"] is True and ph2.get("cached") is True

        # 自动查回历史相同脚本仿真缓存（exact + date_diff + 无关代码未命中）
        r_save_for_lookup = admin_client.post("/api/backtest/run-python", json=py_body).json()
        assert r_save_for_lookup["available"] is True
        monitor.python_result_cache.clear()
        lk_exact = admin_client.post("/api/backtest/scripts/cached-lookup", json=py_body).json()
        assert lk_exact["found"] is True
        assert lk_exact["match_kind"] == "exact"
        assert lk_exact["result"]["cached_hit"] is True

        lk_date_diff = admin_client.post(
            "/api/backtest/scripts/cached-lookup",
            json={**py_body, "start_date": "2025-01-03", "end_date": "2026-07-01"},
        ).json()
        assert lk_date_diff["found"] is True
        assert lk_date_diff["match_kind"] == "date_diff"

        lk_miss = admin_client.post(
            "/api/backtest/scripts/cached-lookup",
            json={**py_body, "script_code": 'UNIVERSE = ["NVDA.US"]\ndef on_bar(ctx):\n    return {"NVDA.US": 0.25}\n'},
        ).json()
        assert lk_miss["found"] is False

        # 实盘 fred_sig 基于观测内容而非 fetched_at 时间戳
        sig1 = monitor._fred_content_signature(
            {"fetched_at": "2026-12-16T08:00:00Z", "series": {"DTB3": [["2026-12-15", 4.1]]}},
            mode="live",
        )
        sig2 = monitor._fred_content_signature(
            {"fetched_at": "2026-12-17T08:00:00Z", "series": {"DTB3": [["2026-12-15", 4.1]]}},
            mode="live",
        )
        sig3 = monitor._fred_content_signature(
            {"fetched_at": "2026-12-17T08:00:00Z", "series": {"DTB3": [["2026-12-15", 4.2]]}},
            mode="live",
        )
        assert sig1 == sig2 and sig1 != sig3

        # 清理回测缓存同时清空内存缓存与全部 SQLite 仿真快照（脚本 / 内置 / 多起点）
        stats_before = admin_client.get("/api/cache/backtest").json()
        assert stats_before["warn_threshold_mb"] == 512.0
        assert stats_before["over_limit"] is False
        assert stats_before["sim_cache"]["snapshots"] >= 3

        clr = admin_client.post("/api/cache/backtest/clear").json()
        assert clr["ok"] is True
        assert clr["stats"]["sim_cache"]["snapshots"] == 0
        assert clr["stats"]["sim_cache"]["kv_rows"] == 0
        b3 = admin_client.post("/api/backtest", json=bt_body).json()
        assert b3["available"] is True and not b3.get("cached_hit")


def test_backtest_cache_512mb_warning_and_cleanup_script(tmp_path, monkeypatch):
    from signaldesk.cleanup import clean_data
    from signaldesk.service import Monitor
    from signaldesk.storage import Store

    store = Store(tmp_path)
    monitor = Monitor(store)
    store.put_sim_cache("bt-sim-cache:", "bt-sim-cache-index", "k1", {"available": True}, max_entries=10)
    store.put_sim_cache("horizon-cache:", "horizon-cache-index", "h1", {"available": True}, max_entries=10)
    store.save_experiment_result("exp-1", {"available": True})
    store.set("python-sim-cache-index", {"p1": "exp-1"})

    assert monitor.backtest_cache_stats()["sim_cache"]["snapshots"] == 3
    monkeypatch.setattr(
        store,
        "bar_source_stats",
        lambda src: {
            "source": src,
            "rows": 100,
            "symbols": 1,
            "bytes_estimate": 520 * 1024 * 1024 if src == "backtest-live" else 0,
        },
    )
    warn = monitor.backtest_cache_warning_summary(force=True)
    assert warn["over_limit"] is True
    assert warn["total_mb"] >= 512.0
    assert monitor.backtest_cache_stats()["over_limit"] is True

    store.close()
    msg = clean_data(tmp_path, cache_only=False, backtest_only=True)
    assert "6 条仿真结果缓存" in msg  # 3 条快照 + 3 条索引
    store2 = Store(tmp_path)
    try:
        assert store2.sim_cache_stats()["kv_rows"] == 0
    finally:
        store2.close()
