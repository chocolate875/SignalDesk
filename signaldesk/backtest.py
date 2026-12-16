"""严格因果、零未来函数的策略回测与组合体检引擎（bt-1.0.0 / bt-1.1.0）。

六条工程铁律：
1. 信号与执行严格隔日解耦：第 T 日收盘仅使用 <= T 数据生成目标仓位，统一按 T+1 开盘价成交并扣交易成本；
2. 区间/高低点/止损比较严格 shift(1)：T 日判断所对照的支撑、压力、前高、前低与 ATR 止损线严格来自 T-1 收盘；
3. 波浪与点位严格因果：复用 `rolling_wave_trend_signals`（仅已确认拐点）与 `rolling_price_levels`（纯价格与滚动筹码）；
4. 学术与宏观增强严格单向窗口：复用 `rolling_academic_panel` 与按发布时刻截断的 `rolling_macro_regime`；
5. 绝不引用任何静态截面基本面（CalcIndex PE/PB/市值等）穿越回测历史；
6. 模拟组合与实盘 `portfolio:{mode}` 完全解耦，严禁任何写券商或自动下单路径。
"""

from __future__ import annotations

import calendar as pycal
import math
from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from .execution import (
    FEE_MODEL_LABELS,
    SHARE_ROUNDING_LABELS,
    SLIPPAGE_MODE_LABELS,
    ExecutionConfig,
    simulate_target_weights,
)
from .factors import rolling_academic_panel
from .forecast import rolling_price_levels
from .history_sources import detect_unadjusted_split_gaps
from .instruments import classify_instrument
from .macro import MACRO_VINTAGE_NOTE, dtb3_daily_rate_map, rolling_macro_regime
from .markets import US, market_for, normalize_symbol
from .models import (
    BacktestOverlayOptions,
    BacktestRequest,
    HorizonMatrixRequest,
    StrategyId,
    StrategyPortfolioItem,
)
from .wave_trend import rolling_wave_trend_signals

BACKTEST_VERSION = "bt-2.0.0"

BACKTEST_DISCLAIMER = (
    "透明边界说明：受历史前复权日线窗口约束，有效样本通常约 3–4 年，并存在天然幸存者偏差；"
    "本引擎刻意不做黑箱参数自动寻优，前复权近似含息回报，且因缺少历史逐日财报未在回测中使用历史基本面因子。"
    "所有成交按 T 日收盘确认、T+1 开盘价执行并扣除交易成本，结果仅作客观复盘参考，不构成任何投资建议。"
)


STRATEGY_CATALOG: list[dict[str, Any]] = [
    {
        "id": "wave_pullback",
        "name": "波浪顺势 · 通道回踩",
        "style": "顺势波段",
        "category": "featured",
        "badges": ["波浪", "通道", "均线"],
        "buy_rule": "上升趋势（或上升推动浪且站稳年线）下，回落至 126 日通道下沿（≤35%）且守住波浪前低时买入。",
        "sell_rule": "趋势转空，或冲至通道上轨过热（≥92% 且 5 浪末段/RSI 过热）时落袋止盈。",
        "stop_rule": "跌破已确认波浪前低失效位，或触发 2.5×ATR14 移动保护位时次日开盘离场。",
        "best_for": "慢牛科技龙头、趋势型宽基与行业 ETF",
        "default_params": {
            "channel_buy_pct": 35.0,
            "channel_sell_pct": 92.0,
            "atr_stop_mult": 2.5,
        },
        "robustness_param": "channel_buy_pct",
    },
    {
        "id": "level_band",
        "name": "点位区间 · 支撑低吸压力止盈",
        "style": "点位低吸",
        "category": "featured",
        "badges": ["点位", "筹码", "盈亏比"],
        "buy_rule": "收盘落入昨日已算出的参考买点区（严格 shift(1)）、买点盈亏比 ≥1.5 且非空头崩盘时低吸。",
        "sell_rule": "收盘到达入场时锁定的第一目标卖点区（sell_low）时止盈离场。",
        "stop_rule": "收盘跌破入场锁定的防守止损位（stop_loss）时次日开盘严格止损。",
        "best_for": "支撑压力节奏清晰的大盘蓝筹与箱体震荡市",
        "default_params": {
            "min_entry_rr": 1.5,
        },
        "robustness_param": "min_entry_rr",
    },
    {
        "id": "wave_breakout",
        "name": "主升突破 · 波浪前高 + 移动止损",
        "style": "主升突破",
        "category": "featured",
        "badges": ["波浪", "量价", "ATR止损"],
        "buy_rule": "收盘有效突破昨日已确认波浪前高（无前高则取 20 日前高），且站上 MA50 与 MACD 柱转正时上车。",
        "sell_rule": "顺势让利润奔跑，不设死板止盈天花板，交由移动止损锁利。",
        "stop_rule": "回撤触及入场后峰值 − 2.5×ATR14，或跌破波浪前低结构位时次日开盘止损。",
        "best_for": "趋势爆发力强的成长股、半导体与周期龙头",
        "default_params": {
            "atr_stop_mult": 2.5,
        },
        "robustness_param": "atr_stop_mult",
    },
    {
        "id": "fusion_score",
        "name": "融合评分 · SignalDesk 全维择时",
        "style": "全维共振",
        "category": "featured",
        "badges": ["技术指标", "fusion-2.0.0"],
        "buy_rule": "系统综合分 ≥70 且趋势/动量/量价三维中至少两维 ≥60 同向共振时买入。",
        "sell_rule": "综合分 ≤30 且至少两维 ≤40 同向走弱时卖出。",
        "stop_rule": "可配合高级开关中的 2.5×ATR14 移动止损覆写进一步控制回撤。",
        "best_for": "直接检验 SignalDesk 看板评分本身的历史择时效果",
        "default_params": {
            "buy_score": 70.0,
            "sell_score": 30.0,
        },
        "robustness_param": "buy_score",
    },
    {
        "id": "ma200_trend",
        "name": "经典防守 · 年线牛熊切换",
        "style": "稳健防守",
        "category": "featured",
        "badges": ["均线", "经典标杆"],
        "buy_rule": "收盘站上 200 日年线（可选切换为 50/200 日金叉）时持有。",
        "sell_rule": "收盘跌破 200 日年线（或 50/200 日死叉）时退回现金避开主跌浪。",
        "stop_rule": "以年线本身作为低换手牛熊防守分水岭。",
        "best_for": "SPY / QQQ 等宽基 ETF 与长周期大盘股",
        "default_params": {
            "use_golden_cross": False,
        },
        "robustness_param": None,
    },
    {
        "id": "rsi_bb_pullback",
        "name": "超跌反弹 · 强趋势回调低吸",
        "style": "右侧低吸",
        "category": "featured",
        "badges": ["RSI", "布林带", "年线"],
        "buy_rule": "站稳 200 日年线前提下，RSI14 < 30 或收盘跌破布林下轨时左侧低吸。",
        "sell_rule": "RSI14 > 70、反抽回布林中轨（持仓 ≥3 日）或持满 20 个交易日止盈离场。",
        "stop_rule": "一旦收盘跌破 200 日年线立即判定大趋势破坏，次日开盘止损。",
        "best_for": "长期向上但阶段性急跌的大盘成长股",
        "default_params": {
            "rsi_buy": 30.0,
            "rsi_sell": 70.0,
            "max_hold_days": 20,
        },
        "robustness_param": "rsi_buy",
    },
    {
        "id": "cross_section_rotation",
        "name": "多股轮动 · 动量/低波精选",
        "style": "横截面轮动",
        "category": "featured",
        "badges": ["12-1动量", "双动量避险", "多股排序"],
        "buy_rule": "每 N 个交易日收盘按 12-1 动量 / 低波动 / 残差动量对标的池排序，次日开盘等权持有前 Top-N 只。",
        "sell_rule": "下一轮动周期跌出前 Top-N 或未通过双动量绝对正收益过滤时，次日开盘调出并转持现金。",
        "stop_rule": "可选双动量绝对动量护栏（Antonacci 2014），弱市自动空仓留现金；可叠加宏观避险与真实费率模型。",
        "best_for": "3 只以上多标的池（行业 ETF / 核心成长股池）月度或季度轮动",
        "default_params": {
            "rank_factor": "mom_12_1",
            "top_n": 2,
            "rebalance_days": 21,
            "dual_momentum": True,
        },
        "robustness_param": "rebalance_days",
    },
    {
        "id": "buy_and_hold",
        "name": "一直拿着不动 · 买入持有基线",
        "style": "基准对照",
        "category": "baseline",
        "badges": ["零择时", "对照基线"],
        "buy_rule": "首个有效交易日收盘确认建仓，次日开盘全额买入后全程持有。",
        "sell_rule": "全程不择时卖出，用于客观检验其他策略是否真能跑赢傻瓜持有。",
        "stop_rule": "无止损，承受完整市场波动与回撤。",
        "best_for": "所有择时策略的必选对照基线",
        "default_params": {},
        "robustness_param": None,
    },
    {
        "id": "macd_cross",
        "name": "经典对照 · MACD 金叉死叉",
        "style": "经典对照",
        "category": "classic",
        "badges": ["MACD", "经典对照"],
        "buy_rule": "MACD(12,26,9) 快线上穿慢线形成金叉时买入。",
        "sell_rule": "MACD 快线下穿慢线形成死叉时卖出。",
        "stop_rule": "随死叉信号自然离场，可叠加 ATR 移动止损。",
        "best_for": "与融合策略横向对照验证经典动量表现",
        "default_params": {},
        "robustness_param": None,
    },
    {
        "id": "donchian_20_10",
        "name": "经典对照 · 唐奇安 20/10 突破",
        "style": "经典对照",
        "category": "classic",
        "badges": ["海龟通道", "严格shift(1)"],
        "buy_rule": "收盘突破昨日及之前 20 个交易日最高价（严格 shift(1)）时买入。",
        "sell_rule": "收盘跌破昨日及之前 10 个交易日最低价（严格 shift(1)）时离场。",
        "stop_rule": "10 日通道下轨充当天然追踪止损。",
        "best_for": "经典海龟趋势跟踪横向对照",
        "default_params": {
            "entry_window": 20,
            "exit_window": 10,
        },
        "robustness_param": "entry_window",
    },
]

STRATEGY_BY_ID: dict[str, dict[str, Any]] = {item["id"]: item for item in STRATEGY_CATALOG}

OVERLAY_SPECS: list[dict[str, str]] = [
    {
        "key": "residual_mom_positive",
        "label": "残差动量 > 0 过滤",
        "group": "学术过滤",
        "desc": "仅在扣除大盘 Beta 后的特质残差动量有效且为正时允许新开仓（SPY 自身残差缺失时开关放行，脚本直接比较则返回 False）。",
    },
    {
        "key": "avoid_fip_jump",
        "label": "FIP 脉冲跳涨过滤",
        "group": "学术过滤",
        "desc": "标的呈高离散“脉冲跳涨”特征时暂缓追高开新仓。",
    },
    {
        "key": "avoid_max5_lottery",
        "label": "MAX5 彩票过热防追高",
        "group": "学术过滤",
        "desc": "近月暴涨尖峰（MAX5 ≥ 6.5%）过热阶段拦截新开仓。",
    },
    {
        "key": "avoid_tug_of_war",
        "label": "日夜拉锯防追高",
        "group": "学术过滤",
        "desc": "近 20 日呈显著高开低走派发特征时拦截新开仓。",
    },
    {
        "key": "vol_target_sizing",
        "label": "波动率目标仓位",
        "group": "学术风控",
        "desc": "按 clip(20% / YZ_HV60, 0.25, 1.0) 动态缩放目标仓位。",
    },
    {
        "key": "atr_trailing_stop",
        "label": "2.5×ATR14 移动止损覆写",
        "group": "学术风控",
        "desc": "为任意策略统一附加 2.5×ATR14 峰值追踪止损（严格用昨日峰值与 ATR）。",
    },
    {
        "key": "macro_headwind_defense",
        "label": "宏观大势与跨资产避险",
        "group": "宏观避险",
        "desc": "基于美股与美元流动性口径：极端逆风（红灯≥4/逆风象限/VIX倒挂/流动性挤兑）暂停开新仓并降至 0.70× 仓位。",
    },
]


def _regular_daily(frame: pd.DataFrame | None, symbol: str) -> pd.DataFrame:
    """筛选有效常规日线并提取规范化交易日期字符串 `date`，保留因果连续结构。"""
    if frame is None or frame.empty:
        return pd.DataFrame()
    reg = frame[frame["session"] == "regular"].copy() if "session" in frame.columns else frame.copy()
    if reg.empty:
        return pd.DataFrame()
    venue = market_for(symbol)
    ts = pd.to_datetime(reg["timestamp"], utc=True, errors="coerce")
    valid = (
        ts.notna()
        & pd.to_numeric(reg["open"], errors="coerce").gt(0)
        & pd.to_numeric(reg["high"], errors="coerce").gt(0)
        & pd.to_numeric(reg["low"], errors="coerce").gt(0)
        & pd.to_numeric(reg["close"], errors="coerce").gt(0)
        & (pd.to_numeric(reg["high"], errors="coerce") >= pd.to_numeric(reg["low"], errors="coerce"))
    )
    reg = reg[valid].copy()
    if reg.empty:
        return pd.DataFrame()
    ts_clean = pd.to_datetime(reg["timestamp"], utc=True)
    reg["date"] = ts_clean.dt.tz_convert(venue.timezone).dt.strftime("%Y-%m-%d")
    reg = reg.drop_duplicates("date", keep="last").sort_values("date", kind="stable").reset_index(drop=True)
    return reg


@dataclass
class PreparedSymbolData:
    symbol: str
    frame: pd.DataFrame
    dates: list[str]
    wave: pd.DataFrame
    levels: pd.DataFrame
    academic: pd.DataFrame | None


def prepare_symbol_data(
    symbol: str,
    frame: pd.DataFrame | None,
    *,
    spy_frame: pd.DataFrame | None = None,
    need_wave: bool = True,
    need_levels: bool = True,
    need_academic: bool = False,
) -> PreparedSymbolData | None:
    """一次性预计算标的的因果波浪、纯价格点位与学术因子表，供多策略/多组合高效复用。"""
    reg = _regular_daily(frame, symbol)
    if len(reg) < 30:
        return None
    venue = market_for(symbol)
    inst = classify_instrument(symbol, "")
    wave = rolling_wave_trend_signals(reg, market=venue) if (need_wave or need_levels) else pd.DataFrame(index=reg.index)
    levels = rolling_price_levels(reg, wave_signals=wave, include_volume_profile=True) if need_levels else pd.DataFrame(index=reg.index)
    academic = (
        rolling_academic_panel(
            reg,
            spy_frame=spy_frame,
            is_leveraged=bool(inst.get("is_leveraged")),
            usd_turnover=(venue == US),
        )
        if need_academic
        else None
    )
    return PreparedSymbolData(
        symbol=symbol,
        frame=reg,
        dates=reg["date"].tolist(),
        wave=wave,
        levels=levels,
        academic=academic,
    )


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _safe_round(val: float | None, digits: int = 2) -> float | None:
    if val is None or not math.isfinite(val):
        return None
    return round(float(val), digits)


def run_single_asset_strategy(
    prepared: PreparedSymbolData,
    strategy_id: StrategyId,
    *,
    cost_bps: float = 10.0,
    params: dict[str, Any] | None = None,
    overlays: BacktestOverlayOptions | None = None,
    macro_by_date: dict[str, dict[str, Any]] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    include_replay: bool = False,
) -> dict[str, Any]:
    """在单只标的上运行严格 T 日收盘决策 / T+1 开盘执行的零未来函数策略回测。"""
    df = prepared.frame
    dates = prepared.dates
    n = len(df)
    if n < 5:
        return {"available": False, "reason": "有效日线不足"}

    p = {**(STRATEGY_BY_ID.get(strategy_id, {}).get("default_params") or {}), **(params or {})}
    ov = overlays or BacktestOverlayOptions()
    cost_rate = max(0.0, float(cost_bps)) / 10000.0

    opens = df["open"].to_numpy(dtype=float)
    highs = df["high"].to_numpy(dtype=float)
    lows = df["low"].to_numpy(dtype=float)
    closes = df["close"].to_numpy(dtype=float)
    vols = df["volume"].to_numpy(dtype=float) if "volume" in df.columns else np.zeros(n, dtype=float)

    def _fcol(frame: pd.DataFrame, name: str) -> np.ndarray:
        if frame is not None and name in frame.columns:
            return pd.to_numeric(frame[name], errors="coerce").to_numpy(dtype=float)
        return np.full(n, np.nan, dtype=float)

    def _bcol(frame: pd.DataFrame, name: str) -> np.ndarray:
        if frame is not None and name in frame.columns:
            return frame[name].fillna(False).to_numpy(dtype=bool)
        return np.zeros(n, dtype=bool)

    def _ocol(frame: pd.DataFrame, name: str, default: str = "") -> np.ndarray:
        if frame is not None and name in frame.columns:
            return frame[name].fillna(default).to_numpy(dtype=object)
        return np.full(n, default, dtype=object)

    ma20 = _fcol(df, "ma20")
    ma50 = _fcol(df, "ma50")
    ma200 = _fcol(df, "ma200")
    rsi = _fcol(df, "rsi")
    atr = _fcol(df, "atr")
    bb_low = _fcol(df, "bb_lower")
    bb_mid = _fcol(df, "bb_middle")
    macd = _fcol(df, "macd")
    macd_sig = _fcol(df, "macd_signal")
    macd_hist = _fcol(df, "macd_hist")
    score = _fcol(df, "score")
    dim_trend = _fcol(df, "trend")
    dim_mom = _fcol(df, "momentum")
    dim_vol = _fcol(df, "volume_score")

    # 严格 shift(1) 的滚动高低点（绝不含当日 high[t] / low[t]）
    entry_win = max(5, int(p.get("entry_window", 20)))
    exit_win = max(3, int(p.get("exit_window", 10)))
    prev_high_entry = pd.Series(highs).rolling(entry_win, min_periods=entry_win).max().shift(1).to_numpy(dtype=float)
    prev_low_exit = pd.Series(lows).rolling(exit_win, min_periods=exit_win).min().shift(1).to_numpy(dtype=float)
    prev_high_20 = pd.Series(highs).rolling(20, min_periods=20).max().shift(1).to_numpy(dtype=float)

    wdf = prepared.wave
    w_avail = _bcol(wdf, "wave_available")
    w_dir = _ocol(wdf, "trend_direction", "unavailable")
    w_pat = _ocol(wdf, "wave_pattern", "unavailable")
    w_cur = _ocol(wdf, "current_wave", "")
    w_pos = _fcol(wdf, "channel_pos_pct")
    w_bo = _fcol(wdf, "breakout_level")
    w_inv = _fcol(wdf, "invalidation_level")
    w_last_low = _fcol(wdf, "last_confirmed_low")
    w_u = _fcol(wdf, "channel_upper")
    w_m = _fcol(wdf, "channel_mid")
    w_l = _fcol(wdf, "channel_lower")

    ldf = prepared.levels
    l_avail = _bcol(ldf, "levels_available")
    l_buy_hi = _fcol(ldf, "buy_high")
    l_buy_lo = _fcol(ldf, "buy_low")
    l_sell_lo = _fcol(ldf, "sell_low")
    l_stop = _fcol(ldf, "stop_loss")
    l_entry_rr = _fcol(ldf, "entry_risk_reward_ratio")

    adf = prepared.academic
    ac_res_mom = _fcol(adf, "residual_mom_z") if adf is not None else np.full(n, np.nan)
    ac_id_label = _ocol(adf, "id_label", "") if adf is not None else np.full(n, "", dtype=object)
    ac_lottery = _bcol(adf, "lottery_overheated") if adf is not None else np.zeros(n, dtype=bool)
    ac_tug = _bcol(adf, "tug_of_war_warning") if adf is not None else np.zeros(n, dtype=bool)
    ac_hv60 = _fcol(adf, "yang_zhang_hv60_pct") if adf is not None else np.full(n, np.nan)

    # 确定有效起止下标（在完整前序预热后仅在 [eval_start .. eval_end] 内允许建仓与评估）
    eval_start = 0
    if start_date:
        for i, d_s in enumerate(dates):
            if d_s >= start_date:
                eval_start = i
                break
        else:
            eval_start = n
    eval_end = n - 1
    if end_date:
        for i in range(n - 1, -1, -1):
            if dates[i] <= end_date:
                eval_end = i
                break
        else:
            eval_end = -1
    if eval_end - eval_start < 5:
        return {"available": False, "reason": "所选时间区间内有效交易日不足 6 天"}

    equity = np.ones(n, dtype=float)
    open_equity = np.ones(n, dtype=float)
    pos_series = np.zeros(n, dtype=float)
    daily_cost_drag = np.zeros(n, dtype=float)  # 无量纲费率占比（c_frac），避免被净值倍数放大
    daily_turnover = np.zeros(n, dtype=float)

    pos_held = 0.0
    pending_target: float | None = None
    pending_kind = ""  # "B", "S", "X"
    pending_reason = ""

    # 持仓生命周期追踪（严格因果）
    entry_idx = -1
    entry_price = 0.0
    entry_date = ""
    entry_reason = ""
    peak_close_prev = 0.0  # 截至 T-1 日的持仓期最高收盘价（供 T 日收盘校验移动止损，严格 shift(1)）
    locked_sell_target = np.nan
    locked_stop_loss = np.nan
    pending_lock_sell = np.nan
    pending_lock_stop = np.nan

    trades: list[dict[str, Any]] = []
    replay_events: list[dict[str, Any]] = []

    def _clamp_param(key: str, default: float, lo: float, hi: float) -> float:
        raw = p.get(key, default)
        try:
            v = float(raw)
        except (TypeError, ValueError):
            return default
        if not math.isfinite(v):
            return default
        return max(lo, min(hi, v))

    ch_buy_pct = _clamp_param("channel_buy_pct", 35.0, 5.0, 80.0)
    ch_sell_pct = _clamp_param("channel_sell_pct", 92.0, 60.0, 130.0)
    atr_stop_mult = _clamp_param("atr_stop_mult", 2.5, 0.8, 6.0)
    min_entry_rr = _clamp_param("min_entry_rr", 1.5, 0.5, 5.0)
    buy_score_th = _clamp_param("buy_score", 70.0, 45.0, 95.0)
    sell_score_th = _clamp_param("sell_score", 30.0, 5.0, 55.0)
    use_gc = bool(p.get("use_golden_cross", False))
    rsi_buy_th = _clamp_param("rsi_buy", 30.0, 10.0, 50.0)
    rsi_sell_th = _clamp_param("rsi_sell", 70.0, 50.0, 92.0)
    max_hold_days = int(_clamp_param("max_hold_days", 20.0, 3.0, 120.0))

    for t in range(eval_start, eval_end + 1):
        # 1) 隔夜收益结算（t-1 收盘 -> t 开盘）
        if t == eval_start:
            nav_open = 1.0
            pos_at_open = 0.0
        else:
            r_ov = opens[t] / closes[t - 1] - 1.0
            denom = 1.0 + pos_held * r_ov
            nav_open = equity[t - 1] * denom
            pos_at_open = (pos_held * (1.0 + r_ov)) / denom if denom > 1e-12 else 0.0
        open_equity[t] = nav_open

        # 2) 仅在 T-1 收盘明确发出调仓指令（pending_target is not None）时于 T 日开盘成交
        if pending_target is not None and abs(pending_target - pos_at_open) > 1e-6:
            delta = pending_target - pos_at_open
            c_frac = abs(delta) * cost_rate
            nav_after = nav_open * (1.0 - c_frac)
            daily_turnover[t] = abs(delta)
            daily_cost_drag[t] = c_frac

            was_in = pos_held > 1e-6
            now_in = pending_target > 1e-6
            if (not was_in) and now_in:
                entry_idx = t
                entry_price = float(opens[t])
                entry_date = dates[t]
                entry_reason = pending_reason or "策略信号触发买入"
                peak_close_prev = 0.0  # 首日尚无 T-1 持仓峰值，次日起生效
                locked_sell_target = pending_lock_sell
                locked_stop_loss = pending_lock_stop
                replay_events.append(
                    {
                        "date": dates[t],
                        "price": round(float(opens[t]), 2),
                        "kind": "B",
                        "reason": entry_reason,
                        "pnl_pct": None,
                    }
                )
            elif was_in and (not now_in):
                exit_price = float(opens[t])
                gross_ret = (exit_price / entry_price - 1.0) if entry_price > 0 else 0.0
                net_ret_pct = round((gross_ret - 2.0 * cost_rate) * 100.0, 2)
                kind_out = pending_kind if pending_kind in {"S", "X"} else "S"
                reason_out = pending_reason or ("触发止损离场" if kind_out == "X" else "触发卖出离场")
                trades.append(
                    {
                        "symbol": prepared.symbol,
                        "entry_date": entry_date,
                        "exit_date": dates[t],
                        "entry_price": round(entry_price, 2),
                        "exit_price": round(exit_price, 2),
                        "hold_days": max(1, t - entry_idx),
                        "pnl_pct": net_ret_pct,
                        "exit_kind": kind_out,
                        "entry_reason": entry_reason,
                        "exit_reason": reason_out,
                    }
                )
                replay_events.append(
                    {
                        "date": dates[t],
                        "price": round(exit_price, 2),
                        "kind": kind_out,
                        "reason": reason_out,
                        "pnl_pct": net_ret_pct,
                    }
                )
                entry_idx = -1
                entry_price = 0.0
                peak_close_prev = 0.0
                locked_sell_target = np.nan
                locked_stop_loss = np.nan

            pos_held = pending_target
        else:
            nav_after = nav_open
            pos_held = pos_at_open
        pending_target = None

        # 3) 日内收益结算（t 开盘 -> t 收盘）
        r_intra = closes[t] / opens[t] - 1.0
        denom_c = 1.0 + pos_held * r_intra
        equity[t] = nav_after * denom_c
        pos_held = (pos_held * (1.0 + r_intra)) / denom_c if denom_c > 1e-12 else 0.0
        pos_series[t] = pos_held

        # 4) 第 T 日收盘后生成 T+1 开盘目标仓位（严格仅用 0..t 数据）
        in_pos = pos_held > 1e-6
        hold_days = (t - entry_idx + 1) if (in_pos and entry_idx >= 0) else 0
        # 严格 shift(1)：T 日校验移动止损仅看截至 T-1 日的峰值与 T-1 日 ATR
        prev_atr = atr[t - 1] if (t > 0 and np.isfinite(atr[t - 1]) and atr[t - 1] > 0) else np.nan
        trailing_stop_line = (
            peak_close_prev - atr_stop_mult * prev_atr
            if (in_pos and peak_close_prev > 0 and np.isfinite(prev_atr))
            else np.nan
        )

        # 读取宏观增强状态（严格当日已发布；缺失时不视为顺风解除）
        m_row = macro_by_date.get(dates[t]) if macro_by_date else None
        m_ok = bool(m_row and m_row.get("macro_available"))
        macro_headwind = bool(ov.macro_headwind_defense and m_row and m_row.get("macro_headwind_flag"))
        raw_mult = m_row.get("macro_exposure_multiplier", 1.0) if (ov.macro_headwind_defense and m_row and (m_ok or macro_headwind)) else 1.0
        macro_mult = float(raw_mult) if (raw_mult is not None and math.isfinite(float(raw_mult))) else 1.0

        want_buy = False
        want_sell = False
        sell_kind = "S"
        buy_reason = ""
        sell_reason = ""
        new_lock_sell = np.nan
        new_lock_stop = np.nan

        c_t = float(closes[t])

        if strategy_id == "buy_and_hold":
            if not in_pos:
                want_buy = True
                buy_reason = "基准买入持有建仓"

        elif strategy_id == "wave_pullback":
            if not in_pos:
                up_ok = (
                    w_avail[t]
                    and (
                        w_dir[t] == "uptrend"
                        or (w_pat[t] == "impulse_up" and np.isfinite(ma200[t]) and c_t > ma200[t])
                    )
                )
                pos_ok = np.isfinite(w_pos[t]) and w_pos[t] <= ch_buy_pct
                inv_ok = (not np.isfinite(w_inv[t])) or (c_t > w_inv[t])
                if up_ok and pos_ok and inv_ok:
                    want_buy = True
                    buy_reason = f"上升趋势回踩通道下沿（分位 {w_pos[t]:.0f}%）且守住前低"
            else:
                prev_low_sup = w_last_low[t - 1] if (t > 0 and np.isfinite(w_last_low[t - 1])) else np.nan
                if np.isfinite(prev_low_sup) and c_t < prev_low_sup:
                    want_sell, sell_kind = True, "X"
                    sell_reason = f"收盘跌破波浪前低失效位 {prev_low_sup:.2f}"
                elif np.isfinite(trailing_stop_line) and c_t <= trailing_stop_line:
                    want_sell, sell_kind = True, "X"
                    sell_reason = f"触及 {atr_stop_mult:.1f}×ATR14 移动保护位 {trailing_stop_line:.2f}"
                elif w_avail[t] and w_dir[t] == "downtrend":
                    want_sell, sell_kind = True, "S"
                    sell_reason = "趋势结构转为下降通道，顺势离场"
                elif (
                    np.isfinite(w_pos[t])
                    and w_pos[t] >= ch_sell_pct
                    and (("5浪" in str(w_cur[t])) or (np.isfinite(rsi[t]) and rsi[t] >= 75.0))
                ):
                    want_sell, sell_kind = True, "S"
                    sell_reason = f"贴近上升通道上轨过热（分位 {w_pos[t]:.0f}%），主动止盈"

        elif strategy_id == "level_band":
            if not in_pos:
                # 严格 shift(1)：用昨日已算出的买点区间与盈亏比对比今日收盘
                if t > 0 and l_avail[t - 1]:
                    bh_prev = l_buy_hi[t - 1]
                    sl_stop_prev = l_stop[t - 1]
                    sl_sell_prev = l_sell_lo[t - 1]
                    rr_prev = l_entry_rr[t - 1]
                    not_crash = (w_dir[t] != "downtrend") or (np.isfinite(ma200[t]) and c_t >= ma200[t])
                    if (
                        np.isfinite(bh_prev)
                        and np.isfinite(sl_stop_prev)
                        and np.isfinite(sl_sell_prev)
                        and np.isfinite(rr_prev)
                        and c_t <= bh_prev
                        and c_t >= sl_stop_prev
                        and rr_prev >= min_entry_rr
                        and not_crash
                    ):
                        want_buy = True
                        new_lock_sell = float(sl_sell_prev)
                        new_lock_stop = float(sl_stop_prev)
                        buy_reason = f"落入昨日参考买区（≤{bh_prev:.2f}），买点盈亏比 {rr_prev:.2f}:1"
            else:
                if np.isfinite(locked_stop_loss) and c_t <= locked_stop_loss:
                    want_sell, sell_kind = True, "X"
                    sell_reason = f"收盘跌破锁定防守止损位 {locked_stop_loss:.2f}"
                elif np.isfinite(locked_sell_target) and c_t >= locked_sell_target:
                    want_sell, sell_kind = True, "S"
                    sell_reason = f"到达锁定目标压力卖区 {locked_sell_target:.2f}，止盈离场"

        elif strategy_id == "wave_breakout":
            if not in_pos:
                # 严格 shift(1)：昨日已确认波浪前高（缺则回退 20 日前高）
                bo_ref = w_bo[t - 1] if (t > 0 and np.isfinite(w_bo[t - 1])) else prev_high_20[t]
                ma50_ok = (not np.isfinite(ma50[t])) or (c_t > ma50[t])
                macd_ok = np.isfinite(macd_hist[t]) and macd_hist[t] > 0
                if np.isfinite(bo_ref) and c_t > bo_ref and ma50_ok and macd_ok:
                    want_buy = True
                    buy_reason = f"有效突破已确认前高 {bo_ref:.2f} 且站稳 MA50、MACD 翻正"
            else:
                prev_low_sup = w_last_low[t - 1] if (t > 0 and np.isfinite(w_last_low[t - 1])) else np.nan
                if np.isfinite(trailing_stop_line) and c_t <= trailing_stop_line:
                    want_sell, sell_kind = True, "X"
                    sell_reason = f"跌破 {atr_stop_mult:.1f}×ATR14 移动追踪止损 {trailing_stop_line:.2f}"
                elif np.isfinite(prev_low_sup) and c_t < prev_low_sup:
                    want_sell, sell_kind = True, "X"
                    sell_reason = f"跌破波浪前低结构支撑 {prev_low_sup:.2f}"

        elif strategy_id == "fusion_score":
            dims = [dim_trend[t], dim_mom[t], dim_vol[t]]
            valid_dims = [float(x) for x in dims if np.isfinite(x)]
            if not in_pos:
                if np.isfinite(score[t]) and score[t] >= buy_score_th and sum(1 for x in valid_dims if x >= 60.0) >= 2:
                    want_buy = True
                    buy_reason = f"融合评分 {score[t]:.1f} ≥ {buy_score_th:.0f} 且多维共振"
            else:
                if np.isfinite(score[t]) and score[t] <= sell_score_th and sum(1 for x in valid_dims if x <= 40.0) >= 2:
                    want_sell, sell_kind = True, "S"
                    sell_reason = f"融合评分跌至 {score[t]:.1f} ≤ {sell_score_th:.0f} 且多维转弱"

        elif strategy_id == "ma200_trend":
            if use_gc:
                ready = np.isfinite(ma50[t]) and np.isfinite(ma200[t])
                bull = ready and ma50[t] > ma200[t]
                bear = ready and ma50[t] < ma200[t]
                b_txt, s_txt = "MA50 上穿 MA200 形成黄金交叉", "MA50 下穿 MA200 形成死亡交叉"
            else:
                ready = np.isfinite(ma200[t])
                bull = ready and c_t > ma200[t]
                bear = ready and c_t < ma200[t]
                b_txt = f"收盘站上 200 日年线 {ma200[t]:.2f}" if ready else ""
                s_txt = f"收盘跌破 200 日年线 {ma200[t]:.2f}，退回现金防守" if ready else ""
            if (not in_pos) and bull:
                want_buy, buy_reason = True, b_txt
            elif in_pos and bear:
                want_sell, sell_kind, sell_reason = True, "S", s_txt

        elif strategy_id == "rsi_bb_pullback":
            above_200 = np.isfinite(ma200[t]) and c_t > ma200[t]
            if not in_pos:
                rsi_hit = np.isfinite(rsi[t]) and rsi[t] < rsi_buy_th
                bb_hit = np.isfinite(bb_low[t]) and c_t < bb_low[t]
                if above_200 and (rsi_hit or bb_hit):
                    want_buy = True
                    buy_reason = (
                        f"年线上方 RSI 超跌（{rsi[t]:.1f}）低吸"
                        if rsi_hit
                        else f"年线上方触及布林下轨 {bb_low[t]:.2f} 低吸"
                    )
            else:
                if np.isfinite(ma200[t]) and c_t < ma200[t]:
                    want_sell, sell_kind = True, "X"
                    sell_reason = f"收盘跌破 200 日年线 {ma200[t]:.2f}，强制止损"
                elif np.isfinite(rsi[t]) and rsi[t] > rsi_sell_th:
                    want_sell, sell_kind = True, "S"
                    sell_reason = f"反弹修复至 RSI {rsi[t]:.1f} > {rsi_sell_th:.0f}，止盈离场"
                elif hold_days >= 3 and np.isfinite(bb_mid[t]) and c_t >= bb_mid[t]:
                    want_sell, sell_kind = True, "S"
                    sell_reason = f"反抽回归布林中轨 {bb_mid[t]:.2f}，波段落袋"
                elif hold_days >= max_hold_days:
                    want_sell, sell_kind = True, "S"
                    sell_reason = f"超跌反弹持满 {max_hold_days} 个交易日，按纪律退出"

        elif strategy_id == "macd_cross":
            ready = np.isfinite(macd[t]) and np.isfinite(macd_sig[t])
            if (not in_pos) and ready and macd[t] > macd_sig[t]:
                want_buy, buy_reason = True, "MACD 快线上穿慢线金叉"
            elif in_pos and ready and macd[t] < macd_sig[t]:
                want_sell, sell_kind, sell_reason = True, "S", "MACD 快线下穿慢线死叉"

        elif strategy_id == "donchian_20_10":
            if (not in_pos) and np.isfinite(prev_high_entry[t]) and c_t > prev_high_entry[t]:
                want_buy = True
                buy_reason = f"突破前 {entry_win} 日高点 {prev_high_entry[t]:.2f}（严格 shift(1)）"
            elif in_pos and np.isfinite(prev_low_exit[t]) and c_t < prev_low_exit[t]:
                want_sell, sell_kind = True, "X"
                sell_reason = f"跌破前 {exit_win} 日低点 {prev_low_exit[t]:.2f}（严格 shift(1)）"

        elif strategy_id == "cross_section_rotation":
            # 单股场景下退化为经典 Antonacci 双动量 / 因子定时复核（严格 T 日收盘决策）
            rebal_step = max(5, int(p.get("rebalance_days", 21)))
            use_dual = bool(p.get("dual_momentum", True))
            rank_fac = str(p.get("rank_factor", "mom_12_1"))
            if t >= 252 and (t % rebal_step == 0):
                mom_12_1 = (closes[t - 21] / closes[t - 252] - 1.0) if closes[t - 252] > 0 else np.nan
                abs_12m = (closes[t] / closes[t - 252] - 1.0) if closes[t - 252] > 0 else np.nan
                if rank_fac == "residual_mom" and np.isfinite(ac_res_mom[t]):
                    sig_ok = float(ac_res_mom[t]) > 0.0
                elif rank_fac == "low_vol":
                    sig_ok = (not use_dual) or (np.isfinite(abs_12m) and abs_12m > 0.0)
                else:
                    sig_ok = np.isfinite(mom_12_1) and mom_12_1 > 0.0
                if use_dual and (not np.isfinite(abs_12m) or abs_12m <= 0.0):
                    sig_ok = False
                if (not in_pos) and sig_ok:
                    want_buy = True
                    buy_reason = f"双动量周期复核通过（12-1动量 {mom_12_1 * 100:+.1f}%）" if np.isfinite(mom_12_1) else "动量因子达标建仓"
                elif in_pos and (not sig_ok):
                    want_sell, sell_kind = True, "S"
                    sell_reason = "双动量周期复核转弱，退回现金避险"

        # 5) 学术 + 宏观增强层（默认全关，严格仅使用 T 日已知状态）
        if in_pos and (not want_sell) and ov.atr_trailing_stop:
            if np.isfinite(trailing_stop_line) and c_t <= trailing_stop_line:
                want_sell, sell_kind = True, "X"
                sell_reason = f"触发全局 {atr_stop_mult:.1f}×ATR14 移动止损覆写 {trailing_stop_line:.2f}"

        if (not in_pos) and want_buy:
            blocked = False
            if ov.residual_mom_positive and np.isfinite(ac_res_mom[t]) and ac_res_mom[t] <= 0.0:
                blocked = True
            if (not blocked) and ov.avoid_fip_jump and str(ac_id_label[t]) == "脉冲跳涨":
                blocked = True
            if (not blocked) and ov.avoid_max5_lottery and bool(ac_lottery[t]):
                blocked = True
            if (not blocked) and ov.avoid_tug_of_war and bool(ac_tug[t]):
                blocked = True
            if (not blocked) and macro_headwind:
                blocked = True
            if blocked:
                want_buy = False

        # 计算 T+1 目标仓位比例（含波动率目标仓位与宏观降仓系数）
        def _target_size() -> float:
            size = 1.0
            if ov.vol_target_sizing and np.isfinite(ac_hv60[t]) and ac_hv60[t] > 0:
                size *= float(np.clip(20.0 / max(float(ac_hv60[t]), 8.0), 0.25, 1.0))
            if ov.macro_headwind_defense:
                size *= float(np.clip(macro_mult, 0.5, 1.0))
            return round(float(np.clip(size, 0.20, 1.0)), 4)

        if (not in_pos) and want_buy:
            pending_target = _target_size()
            pending_kind = "B"
            pending_reason = buy_reason
            pending_lock_sell = new_lock_sell
            pending_lock_stop = new_lock_stop
        elif in_pos and want_sell:
            pending_target = 0.0
            pending_kind = sell_kind
            pending_reason = sell_reason
            pending_lock_sell = np.nan
            pending_lock_stop = np.nan
        elif in_pos:
            # 持仓期间仅在开启波动率目标或宏观避险且偏离 >= 12% 死区时调仓，常规持有日设为 None 保持自然持仓不产生虚假换手
            if ov.vol_target_sizing or ov.macro_headwind_defense:
                desired = _target_size()
                if abs(desired - pos_held) >= 0.12:
                    pending_target = desired
                    pending_kind = ""
                    pending_reason = "动态风控仓位调整"
                else:
                    pending_target = None
            else:
                pending_target = None

        # 更新持仓期峰值供 T+1 日校验移动止损（绝不回写影响 T 日！）
        if in_pos:
            peak_close_prev = max(peak_close_prev, c_t)

    sub_dates = dates[eval_start : eval_end + 1]
    sub_eq = equity[eval_start : eval_end + 1]
    sub_open_eq = open_equity[eval_start : eval_end + 1]
    sub_pos = pos_series[eval_start : eval_end + 1]
    sub_to = daily_turnover[eval_start : eval_end + 1]
    sub_cd = daily_cost_drag[eval_start : eval_end + 1]

    # 顺带记录该标的在末尾是否仍持仓（供明细参考，不伪造未平仓交易）
    open_position = None
    if pos_held > 1e-6 and entry_idx >= 0 and entry_price > 0:
        unrealized = round((float(closes[eval_end]) / entry_price - 1.0 - cost_rate) * 100.0, 2)
        open_position = {
            "symbol": prepared.symbol,
            "entry_date": entry_date,
            "entry_price": round(entry_price, 2),
            "current_price": round(float(closes[eval_end]), 2),
            "hold_days": max(1, eval_end - entry_idx + 1),
            "unrealized_pnl_pct": unrealized,
            "entry_reason": entry_reason,
        }

    replay_payload = None
    if include_replay:
        bars_out = []
        for idx_i in range(eval_start, eval_end + 1):
            bars_out.append(
                {
                    "date": dates[idx_i],
                    "open": round(float(opens[idx_i]), 2),
                    "high": round(float(highs[idx_i]), 2),
                    "low": round(float(lows[idx_i]), 2),
                    "close": round(float(closes[idx_i]), 2),
                    "volume": float(vols[idx_i]) if np.isfinite(vols[idx_i]) else 0.0,
                    "ma20": _safe_round(ma20[idx_i], 2),
                    "ma50": _safe_round(ma50[idx_i], 2),
                    "ma200": _safe_round(ma200[idx_i], 2),
                    "channel_upper": _safe_round(w_u[idx_i], 2),
                    "channel_mid": _safe_round(w_m[idx_i], 2),
                    "channel_lower": _safe_round(w_l[idx_i], 2),
                    "buy_high": _safe_round(l_buy_hi[idx_i], 2),
                    "buy_low": _safe_round(l_buy_lo[idx_i], 2),
                    "sell_low": _safe_round(l_sell_lo[idx_i], 2),
                    "stop_loss": _safe_round(l_stop[idx_i], 2),
                    "position": round(float(pos_series[idx_i]), 3),
                }
            )
        replay_payload = {
            "symbol": prepared.symbol,
            "strategy_id": strategy_id,
            "strategy_name": STRATEGY_BY_ID.get(strategy_id, {}).get("name", strategy_id),
            "bars": bars_out,
            "events": replay_events,
            "open_position": open_position,
        }

    avg_exposure_pct = round(float(np.mean(sub_pos)) * 100.0, 1) if len(sub_pos) > 0 else 0.0
    return {
        "available": True,
        "symbol": prepared.symbol,
        "strategy_id": strategy_id,
        "dates": sub_dates,
        "equity": sub_eq,
        "open_equity": sub_open_eq,
        "positions": sub_pos,
        "turnover": sub_to,
        "cost_drag": sub_cd,
        "trades": trades,
        "open_position": open_position,
        "avg_exposure_pct": avg_exposure_pct,
        "replay": replay_payload,
    }


def _rebalance_dates(dates: list[str], freq: str) -> set[int]:
    """返回每月末/每季末最后一个交易日下标（当日收盘决策、次日开盘执行）。"""
    if freq == "none" or len(dates) < 2:
        return set()
    indices: set[int] = set()
    for i in range(len(dates) - 1):
        cur = dates[i]
        nxt = dates[i + 1]
        if freq == "monthly" and cur[:7] != nxt[:7]:
            indices.add(i)
        elif freq == "quarterly":
            cur_q = (int(cur[5:7]) - 1) // 3
            nxt_q = (int(nxt[5:7]) - 1) // 3
            if cur[:4] != nxt[:4] or cur_q != nxt_q:
                indices.add(i)
    return indices


def _compute_period_metrics(
    nav: np.ndarray,
    bench_nav: np.ndarray | None = None,
    *,
    rf_annual: float = 0.0,
    rf_daily_series: np.ndarray | None = None,
) -> dict[str, Any]:
    """对任意净值子区间计算 CAGR、最大回撤、年化波动、Sharpe、Sortino、Calmar、CAPM、VaR/CVaR 与 PSR。"""
    n = len(nav)
    if n < 2 or nav[0] <= 0:
        return {
            "days": n,
            "total_return_pct": None,
            "cagr_pct": None,
            "max_drawdown_pct": None,
            "max_underwater_days": 0,
            "current_drawdown_pct": None,
            "ann_vol_pct": None,
            "downside_vol_pct": None,
            "sharpe": None,
            "sortino": None,
            "calmar": None,
            "var95_pct": None,
            "cvar95_pct": None,
            "skew": None,
            "sharpe_t_stat": None,
            "psr_pct": None,
            "alpha_pct": None,
            "beta": None,
            "downside_beta": None,
            "r_squared": None,
            "tracking_error_pct": None,
            "info_ratio": None,
            "up_capture_pct": None,
            "down_capture_pct": None,
        }

    norm = nav / nav[0]
    total_ret = float(norm[-1] - 1.0)
    years = max((n - 1) / 252.0, 1.0 / 252.0)
    cagr = (float(norm[-1]) ** (1.0 / years) - 1.0) if norm[-1] > 0 else -1.0

    # 回撤与最长水下恢复天数
    running_max = np.maximum.accumulate(norm)
    dd = norm / np.maximum(running_max, 1e-12) - 1.0
    max_dd = float(np.min(dd))
    cur_dd = float(dd[-1])
    max_uw = 0
    cur_uw = 0
    for val in dd:
        if val < -1e-9:
            cur_uw += 1
            if cur_uw > max_uw:
                max_uw = cur_uw
        else:
            cur_uw = 0

    rets = np.diff(norm) / np.maximum(norm[:-1], 1e-12)
    valid_r = np.isfinite(rets)
    rets_clean = rets[valid_r]
    t_cnt = len(rets_clean)
    if rf_daily_series is not None and len(rf_daily_series) >= n:
        rf_vec = np.asarray(rf_daily_series[1:n], dtype=float)[valid_r]
        rf_vec = np.where(np.isfinite(rf_vec), rf_vec, rf_annual / 252.0)
        ex = rets_clean - rf_vec
    else:
        rf_vec = np.full(t_cnt, rf_annual / 252.0, dtype=float)
        ex = rets_clean - rf_vec
    rets = rets_clean

    mu = float(np.mean(ex)) if t_cnt > 0 else 0.0
    sd = float(np.std(ex, ddof=1)) if t_cnt > 1 else 0.0
    ann_vol = sd * math.sqrt(252.0) if sd > 0 else 0.0
    sharpe = (mu / sd * math.sqrt(252.0)) if sd > 1e-12 else None

    # 按 Sortino & Price (1994) 标准公式，以全样本 T 为分母计算下行半方差（避免低暴露策略下行波动被放大）
    downside_sq = np.minimum(ex, 0.0) ** 2
    down_sd = float(math.sqrt(float(np.mean(downside_sq)))) if t_cnt > 0 else 0.0
    down_vol = down_sd * math.sqrt(252.0) if down_sd > 0 else 0.0
    sortino = (mu / down_sd * math.sqrt(252.0)) if down_sd > 1e-12 else None
    calmar = (cagr / abs(max_dd)) if max_dd < -1e-6 else None

    var95 = float(np.percentile(rets, 5)) * 100.0 if t_cnt >= 10 else None
    cvar95 = (
        float(np.mean(rets[rets <= np.percentile(rets, 5)])) * 100.0
        if t_cnt >= 10 and np.any(rets <= np.percentile(rets, 5))
        else var95
    )

    skew_v = None
    kurt_v = 3.0
    ret_sd = float(np.std(rets, ddof=0)) if t_cnt >= 20 else 0.0
    if t_cnt >= 20 and ret_sd > 1e-12:
        z_r = (rets - float(np.mean(rets))) / ret_sd
        skew_v = float(np.mean(z_r**3))
        kurt_v = float(np.mean(z_r**4))

    sharpe_t = None
    psr_pct = None
    if t_cnt >= 20 and sd > 1e-12:
        sr_daily = mu / sd
        sharpe_t = sr_daily * math.sqrt(t_cnt)
        sk = skew_v if skew_v is not None else 0.0
        denom_sq = 1.0 - sk * sr_daily + ((kurt_v - 1.0) / 4.0) * (sr_daily * sr_daily)
        if denom_sq > 1e-9:
            psr_z = (sr_daily * math.sqrt(t_cnt - 1.0)) / math.sqrt(denom_sq)
            psr_pct = _norm_cdf(psr_z) * 100.0

    # CAPM / 相对基准指标
    alpha_pct = beta = dn_beta = r_sq = te_pct = ir = up_cap = dn_cap = None
    if bench_nav is not None and len(bench_nav) == n and bench_nav[0] > 0:
        b_norm = bench_nav / bench_nav[0]
        b_rets = np.diff(b_norm) / np.maximum(b_norm[:-1], 1e-12)
        mask = np.isfinite(rets) & np.isfinite(b_rets) if len(b_rets) == len(rets) else np.array([], dtype=bool)
        if int(mask.sum()) >= 20:
            rp = rets[mask]
            rm = b_rets[mask]
            var_m = float(np.var(rm, ddof=1))
            if var_m > 1e-12:
                cov_pm = float(np.cov(rp, rm, ddof=1)[0, 1])
                beta = cov_pm / var_m
                rf_m = rf_vec[mask] if len(rf_vec) == len(rets) else (rf_annual / 252.0)
                alpha_daily = float(np.mean(rp - rf_m) - beta * np.mean(rm - rf_m))
                alpha_pct = alpha_daily * 252.0 * 100.0
                corr = float(np.corrcoef(rp, rm)[0, 1]) if float(np.std(rp, ddof=1)) > 1e-12 else 0.0
                if math.isfinite(corr):
                    r_sq = corr * corr

            active = rp - rm
            te_d = float(np.std(active, ddof=1))
            if te_d > 1e-12:
                te_pct = te_d * math.sqrt(252.0) * 100.0
                ir = float(np.mean(active)) / te_d * math.sqrt(252.0)

            up_mask = rm > 0.0
            dn_mask = rm < 0.0
            if int(up_mask.sum()) >= 10:
                bm_up = float(np.mean(rm[up_mask]))
                if abs(bm_up) > 1e-9:
                    up_cap = float(np.mean(rp[up_mask])) / bm_up * 100.0
            if int(dn_mask.sum()) >= 10:
                bm_dn = float(np.mean(rm[dn_mask]))
                if abs(bm_dn) > 1e-9:
                    dn_cap = float(np.mean(rp[dn_mask])) / bm_dn * 100.0
                var_dn = float(np.var(rm[dn_mask], ddof=1))
                if var_dn > 1e-12:
                    dn_beta = float(np.cov(rp[dn_mask], rm[dn_mask], ddof=1)[0, 1]) / var_dn

    return {
        "days": n,
        "total_return_pct": _safe_round(total_ret * 100.0, 2),
        "cagr_pct": _safe_round(cagr * 100.0, 2),
        "max_drawdown_pct": _safe_round(max_dd * 100.0, 2),
        "max_underwater_days": int(max_uw),
        "current_drawdown_pct": _safe_round(cur_dd * 100.0, 2),
        "ann_vol_pct": _safe_round(ann_vol * 100.0, 2),
        "downside_vol_pct": _safe_round(down_vol * 100.0, 2),
        "sharpe": _safe_round(sharpe, 2),
        "sortino": _safe_round(sortino, 2),
        "calmar": _safe_round(calmar, 2),
        "var95_pct": _safe_round(var95, 2),
        "cvar95_pct": _safe_round(cvar95, 2),
        "skew": _safe_round(skew_v, 2),
        "sharpe_t_stat": _safe_round(sharpe_t, 2),
        "psr_pct": _safe_round(psr_pct, 1),
        "alpha_pct": _safe_round(alpha_pct, 2),
        "beta": _safe_round(beta, 2),
        "downside_beta": _safe_round(dn_beta, 2),
        "r_squared": _safe_round(r_sq, 3),
        "tracking_error_pct": _safe_round(te_pct, 2),
        "info_ratio": _safe_round(ir, 2),
        "up_capture_pct": _safe_round(up_cap, 1),
        "down_capture_pct": _safe_round(dn_cap, 1),
    }


def _monthly_yearly_matrix(dates: list[str], nav: np.ndarray) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """生成逐月收益热力矩阵与逐年收益对照表。"""
    if len(dates) < 2:
        return [], []
    # 每月最后一个交易日净值
    month_end: dict[tuple[int, int], float] = {}
    for d_s, v in zip(dates, nav):
        y, m = int(d_s[:4]), int(d_s[5:7])
        month_end[(y, m)] = float(v)
    ordered = sorted(month_end.keys())
    month_rets: dict[tuple[int, int], float] = {}
    prev_v = float(nav[0])
    for ym in ordered:
        cur_v = month_end[ym]
        month_rets[ym] = round((cur_v / prev_v - 1.0) * 100.0, 2) if prev_v > 0 else 0.0
        prev_v = cur_v

    years = sorted({y for y, _ in ordered})
    monthly_rows: list[dict[str, Any]] = []
    yearly_rows: list[dict[str, Any]] = []
    prev_year_end = float(nav[0])
    for y in years:
        months_list: list[float | None] = []
        last_v_y = prev_year_end
        for m in range(1, 13):
            if (y, m) in month_rets:
                months_list.append(month_rets[(y, m)])
                last_v_y = month_end[(y, m)]
            else:
                months_list.append(None)
        ytd = round((last_v_y / prev_year_end - 1.0) * 100.0, 2) if prev_year_end > 0 else 0.0
        monthly_rows.append({"year": y, "months": months_list, "ytd_pct": ytd})
        yearly_rows.append({"year": y, "return_pct": ytd})
        prev_year_end = last_v_y
    return monthly_rows, yearly_rows


def _rolling_12m_series(dates: list[str], nav: np.ndarray) -> list[dict[str, Any]]:
    """计算 252 个交易日（约 12 个月）滚动收益与滚动 Sharpe。"""
    n = len(nav)
    win = 252
    if n <= win:
        return []
    rets = np.diff(nav) / np.maximum(nav[:-1], 1e-12)
    out: list[dict[str, Any]] = []
    # 按每 5 个交易日抽样（保留末尾点）以保持前端渲染轻快平滑
    for i in range(win, n):
        if (i - win) % 5 != 0 and i != n - 1:
            continue
        r12 = (float(nav[i]) / float(nav[i - win]) - 1.0) * 100.0
        sub_r = rets[i - win : i]
        sd = float(np.std(sub_r, ddof=1))
        sh = (float(np.mean(sub_r)) / sd * math.sqrt(252.0)) if sd > 1e-12 else None
        out.append(
            {
                "date": dates[i],
                "return_12m_pct": round(r12, 2),
                "sharpe_12m": _safe_round(sh, 2),
            }
        )
    return out


def _align_benchmark(
    benchmark: str,
    timeline: list[str],
    benchmark_frames: dict[str, pd.DataFrame],
) -> tuple[np.ndarray | None, str]:
    """将大盘基准（SPY / QQQ / 60-40 SPY+IEF）严格对齐到组合交易日历（T+1 开盘建仓一致起点）。"""
    if not timeline:
        return None, benchmark

    def _series_for(sym: str) -> dict[str, tuple[float, float]]:
        reg = _regular_daily(benchmark_frames.get(sym), sym)
        if reg.empty:
            return {}
        return {
            str(row["date"]): (float(row["open"]), float(row["close"]))
            for _, row in reg[["date", "open", "close"]].iterrows()
        }

    def _curve(sym: str) -> np.ndarray | None:
        mp = _series_for(sym)
        if not mp:
            return None
        # 从 timeline[1] 开盘建仓，与策略 buy_and_hold 口径完全一致
        n = len(timeline)
        arr = np.ones(n, dtype=float)
        started = False
        base_open = 0.0
        last_val = 1.0
        for i, d_s in enumerate(timeline):
            pair = mp.get(d_s)
            if i == 0:
                arr[i] = 1.0
                continue
            if pair is not None:
                op, cl = pair
                if not started and op > 0:
                    started = True
                    base_open = op
                if started and base_open > 0:
                    last_val = cl / base_open
            arr[i] = last_val
        return arr if started else None

    if benchmark == "60_40":
        spy = _curve("SPY.US")
        ief = _curve("IEF.US")
        if spy is not None and ief is not None:
            return 0.60 * spy + 0.40 * ief, "60/40 股债（SPY+IEF）"
        if spy is not None:
            return spy, "标普500（SPY）"
        return None, "60/40 股债"
    label = "纳指100（QQQ）" if benchmark == "QQQ.US" else "标普500（SPY）"
    return _curve(benchmark), label


def _simulate_portfolio_from_legs(
    items: list[StrategyPortfolioItem],
    leg_results: dict[str, dict[str, Any]],
    prepared_map: dict[str, PreparedSymbolData],
    *,
    weight_mode: str,
    rebalance: str,
    cost_bps: float,
) -> dict[str, Any]:
    """将各单股回测腿合成为组合净值（支持独立资金槽、现金留存、等权/自定义/波动率倒数与月/季再平衡）。"""
    active_items = [it for it in items if it.symbol in leg_results and leg_results[it.symbol].get("available")]
    if not active_items:
        return {"available": False, "reason": "所选标的均缺少足够的历史日线数据"}

    timeline = sorted({d for it in active_items for d in leg_results[it.symbol]["dates"]})
    n = len(timeline)
    if n < 5:
        return {"available": False, "reason": "有效共同回测交易日不足"}

    m = len(active_items)
    cost_rate = max(0.0, float(cost_bps)) / 10000.0

    # 初始配置权重：custom 允许总和 <= 1.0（不足部分留作无风险现金槽）；超 1.0 则归一化
    if weight_mode == "custom":
        raw_w = np.array([max(0.0, float(it.weight)) for it in active_items], dtype=float)
        s = float(raw_w.sum())
        if s > 1.0 + 1e-9:
            init_weights = raw_w / s
        elif s <= 1e-9:
            init_weights = np.full(m, 1.0 / m, dtype=float)
        else:
            init_weights = raw_w
    else:
        init_weights = np.full(m, 1.0 / m, dtype=float)
    total_target_alloc = float(np.clip(init_weights.sum(), 0.0, 1.0))

    # 对齐每条腿到 timeline（晚上市前保持 1.0 现金，停牌/跨市场节假日保持前值且不视为退市清零）
    leg_eq = np.ones((m, n), dtype=float)
    leg_open_eq = np.ones((m, n), dtype=float)
    leg_pos = np.zeros((m, n), dtype=float)
    leg_to = np.zeros((m, n), dtype=float)
    leg_cd = np.zeros((m, n), dtype=float)
    leg_active = np.zeros((m, n), dtype=bool)
    leg_vol60 = np.full((m, n), np.nan, dtype=float)

    for j, it in enumerate(active_items):
        res = leg_results[it.symbol]
        res_dates = res["dates"]
        first_d = res_dates[0]
        last_d = res_dates[-1]
        d_map = {d: idx for idx, d in enumerate(res_dates)}
        # 严格因果 60 日波动率供 inv_vol 再平衡使用（跨市场节假日延续最新已确认因果波动率）
        prep = prepared_map.get(it.symbol)
        vol_map: dict[str, float] = {}
        if prep is not None:
            c_ser = pd.Series(prep.frame["close"].to_numpy(dtype=float))
            rv60 = c_ser.pct_change().rolling(60, min_periods=20).std(ddof=1) * math.sqrt(252.0) * 100.0
            for d_val, v_val in zip(prep.dates, rv60.to_numpy(dtype=float)):
                if np.isfinite(v_val) and v_val > 0.5:
                    vol_map[d_val] = float(v_val)

        last_e = 1.0
        last_p = 0.0
        last_v = np.nan
        open_eq_arr = res.get("open_equity")
        for i, d_s in enumerate(timeline):
            k = d_map.get(d_s)
            if first_d <= d_s <= last_d:
                leg_active[j, i] = True
            if k is not None:
                cur_open = float(open_eq_arr[k]) if open_eq_arr is not None else last_e
                last_e = float(res["equity"][k])
                last_p = float(res["positions"][k])
                leg_open_eq[j, i] = cur_open
                leg_to[j, i] = float(res["turnover"][k])
                leg_cd[j, i] = float(res["cost_drag"][k])
            else:
                leg_open_eq[j, i] = last_e
            leg_eq[j, i] = last_e
            leg_pos[j, i] = last_p
            if d_s in vol_map:
                last_v = vol_map[d_s]
            leg_vol60[j, i] = last_v

    # 独立资金槽（rebalance == "none" 且非 inv_vol）：直接精确加权求和，保证严格会计恒等式
    if rebalance == "none" and weight_mode != "inv_vol":
        cash_w = max(0.0, 1.0 - float(init_weights.sum()))
        port_nav = cash_w + np.tensordot(init_weights, leg_eq, axes=([0], [0]))
        slot_vals = init_weights[:, None] * leg_eq
        slot_shares = slot_vals / np.maximum(port_nav[None, :], 1e-12)
        port_exposure = np.sum(slot_shares * leg_pos, axis=0)
        port_turnover = np.sum(slot_shares * leg_to, axis=0)
        port_cost_drag = np.sum(slot_shares * leg_cd, axis=0)
        final_weights = {active_items[j].symbol: round(float(init_weights[j]) * 100.0, 1) for j in range(m)}
    else:
        # 月度/季度再平衡或波动率倒数配权：先结隔夜段 -> T+1 开盘调仓并扣单边费率 -> 再结日内段
        rebal_days = _rebalance_dates(timeline, rebalance if rebalance != "none" else "monthly")
        slot_val = init_weights.copy()
        cash_pool = max(0.0, 1.0 - float(slot_val.sum()))
        pending_rebal_w: np.ndarray | None = None

        port_nav = np.ones(n, dtype=float)
        port_exposure = np.zeros(n, dtype=float)
        port_turnover = np.zeros(n, dtype=float)
        port_cost_drag = np.zeros(n, dtype=float)

        for i in range(n):
            rebal_to = 0.0
            rebal_c_frac = 0.0
            if i > 0:
                # 1) 隔夜段收益（i-1 收盘 -> i 开盘，按昨日旧槽位承接隔夜跳空）
                ov_rets = leg_open_eq[:, i] / np.maximum(leg_eq[:, i - 1], 1e-12) - 1.0
                slot_val = slot_val * (1.0 + ov_rets)

                # 2) T+1 开盘再平衡（单边费率按总买卖成交额 sum(|diff|) 计扣）
                if pending_rebal_w is not None:
                    tot_open = float(slot_val.sum()) + cash_pool
                    target_vals = tot_open * pending_rebal_w
                    diff = target_vals - slot_val
                    traded_notional = float(np.sum(np.abs(diff)))
                    rebal_to = 0.5 * traded_notional / max(tot_open, 1e-12)
                    rebal_c_frac = (traded_notional / max(tot_open, 1e-12)) * cost_rate
                    scale = max(0.0, 1.0 - rebal_c_frac)
                    slot_val = target_vals * scale
                    cash_pool = max(0.0, tot_open * scale - float(slot_val.sum()))
                    pending_rebal_w = None

                # 3) 日内段收益（i 开盘 -> i 收盘）
                intra_rets = leg_eq[:, i] / np.maximum(leg_open_eq[:, i], 1e-12) - 1.0
                slot_val = slot_val * (1.0 + intra_rets)

            tot_now = float(slot_val.sum()) + cash_pool
            port_nav[i] = tot_now
            shares = slot_val / max(tot_now, 1e-12)
            port_exposure[i] = float(np.sum(shares * leg_pos[:, i]))
            port_turnover[i] = float(np.sum(shares * leg_to[:, i])) + rebal_to
            port_cost_drag[i] = float(np.sum(shares * leg_cd[:, i])) + rebal_c_frac

            if i in rebal_days:
                active_mask = leg_active[:, i]
                if np.any(active_mask):
                    if weight_mode == "inv_vol":
                        vols = leg_vol60[:, i]
                        inv_v = np.where(active_mask & np.isfinite(vols) & (vols > 0.5), 1.0 / vols, 0.0)
                        if float(inv_v.sum()) > 0:
                            pending_rebal_w = (inv_v / float(inv_v.sum())) * total_target_alloc
                        else:
                            eq_w = np.where(active_mask, 1.0, 0.0)
                            pending_rebal_w = (eq_w / float(eq_w.sum())) * total_target_alloc
                    elif weight_mode == "custom":
                        pending_rebal_w = np.where(active_mask, init_weights, 0.0)
                    else:
                        eq_w = np.where(active_mask, 1.0, 0.0)
                        pending_rebal_w = (eq_w / float(eq_w.sum())) * total_target_alloc

        tot_end = max(float(port_nav[-1]), 1e-12)
        final_weights = {active_items[j].symbol: round(float(slot_val[j]) / tot_end * 100.0, 1) for j in range(m)}

    all_trades: list[dict[str, Any]] = []
    open_positions: list[dict[str, Any]] = []
    for it in active_items:
        all_trades.extend(leg_results[it.symbol]["trades"])
        if leg_results[it.symbol].get("open_position"):
            open_positions.append(leg_results[it.symbol]["open_position"])
    all_trades.sort(key=lambda tr: (tr["exit_date"], tr["symbol"]))

    return {
        "available": True,
        "dates": timeline,
        "nav": port_nav,
        "exposure": port_exposure,
        "turnover": port_turnover,
        "cost_drag": port_cost_drag,
        "trades": all_trades,
        "open_positions": open_positions,
        "weights_pct": final_weights,
        "cash_reserve_pct": round(max(0.0, 1.0 - total_target_alloc) * 100.0, 1),
    }


def _trade_summary(trades: list[dict[str, Any]], total_days: int, turnover: np.ndarray, exposure: np.ndarray, cost_drag: np.ndarray) -> dict[str, Any]:
    count = len(trades)
    years = max((total_days - 1) / 252.0, 1.0 / 252.0)
    ann_turnover = float(np.sum(turnover)) / years * 100.0 if len(turnover) else 0.0
    avg_exposure = float(np.mean(exposure)) * 100.0 if len(exposure) else 0.0
    cost_drag_pct = (
        (1.0 - float(np.prod(np.clip(1.0 - cost_drag, 0.0, 1.0)))) * 100.0 if len(cost_drag) else 0.0
    )

    if count == 0:
        return {
            "trade_count": 0,
            "win_rate_pct": None,
            "payoff_ratio": None,
            "profit_factor": None,
            "expectancy_pct": None,
            "avg_hold_days": None,
            "ann_turnover_pct": round(ann_turnover, 1),
            "avg_exposure_pct": round(avg_exposure, 1),
            "cost_drag_pct": round(cost_drag_pct, 2),
        }

    pnls = [float(tr["pnl_pct"]) for tr in trades]
    wins = [x for x in pnls if x > 0]
    losses = [x for x in pnls if x <= 0]
    win_rate = len(wins) / count * 100.0
    avg_win = float(np.mean(wins)) if wins else 0.0
    avg_loss = abs(float(np.mean(losses))) if losses else 0.0
    payoff = (avg_win / avg_loss) if (wins and avg_loss > 1e-9) else None
    sum_win = sum(wins)
    sum_loss = abs(sum(losses))
    pf = (sum_win / sum_loss) if sum_loss > 1e-9 else (99.0 if sum_win > 0 else None)
    expectancy = float(np.mean(pnls))
    avg_hold = float(np.mean([int(tr["hold_days"]) for tr in trades]))

    return {
        "trade_count": count,
        "win_rate_pct": round(win_rate, 1),
        "payoff_ratio": _safe_round(payoff, 2),
        "profit_factor": _safe_round(pf, 2),
        "expectancy_pct": round(expectancy, 2),
        "avg_hold_days": round(avg_hold, 1),
        "ann_turnover_pct": round(ann_turnover, 1),
        "avg_exposure_pct": round(avg_exposure, 1),
        "cost_drag_pct": round(cost_drag_pct, 2),
    }


def _in_out_sample_diagnosis(dates: list[str], nav: np.ndarray, bench_nav: np.ndarray | None) -> dict[str, Any]:
    """前 2/3 样本内 vs 近 1/3 样本外切分与一致性体检徽章。"""
    n = len(nav)
    if n < 90:
        return {
            "available": False,
            "status": "insufficient",
            "label": "样本偏短（暂不切分）",
            "tone": "muted",
            "summary": "有效回测交易日少于 90 天，暂不足以区分样本内与样本外表现。",
            "split_date": None,
            "in_sample": None,
            "out_sample": None,
        }
    split_idx = int(n * 2 / 3)
    in_b = bench_nav[:split_idx] if bench_nav is not None else None
    out_b = bench_nav[split_idx:] if bench_nav is not None else None
    in_m = _compute_period_metrics(nav[:split_idx], in_b)
    out_m = _compute_period_metrics(nav[split_idx:], out_b)

    in_sh = in_m["sharpe"]
    out_sh = out_m["sharpe"]
    out_cagr = out_m["cagr_pct"]

    if out_sh is not None and in_sh is not None:
        if in_sh >= 0.3 and out_sh >= 0.4 and out_sh >= in_sh * 0.65:
            status, label, tone = "consistent", "样本外延续稳健", "positive"
            summary = f"样本外 Sharpe {out_sh:.2f}（年化 {out_cagr:+.1f}%）与样本内 {in_sh:.2f} 保持一致，未见明显拟合失效。"
        elif out_sh > in_sh and out_sh >= 0.3:
            status, label, tone = "improving", "样本外表现增强", "positive"
            summary = f"样本外 Sharpe {out_sh:.2f} 高于样本内 {in_sh:.2f}，近期行情契合度较好。"
        elif out_sh < 0.0 and in_sh > 0.3:
            status, label, tone = "degraded", "样本外明显衰减", "danger"
            summary = f"样本内 Sharpe {in_sh:.2f} 表现良好，但样本外转负至 {out_sh:.2f}，谨防策略风格失配或过拟合。"
        else:
            status, label, tone = "softening", "样本外有所转弱", "warning"
            summary = f"样本外 Sharpe {out_sh:.2f} 弱于样本内 {in_sh:.2f}，建议结合回撤与 K 线复盘观察适用环境。"
    else:
        status, label, tone = "neutral", "样本外平稳观察", "neutral"
        summary = "样本外交易波动较小或空仓时间较长，请结合总体回撤与基准对照评估。"

    return {
        "available": True,
        "status": status,
        "label": label,
        "tone": tone,
        "summary": summary,
        "split_date": dates[split_idx],
        "in_sample": {
            "start_date": dates[0],
            "end_date": dates[split_idx - 1],
            "cagr_pct": in_m["cagr_pct"],
            "max_drawdown_pct": in_m["max_drawdown_pct"],
            "sharpe": in_m["sharpe"],
        },
        "out_sample": {
            "start_date": dates[split_idx],
            "end_date": dates[-1],
            "cagr_pct": out_m["cagr_pct"],
            "max_drawdown_pct": out_m["max_drawdown_pct"],
            "sharpe": out_m["sharpe"],
        },
    }


def _build_amihud_adv_maps(
    dates: list[str],
    symbols: list[str],
    prepared_map: dict[str, PreparedSymbolData],
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray]]:
    """按对齐日期构建严格因果的 20 日 Amihud 非流动性与 20 日均成交额数组。"""
    n = len(dates)
    d_idx = {d: i for i, d in enumerate(dates)}
    amihud_map: dict[str, np.ndarray] = {}
    adv20_map: dict[str, np.ndarray] = {}
    for s in symbols:
        prep = prepared_map.get(s)
        ami_arr = np.full(n, np.nan, dtype=float)
        adv_arr = np.full(n, np.nan, dtype=float)
        if prep is not None and not prep.frame.empty:
            closes = prep.frame["close"].to_numpy(dtype=float)
            vols = pd.to_numeric(prep.frame["volume"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
            dv = closes * vols
            rets = np.abs(np.diff(closes, prepend=np.nan) / np.maximum(np.roll(closes, 1), 1e-12))
            rets[0] = np.nan
            dv_m = np.where(dv > 0, dv / 1_000_000.0, np.nan)
            raw_ami = rets / dv_m
            ami_s = pd.Series(raw_ami).rolling(20, min_periods=10).mean().to_numpy(dtype=float)
            adv_s = pd.Series(dv).rolling(20, min_periods=10).mean().to_numpy(dtype=float)
            for j, d_s in enumerate(prep.dates):
                k = d_idx.get(d_s)
                if k is not None:
                    ami_arr[k] = ami_s[j]
                    adv_arr[k] = adv_s[j]
        amihud_map[s] = ami_arr
        adv20_map[s] = adv_arr
    return amihud_map, adv20_map


def _convert_sim_to_port(
    sim: dict[str, Any],
    symbols: list[str],
) -> dict[str, Any]:
    """将 `simulate_target_weights` 撮合输出转换为 `run_backtest` 标准组合结构。"""
    if not sim.get("available"):
        return sim
    dates: list[str] = sim["dates"]
    n = len(dates)
    d_idx = {d: i for i, d in enumerate(dates)}
    closed_rt = []
    for rt in sim.get("closed_round_trips") or []:
        i0 = d_idx.get(str(rt.get("entry_date", "")), 0)
        i1 = d_idx.get(str(rt.get("exit_date", "")), i0)
        closed_rt.append(
            {
                "symbol": rt["symbol"],
                "entry_date": rt["entry_date"],
                "exit_date": rt["exit_date"],
                "entry_price": rt["entry_price"],
                "exit_price": rt["exit_price"],
                "shares": rt.get("shares"),
                "pnl_pct": rt["return_pct"],
                "hold_days": max(1, i1 - i0),
                "exit_kind": "S",
                "entry_reason": "目标权重建仓",
                "exit_reason": rt.get("exit_reason", "目标权重清仓"),
            }
        )
    # 摊平数组供 _trade_summary 使用（与经典模式同量纲）
    to_arr = np.zeros(n, dtype=float)
    cd_arr = np.zeros(n, dtype=float)
    if n > 0:
        to_arr[-1] = float(sim.get("turnover", 0.0))
        cd_arr[-1] = min(0.99, max(0.0, float(sim.get("cost_drag", 0.0))))
    wh = sim.get("weights_history") or []
    last_w = (wh[-1].get("weights") if wh else {}) or {}
    last_cash = float(wh[-1].get("cash_pct", 0.0)) if wh else 0.0
    final_weights = {s: round(float(last_w.get(s, 0.0)), 1) for s in symbols}
    return {
        "available": True,
        "dates": dates,
        "nav": sim["nav"],
        "capital_curve": sim["capital_curve"],
        "exposure": sim["exposure"],
        "turnover": to_arr,
        "cost_drag": cd_arr,
        "trades": closed_rt,
        "fill_trades": sim.get("trades") or [],
        "open_positions": sim.get("open_positions") or [],
        "weights_pct": final_weights,
        "cash_reserve_pct": round(last_cash, 1),
        "weights_history": wh,
        "capital_summary": sim.get("capital_summary"),
    }


def _run_cross_section_rotation_portfolio(
    items: list[StrategyPortfolioItem],
    prepared_map: dict[str, PreparedSymbolData],
    *,
    strategy_params: dict[str, Any],
    overlays: BacktestOverlayOptions,
    macro_by_date: dict[str, dict[str, Any]] | None,
    start_date: str | None,
    end_date: str | None,
    exec_cfg: ExecutionConfig,
    rf_daily_map: dict[str, float] | None = None,
    lot_sizes: dict[str, int] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """严格因果横截面多股轮动：每 rebalance_days 日收盘按因子排序，次日开盘等权持有 Top-N（支持双动量空仓避险）。"""
    active_items = [it for it in items if it.symbol in prepared_map]
    if not active_items:
        return {"available": False, "reason": "可用标的不足，无法执行多股轮动"}, None

    symbols = [it.symbol for it in active_items]
    all_dates = sorted({d for s in symbols for d in prepared_map[s].dates})
    if start_date:
        all_dates = [d for d in all_dates if d >= start_date]
    if end_date:
        all_dates = [d for d in all_dates if d <= end_date]
    if len(all_dates) < 20:
        return {"available": False, "reason": "所选区间对齐交易日不足 20 天，无法执行多股轮动"}, None

    n = len(all_dates)
    d_idx = {d: i for i, d in enumerate(all_dates)}

    open_map: dict[str, np.ndarray] = {}
    close_map: dict[str, np.ndarray] = {}
    valid_map: dict[str, np.ndarray] = {}
    score_map: dict[str, np.ndarray] = {}
    abs12m_map: dict[str, np.ndarray] = {}

    rank_factor = str(strategy_params.get("rank_factor", "mom_12_1"))
    top_n = max(1, min(len(symbols), int(strategy_params.get("top_n", 2))))
    rebal_days = max(5, int(strategy_params.get("rebalance_days", 21)))
    use_dual = bool(strategy_params.get("dual_momentum", True))

    for s in symbols:
        prep = prepared_map[s]
        o_arr = np.full(n, np.nan, dtype=float)
        c_arr = np.full(n, np.nan, dtype=float)
        v_arr = np.zeros(n, dtype=bool)
        sc_arr = np.full(n, np.nan, dtype=float)
        a12_arr = np.full(n, np.nan, dtype=float)

        p_closes = prep.frame["close"].to_numpy(dtype=float)
        p_opens = prep.frame["open"].to_numpy(dtype=float)
        p_len = len(p_closes)
        # 严格单向历史计算每个标的全历史上的排序分数，再按日期映射至评价区间（完整保留前置预热！）
        mom12_1 = np.full(p_len, np.nan, dtype=float)
        abs12 = np.full(p_len, np.nan, dtype=float)
        for j in range(252, p_len):
            if p_closes[j - 252] > 0:
                mom12_1[j] = p_closes[j - 21] / p_closes[j - 252] - 1.0
                abs12[j] = p_closes[j] / p_closes[j - 252] - 1.0

        log_r = np.diff(np.log(np.maximum(p_closes, 1e-12)), prepend=np.nan)
        vol60 = pd.Series(log_r).rolling(60, min_periods=45).std(ddof=1).to_numpy(dtype=float) * math.sqrt(252.0)
        res_mom = (
            prep.academic["residual_mom_z"].to_numpy(dtype=float)
            if (prep.academic is not None and "residual_mom_z" in prep.academic.columns)
            else np.full(p_len, np.nan, dtype=float)
        )

        for j, d_s in enumerate(prep.dates):
            k = d_idx.get(d_s)
            if k is None:
                continue
            o_arr[k] = p_opens[j]
            c_arr[k] = p_closes[j]
            v_arr[k] = True
            a12_arr[k] = abs12[j]
            if rank_factor == "low_vol":
                sc_arr[k] = -vol60[j] if (np.isfinite(vol60[j]) and vol60[j] > 0) else np.nan
            elif rank_factor == "residual_mom":
                sc_arr[k] = res_mom[j]
            else:
                sc_arr[k] = mom12_1[j]

        open_map[s] = o_arr
        close_map[s] = c_arr
        valid_map[s] = v_arr
        score_map[s] = sc_arr
        abs12m_map[s] = a12_arr

    rf_arr = np.array([float((rf_daily_map or {}).get(d, 0.0)) for d in all_dates], dtype=float)
    target_weights_by_day: list[dict[str, float]] = []
    reasons_by_day: list[dict[str, str]] = []
    cur_weights: dict[str, float] = {s: 0.0 for s in symbols}

    for t in range(n):
        d_s = all_dates[t]
        m_row = (macro_by_date or {}).get(d_s) if overlays.macro_headwind_defense else None
        macro_mult = 1.0
        macro_block = False
        if m_row:
            if m_row.get("macro_headwind_flag"):
                macro_block = True
            rm = m_row.get("macro_exposure_multiplier")
            if rm is not None and math.isfinite(float(rm)):
                macro_mult = max(0.0, min(1.0, float(rm)))

        if t % rebal_days == 0:
            ranked: list[tuple[float, str]] = []
            for s in symbols:
                # 跨市场节假日保护：若当日休市，最多回看近 10 日内最近一次有效交易日的严格因果因子分
                look_k = -1
                for k_back in range(t, max(-1, t - 10), -1):
                    if valid_map[s][k_back]:
                        look_k = k_back
                        break
                if look_k < 0:
                    continue
                sc = score_map[s][look_k]
                if not np.isfinite(sc):
                    continue
                ranked.append((float(sc), s))
            ranked.sort(key=lambda x: x[0], reverse=True)
            chosen: list[str] = []
            hurdle = float(rf_arr[t] * 252.0) if exec_cfg.use_dtb3_rf else 0.0
            for sc_v, s in ranked[:top_n]:
                if use_dual:
                    look_k = next((k_back for k_back in range(t, max(-1, t - 10), -1) if valid_map[s][k_back]), -1)
                    a12 = abs12m_map[s][look_k] if look_k >= 0 else np.nan
                    if not np.isfinite(a12) or a12 <= hurdle:
                        continue
                if macro_block:
                    continue
                chosen.append(s)
            slot_w = (1.0 / top_n) * macro_mult if chosen else 0.0
            next_w = {s: (slot_w if s in chosen else 0.0) for s in symbols}
            cur_weights = next_w
            reasons_by_day.append(
                {
                    s: (f"横截面轮动入选 Top-{top_n}（{rank_factor}）" if next_w[s] > 0 else "轮动调出/双动量避险转现金")
                    for s in symbols
                }
            )
            target_weights_by_day.append(dict(cur_weights))
        else:
            reasons_by_day.append({})
            # 非调仓日传 None 让既有股数自然漂移，避免每日虚假微调再平衡
            target_weights_by_day.append(None)

    amihud_map, adv20_map = _build_amihud_adv_maps(all_dates, symbols, prepared_map)
    sim = simulate_target_weights(
        all_dates,
        symbols,
        open_map,
        close_map,
        valid_map,
        target_weights_by_day,
        exec_cfg,
        reasons_by_day=reasons_by_day,
        amihud_map=amihud_map,
        adv20_map=adv20_map,
        rf_daily_series=rf_arr if (exec_cfg.use_dtb3_rf or exec_cfg.cash_interest) else None,
        lot_sizes=lot_sizes,
    )
    port = _convert_sim_to_port(sim, symbols)
    return port, None


def _run_portfolio_pass(
    items: list[StrategyPortfolioItem],
    default_strategy: StrategyId,
    prepared_map: dict[str, PreparedSymbolData],
    *,
    weight_mode: str,
    rebalance: str,
    cost_bps: float,
    strategy_params: dict[str, Any],
    overlays: BacktestOverlayOptions,
    macro_by_date: dict[str, dict[str, Any]] | None,
    start_date: str | None,
    end_date: str | None,
    replay_symbol: str | None = None,
    exec_cfg: ExecutionConfig | None = None,
    rf_daily_map: dict[str, float] | None = None,
    lot_sizes: dict[str, int] | None = None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    eff_cfg = exec_cfg or ExecutionConfig(cost_bps=cost_bps)
    has_per_stock = any(it.strategy_id is not None and it.strategy_id != default_strategy for it in items)
    if default_strategy == "cross_section_rotation" and not has_per_stock and len(items) >= 2:
        return _run_cross_section_rotation_portfolio(
            items,
            prepared_map,
            strategy_params=strategy_params,
            overlays=overlays,
            macro_by_date=macro_by_date,
            start_date=start_date,
            end_date=end_date,
            exec_cfg=eff_cfg,
            rf_daily_map=rf_daily_map,
            lot_sizes=lot_sizes,
        )

    leg_results: dict[str, dict[str, Any]] = {}
    replay_out: dict[str, Any] | None = None
    for it in items:
        prep = prepared_map.get(it.symbol)
        if prep is None:
            continue
        sid = it.strategy_id or default_strategy
        want_rep = bool(replay_symbol and it.symbol == replay_symbol)
        res = run_single_asset_strategy(
            prep,
            sid,
            cost_bps=cost_bps,
            params=strategy_params,
            overlays=overlays,
            macro_by_date=macro_by_date,
            start_date=start_date,
            end_date=end_date,
            include_replay=want_rep,
        )
        leg_results[it.symbol] = res
        if want_rep and res.get("replay"):
            replay_out = res["replay"]

    use_real_exec = (
        eff_cfg.fee_model != "fixed_bps"
        or eff_cfg.share_rounding != "fractional"
        or eff_cfg.slippage_mode != "none"
        or eff_cfg.cash_interest
    )
    if use_real_exec:
        active_items = [it for it in items if leg_results.get(it.symbol, {}).get("available")]
        if not active_items:
            return {"available": False, "reason": "所选标的均缺少足够历史数据"}, replay_out
        symbols = [it.symbol for it in active_items]
        timeline = sorted({d for it in active_items for d in leg_results[it.symbol]["dates"]})
        n = len(timeline)
        d_idx = {d: i for i, d in enumerate(timeline)}

        if weight_mode == "custom":
            raw_w = np.array([max(0.0, float(it.weight)) for it in active_items], dtype=float)
            s_w = float(raw_w.sum())
            base_w = raw_w / s_w if s_w > 1.0 else (raw_w if s_w > 0 else np.full(len(active_items), 1.0 / len(active_items)))
        else:
            base_w = np.full(len(active_items), 1.0 / len(active_items), dtype=float)

        open_map: dict[str, np.ndarray] = {}
        close_map: dict[str, np.ndarray] = {}
        valid_map: dict[str, np.ndarray] = {}
        pos_map: dict[str, np.ndarray] = {}
        vol60_map: dict[str, np.ndarray] = {}
        for j, it in enumerate(active_items):
            s = it.symbol
            prep = prepared_map[s]
            leg = leg_results[s]
            o_arr = np.full(n, np.nan, dtype=float)
            c_arr = np.full(n, np.nan, dtype=float)
            v_arr = np.zeros(n, dtype=bool)
            p_arr = np.full(n, np.nan, dtype=float)
            v60_arr = np.full(n, np.nan, dtype=float)
            p_o = prep.frame["open"].to_numpy(dtype=float)
            p_c = prep.frame["close"].to_numpy(dtype=float)
            log_r = np.diff(np.log(np.maximum(p_c, 1e-12)), prepend=np.nan)
            p_v60 = pd.Series(log_r).rolling(60, min_periods=30).std(ddof=1).to_numpy(dtype=float) * math.sqrt(252.0) * 100.0
            for idx_p, d_s in enumerate(prep.dates):
                k = d_idx.get(d_s)
                if k is not None:
                    o_arr[k] = p_o[idx_p]
                    c_arr[k] = p_c[idx_p]
                    v_arr[k] = True
                    v60_arr[k] = p_v60[idx_p]
            leg_pos = leg["positions"]
            for idx_l, d_s in enumerate(leg["dates"]):
                k = d_idx.get(d_s)
                if k is not None:
                    nxt = idx_l + 1 if idx_l + 1 < len(leg_pos) else idx_l
                    p_arr[k] = float(leg_pos[nxt])
            # 跨市场节假日保护：休市日沿用最近有效交易日持仓意图（上市前为 0.0），绝不置零引发虚假清仓
            last_p = 0.0
            for k in range(n):
                if np.isfinite(p_arr[k]):
                    last_p = float(p_arr[k])
                else:
                    p_arr[k] = last_p
            open_map[s] = o_arr
            close_map[s] = c_arr
            valid_map[s] = v_arr
            pos_map[s] = p_arr
            vol60_map[s] = v60_arr

        rebal_set = _rebalance_dates(timeline, rebalance)
        target_weights_by_day: list[dict[str, float] | None] = []
        prev_pos_sig: tuple[float, ...] | None = None
        for t in range(n):
            cur_pos_sig = tuple(round(float(pos_map[s][t]), 6) for s in symbols)
            need_rebal = (t == 0) or (cur_pos_sig != prev_pos_sig) or (t in rebal_set)
            prev_pos_sig = cur_pos_sig
            if not need_rebal:
                target_weights_by_day.append(None)
                continue
            if weight_mode == "inv_vol":
                vols = np.array([vol60_map[s][t] for s in symbols], dtype=float)
                inv_v = np.where(np.isfinite(vols) & (vols > 0.5), 1.0 / vols, 0.0)
                w_vec = (inv_v / float(inv_v.sum())) if float(inv_v.sum()) > 0 else base_w
            else:
                w_vec = base_w
            target_weights_by_day.append(
                {symbols[j]: float(w_vec[j] * pos_map[symbols[j]][t]) for j in range(len(symbols))}
            )
        amihud_map, adv20_map = _build_amihud_adv_maps(timeline, symbols, prepared_map)
        rf_arr = np.array([float((rf_daily_map or {}).get(d, 0.0)) for d in timeline], dtype=float)
        sim = simulate_target_weights(
            timeline,
            symbols,
            open_map,
            close_map,
            valid_map,
            target_weights_by_day,
            eff_cfg,
            amihud_map=amihud_map,
            adv20_map=adv20_map,
            rf_daily_series=rf_arr if (eff_cfg.use_dtb3_rf or eff_cfg.cash_interest) else None,
            lot_sizes=lot_sizes,
        )
        return _convert_sim_to_port(sim, symbols), replay_out

    port = _simulate_portfolio_from_legs(
        items,
        leg_results,
        prepared_map,
        weight_mode=weight_mode,
        rebalance=rebalance,
        cost_bps=cost_bps,
    )
    if port.get("available"):
        # 经典固定 bps 快速路径同步生成轻量真实资金摘要与每日仓位堆叠，保证前后端结构一致
        nav_arr: np.ndarray = port["nav"]
        init_cap = max(100.0, float(eff_cfg.initial_capital))
        final_cap = float(nav_arr[-1]) * init_cap if len(nav_arr) else init_cap
        cd_pct = (1.0 - float(np.prod(np.clip(1.0 - port["cost_drag"], 0.0, 1.0)))) * 100.0 if len(port["cost_drag"]) else 0.0
        est_fee = init_cap * cd_pct / 100.0
        tl = port["dates"]
        active_syms = [it.symbol for it in items if leg_results.get(it.symbol, {}).get("available")]
        m_cnt = len(active_syms)
        eq_share = (1.0 - port["cash_reserve_pct"] / 100.0) / max(1, m_cnt)
        pos_lookup = {
            s: dict(zip(leg_results[s]["dates"], leg_results[s]["positions"]))
            for s in active_syms
        }
        close_lookup = {
            s: dict(zip(prepared_map[s].dates, prepared_map[s].frame["close"].to_numpy(dtype=float)))
            for s in active_syms
        }
        wh: list[dict[str, Any]] = []
        step_wh = max(1, len(tl) // 260)
        for idx_t in range(0, len(tl), step_wh):
            d_s = tl[idx_t]
            eq_now = float(nav_arr[idx_t]) * init_cap if idx_t < len(nav_arr) else init_cap
            w_row: dict[str, float] = {}
            sh_row: dict[str, float] = {}
            tot_w = 0.0
            for s in active_syms:
                pv = float(pos_lookup[s].get(d_s, 0.0))
                w_pct = round(pv * eq_share * 100.0, 2)
                if w_pct > 0.0:
                    w_row[s] = w_pct
                    tot_w += w_pct
                    px = float(close_lookup[s].get(d_s, 0.0))
                    if px > 0.0:
                        sh_row[s] = round((eq_now * (w_pct / 100.0)) / px, 4)
            cash_pct_now = round(max(0.0, 100.0 - tot_w), 2)
            wh.append(
                {
                    "date": d_s,
                    "cash_pct": cash_pct_now,
                    "cash": round(eq_now * cash_pct_now / 100.0, 2),
                    "weights": w_row,
                    "shares": sh_row,
                }
            )
        if tl and (not wh or wh[-1]["date"] != tl[-1]):
            d_s = tl[-1]
            eq_now = float(nav_arr[-1]) * init_cap if len(nav_arr) else init_cap
            w_row = {s: round(float(pos_lookup[s].get(d_s, 0.0)) * eq_share * 100.0, 2) for s in active_syms}
            w_row = {k: v for k, v in w_row.items() if v > 0.0}
            sh_row = {}
            for s, wp in w_row.items():
                px = float(close_lookup[s].get(d_s, 0.0))
                if px > 0.0:
                    sh_row[s] = round((eq_now * (wp / 100.0)) / px, 4)
            cash_pct_now = round(max(0.0, 100.0 - sum(w_row.values())), 2)
            wh.append(
                {
                    "date": d_s,
                    "cash_pct": cash_pct_now,
                    "cash": round(eq_now * cash_pct_now / 100.0, 2),
                    "weights": w_row,
                    "shares": sh_row,
                }
            )
        port["weights_history"] = wh
        port["capital_summary"] = {
            "initial_capital": round(init_cap, 2),
            "final_capital": round(final_cap, 2),
            "net_profit": round(final_cap - init_cap, 2),
            "ending_cash": round(final_cap * (1.0 - float(port["exposure"][-1])), 2) if len(port["exposure"]) else round(final_cap, 2),
            "ending_cash_pct": round((1.0 - float(port["exposure"][-1])) * 100.0, 2) if len(port["exposure"]) else 100.0,
            "commission_total": round(est_fee, 2),
            "slippage_total": 0.0,
            "total_cost": round(est_fee, 2),
            "cost_pct_of_initial": round(cd_pct, 2),
            "cash_interest_total": 0.0,
            "fee_model": eff_cfg.fee_model,
            "fee_model_label": FEE_MODEL_LABELS.get(eff_cfg.fee_model, eff_cfg.fee_model),
            "share_rounding": eff_cfg.share_rounding,
            "share_rounding_label": SHARE_ROUNDING_LABELS.get(eff_cfg.share_rounding, eff_cfg.share_rounding),
            "slippage_mode": eff_cfg.slippage_mode,
            "slippage_mode_label": SLIPPAGE_MODE_LABELS.get(eff_cfg.slippage_mode, eff_cfg.slippage_mode),
            "use_dtb3_rf": eff_cfg.use_dtb3_rf,
            "cash_interest": eff_cfg.cash_interest,
            "leverage_clamped_days": 0,
            "unfilled_lot_events": 0,
        }
    return port, replay_out


def run_backtest(
    request: BacktestRequest,
    frames_by_symbol: dict[str, pd.DataFrame],
    *,
    benchmark_frames: dict[str, pd.DataFrame] | None = None,
    fred_bundle: dict | None = None,
    names_by_symbol: dict[str, str] | None = None,
    lot_sizes: dict[str, int] | None = None,
) -> dict[str, Any]:
    """策略与组合回测统一主入口，输出首屏 4 项白话成绩单 + 净值曲线 + 单股 K 线复盘 + 二级专业报告。"""
    bm_frames = benchmark_frames or {}
    names = names_by_symbol or {}

    norm_items: list[StrategyPortfolioItem] = []
    seen: set[str] = set()
    for it in request.items:
        sym = normalize_symbol(it.symbol)
        if sym in seen:
            continue
        seen.add(sym)
        norm_items.append(
            StrategyPortfolioItem(symbol=sym, weight=it.weight, strategy_id=it.strategy_id)
        )
    if not norm_items:
        return {"available": False, "reason": "请至少选择 1 只标的后再运行回测"}

    ov = request.overlays
    need_academic = any(
        (
            ov.residual_mom_positive,
            ov.avoid_fip_jump,
            ov.avoid_max5_lottery,
            ov.avoid_tug_of_war,
            ov.vol_target_sizing,
        )
    ) or (
        any((it.strategy_id or request.strategy_id) == "cross_section_rotation" for it in norm_items)
        and str(request.strategy_params.get("rank_factor", "mom_12_1")) == "residual_mom"
    )
    spy_frame = bm_frames.get("SPY.US")
    if spy_frame is None:
        spy_frame = frames_by_symbol.get("SPY.US")

    # 判断需要哪些前置引擎（按单股按需计算，避免 20 股组合冗余计算 19 份筹码分布）
    replay_sym = normalize_symbol(request.include_replay_symbol) if request.include_replay_symbol else norm_items[0].symbol
    if replay_sym not in seen:
        replay_sym = norm_items[0].symbol

    prepared_map: dict[str, PreparedSymbolData] = {}
    missing_symbols: list[str] = []
    for it in norm_items:
        f = frames_by_symbol.get(it.symbol)
        if f is None:
            f = bm_frames.get(it.symbol)
        leg_sid = it.strategy_id or request.strategy_id
        leg_need_levels = (leg_sid == "level_band") or (it.symbol == replay_sym)
        leg_need_wave = leg_need_levels or (leg_sid in {"wave_pullback", "wave_breakout"})
        prep = prepare_symbol_data(
            it.symbol,
            f,
            spy_frame=spy_frame,
            need_wave=leg_need_wave,
            need_levels=leg_need_levels,
            need_academic=need_academic,
        )
        if prep is None:
            missing_symbols.append(it.symbol)
        else:
            prepared_map[it.symbol] = prep

    if not prepared_map:
        return {
            "available": False,
            "reason": f"未能获取到足够的历史前复权日线（{', '.join(missing_symbols)}），请检查标的或稍后重试",
        }

    # 仅在开启宏观避险时计算严格按发布时刻截断的因果宏观表
    macro_by_date: dict[str, dict[str, Any]] | None = None
    if ov.macro_headwind_defense:
        all_dates = sorted({d for prep in prepared_map.values() for d in prep.dates})
        m_df = rolling_macro_regime(fred_bundle, bm_frames, all_dates)
        macro_by_date = {
            str(row["date"]): {
                "macro_available": bool(row["macro_available"]),
                "quadrant_code": str(row["quadrant_code"]),
                "red_count": int(row["red_count"]),
                "macro_headwind_flag": bool(row["macro_headwind_flag"]),
                "macro_exposure_multiplier": float(row["macro_exposure_multiplier"]),
            }
            for _, row in m_df.iterrows()
        }

    available_start_date = min(p.dates[0] for p in prepared_map.values() if p.dates)
    available_end_date = max(p.dates[-1] for p in prepared_map.values() if p.dates)

    if request.session_mode == "extended_24h":
        return {
            "available": False,
            "reason": (
                "当前免费免代理公开数据源（东方财富/腾讯）仅提供常规盘前复权日线，缺少历史 23h/盘前/盘后/夜盘分时 K 线；"
                "系统严禁用日线或实时快照伪造盘外成交，请使用 regular_daily 常规盘日线模式。"
            ),
        }

    exec_cfg = ExecutionConfig(
        initial_capital=request.initial_capital,
        fee_model=request.fee_model,
        cost_bps=request.cost_bps,
        share_rounding=request.share_rounding,
        slippage_mode=request.slippage_mode,
        slippage_bps=request.slippage_bps,
        use_dtb3_rf=request.use_dtb3_rf,
        cash_interest=request.cash_interest,
        qty_step=request.qty_step,
        custom_commission_bps=request.custom_commission_bps,
        custom_min_fee=request.custom_min_fee,
        custom_sell_stamp_bps=request.custom_sell_stamp_bps,
        custom_per_share_fee=request.custom_per_share_fee,
        custom_fee=request.custom_fee if request.fee_model == "custom" else None,
    )
    all_union_dates = sorted({d for prep in prepared_map.values() for d in prep.dates})
    rf_daily_map = (
        dtb3_daily_rate_map(fred_bundle, all_union_dates)
        if (request.use_dtb3_rf or request.cash_interest)
        else {}
    )

    # 1. 主策略组合回测
    port, replay = _run_portfolio_pass(
        norm_items,
        request.strategy_id,
        prepared_map,
        weight_mode=request.weight_mode,
        rebalance=request.rebalance,
        cost_bps=request.cost_bps,
        strategy_params=request.strategy_params,
        overlays=ov,
        macro_by_date=macro_by_date,
        start_date=request.start_date,
        end_date=request.end_date,
        replay_symbol=replay_sym,
        exec_cfg=exec_cfg,
        rf_daily_map=rf_daily_map,
        lot_sizes=lot_sizes,
    )
    if not port.get("available"):
        return {"available": False, "reason": port.get("reason", "回测样本不足")}

    # 将真实组合撮合的每日持股数与单笔成交股数回填到 K 线买卖复盘（replay）与成交明细（trades）
    fill_trades_all = port.get("fill_trades") or []
    fill_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ft in fill_trades_all:
        fk = (str(ft.get("symbol", "")), str(ft.get("date", "")), str(ft.get("side", "")).upper())
        if fk in fill_map:
            prev_f = fill_map[fk]
            fill_map[fk] = {
                **prev_f,
                "shares": round(float(prev_f.get("shares") or 0.0) + float(ft.get("shares") or 0.0), 4),
                "fee": round(float(prev_f.get("fee") or 0.0) + float(ft.get("fee") or 0.0), 4),
            }
        else:
            fill_map[fk] = dict(ft)

    wh_all = port.get("weights_history") or []
    if replay and isinstance(replay, dict):
        r_sym = str(replay.get("symbol") or "")
        sh_by_date = {
            str(pt.get("date", "")): float((pt.get("shares") or {}).get(r_sym, 0.0))
            for pt in wh_all
        }
        w_by_date = {
            str(pt.get("date", "")): float((pt.get("weights") or {}).get(r_sym, 0.0))
            for pt in wh_all
        }
        # 若存在真实逐笔成交（PortfolioLedger 路径），直接按成交流水逐日还原精确持股数（不受 weights_history 抽稀影响）
        sym_fills_by_date: dict[str, float] = {}
        has_ledger_fills = False
        for ft in fill_trades_all:
            if str(ft.get("symbol", "")) != r_sym:
                continue
            has_ledger_fills = True
            fd = str(ft.get("date", ""))
            delta = float(ft.get("shares") or 0.0)
            if str(ft.get("side", "")).upper() != "BUY":
                delta = -delta
            sym_fills_by_date[fd] = sym_fills_by_date.get(fd, 0.0) + delta

        cur_sh = 0.0
        last_w = 0.0
        bar_shares_by_date: dict[str, float] = {}
        prev_bar_shares: dict[str, float] = {}
        prev_sh = 0.0
        for bar in replay.get("bars") or []:
            bd = str(bar.get("date", ""))
            prev_bar_shares[bd] = prev_sh
            if has_ledger_fills:
                if bd in sym_fills_by_date:
                    cur_sh = max(0.0, cur_sh + sym_fills_by_date[bd])
                bar_sh = round(cur_sh, 4) if cur_sh > 1e-6 else 0.0
            else:
                if bd in sh_by_date:
                    cur_sh = sh_by_date[bd]
                bar_sh = round(cur_sh, 4) if (cur_sh > 1e-6 and float(bar.get("position") or 0.0) > 1e-6) else 0.0
            bar["shares"] = bar_sh
            bar_shares_by_date[bd] = bar_sh
            prev_sh = bar_sh
            if bd in w_by_date:
                last_w = w_by_date[bd]
            if bar_sh > 1e-6 and last_w > 0.0:
                bar["weight_pct"] = round(last_w, 2)
            elif bar_sh <= 1e-6:
                bar["weight_pct"] = 0.0

        for ev in replay.get("events") or []:
            ed = str(ev.get("date", ""))
            side = "BUY" if str(ev.get("kind", "")) == "B" else "SELL"
            matched_ft = fill_map.get((r_sym, ed, side))
            if matched_ft is not None:
                ev["shares"] = round(float(matched_ft.get("shares") or 0.0), 4)
                ev["fee"] = round(float(matched_ft.get("fee") or 0.0), 4)
            elif side == "BUY" and bar_shares_by_date.get(ed, 0.0) > 1e-6:
                ev["shares"] = round(bar_shares_by_date[ed], 4)
            elif side == "SELL" and prev_bar_shares.get(ed, 0.0) > 1e-6:
                ev["shares"] = round(prev_bar_shares[ed], 4)

    for tr in port.get("trades") or []:
        if tr.get("shares") is None:
            sym_t = str(tr.get("symbol", ""))
            ft_exit = fill_map.get((sym_t, str(tr.get("exit_date", "")), "SELL"))
            ft_entry = fill_map.get((sym_t, str(tr.get("entry_date", "")), "BUY"))
            if ft_exit is not None:
                tr["shares"] = round(float(ft_exit.get("shares") or 0.0), 4)
            elif ft_entry is not None:
                tr["shares"] = round(float(ft_entry.get("shares") or 0.0), 4)

    dates: list[str] = port["dates"]
    strat_nav: np.ndarray = port["nav"]
    rf_series = (
        np.array([float(rf_daily_map.get(d, 0.0)) for d in dates], dtype=float)
        if request.use_dtb3_rf and rf_daily_map
        else None
    )

    # 2. 同组合买入持有基线对照（关闭一切增强，与主策略完全同标的同权重同起止日）
    bh_items = [StrategyPortfolioItem(symbol=it.symbol, weight=it.weight, strategy_id="buy_and_hold") for it in norm_items]
    bh_port, _ = _run_portfolio_pass(
        bh_items,
        "buy_and_hold",
        prepared_map,
        weight_mode=request.weight_mode,
        rebalance=request.rebalance,
        cost_bps=request.cost_bps,
        strategy_params={},
        overlays=BacktestOverlayOptions(),
        macro_by_date=None,
        start_date=dates[0],
        end_date=dates[-1],
        replay_symbol=None,
        exec_cfg=exec_cfg,
        rf_daily_map=rf_daily_map,
        lot_sizes=lot_sizes,
    )
    bh_nav = bh_port["nav"] if (bh_port.get("available") and len(bh_port["nav"]) == len(dates)) else None

    # 3. 大盘基准对照（SPY / QQQ / 60-40）
    bench_nav, bench_label = _align_benchmark(request.benchmark, dates, {**frames_by_symbol, **bm_frames})

    metrics = _compute_period_metrics(strat_nav, bench_nav, rf_daily_series=rf_series)
    bh_metrics = _compute_period_metrics(bh_nav, bench_nav, rf_daily_series=rf_series) if bh_nav is not None else None
    bench_metrics = _compute_period_metrics(bench_nav, None, rf_daily_series=rf_series) if bench_nav is not None else None
    trade_stats = _trade_summary(port["trades"], len(dates), port["turnover"], port["exposure"], port["cost_drag"])
    split_diag = _in_out_sample_diagnosis(dates, strat_nav, bench_nav)

    excess_vs_bh = (
        round(metrics["total_return_pct"] - bh_metrics["total_return_pct"], 2)
        if (metrics["total_return_pct"] is not None and bh_metrics and bh_metrics["total_return_pct"] is not None)
        else None
    )
    excess_vs_bench = (
        round(metrics["total_return_pct"] - bench_metrics["total_return_pct"], 2)
        if (metrics["total_return_pct"] is not None and bench_metrics and bench_metrics["total_return_pct"] is not None)
        else None
    )

    # 4. 净值与回撤曲线序列
    s_norm = strat_nav / max(float(strat_nav[0]), 1e-12)
    s_dd = (s_norm / np.maximum.accumulate(s_norm) - 1.0) * 100.0
    bh_norm = (bh_nav / max(float(bh_nav[0]), 1e-12)) if bh_nav is not None else None
    bh_dd = ((bh_norm / np.maximum.accumulate(bh_norm) - 1.0) * 100.0) if bh_norm is not None else None
    bm_norm = (bench_nav / max(float(bench_nav[0]), 1e-12)) if bench_nav is not None else None
    bm_dd = ((bm_norm / np.maximum.accumulate(bm_norm) - 1.0) * 100.0) if bm_norm is not None else None

    equity_curve = []
    for i, d_s in enumerate(dates):
        equity_curve.append(
            {
                "date": d_s,
                "strategy": round(float(s_norm[i]), 4),
                "strategy_dd_pct": round(float(s_dd[i]), 2),
                "buy_hold": round(float(bh_norm[i]), 4) if bh_norm is not None else None,
                "buy_hold_dd_pct": round(float(bh_dd[i]), 2) if bh_dd is not None else None,
                "benchmark": round(float(bm_norm[i]), 4) if bm_norm is not None else None,
                "benchmark_dd_pct": round(float(bm_dd[i]), 2) if bm_dd is not None else None,
                "exposure_pct": round(float(port["exposure"][i]) * 100.0, 1),
            }
        )

    monthly_matrix, yearly_returns = _monthly_yearly_matrix(dates, strat_nav)
    rolling_12m = _rolling_12m_series(dates, strat_nav)

    # 5. 开启任意增强层时，输出样本内/样本外逐层边际贡献对照表（基线 = 全关）
    marginal_overlays: list[dict[str, Any]] = []
    if request.compute_marginal_overlays and ov.any_enabled():
        base_port, _ = _run_portfolio_pass(
            norm_items,
            request.strategy_id,
            prepared_map,
            weight_mode=request.weight_mode,
            rebalance=request.rebalance,
            cost_bps=request.cost_bps,
            strategy_params=request.strategy_params,
            overlays=BacktestOverlayOptions(),
            macro_by_date=None,
            start_date=dates[0],
            end_date=dates[-1],
            replay_symbol=None,
        )
        if base_port.get("available"):
            b_nav = base_port["nav"]
            b_m = _compute_period_metrics(b_nav, bench_nav)
            b_tr = _trade_summary(base_port["trades"], len(b_nav), base_port["turnover"], base_port["exposure"], base_port["cost_drag"])
            b_split = _in_out_sample_diagnosis(base_port["dates"], b_nav, bench_nav)
            enabled_keys = [spec["key"] for spec in OVERLAY_SPECS if getattr(ov, spec["key"], False)]
            spec_by_key = {spec["key"]: spec for spec in OVERLAY_SPECS}
            for key in enabled_keys:
                single_ov = BacktestOverlayOptions(**{key: True})
                s_port, _ = _run_portfolio_pass(
                    norm_items,
                    request.strategy_id,
                    prepared_map,
                    weight_mode=request.weight_mode,
                    rebalance=request.rebalance,
                    cost_bps=request.cost_bps,
                    strategy_params=request.strategy_params,
                    overlays=single_ov,
                    macro_by_date=macro_by_date if key == "macro_headwind_defense" else None,
                    start_date=dates[0],
                    end_date=dates[-1],
                    replay_symbol=None,
                )
                if not s_port.get("available"):
                    continue
                s_m = _compute_period_metrics(s_port["nav"], bench_nav)
                s_tr = _trade_summary(s_port["trades"], len(s_port["nav"]), s_port["turnover"], s_port["exposure"], s_port["cost_drag"])
                s_split = _in_out_sample_diagnosis(s_port["dates"], s_port["nav"], bench_nav)

                def _diff(a: float | None, b: float | None, dig: int = 2) -> float | None:
                    if a is None or b is None:
                        return None
                    return round(a - b, dig)

                marginal_overlays.append(
                    {
                        "key": key,
                        "label": spec_by_key[key]["label"],
                        "group": spec_by_key[key]["group"],
                        "delta_cagr_pct": _diff(s_m["cagr_pct"], b_m["cagr_pct"], 2),
                        "delta_max_dd_pct": _diff(s_m["max_drawdown_pct"], b_m["max_drawdown_pct"], 2),
                        "delta_sharpe": _diff(s_m["sharpe"], b_m["sharpe"], 2),
                        "delta_turnover_pct": _diff(s_tr["ann_turnover_pct"], b_tr["ann_turnover_pct"], 1),
                        "in_sample_delta_sharpe": _diff(
                            (s_split.get("in_sample") or {}).get("sharpe"),
                            (b_split.get("in_sample") or {}).get("sharpe"),
                            2,
                        ),
                        "out_sample_delta_sharpe": _diff(
                            (s_split.get("out_sample") or {}).get("sharpe"),
                            (b_split.get("out_sample") or {}).get("sharpe"),
                            2,
                        ),
                    }
                )

    # 6. 可选关键参数 ±20% 稳健性体检
    robustness: list[dict[str, Any]] = []
    rob_param = STRATEGY_BY_ID.get(request.strategy_id, {}).get("robustness_param")
    if request.compute_robustness and rob_param:
        base_val = float(
            request.strategy_params.get(
                rob_param,
                STRATEGY_BY_ID[request.strategy_id]["default_params"][rob_param],
            )
        )
        for tag, mult in [("-20%", 0.8), ("基准", 1.0), ("+20%", 1.2)]:
            val = round(base_val * mult, 2)
            r_port, _ = _run_portfolio_pass(
                norm_items,
                request.strategy_id,
                prepared_map,
                weight_mode=request.weight_mode,
                rebalance=request.rebalance,
                cost_bps=request.cost_bps,
                strategy_params={**request.strategy_params, rob_param: val},
                overlays=ov,
                macro_by_date=macro_by_date,
                start_date=dates[0],
                end_date=dates[-1],
                replay_symbol=None,
            )
            if r_port.get("available"):
                rm = _compute_period_metrics(r_port["nav"], bench_nav)
                robustness.append(
                    {
                        "param": rob_param,
                        "shift": tag,
                        "value": val,
                        "cagr_pct": rm["cagr_pct"],
                        "max_drawdown_pct": rm["max_drawdown_pct"],
                        "sharpe": rm["sharpe"],
                    }
                )

    strat_meta = STRATEGY_BY_ID.get(request.strategy_id, {})
    items_summary = [
        {
            "symbol": it.symbol,
            "name": names.get(it.symbol, it.symbol),
            "strategy_id": it.strategy_id or request.strategy_id,
            "strategy_name": STRATEGY_BY_ID.get(it.strategy_id or request.strategy_id, {}).get("name", ""),
            "weight_pct": port["weights_pct"].get(it.symbol),
            "available": it.symbol in prepared_map,
        }
        for it in norm_items
    ]

    date_notes: list[str] = []
    if request.start_date:
        try:
            d_req = date.fromisoformat(request.start_date)
            d_act = date.fromisoformat(dates[0])
            if (d_act - d_req).days > 5:
                date_notes.append(f"标的最早可用日线始于 {dates[0]}，已自动对齐起点")
        except ValueError:
            pass
    if request.end_date:
        try:
            d_req_e = date.fromisoformat(request.end_date)
            d_act_e = date.fromisoformat(dates[-1])
            if (d_req_e - d_act_e).days > 5:
                date_notes.append(f"标的最新已确认日线截至 {dates[-1]}，已自动对齐终点")
        except ValueError:
            pass
    date_adjusted_note = "；".join(date_notes) if date_notes else None

    data_notes: list[str] = []
    # 1) 未复权拆股断点提醒
    for sym, prep in prepared_map.items():
        gaps = detect_unadjusted_split_gaps(prep.frame, market=market_for(sym))
        if gaps:
            data_notes.append(
                f"{sym} 历史日线在 {gaps[-1]['date']} 存在疑似未复权拆股断点（比例 {gaps[-1]['open_ratio']:.2f}），建议在设置中刷新干净复权源"
            )
    # 2) SPY 自身残差动量缺失差异说明
    if "SPY.US" in prepared_map and ov.residual_mom_positive:
        data_notes.append(
            "SPY.US 相对自身无特质残差动量（residual_mom_z 恒为缺失）：增强开关「残差动量 > 0」在缺值时放行"
        )
    # 3) 宏观数据缺失显式提示（绝不把未知当成风险解除）
    if ov.macro_headwind_defense and macro_by_date is not None:
        unavail_days = sum(1 for d_s in dates if not (macro_by_date.get(d_s) or {}).get("macro_available"))
        if unavail_days > 0:
            data_notes.append(
                f"宏观数据在 {unavail_days}/{len(dates)} 个交易日缺失，缺失日不视为风险解除"
            )
    # 4) 稀疏成交样本量提示
    avg_exposure_pct = round(max(0.0, 100.0 - float(port["cash_reserve_pct"])), 1)
    sparse_signal = bool(
        request.strategy_id != "buy_and_hold"
        and (trade_stats["trade_count"] <= 3 or avg_exposure_pct < 10.0)
    )
    if sparse_signal:
        data_notes.append(
            f"当前策略信号偏稀少（已平仓 {trade_stats['trade_count']} 次 · 平均在场 {avg_exposure_pct:.1f}%），回撤偏低可能源于长时间空仓，请结合多起点回测审慎评估"
        )

    eff_sids = {it["strategy_id"] for it in items_summary if it.get("available")}
    default_display_name = (
        f"分股策略组合（{len([it for it in items_summary if it.get('available')])}只）"
        if len(eff_sids) > 1
        else strat_meta.get("name", request.strategy_id)
    )

    return {
        "available": True,
        "version": BACKTEST_VERSION,
        "name": request.name or default_display_name,
        "strategy_id": request.strategy_id,
        "strategy_name": strat_meta.get("name", request.strategy_id),
        "benchmark": request.benchmark,
        "benchmark_label": bench_label,
        "weight_mode": request.weight_mode,
        "rebalance": request.rebalance,
        "cost_bps": request.cost_bps,
        "start_date": dates[0],
        "end_date": dates[-1],
        "available_start_date": available_start_date,
        "available_end_date": available_end_date,
        "requested_start_date": request.start_date,
        "requested_end_date": request.end_date,
        "date_adjusted_note": date_adjusted_note,
        "data_notes": data_notes,
        "sparse_signal": sparse_signal,
        "trading_days": len(dates),
        "missing_symbols": missing_symbols,
        "items": items_summary,
        "cash_reserve_pct": port["cash_reserve_pct"],
        "avg_exposure_pct": avg_exposure_pct,
        "overlays_enabled": [spec["label"] for spec in OVERLAY_SPECS if getattr(ov, spec["key"], False)],
        "headline": {
            "total_return_pct": metrics["total_return_pct"],
            "cagr_pct": metrics["cagr_pct"],
            "excess_vs_buy_hold_pct": excess_vs_bh,
            "excess_vs_benchmark_pct": excess_vs_bench,
            "buy_hold_total_return_pct": bh_metrics["total_return_pct"] if bh_metrics else None,
            "benchmark_total_return_pct": bench_metrics["total_return_pct"] if bench_metrics else None,
            "max_drawdown_pct": metrics["max_drawdown_pct"],
            "max_underwater_days": metrics["max_underwater_days"],
            "trade_count": trade_stats["trade_count"],
            "win_rate_pct": trade_stats["win_rate_pct"],
            "payoff_ratio": trade_stats["payoff_ratio"],
            "avg_hold_days": trade_stats["avg_hold_days"],
            "avg_exposure_pct": avg_exposure_pct,
            "split_status": split_diag["status"],
            "split_label": split_diag["label"],
            "split_tone": split_diag["tone"],
        },
        "metrics": metrics,
        "buy_hold_metrics": bh_metrics,
        "benchmark_metrics": bench_metrics,
        "trade_stats": trade_stats,
        "split_diagnosis": split_diag,
        "equity_curve": equity_curve,
        "monthly_matrix": monthly_matrix,
        "yearly_returns": yearly_returns,
        "rolling_12m": rolling_12m,
        "marginal_overlays": marginal_overlays,
        "robustness": robustness,
        "trades": port["trades"][-120:],
        "open_positions": port["open_positions"],
        "replay": replay,
        "weights_history": port.get("weights_history") or [],
        "capital_summary": port.get("capital_summary"),
        "fill_trades": (port.get("fill_trades") or [])[-160:],
        "macro_vintage_note": MACRO_VINTAGE_NOTE if ov.macro_headwind_defense else "",
        "disclaimer": BACKTEST_DISCLAIMER,
    }


def compare_backtests(
    runs: list[BacktestRequest],
    frames_by_symbol: dict[str, pd.DataFrame],
    *,
    benchmark_frames: dict[str, pd.DataFrame] | None = None,
    fred_bundle: dict | None = None,
    names_by_symbol: dict[str, str] | None = None,
) -> dict[str, Any]:
    """多方案/多组合同屏对比（净值曲线对齐同一起点 + 核心成绩单横向 PK）。"""
    results: list[dict[str, Any]] = []
    for idx, req in enumerate(runs):
        res = run_backtest(
            req.model_copy(update={"compute_marginal_overlays": False, "compute_robustness": False}),
            frames_by_symbol,
            benchmark_frames=benchmark_frames,
            fred_bundle=fred_bundle,
            names_by_symbol=names_by_symbol,
        )
        if res.get("available"):
            results.append({"index": idx, "label": req.name or res["name"], **res})

    if not results:
        return {"available": False, "reason": "参与对比的方案均缺少足够历史数据"}

    common_dates = sorted(set.intersection(*(set(p["date"] for p in r["equity_curve"]) for r in results)))
    if len(common_dates) < 5:
        return {"available": False, "reason": "各方案的共同交易日不足 5 天，无法同屏对比"}

    series_list = []
    c_start, c_end = common_dates[0], common_dates[-1]
    for r in results:
        pt_map = {p["date"]: p for p in r["equity_curve"]}
        base_v = pt_map[c_start]["strategy"] or 1.0
        nav_vals = np.array([pt_map[d]["strategy"] / base_v for d in common_dates], dtype=float)
        dd_vals = (nav_vals / np.maximum.accumulate(nav_vals) - 1.0) * 100.0
        m = _compute_period_metrics(nav_vals, None)
        split_c = _in_out_sample_diagnosis(common_dates, nav_vals, None)
        common_trades = [tr for tr in r["trades"] if c_start <= tr["exit_date"] <= c_end]
        c_trade_cnt = len(common_trades)
        c_win_rate = (
            round(sum(1 for tr in common_trades if float(tr["pnl_pct"]) > 0) / c_trade_cnt * 100.0, 1)
            if c_trade_cnt > 0
            else None
        )
        series_list.append(
            {
                "orig_index": r["index"],
                "label": r["label"],
                "strategy_id": r["strategy_id"],
                "strategy_name": r["strategy_name"],
                "total_return_pct": m["total_return_pct"],
                "cagr_pct": m["cagr_pct"],
                "max_drawdown_pct": m["max_drawdown_pct"],
                "sharpe": m["sharpe"],
                "trade_count": c_trade_cnt,
                "win_rate_pct": c_win_rate,
                "split_label": split_c["label"],
                "split_tone": split_c["tone"],
                "points": [
                    {"date": d, "nav": round(float(nav_vals[i]), 4), "dd_pct": round(float(dd_vals[i]), 2)}
                    for i, d in enumerate(common_dates)
                ],
            }
        )

    return {
        "available": True,
        "start_date": common_dates[0],
        "end_date": common_dates[-1],
        "trading_days": len(common_dates),
        "series": series_list,
    }


def _median_or_none(vals: list[float]) -> float | None:
    clean = sorted(v for v in vals if math.isfinite(v))
    if not clean:
        return None
    m = len(clean)
    return round((clean[m // 2] + clean[(m - 1) // 2]) / 2.0, 2)


def _classify_horizon_cell(active: bool, excess_pp: float, dd_imp_pp: float) -> tuple[str, bool]:
    """将单格结果归类为 6 种有效状态（另有 missing 缺失态）：
    dual_pass / beat_return_only / lower_dd_only / flat / worse / no_entry。
    """
    if not active:
        return "no_entry", False
    dual_pass = excess_pp > 1e-7 and dd_imp_pp >= -1e-7
    if dual_pass:
        return "dual_pass", True
    if excess_pp > 1e-7:
        return "beat_return_only", False
    if dd_imp_pp > 1e-7:
        return "lower_dd_only", False
    if abs(excess_pp) <= 1e-7 and abs(dd_imp_pp) <= 1e-7:
        return "flat", False
    return "worse", False


def _find_large_date_gaps(dates: list[str], max_calendar_days: int = 18) -> list[tuple[str, str]]:
    """检测相邻交易日之间超过阈值的异常数据断档（节假日/春节休市通常 <= 12 天）。"""
    gaps: list[tuple[str, str]] = []
    prev_d: date | None = None
    prev_s = ""
    for d_s in dates:
        try:
            cur_d = date.fromisoformat(d_s[:10])
        except ValueError:
            continue
        if prev_d is not None and (cur_d - prev_d).days > max_calendar_days:
            gaps.append((prev_s, d_s))
        prev_d, prev_s = cur_d, d_s
    return gaps


def _build_horizon_windows(
    dates: list[str],
    *,
    horizon_months: int,
    window_mode: str,
    start_date: str | None,
    end_date: str | None,
    min_warmup_bars: int,
) -> tuple[list[tuple[int, int, int, str]], str | None]:
    """构造完整月度窗口列表 `(offset, start_idx, end_idx_exclusive, start_month)`。"""
    n = len(dates)
    if n < 6:
        return [], "有效日线不足 6 根"

    idx_start = 0
    if start_date:
        for i, d_s in enumerate(dates):
            if d_s >= start_date:
                idx_start = i
                break
        else:
            return [], f"历史数据早于起点 {start_date}"
    else:
        # 自动定位首个满足 min_warmup_bars 的完整起始月首日
        if n <= min_warmup_bars + 5:
            return [], f"可用日线仅 {n} 根，不足预热要求（需 > {min_warmup_bars} 根）"
        first_ok_m = dates[min_warmup_bars][:7]
        # 若 min_warmup_bars 落在月中，则顺延至下月首日；若恰好落在月初（前一日为上月），则取本月首日
        if min_warmup_bars > 0 and dates[min_warmup_bars - 1][:7] == first_ok_m:
            found = False
            for i in range(min_warmup_bars, n):
                if dates[i][:7] != first_ok_m:
                    idx_start = i
                    found = True
                    break
            if not found:
                return [], f"满足 {min_warmup_bars} 根预热后剩余完整月份不足"
        else:
            idx_start = min_warmup_bars

    idx_end = n - 1
    if end_date:
        for i in range(n - 1, -1, -1):
            if dates[i] <= end_date:
                idx_end = i
                break
        else:
            return [], f"历史数据晚于终点 {end_date}"

    if idx_end - idx_start < 5:
        return [], "研究区间内有效交易日不足 6 天"

    # 若评价期限 > 0 且末月尚未接近月末（距月底 > 4 天），剔除不完整尾月，严格只显示完整窗口
    if horizon_months > 0:
        try:
            d_last = date.fromisoformat(dates[idx_end][:10])
            last_dom = pycal.monthrange(d_last.year, d_last.month)[1]
            if (last_dom - d_last.day) > 4:
                trailing_m = dates[idx_end][:7]
                while idx_end >= idx_start and dates[idx_end][:7] == trailing_m:
                    idx_end -= 1
        except ValueError:
            pass
        if idx_end - idx_start < 5:
            return [], "剔除未完结当月后无完整评价窗口"

    # 切分每个完整自然月的起始下标
    edges: list[int] = [idx_start]
    prev_m = dates[idx_start][:7]
    for i in range(idx_start + 1, idx_end + 1):
        m_cur = dates[i][:7]
        if m_cur != prev_m:
            edges.append(i)
            prev_m = m_cur
    edges.append(idx_end + 1)

    if horizon_months == 0:
        return [(0, edges[0], edges[-1], dates[edges[0]][:7])], None

    num_months = len(edges) - 1
    if num_months < horizon_months:
        return [], f"完整月数仅 {num_months} 个月，不足 {horizon_months} 个月评价窗口"

    step = horizon_months if window_mode == "disjoint" else 1
    jobs: list[tuple[int, int, int, str]] = []
    for off in range(0, num_months - horizon_months + 1, step):
        a = edges[off]
        b = edges[off + horizon_months]
        jobs.append((off, a, b, dates[a][:7]))
    return jobs, None


def run_horizon_matrix(
    request: HorizonMatrixRequest,
    frames_by_symbol: dict[str, pd.DataFrame],
    *,
    benchmark_frames: dict[str, pd.DataFrame] | None = None,
    fred_bundle: dict | None = None,
    names_by_symbol: dict[str, str] | None = None,
    prepared_override: dict[str, PreparedSymbolData] | None = None,
) -> dict[str, Any]:
    """多起点、多时间尺度回测矩阵引擎（严格单格独立从现金起算、同标的同区间同成本基准对照）。

    核心铁律：
    - 一次固定一套策略和一组参数，切换评价期限绝不重选参数；
    - 每格以该月第一个交易日收盘作为首次决策点、次日开盘执行（基准亦次日开盘买入），
      仅借用窗口前历史预热指标，绝不继承前序持仓、成本、峰值或待执行指令，期末按收盘净值结算；
    - 未入场窗口计入可比窗口分母但不算双达标；预热不足、未复权拆股断点或数据断档标为 missing 并注明原因，绝不补零；
    - 严禁将各格最优策略拼接成单一收益曲线。
    """
    bm_frames = benchmark_frames or {}
    names = names_by_symbol or {}
    ov = request.overlays or BacktestOverlayOptions()
    strat_meta = STRATEGY_BY_ID.get(request.strategy_id, {})

    items_by_sym: dict[str, StrategyPortfolioItem] = {
        normalize_symbol(it.symbol): it for it in (request.items or []) if normalize_symbol(it.symbol)
    }
    symbols: list[str] = []
    seen: set[str] = set()
    for raw_sym in (request.symbols or list(items_by_sym.keys())):
        sym = normalize_symbol(raw_sym)
        if sym and sym not in seen:
            seen.add(sym)
            symbols.append(sym)
    if not symbols:
        return {"available": False, "reason": "请至少选择 1 只标的进行多起点回测"}

    item_sids = {it.strategy_id for it in items_by_sym.values() if it.strategy_id}
    all_sids = {request.strategy_id, *item_sids}
    need_academic = any(
        (
            ov.residual_mom_positive,
            ov.avoid_fip_jump,
            ov.avoid_max5_lottery,
            ov.avoid_tug_of_war,
            ov.vol_target_sizing,
        )
    ) or (
        "cross_section_rotation" in all_sids
        and str((request.strategy_params or {}).get("rank_factor", "mom_12_1")) == "residual_mom"
    )
    need_levels = "level_band" in all_sids
    need_wave = need_levels or bool(all_sids & {"wave_pullback", "wave_breakout"})
    spy_frame = bm_frames.get("SPY.US") if "SPY.US" in bm_frames else frames_by_symbol.get("SPY.US")

    prepared_map: dict[str, PreparedSymbolData] = {}
    symbol_errors: dict[str, str] = {}
    for sym in symbols:
        if prepared_override and sym in prepared_override:
            prepared_map[sym] = prepared_override[sym]
            continue
        f = frames_by_symbol.get(sym)
        if f is None:
            f = bm_frames.get(sym)
        prep = prepare_symbol_data(
            sym,
            f,
            spy_frame=spy_frame,
            need_wave=need_wave,
            need_levels=need_levels,
            need_academic=need_academic,
        )
        if prep is None:
            symbol_errors[sym] = "缺少足够前复权日线（需 ≥ 30 根）"
        else:
            prepared_map[sym] = prep

    if not prepared_map:
        return {"available": False, "reason": "所选标的均缺少足够的历史前复权日线"}

    macro_by_date: dict[str, dict[str, Any]] | None = None
    if ov.macro_headwind_defense:
        all_dates = sorted({d for p in prepared_map.values() for d in p.dates})
        m_df = rolling_macro_regime(fred_bundle, bm_frames, all_dates)
        macro_by_date = {
            str(row["date"]): {
                "macro_available": bool(row["macro_available"]),
                "quadrant_code": str(row["quadrant_code"]),
                "red_count": int(row["red_count"]),
                "macro_headwind_flag": bool(row["macro_headwind_flag"]),
                "macro_exposure_multiplier": float(row["macro_exposure_multiplier"]),
            }
            for _, row in m_df.iterrows()
        }

    cells_by_sym: dict[str, dict[str, dict[str, Any]]] = {sym: {} for sym in symbols}
    all_months_set: set[str] = set()
    data_notes: list[str] = []

    if "SPY.US" in prepared_map and ov.residual_mom_positive:
        data_notes.append(
            "SPY.US 对自身无残差动量（residual_mom_z 缺失）：残差过滤开关在缺值时放行"
        )

    for sym in symbols:
        prep = prepared_map.get(sym)
        if prep is None:
            continue
        dates = prep.dates
        jobs, err_reason = _build_horizon_windows(
            dates,
            horizon_months=request.horizon_months,
            window_mode=request.window_mode,
            start_date=request.start_date,
            end_date=request.end_date,
            min_warmup_bars=request.min_warmup_bars,
        )
        if err_reason or not jobs:
            symbol_errors[sym] = err_reason or "无完整评价窗口"
            continue

        split_gaps = detect_unadjusted_split_gaps(prep.frame, market=market_for(sym))
        split_dates = [g["date"] for g in split_gaps]
        if split_dates:
            data_notes.append(f"{sym} 存在未复权拆股断点（{', '.join(split_dates[:2])}），受影响窗口已标为数据不足")
        date_gaps = _find_large_date_gaps(dates)

        for off, a, b, start_m in jobs:
            all_months_set.add(start_m)
            s_d = dates[a]
            e_d = dates[b - 1]
            # 1) 预热与数据完整性严格校验（绝不补零）
            miss_reason: str | None = None
            if a < request.min_warmup_bars:
                miss_reason = f"预热不足（起点前仅 {a} 根，需 ≥ {request.min_warmup_bars} 根连续日线）"
            elif b - a < 6:
                miss_reason = "窗口内有效交易日不足 6 天"
            else:
                hit_split = next((sd for sd in split_dates if s_d < sd <= e_d), None)
                if hit_split:
                    miss_reason = f"区间内检测到未复权拆股断点（{hit_split}）"
                else:
                    hit_gap = next(((g0, g1) for g0, g1 in date_gaps if s_d <= g0 and g1 <= e_d), None)
                    if hit_gap:
                        miss_reason = f"区间内存在数据断档（{hit_gap[0]} → {hit_gap[1]}）"

            if miss_reason is not None:
                cells_by_sym[sym][start_m] = {
                    "symbol": sym,
                    "start_month": start_m,
                    "start_date": s_d,
                    "end_date": e_d,
                    "trading_days": b - a,
                    "status": "missing",
                    "missing_reason": miss_reason,
                    "active": False,
                    "dual_pass": False,
                    "strategy_return_pct": None,
                    "hold_return_pct": None,
                    "excess_return_pp": None,
                    "strategy_max_dd_pct": None,
                    "hold_max_dd_pct": None,
                    "dd_improvement_pp": None,
                    "avg_exposure_pct": None,
                    "closed_trades": 0,
                }
                continue

            # 2) 单格完全独立模拟（与 run_single_asset_strategy 逐日等价）
            sym_item = items_by_sym.get(sym)
            sym_strat_id = (sym_item.strategy_id if (sym_item and sym_item.strategy_id) else request.strategy_id)
            res_s = run_single_asset_strategy(
                prep,
                sym_strat_id,
                cost_bps=request.cost_bps,
                params=request.strategy_params,
                overlays=ov,
                macro_by_date=macro_by_date,
                start_date=s_d,
                end_date=e_d,
                include_replay=False,
            )
            res_b = run_single_asset_strategy(
                prep,
                "buy_and_hold",
                cost_bps=request.cost_bps,
                start_date=s_d,
                end_date=e_d,
                include_replay=False,
            )
            if not res_s.get("available") or not res_b.get("available"):
                cells_by_sym[sym][start_m] = {
                    "symbol": sym,
                    "start_month": start_m,
                    "start_date": s_d,
                    "end_date": e_d,
                    "trading_days": b - a,
                    "status": "missing",
                    "missing_reason": str(res_s.get("reason") or res_b.get("reason") or "单窗模拟失败"),
                    "active": False,
                    "dual_pass": False,
                    "strategy_return_pct": None,
                    "hold_return_pct": None,
                    "excess_return_pp": None,
                    "strategy_max_dd_pct": None,
                    "hold_max_dd_pct": None,
                    "dd_improvement_pp": None,
                    "avg_exposure_pct": None,
                    "closed_trades": 0,
                }
                continue
            eq = np.asarray(res_s["equity"], dtype=float)
            hold = np.asarray(res_b["equity"], dtype=float)
            pos_arr = np.asarray(res_s["positions"], dtype=float)
            strat_ret = float((eq[-1] - 1.0) * 100.0)
            hold_ret = float((hold[-1] - 1.0) * 100.0)
            strat_dd = float(np.min(eq / np.maximum.accumulate(eq) - 1.0) * 100.0)
            hold_dd = float(np.min(hold / np.maximum.accumulate(hold) - 1.0) * 100.0)
            avg_exp = float(np.mean(pos_arr) * 100.0)
            active = bool(np.any(pos_arr > 1e-6))
            closed_cnt = len(res_s["trades"])

            excess_pp = strat_ret - hold_ret
            dd_imp_pp = strat_dd - hold_dd
            status, dual_pass = _classify_horizon_cell(active, excess_pp, dd_imp_pp)
            cells_by_sym[sym][start_m] = {
                "symbol": sym,
                "start_month": start_m,
                "start_date": s_d,
                "end_date": e_d,
                "trading_days": b - a,
                "status": status,
                "missing_reason": None,
                "active": active,
                "dual_pass": dual_pass,
                "strategy_return_pct": round(strat_ret, 2),
                "hold_return_pct": round(hold_ret, 2),
                "excess_return_pp": round(excess_pp, 2),
                "strategy_max_dd_pct": round(strat_dd, 2),
                "hold_max_dd_pct": round(hold_dd, 2),
                "dd_improvement_pp": round(dd_imp_pp, 2),
                "avg_exposure_pct": round(avg_exp, 1),
                "closed_trades": closed_cnt,
            }

    start_months = sorted(all_months_set)
    if not start_months:
        first_err = next(iter(symbol_errors.values()), "所选标的均无满足条件的完整评价窗口")
        return {
            "available": False,
            "reason": f"未能生成完整多起点窗口：{first_err}",
            "symbol_errors": symbol_errors,
        }

    # 汇总矩阵行（对缺失的 (symbol, start_month) 格显式标记 missing 与原因，绝不补零）
    rows_out: list[dict[str, Any]] = []
    comp_excess: list[float] = []
    comp_dd_imp: list[float] = []
    comp_exp: list[float] = []
    comparable_count = 0
    missing_count = 0
    dual_pass_count = 0
    beat_return_count = 0
    active_count = 0
    no_entry_count = 0

    for sym in symbols:
        sym_cells_map = cells_by_sym[sym]
        row_cells: list[dict[str, Any]] = []
        row_dual = 0
        row_comp = 0
        for m_col in start_months:
            cell = sym_cells_map.get(m_col)
            if cell is None:
                cell = {
                    "symbol": sym,
                    "start_month": m_col,
                    "start_date": None,
                    "end_date": None,
                    "trading_days": 0,
                    "status": "missing",
                    "missing_reason": symbol_errors.get(sym) or "该起始月历史未覆盖或预热不足",
                    "active": False,
                    "dual_pass": False,
                    "strategy_return_pct": None,
                    "hold_return_pct": None,
                    "excess_return_pp": None,
                    "strategy_max_dd_pct": None,
                    "hold_max_dd_pct": None,
                    "dd_improvement_pp": None,
                    "avg_exposure_pct": None,
                    "closed_trades": 0,
                }
            row_cells.append(cell)
            if cell["status"] == "missing":
                missing_count += 1
            else:
                comparable_count += 1
                row_comp += 1
                if cell["active"]:
                    active_count += 1
                else:
                    no_entry_count += 1
                if cell["dual_pass"]:
                    dual_pass_count += 1
                    row_dual += 1
                if cell["excess_return_pp"] is not None:
                    comp_excess.append(float(cell["excess_return_pp"]))
                    if float(cell["excess_return_pp"]) > 1e-7 and cell["active"]:
                        beat_return_count += 1
                if cell["dd_improvement_pp"] is not None:
                    comp_dd_imp.append(float(cell["dd_improvement_pp"]))
                if cell["avg_exposure_pct"] is not None:
                    comp_exp.append(float(cell["avg_exposure_pct"]))

        rows_out.append(
            {
                "symbol": sym,
                "name": names.get(sym, sym),
                "comparable_count": row_comp,
                "dual_pass_count": row_dual,
                "dual_pass_rate_pct": round(100.0 * row_dual / row_comp, 1) if row_comp > 0 else None,
                "error": symbol_errors.get(sym),
                "cells": row_cells,
            }
        )

    # 可选：在首行增加「当前整个组合」多起点对比行（按实际配权、再平衡、分股策略与真实资金/费率逐窗对比组合买入持有）
    portfolio_summary: dict[str, Any] | None = None
    if request.include_portfolio_row and len(symbols) >= 2:
        port_items = [
            items_by_sym[s] if s in items_by_sym else StrategyPortfolioItem(symbol=s, weight=round(1.0 / len(symbols), 6))
            for s in symbols
        ]
        port_cells: list[dict[str, Any]] = []
        p_comp = 0
        p_dual = 0
        p_beat = 0
        p_active = 0
        p_exc: list[float] = []
        p_dd_imp: list[float] = []
        p_exp: list[float] = []

        for m_col in start_months:
            win_pairs = [
                (cells_by_sym[s][m_col]["start_date"], cells_by_sym[s][m_col]["end_date"], cells_by_sym[s][m_col]["trading_days"])
                for s in symbols
                if m_col in cells_by_sym[s]
                and cells_by_sym[s][m_col]["status"] != "missing"
                and cells_by_sym[s][m_col]["start_date"]
                and cells_by_sym[s][m_col]["end_date"]
            ]
            if not win_pairs:
                port_cells.append(
                    {
                        "symbol": "PORTFOLIO",
                        "start_month": m_col,
                        "start_date": None,
                        "end_date": None,
                        "trading_days": 0,
                        "status": "missing",
                        "missing_reason": "该起始月组合标的缺少有效对齐区间",
                        "active": False,
                        "dual_pass": False,
                        "strategy_return_pct": None,
                        "hold_return_pct": None,
                        "excess_return_pp": None,
                        "strategy_max_dd_pct": None,
                        "hold_max_dd_pct": None,
                        "dd_improvement_pp": None,
                        "avg_exposure_pct": None,
                        "closed_trades": 0,
                    }
                )
                continue

            w_start = min(p[0] for p in win_pairs)
            w_end = max(p[1] for p in win_pairs)
            bt_win_req = BacktestRequest(
                name=f"当前组合（{len(symbols)}只）",
                strategy_id=request.strategy_id,
                items=port_items,
                weight_mode=request.weight_mode,
                rebalance=request.rebalance,
                cost_bps=request.cost_bps,
                start_date=w_start,
                end_date=w_end,
                strategy_params=dict(request.strategy_params or {}),
                overlays=ov,
                include_replay_symbol=None,
                compute_marginal_overlays=False,
                compute_robustness=False,
                initial_capital=request.initial_capital,
                fee_model=request.fee_model,
                share_rounding=request.share_rounding,
                slippage_mode=request.slippage_mode,
                slippage_bps=request.slippage_bps,
                use_dtb3_rf=request.use_dtb3_rf,
                cash_interest=request.cash_interest,
                qty_step=request.qty_step,
                custom_commission_bps=request.custom_commission_bps,
                custom_min_fee=request.custom_min_fee,
                custom_sell_stamp_bps=request.custom_sell_stamp_bps,
                custom_per_share_fee=request.custom_per_share_fee,
                custom_fee=request.custom_fee,
                session_mode=request.session_mode,
            )
            res_p = run_backtest(
                bt_win_req,
                frames_by_symbol,
                benchmark_frames=benchmark_frames,
                fred_bundle=fred_bundle,
                names_by_symbol=names,
            )
            p_met = res_p.get("metrics") or {}
            p_bh = res_p.get("buy_hold_metrics") or {}
            p_ts = res_p.get("trade_stats") or {}
            if (
                not res_p.get("available")
                or p_met.get("total_return_pct") is None
                or p_bh.get("total_return_pct") is None
            ):
                port_cells.append(
                    {
                        "symbol": "PORTFOLIO",
                        "start_month": m_col,
                        "start_date": w_start,
                        "end_date": w_end,
                        "trading_days": int(res_p.get("trading_days") or 0),
                        "status": "missing",
                        "missing_reason": str(res_p.get("reason") or "组合窗口模拟不可用"),
                        "active": False,
                        "dual_pass": False,
                        "strategy_return_pct": None,
                        "hold_return_pct": None,
                        "excess_return_pp": None,
                        "strategy_max_dd_pct": None,
                        "hold_max_dd_pct": None,
                        "dd_improvement_pp": None,
                        "avg_exposure_pct": None,
                        "closed_trades": 0,
                    }
                )
                continue

            s_ret = float(p_met["total_return_pct"])
            h_ret = float(p_bh["total_return_pct"])
            s_dd = float(p_met.get("max_drawdown_pct") or 0.0)
            h_dd = float(p_bh.get("max_drawdown_pct") or 0.0)
            avg_exp_p = float(p_ts.get("avg_exposure_pct") or 0.0)
            trades_p = int(p_ts.get("trade_count") or 0)
            active_p = avg_exp_p > 0.1 or trades_p > 0
            exc_p = s_ret - h_ret
            dd_imp_p = s_dd - h_dd
            st_p, dual_p = _classify_horizon_cell(active_p, exc_p, dd_imp_p)

            p_comp += 1
            if active_p:
                p_active += 1
            if dual_p:
                p_dual += 1
            if exc_p > 1e-7 and active_p:
                p_beat += 1
            p_exc.append(exc_p)
            p_dd_imp.append(dd_imp_p)
            p_exp.append(avg_exp_p)

            port_cells.append(
                {
                    "symbol": "PORTFOLIO",
                    "start_month": m_col,
                    "start_date": res_p.get("start_date") or w_start,
                    "end_date": res_p.get("end_date") or w_end,
                    "trading_days": int(res_p.get("trading_days") or 0),
                    "status": st_p,
                    "missing_reason": None,
                    "active": active_p,
                    "dual_pass": dual_p,
                    "strategy_return_pct": round(s_ret, 2),
                    "hold_return_pct": round(h_ret, 2),
                    "excess_return_pp": round(exc_p, 2),
                    "strategy_max_dd_pct": round(s_dd, 2),
                    "hold_max_dd_pct": round(h_dd, 2),
                    "dd_improvement_pp": round(dd_imp_p, 2),
                    "avg_exposure_pct": round(avg_exp_p, 1),
                    "closed_trades": trades_p,
                }
            )

        rows_out.insert(
            0,
            {
                "symbol": "PORTFOLIO",
                "name": f"当前整个组合（{len(symbols)}只）",
                "is_portfolio": True,
                "comparable_count": p_comp,
                "dual_pass_count": p_dual,
                "dual_pass_rate_pct": round(100.0 * p_dual / p_comp, 1) if p_comp > 0 else None,
                "error": None,
                "cells": port_cells,
            },
        )
        portfolio_summary = {
            "comparable_count": p_comp,
            "dual_pass_count": p_dual,
            "dual_pass_rate_pct": round(100.0 * p_dual / p_comp, 1) if p_comp > 0 else None,
            "beat_return_count": p_beat,
            "beat_return_rate_pct": round(100.0 * p_beat / p_comp, 1) if p_comp > 0 else None,
            "entry_rate_pct": round(100.0 * p_active / p_comp, 1) if p_comp > 0 else None,
            "median_excess_pp": _median_or_none(p_exc),
            "median_dd_improvement_pp": _median_or_none(p_dd_imp),
            "median_exposure_pct": _median_or_none(p_exp),
        }

    overlap_warning = (
        "当前为逐月滚动窗口，相邻窗口区间高度重叠，同月不同标的亦可能高度相关；"
        "严禁将各格最优策略拼接为单一收益曲线，也不应把单一历史窗口的胜出直接外推为未来绑定规则。"
        if request.window_mode == "rolling" and request.horizon_months > 1
        else (
            "当前为首月锚定的不重叠独立窗口（同月不同标的仍可能存在市场相关性）；"
            "严禁按历史单格结果追认生效或拼接为单一收益曲线。"
        )
    )

    return {
        "available": True,
        "version": BACKTEST_VERSION,
        "strategy_id": request.strategy_id,
        "strategy_name": strat_meta.get("name", request.strategy_id),
        "strategy_params": request.strategy_params,
        "overlays_enabled": [spec["label"] for spec in OVERLAY_SPECS if getattr(ov, spec["key"], False)],
        "horizon_months": request.horizon_months,
        "window_mode": request.window_mode,
        "cost_bps": request.cost_bps,
        "min_warmup_bars": request.min_warmup_bars,
        "start_months": start_months,
        "rows": rows_out,
        "portfolio_summary": portfolio_summary,
        "summary": {
            "symbol_count": len(symbols),
            "month_count": len(start_months),
            "total_cells": len(symbols) * len(start_months),
            "comparable_count": comparable_count,
            "missing_count": missing_count,
            "active_count": active_count,
            "no_entry_count": no_entry_count,
            "dual_pass_count": dual_pass_count,
            "dual_pass_rate_pct": round(100.0 * dual_pass_count / comparable_count, 1) if comparable_count > 0 else None,
            "beat_return_count": beat_return_count,
            "beat_return_rate_pct": round(100.0 * beat_return_count / comparable_count, 1) if comparable_count > 0 else None,
            "entry_rate_pct": round(100.0 * active_count / comparable_count, 1) if comparable_count > 0 else None,
            "median_excess_pp": _median_or_none(comp_excess),
            "median_dd_improvement_pp": _median_or_none(comp_dd_imp),
            "median_exposure_pct": _median_or_none(comp_exp),
        },
        "data_notes": data_notes,
        "overlapping_warning": overlap_warning,
        "disclaimer": BACKTEST_DISCLAIMER,
    }
