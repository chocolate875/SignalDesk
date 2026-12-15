from datetime import datetime, timezone

import numpy as np
import pytest

from signaldesk.demo import DEMO_NAMES, DEMO_PLANS, make_bars, yield_curve
from signaldesk.forecast import TIER_ORDER, compute_forecast, compute_volume_profile
from signaldesk.indicators import enrich, summarize
from signaldesk.markets import market_for
from signaldesk.models import RuleSettings
from signaldesk.research import research_context


def _sample_valuation(symbol: str, now: datetime, pe_ttm: float = 28.0) -> dict:
    return {
        "symbol": symbol,
        "pe_ttm": pe_ttm,
        "pb": 5.2,
        "dividend_yield_pct": 1.2,
        "market_cap": 1_000_000_000.0,
        "fetched_at": now.isoformat(),
    }


def _build_context(bars: list[dict], symbol: str = "NVDA.US", pe_ttm: float = 28.0, stop: float | None = None):
    now = datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc)
    rules = RuleSettings()
    frame = enrich(bars, "day", now, rules)
    summary = summarize(frame, "day", "regular", now, rules, demo=True)
    last_close = datetime.fromisoformat(bars[-1]["timestamp"])
    research = research_context(_sample_valuation(symbol, now, pe_ttm=pe_ttm), yield_curve(last_close), now, demo=True)
    close = float(frame.iloc[-1]["close"])
    long_plan = {"close": close, "stop": stop, "target": None}
    return now, frame, summary, research, long_plan


def test_forecast_monotonic_and_all_demo_scenarios():
    now = datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc)
    rules = RuleSettings()
    for symbol, _, _, _, _, _ in DEMO_NAMES:
        bars = make_bars(symbol, "day", now)
        venue = market_for(symbol)
        frame = enrich(bars, "day", now, rules, venue)
        summary = summarize(frame, "day", "regular", now, rules, demo=True, market=venue)
        last_ts = datetime.fromisoformat(bars[-1]["timestamp"])
        research = research_context(_sample_valuation(symbol, now, pe_ttm=26.0), yield_curve(last_ts), now, demo=True)
        close = float(frame.iloc[-1]["close"])
        plan = DEMO_PLANS.get(symbol, {})
        forecast = compute_forecast(frame, summary, research, {"close": close, "stop": plan.get("stop"), "target": plan.get("target")})

        levels = forecast["levels"]
        rating = forecast["rating"]
        assert levels["available"] is True
        assert rating["available"] is True
        assert (
            0
            < levels["stop_loss"]
            < levels["buy_low"]
            < levels["buy_high"]
            <= close
            < levels["sell_low"]
            < levels["sell_high"]
        ), f"Monotonic check failed for {symbol}: {levels} close={close}"
        assert levels["buy_low"] <= levels["ideal_buy"] <= levels["buy_high"]
        assert 0 < levels["defense_level"] < close < levels["breakout_level"]
        assert levels["defense_anchor"] and levels["breakout_anchor"]
        vp = forecast["volume_profile"]
        assert vp["available"] is True
        assert vp["val"] <= vp["poc"] <= vp["vah"]
        assert vp["profit_ratio_pct"] + vp["overhead_supply_pct"] == pytest.approx(100.0, abs=0.2)
        assert len(vp["bins"]) == 28
        assert levels["risk_reward_ratio"] > 0
        assert levels["entry_risk_reward_ratio"] > 0
        assert 1 <= rating["stars"] <= 5
        assert rating["code"] in TIER_ORDER
        assert abs(sum(f["weight"] for f in rating["factors"]) - 1.0) <= 0.01


def test_forecast_causal_no_future_leakage():
    now = datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc)
    rules = RuleSettings()
    bars = make_bars("NVDA.US", "day", now)
    cutoff = 360

    frame_full = enrich(bars, "day", now, rules)
    prefix_frame_from_full = frame_full.iloc[:cutoff].copy()
    last_prefix_ts = datetime.fromisoformat(bars[cutoff - 1]["timestamp"])
    research_prefix = research_context(_sample_valuation("NVDA.US", now), yield_curve(last_prefix_ts), now, demo=True)
    summary_from_full = summarize(prefix_frame_from_full, "day", "regular", now, rules, demo=True)
    close_cutoff = float(prefix_frame_from_full.iloc[-1]["close"])
    fc_from_full = compute_forecast(prefix_frame_from_full, summary_from_full, research_prefix, {"close": close_cutoff})

    # Alter future bars aggressively and verify prefix forecast is bit-for-bit identical.
    mutated = [dict(b) for b in bars[:cutoff]]
    future_extra = [dict(b, close=b["close"] * 3.0, high=b["high"] * 3.0, low=b["low"] * 3.0) for b in bars[cutoff:]]
    assert len(future_extra) > 0
    frame_prefix = enrich(mutated, "day", now, rules)
    summary_prefix = summarize(frame_prefix, "day", "regular", now, rules, demo=True)
    fc_prefix = compute_forecast(frame_prefix, summary_prefix, research_prefix, {"close": close_cutoff})

    assert fc_from_full == fc_prefix


def test_forecast_low_price_tiny_price_and_high_volatility_downtrend():
    now = datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc)
    base_bars = make_bars("TSLA.US", "day", now)

    # Low price (~$0.50) must still keep strict monotonic separation and positive stop.
    scale_50c = 0.50 / base_bars[-1]["close"]
    low_price_bars = [
        {
            **b,
            "open": b["open"] * scale_50c,
            "high": b["high"] * scale_50c,
            "low": b["low"] * scale_50c,
            "close": b["close"] * scale_50c,
        }
        for b in base_bars
    ]
    _, frame_lp, summary_lp, research_lp, plan_lp = _build_context(low_price_bars, "LOWP.US")
    fc_lp = compute_forecast(frame_lp, summary_lp, research_lp, plan_lp)
    lv = fc_lp["levels"]
    assert lv["available"] is True
    assert 0 < lv["stop_loss"] < lv["buy_low"] < lv["buy_high"] <= plan_lp["close"] < lv["sell_low"] < lv["sell_high"]

    # Sub-$0.05 tick edge must honestly report unavailable rather than collapsing levels.
    scale_micro = 0.03 / base_bars[-1]["close"]
    micro_bars = [
        {
            **b,
            "open": b["open"] * scale_micro,
            "high": b["high"] * scale_micro,
            "low": b["low"] * scale_micro,
            "close": b["close"] * scale_micro,
        }
        for b in base_bars
    ]
    _, frame_micro, summary_micro, research_micro, plan_micro = _build_context(micro_bars, "TINY.US")
    fc_micro = compute_forecast(frame_micro, summary_micro, research_micro, plan_micro)
    assert fc_micro["levels"]["available"] is False
    assert fc_micro["rating"]["code"] == "unavailable"

    # High-volatility downtrend scenario.
    rng = np.random.default_rng(999)
    hv_bars = []
    px = 200.0
    for b in base_bars:
        px = max(5.0, px * float(np.exp(-0.004 + rng.normal(0, 0.035))))
        hv_bars.append({**b, "open": px * 1.01, "high": px * 1.045, "low": px * 0.955, "close": px})
    _, frame_hv, summary_hv, research_hv, plan_hv = _build_context(hv_bars, "VOL.US")
    fc_hv = compute_forecast(frame_hv, summary_hv, research_hv, plan_hv)
    hv_lv = fc_hv["levels"]
    assert hv_lv["available"] is True
    assert 0 < hv_lv["stop_loss"] < hv_lv["buy_low"] < hv_lv["buy_high"] <= plan_hv["close"] < hv_lv["sell_low"] < hv_lv["sell_high"]


def test_forecast_honest_unavailable_fallback():
    now = datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc)
    bars = make_bars("NVDA.US", "day", now)
    _, frame, summary, research, plan = _build_context(bars)

    assert compute_forecast(None, summary, research, plan)["rating"]["code"] == "unavailable"
    assert compute_forecast(frame.tail(45), summary, research, plan)["levels"]["available"] is False
    assert compute_forecast(frame, {**summary, "valid": False}, research, plan)["rating"]["available"] is False

    # Recent NaN bar breaking contiguous tail leaves < 60 contiguous valid bars.
    broken = frame.copy()
    broken.loc[broken.index[-25], "close"] = float("nan")
    assert compute_forecast(broken, summary, research, plan)["levels"]["available"] is False


def test_forecast_rating_guardrails_and_missing_valuation():
    now = datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc)
    bars = make_bars("NVDA.US", "day", now)
    _, frame, summary, research, plan = _build_context(bars, "NVDA.US", pe_ttm=22.0)

    # Force high score baseline to verify guardrails actually cap rating tiers.
    bullish_summary = {**summary, "score": 92.0, "state": "strong", "dimensions": {**summary["dimensions"], "trend": 85.0}}

    # 1) Breached personal stop caps tier <= reduce.
    fc_stop = compute_forecast(frame, bullish_summary, research, {**plan, "stop": plan["close"] + 5.0})
    assert fc_stop["rating"]["code"] in ("reduce", "sell")
    assert any("失效价" in g for g in fc_stop["rating"]["guardrails"])

    # 2) Fresh negative PE caps tier <= hold.
    neg_research = research_context(_sample_valuation("NVDA.US", now, pe_ttm=-15.0), research["curve"], now, demo=True)
    fc_neg = compute_forecast(frame, bullish_summary, neg_research, plan)
    assert TIER_ORDER.index(fc_neg["rating"]["code"]) <= TIER_ORDER.index("hold")
    assert any("市盈率为负" in g for g in fc_neg["rating"]["guardrails"])

    # 3) Weak trend (< 25) caps tier <= hold.
    weak_summary = {
        **bullish_summary,
        "state": "weak",
        "dimensions": {**bullish_summary["dimensions"], "trend": 15.0},
    }
    fc_weak = compute_forecast(frame, weak_summary, research, plan)
    assert TIER_ORDER.index(fc_weak["rating"]["code"]) <= TIER_ORDER.index("hold")
    assert any("空头弱势" in g for g in fc_weak["rating"]["guardrails"])

    # 4) Missing/expired valuation normalizes remaining factor weights cleanly to 1.0.
    stale_research = research_context({}, {}, now, demo=True)
    fc_no_val = compute_forecast(frame, bullish_summary, stale_research, plan)
    val_factor = next(f for f in fc_no_val["rating"]["factors"] if f["key"] == "valuation")
    assert val_factor["score"] is None and val_factor["weight"] == 0.0
    assert abs(sum(f["weight"] for f in fc_no_val["rating"]["factors"]) - 1.0) <= 0.01


def test_volume_profile_detects_chip_clusters_and_honest_fallback():
    now = datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc)
    base = make_bars("NVDA.US", "day", now)[-126:]
    # 构造两个清晰筹码密集带：前期在 $100 放巨量堆积支撑峰，中期在 $130 放巨量堆积压力峰，当前收在 $114
    synthetic = []
    for i, bar in enumerate(base):
        if i < 45:
            px, vol = 100.0 + (i % 5) * 0.6, 80_000_000
        elif i < 95:
            px, vol = 130.0 - (i % 5) * 0.6, 85_000_000
        else:
            px, vol = 114.0 + ((i - 95) % 4 - 1.5) * 0.4, 8_000_000
        synthetic.append(
            {
                **bar,
                "open": px - 0.5,
                "high": px + 1.2,
                "low": px - 1.2,
                "close": px,
                "volume": vol,
                "turnover": float(vol * px),
            }
        )
    frame = enrich(synthetic, "day", now, RuleSettings())
    vp = compute_volume_profile(frame, atr=2.5, window=126, num_bins=28)
    assert vp["available"] is True
    assert vp["support_hvn"] is not None and 97.0 <= vp["support_hvn"] <= 106.0
    assert vp["resistance_hvn"] is not None and 124.0 <= vp["resistance_hvn"] <= 133.0
    assert 20.0 <= vp["profit_ratio_pct"] <= 80.0
    assert any(b["is_poc"] for b in vp["bins"])

    # 无成交量时必须诚实降级为 available=False
    zero_vol = frame.copy()
    zero_vol["volume"] = 0.0
    assert compute_volume_profile(zero_vol)["available"] is False
    assert compute_volume_profile(frame.tail(20))["available"] is False


def test_unprofitable_tiered_valuation_and_growth_switch():
    from signaldesk.security import safe_snapshot

    now = datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc)
    bars = make_bars("NVDA.US", "day", now)
    _, frame, summary, research, plan = _build_context(bars, "NVDA.US", pe_ttm=25.0)
    strong_summary = {
        **summary,
        "score": 90.0,
        "state": "strong",
        "dimensions": {**summary["dimensions"], "trend": 84.0, "momentum": 82.0},
    }
    calm_factors = {
        "available": True,
        "high_52w_ratio": 0.92,
        "yang_zhang_hv60_pct": 38.0,
        "residual_mom_z": 1.15,
        "lottery_overheated": False,
        "avg_dollar_vol_20d": 120_000_000.0,
    }

    # 1) 大市值、强趋势、非负净资产的未盈利成长股：默认封顶 hold
    growth_val = {
        "symbol": "GROW.US",
        "pe_ttm": -32.0,
        "pb": 8.5,
        "dividend_yield_pct": 0.0,
        "market_cap": 25_000_000_000.0,
        "fetched_at": now.isoformat(),
    }
    growth_research = research_context(growth_val, research["curve"], now, demo=True)
    fc_default = compute_forecast(
        frame,
        strong_summary,
        growth_research,
        plan,
        factors=calm_factors,
        allow_unprofitable_growth_buy=False,
    )
    lp_default = fc_default["rating"]["loss_profile"]
    assert lp_default["is_unprofitable"] is True
    assert lp_default["tier"] == "growth_observing"
    assert lp_default["label"] == "未盈利·趋势观察"
    assert TIER_ORDER.index(fc_default["rating"]["code"]) <= TIER_ORDER.index("hold")
    assert any("市盈率为负" in g for g in fc_default["rating"]["guardrails"])
    val_factor = next(f for f in fc_default["rating"]["factors"] if f["key"] == "valuation")
    assert val_factor["weight"] < 0.20

    # 2) 开启进阶开关 allow_unprofitable_growth_buy：最高开放至 buy，永不 strong_buy
    fc_growth_buy = compute_forecast(
        frame,
        strong_summary,
        growth_research,
        plan,
        factors=calm_factors,
        allow_unprofitable_growth_buy=True,
    )
    assert fc_growth_buy["rating"]["code"] == "buy"
    assert fc_growth_buy["rating"]["code"] != "strong_buy"
    assert any("永不" in g or "强烈买入" in g for g in fc_growth_buy["rating"]["guardrails"])

    # 3) 困境亏损股（负净资产 + 小市值）：即使开启进阶开关也不得放宽，且严重困境封顶 <= reduce
    distressed_val = {
        "symbol": "DIST.US",
        "pe_ttm": -8.0,
        "pb": -1.5,
        "dividend_yield_pct": 0.0,
        "market_cap": 300_000_000.0,
        "fetched_at": now.isoformat(),
    }
    distressed_research = research_context(distressed_val, research["curve"], now, demo=True)
    fc_distressed = compute_forecast(
        frame,
        strong_summary,
        distressed_research,
        plan,
        factors={**calm_factors, "avg_dollar_vol_20d": 1_200_000.0, "high_52w_ratio": 0.48},
        allow_unprofitable_growth_buy=True,
    )
    lp_dist = fc_distressed["rating"]["loss_profile"]
    assert lp_dist["tier"] == "distressed"
    assert lp_dist["label"] == "困境亏损警示"
    assert lp_dist["severe"] is True
    assert TIER_ORDER.index(fc_distressed["rating"]["code"]) <= TIER_ORDER.index("reduce")

    # 4) 白名单脱敏快照透传 loss_profile 且不泄露隐私
    snap = safe_snapshot(
        {
            "symbol": "GROW.US",
            "name": "Growth Co",
            "broker_quantity": 500,
            "cost_price": 42.0,
            "market": {"code": "US", "name": "美股"},
            "forecast": fc_default,
        },
        "demo",
    )
    assert snap["forecast"]["rating"]["loss_profile"]["tier"] == "growth_observing"
    assert "broker_quantity" not in snap and "cost_price" not in snap


def test_cooling_off_guardrail_for_atr_shock_vol_shift_and_liquidity_crunch():
    from signaldesk.agent_bridge import build_analysis_prompt
    from signaldesk.security import safe_snapshot

    now = datetime(2026, 11, 19, 22, 0, tzinfo=timezone.utc)
    bars = make_bars("NVDA.US", "day", now)
    _, frame, summary, research, plan = _build_context(bars, "NVDA.US", pe_ttm=22.0)
    strong_summary = {
        **summary,
        "score": 88.0,
        "state": "strong",
        "dimensions": {**summary["dimensions"], "trend": 85.0, "momentum": 84.0},
    }
    calm_factors = {
        "available": True,
        "yang_zhang_hv10_pct": 28.0,
        "yang_zhang_hv60_pct": 30.0,
        "vol_accel_ratio": 0.93,
        "vol_regime_shift": False,
        "ret_5d_pct": 2.4,
        "high_52w_ratio": 0.94,
        "residual_mom_z": 1.1,
    }

    # 基线：无极端冲击时正常给出买入类评级
    fc_base = compute_forecast(frame, strong_summary, research, plan, factors=calm_factors)
    assert fc_base["rating"]["cooling_off"]["active"] is False
    assert TIER_ORDER.index(fc_base["rating"]["code"]) >= TIER_ORDER.index("buy")

    # 1) 宏观触发全面流动性挤兑：冷静期封顶 hold，但区分 macro_only vs stock_shock，绝不篡改客观 score 与买卖价位
    crunch_macro = {"risk_gauge": {"red_count": 4}, "cross_asset": {"shock": {"code": "liquidity_crunch"}}}
    fc_crunch = compute_forecast(frame, strong_summary, research, plan, factors=calm_factors, macro=crunch_macro)
    assert fc_crunch["rating"]["cooling_off"]["active"] is True
    assert fc_crunch["rating"]["cooling_off"]["stock_shock"] is False
    assert fc_crunch["rating"]["cooling_off"]["macro_only"] is True
    assert fc_crunch["rating"]["cooling_off"]["macro_shock_code"] == "liquidity_crunch"
    assert TIER_ORDER.index(fc_crunch["rating"]["code"]) <= TIER_ORDER.index("hold")
    assert fc_crunch["rating"]["score"] == fc_base["rating"]["score"]
    assert fc_crunch["levels"]["buy_low"] == fc_base["levels"]["buy_low"]

    # 2) 短长波动率跃升切换 + 近 5 日急跌 <= -4%：触发个股级冷静期封顶 hold
    shift_factors = {**calm_factors, "vol_accel_ratio": 1.85, "vol_regime_shift": True, "ret_5d_pct": -6.2}
    fc_shift = compute_forecast(frame, strong_summary, research, plan, factors=shift_factors)
    assert fc_shift["rating"]["cooling_off"]["active"] is True
    assert fc_shift["rating"]["cooling_off"]["stock_shock"] is True
    assert fc_shift["rating"]["cooling_off"]["macro_only"] is False
    assert TIER_ORDER.index(fc_shift["rating"]["code"]) <= TIER_ORDER.index("hold")
    assert any("HV10/HV60" in g for g in fc_shift["rating"]["guardrails"])

    # 3) 近 3 日单日暴跌 >= 3.0×ATR14 且尚未反包：触发个股级防接飞刀冷静期封顶 hold
    shock_bars = [dict(b) for b in bars]
    atr_est = float(frame["atr"].iloc[-2])
    prev_c = float(shock_bars[-2]["close"])
    crash_c = round(max(1.0, prev_c - 3.6 * atr_est), 2)
    shock_bars[-1] = {
        **shock_bars[-1],
        "open": round(prev_c * 0.99, 2),
        "high": round(prev_c * 0.995, 2),
        "low": round(crash_c * 0.99, 2),
        "close": crash_c,
    }
    shock_frame = enrich(shock_bars, "day", now, RuleSettings())
    shock_plan = {**plan, "close": crash_c}
    fc_atr = compute_forecast(shock_frame, {**strong_summary, "close": crash_c}, research, shock_plan, factors=calm_factors)
    assert fc_atr["rating"]["cooling_off"]["active"] is True
    assert fc_atr["rating"]["cooling_off"]["stock_shock"] is True
    assert fc_atr["rating"]["cooling_off"]["macro_only"] is False
    assert (fc_atr["rating"]["cooling_off"]["max_drop_atr_3d"] or 0.0) >= 3.0
    assert TIER_ORDER.index(fc_atr["rating"]["code"]) <= TIER_ORDER.index("hold")

    # 3.5) 左栏行动标签分层：仅宏观挤兑红灯不把全列表覆盖为「巨震冷静」，仅强趋势观察股转「暂缓低吸」；个股自身巨震才标「巨震冷静」
    from signaldesk.models import Allocation
    from signaldesk.service import Monitor

    watch_alloc = Allocation(symbol="NVDA.US", name="英伟达", watch_only=True)
    watch_plan = {**plan, "watch_only": True, "in_long": False}
    v_macro_strong = Monitor._build_verdict(watch_alloc, {**strong_summary, "risks": []}, research, watch_plan, factors=calm_factors, forecast=fc_crunch)
    v_macro_weak = Monitor._build_verdict(watch_alloc, {**strong_summary, "state": "weak", "risks": []}, research, watch_plan, factors=calm_factors, forecast=fc_crunch)
    v_macro_neutral = Monitor._build_verdict(watch_alloc, {**strong_summary, "state": "neutral", "risks": []}, research, watch_plan, factors=calm_factors, forecast=fc_crunch)
    v_stock_shock = Monitor._build_verdict(watch_alloc, {**strong_summary, "state": "weak", "risks": []}, research, watch_plan, factors=shift_factors, forecast=fc_shift)
    assert v_macro_strong["action"] == "暂缓低吸"
    assert v_macro_weak["action"] == "弱势观望"
    assert v_macro_neutral["action"] == "震荡观望"
    assert v_stock_shock["action"] == "巨震冷静"

    # 4) 白名单脱敏透传与 Agent 事件归因提示词校验
    snap = safe_snapshot(
        {
            "symbol": "NVDA.US",
            "name": "英伟达",
            "broker_quantity": 200,
            "cost_price": 120.5,
            "market": {"code": "US", "name": "美股"},
            "academic_factors": shift_factors,
            "forecast": fc_crunch,
        },
        "live",
        macro={
            "available": True,
            "vix_term": {"ratio": 1.08, "inverted": True, "label": "倒挂·近月恐慌"},
            "cross_asset": {"available": True, "shock": {"code": "liquidity_crunch", "label": "全面流动性挤兑"}},
        },
    )
    assert snap["forecast"]["rating"]["cooling_off"]["active"] is True
    assert snap["academic_factors"]["vol_accel_ratio"] == 1.85
    assert snap["macro_regime"]["vix_term"]["inverted"] is True
    assert snap["macro_regime"]["cross_asset"]["shock"]["code"] == "liquidity_crunch"
    prompt = build_analysis_prompt(snap)
    assert "防接飞刀" in prompt or "范式拐点" in prompt
    assert "120.5" not in prompt and "broker_quantity" not in prompt
