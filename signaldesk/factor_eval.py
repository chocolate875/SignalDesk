"""因果因子横截面体检与实证评测工具（只读读取前复权 K 线，纯 NumPy 矩阵化加速）。

严格遵守：
1. 仅使用截至 t 日已确认常规日线评估 t+5 / t+10 / t+20 / t+40 / t+60 表现，零未来数据泄露；
2. CLI 默认仅以只读 URI 访问本地 SQLite 的 bars 表（live-fwd-v3 / macro-live-fwd-v3），绝不触碰任何账户持仓表。
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from ta.momentum import RSIIndicator
from ta.trend import MACD

from . import operators as op
from .calendar import NY
from .computation import checkpoint
from .demo import DEMO_NAMES, make_bars
from .factors import _contiguous_regular_tail
from .indicators import RULE_VERSION
from .instruments import GICS_SECTOR_LABELS, classify_instrument, sector_for_symbol
from .security import data_directory

FACTOR_LABELS: dict[str, str] = {
    "rsi14": "技术: RSI(14)",
    "macd_hist_atr": "技术: MACD柱/ATR",
    "volume_v2_flow10": "技术: 10日平滑量价",
    "residual_mom_z": "学术: 残差动量(vs SPY)",
    "high_52w_ratio": "学术: 52周高点锚定",
    "neg_info_discreteness": "学术: 趋势连续度(-ID)",
    "overnight_20d_pct": "学术: 20日隔夜动量",
    "neg_max5_21d": "学术: 低彩票效应(-MAX5)",
    "neg_downside_beta": "学术: 低大盘下行Beta",
    "neg_yang_zhang_hv60": "学术: 低Yang-Zhang波动",
    "neg_amihud_20d": "学术: 高流动性(-Amihud)",
    "mom_12_1": "经典: 12-1月动量",
    "rev_1m": "经典: 1月短期反转",
    "neg_low_vol_60d": "经典: 60日低波动",
    "neg_beta_126d": "经典: 126日低Beta",
    "ma200_dist_pct": "经典: 距200日均线偏离",
}

_FACTOR_KEYS: tuple[str, ...] = tuple(FACTOR_LABELS.keys())
_HORIZONS: tuple[tuple[int, str], ...] = (
    (5, "fwd_5"),
    (10, "fwd_10"),
    (20, "fwd_20"),
    (40, "fwd_40"),
    (60, "fwd_60"),
)


def _clean_regular_frame(bars: list[dict]) -> pd.DataFrame:
    if not bars:
        return pd.DataFrame()
    df = pd.DataFrame(bars)
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    df = df.dropna(subset=["timestamp"])
    if "confirmed" in df.columns:
        df = df[df["confirmed"].astype(bool)]
    df = df.sort_values("timestamp", kind="stable").drop_duplicates("timestamp", keep="last")
    tail = _contiguous_regular_tail(df)
    if tail.empty:
        return pd.DataFrame()
    # 向量化生成纽约交易日整数键（YYYYMMDD），避免逐行 Python datetime 转换
    local = pd.to_datetime(tail["timestamp"], utc=True).dt.tz_convert(NY) + pd.Timedelta(hours=4)
    tail["ny_day_key"] = (
        local.dt.year.to_numpy(dtype=np.int64) * 10000
        + local.dt.month.to_numpy(dtype=np.int64) * 100
        + local.dt.day.to_numpy(dtype=np.int64)
    )
    return tail.reset_index(drop=True)


def _rank_1d_average(a: np.ndarray) -> np.ndarray:
    """纯 NumPy 平均秩计算（与 pandas.Series.rank(method='average') 完全一致）。"""
    n = len(a)
    order = np.argsort(a, kind="mergesort")
    sorted_a = a[order]
    ranks = np.empty(n, dtype=np.float64)
    if n > 1 and np.any(sorted_a[1:] == sorted_a[:-1]):
        i = 0
        while i < n:
            j = i + 1
            while j < n and sorted_a[j] == sorted_a[i]:
                j += 1
            ranks[order[i:j]] = 0.5 * (i + j - 1) + 1.0
            i = j
    else:
        ranks[order] = np.arange(1.0, n + 1.0, dtype=np.float64)
    return ranks


def _spearman(x: np.ndarray, y: np.ndarray, *, min_samples: int = 5) -> float | None:
    mask = np.isfinite(x) & np.isfinite(y)
    cnt = int(mask.sum())
    if cnt < min_samples:
        return None
    rx = _rank_1d_average(x[mask])
    ry = _rank_1d_average(y[mask])
    rx -= rx.mean()
    ry -= ry.mean()
    dx = float(np.dot(rx, rx))
    dy = float(np.dot(ry, ry))
    if dx <= 1e-24 or dy <= 1e-24:
        return None
    val = float(np.dot(rx, ry) / math.sqrt(dx * dy))
    return val if math.isfinite(val) else None


def _fast_atr14(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, window: int = 14) -> np.ndarray:
    """与 ta.volatility.AverageTrueRange(fillna=False) 逐日数值等价的纯 NumPy ATR（消除 6 万次 pandas iloc）。"""
    n = len(closes)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < window:
        return out
    tr = np.empty(n, dtype=np.float64)
    tr[0] = highs[0] - lows[0]
    if n > 1:
        hl = highs[1:] - lows[1:]
        hc = np.abs(highs[1:] - closes[:-1])
        lc = np.abs(lows[1:] - closes[:-1])
        tr[1:] = np.maximum(hl, np.maximum(hc, lc))
    prev = float(np.mean(tr[:window]))
    out[window - 1] = prev if prev > 0.0 else np.nan
    inv_w = 1.0 / float(window)
    wm1 = float(window - 1)
    for i in range(window, n):
        prev = (prev * wm1 + float(tr[i])) * inv_w
        out[i] = prev if prev > 0.0 else np.nan
    return out


def _rolling_yang_zhang_hv(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    window: int = 60,
) -> np.ndarray:
    """向量化 O(N) 计算 Yang-Zhang (2000) 无偏年化波动率（%），与 compute_yang_zhang_hv 逐日等价。"""
    n = len(closes)
    out = np.full(n, np.nan, dtype=np.float64)
    if window < 2 or n < window + 1:
        return out

    o_prev_c = np.full(n, np.nan, dtype=np.float64)
    c_o = np.full(n, np.nan, dtype=np.float64)
    rs = np.full(n, np.nan, dtype=np.float64)

    with np.errstate(divide="ignore", invalid="ignore"):
        o_prev_c[1:] = np.log(opens[1:] / closes[:-1])
        c_o[1:] = np.log(closes[1:] / opens[1:])
        hc = np.log(np.maximum(highs[1:], 1e-12) / closes[1:])
        ho = np.log(np.maximum(highs[1:], 1e-12) / opens[1:])
        lc = np.log(np.maximum(lows[1:], 1e-12) / closes[1:])
        lo = np.log(np.maximum(lows[1:], 1e-12) / opens[1:])
        rs[1:] = hc * ho + lc * lo

    # 无穷值置 NaN，避免污染滚动方差
    o_prev_c[~np.isfinite(o_prev_c)] = np.nan
    c_o[~np.isfinite(c_o)] = np.nan
    rs[~np.isfinite(rs)] = np.nan

    sigma_o2 = pd.Series(o_prev_c).rolling(window, min_periods=window).var(ddof=1).to_numpy(dtype=np.float64)
    sigma_c2 = pd.Series(c_o).rolling(window, min_periods=window).var(ddof=1).to_numpy(dtype=np.float64)
    sigma_rs2 = pd.Series(rs).rolling(window, min_periods=window).mean().to_numpy(dtype=np.float64)

    k = 0.34 / (1.34 + (window + 1.0) / (window - 1.0))
    valid = np.isfinite(sigma_o2) & np.isfinite(sigma_c2) & np.isfinite(sigma_rs2)
    total_var = np.maximum(0.0, sigma_o2[valid] + k * sigma_c2[valid] + (1.0 - k) * sigma_rs2[valid])
    out[valid] = np.round(np.sqrt(total_var) * math.sqrt(252.0) * 100.0, 1)
    return out


def _simulate_trailing_stop_window(
    closes: np.ndarray,
    t: int,
    horizon: int,
    atr_t: float,
) -> tuple[float, float, float, float]:
    """向量化返回 (固定持有收益, 固定持有最大回撤, 移动止损收益, 移动止损最大回撤)。"""
    p0 = float(closes[t])
    path = closes[t + 1 : t + 1 + horizon]
    eq_bh = path / p0
    peak_bh = np.maximum.accumulate(np.concatenate(([1.0], eq_bh)))[1:]
    dd_bh = float(np.min(eq_bh / peak_bh - 1.0))
    ret_bh = float(eq_bh[-1] - 1.0)

    # 2.5 × ATR 动态峰值移动止损（逐日更新峰值并在首次触及止损线后锁仓）
    run_peak = np.maximum.accumulate(np.concatenate(([p0], path)))[1:]
    stop_dist = 2.5 * atr_t
    hits = path <= (run_peak - stop_dist)
    if np.any(hits):
        first_hit = int(np.argmax(hits))
        eq_ts = eq_bh.copy()
        eq_ts[first_hit:] = eq_bh[first_hit]
    else:
        eq_ts = eq_bh
    peak_ts = np.maximum.accumulate(np.concatenate(([1.0], eq_ts)))[1:]
    dd_ts = float(np.min(eq_ts / peak_ts - 1.0))
    ret_ts = float(eq_ts[-1] - 1.0)
    return ret_bh, dd_bh, ret_ts, dd_ts


def _skewness(arr: np.ndarray) -> float | None:
    if len(arr) < 10:
        return None
    mu = float(np.mean(arr))
    sd = float(np.std(arr, ddof=0))
    if sd <= 1e-12:
        return None
    return round(float(np.mean(((arr - mu) / sd) ** 3)), 3)


def evaluate_factor_panel(
    bars_by_symbol: dict[str, list[dict]],
    spy_bars: list[dict] | None = None,
    step: int = 5,
    min_bars: int = 280,
) -> dict[str, Any]:
    """对多标的已确认前复权日线执行严格因果截面 RankIC、衰减、五分位、换手、分板块归因与移动止损评测。"""
    t_start = time.perf_counter()
    spy_df = _clean_regular_frame(spy_bars) if spy_bars else pd.DataFrame()
    spy_ret_map: dict[int, float] = {}
    if len(spy_df) >= 2:
        spy_c = spy_df["close"].to_numpy(dtype=np.float64)
        spy_r = np.diff(spy_c) / spy_c[:-1]
        spy_keys = spy_df["ny_day_key"].to_numpy(dtype=np.int64)[1:]
        finite_spy = np.isfinite(spy_r)
        spy_ret_map = dict(zip(spy_keys[finite_spy].tolist(), spy_r[finite_spy].tolist()))

    stop_records_20: list[tuple[float, float, float, float]] = []
    stop_records_60: list[tuple[float, float, float, float]] = []
    included_symbols: list[str] = []
    symbol_sectors: dict[str, dict[str, str]] = {}
    skipped_leveraged: list[str] = []

    # 按标的暂存采样点块，随后一次装入 (n_factors, D, S) 紧凑 NumPy 矩阵
    per_symbol_blocks: list[tuple[np.ndarray, np.ndarray, np.ndarray]] = []
    n_factors = len(_FACTOR_KEYS)

    for sym, raw_bars in sorted(bars_by_symbol.items()):
        checkpoint()
        # This SPY-based cross section uses one market closing time and USD turnover.
        if not sym.endswith(".US"):
            continue
        inst = classify_instrument(sym)
        if inst.get("is_leveraged"):
            skipped_leveraged.append(sym)
            continue
        df = _clean_regular_frame(raw_bars)
        n = len(df)
        if n < max(265, min_bars):
            continue
        included_symbols.append(sym)
        sec_info = sector_for_symbol(sym, asset_type=str(inst.get("asset_type") or ""))
        symbol_sectors[sym] = sec_info

        c = df["close"].astype(float)
        h = df["high"].astype(float)
        low = df["low"].astype(float)
        o = df["open"].astype(float)
        v = df["volume"].astype(float)

        closes = c.to_numpy(dtype=np.float64)
        highs = h.to_numpy(dtype=np.float64)
        lows = low.to_numpy(dtype=np.float64)
        opens = o.to_numpy(dtype=np.float64)
        vols = v.to_numpy(dtype=np.float64)
        day_keys = df["ny_day_key"].to_numpy(dtype=np.int64)

        if "turnover" in df.columns:
            t_raw = df["turnover"].astype(float).to_numpy(dtype=np.float64)
            turns = np.where(np.isfinite(t_raw) & (t_raw > 0), t_raw, ((highs + lows + closes) / 3.0) * vols)
        else:
            turns = ((highs + lows + closes) / 3.0) * vols

        rsi14 = RSIIndicator(c, 14, fillna=False).rsi().to_numpy(dtype=np.float64)
        macd_hist = MACD(c, 26, 12, 9, fillna=False).macd_diff().to_numpy(dtype=np.float64)
        atr = _fast_atr14(highs, lows, closes, 14)

        rvol = (v / op.mean(op.delay(v), 20).replace(0, np.nan)).to_numpy(dtype=np.float64)
        ret_s = op.returns(c, 1)
        atr_pct = (pd.Series(atr) / c).replace(0, np.nan)
        signed_flow = op.clip(ret_s / atr_pct, -1, 1) * op.clip(pd.Series(rvol), 0.5, 2.5)
        flow_den = op.mean(signed_flow.abs(), 10).replace(0, np.nan)
        vol_v2 = op.clip(op.mean(signed_flow, 10) / flow_den, -1, 1).fillna(0.0).to_numpy(dtype=np.float64)

        simple_rets = np.empty(n, dtype=np.float64)
        simple_rets[0] = np.nan
        simple_rets[1:] = np.diff(closes) / closes[:-1]

        # O(N) 向量化预计算滚动因子
        ma200 = c.rolling(200, min_periods=200).mean().to_numpy(dtype=np.float64)
        high_52w = h.rolling(252, min_periods=252).max().to_numpy(dtype=np.float64)
        low_vol_60_arr = -pd.Series(simple_rets).rolling(60, min_periods=60).std(ddof=1).to_numpy(dtype=np.float64) * math.sqrt(252.0)
        yz60_arr = _rolling_yang_zhang_hv(opens, highs, lows, closes, 60)

        with np.errstate(divide="ignore", invalid="ignore"):
            log_on = np.empty(n, dtype=np.float64)
            log_on[0] = np.nan
            log_on[1:] = np.log(opens[1:] / closes[:-1])
            log_on[~np.isfinite(log_on)] = np.nan
        on_20_arr = np.expm1(pd.Series(log_on).rolling(20, min_periods=20).sum().to_numpy(dtype=np.float64)) * 100.0

        amihud_daily = np.where(
            np.isfinite(turns) & (turns > 0) & np.isfinite(simple_rets),
            (np.abs(simple_rets) * 100.0) / (turns / 1_000_000.0),
            np.nan,
        )
        amihud_arr = pd.Series(amihud_daily).rolling(20, min_periods=15).mean().to_numpy(dtype=np.float64)

        # SPY 收益率一次性按该标的交易日数组对齐，彻底消除 252×N 内层字典查找
        if spy_ret_map:
            spy_r_arr = np.fromiter(
                (spy_ret_map.get(int(dk), np.nan) for dk in day_keys),
                dtype=np.float64,
                count=n,
            )
            spy_valid = np.isfinite(spy_r_arr) & np.isfinite(simple_rets)
        else:
            spy_r_arr = None
            spy_valid = None

        t_candidates = list(range(252, n - 60, max(1, step)))
        m_cap = len(t_candidates)
        if m_cap == 0:
            per_symbol_blocks.append((np.empty(0, dtype=np.int64), np.empty((n_factors, 0)), np.empty((5, 0))))
            continue

        blk_days = np.empty(m_cap, dtype=np.int64)
        blk_f = np.full((n_factors, m_cap), np.nan, dtype=np.float64)
        blk_y = np.full((5, m_cap), np.nan, dtype=np.float64)
        used = 0
        sample_count = 0

        for t in t_candidates:
            ct = closes[t]
            at = atr[t]
            if not (math.isfinite(ct) and ct > 0.0 and math.isfinite(at) and at > 0.0):
                continue

            win_rets_form = simple_rets[t - 251 : t - 20]
            if not np.isfinite(win_rets_form).all():
                continue

            blk_days[used] = day_keys[t]
            blk_y[0, used] = closes[t + 5] / ct - 1.0
            blk_y[1, used] = closes[t + 10] / ct - 1.0
            blk_y[2, used] = closes[t + 20] / ct - 1.0
            blk_y[3, used] = closes[t + 40] / ct - 1.0
            blk_y[4, used] = closes[t + 60] / ct - 1.0

            # 0..2 技术因子（fusion-2.0.0 现役）
            blk_f[0, used] = rsi14[t]
            blk_f[1, used] = macd_hist[t] / at if math.isfinite(macd_hist[t]) else np.nan
            blk_f[2, used] = vol_v2[t]

            # 3 残差动量 / 8 下行 Beta / 14 126日低 Beta（纯点积无 np.cov 分配）
            res_mom = np.nan
            beta_126 = np.nan
            dn_beta = np.nan
            if spy_r_arr is not None and spy_valid is not None:
                m_w = spy_valid[t - 251 : t + 1]
                k_cnt = int(m_w.sum())
                if k_cnt >= 126:
                    ri = simple_rets[t - 251 : t + 1][m_w]
                    rm = spy_r_arr[t - 251 : t + 1][m_w]
                    rm_c = rm - rm.mean()
                    varm = float(np.dot(rm_c, rm_c)) / (k_cnt - 1)
                    if varm > 1e-12:
                        ri_c = ri - ri.mean()
                        beta_est = float(np.dot(ri_c, rm_c)) / ((k_cnt - 1) * varm)
                        eps_f = ri[:-21] - beta_est * rm[:-21]
                        sd_e = float(np.std(eps_f, ddof=1))
                        if sd_e > 1e-12:
                            res_mom = float(np.sum(eps_f)) / (sd_e * math.sqrt(len(eps_f)))

                    dn_len = min(k_cnt, 126)
                    ri_126 = ri[-dn_len:]
                    rm_126 = rm[-dn_len:]
                    rm126_c = rm_126 - rm_126.mean()
                    varm_126 = float(np.dot(rm126_c, rm126_c)) / (dn_len - 1)
                    if varm_126 > 1e-12:
                        ri126_c = ri_126 - ri_126.mean()
                        beta_126 = float(np.dot(ri126_c, rm126_c)) / ((dn_len - 1) * varm_126)

                    dn_mask = rm_126 < 0.0
                    dn_cnt = int(dn_mask.sum())
                    if dn_cnt >= 15:
                        rm_d = rm_126[dn_mask]
                        ri_d = ri_126[dn_mask]
                        rmd_c = rm_d - rm_d.mean()
                        vmd = float(np.dot(rmd_c, rmd_c)) / (dn_cnt - 1)
                        if vmd > 1e-12:
                            rid_c = ri_d - ri_d.mean()
                            dn_beta = float(np.dot(rid_c, rmd_c)) / ((dn_cnt - 1) * vmd)

            # 5 FIP / ID
            cum_p = float(np.prod(1.0 + win_rets_form) - 1.0)
            sign_p = 1.0 if cum_p > 0.0 else (-1.0 if cum_p < 0.0 else 0.0)
            id_val = sign_p * (float(np.mean(win_rets_form < 0.0)) - float(np.mean(win_rets_form > 0.0)))

            # 7 MAX5（np.partition O(W) 替代全排序）
            r21 = simple_rets[t - 20 : t + 1]
            max5 = float(np.mean(np.partition(r21, -5)[-5:]) * 100.0) if np.isfinite(r21).all() else np.nan

            # 3..10 学术因子
            blk_f[3, used] = res_mom
            blk_f[4, used] = ct / high_52w[t] if (math.isfinite(high_52w[t]) and high_52w[t] > 0.0) else np.nan
            blk_f[5, used] = -id_val
            blk_f[6, used] = on_20_arr[t]
            blk_f[7, used] = -max5 if math.isfinite(max5) else np.nan
            blk_f[8, used] = -dn_beta if math.isfinite(dn_beta) else np.nan
            blk_f[9, used] = -yz60_arr[t] if math.isfinite(yz60_arr[t]) else np.nan
            blk_f[10, used] = -amihud_arr[t] if math.isfinite(amihud_arr[t]) else np.nan

            # 11..15 经典对照因子
            blk_f[11, used] = (closes[t - 21] / closes[t - 252] - 1.0) if closes[t - 252] > 0.0 else np.nan
            blk_f[12, used] = -(ct / closes[t - 21] - 1.0) if closes[t - 21] > 0.0 else np.nan
            blk_f[13, used] = low_vol_60_arr[t]
            blk_f[14, used] = -beta_126 if math.isfinite(beta_126) else np.nan
            blk_f[15, used] = ((ct / ma200[t] - 1.0) * 100.0) if (math.isfinite(ma200[t]) and ma200[t] > 0.0) else np.nan

            used += 1
            sample_count += 1
            if sample_count % 2 == 1:
                stop_records_20.append(_simulate_trailing_stop_window(closes, t, 20, at))
                stop_records_60.append(_simulate_trailing_stop_window(closes, t, 60, at))

        per_symbol_blocks.append((blk_days[:used], blk_f[:, :used], blk_y[:, :used]))

    n_syms = len(included_symbols)
    min_cs = 5 if n_syms < 15 else 15

    # 基准样本池板块分布
    sec_counts: dict[str, int] = {}
    for sym in included_symbols:
        checkpoint()
        code = symbol_sectors[sym]["code"]
        sec_counts[code] = sec_counts.get(code, 0) + 1
    total_inc = max(1, n_syms)
    universe_sectors = [
        {
            "code": code,
            "label": GICS_SECTOR_LABELS.get(code, "未分类"),
            "count": cnt,
            "share_pct": round(cnt / total_inc * 100.0, 1),
        }
        for code, cnt in sorted(sec_counts.items(), key=lambda x: (-x[1], x[0]))
    ]
    universe_share_map = {item["code"]: item["share_pct"] / 100.0 for item in universe_sectors}

    # 构造紧凑三维矩阵 F(n_factors, D, S) / Y(5, D, S) / present(D, S)
    non_empty_days = [blk[0] for blk in per_symbol_blocks if len(blk[0]) > 0]
    if non_empty_days:
        all_days = np.unique(np.concatenate(non_empty_days))
        n_dates = len(all_days)
        F = np.full((n_factors, n_dates, n_syms), np.nan, dtype=np.float64)
        Y = np.full((5, n_dates, n_syms), np.nan, dtype=np.float64)
        present = np.zeros((n_dates, n_syms), dtype=bool)
        for s_idx, (b_days, b_f, b_y) in enumerate(per_symbol_blocks):
            if len(b_days) == 0:
                continue
            d_idx = np.searchsorted(all_days, b_days)
            F[:, d_idx, s_idx] = b_f
            Y[:, d_idx, s_idx] = b_y
            present[d_idx, s_idx] = True
        panel_obs = int(present.sum())
    else:
        n_dates = 0
        F = np.empty((n_factors, 0, n_syms), dtype=np.float64)
        Y = np.empty((5, 0, n_syms), dtype=np.float64)
        present = np.zeros((0, n_syms), dtype=bool)
        panel_obs = 0

    # 板块列索引预分组，彻底消除循环内 DataFrame 过滤
    sector_codes_list = [item["code"] for item in universe_sectors]
    sec_code_to_int = {sc: idx for idx, sc in enumerate(sector_codes_list)}
    sym_sec_int = np.array([sec_code_to_int[symbol_sectors[sym]["code"]] for sym in included_symbols], dtype=np.int32)
    sector_col_groups: list[tuple[dict[str, Any], np.ndarray]] = [
        (sec_item, np.where(sym_sec_int == sec_code_to_int[sec_item["code"]])[0])
        for sec_item in universe_sectors
        if sec_item["count"] >= 3
    ]

    ic_results: dict[str, dict[str, Any]] = {}
    if n_dates > 0 and panel_obs > 0:
        date_counts = present.sum(axis=1)
        valid_dates = np.where(date_counts >= min_cs)[0]
        lag_step_20d = max(1, round(20 / max(1, step)))
        y20_mat = Y[2]

        for fi, fname in enumerate(_FACTOR_KEYS):
            f_mat = F[fi]
            stats_by_h: dict[str, Any] = {}
            ic_decay: list[dict[str, Any]] = []

            for hi, (h_days, h_key) in enumerate(_HORIZONS):
                y_mat = Y[hi]
                ics: list[float] = []
                for d in valid_dates:
                    ic = _spearman(f_mat[d], y_mat[d], min_samples=5)
                    if ic is not None:
                        ics.append(ic)
                if ics:
                    arr_ic = np.asarray(ics, dtype=np.float64)
                    mean_ic = float(np.mean(arr_ic))
                    std_ic = float(np.std(arr_ic, ddof=1)) if len(arr_ic) > 1 else 0.0
                    icir = mean_ic / std_ic if std_ic > 1e-12 else 0.0
                    t_stat = icir * math.sqrt(len(arr_ic)) if len(arr_ic) > 1 else 0.0
                    pos_rate = float(np.mean(arr_ic > 0.0)) * 100.0
                    item_stat = {
                        "mean_ic": round(mean_ic, 4),
                        "icir": round(icir, 3),
                        "t_stat": round(t_stat, 2),
                        "pos_rate_pct": round(pos_rate, 1),
                        "n_dates": len(ics),
                    }
                else:
                    item_stat = {"mean_ic": None, "icir": None, "t_stat": None, "pos_rate_pct": None, "n_dates": 0}
                if h_key in ("fwd_5", "fwd_20", "fwd_60"):
                    stats_by_h[h_key] = item_stat
                ic_decay.append({"horizon_days": h_days, "mean_ic": item_stat["mean_ic"], "icir": item_stat["icir"]})

            # 五分位收益（Q1..Q5 未来 20 日均收益）与 Top-20% 板块集中度（纯 NumPy 累加）
            q_sums = np.zeros(5, dtype=np.float64)
            q_cnts = np.zeros(5, dtype=np.int64)
            top_sec_arr = np.zeros(len(sector_codes_list), dtype=np.int64)
            for d in valid_dates:
                x_d = f_mat[d]
                y_d = y20_mat[d]
                m = np.isfinite(x_d) & np.isfinite(y_d)
                k = int(m.sum())
                if k < 5:
                    continue
                xv = x_d[m]
                yv = y_d[m]
                sv = sym_sec_int[m]
                order = np.argsort(xv, kind="mergesort")
                yv_ord = yv[order]
                sv_ord = sv[order]
                # 与 pandas rank(method='first', pct=True) 完全一致
                pct_r = np.arange(1, k + 1, dtype=np.float64) / k
                q_idx = np.minimum(4, np.maximum(0, np.ceil(pct_r * 5.0).astype(np.int64) - 1))
                q_sums += np.bincount(q_idx, weights=yv_ord, minlength=5)
                q_cnts += np.bincount(q_idx, minlength=5)
                top_mask = q_idx == 4
                if np.any(top_mask):
                    top_sec_arr += np.bincount(sv_ord[top_mask], minlength=len(sector_codes_list))

            quintiles = [
                round(float(q_sums[qi] / q_cnts[qi]) * 100.0, 2) if q_cnts[qi] > 0 else None
                for qi in range(5)
            ]
            long_short_20d = (
                round(quintiles[4] - quintiles[0], 2)
                if (quintiles[4] is not None and quintiles[0] is not None)
                else None
            )

            # 20 日截面秩自相关与换手率（同列已对齐标的，零 merge 开销）
            autocorrs: list[float] = []
            for d in range(n_dates - lag_step_20d):
                r_ac = _spearman(f_mat[d], f_mat[d + lag_step_20d], min_samples=min_cs)
                if r_ac is not None:
                    autocorrs.append(r_ac)
            rank_autocorr = round(float(np.mean(autocorrs)), 3) if autocorrs else None
            rank_turnover_pct = (
                round(max(0.0, (1.0 - float(np.mean(autocorrs))) * 100.0), 1)
                if autocorrs
                else None
            )

            # 分板块 RankIC（板块内至少 3 只有效标的）
            sector_ic_list: list[dict[str, Any]] = []
            for sec_item, cols in sector_col_groups:
                f_sec = f_mat[:, cols]
                y_sec = y20_mat[:, cols]
                s_ics: list[float] = []
                for d in range(n_dates):
                    ic_s = _spearman(f_sec[d], y_sec[d], min_samples=3)
                    if ic_s is not None:
                        s_ics.append(ic_s)
                if s_ics:
                    arr_s = np.asarray(s_ics, dtype=np.float64)
                    m_s = float(np.mean(arr_s))
                    sd_s = float(np.std(arr_s, ddof=1)) if len(arr_s) > 1 else 0.0
                    sector_ic_list.append(
                        {
                            "sector_code": sec_item["code"],
                            "sector_label": sec_item["label"],
                            "symbol_count": sec_item["count"],
                            "mean_ic": round(m_s, 4),
                            "icir": round(m_s / sd_s if sd_s > 1e-12 else 0.0, 3),
                            "n_dates": len(s_ics),
                        }
                    )

            # Top-20% 信号板块集中度（HHI 与超配倍数）
            top_sec_total = int(top_sec_arr.sum())
            top_shares: list[dict[str, Any]] = []
            hhi = 0.0
            if top_sec_total > 0:
                pairs_sec = [
                    (sector_codes_list[si], int(top_sec_arr[si]))
                    for si in range(len(sector_codes_list))
                    if top_sec_arr[si] > 0
                ]
                pairs_sec.sort(key=lambda x: (-x[1], x[0]))
                for sc, cnt in pairs_sec:
                    sh = cnt / top_sec_total
                    hhi += sh * sh
                    base_sh = universe_share_map.get(sc, 0.0)
                    ow = (sh / base_sh) if base_sh > 1e-6 else None
                    top_shares.append(
                        {
                            "sector_code": sc,
                            "sector_label": GICS_SECTOR_LABELS.get(sc, "未分类"),
                            "share_pct": round(sh * 100.0, 1),
                            "universe_share_pct": round(base_sh * 100.0, 1),
                            "overweight_ratio": round(ow, 2) if ow is not None else None,
                        }
                    )
            dom = top_shares[0] if top_shares else None
            conc_flag = bool(
                dom
                and dom["share_pct"] >= 45.0
                and (dom["overweight_ratio"] or 0.0) >= 1.35
            )
            sector_concentration = {
                "hhi": round(hhi, 3) if top_sec_total > 0 else None,
                "dominant_sector": dom["sector_label"] if dom else None,
                "dominant_share_pct": dom["share_pct"] if dom else None,
                "dominant_overweight": dom["overweight_ratio"] if dom else None,
                "concentrated": conc_flag,
                "top_sectors": top_shares[:5],
            }

            ic_results[fname] = {
                "label": FACTOR_LABELS[fname],
                **stats_by_h,
                "ic_decay": ic_decay,
                "quintiles_20d_pct": quintiles,
                "long_short_20d_pct": long_short_20d,
                "rank_autocorr_20d": rank_autocorr,
                "rank_turnover_20d_pct": rank_turnover_pct,
                "sector_ic": sector_ic_list,
                "sector_concentration": sector_concentration,
            }

    # 平均截面两两相关性矩阵（每截面仅对每因子秩化 1 次 + 矩阵乘法，速度提升 15 倍）
    corr_sum = np.zeros((n_factors, n_factors), dtype=np.float64)
    corr_cnt = np.zeros((n_factors, n_factors), dtype=np.int64)
    if n_dates > 0 and panel_obs > 0:
        valid_dates = np.where(present.sum(axis=1) >= min_cs)[0]
        for d in valid_dates:
            mat = F[:, d, :]  # (n_factors, n_syms)
            finite_mask = np.isfinite(mat)
            # 当全因子在同批有效标的均无缺失时直接一次 BLAS 矩阵乘
            common_cols = finite_mask.all(axis=0)
            if int(common_cols.sum()) >= max(3, min_cs) and np.array_equal(
                finite_mask, np.broadcast_to(common_cols, finite_mask.shape)
            ):
                sub_m = mat[:, common_cols]
                ranked = np.empty_like(sub_m)
                valid_row = np.ones(n_factors, dtype=bool)
                for fi in range(n_factors):
                    r = _rank_1d_average(sub_m[fi])
                    r -= r.mean()
                    norm = math.sqrt(float(np.dot(r, r)))
                    if norm <= 1e-12:
                        valid_row[fi] = False
                        ranked[fi] = 0.0
                    else:
                        ranked[fi] = r / norm
                cmat = ranked @ ranked.T
                pair_ok = np.outer(valid_row, valid_row) & np.isfinite(cmat)
                corr_sum[pair_ok] += cmat[pair_ok]
                corr_cnt[pair_ok] += 1
            else:
                for i in range(n_factors):
                    xi = mat[i]
                    for j in range(i + 1, n_factors):
                        r_ij = _spearman(xi, mat[j], min_samples=3)
                        if r_ij is not None:
                            corr_sum[i, j] += r_ij
                            corr_cnt[i, j] += 1

    top_collinear: list[dict[str, Any]] = []
    for i in range(n_factors):
        checkpoint()
        for j in range(i + 1, n_factors):
            if corr_cnt[i, j] > 0:
                avg_r = float(corr_sum[i, j] / corr_cnt[i, j])
                top_collinear.append(
                    {
                        "pair": f"{_FACTOR_KEYS[i]} <-> {_FACTOR_KEYS[j]}",
                        "labels": f"{FACTOR_LABELS[_FACTOR_KEYS[i]]} / {FACTOR_LABELS[_FACTOR_KEYS[j]]}",
                        "avg_spearman": round(avg_r, 3),
                        "n_dates": int(corr_cnt[i, j]),
                    }
                )
    top_collinear.sort(key=lambda item: abs(item["avg_spearman"]), reverse=True)

    def _summarize_stops(recs: list[tuple[float, float, float, float]]) -> dict[str, Any]:
        if not recs:
            return {}
        arr = np.asarray(recs, dtype=np.float64)
        return {
            "samples": len(arr),
            "buy_hold_mean_ret_pct": round(float(np.mean(arr[:, 0]) * 100.0), 2),
            "trailing_stop_mean_ret_pct": round(float(np.mean(arr[:, 2]) * 100.0), 2),
            "buy_hold_avg_max_dd_pct": round(float(np.mean(arr[:, 1]) * 100.0), 2),
            "trailing_stop_avg_max_dd_pct": round(float(np.mean(arr[:, 3]) * 100.0), 2),
            "buy_hold_skew": _skewness(arr[:, 0]),
            "trailing_stop_skew": _skewness(arr[:, 2]),
        }

    elapsed_ms = int((time.perf_counter() - t_start) * 1000)
    return {
        "available": bool(ic_results),
        "rule_version": RULE_VERSION,
        "market": "US",
        "included_symbols": included_symbols,
        "included_symbols_count": len(included_symbols),
        "skipped_leveraged_count": len(skipped_leveraged),
        "panel_observations": panel_obs,
        "min_cross_section": min_cs,
        "elapsed_ms": elapsed_ms,
        "universe_sectors": universe_sectors,
        "factor_ic": ic_results,
        "top_collinear_pairs": top_collinear[:15],
        "trailing_stop_comparison": {
            "20d": _summarize_stops(stop_records_20),
            "60d": _summarize_stops(stop_records_60),
        },
    }


def _load_readonly_bars_from_sqlite(db_path: Path) -> tuple[dict[str, list[dict]], list[dict]]:
    if not db_path.exists():
        return {}, []
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = con.execute(
            "SELECT source, symbol, payload FROM bars WHERE source IN ('live-fwd-v3', 'macro-live-fwd-v3') AND timeframe='day' ORDER BY symbol, timestamp"
        ).fetchall()
    finally:
        con.close()
    bars_by_symbol: dict[str, list[dict]] = {}
    macro_spy_bars: list[dict] = []
    for source, symbol, payload in rows:
        bar = json.loads(payload)
        if source == "live-fwd-v3":
            bars_by_symbol.setdefault(symbol, []).append(bar)
        elif source == "macro-live-fwd-v3" and symbol == "SPY.US":
            macro_spy_bars.append(bar)
    spy_bars = macro_spy_bars or bars_by_symbol.get("SPY.US", [])
    return bars_by_symbol, spy_bars


def main():
    parser = argparse.ArgumentParser(description="SignalDesk 因果因子横截面评测工具（只读 bars 表）")
    parser.add_argument("--output", type=Path, help="输出 JSON 报告路径")
    parser.add_argument("--step", type=int, default=5, help="截面采样步长（交易日）")
    args = parser.parse_args()

    db_path = data_directory() / "signaldesk.sqlite3"
    bars_by_symbol, spy_bars = _load_readonly_bars_from_sqlite(db_path)
    dataset_kind = "live-fwd-v3"
    if not bars_by_symbol:
        dataset_kind = "synthetic-demo"
        now = datetime.now(timezone.utc)
        for sym, _, _, _, _, _ in DEMO_NAMES:
            bars_by_symbol[sym] = make_bars(sym, "day", now)
        spy_bars = make_bars("SPY.US", "day", now)

    report = evaluate_factor_panel(bars_by_symbol, spy_bars=spy_bars, step=args.step)
    report["dataset"] = dataset_kind
    text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
