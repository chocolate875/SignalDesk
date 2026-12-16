"""阶段 2（bt-1.0.0 / bt-1.1.0）零未来函数破坏性门禁、会计恒等式与全链路 API 单元测试。"""

from __future__ import annotations

import copy
import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from signaldesk.app import create_app
from signaldesk.backtest import (
    STRATEGY_CATALOG,
    compare_backtests,
    prepare_symbol_data,
    run_backtest,
    run_single_asset_strategy,
)
from signaldesk.demo import make_bars, make_benchmark_bars
from signaldesk.factors import compute_academic_factors, rolling_academic_panel
from signaldesk.forecast import rolling_price_levels
from signaldesk.indicators import enrich, summarize
from signaldesk.macro import demo_fred_bundle, rolling_macro_regime
from signaldesk.markets import US
from signaldesk.models import (
    AnalysisResult,
    BacktestOverlayOptions,
    BacktestRequest,
    RuleSettings,
    StrategyPortfolioItem,
)
from signaldesk.security import safe_snapshot
from signaldesk.wave_trend import compute_wave_trend, rolling_wave_trend_signals

NOW = datetime(2026, 11, 20, 22, 0, tzinfo=timezone.utc)


def _perturb_bars(bars: list[dict], cut: int, mode: str) -> list[dict]:
    """对截断点之后的 K 线实施破坏性篡改：截断删除 / 暴涨 10 倍 / 暴跌 90%。"""
    if mode == "truncate":
        return copy.deepcopy(bars[:cut])
    mutated = copy.deepcopy(bars)
    mult = 10.0 if mode == "spike_10x" else 0.1
    for i in range(cut, len(mutated)):
        for k in ("open", "high", "low", "close"):
            mutated[i][k] = round(float(mutated[i][k]) * mult, 4)
        mutated[i]["volume"] = int(mutated[i]["volume"] * (5 if mode == "spike_10x" else 0.2))
        mutated[i]["turnover"] = float(mutated[i]["volume"] * mutated[i]["close"])
    return mutated


def _assert_series_equal_prefix(s1: pd.Series, s2: pd.Series, cut: int, label: str) -> None:
    a = s1.iloc[:cut].reset_index(drop=True)
    b = s2.iloc[:cut].reset_index(drop=True)
    if pd.api.types.is_bool_dtype(a) or pd.api.types.is_object_dtype(a):
        assert a.equals(b), f"{label} 在截断点 {cut} 之前发生未来数据泄露"
    else:
        arr_a = pd.to_numeric(a, errors="coerce").to_numpy(dtype=float)
        arr_b = pd.to_numeric(b, errors="coerce").to_numpy(dtype=float)
        both_nan = np.isnan(arr_a) & np.isnan(arr_b)
        same_val = np.isclose(arr_a, arr_b, rtol=0.0, atol=1e-12, equal_nan=True)
        assert bool(np.all(both_nan | same_val)), f"{label} 在截断点 {cut} 之前发生数值偏移"


def test_rolling_wave_and_levels_prefix_invariance_and_endpoint_consistency():
    """破坏性零未来函数测试：rolling_wave_trend_signals 与 rolling_price_levels。"""
    rules = RuleSettings()
    bars = make_bars("NVDA.US", "day", NOW)
    assert len(bars) >= 800
    full_frame = enrich(bars, "day", NOW, rules, US)
    full_wave = rolling_wave_trend_signals(full_frame, US)
    full_levels = rolling_price_levels(full_frame, full_wave, include_volume_profile=True)

    # 1) 严格单调性校验：所有有效点位必须满足 0 < stop_loss < buy_low < buy_high <= close < sell_low < sell_high
    valid_lvl = full_levels[full_levels["levels_available"]]
    assert len(valid_lvl) > 500
    closes_v = full_frame.loc[valid_lvl.index, "close"]
    assert bool((valid_lvl["stop_loss"] > 0).all())
    assert bool((valid_lvl["stop_loss"] < valid_lvl["buy_low"]).all())
    assert bool((valid_lvl["buy_low"] < valid_lvl["buy_high"]).all())
    assert bool((valid_lvl["buy_high"] <= closes_v + 1e-9).all())
    assert bool((closes_v < valid_lvl["sell_low"] + 1e-9).all())
    assert bool((valid_lvl["sell_low"] < valid_lvl["sell_high"]).all())

    # 2) 末行通道与已确认波浪拐点必须与单点 compute_wave_trend 完全一致
    summary = summarize(full_frame, "day", "regular", NOW, rules, market=US)
    single_wt = compute_wave_trend(full_frame, summary, US)
    assert single_wt["available"] is True
    last_w = full_wave.iloc[-1]
    assert bool(last_w["wave_available"]) is True
    assert last_w["channel_upper"] == single_wt["trend"]["channel"]["end_upper"]
    assert last_w["channel_mid"] == single_wt["trend"]["channel"]["end_mid"]
    assert last_w["channel_lower"] == single_wt["trend"]["channel"]["end_lower"]
    assert last_w["channel_slope_20d"] == single_wt["trend"]["channel"]["slope_pct_per_20d"]
    assert last_w["channel_pos_pct"] == single_wt["trend"]["channel"]["position_pct"]
    if single_wt["trend"]["breakout_level"] is not None:
        assert last_w["breakout_level"] == single_wt["trend"]["breakout_level"]

    # 3) 多截断点尾部删除 / 暴涨 10 倍 / 暴跌 90% 比特级不变
    for cut in (260, 520, 740):
        for mode in ("truncate", "spike_10x", "crash_90pct"):
            m_bars = _perturb_bars(bars, cut, mode)
            m_frame = enrich(m_bars, "day", NOW, rules, US)
            m_wave = rolling_wave_trend_signals(m_frame, US)
            m_levels = rolling_price_levels(m_frame, m_wave, include_volume_profile=True)
            for col in (
                "wave_available",
                "trend_direction",
                "channel_upper",
                "channel_mid",
                "channel_lower",
                "channel_pos_pct",
                "breakout_level",
                "invalidation_level",
                "wave_pattern",
                "confirmed_pivot_count",
            ):
                _assert_series_equal_prefix(full_wave[col], m_wave[col], cut, f"wave.{col}({mode})")
            for col in ("levels_available", "buy_low", "buy_high", "sell_low", "sell_high", "stop_loss", "entry_risk_reward_ratio"):
                _assert_series_equal_prefix(full_levels[col], m_levels[col], cut, f"levels.{col}({mode})")


def test_rolling_academic_panel_consistency_and_prefix_invariance():
    """rolling_academic_panel 末行与 compute_academic_factors 一致且零未来泄露。"""
    rules = RuleSettings()
    bars = make_bars("AAPL.US", "day", NOW)
    spy_bars = make_benchmark_bars("SPY.US", NOW)
    assert len(spy_bars) >= 900  # 基准合成日线已扩至 ~1,000 根

    frame = enrich(bars, "day", NOW, rules, US)
    spy_frame = enrich(spy_bars, "day", NOW, rules, US)
    panel = rolling_academic_panel(frame, spy_frame)
    single = compute_academic_factors(frame, spy_frame)

    last = panel.iloc[-1]
    assert bool(last["factors_available"]) is True
    for key in (
        "yang_zhang_hv10_pct",
        "yang_zhang_hv20_pct",
        "yang_zhang_hv60_pct",
        "vol_accel_ratio",
        "high_52w_ratio",
        "residual_mom_z",
        "info_discreteness",
        "overnight_20d_pct",
        "intraday_20d_pct",
        "max5_21d_pct",
        "realized_skew_60d",
    ):
        assert last[key] == single[key], f"学术因子 {key} 末行不一致: {last[key]} vs {single[key]}"
    assert str(last["id_label"]) == str(single["id_label"] or "")
    assert bool(last["vol_regime_shift"]) is bool(single["vol_regime_shift"])
    assert bool(last["lottery_overheated"]) is bool(single["lottery_overheated"])

    # 尾部篡改不变量测试
    cut = 480
    m_frame = enrich(_perturb_bars(bars, cut, "spike_10x"), "day", NOW, rules, US)
    m_spy = enrich(_perturb_bars(spy_bars, cut, "crash_90pct"), "day", NOW, rules, US)
    m_panel = rolling_academic_panel(m_frame, m_spy)
    for col in ("yang_zhang_hv60_pct", "residual_mom_z", "info_discreteness", "max5_21d_pct", "tug_of_war_warning"):
        _assert_series_equal_prefix(panel[col], m_panel[col], cut, f"academic.{col}")


def test_rolling_macro_regime_release_time_and_prefix_invariance():
    """rolling_macro_regime 严格按发布时刻截断且尾部篡改零泄露。"""
    rules = RuleSettings()
    spy_bars = make_benchmark_bars("SPY.US", NOW)
    spy_frame = enrich(spy_bars, "day", NOW, rules, US)
    fred = demo_fred_bundle(NOW)

    dates = pd.to_datetime(spy_frame["timestamp"], utc=True).dt.tz_convert(US.timezone).dt.strftime("%Y-%m-%d").tolist()
    cut = 420
    full_m = rolling_macro_regime(fred, {"SPY.US": spy_frame}, dates)

    # 篡改截断点之后的 FRED 观测值与 SPY 行情
    cut_date = dates[cut]
    mut_fred = copy.deepcopy(fred)
    for sid, pairs in mut_fred["series"].items():
        mut_fred["series"][sid] = [
            [d, v * 5.0 if d >= cut_date else v] for d, v in pairs
        ]
    mut_spy = enrich(_perturb_bars(spy_bars, cut, "crash_90pct"), "day", NOW, rules, US)
    mut_m = rolling_macro_regime(mut_fred, {"SPY.US": mut_spy}, dates[:cut])

    for col in ("macro_available", "quadrant_code", "red_count", "vix_term_inverted", "macro_headwind_flag", "macro_exposure_multiplier"):
        _assert_series_equal_prefix(full_m[col], mut_m[col], cut, f"macro.{col}")


@pytest.fixture(scope="module")
def _prefix_invariance_bundles():
    """模块级预计算 1 组完整 + 6 组破坏性篡改数据（2 截断点 × 3 篡改模式），避免 9 套策略重复计算 63 次相同前置面板。"""
    rules = RuleSettings()
    bars = make_bars("TSLA.US", "day", NOW)
    spy_bars = make_benchmark_bars("SPY.US", NOW)
    fred = demo_fred_bundle(NOW)

    full_frame = enrich(bars, "day", NOW, rules, US)
    full_spy = enrich(spy_bars, "day", NOW, rules, US)
    prep_full = prepare_symbol_data("TSLA.US", full_frame, spy_frame=full_spy, need_academic=True)
    assert prep_full is not None

    def _to_macro_map(m_df: pd.DataFrame) -> dict[str, dict]:
        return {
            str(r["date"]): {
                "macro_available": bool(r["macro_available"]),
                "quadrant_code": str(r["quadrant_code"]),
                "red_count": int(r["red_count"]),
                "macro_headwind_flag": bool(r["macro_headwind_flag"]),
                "macro_exposure_multiplier": float(r["macro_exposure_multiplier"]),
            }
            for _, r in m_df.iterrows()
        }

    macro_map = _to_macro_map(rolling_macro_regime(fred, {"SPY.US": full_spy}, prep_full.dates))

    perturbed: list[tuple[int, str, object, dict[str, dict]]] = []
    for cut in (360, 640):
        cut_date = prep_full.dates[cut]
        for mode in ("truncate", "spike_10x", "crash_90pct"):
            m_bars = _perturb_bars(bars, cut, mode)
            m_spy_bars = _perturb_bars(spy_bars, cut, mode)
            m_frame = enrich(m_bars, "day", NOW, rules, US)
            m_spy = enrich(m_spy_bars, "day", NOW, rules, US)
            prep_m = prepare_symbol_data("TSLA.US", m_frame, spy_frame=m_spy, need_academic=True)
            assert prep_m is not None

            mut_fred = copy.deepcopy(fred)
            for sid, pairs in mut_fred["series"].items():
                mut_fred["series"][sid] = [[d, v * 4.0 if d >= cut_date else v] for d, v in pairs]
            mm_map = _to_macro_map(rolling_macro_regime(mut_fred, {"SPY.US": m_spy}, prep_m.dates))
            perturbed.append((cut, mode, prep_m, mm_map))

    return prep_full, macro_map, perturbed


@pytest.mark.parametrize("strategy_id", [item["id"] for item in STRATEGY_CATALOG])
def test_all_strategies_prefix_invariance_zero_lookahead(strategy_id: str, _prefix_invariance_bundles):
    """最高红线门禁：全部 6+1+2 套策略 + 全开 7 项学术宏观增强，尾部删除/暴涨10x/暴跌90% 100% 比特一致。"""
    prep_full, macro_map, perturbed = _prefix_invariance_bundles
    all_overlays = BacktestOverlayOptions(
        residual_mom_positive=True,
        avoid_fip_jump=True,
        avoid_max5_lottery=True,
        avoid_tug_of_war=True,
        vol_target_sizing=True,
        atr_trailing_stop=True,
        macro_headwind_defense=True,
    )

    res_full = run_single_asset_strategy(
        prep_full, strategy_id, cost_bps=10.0, overlays=all_overlays, macro_by_date=macro_map
    )
    assert res_full["available"] is True

    for cut, mode, prep_m, mm_map in perturbed:
        cut_date = prep_full.dates[cut]
        res_m = run_single_asset_strategy(
            prep_m, strategy_id, cost_bps=10.0, overlays=all_overlays, macro_by_date=mm_map
        )
        assert res_m["available"] is True
        # [0 : cut] 的每日收盘净值与持仓 100% 比特级一致
        assert np.array_equal(res_full["equity"][:cut], res_m["equity"][:cut]), (
            f"策略 {strategy_id}({mode}, cut={cut}) 净值出现未来数据泄露"
        )
        assert np.array_equal(res_full["positions"][:cut], res_m["positions"][:cut]), (
            f"策略 {strategy_id}({mode}, cut={cut}) 仓位出现未来数据泄露"
        )
        # 在截断点之前已平仓的交易记录必须完全一致
        t_full = [tr for tr in res_full["trades"] if tr["exit_date"] < cut_date]
        t_m = [tr for tr in res_m["trades"] if tr["exit_date"] < cut_date]
        assert t_full == t_m, f"策略 {strategy_id}({mode}, cut={cut}) 历史成交记录发生篡改"


def test_buy_and_hold_accounting_identity_and_overnight_gap_stop():
    """验证买入持有会计恒等式、现金留存与隔夜跳空穿透止损按真实 T+1 开盘价成交。"""
    rules = RuleSettings()
    bars = make_bars("MSFT.US", "day", NOW)
    frame = enrich(bars, "day", NOW, rules, US)
    prep = prepare_symbol_data("MSFT.US", frame, need_academic=False)
    assert prep is not None

    # 1) 0 成本下 buy_and_hold 期末净值精确等于 close[-1] / open[1]
    res0 = run_single_asset_strategy(prep, "buy_and_hold", cost_bps=0.0)
    expected_nav = float(prep.frame["close"].iloc[-1]) / float(prep.frame["open"].iloc[1])
    assert math.isclose(float(res0["equity"][-1]), expected_nav, rel_tol=1e-10, abs_tol=1e-10)

    # 2) 自定义权重总和 0.60 -> 40% 现金留存会计恒等式
    req_cash = BacktestRequest(
        strategy_id="buy_and_hold",
        items=[StrategyPortfolioItem(symbol="MSFT.US", weight=0.60)],
        weight_mode="custom",
        rebalance="none",
        cost_bps=0.0,
    )
    bt_cash = run_backtest(req_cash, {"MSFT.US": frame})
    assert bt_cash["available"] is True
    assert bt_cash["cash_reserve_pct"] == 40.0
    expected_port = 0.40 + 0.60 * expected_nav
    assert math.isclose(bt_cash["equity_curve"][-1]["strategy"], round(expected_port, 4), abs_tol=1e-4)

    # 3) 隔夜暴跌跳空穿年线止损：必须按真实 T+1 开盘价成交，绝不能按收盘价或均线价成交
    gap_bars = copy.deepcopy(bars[:320])
    # 制造稳定上升后在 idx=260 跌破 MA200，紧接着 idx=261 大幅低开 -20%
    for i in range(250):
        px = 100.0 + i * 0.25
        gap_bars[i].update(open=px, high=px * 1.01, low=px * 0.99, close=px)
    # idx=250..259 平稳在 160
    for i in range(250, 260):
        gap_bars[i].update(open=160.0, high=161.0, low=159.0, close=160.0)
    # idx=260 收盘跌破 MA200 (约 137) 至 125
    gap_bars[260].update(open=158.0, high=158.5, low=124.0, close=125.0)
    # idx=261 隔夜暴跌低开至 98.0（远低于 125 与 MA200），盘中反抽至 105
    gap_bars[261].update(open=98.0, high=106.0, low=97.0, close=105.0)
    for i in range(262, len(gap_bars)):
        gap_bars[i].update(open=105.0, high=106.0, low=104.0, close=105.0)

    gap_frame = enrich(gap_bars, "day", NOW, rules, US)
    prep_gap = prepare_symbol_data("MSFT.US", gap_frame, need_academic=False)
    assert prep_gap is not None
    res_gap = run_single_asset_strategy(prep_gap, "ma200_trend", cost_bps=0.0)
    assert len(res_gap["trades"]) >= 1
    first_exit = res_gap["trades"][0]
    assert first_exit["exit_price"] == 98.0  # 严格按 T+1 真实低开价 98.0 成交，诚实承担跳空损耗


def test_portfolio_rebalance_inv_vol_prefix_invariance_and_compare():
    """多股组合（波动率倒数配权 + 月度再平衡）零未来函数校验与多方案同屏 PK 对比。"""
    rules = RuleSettings()
    b1 = make_bars("NVDA.US", "day", NOW)
    b2 = make_bars("AAPL.US", "day", NOW)
    spy_b = make_benchmark_bars("SPY.US", NOW)
    ief_b = make_benchmark_bars("IEF.US", NOW)

    f1 = enrich(b1, "day", NOW, rules, US)
    f2 = enrich(b2, "day", NOW, rules, US)
    f_spy = enrich(spy_b, "day", NOW, rules, US)
    f_ief = enrich(ief_b, "day", NOW, rules, US)

    req = BacktestRequest(
        name="双龙波浪+防守",
        strategy_id="wave_pullback",
        items=[
            StrategyPortfolioItem(symbol="NVDA.US", weight=0.5, strategy_id="wave_pullback"),
            StrategyPortfolioItem(symbol="AAPL.US", weight=0.5, strategy_id="ma200_trend"),
        ],
        weight_mode="inv_vol",
        rebalance="monthly",
        cost_bps=10.0,
        benchmark="60_40",
        compute_robustness=True,
    )
    full_res = run_backtest(
        req,
        {"NVDA.US": f1, "AAPL.US": f2},
        benchmark_frames={"SPY.US": f_spy, "IEF.US": f_ief},
    )
    assert full_res["available"] is True
    assert full_res["split_diagnosis"]["available"] is True
    assert len(full_res["monthly_matrix"]) >= 2
    assert len(full_res["robustness"]) == 3
    assert full_res["replay"] is not None
    assert len(full_res["replay"]["bars"]) == full_res["trading_days"]

    # 尾部篡改不变量测试：截断点前组合净值 100% 一致
    cut = 500
    f1_m = enrich(_perturb_bars(b1, cut, "crash_90pct"), "day", NOW, rules, US)
    f2_m = enrich(_perturb_bars(b2, cut, "spike_10x"), "day", NOW, rules, US)
    mut_res = run_backtest(
        req.model_copy(update={"compute_robustness": False}),
        {"NVDA.US": f1_m, "AAPL.US": f2_m},
        benchmark_frames={"SPY.US": f_spy, "IEF.US": f_ief},
    )
    full_navs = [pt["strategy"] for pt in full_res["equity_curve"][:cut]]
    mut_navs = [pt["strategy"] for pt in mut_res["equity_curve"][:cut]]
    assert full_navs == mut_navs

    # 多方案同屏对比
    cmp = compare_backtests(
        [
            req.model_copy(update={"name": "方案A·波浪"}),
            BacktestRequest(
                name="方案B·年线",
                strategy_id="ma200_trend",
                items=[StrategyPortfolioItem(symbol="NVDA.US"), StrategyPortfolioItem(symbol="AAPL.US")],
            ),
        ],
        {"NVDA.US": f1, "AAPL.US": f2},
        benchmark_frames={"SPY.US": f_spy, "IEF.US": f_ief},
    )
    assert cmp["available"] is True
    assert len(cmp["series"]) == 2


def test_backtest_api_portfolios_isolation_cache_clear_and_lan_boundary(tmp_path):
    """验证回测 API、模拟组合与实盘隔离、缓存清理不碰实盘、LAN 403 与标准化 AI 复核契约。"""
    app = create_app(tmp_path, background=False, lan=True)
    with TestClient(app) as client:
        assert client.get("/api/bootstrap").status_code == 200
        before_allocs = client.get("/api/dashboard").json()["stocks"]
        before_symbols = {s["symbol"] for s in before_allocs}

        # 1) 策略目录
        cat = client.get("/api/backtest/strategies")
        assert cat.status_code == 200
        cat_data = cat.json()
        ids = [item["id"] for item in cat_data["strategies"]]
        assert len(ids) == len(set(ids))
        assert set(ids) == {item["id"] for item in STRATEGY_CATALOG}
        assert len(ids) == 10
        assert "cross_section_rotation" in ids
        assert "custom_script" not in ids
        assert len(cat_data["overlays"]) == 7

        # 2) 创建/更新/读取/删除模拟策略组合（绝不污染实盘自选）
        created = client.post(
            "/api/strategy-portfolios",
            json={
                "name": "核心科技波段组合",
                "description": "测试组合",
                "default_strategy_id": "wave_pullback",
                "weight_mode": "equal",
                "rebalance": "monthly",
                "items": [{"symbol": "NVDA", "weight": 0.5}, {"symbol": "AVGO", "weight": 0.5}],
            },
        )
        assert created.status_code == 200
        pid = created.json()["portfolio"]["id"]
        assert pid
        assert created.json()["portfolio"]["items"][1]["symbol"] == "AVGO.US"

        # 3) 运行含自定义未缓存代码 AVGO.US 与学术/宏观增强层的回测
        bt = client.post(
            "/api/backtest",
            json={
                "portfolio_id": pid,
                "benchmark": "QQQ.US",
                "cost_bps": 10.0,
                "overlays": {"vol_target_sizing": True, "macro_headwind_defense": True},
            },
        )
        assert bt.status_code == 200
        bt_data = bt.json()
        assert bt_data["available"] is True
        assert bt_data["headline"]["total_return_pct"] is not None
        assert len(bt_data["marginal_overlays"]) == 2
        assert bt_data["macro_vintage_note"]
        # 验证实盘自选池绝对未受 AVGO.US 污染
        after_symbols = {s["symbol"] for s in client.get("/api/dashboard").json()["stocks"]}
        assert after_symbols == before_symbols
        assert "AVGO.US" not in after_symbols

        # 4) 回测临时缓存统计与一键清理（绝不触碰实盘/演示看盘缓存）
        cache_before = client.get("/api/cache/backtest").json()
        assert cache_before["total_rows"] > 0
        cleared = client.post("/api/cache/backtest/clear").json()
        assert cleared["ok"] is True
        assert cleared["deleted_rows"] > 0
        assert client.get("/api/cache/backtest").json()["total_rows"] == 0
        # 清理后主看盘依然正常有数据
        assert len(client.get("/api/dashboard").json()["stocks"]) == len(before_allocs)

        # 5) 删除模拟组合
        deleted = client.delete(f"/api/strategy-portfolios/{pid}")
        assert deleted.status_code == 200
        assert client.get("/api/strategy-portfolios").json()["portfolios"] == []

        # 6) LAN 只读边界：策略组合与回测接口对私有局域网客户端默认返回 403
        lan_headers = {"host": "192.168.1.20:8765"}
        assert client.get("/api/strategy-portfolios", headers=lan_headers).status_code == 403
        assert client.post("/api/backtest", headers=lan_headers, json={"items": [{"symbol": "NVDA.US"}]}).status_code == 403
        assert client.post("/api/cache/backtest/clear", headers=lan_headers).status_code == 403


def test_ai_review_position_agnostic_and_strict_schema():
    """验证 AI 复核去模拟仓位干扰、标准紧凑 Schema 与旧记录向后兼容。"""
    schema = AnalysisResult.strict_output_schema()
    assert schema["additionalProperties"] is False
    for field in ("stance_tag", "conclusion", "action", "key_levels", "evidence", "risks", "confirmation_conditions", "data_as_of"):
        assert field in schema["required"]

    # 旧版缺少 stance_tag / key_levels 的历史记录依然无损反序列化
    legacy = AnalysisResult.model_validate(
        {
            "conclusion": "趋势偏强，等回踩再评估。",
            "action": "observe",
            "evidence": ["[趋势] 站稳 MA200"],
            "risks": ["波动偏高"],
            "confirmation_conditions": ["回踩买区企稳"],
            "data_as_of": "2026-11-19T21:00:00Z",
        }
    )
    assert legacy.stance_tag == ""
    assert legacy.key_levels == []

    snap = safe_snapshot(
        {
            "symbol": "NVDA.US",
            "name": "英伟达",
            "broker_quantity": 500,
            "long_quantity": 500,
            "weight_percent": 35.0,
            "watch_only": False,
            "sleeves": ["long"],
            "long_plan": {"status": "ok", "watch_only": False, "close": 140.0, "stop": 126.0},
            "summaries": {},
        },
        "live",
    )
    assert snap["position_agnostic"] is True
    assert "position_weight_percent" not in snap
    assert "long_position_assigned" not in snap
    assert "watch_only" not in snap["long_plan"]
    # OpenAI Structured Outputs strict schema 不应残留 "default" 键
    for prop in schema["properties"].values():
        assert "default" not in prop


def test_audit_regressions_spy_gap_cross_market_rebal_cost_scale_and_sortino():
    """针对独立代码审计发现的 5 项深水边界补充永久回归门禁。"""
    rules = RuleSettings()
    bars_us = make_bars("NVDA.US", "day", NOW)
    bars_hk = make_bars("00700.HK", "day", NOW)
    spy_bars = make_benchmark_bars("SPY.US", NOW)

    frame_us = enrich(bars_us, "day", NOW, rules, US)
    spy_frame = enrich(spy_bars, "day", NOW, rules, US)

    # 1) SPY 未来注入 NaN 断档行，不得反向改写截断点之前的 residual_mom_z
    panel_base = rolling_academic_panel(frame_us, spy_frame)
    spy_corrupt = spy_frame.copy()
    cut_spy = len(spy_corrupt) - 30
    spy_corrupt.iloc[cut_spy, spy_corrupt.columns.get_loc("close")] = np.nan
    panel_corrupt = rolling_academic_panel(frame_us, spy_corrupt)
    check_len = len(frame_us) - 40
    _assert_series_equal_prefix(panel_base["residual_mom_z"], panel_corrupt["residual_mom_z"], check_len, "spy_future_gap")

    # 2) 跨市场（US + HK）月度再平衡：单边节假日休市日绝不把休市标的权重清零
    from signaldesk.markets import HK

    frame_hk = enrich(bars_hk, "day", NOW, rules, HK)
    req_xm = BacktestRequest(
        strategy_id="buy_and_hold",
        items=[
            StrategyPortfolioItem(symbol="NVDA.US", weight=0.5),
            StrategyPortfolioItem(symbol="00700.HK", weight=0.5),
        ],
        weight_mode="equal",
        rebalance="monthly",
        cost_bps=10.0,
    )
    bt_xm = run_backtest(req_xm, {"NVDA.US": frame_us, "00700.HK": frame_hk})
    assert bt_xm["available"] is True
    # 期末两市场权重都应健康维持在 35%~65% 附近，绝不会被单边休市清零
    w_map = {it["symbol"]: it["weight_pct"] for it in bt_xm["items"]}
    assert 30.0 <= (w_map["NVDA.US"] or 0.0) <= 70.0
    assert 30.0 <= (w_map["00700.HK"] or 0.0) <= 70.0

    # 3) 部分仓位持仓期间隔夜跳空不得每日虚增换手；cost_drag_pct 不得被净值倍数放大
    prep = prepare_symbol_data("NVDA.US", frame_us, spy_frame=spy_frame, need_academic=True)
    assert prep is not None
    res_bh_cost = run_single_asset_strategy(prep, "buy_and_hold", cost_bps=10.0)
    # buy_and_hold 全程仅建仓 1 次，单边 10bps 成本损耗严格等于 0.10%（而非被净值放大）
    assert int(np.sum(res_bh_cost["turnover"] > 1e-6)) == 1
    assert math.isclose(float(np.sum(res_bh_cost["cost_drag"])) * 100.0, 0.10, abs_tol=1e-6)

    # 4) Sortino 下行波动率以全样本 T 为分母，恒满足 downside_vol_pct <= ann_vol_pct（常规非极端情形）
    req_low_exp = BacktestRequest(
        strategy_id="rsi_bb_pullback",
        items=[StrategyPortfolioItem(symbol="NVDA.US", weight=1.0)],
        cost_bps=10.0,
    )
    bt_low = run_backtest(req_low_exp, {"NVDA.US": frame_us})
    assert bt_low["available"] is True
    ann_v = bt_low["metrics"]["ann_vol_pct"]
    dn_v = bt_low["metrics"]["downside_vol_pct"]
    if ann_v is not None and dn_v is not None:
        assert dn_v <= ann_v + 0.5


def test_custom_date_range_slicing_prewarm_causality_and_validation():
    """验证自定义回测时间区间：前置指标预热不中断、available 起止边界透传、零未来泄露与非法日期拦截。"""
    from pydantic import ValidationError

    rules = RuleSettings()
    bars = make_bars("NVDA.US", "day", NOW)
    spy_bars = make_benchmark_bars("SPY.US", NOW)
    frame = enrich(bars, "day", NOW, rules, US)
    spy_frame = enrich(spy_bars, "day", NOW, rules, US)

    # 1) 非法日期与起止倒置必须被 Pydantic 拦截
    with pytest.raises(ValidationError):
        BacktestRequest(
            strategy_id="ma200_trend",
            items=[StrategyPortfolioItem(symbol="NVDA.US", weight=1.0)],
            start_date="2026-06-01",
            end_date="2026-01-01",
        )
    with pytest.raises(ValidationError):
        BacktestRequest(
            strategy_id="ma200_trend",
            items=[StrategyPortfolioItem(symbol="NVDA.US", weight=1.0)],
            start_date="not-a-date",
        )

    # 2) 截取 1 年窗口（2025-11-01 ~ 2026-10-30）：MA200 保持预热且返回完整 available 边界
    req_sub = BacktestRequest(
        strategy_id="ma200_trend",
        items=[StrategyPortfolioItem(symbol="NVDA.US", weight=1.0)],
        start_date="2025-11-01",
        end_date="2026-10-30",
        cost_bps=10.0,
    )
    res_sub = run_backtest(req_sub, {"NVDA.US": frame}, benchmark_frames={"SPY.US": spy_frame})
    assert res_sub["available"] is True
    assert res_sub["start_date"] >= "2025-11-01"
    assert res_sub["end_date"] <= "2026-10-30"
    assert res_sub["available_start_date"] < res_sub["start_date"]
    assert res_sub["available_end_date"] > res_sub["end_date"]
    assert res_sub["date_adjusted_note"] is None
    assert 200 <= res_sub["trading_days"] <= 265

    # 3) 破坏性零未来函数校验：篡改 end_date 之后的未来 K 线，区间内曲线与收益 100% 比特一致
    cut_idx = next(
        i for i, b in enumerate(bars) if str(b["timestamp"])[:10] > "2026-10-30"
    )
    mut_frame = enrich(_perturb_bars(bars, cut_idx, "crash_90pct"), "day", NOW, rules, US)
    res_mut = run_backtest(req_sub, {"NVDA.US": mut_frame}, benchmark_frames={"SPY.US": spy_frame})
    assert res_mut["available"] is True
    assert res_mut["equity_curve"] == res_sub["equity_curve"]
    assert res_mut["headline"] == res_sub["headline"]

    # 4) 请求起点远早于标的最早可用日线时，自动对齐并给出清晰可读提示
    req_early = BacktestRequest(
        strategy_id="buy_and_hold",
        items=[StrategyPortfolioItem(symbol="NVDA.US", weight=1.0)],
        start_date="2015-01-01",
        end_date="2026-10-30",
    )
    res_early = run_backtest(req_early, {"NVDA.US": frame}, benchmark_frames={"SPY.US": spy_frame})
    assert res_early["available"] is True
    assert res_early["start_date"] == res_early["available_start_date"]
    assert res_early["date_adjusted_note"] is not None
    assert "自动对齐起点" in res_early["date_adjusted_note"]


