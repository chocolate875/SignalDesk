"""自定义脚本 DSL、波浪/宏观/拆股/预热修复与多起点多周期回测矩阵全量单测与集成测试。"""

from __future__ import annotations

import copy
from datetime import datetime, time, timezone
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from signaldesk.app import create_app
from signaldesk.backtest import (
    prepare_symbol_data,
    run_backtest,
    run_horizon_matrix,
    run_single_asset_strategy,
)
from signaldesk.calendar import NY
from signaldesk.demo import make_bars, make_benchmark_bars
from signaldesk.factors import compute_academic_factors, rolling_academic_panel
from signaldesk.history_sources import detect_unadjusted_split_gaps
from signaldesk.indicators import enrich, summarize
from signaldesk.macro import (
    MACRO_BENCHMARK_SYMBOLS,
    compute_macro_regime,
    demo_fred_bundle,
    rolling_macro_regime,
)
from signaldesk.markets import US
from signaldesk.models import (
    BacktestOverlayOptions,
    BacktestRequest,
    CustomScriptConfig,
    HorizonMatrixRequest,
    RuleSettings,
    StrategyPortfolioItem,
)
from signaldesk.strategy_dsl import (
    ScriptValidationError,
    compile_expression,
    eval_vector_boolean,
    validate_script_bundle,
)
from signaldesk.wave_trend import compute_wave_trend, rolling_wave_trend_signals

NOW = datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)


def _perturb_bars(bars: list[dict], cut: int, mode: str) -> list[dict]:
    out = copy.deepcopy(bars)
    for i in range(cut, len(out)):
        b = out[i]
        mult = 8.0 if mode == "spike" else 0.12
        for k in ("open", "high", "low", "close"):
            b[k] = round(float(b[k]) * mult, 6)
        b["volume"] = int(float(b.get("volume", 1000)) * 4)
    return out


# ---------------------------------------------------------------------------
# 1. DSL AST 安全边界与零 eval 白名单校验
# ---------------------------------------------------------------------------
def test_dsl_security_rejects_unsafe_expressions():
    bad_cases = [
        "__import__('os').system('echo hi')",
        "eval('1+1')",
        "close.real > 0",
        "close[0] > 0",
        "prev(close, -1) > 0",
        "prev(close, 0) > 0",
        "sma(close, 300) > 0",
        "unknown_factor > 1",
        "lambda x: x",
        "[x for x in close]",
        "close > " + " + ".join(["1"] * 180),
        "x" * 605,
    ]
    for expr in bad_cases:
        with pytest.raises(ScriptValidationError):
            compile_expression(expr, allow_position=True)

    # 买入条件严禁引用持仓动态变量
    with pytest.raises(ScriptValidationError):
        validate_script_bundle("hold_days > 3", "close < ma50")

    # 合法脚本精确识别所需引擎
    info = validate_script_bundle(
        "channel_pos_pct <= 30 and high_52w_ratio >= 0.80 and macro_available and not macro_headwind",
        "channel_pos_pct >= 70 or hold_days >= 30",
        "unrealized_pnl_pct <= -10",
    )
    assert info["valid"] is True
    assert info["needs_wave"] is True
    assert info["needs_academic"] is True
    assert info["needs_macro"] is True
    assert info["needs_levels"] is False


# ---------------------------------------------------------------------------
# 2. 内置策略 vs 自定义脚本严格等价（最大净值差 <= 1e-12）
# ---------------------------------------------------------------------------
def test_builtin_vs_dsl_exact_parity():
    rules = RuleSettings()
    frame = enrich(make_bars("AAPL.US", "day", NOW), "day", NOW, rules, US)
    prep = prepare_symbol_data("AAPL.US", frame, need_wave=False, need_levels=False, need_academic=False)
    assert prep is not None

    cases = [
        ("ma200_trend", {"use_golden_cross": False}, "close > ma200", "close < ma200"),
        ("ma200_trend", {"use_golden_cross": True}, "ma50 > ma200", "ma50 < ma200"),
        ("macd_cross", {}, "macd > macd_signal", "macd < macd_signal"),
        (
            "donchian_20_10",
            {"entry_window": 20, "exit_window": 10},
            "close > prev(highest(high, 20), 1)",
            "close < prev(lowest(low, 10), 1)",
        ),
    ]
    for sid, params, buy_e, sell_e in cases:
        r_builtin = run_single_asset_strategy(prep, sid, params=params, cost_bps=10.0)
        r_dsl = run_single_asset_strategy(
            prep,
            "custom_script",
            custom_script=CustomScriptConfig(buy_expr=buy_e, sell_expr=sell_e),
            cost_bps=10.0,
        )
        assert r_builtin["available"] and r_dsl["available"]
        np.testing.assert_allclose(r_builtin["equity"], r_dsl["equity"], rtol=0.0, atol=1e-12)
        assert len(r_builtin["trades"]) == len(r_dsl["trades"])


# ---------------------------------------------------------------------------
# 3. 波浪未确认拐点回归测试（只取最后 4 个已确认拐点投票，保留未确认点绘图）
# ---------------------------------------------------------------------------
def test_wave_trend_confirmed_only_voting_matches_rolling():
    rules = RuleSettings()
    bars = make_bars("NVDA.US", "day", NOW)
    frame = enrich(bars, "day", NOW, rules, US)
    roll = rolling_wave_trend_signals(frame, market=US)

    # 抽查 12 个历史截面，确保 compute_wave_trend 与 rolling_wave_trend_signals 方向 100% 一致
    for idx in range(280, len(frame), 60):
        sub = frame.iloc[: idx + 1]
        ts = sub["timestamp"].iloc[-1].to_pydatetime()
        summ = summarize(sub, "day", "regular", ts, rules, demo=True, market=US)
        live = compute_wave_trend(sub, summ, US)
        assert live["trend"]["direction"] == roll["trend_direction"].iloc[idx]

    # 显式构造 4 个已确认高/低拐点 + 1 个反向未确认尾部拐点，验证未确认点保留在 swings 中但不干扰趋势投票
    from signaldesk import wave_trend as wt_mod

    sub = frame.iloc[:600]
    ts = sub["timestamp"].iloc[-1].to_pydatetime()
    summ = summarize(sub, "day", "regular", ts, rules, demo=True, market=US)
    confirmed_only = [
        {"idx": 100, "date": "2023-05-01", "price": 50.0, "kind": "L", "structure": "HL", "confirmed": True},
        {"idx": 200, "date": "2023-09-20", "price": 65.0, "kind": "H", "structure": "HH", "confirmed": True},
        {"idx": 300, "date": "2024-02-12", "price": 58.0, "kind": "L", "structure": "HL", "confirmed": True},
        {"idx": 450, "date": "2024-09-16", "price": 78.0, "kind": "H", "structure": "HH", "confirmed": True},
    ]
    fake_unconfirmed = {
        "idx": 595,
        "date": "2025-04-10",
        "price": 70.0,
        "kind": "L",
        "structure": "LL",
        "confirmed": False,
    }
    with patch.object(wt_mod, "_causal_swings", return_value=[*confirmed_only, fake_unconfirmed]):
        with_unconf = compute_wave_trend(sub, summ, US)
    with patch.object(wt_mod, "_causal_swings", return_value=confirmed_only):
        without_unconf = compute_wave_trend(sub, summ, US)

    assert with_unconf["trend"]["direction"] == without_unconf["trend"]["direction"]
    assert len(with_unconf["wave"]["pivots"]) == 5
    assert any(not s["confirmed"] for s in with_unconf["wave"]["pivots"])


# ---------------------------------------------------------------------------
# 4. 宏观看板 vs 滚动口径一致性 + 缺数不视为风险解除
# ---------------------------------------------------------------------------
def test_macro_dashboard_vs_rolling_parity_and_missing_data_honesty():
    rules = RuleSettings()
    fred = demo_fred_bundle(NOW)
    bm_frames = {
        sym: enrich(make_benchmark_bars(sym, NOW), "day", NOW, rules, US)
        for sym in MACRO_BENCHMARK_SYMBOLS
    }
    spy_dates = (
        pd.to_datetime(bm_frames["SPY.US"]["timestamp"], utc=True)
        .dt.tz_convert(NY)
        .dt.strftime("%Y-%m-%d")
        .tolist()
    )
    roll_df = rolling_macro_regime(fred, bm_frames, spy_dates, cutoff_time=time(16, 0)).set_index("date")

    # 抽查 8 个不同月份月末截面，要求红灯数与四象限完全一致
    sample_dates = spy_dates[320::80]
    assert len(sample_dates) >= 5
    for d_str in sample_dates:
        d_obj = datetime.fromisoformat(d_str).date()
        cutoff = datetime.combine(d_obj, time(16, 0), tzinfo=NY)
        sub_bm = {k: f[f["timestamp"] <= cutoff] for k, f in bm_frames.items()}
        dash = compute_macro_regime(fred, None, sub_bm, cutoff, demo=True)
        assert dash["risk_gauge"]["red_count"] == int(roll_df.at[d_str, "red_count"])
        assert dash["quadrant"]["code"] == str(roll_df.at[d_str, "quadrant_code"])

    # 缺数场景：绝不能将缺失宏观误判为「常规风险水位」或 DSL 中的 `not macro_headwind == True`
    empty_dash = compute_macro_regime(None, None, None, NOW, demo=False)
    assert empty_dash["risk_gauge"]["unavailable_count"] == 6
    assert len(empty_dash["risk_gauge"]["missing_pillars"]) == 6
    assert empty_dash["risk_gauge"]["label"] != "常规风险水位"

    empty_roll = rolling_macro_regime(None, None, spy_dates[-10:])
    assert not bool(empty_roll["macro_available"].any())
    assert empty_roll["macro_exposure_multiplier"].isna().all()

    # DSL 在宏观缺失时 `not macro_headwind` 必须返回 False（缺数不等于风险解除）
    nan_env = {
        "macro_available": np.zeros(5, dtype=bool),
        "macro_headwind": np.full(5, np.nan, dtype=float),
        "macro_red_count": np.full(5, np.nan, dtype=float),
    }
    assert not bool(eval_vector_boolean(compile_expression("not macro_headwind"), nan_env, 5).any())
    assert not bool(eval_vector_boolean(compile_expression("macro_headwind"), nan_env, 5).any())
    assert not bool(eval_vector_boolean(compile_expression("macro_red_count < 2"), nan_env, 5).any())


# ---------------------------------------------------------------------------
# 5. 未复权拆股断点检测（捕获 2:1 拆股断点，绝不误判连续序列或盘中暴跌）
# ---------------------------------------------------------------------------
def test_unadjusted_split_gap_detection_and_no_false_positives():
    bars = make_bars("AAPL.US", "day", NOW)
    # 1) 正常连续前复权序列零误报
    assert detect_unadjusted_split_gaps(bars, US) == []

    # 2) 构造 2:1 未复权拆股断点（第 400 根起价格减半，盘中平静，模拟 2025-12-05 XLK/XLY/XLU/XLB）
    split_bars = copy.deepcopy(bars)
    for i in range(400, len(split_bars)):
        for k in ("open", "high", "low", "close"):
            split_bars[i][k] = round(float(split_bars[i][k]) * 0.5, 4)
    gaps = detect_unadjusted_split_gaps(split_bars, US)
    assert len(gaps) == 1
    assert gaps[0]["index"] == 400
    assert abs(gaps[0]["expected_ratio"] - 0.5) < 1e-6

    # 3) 构造剧烈盘中崩盘（隔夜腰斩但盘中暴涨 20%），不应误判为纯净拆股台阶
    crash_bars = copy.deepcopy(bars)
    b = crash_bars[400]
    prev_c = float(crash_bars[399]["close"])
    b["open"] = round(prev_c * 0.50, 4)
    b["low"] = round(prev_c * 0.48, 4)
    b["close"] = round(prev_c * 0.62, 4)
    b["high"] = round(prev_c * 0.64, 4)
    assert detect_unadjusted_split_gaps(crash_bars, US) == []


# ---------------------------------------------------------------------------
# 6. 满 252 日预热与 SPY 自身残差缺失显式提示
# ---------------------------------------------------------------------------
def test_high_52w_full_252_warmup_and_spy_self_residual_note():
    rules = RuleSettings()
    bars = make_bars("MSFT.US", "day", NOW)
    short_frame = enrich(bars[:200], "day", NOW, rules, US)
    full_frame = enrich(bars[:320], "day", NOW, rules, US)

    # 不足 252 根必须诚实返回 None / NaN，绝不使用短窗口或填零
    short_fac = compute_academic_factors(short_frame)
    assert short_fac["high_52w_ratio"] is None
    short_panel = rolling_academic_panel(short_frame)
    assert short_panel["high_52w_ratio"].isna().all()

    # 满 252 根之后才开始输出有效值（前 251 行为 NaN，第 252 行起有效）
    full_panel = rolling_academic_panel(full_frame)
    assert full_panel["high_52w_ratio"].iloc[:251].isna().all()
    assert full_panel["high_52w_ratio"].iloc[251:].notna().all()
    assert full_panel["high_52w_ratio"].iloc[-1] == compute_academic_factors(full_frame)["high_52w_ratio"]

    # SPY 相对自身残差动量缺失且 run_backtest 给出明确说明
    spy_frame = enrich(make_benchmark_bars("SPY.US", NOW), "day", NOW, rules, US)
    spy_fac = compute_academic_factors(spy_frame, spy_frame)
    assert spy_fac["residual_mom_z"] is None
    req = BacktestRequest(
        strategy_id="custom_script",
        items=[StrategyPortfolioItem(symbol="SPY.US", weight=1.0)],
        custom_script=CustomScriptConfig(
            buy_expr="residual_mom_z > 0",
            sell_expr="close < ma50",
        ),
        overlays=BacktestOverlayOptions(residual_mom_positive=True),
        compute_marginal_overlays=False,
    )
    res = run_backtest(req, {"SPY.US": spy_frame}, benchmark_frames={"SPY.US": spy_frame})
    assert res["available"] is True
    assert any("SPY.US" in note and "residual_mom_z" in note for note in res.get("data_notes", []))
    assert res["headline"]["trade_count"] == 0


# ---------------------------------------------------------------------------
# 7. 多起点多周期回测引擎：零前视、单格等价、滚动/不重叠、未入场与数据不足口径
# ---------------------------------------------------------------------------
def test_horizon_matrix_equivalence_zero_lookahead_and_missing_states():
    rules = RuleSettings()
    aapl_bars = make_bars("AAPL.US", "day", NOW)
    msft_bars = make_bars("MSFT.US", "day", NOW)
    frames = {
        "AAPL.US": enrich(aapl_bars, "day", NOW, rules, US),
        "MSFT.US": enrich(msft_bars, "day", NOW, rules, US),
    }
    cfg = CustomScriptConfig(buy_expr="channel_pos_pct <= 30", sell_expr="channel_pos_pct >= 70")

    req_roll = HorizonMatrixRequest(
        symbols=["AAPL.US", "MSFT.US"],
        strategy_id="custom_script",
        custom_script=cfg,
        horizon_months=12,
        window_mode="rolling",
        cost_bps=10.0,
    )
    res_roll = run_horizon_matrix(req_roll, frames)
    assert res_roll["available"] is True
    summary = res_roll["summary"]
    assert summary["symbol_count"] == 2
    assert summary["month_count"] >= 6
    assert summary["comparable_count"] + summary["missing_count"] == summary["total_cells"]
    assert "滚动" in res_roll["overlapping_warning"]

    # 逐格对齐单次 run_single_asset_strategy
    aapl_prep = prepare_symbol_data("AAPL.US", frames["AAPL.US"], need_wave=True, need_levels=False, need_academic=False)
    assert aapl_prep is not None
    first_cell = next(c for c in res_roll["rows"][0]["cells"] if c["status"] != "missing")
    rs = run_single_asset_strategy(
        aapl_prep,
        "custom_script",
        custom_script=cfg,
        cost_bps=10.0,
        start_date=first_cell["start_date"],
        end_date=first_cell["end_date"],
    )
    rb = run_single_asset_strategy(
        aapl_prep,
        "buy_and_hold",
        cost_bps=10.0,
        start_date=first_cell["start_date"],
        end_date=first_cell["end_date"],
    )
    assert abs(round((rs["equity"][-1] - 1.0) * 100.0, 2) - first_cell["strategy_return_pct"]) <= 1e-9
    assert abs(round((rb["equity"][-1] - 1.0) * 100.0, 2) - first_cell["hold_return_pct"]) <= 1e-9

    # 不重叠窗口数严格少于滚动窗口
    res_disj = run_horizon_matrix(req_roll.model_copy(update={"window_mode": "disjoint"}), frames)
    assert res_disj["available"] is True
    assert res_disj["summary"]["month_count"] < res_roll["summary"]["month_count"]

    # 零未来泄露检验：篡改首窗结束日之后的全部未来行情，首窗结果必须完全不变
    cut_idx = aapl_prep.dates.index(first_cell["end_date"]) + 1
    mut_aapl = enrich(_perturb_bars(aapl_bars, cut_idx, "spike"), "day", NOW, rules, US)
    res_mut = run_horizon_matrix(req_roll, {"AAPL.US": mut_aapl, "MSFT.US": frames["MSFT.US"]})
    mut_first = next(
        c for c in res_mut["rows"][0]["cells"] if c["start_month"] == first_cell["start_month"]
    )
    assert mut_first["strategy_return_pct"] == first_cell["strategy_return_pct"]
    assert mut_first["hold_return_pct"] == first_cell["hold_return_pct"]
    assert mut_first["status"] == first_cell["status"]

    # 永不入场脚本：计入 comparable_count 分母且 dual_pass == 0
    never_req = HorizonMatrixRequest(
        symbols=["AAPL.US"],
        strategy_id="custom_script",
        custom_script=CustomScriptConfig(buy_expr="close < 0", sell_expr="close > 0"),
        horizon_months=12,
        window_mode="disjoint",
        cost_bps=10.0,
    )
    res_never = run_horizon_matrix(never_req, frames)
    assert res_never["available"] is True
    assert res_never["summary"]["comparable_count"] > 0
    assert res_never["summary"]["no_entry_count"] == res_never["summary"]["comparable_count"]
    assert res_never["summary"]["dual_pass_count"] == 0

    # 预热不足（强行指定早于第 252 根的起点）：对应格标为 missing 并排除分母
    early_req = HorizonMatrixRequest(
        symbols=["AAPL.US"],
        strategy_id="custom_script",
        custom_script=cfg,
        horizon_months=6,
        window_mode="disjoint",
        start_date=aapl_prep.dates[10],
        min_warmup_bars=252,
    )
    res_early = run_horizon_matrix(early_req, frames)
    assert res_early["available"] is True
    assert res_early["summary"]["missing_count"] >= 1
    first_early_cell = res_early["rows"][0]["cells"][0]
    assert first_early_cell["status"] == "missing"
    assert "预热不足" in (first_early_cell["missing_reason"] or "")


# ---------------------------------------------------------------------------
# 8. API 端到端测试：脚本校验、多起点矩阵缓存、组合生效期预留字段、LAN 403 门禁
# ---------------------------------------------------------------------------
def test_api_script_validation_horizon_matrix_and_lan_403(tmp_path):
    app = create_app(directory=tmp_path, background=False)

    with TestClient(app) as client:
        assert client.get("/api/bootstrap").status_code == 200

        # 1) 策略目录包含开放因子字典、函数字典与 4 项低参数独立基础规则
        cat = client.get("/api/backtest/strategies").json()
        assert len(cat["factors"]) >= 60
        assert len(cat["functions"]) >= 12
        elem_ids = {ex["id"] for ex in cat["script_examples"] if ex.get("tier") == "elementary"}
        assert {"elem_channel", "elem_peak", "elem_swing", "elem_vol"}.issubset(elem_ids)

        # 2) 脚本语法校验接口（合法通过、非法安全拦截）
        ok_resp = client.post(
            "/api/backtest/validate-script",
            json={"buy_expr": "channel_pos_pct <= 30", "sell_expr": "channel_pos_pct >= 70", "stop_expr": ""},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["valid"] is True

        bad_resp = client.post(
            "/api/backtest/validate-script",
            json={"buy_expr": "__import__('os')", "sell_expr": "close < ma50", "stop_expr": ""},
        )
        assert bad_resp.status_code == 200
        assert bad_resp.json()["valid"] is False

        # 3) 多起点回测矩阵 API + 本地缓存复用
        hm_payload = {
            "symbols": ["NVDA.US", "AAPL.US"],
            "strategy_id": "custom_script",
            "custom_script": {"buy_expr": "channel_pos_pct <= 30", "sell_expr": "channel_pos_pct >= 70", "stop_expr": ""},
            "horizon_months": 12,
            "window_mode": "rolling",
            "cost_bps": 10.0,
        }
        hm1 = client.post("/api/backtest/horizons", json=hm_payload)
        assert hm1.status_code == 200
        d1 = hm1.json()
        assert d1["available"] is True
        assert d1["cached"] is False
        assert d1["summary"]["symbol_count"] == 2

        hm2 = client.post("/api/backtest/horizons", json=hm_payload)
        assert hm2.status_code == 200
        assert hm2.json()["cached"] is True

        # 4) 模拟组合层保存/读取预留的生效日期、策略版本与自定义脚本字段
        pf_resp = client.post(
            "/api/strategy-portfolios",
            json={
                "name": "通道基础组合草稿",
                "description": "前瞻生效草稿",
                "default_strategy_id": "custom_script",
                "weight_mode": "equal",
                "rebalance": "none",
                "custom_script": {
                    "buy_expr": "channel_pos_pct <= 30",
                    "sell_expr": "channel_pos_pct >= 70",
                    "stop_expr": "",
                },
                "items": [
                    {
                        "symbol": "NVDA.US",
                        "weight": 0.5,
                        "strategy_id": "custom_script",
                        "strategy_version": "elem-channel-v1",
                        "effective_start_date": "2026-12-16",
                    },
                    {"symbol": "AAPL.US", "weight": 0.5, "strategy_id": None},
                ],
            },
        )
        assert pf_resp.status_code == 200
        saved_pf = pf_resp.json()["portfolio"]
        assert saved_pf["custom_script"]["buy_expr"] == "channel_pos_pct <= 30"
        assert saved_pf["items"][0]["effective_start_date"] == "2026-12-16"
        assert saved_pf["items"][0]["strategy_version"] == "elem-channel-v1"

    # 5) 局域网只读客户端访问脚本校验与多起点接口必须返回 403
    app_lan = create_app(directory=tmp_path, background=False, lan=True)
    with TestClient(app_lan, client=("192.168.1.88", 50000), base_url="http://192.168.1.88:8765") as lan_client:
        r1 = lan_client.post(
            "/api/backtest/validate-script",
            json={"buy_expr": "close > ma200", "sell_expr": "close < ma200"},
        )
        r2 = lan_client.post("/api/backtest/horizons", json={"symbols": ["NVDA.US"]})
        assert r1.status_code == 403
        assert r2.status_code == 403


# ---------------------------------------------------------------------------
# 9. 本机 Agent 策略工作台操控接口、页面联动状态与 LAN 403 门禁
# ---------------------------------------------------------------------------
def test_workbench_agent_control_api_sync_and_lan_403(tmp_path):
    app = create_app(directory=tmp_path, background=False)

    with TestClient(app) as client:
        assert client.get("/api/bootstrap").status_code == 200
        before_portfolio = app.state.monitor.store.get("portfolio:demo")

        # 1) 能力描述与初始状态
        schema_resp = client.get("/api/backtest/workbench/schema")
        assert schema_resp.status_code == 200
        schema = schema_resp.json()
        assert schema["endpoint"] == "/api/backtest/workbench/action"
        assert schema["state_endpoint"] == "/api/backtest/workbench"
        action_names = {item["action"] for item in schema["actions"]}
        assert "run_backtest" in action_names
        assert "run_horizons" in action_names
        assert schema["factor_count"] >= 60
        assert schema["function_count"] >= 12

        init_state = client.get("/api/backtest/workbench").json()
        assert init_state["revision"] == 0
        assert init_state["actions"] == []

        # 2) 配置 + 脚本校验（合法与非法）
        r_cfg = client.post(
            "/api/backtest/workbench/action",
            json={
                "action": "configure",
                "actor": "Antigravity",
                "note": "准备通道脚本参数",
                "symbols": ["NVDA.US", "MSFT.US"],
                "custom_script": {
                    "buy_expr": "channel_pos_pct <= 30",
                    "sell_expr": "channel_pos_pct >= 70",
                    "stop_expr": "",
                },
            },
        )
        assert r_cfg.status_code == 200
        assert r_cfg.json()["ok"] is True
        assert r_cfg.json()["revision"] == 1

        r_val_ok = client.post(
            "/api/backtest/workbench/action",
            json={"action": "validate_script", "actor": "Antigravity"},
        )
        assert r_val_ok.status_code == 200
        assert r_val_ok.json()["ok"] is True
        assert r_val_ok.json()["result"]["valid"] is True

        r_val_bad = client.post(
            "/api/backtest/workbench/action",
            json={
                "action": "validate_script",
                "actor": "Antigravity",
                "custom_script": {
                    "buy_expr": "__import__('os').system('echo hi')",
                    "sell_expr": "close < ma50",
                    "stop_expr": "",
                },
            },
        )
        assert r_val_bad.status_code == 200
        assert r_val_bad.json()["ok"] is False
        assert r_val_bad.json()["action_record"]["status"] == "error"

        # 3) 执行单次回测并检查 /api/dashboard 携带轻量 workbench_meta
        r_bt = client.post(
            "/api/backtest/workbench/action",
            json={
                "action": "run_backtest",
                "actor": "Codex",
                "note": "回测 NVDA 波浪回踩",
                "symbols": ["NVDA.US"],
                "strategy_id": "wave_pullback",
                "active_tab": "replay",
            },
        )
        assert r_bt.status_code == 200
        bt_payload = r_bt.json()
        assert bt_payload["ok"] is True
        assert bt_payload["result"]["available"] is True
        assert bt_payload["workbench_meta"]["last_actor"] == "Codex"
        assert bt_payload["workbench_meta"]["active_tab"] == "replay"
        assert bt_payload["workbench_meta"]["navigate_requested"] is True

        dash = client.get("/api/dashboard").json()
        assert dash["workbench_meta"]["revision"] == bt_payload["revision"]
        assert dash["workbench_meta"]["last_action"] == "run_backtest"

        # 4) 执行多起点回测矩阵（自动切至 horizons 页签）
        r_hm = client.post(
            "/api/backtest/workbench/action",
            json={
                "action": "run_horizons",
                "actor": "Antigravity",
                "symbols": ["NVDA.US", "AAPL.US"],
                "strategy_id": "custom_script",
                "custom_script": {
                    "buy_expr": "channel_pos_pct <= 30",
                    "sell_expr": "channel_pos_pct >= 70",
                    "stop_expr": "",
                },
                "horizon_months": 12,
                "horizon_window_mode": "rolling",
            },
        )
        assert r_hm.status_code == 200
        hm_payload = r_hm.json()
        assert hm_payload["ok"] is True
        assert hm_payload["result"]["available"] is True
        assert hm_payload["workbench_meta"]["active_tab"] == "horizons"

        # 5) 多方案 PK（连续加入 2 套自动对比并切到 compare）+ 清空 PK
        r_pk1 = client.post(
            "/api/backtest/workbench/action",
            json={"action": "add_to_compare", "name": "通道脚本", "symbols": ["NVDA.US"]},
        )
        assert r_pk1.status_code == 200
        assert r_pk1.json()["ok"] is True

        r_pk2 = client.post(
            "/api/backtest/workbench/action",
            json={
                "action": "add_to_compare",
                "name": "均线趋势",
                "symbols": ["NVDA.US"],
                "strategy_id": "ma200_trend",
            },
        )
        assert r_pk2.status_code == 200
        assert r_pk2.json()["ok"] is True
        assert r_pk2.json()["result"]["available"] is True
        assert r_pk2.json()["workbench_meta"]["active_tab"] == "compare"

        # 6) 切换视图 + 保存/加载模拟组合（零污染实盘/演示自选）+ 清空日志
        r_save = client.post(
            "/api/backtest/workbench/action",
            json={"action": "save_portfolio", "name": "Agent 验证组合"},
        )
        assert r_save.status_code == 200
        saved_id = r_save.json()["result"]["portfolio"]["id"]
        assert saved_id

        r_load = client.post(
            "/api/backtest/workbench/action",
            json={"action": "load_portfolio", "portfolio_id": saved_id},
        )
        assert r_load.status_code == 200
        assert r_load.json()["ok"] is True

        r_tab = client.post(
            "/api/backtest/workbench/action",
            json={"action": "switch_tab", "active_tab": "report"},
        )
        assert r_tab.status_code == 200
        assert r_tab.json()["workbench_meta"]["active_tab"] == "report"

        r_clear_pk = client.post(
            "/api/backtest/workbench/action",
            json={"action": "clear_compare"},
        )
        assert r_clear_pk.status_code == 200

        wb_full = client.get("/api/backtest/workbench").json()
        assert wb_full["last_backtest"]["available"] is True
        assert wb_full["last_horizons"]["available"] is True
        assert len(wb_full["actions"]) >= 9
        assert app.state.monitor.store.get("portfolio:demo") == before_portfolio

        r_clr = client.post("/api/backtest/workbench/clear-log")
        assert r_clr.status_code == 200
        assert client.get("/api/backtest/workbench").json()["actions"] == []

    # 7) LAN 严格门禁：4 个工作台端点全部 403，且 _for_lan 剥离 workbench_meta
    app_lan = create_app(directory=tmp_path, background=False, lan=True)
    host = "http://192.168.1.88:8765"
    headers = {"Origin": host}
    with TestClient(app_lan) as local_client:
        assert local_client.get("/api/bootstrap").status_code == 200
        pair_code = local_client.post("/api/lan/pair-code").json()["pair"]["code"]

        lan_client = TestClient(app_lan, client=("192.168.1.88", 50000), base_url=host)
        assert lan_client.get("/api/backtest/workbench").status_code == 403
        assert lan_client.get("/api/backtest/workbench/schema").status_code == 403
        assert (
            lan_client.post(
                "/api/backtest/workbench/action",
                json={"action": "switch_tab", "active_tab": "curve"},
                headers=headers,
            ).status_code
            == 403
        )
        assert lan_client.post("/api/backtest/workbench/clear-log", headers=headers).status_code == 403

        # 配对后访问 /api/dashboard 也不得泄漏 workbench_meta
        assert (
            lan_client.post(
                "/api/lan/pair",
                json={"code": pair_code, "device_name": "TestPhone"},
                headers=headers,
            ).status_code
            == 200
        )
        lan_dash = lan_client.get("/api/dashboard").json()
        assert "workbench_meta" not in lan_dash

