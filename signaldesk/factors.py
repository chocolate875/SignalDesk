"""严格因果的实证学术因子引擎（仅使用已确认常规前复权日线与免费估值输入，绝不引用未来数据）。"""

from __future__ import annotations

import math
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd

from .calendar import NY
from .indicators import finite


def _contiguous_regular_tail(frame: pd.DataFrame | None) -> pd.DataFrame:
    """截取最新一段无缺失、无 OHLC 异常的连续常规时段日线尾部。"""
    if frame is None or frame.empty:
        return pd.DataFrame()
    reg = frame[frame["session"] == "regular"] if "session" in frame.columns else frame
    if reg.empty:
        return pd.DataFrame()

    valid = (
        reg["close"].notna()
        & np.isfinite(reg["close"])
        & (reg["close"] > 0)
        & reg["high"].notna()
        & np.isfinite(reg["high"])
        & (reg["high"] > 0)
        & reg["low"].notna()
        & np.isfinite(reg["low"])
        & (reg["low"] > 0)
        & (reg["high"] >= reg["low"])
    )
    if "open" in reg.columns:
        valid = (
            valid
            & reg["open"].notna()
            & np.isfinite(reg["open"])
            & (reg["open"] > 0)
            & (reg["high"] >= reg[["open", "close"]].max(axis=1) - 1e-9)
            & (reg["low"] <= reg[["open", "close"]].min(axis=1) + 1e-9)
        )
    if "volume" in reg.columns:
        valid = valid & reg["volume"].notna() & np.isfinite(reg["volume"]) & (reg["volume"] >= 0)

    if valid.empty or not bool(valid.iloc[-1]):
        return pd.DataFrame()
    breaks = (~valid).cumsum()
    # 必须叠加 valid 掩码，避免把断档 NaN 行本身误纳入连续尾部首行
    return reg[valid & (breaks == breaks.iloc[-1])].copy()


def _trading_dates_series(frame: pd.DataFrame) -> pd.Series | None:
    """将带时区时间索引转为纽约交易日期键，兼容夏令时与日边界。"""
    if "timestamp" not in frame.columns or frame.empty:
        return None
    ts = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
    if ts.isna().any():
        return None
    local = ts.dt.tz_convert(NY)
    return local.map(lambda t: (t.to_pydatetime() + timedelta(hours=4)).date())


def compute_yang_zhang_hv(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    window: int,
) -> float | None:
    """计算 Yang-Zhang (2000) 无偏最小方差年化波动率（%）。

    融合隔夜跳空方差、日内开收方差与 Rogers-Satchell 日内极值方差。
    """
    if window < 2 or len(closes) < window + 1:
        return None
    o_prev_c = np.log(opens[1:] / closes[:-1])
    c_o = np.log(closes[1:] / opens[1:])
    h_c = np.log(np.maximum(highs[1:], 1e-12) / closes[1:])
    h_o = np.log(np.maximum(highs[1:], 1e-12) / opens[1:])
    l_c = np.log(np.maximum(lows[1:], 1e-12) / closes[1:])
    l_o = np.log(np.maximum(lows[1:], 1e-12) / opens[1:])
    rs = h_c * h_o + l_c * l_o

    o_win = o_prev_c[-window:]
    c_win = c_o[-window:]
    rs_win = rs[-window:]
    if not (np.isfinite(o_win).all() and np.isfinite(c_win).all() and np.isfinite(rs_win).all()):
        return None

    sigma_o2 = float(np.var(o_win, ddof=1))
    sigma_c2 = float(np.var(c_win, ddof=1))
    sigma_rs2 = float(np.mean(rs_win))
    k = 0.34 / (1.34 + (window + 1.0) / (window - 1.0))
    total_var = max(0.0, sigma_o2 + k * sigma_c2 + (1.0 - k) * sigma_rs2)
    val = finite(math.sqrt(total_var) * math.sqrt(252.0) * 100.0)
    return round(val, 1) if val is not None else None


def _aligned_spy_returns(
    tail: pd.DataFrame,
    spy_frame: pd.DataFrame | None,
) -> tuple[np.ndarray, np.ndarray] | None:
    """按纽约交易日期内连接对齐个股与 SPY 的同日简单收益率，严格截断在个股最新日期内。"""
    if spy_frame is None or spy_frame.empty or len(tail) < 2:
        return None
    spy_tail = _contiguous_regular_tail(spy_frame)
    if len(spy_tail) < 2:
        return None

    stock_dates = _trading_dates_series(tail)
    spy_dates = _trading_dates_series(spy_tail)
    if stock_dates is None or spy_dates is None:
        return None

    last_stock_date = stock_dates.iloc[-1]
    s_ret = pd.Series(tail["close"].to_numpy(dtype=float)).pct_change().iloc[1:]
    s_df = pd.DataFrame({"d": stock_dates.iloc[1:].to_numpy(), "ri": s_ret.to_numpy()})

    m_ret = pd.Series(spy_tail["close"].to_numpy(dtype=float)).pct_change().iloc[1:]
    m_df = pd.DataFrame({"d": spy_dates.iloc[1:].to_numpy(), "rm": m_ret.to_numpy()})
    m_df = m_df[m_df["d"] <= last_stock_date]

    merged = (
        s_df.drop_duplicates("d", keep="last")
        .merge(m_df.drop_duplicates("d", keep="last"), on="d", how="inner")
        .sort_values("d", kind="stable")
    )
    ri = merged["ri"].to_numpy(dtype=float)
    rm = merged["rm"].to_numpy(dtype=float)
    mask = np.isfinite(ri) & np.isfinite(rm)
    if int(mask.sum()) < 20:
        return None
    return ri[mask], rm[mask]


def compute_academic_factors(
    frame: pd.DataFrame | None,
    spy_frame: pd.DataFrame | None = None,
    valuation: dict | None = None,
    is_fund: bool = False,
    is_leveraged: bool = False,
    usd_turnover: bool = True,
) -> dict[str, Any]:
    """计算严格因果的多维度学术量化因子（全零付费数据源、窗口不足返回 None）。"""
    empty: dict[str, Any] = {
        "available": False,
        "window_days": 0,
        "yang_zhang_hv10_pct": None,
        "yang_zhang_hv20_pct": None,
        "yang_zhang_hv60_pct": None,
        "vol_accel_ratio": None,
        "vol_regime_shift": False,
        "ret_5d_pct": None,
        "high_52w": None,
        "low_52w": None,
        "high_52w_ratio": None,
        "drawdown_52w_pct": None,
        "residual_mom_z": None,
        "residual_mom_window": None,
        "alpha_vs_spy_60d_pct": None,
        "beta_spy": None,
        "info_discreteness": None,
        "id_label": None,
        "overnight_20d_pct": None,
        "intraday_20d_pct": None,
        "overnight_60d_pct": None,
        "intraday_60d_pct": None,
        "tug_of_war_state": None,
        "tug_of_war_label": None,
        "tug_of_war_warning": "",
        "max5_21d_pct": None,
        "lottery_overheated": False,
        "downside_beta": None,
        "realized_skew_60d": None,
        "amihud_20d": None,
        "avg_dollar_vol_20d": None,
        "illiquid_flag": False,
        "turnover_rate_pct": None,
        "market_cap": None,
        "high_turnover_flag": False,
    }
    tail = _contiguous_regular_tail(frame)
    if len(tail) < 20:
        return empty

    closes = tail["close"].to_numpy(dtype=float)
    highs = tail["high"].to_numpy(dtype=float)
    lows = tail["low"].to_numpy(dtype=float)
    has_open = "open" in tail.columns
    opens = tail["open"].to_numpy(dtype=float) if has_open else None
    close_now = finite(closes[-1])
    if close_now is None or close_now <= 0:
        return empty

    # 1. Yang-Zhang 无偏波动率与短长波动率加速比（HV10 / HV60 状态切换监测）
    yz10 = compute_yang_zhang_hv(opens, highs, lows, closes, 10) if opens is not None else None
    yz20 = compute_yang_zhang_hv(opens, highs, lows, closes, 20) if opens is not None else None
    yz60 = compute_yang_zhang_hv(opens, highs, lows, closes, 60) if opens is not None else None
    vol_accel_ratio = (
        round(yz10 / yz60, 2)
        if (yz10 is not None and yz60 is not None and yz60 > 0.5)
        else None
    )
    vol_regime_shift = bool(vol_accel_ratio is not None and vol_accel_ratio >= 1.6)
    ret_5d_pct = (
        round((closes[-1] / closes[-6] - 1.0) * 100.0, 2)
        if len(closes) >= 6 and closes[-6] > 0
        else None
    )

    # 2. 全标的统一 52 周高点锚定（George & Hwang 2004；严格要求满 252 根连续已确认日线，不足诚实返回 None）
    win_52w = tail.tail(252)
    high_52w = None
    low_52w = None
    high_52w_ratio = None
    drawdown_52w_pct = None
    if len(win_52w) >= 252:
        h52 = finite(float(np.max(win_52w["high"].to_numpy(dtype=float))))
        l52 = finite(float(np.min(win_52w["low"].to_numpy(dtype=float))))
        if h52 is not None and h52 > 0:
            high_52w = round(h52, 4)
            high_52w_ratio = round(close_now / h52, 4)
            drawdown_52w_pct = round((close_now / h52 - 1.0) * 100.0, 2)
        if l52 is not None and l52 > 0:
            low_52w = round(l52, 4)

    # 简单收益率与对数收益率
    simple_rets = np.diff(closes) / closes[:-1]
    log_rets = np.diff(np.log(closes))

    # 3. 残差动量（vs SPY）与下行贝塔（Downside Beta）
    residual_mom_z = None
    residual_mom_window = None
    alpha_vs_spy_60d_pct = None
    beta_spy = None
    downside_beta = None
    aligned = _aligned_spy_returns(tail, spy_frame)
    if aligned is not None:
        ri_all, rm_all = aligned
        if len(ri_all) >= 60:
            ri60, rm60 = ri_all[-60:], rm_all[-60:]
            var_m60 = float(np.var(rm60, ddof=1))
            if var_m60 > 1e-12:
                cov60 = float(np.cov(ri60, rm60, ddof=1)[0, 1])
                b60 = finite(cov60 / var_m60)
                if b60 is not None:
                    beta_spy = round(b60, 2)
            alpha_val = (float(np.prod(1.0 + ri60) - 1.0) - float(np.prod(1.0 + rm60) - 1.0)) * 100.0
            if finite(alpha_val) is not None:
                alpha_vs_spy_60d_pct = round(alpha_val, 2)

        if len(ri_all) >= 126:
            w = 252 if len(ri_all) >= 252 else 126
            residual_mom_window = "12-1M" if w == 252 else "6-1M"
            w_ri = ri_all[-w:]
            w_rm = rm_all[-w:]
            var_mw = float(np.var(w_rm, ddof=1))
            if var_mw > 1e-12:
                beta_est = float(np.cov(w_ri, w_rm, ddof=1)[0, 1] / var_mw)
                # 采用扣 Beta 不扣自身 Alpha 的特质收益（Blitz et al. 2011），
                # 确保稳定跑赢大盘的慢牛不会因样本截距吸收均值而被清零。
                form_ri = w_ri[:-21]
                form_rm = w_rm[:-21]
                eps_form = form_ri - beta_est * form_rm
                eps_std = float(np.std(eps_form, ddof=1)) if len(eps_form) >= 20 else 0.0
                if eps_std > 1e-12:
                    ir_val = float(np.sum(eps_form)) / (eps_std * math.sqrt(len(eps_form)))
                    if finite(ir_val) is not None:
                        residual_mom_z = round(ir_val, 2)

        dn_len = min(len(ri_all), 126)
        if dn_len >= 60:
            ri_dn_win = ri_all[-dn_len:]
            rm_dn_win = rm_all[-dn_len:]
            dn_mask = rm_dn_win < 0.0
            if int(dn_mask.sum()) >= 15:
                rm_neg = rm_dn_win[dn_mask]
                ri_neg = ri_dn_win[dn_mask]
                var_neg = float(np.var(rm_neg, ddof=1))
                if var_neg > 1e-12:
                    cov_neg = float(np.cov(ri_neg, rm_neg, ddof=1)[0, 1])
                    db_val = finite(cov_neg / var_neg)
                    if db_val is not None:
                        downside_beta = round(db_val, 2)

    # 4. 蛙跳动量 / 信息离散度（FIP / ID，Da et al. 2014）
    info_discreteness = None
    id_label = None
    rets_id: np.ndarray | None = None
    if len(simple_rets) >= 126:
        rets_id = simple_rets[-min(len(simple_rets), 252):-21]
    elif len(simple_rets) >= 60:
        rets_id = simple_rets[-60:]
    if rets_id is not None and len(rets_id) >= 30:
        cum_p = float(np.prod(1.0 + rets_id) - 1.0)
        p_pos = float(np.mean(rets_id > 0.0))
        p_neg = float(np.mean(rets_id < 0.0))
        sign_p = 1.0 if cum_p > 0.0 else (-1.0 if cum_p < 0.0 else 0.0)
        id_val = sign_p * (p_neg - p_pos)
        info_discreteness = round(id_val, 3)
        if cum_p > 0.0 and info_discreteness <= -0.10:
            id_label = "连续慢牛"
        elif cum_p > 0.0 and info_discreteness >= 0.05:
            id_label = "脉冲跳涨"
        elif cum_p < 0.0 and info_discreteness <= -0.10:
            id_label = "持续阴跌"
        else:
            id_label = "节奏均衡"

    # 5. 隔夜 vs 日内拉锯分解（Lou, Polk & Skouras 2019 & 后续）
    overnight_20d_pct = None
    intraday_20d_pct = None
    overnight_60d_pct = None
    intraday_60d_pct = None
    tug_state = None
    tug_label = None
    tug_warning = ""
    if opens is not None and len(closes) >= 21:
        g_on = opens[1:] / closes[:-1]
        g_id = closes[1:] / opens[1:]
        if np.isfinite(g_on[-20:]).all() and np.isfinite(g_id[-20:]).all():
            on20 = (float(np.prod(g_on[-20:])) - 1.0) * 100.0
            id20 = (float(np.prod(g_id[-20:])) - 1.0) * 100.0
            overnight_20d_pct = round(on20, 2)
            intraday_20d_pct = round(id20, 2)
            if (on20 >= 4.0 and id20 <= -4.0) or (on20 - id20 >= 10.0 and id20 < -1.5):
                tug_state = "night_pump_day_dump"
                tug_label = "高开低走特征"
                tug_warning = (
                    f"近20日隔夜累计 {on20:+.1f}% 但盘中累计 {id20:+.1f}%，"
                    "历史呈高开低走派发特征，盘外拉高谨防开盘追高"
                )
            elif id20 >= 4.0 and on20 <= -3.0:
                tug_state = "day_accum_night_dip"
                tug_label = "低开承接特征"
            elif on20 >= 2.5 and id20 >= 2.5:
                tug_state = "resonant_up"
                tug_label = "日夜共振走强"
            elif on20 <= -2.5 and id20 <= -2.5:
                tug_state = "resonant_down"
                tug_label = "日夜共振偏弱"
            else:
                tug_state = "neutral"
                tug_label = "日夜均衡"
        if len(closes) >= 61 and np.isfinite(g_on[-60:]).all() and np.isfinite(g_id[-60:]).all():
            overnight_60d_pct = round((float(np.prod(g_on[-60:])) - 1.0) * 100.0, 2)
            intraday_60d_pct = round((float(np.prod(g_id[-60:])) - 1.0) * 100.0, 2)

    # 6. MAX5 彩票过热与近 60 日已实现偏度（Bali et al. 2011; Amaya et al. 2015）
    max5_21d_pct = None
    lottery_overheated = False
    if len(simple_rets) >= 21:
        top5 = np.sort(simple_rets[-21:])[-5:]
        max5_val = float(np.mean(top5) * 100.0)
        if finite(max5_val) is not None:
            max5_21d_pct = round(max5_val, 2)
            threshold = 11.0 if is_leveraged else 6.5
            lottery_overheated = max5_21d_pct >= threshold

    realized_skew_60d = None
    if len(log_rets) >= 60:
        lr60 = log_rets[-60:]
        mu60 = float(np.mean(lr60))
        sd60 = float(np.std(lr60, ddof=0))
        if sd60 > 1e-12:
            skew_val = float(np.mean(((lr60 - mu60) / sd60) ** 3))
            if finite(skew_val) is not None:
                realized_skew_60d = round(skew_val, 2)

    # 7. Amihud 非流动性冲击（Amihud 2002）与免费换手/市值字段
    amihud_20d = None
    avg_dollar_vol_20d = None
    illiquid_flag = False
    if usd_turnover and "volume" in tail.columns and len(simple_rets) >= 20:
        vol_arr = tail["volume"].to_numpy(dtype=float)[1:]
        typ_arr = ((highs[1:] + lows[1:] + closes[1:]) / 3.0) * vol_arr
        if "turnover" in tail.columns:
            turn_arr = tail["turnover"].to_numpy(dtype=float)[1:]
            dv_arr = np.where(np.isfinite(turn_arr) & (turn_arr > 0), turn_arr, typ_arr)
        else:
            dv_arr = typ_arr
        r20 = simple_rets[-20:]
        dv20 = dv_arr[-20:]
        valid_dv = np.isfinite(dv20) & (dv20 > 0) & np.isfinite(r20)
        if int(valid_dv.sum()) >= 15:
            avg_dv = float(np.mean(dv20[valid_dv]))
            # 单位：% 涨跌幅 / 每百万美元成交额
            illiq_series = (np.abs(r20[valid_dv]) * 100.0) / (dv20[valid_dv] / 1_000_000.0)
            amihud_val = float(np.mean(illiq_series))
            if finite(avg_dv) is not None:
                avg_dollar_vol_20d = round(avg_dv, 0)
            if finite(amihud_val) is not None:
                amihud_20d = round(amihud_val, 4)
            if (avg_dollar_vol_20d is not None and avg_dollar_vol_20d < 5_000_000.0) or (
                amihud_20d is not None and amihud_20d > 0.5
            ):
                illiquid_flag = True

    val_dict = valuation or {}
    turnover_rate_pct = finite(val_dict.get("turnover_rate_pct"))
    if turnover_rate_pct is not None:
        turnover_rate_pct = round(turnover_rate_pct, 2)
    market_cap = finite(val_dict.get("market_cap"))
    if market_cap is not None:
        market_cap = round(market_cap, 0)
    high_turnover_flag = bool(not is_fund and turnover_rate_pct is not None and turnover_rate_pct >= 18.0)

    return {
        "available": True,
        "window_days": min(len(tail), 252),
        "yang_zhang_hv10_pct": yz10,
        "yang_zhang_hv20_pct": yz20,
        "yang_zhang_hv60_pct": yz60,
        "vol_accel_ratio": vol_accel_ratio,
        "vol_regime_shift": vol_regime_shift,
        "ret_5d_pct": ret_5d_pct,
        "high_52w": high_52w,
        "low_52w": low_52w,
        "high_52w_ratio": high_52w_ratio,
        "drawdown_52w_pct": drawdown_52w_pct,
        "residual_mom_z": residual_mom_z,
        "residual_mom_window": residual_mom_window,
        "alpha_vs_spy_60d_pct": alpha_vs_spy_60d_pct,
        "beta_spy": beta_spy,
        "info_discreteness": info_discreteness,
        "id_label": id_label,
        "overnight_20d_pct": overnight_20d_pct,
        "intraday_20d_pct": intraday_20d_pct,
        "overnight_60d_pct": overnight_60d_pct,
        "intraday_60d_pct": intraday_60d_pct,
        "tug_of_war_state": tug_state,
        "tug_of_war_label": tug_label,
        "tug_of_war_warning": tug_warning,
        "max5_21d_pct": max5_21d_pct,
        "lottery_overheated": lottery_overheated,
        "downside_beta": downside_beta,
        "realized_skew_60d": realized_skew_60d,
        "amihud_20d": amihud_20d,
        "avg_dollar_vol_20d": avg_dollar_vol_20d,
        "illiquid_flag": illiquid_flag,
        "turnover_rate_pct": turnover_rate_pct,
        "market_cap": market_cap,
        "high_turnover_flag": high_turnover_flag,
    }


def compute_portfolio_correlation_risk(
    frames_by_symbol: dict[str, pd.DataFrame | None],
    names_by_symbol: dict[str, str] | None = None,
    *,
    window: int = 60,
    min_overlap: int = 35,
    high_corr_threshold: float = 0.72,
    max_symbols: int = 24,
) -> dict[str, Any]:
    """基于近 60 个交易日收益率相关性矩阵测算组合/观察池的隐形同源风险（去伪分散）。

    严格零隐私边界：仅使用证券代码、名称与前复权日线收盘价，绝不读取股数、成本价或持仓金额。
    """
    names = names_by_symbol or {}
    empty: dict[str, Any] = {
        "available": False,
        "window_days": window,
        "symbol_count": 0,
        "effective_factors": None,
        "concentration_ratio": None,
        "avg_pair_corr": None,
        "max_pair_corr": None,
        "level": "unavailable",
        "label": "样本待补齐",
        "tone": "muted",
        "summary": "至少需要 3 只具备 60 日有效前复权日线的标的才可评估组合同源相关性。",
        "clusters": [],
    }
    ret_series: dict[str, dict[Any, float]] = {}
    ordered_syms: list[str] = []
    for sym, frame in frames_by_symbol.items():
        if len(ordered_syms) >= max_symbols:
            break
        tail = _contiguous_regular_tail(frame)
        if len(tail) < min_overlap + 1:
            continue
        tail_win = tail.tail(window + 1)
        dates = _trading_dates_series(tail_win)
        if dates is None or len(dates) < min_overlap + 1:
            continue
        closes = tail_win["close"].to_numpy(dtype=float)
        rets = np.diff(closes) / closes[:-1]
        d_arr = dates.iloc[1:].to_numpy()
        series_map = {
            d: float(r)
            for d, r in zip(d_arr, rets)
            if math.isfinite(float(r))
        }
        if len(series_map) >= min_overlap:
            ret_series[sym] = series_map
            ordered_syms.append(sym)

    n = len(ordered_syms)
    if n < 3:
        return empty

    corr_mat = np.eye(n, dtype=float)
    pair_corrs: list[float] = []
    clusters: list[dict[str, Any]] = []
    for i in range(n):
        sa = ordered_syms[i]
        ma = ret_series[sa]
        for j in range(i + 1, n):
            sb = ordered_syms[j]
            mb = ret_series[sb]
            common = sorted(set(ma.keys()) & set(mb.keys()))
            if len(common) < min_overlap:
                continue
            xa = np.array([ma[d] for d in common[-window:]], dtype=float)
            xb = np.array([mb[d] for d in common[-window:]], dtype=float)
            if float(np.std(xa)) <= 1e-12 or float(np.std(xb)) <= 1e-12:
                continue
            c = finite(float(np.corrcoef(xa, xb)[0, 1]))
            if c is None:
                continue
            c = float(np.clip(c, -1.0, 1.0))
            corr_mat[i, j] = corr_mat[j, i] = c
            pair_corrs.append(c)
            if c >= high_corr_threshold:
                clusters.append(
                    {
                        "symbol_a": sa,
                        "symbol_b": sb,
                        "name_a": names.get(sa, sa),
                        "name_b": names.get(sb, sb),
                        "corr": round(c, 2),
                    }
                )

    if not pair_corrs:
        return empty

    eigvals = np.linalg.eigvalsh(corr_mat)
    eigvals = np.clip(eigvals, 0.0, None)
    sum_l = float(np.sum(eigvals))
    sum_l2 = float(np.sum(eigvals * eigvals))
    eff_factors = round((sum_l * sum_l) / sum_l2, 2) if sum_l2 > 1e-12 else None
    conc_ratio = round(max(0.0, min(1.0, 1.0 - (eff_factors / n))), 3) if eff_factors is not None else None
    avg_corr = round(float(np.mean(pair_corrs)), 2)
    max_corr = round(float(np.max(pair_corrs)), 2)
    clusters.sort(key=lambda item: item["corr"], reverse=True)
    top_clusters = clusters[:6]

    if (eff_factors is not None and eff_factors <= max(2.2, n * 0.35)) or avg_corr >= 0.55:
        level, label, tone = "high", "高度同源聚簇", "danger"
        summary = (
            f"纳入 {n} 只标的，但有效独立风险因子仅 {eff_factors:.1f} 个（平均相关 {avg_corr:.2f}），"
            "黑天鹅下存在明显同涨同跌隐形集中风险。"
        )
    elif (eff_factors is not None and eff_factors <= n * 0.55) or avg_corr >= 0.38 or len(top_clusters) >= 3:
        level, label, tone = "elevated", "联动偏高", "warning"
        summary = (
            f"纳入 {n} 只标的，有效独立风险因子约 {eff_factors:.1f} 个（平均相关 {avg_corr:.2f}），"
            f"发现 {len(clusters)} 组高相关配对（≥ {high_corr_threshold:.2f}），注意同类高 Beta 仓位叠加。"
        )
    else:
        level, label, tone = "diversified", "跨因子较分散", "positive"
        summary = (
            f"纳入 {n} 只标的，有效独立风险因子约 {eff_factors:.1f} 个（平均相关 {avg_corr:.2f}），"
            "跨标的分散度较好。"
        )

    return {
        "available": True,
        "window_days": window,
        "symbol_count": n,
        "effective_factors": eff_factors,
        "concentration_ratio": conc_ratio,
        "avg_pair_corr": avg_corr,
        "max_pair_corr": max_corr,
        "level": level,
        "label": label,
        "tone": tone,
        "summary": summary,
        "clusters": top_clusters,
    }


def rolling_academic_panel(
    frame: pd.DataFrame | None,
    spy_frame: pd.DataFrame | None = None,
    *,
    is_leveraged: bool = False,
    usd_turnover: bool = True,
) -> pd.DataFrame:
    """严格因果单向滚动学术因子面板（末行与 `compute_academic_factors` 逐项一致）。

    绝不跨越无效/断档日线，也不使用未来 K 线或静态基本面快照。
    """
    cols = [
        "factors_available",
        "yang_zhang_hv10_pct",
        "yang_zhang_hv20_pct",
        "yang_zhang_hv60_pct",
        "vol_accel_ratio",
        "vol_regime_shift",
        "ret_5d_pct",
        "high_52w_ratio",
        "residual_mom_z",
        "info_discreteness",
        "id_label",
        "overnight_20d_pct",
        "intraday_20d_pct",
        "tug_of_war_warning",
        "max5_21d_pct",
        "lottery_overheated",
        "realized_skew_60d",
        "amihud_20d",
        "avg_dollar_vol_20d",
        "illiquid_flag",
    ]
    if frame is None or frame.empty:
        return pd.DataFrame(columns=cols)

    n_total = len(frame)
    factors_available = np.zeros(n_total, dtype=bool)
    yz10_arr = np.full(n_total, np.nan, dtype=float)
    yz20_arr = np.full(n_total, np.nan, dtype=float)
    yz60_arr = np.full(n_total, np.nan, dtype=float)
    vol_accel_arr = np.full(n_total, np.nan, dtype=float)
    vol_shift_arr = np.zeros(n_total, dtype=bool)
    ret5_arr = np.full(n_total, np.nan, dtype=float)
    h52_ratio_arr = np.full(n_total, np.nan, dtype=float)
    res_mom_arr = np.full(n_total, np.nan, dtype=float)
    id_arr = np.full(n_total, np.nan, dtype=float)
    id_label_arr = np.full(n_total, "", dtype=object)
    on20_arr = np.full(n_total, np.nan, dtype=float)
    id20_arr = np.full(n_total, np.nan, dtype=float)
    tug_warn_arr = np.zeros(n_total, dtype=bool)
    max5_arr = np.full(n_total, np.nan, dtype=float)
    lottery_arr = np.zeros(n_total, dtype=bool)
    skew60_arr = np.full(n_total, np.nan, dtype=float)
    amihud_arr = np.full(n_total, np.nan, dtype=float)
    adv20_arr = np.full(n_total, np.nan, dtype=float)
    illiquid_arr = np.zeros(n_total, dtype=bool)

    is_regular = (
        (frame["session"] == "regular").to_numpy(dtype=bool)
        if "session" in frame.columns
        else np.ones(n_total, dtype=bool)
    )
    highs_all = pd.to_numeric(frame["high"], errors="coerce").to_numpy(dtype=float)
    lows_all = pd.to_numeric(frame["low"], errors="coerce").to_numpy(dtype=float)
    closes_all = pd.to_numeric(frame["close"], errors="coerce").to_numpy(dtype=float)
    has_open = "open" in frame.columns
    opens_all = pd.to_numeric(frame["open"], errors="coerce").to_numpy(dtype=float) if has_open else None
    vols_all = (
        pd.to_numeric(frame["volume"], errors="coerce").to_numpy(dtype=float)
        if "volume" in frame.columns
        else np.full(n_total, np.nan, dtype=float)
    )
    turn_all = (
        pd.to_numeric(frame["turnover"], errors="coerce").to_numpy(dtype=float)
        if "turnover" in frame.columns
        else np.full(n_total, np.nan, dtype=float)
    )

    valid = (
        is_regular
        & np.isfinite(closes_all)
        & (closes_all > 0)
        & np.isfinite(highs_all)
        & (highs_all > 0)
        & np.isfinite(lows_all)
        & (lows_all > 0)
        & (highs_all >= lows_all)
    )
    if opens_all is not None:
        valid = (
            valid
            & np.isfinite(opens_all)
            & (opens_all > 0)
            & (highs_all >= np.maximum(opens_all, closes_all) - 1e-9)
            & (lows_all <= np.minimum(opens_all, closes_all) + 1e-9)
        )
    if "volume" in frame.columns:
        valid = valid & np.isfinite(vols_all) & (vols_all >= 0)

    # 前向分段预处理 SPY 日收益率（严格禁止从尾部反推断档，防止未来断档反向改写历史）
    spy_ret_map: dict[Any, tuple[int, float]] = {}
    if spy_frame is not None and not spy_frame.empty:
        spy_reg = spy_frame[spy_frame["session"] == "regular"] if "session" in spy_frame.columns else spy_frame
        if not spy_reg.empty:
            s_c = pd.to_numeric(spy_reg["close"], errors="coerce").to_numpy(dtype=float)
            s_h = pd.to_numeric(spy_reg["high"], errors="coerce").to_numpy(dtype=float)
            s_l = pd.to_numeric(spy_reg["low"], errors="coerce").to_numpy(dtype=float)
            s_valid = (
                np.isfinite(s_c)
                & (s_c > 0)
                & np.isfinite(s_h)
                & (s_h > 0)
                & np.isfinite(s_l)
                & (s_l > 0)
                & (s_h >= s_l)
            )
            if "open" in spy_reg.columns:
                s_o = pd.to_numeric(spy_reg["open"], errors="coerce").to_numpy(dtype=float)
                s_valid = (
                    s_valid
                    & np.isfinite(s_o)
                    & (s_o > 0)
                    & (s_h >= np.maximum(s_o, s_c) - 1e-9)
                    & (s_l <= np.minimum(s_o, s_c) + 1e-9)
                )
            if "volume" in spy_reg.columns:
                s_v = pd.to_numeric(spy_reg["volume"], errors="coerce").to_numpy(dtype=float)
                s_valid = s_valid & np.isfinite(s_v) & (s_v >= 0)
            s_dates_ser = _trading_dates_series(spy_reg)
            if s_dates_ser is not None:
                s_dates = s_dates_ser.to_numpy()
                s_i = 0
                seg_id = 0
                s_len = len(spy_reg)
                while s_i < s_len:
                    if not s_valid[s_i]:
                        s_i += 1
                        continue
                    s_start = s_i
                    while s_i < s_len and s_valid[s_i]:
                        s_i += 1
                    seg_id += 1
                    if s_i - s_start >= 2:
                        seg_closes_s = s_c[s_start:s_i]
                        seg_rets_s = np.diff(seg_closes_s) / seg_closes_s[:-1]
                        for d_val, r_val in zip(s_dates[s_start + 1 : s_i], seg_rets_s):
                            if np.isfinite(r_val):
                                spy_ret_map[d_val] = (seg_id, float(r_val))

    all_dates = _trading_dates_series(frame)
    max5_threshold = 11.0 if is_leveraged else 6.5

    idx = 0
    while idx < n_total:
        if not valid[idx]:
            idx += 1
            continue
        seg_start = idx
        while idx < n_total and valid[idx]:
            idx += 1
        seg_end = idx
        seg_len = seg_end - seg_start
        if seg_len < 20:
            continue

        seg_c = closes_all[seg_start:seg_end]
        seg_h = highs_all[seg_start:seg_end]
        seg_l = lows_all[seg_start:seg_end]
        seg_o = opens_all[seg_start:seg_end] if opens_all is not None else None
        seg_v = vols_all[seg_start:seg_end]
        seg_t = turn_all[seg_start:seg_end]

        simple_rets = np.diff(seg_c) / seg_c[:-1]  # len = seg_len - 1, aligned to k >= 1
        log_rets = np.diff(np.log(seg_c))

        if seg_o is not None:
            o_prev_c = np.log(seg_o[1:] / seg_c[:-1])
            c_o = np.log(seg_c[1:] / seg_o[1:])
            h_c = np.log(np.maximum(seg_h[1:], 1e-12) / seg_c[1:])
            h_o = np.log(np.maximum(seg_h[1:], 1e-12) / seg_o[1:])
            l_c = np.log(np.maximum(seg_l[1:], 1e-12) / seg_c[1:])
            l_o = np.log(np.maximum(seg_l[1:], 1e-12) / seg_o[1:])
            rs = h_c * h_o + l_c * l_o
            g_on = seg_o[1:] / seg_c[:-1]
            g_id = seg_c[1:] / seg_o[1:]
        else:
            o_prev_c = c_o = rs = g_on = g_id = None

        typ_arr = ((seg_h[1:] + seg_l[1:] + seg_c[1:]) / 3.0) * seg_v[1:]
        dv_arr = np.where(np.isfinite(seg_t[1:]) & (seg_t[1:] > 0), seg_t[1:], typ_arr)

        # 维护截至当前 k 的已对齐 SPY 收益率对（完全前向递增，SPY 断档切段时清空重算）
        aligned_ri: list[float] = []
        aligned_rm: list[float] = []
        active_spy_seg: int | None = None
        seg_dates_arr = all_dates.iloc[seg_start:seg_end].to_numpy() if all_dates is not None else None

        def _yz_at(end_r_idx: int, window: int) -> float | None:
            if o_prev_c is None or end_r_idx + 1 < window:
                return None
            ow = o_prev_c[end_r_idx + 1 - window : end_r_idx + 1]
            cw = c_o[end_r_idx + 1 - window : end_r_idx + 1]
            rsw = rs[end_r_idx + 1 - window : end_r_idx + 1]
            if not (np.isfinite(ow).all() and np.isfinite(cw).all() and np.isfinite(rsw).all()):
                return None
            k_const = 0.34 / (1.34 + (window + 1.0) / (window - 1.0))
            tot_v = max(0.0, float(np.var(ow, ddof=1)) + k_const * float(np.var(cw, ddof=1)) + (1.0 - k_const) * float(np.mean(rsw)))
            val = finite(math.sqrt(tot_v) * math.sqrt(252.0) * 100.0)
            return round(val, 1) if val is not None else None

        for k in range(1, seg_len):
            r_idx = k - 1  # index into simple_rets / log_rets
            if spy_ret_map and seg_dates_arr is not None:
                d_k = seg_dates_arr[k]
                spy_entry = spy_ret_map.get(d_k)
                ri_k = float(simple_rets[r_idx])
                if spy_entry is not None and np.isfinite(ri_k):
                    s_seg, rm_k = spy_entry
                    if active_spy_seg is not None and s_seg != active_spy_seg:
                        aligned_ri.clear()
                        aligned_rm.clear()
                    active_spy_seg = s_seg
                    aligned_ri.append(ri_k)
                    aligned_rm.append(rm_k)

            if k + 1 < 20:
                continue

            pos = seg_start + k
            close_now = float(seg_c[k])
            if close_now <= 0:
                continue

            factors_available[pos] = True

            yz10 = _yz_at(r_idx, 10)
            yz20 = _yz_at(r_idx, 20)
            yz60 = _yz_at(r_idx, 60)
            if yz10 is not None:
                yz10_arr[pos] = yz10
            if yz20 is not None:
                yz20_arr[pos] = yz20
            if yz60 is not None:
                yz60_arr[pos] = yz60
            if yz10 is not None and yz60 is not None and yz60 > 0.5:
                accel = round(yz10 / yz60, 2)
                vol_accel_arr[pos] = accel
                vol_shift_arr[pos] = accel >= 1.6

            if k >= 5 and seg_c[k - 5] > 0:
                ret5_arr[pos] = round((close_now / float(seg_c[k - 5]) - 1.0) * 100.0, 2)

            if k + 1 >= 252:
                w52_start = k + 1 - 252
                h52 = float(np.max(seg_h[w52_start : k + 1]))
                if math.isfinite(h52) and h52 > 0:
                    h52_ratio_arr[pos] = round(close_now / h52, 4)

            if len(aligned_ri) >= 126:
                w = 252 if len(aligned_ri) >= 252 else 126
                w_ri = np.asarray(aligned_ri[-w:], dtype=float)
                w_rm = np.asarray(aligned_rm[-w:], dtype=float)
                var_mw = float(np.var(w_rm, ddof=1))
                if var_mw > 1e-12:
                    beta_est = float(np.cov(w_ri, w_rm, ddof=1)[0, 1] / var_mw)
                    eps_form = w_ri[:-21] - beta_est * w_rm[:-21]
                    eps_std = float(np.std(eps_form, ddof=1)) if len(eps_form) >= 20 else 0.0
                    if eps_std > 1e-12:
                        ir_val = float(np.sum(eps_form)) / (eps_std * math.sqrt(len(eps_form)))
                        if finite(ir_val) is not None:
                            res_mom_arr[pos] = round(ir_val, 2)

            n_rets = r_idx + 1
            rets_id: np.ndarray | None = None
            if n_rets >= 126:
                rets_id = simple_rets[max(0, n_rets - 252) : n_rets - 21]
            elif n_rets >= 60:
                rets_id = simple_rets[n_rets - 60 : n_rets]
            if rets_id is not None and len(rets_id) >= 30:
                cum_p = float(np.prod(1.0 + rets_id) - 1.0)
                p_pos = float(np.mean(rets_id > 0.0))
                p_neg = float(np.mean(rets_id < 0.0))
                sign_p = 1.0 if cum_p > 0.0 else (-1.0 if cum_p < 0.0 else 0.0)
                id_v = round(sign_p * (p_neg - p_pos), 3)
                id_arr[pos] = id_v
                if cum_p > 0.0 and id_v <= -0.10:
                    id_label_arr[pos] = "连续慢牛"
                elif cum_p > 0.0 and id_v >= 0.05:
                    id_label_arr[pos] = "脉冲跳涨"
                elif cum_p < 0.0 and id_v <= -0.10:
                    id_label_arr[pos] = "持续阴跌"
                else:
                    id_label_arr[pos] = "节奏均衡"

            if g_on is not None and n_rets >= 20:
                gon20 = g_on[n_rets - 20 : n_rets]
                gid20 = g_id[n_rets - 20 : n_rets]
                if np.isfinite(gon20).all() and np.isfinite(gid20).all():
                    on20 = (float(np.prod(gon20)) - 1.0) * 100.0
                    id20 = (float(np.prod(gid20)) - 1.0) * 100.0
                    on20_arr[pos] = round(on20, 2)
                    id20_arr[pos] = round(id20, 2)
                    tug_warn_arr[pos] = bool((on20 >= 4.0 and id20 <= -4.0) or (on20 - id20 >= 10.0 and id20 < -1.5))

            if n_rets >= 21:
                top5 = np.sort(simple_rets[n_rets - 21 : n_rets])[-5:]
                max5_v = float(np.mean(top5) * 100.0)
                if finite(max5_v) is not None:
                    max5_r = round(max5_v, 2)
                    max5_arr[pos] = max5_r
                    lottery_arr[pos] = max5_r >= max5_threshold

            if n_rets >= 60:
                lr60 = log_rets[n_rets - 60 : n_rets]
                mu60 = float(np.mean(lr60))
                sd60 = float(np.std(lr60, ddof=0))
                if sd60 > 1e-12:
                    sk = float(np.mean(((lr60 - mu60) / sd60) ** 3))
                    if finite(sk) is not None:
                        skew60_arr[pos] = round(sk, 2)

            if usd_turnover and "volume" in frame.columns and n_rets >= 20:
                r20 = simple_rets[n_rets - 20 : n_rets]
                dv20 = dv_arr[n_rets - 20 : n_rets]
                v_dv = np.isfinite(dv20) & (dv20 > 0) & np.isfinite(r20)
                if int(v_dv.sum()) >= 15:
                    avg_dv = float(np.mean(dv20[v_dv]))
                    amihud_v = float(np.mean((np.abs(r20[v_dv]) * 100.0) / (dv20[v_dv] / 1_000_000.0)))
                    if finite(avg_dv) is not None:
                        adv20_arr[pos] = round(avg_dv, 0)
                    if finite(amihud_v) is not None:
                        amihud_arr[pos] = round(amihud_v, 4)
                    illiquid_arr[pos] = bool(
                        (np.isfinite(adv20_arr[pos]) and adv20_arr[pos] < 5_000_000.0)
                        or (np.isfinite(amihud_arr[pos]) and amihud_arr[pos] > 0.5)
                    )

    return pd.DataFrame(
        {
            "factors_available": factors_available,
            "yang_zhang_hv10_pct": yz10_arr,
            "yang_zhang_hv20_pct": yz20_arr,
            "yang_zhang_hv60_pct": yz60_arr,
            "vol_accel_ratio": vol_accel_arr,
            "vol_regime_shift": vol_shift_arr,
            "ret_5d_pct": ret5_arr,
            "high_52w_ratio": h52_ratio_arr,
            "residual_mom_z": res_mom_arr,
            "info_discreteness": id_arr,
            "id_label": id_label_arr,
            "overnight_20d_pct": on20_arr,
            "intraday_20d_pct": id20_arr,
            "tug_of_war_warning": tug_warn_arr,
            "max5_21d_pct": max5_arr,
            "lottery_overheated": lottery_arr,
            "realized_skew_60d": skew60_arr,
            "amihud_20d": amihud_arr,
            "avg_dollar_vol_20d": adv20_arr,
            "illiquid_flag": illiquid_arr,
        },
        index=frame.index,
    )
