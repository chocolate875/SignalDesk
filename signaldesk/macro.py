"""宏观水位、流动性与「市场大势」严格因果引擎（P0 数据底座 + P1 六分项与四象限）。

定位为市场整体风险环境底色：
- 严格按真实发布时间（release_at <= now）对齐数据，禁止按观察日偷看未发布数据；
- 历史分位仅使用截至当日的滚动窗口（禁止全样本分位），缺失值不前向填充；
- 不输出 0–100 黑箱大势总分，不做择时信号或点位预测，第一阶段只展示、不干预个股评级。
"""

from __future__ import annotations

import asyncio
import math
from bisect import bisect_right
from datetime import date, datetime, time, timedelta
from typing import Any

import httpx
import numpy as np
import pandas as pd

from .calendar import NY
from .factors import compute_yang_zhang_hv
from .forecast import _contiguous_regular_tail
from .indicators import finite
from .research import nyfed_recession_prob_pct

MACRO_RULE_VERSION = "macro-1.2.0"
MACRO_DISCLAIMER = (
    "宏观水位、板块轮动与跨资产冲击诊断仅刻画市场整体风险环境底色，不预测指数涨跌点位，不构成择时或投资建议。"
)

FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"

# 经实测验证免 Key 可用的 FRED 公开序列清单
FRED_SERIES_IDS: tuple[str, ...] = (
    "WALCL",         # 联储总资产（百万美元，H.4.1 周三观测 / 周四 16:30 ET 发布）
    "WTREGEN",       # 财政部 TGA 一般账户（百万美元，H.4.1 周三观测 / 周四 16:30 ET 发布）
    "RRPONTSYD",     # 隔夜逆回购 ON RRP（十亿美元，日频）
    "WRESBAL",       # 银行准备金余额（百万美元，H.4.1 周三观测 / 周四 16:30 ET 发布）
    "SOFR",          # 担保隔夜融资利率（%，日频，滞后1工作日）
    "IORB",          # 准备金余额利率（%，日频）
    "NFCI",          # 芝加哥联储全国金融条件指数（周频，周五观测 / 次周周三发布）
    "ANFCI",         # 调整后金融条件指数（周频，周五观测 / 次周周三发布）
    "BAMLH0A0HYM2",  # ICE BofA 美国高收益债 OAS（%，FRED 授权约近3年）
    "BAA10Y",        # Moody's Baa 企债 − 10Y 美债利差（%，40年完整历史）
    "VIXCLS",        # CBOE 波动率指数 VIX（日频，滞后1日）
    "VXVCLS",        # CBOE 3 个月波动率指数 VIX3M（日频，与 VIX 构成波动率期限结构）
    "DTWEXBGS",      # 广义贸易加权美元指数（日频）
    "DFII10",        # 10 年期 TIPS 实际利率（%，日频）
    "T10Y3M",        # 10Y − 3M 美债利差（%，日频，用于核对近6个月倒挂解除状态）
    "DTB3",          # 3 个月美国国库券二级市场利率（%，日频，用于回测真实无风险利率与现金计息）
)

# 全市场核心趋势与广度只读基准 ETF（独立缓存分区，不混入用户自选列表）
MACRO_CORE_BENCHMARK_SYMBOLS: tuple[str, ...] = (
    "SPY.US",
    "QQQ.US",
    "RSP.US",
    "IWM.US",
    "HYG.US",
    "IEF.US",
)

# 跨大类黑天鹅冲击诊断只读基准 ETF（严格独立于用户自选池）
MACRO_CROSS_ASSET_ETFS: tuple[dict[str, Any], ...] = (
    {"symbol": "SPY.US", "name": "美股大盘", "role": "equity", "role_label": "风险锚", "in_matrix": True},
    {"symbol": "SOXX.US", "name": "AI 算力链", "role": "ai", "role_label": "高久期成长", "in_matrix": True},
    {"symbol": "IBIT.US", "name": "比特币 ETF", "role": "btc", "role_label": "高Beta流动性", "in_matrix": True},
    {"symbol": "GLD.US", "name": "现货黄金", "role": "gold", "role_label": "避险/信用锚", "in_matrix": True},
    {"symbol": "TLT.US", "name": "20年+美债", "role": "bond", "role_label": "利率/避险锚", "in_matrix": True},
    {"symbol": "HYG.US", "name": "高收益信用", "role": "credit", "role_label": "信用风险锚", "in_matrix": True},
    {"symbol": "COPX.US", "name": "铜矿周期", "role": "copper", "role_label": "工业周期锚", "in_matrix": False},
)

# 美股 11 大 GICS 一级行业 ETF + 半导体景气前瞻（core=True 计入 11 板块上涨广度）
MACRO_SECTOR_ETFS: tuple[dict[str, Any], ...] = (
    {"symbol": "XLK.US", "name": "科技", "group": "offensive", "group_label": "进攻", "core": True},
    {"symbol": "XLY.US", "name": "可选消费", "group": "offensive", "group_label": "进攻", "core": True},
    {"symbol": "XLC.US", "name": "通信服务", "group": "offensive", "group_label": "进攻", "core": True},
    {"symbol": "XLF.US", "name": "金融", "group": "cyclical", "group_label": "周期", "core": True},
    {"symbol": "XLI.US", "name": "工业", "group": "cyclical", "group_label": "周期", "core": True},
    {"symbol": "XLE.US", "name": "能源", "group": "cyclical", "group_label": "周期", "core": True},
    {"symbol": "XLB.US", "name": "材料", "group": "cyclical", "group_label": "周期", "core": True},
    {"symbol": "XLRE.US", "name": "房地产", "group": "cyclical", "group_label": "周期", "core": True},
    {"symbol": "XLV.US", "name": "医疗保健", "group": "defensive", "group_label": "防御", "core": True},
    {"symbol": "XLP.US", "name": "必选消费", "group": "defensive", "group_label": "防御", "core": True},
    {"symbol": "XLU.US", "name": "公用事业", "group": "defensive", "group_label": "防御", "core": True},
    {"symbol": "SOXX.US", "name": "半导体", "group": "offensive", "group_label": "景气前瞻", "core": False},
)

# 预留港股/沪深行业代表 ETF 映射，供后续跨市场板块热力扩展
REGIONAL_SECTOR_BENCHMARKS: dict[str, tuple[dict[str, str], ...]] = {
    "HK": (
        {"symbol": "03033.HK", "name": "恒生科技"},
        {"symbol": "02800.HK", "name": "恒生指数"},
        {"symbol": "02828.HK", "name": "恒生国企"},
    ),
    "CN": (
        {"symbol": "510300.SH", "name": "沪深300"},
        {"symbol": "512480.SH", "name": "半导体"},
        {"symbol": "512010.SH", "name": "医药"},
        {"symbol": "512800.SH", "name": "银行"},
    ),
}

MACRO_BENCHMARK_SYMBOLS: tuple[str, ...] = tuple(
    dict.fromkeys(
        [
            *MACRO_CORE_BENCHMARK_SYMBOLS,
            *(item["symbol"] for item in MACRO_SECTOR_ETFS),
            *(item["symbol"] for item in MACRO_CROSS_ASSET_ETFS),
        ]
    )
)

# 仅保留近 11.5 年原始观测用于 10 年滚动分位与 13 周变化，控制 SQLite 缓存体积
_KEEP_YEARS = 11.5


def parse_fred_csv(text: str, min_date: date | None = None) -> list[list[Any]]:
    """解析 FRED fredgraph CSV，剔除 '.' 等缺失行，绝不前向填充。"""
    rows: dict[str, float] = {}
    lines = text.splitlines()
    for line in lines[1:]:
        parts = line.strip().split(",")
        if len(parts) < 2:
            continue
        day_str, raw_val = parts[0].strip(), parts[1].strip()
        if not day_str or not raw_val or raw_val == ".":
            continue
        val = finite(raw_val)
        if val is None:
            continue
        try:
            obs_day = date.fromisoformat(day_str)
        except ValueError:
            continue
        if min_date is not None and obs_day < min_date:
            continue
        rows[day_str] = val
    return [[d, rows[d]] for d in sorted(rows)]


def release_datetime(series_id: str, obs_day: date) -> datetime:
    """按各宏观序列真实官方发布时间返回带纽约时区的最早可用时刻。"""
    sid = series_id.upper()
    if sid in {"WALCL", "WTREGEN", "WRESBAL"}:
        # Fed H.4.1：每周四 16:30 ET 发布截至周三的数据
        days_to_thu = (3 - obs_day.weekday()) % 7
        if days_to_thu == 0:
            days_to_thu = 1
        rel_day = obs_day + timedelta(days=days_to_thu)
        return datetime.combine(rel_day, time(16, 30), tzinfo=NY)
    if sid in {"NFCI", "ANFCI"}:
        # Chicago Fed NFCI：每周三 08:30 CT (09:30 ET) 发布截至上周五的数据
        days_to_wed = (2 - obs_day.weekday()) % 7
        if days_to_wed == 0:
            days_to_wed = 5
        rel_day = obs_day + timedelta(days=days_to_wed)
        return datetime.combine(rel_day, time(9, 30), tzinfo=NY)
    if sid == "IORB":
        # 联储政策利率生效当日美东 09:00 可用
        return datetime.combine(obs_day, time(9, 0), tzinfo=NY)
    # 其余日频市场/信用/利差/逆回购序列：次日美东 09:00 后作为已发布观测
    return datetime.combine(obs_day + timedelta(days=1), time(9, 0), tzinfo=NY)


def published_series(
    series_id: str,
    raw_pairs: list[list[Any]] | list[tuple[str, float]] | None,
    now: datetime,
) -> list[tuple[str, float, datetime]]:
    """严格过滤出发布时刻 <= now 的已发布序列，消除未来数据泄露。"""
    if not raw_pairs:
        return []
    now_ny = now.astimezone(NY)
    result: list[tuple[str, float, datetime]] = []
    for item in raw_pairs:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        day_str, raw_val = item[0], item[1]
        val = finite(raw_val)
        if not isinstance(day_str, str) or val is None:
            continue
        try:
            obs_day = date.fromisoformat(day_str)
        except ValueError:
            continue
        rel = release_datetime(series_id, obs_day)
        if rel <= now_ny:
            result.append((day_str, val, rel))
    result.sort(key=lambda x: x[0])
    return result


def causal_percentile(values: list[float], lookback: int, min_samples: int) -> float | None:
    """严格因果滚动历史分位（0–100）：仅使用截至当前点的历史窗口，样本不足返回 None。"""
    clean = [v for v in values if v is not None and math.isfinite(v)]
    if len(clean) < min_samples:
        return None
    window = clean[-lookback:]
    current = window[-1]
    less = sum(1 for x in window if x < current)
    equal = sum(1 for x in window if x == current)
    rank = (less + 0.5 * equal) / len(window)
    return round(rank * 100.0, 1)


def _lookup_prior_by_days(
    series: list[tuple[str, float, datetime]],
    target_days: int,
    max_slack_days: int = 14,
) -> tuple[str, float] | None:
    """在已发布序列中查找目标日历天数之前的最近一条观测（不跨越过大缺口）。"""
    if len(series) < 2:
        return None
    latest_day = date.fromisoformat(series[-1][0])
    target_day = latest_day - timedelta(days=target_days)
    dates = [item[0] for item in series[:-1]]
    idx = bisect_right(dates, target_day.isoformat()) - 1
    if idx < 0:
        return None
    found_day = date.fromisoformat(series[idx][0])
    if (target_day - found_day).days > max_slack_days:
        return None
    return series[idx][0], series[idx][1]


def _fresh_within(obs_day_str: str | None, now: datetime, max_days: int) -> bool:
    if not obs_day_str:
        return False
    try:
        obs_day = date.fromisoformat(obs_day_str)
    except ValueError:
        return False
    delta = (now.astimezone(NY).date() - obs_day).days
    return 0 <= delta <= max_days


async def fetch_fred_bundle(now: datetime, existing: dict | None = None) -> dict:
    """并行抓取 FRED 公开 CSV 序列；单项失败时保留该序列已有缓存并记录失败状态。"""
    min_date = now.astimezone(NY).date() - timedelta(days=int(_KEEP_YEARS * 365.25))
    old_series = (existing or {}).get("series") or {}
    fetched_at = now.isoformat()

    async def fetch_one(client: httpx.AsyncClient, sid: str) -> tuple[str, list[list[Any]] | None, str | None]:
        try:
            resp = await client.get(FRED_CSV_URL, params={"id": sid})
            resp.raise_for_status()
            parsed = parse_fred_csv(resp.text, min_date=min_date)
            if not parsed:
                return sid, None, "空序列"
            return sid, parsed, None
        except Exception as exc:
            return sid, None, type(exc).__name__

    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as client:
        results = await asyncio.gather(*(fetch_one(client, sid) for sid in FRED_SERIES_IDS))

    series_out: dict[str, list[list[Any]]] = {}
    errors: dict[str, str] = {}
    ok_count = 0
    for sid, parsed, err in results:
        if parsed is not None:
            series_out[sid] = parsed
            ok_count += 1
        else:
            errors[sid] = err or "fetch_failed"
            if sid in old_series:
                series_out[sid] = old_series[sid]

    return {
        "source": "FRED",
        "fetched_at": fetched_at,
        "series": series_out,
        "errors": errors,
        "ok_count": ok_count,
        "total_count": len(FRED_SERIES_IDS),
        "refresh_failed": ok_count == 0,
    }


def _net_liquidity_series(
    walcl: list[tuple[str, float, datetime]],
    wtregen: list[tuple[str, float, datetime]],
    rrp: list[tuple[str, float, datetime]],
) -> list[tuple[str, float, datetime]]:
    """按周三 H.4.1 观测日合成美联储净流动性（十亿美元 Billions USD）。

    单位经实测验证：WALCL / WTREGEN 为百万美元（÷1000），RRPONTSYD 为十亿美元（×1）。
    仅当三项在对应周内均有有效观测时生成，绝不跨周前向填充。
    """
    if not walcl or not wtregen or not rrp:
        return []
    tga_map = {d: v for d, v, _ in wtregen}
    rrp_dates = [d for d, _, _ in rrp]
    rrp_vals = [v for _, v, _ in rrp]

    out: list[tuple[str, float, datetime]] = []
    for wed_str, walcl_m, rel in walcl:
        tga_m = tga_map.get(wed_str)
        if tga_m is None:
            continue
        pos = bisect_right(rrp_dates, wed_str) - 1
        if pos < 0:
            continue
        rrp_day = date.fromisoformat(rrp_dates[pos])
        wed_day = date.fromisoformat(wed_str)
        if (wed_day - rrp_day).days > 5:
            continue
        net_b = round(walcl_m / 1000.0 - tga_m / 1000.0 - rrp_vals[pos], 2)
        out.append((wed_str, net_b, rel))
    return out


def _light_label(light: str) -> str:
    return {
        "green": "宽松/健康",
        "yellow": "偏谨/分化",
        "red": "压力/警惕",
        "unavailable": "待补齐",
    }.get(light, "待补齐")


def _extract_etf_close_map(frame: pd.DataFrame | None) -> tuple[list[str], list[float]]:
    """提取已确认连续常规日线的 (纽约日期, 收盘价) 序列。"""
    tail = _contiguous_regular_tail(frame)
    if tail.empty:
        return [], []
    dates = [ts.to_pydatetime().astimezone(NY).date().isoformat() for ts in tail["timestamp"]]
    closes = [float(x) for x in tail["close"].to_numpy(dtype=float)]
    return dates, closes


def _compute_spy_hv20(closes: list[float]) -> float | None:
    if len(closes) < 21:
        return None
    arr = np.asarray(closes[-21:], dtype=float)
    if np.any(arr <= 0):
        return None
    log_ret = np.diff(np.log(arr))
    val = finite(float(np.std(log_ret, ddof=1) * math.sqrt(252.0) * 100.0))
    return round(val, 2) if val is not None else None


def _compute_ratio_change_nd(
    dates_a: list[str],
    closes_a: list[float],
    dates_b: list[str],
    closes_b: list[float],
    window: int,
) -> dict[str, Any]:
    """严格按两只 ETF 共同交易日交集计算比值及 N 日变化%，绝不前向填充。"""
    map_b = dict(zip(dates_b, closes_b))
    ratios: list[tuple[str, float]] = []
    for d, ca in zip(dates_a, closes_a):
        cb = map_b.get(d)
        if cb is not None and cb > 0 and ca > 0:
            ratios.append((d, ca / cb))
    if len(ratios) < window + 1:
        return {"available": False, "latest": None, "change_pct": None, "as_of": ratios[-1][0] if ratios else None}
    latest_d, latest_r = ratios[-1]
    prior_r = ratios[-(window + 1)][1]
    chg = round((latest_r / prior_r - 1.0) * 100.0, 2)
    return {"available": True, "latest": round(latest_r, 4), "change_pct": chg, "as_of": latest_d}


def _compute_ratio_change_63d(
    dates_a: list[str], closes_a: list[float], dates_b: list[str], closes_b: list[float]
) -> dict[str, Any]:
    """严格按两只 ETF 的共同交易日交集计算比值及 63 日（约 13 周）变化%，不前向填充。"""
    res = _compute_ratio_change_nd(dates_a, closes_a, dates_b, closes_b, 63)
    return {
        "available": res["available"],
        "latest": res["latest"],
        "change_63d_pct": res["change_pct"],
        "as_of": res["as_of"],
    }


def _pct_return(closes: list[float], lag: int) -> float | None:
    if len(closes) <= lag or closes[-(lag + 1)] <= 0:
        return None
    val = finite((closes[-1] / closes[-(lag + 1)] - 1.0) * 100.0)
    return round(val, 2) if val is not None else None


def compute_sector_rotation(
    benchmark_frames: dict[str, pd.DataFrame] | None,
    spy_dates: list[str],
    spy_closes: list[float],
    hyg_ief: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """基于美股 11 大 GICS 行业 ETF + 半导体前瞻计算严格因果板块热力与风格轮动。"""
    bm = benchmark_frames or {}
    items: list[dict[str, Any]] = []
    etf_series: dict[str, tuple[list[str], list[float]]] = {}

    for meta in MACRO_SECTOR_ETFS:
        sym = str(meta["symbol"])
        frame = bm.get(sym)
        dates, closes = _extract_etf_close_map(frame)
        etf_series[sym] = (dates, closes)
        available = len(closes) >= 2
        ret_1d = _pct_return(closes, 1) if available else None
        ret_5d = _pct_return(closes, 5) if available else None
        ret_20d = _pct_return(closes, 20) if available else None
        ret_60d = _pct_return(closes, 60) if available else None

        rs_20 = _compute_ratio_change_nd(dates, closes, spy_dates, spy_closes, 20) if (available and spy_closes) else {"available": False, "change_pct": None}
        rs_60 = _compute_ratio_change_nd(dates, closes, spy_dates, spy_closes, 60) if (available and spy_closes) else {"available": False, "change_pct": None}

        above_ma50: bool | None = None
        ma50_gap_pct: float | None = None
        if len(closes) >= 50:
            ma50 = float(np.mean(closes[-50:]))
            if ma50 > 0:
                above_ma50 = closes[-1] >= ma50
                ma50_gap_pct = round((closes[-1] / ma50 - 1.0) * 100.0, 2)

        above_ma200: bool | None = None
        if len(closes) >= 200:
            ma200 = float(np.mean(closes[-200:]))
            if ma200 > 0:
                above_ma200 = closes[-1] >= ma200

        rvol: float | None = None
        if frame is not None and not frame.empty and "rvol" in frame.columns:
            tail = _contiguous_regular_tail(frame)
            if not tail.empty:
                rv = finite(tail["rvol"].iloc[-1])
                rvol = round(rv, 2) if rv is not None else None

        rs_20d_pct = rs_20["change_pct"] if rs_20["available"] else None
        rs_60d_pct = rs_60["change_pct"] if rs_60["available"] else None

        if not available:
            trend_state, tone = "待补齐", "muted"
        elif above_ma50 is True and (rs_20d_pct is not None and rs_20d_pct >= 1.0):
            trend_state, tone = "强势领涨", "positive"
        elif above_ma50 is True and (ret_20d is None or ret_20d >= 0):
            trend_state, tone = "温和走强", "positive"
        elif above_ma50 is False and (rs_20d_pct is not None and rs_20d_pct <= -1.0):
            trend_state, tone = "偏弱落后", "danger"
        elif above_ma50 is False:
            trend_state, tone = "回调承压", "warning"
        else:
            trend_state, tone = "震荡整理", "neutral"

        items.append(
            {
                "symbol": sym,
                "ticker": sym.replace(".US", ""),
                "name": meta["name"],
                "group": meta["group"],
                "group_label": meta["group_label"],
                "core": bool(meta["core"]),
                "available": available,
                "as_of": dates[-1] if dates else None,
                "close": round(closes[-1], 2) if closes else None,
                "ret_1d_pct": ret_1d,
                "ret_5d_pct": ret_5d,
                "ret_20d_pct": ret_20d,
                "ret_60d_pct": ret_60d,
                "rs_20d_pct": rs_20d_pct,
                "rs_60d_pct": rs_60d_pct,
                "above_ma50": above_ma50,
                "above_ma200": above_ma200,
                "ma50_gap_pct": ma50_gap_pct,
                "rvol": rvol,
                "trend_state": trend_state,
                "tone": tone,
            }
        )

    core_items = [item for item in items if item["core"]]
    core_ready = [item for item in core_items if item["available"]]
    ma50_ready = [item for item in core_items if item["above_ma50"] is not None]
    ma200_ready = [item for item in core_items if item["above_ma200"] is not None]
    rs20_ready = [item for item in core_items if item["rs_20d_pct"] is not None]

    above_ma50_count = sum(1 for item in ma50_ready if item["above_ma50"])
    above_ma200_count = sum(1 for item in ma200_ready if item["above_ma200"])
    beat_spy_20d_count = sum(1 for item in rs20_ready if (item["rs_20d_pct"] or 0.0) > 0.0)
    above_ma50_pct = (
        round(above_ma50_count / len(ma50_ready) * 100.0, 1) if ma50_ready else None
    )
    narrow_leadership = bool(
        len(ma50_ready) >= 8 and (above_ma50_count / len(ma50_ready)) <= 0.40
    )

    # 进攻 vs 防御风格比值：XLY/XLP（可选 vs 必选消费）与 XLK/XLU（科技 vs 公用事业）
    xly_xlp_20 = _compute_ratio_change_nd(*etf_series["XLY.US"], *etf_series["XLP.US"], 20)
    xly_xlp_60 = _compute_ratio_change_nd(*etf_series["XLY.US"], *etf_series["XLP.US"], 60)
    xlk_xlu_20 = _compute_ratio_change_nd(*etf_series["XLK.US"], *etf_series["XLU.US"], 20)
    xlk_xlu_60 = _compute_ratio_change_nd(*etf_series["XLK.US"], *etf_series["XLU.US"], 60)

    style_votes = 0
    style_available = 0
    for sig in (xly_xlp_20, xlk_xlu_20):
        if sig["available"] and sig["change_pct"] is not None:
            style_available += 1
            if sig["change_pct"] >= 1.0:
                style_votes += 1
            elif sig["change_pct"] <= -1.0:
                style_votes -= 1
    if hyg_ief and hyg_ief.get("available") and hyg_ief.get("change_63d_pct") is not None:
        style_available += 1
        if hyg_ief["change_63d_pct"] >= 0.5:
            style_votes += 1
        elif hyg_ief["change_63d_pct"] <= -0.5:
            style_votes -= 1

    if style_available == 0:
        style_code, style_label, style_tone = "unavailable", "待补齐", "muted"
    elif style_votes >= 2:
        style_code, style_label, style_tone = "risk_on", "进攻扩散", "positive"
    elif style_votes <= -2:
        style_code, style_label, style_tone = "risk_off", "防御避险", "danger"
    else:
        style_code, style_label, style_tone = "mixed", "结构分化", "warning"

    ranked = sorted(
        [item for item in items if item["ret_20d_pct"] is not None],
        key=lambda item: float(item["ret_20d_pct"]),
        reverse=True,
    )
    leaders = ranked[:3]
    laggards = list(reversed(ranked[-3:])) if len(ranked) >= 3 else list(reversed(ranked))
    as_of_dates = [item["as_of"] for item in items if item.get("as_of")]
    as_of = max(as_of_dates) if as_of_dates else None

    if not core_ready:
        summary_text = "正在补齐美股 11 大 GICS 行业 ETF 日线，完成后自动呈现板块热力与进攻/防御风格轮动。"
    else:
        lead_names = "、".join(item["name"] for item in leaders[:2]) if leaders else "—"
        lag_names = "、".join(item["name"] for item in laggards[:2]) if laggards else "—"
        breadth_note = (
            f"11 大板块中 {above_ma50_count}/{len(ma50_ready)} 站上 MA50"
            if ma50_ready
            else f"已同步 {len(core_ready)}/11 个一级行业"
        )
        summary_text = (
            f"{breadth_note}，风格呈「{style_label}」；近 20 日领涨 {lead_names}，偏弱 {lag_names}。"
        )

    return {
        "available": len(core_ready) > 0,
        "as_of": as_of,
        "source": "全市场 11 大 GICS 行业 ETF（独立缓存，不混用自选池）",
        "summary": summary_text,
        "breadth": {
            "available_core_count": len(core_ready),
            "total_core_count": len(core_items),
            "ma50_ready_count": len(ma50_ready),
            "above_ma50_count": above_ma50_count,
            "above_ma50_pct": above_ma50_pct,
            "ma200_ready_count": len(ma200_ready),
            "above_ma200_count": above_ma200_count,
            "beat_spy_20d_count": beat_spy_20d_count,
            "narrow_leadership": narrow_leadership,
        },
        "style": {
            "code": style_code,
            "label": style_label,
            "tone": style_tone,
            "xly_xlp_20d_pct": xly_xlp_20["change_pct"] if xly_xlp_20["available"] else None,
            "xly_xlp_60d_pct": xly_xlp_60["change_pct"] if xly_xlp_60["available"] else None,
            "xlk_xlu_20d_pct": xlk_xlu_20["change_pct"] if xlk_xlu_20["available"] else None,
            "xlk_xlu_60d_pct": xlk_xlu_60["change_pct"] if xlk_xlu_60["available"] else None,
            "hyg_ief_63d_pct": hyg_ief.get("change_63d_pct") if (hyg_ief and hyg_ief.get("available")) else None,
        },
        "leaders": leaders,
        "laggards": laggards,
        "items": items,
    }


def _frame_vol_accel(frame: pd.DataFrame | None) -> tuple[float | None, float | None, float | None]:
    """基于 Yang-Zhang 波动率计算单只基准 ETF 的 (HV10, HV60, HV10/HV60) 严格因果加速比。"""
    tail = _contiguous_regular_tail(frame)
    if len(tail) < 12 or "open" not in tail.columns:
        return None, None, None
    opens = tail["open"].to_numpy(dtype=float)
    highs = tail["high"].to_numpy(dtype=float)
    lows = tail["low"].to_numpy(dtype=float)
    closes = tail["close"].to_numpy(dtype=float)
    hv10 = compute_yang_zhang_hv(opens, highs, lows, closes, 10)
    hv60 = compute_yang_zhang_hv(opens, highs, lows, closes, 60)
    ratio = round(hv10 / hv60, 2) if (hv10 is not None and hv60 is not None and hv60 > 0.5) else None
    return hv10, hv60, ratio


def _aligned_returns_matrix(
    series_map: dict[str, tuple[list[str], list[float]]],
    symbols: list[str],
    window: int,
) -> tuple[list[str], np.ndarray] | None:
    """按共同交易日交集构造严格对齐的简单收益率矩阵（行=交易日，列=资产），绝不前向填充。"""
    valid_syms = [s for s in symbols if s in series_map and len(series_map[s][1]) >= window + 1]
    if len(valid_syms) < 2:
        return None
    common_dates: set[str] | None = None
    maps: dict[str, dict[str, float]] = {}
    for sym in valid_syms:
        dates, closes = series_map[sym]
        m = {d: c for d, c in zip(dates, closes) if c > 0 and math.isfinite(c)}
        maps[sym] = m
        common_dates = set(m.keys()) if common_dates is None else (common_dates & set(m.keys()))
    if not common_dates or len(common_dates) < window + 1:
        return None
    ordered = sorted(common_dates)[-(window + 1) :]
    mat = np.zeros((window, len(valid_syms)), dtype=float)
    for col, sym in enumerate(valid_syms):
        prices = np.array([maps[sym][d] for d in ordered], dtype=float)
        rets = np.diff(prices) / prices[:-1]
        if not np.isfinite(rets).all():
            return None
        mat[:, col] = rets
    return valid_syms, mat


def _pairwise_corr(
    series_map: dict[str, tuple[list[str], list[float]]],
    sym_a: str,
    sym_b: str,
    window: int,
) -> float | None:
    """计算两只跨资产基准在最近 window 个共同交易日内的皮尔逊相关系数。"""
    aligned = _aligned_returns_matrix(series_map, [sym_a, sym_b], window)
    if aligned is None:
        return None
    _, mat = aligned
    if float(np.std(mat[:, 0])) <= 1e-12 or float(np.std(mat[:, 1])) <= 1e-12:
        return None
    corr = finite(float(np.corrcoef(mat[:, 0], mat[:, 1])[0, 1]))
    return round(corr, 2) if corr is not None else None


def _absorption_ratio(mat: np.ndarray, n_components: int = 2) -> float | None:
    """计算 Kritzman et al. (2011) 主成分吸收率（标准化相关矩阵前 k 特征值占比）。"""
    if mat.ndim != 2 or mat.shape[1] < 3 or mat.shape[0] < 10:
        return None
    stds = np.std(mat, axis=0, ddof=1)
    if not np.all(stds > 1e-12):
        return None
    z = (mat - np.mean(mat, axis=0)) / stds
    corr = np.corrcoef(z, rowvar=False)
    if not np.isfinite(corr).all():
        return None
    eigvals = np.linalg.eigvalsh(corr)
    eigvals = np.clip(eigvals, 0.0, None)
    total = float(np.sum(eigvals))
    if total <= 1e-12:
        return None
    k = min(n_components, len(eigvals))
    ratio = float(np.sum(eigvals[-k:]) / total)
    val = finite(ratio)
    return round(val, 3) if val is not None else None


def compute_cross_asset_shock(
    benchmark_frames: dict[str, pd.DataFrame] | None,
    *,
    dxy: list[tuple[str, float, datetime]] | None = None,
    vix_now: float | None = None,
    vix_term_ratio: float | None = None,
    real_21d_bp: float | None = None,
    real_10y: float | None = None,
    net_liq_dir: str | None = None,
    credit_light: str = "unavailable",
    rsp_spy_63d: float | None = None,
) -> dict[str, Any]:
    """基于跨大类资产（SPY/SOXX/IBIT/GLD/TLT/HYG/DXY）执行严格因果黑天鹅冲击诊断与相关性脆弱度监测。"""
    bm = benchmark_frames or {}
    series_map: dict[str, tuple[list[str], list[float]]] = {}
    items: list[dict[str, Any]] = []
    by_sym: dict[str, dict[str, Any]] = {}

    for meta in MACRO_CROSS_ASSET_ETFS:
        sym = str(meta["symbol"])
        frame = bm.get(sym)
        dates, closes = _extract_etf_close_map(frame)
        series_map[sym] = (dates, closes)
        available = len(closes) >= 2
        ret_1d = _pct_return(closes, 1) if available else None
        ret_5d = _pct_return(closes, 5) if available else None
        ret_20d = _pct_return(closes, 20) if available else None
        ret_60d = _pct_return(closes, 60) if available else None
        hv10, hv60, vol_accel = _frame_vol_accel(frame)
        regime_shift = bool(vol_accel is not None and vol_accel >= 1.6)
        entry = {
            "symbol": sym,
            "ticker": sym.replace(".US", ""),
            "name": str(meta["name"]),
            "role": str(meta["role"]),
            "role_label": str(meta["role_label"]),
            "available": available,
            "as_of": dates[-1] if dates else None,
            "close": round(closes[-1], 2) if closes else None,
            "ret_1d_pct": ret_1d,
            "ret_5d_pct": ret_5d,
            "ret_20d_pct": ret_20d,
            "ret_60d_pct": ret_60d,
            "hv10_pct": hv10,
            "hv60_pct": hv60,
            "vol_accel_ratio": vol_accel,
            "vol_regime_shift": regime_shift,
        }
        by_sym[sym] = entry
        if meta.get("in_matrix", True):
            items.append(entry)

    # 补充广义美元 DTWEXBGS 作为外汇流动性参照行
    dxy_vals = [v for _, v, _ in (dxy or [])]
    dxy_dates = [d for d, _, _ in (dxy or [])]
    dxy_ret_5d = _pct_return(dxy_vals, 5) if len(dxy_vals) >= 6 else None
    dxy_ret_20d = _pct_return(dxy_vals, 20) if len(dxy_vals) >= 21 else None
    dxy_ret_60d = _pct_return(dxy_vals, 60) if len(dxy_vals) >= 61 else None
    dxy_ret_1d = _pct_return(dxy_vals, 1) if len(dxy_vals) >= 2 else None
    if dxy_vals:
        items.append(
            {
                "symbol": "DTWEXBGS",
                "ticker": "DXY*",
                "name": "广义美元",
                "role": "fx",
                "role_label": "美元流动性锚",
                "available": True,
                "as_of": dxy_dates[-1],
                "close": round(dxy_vals[-1], 2),
                "ret_1d_pct": dxy_ret_1d,
                "ret_5d_pct": dxy_ret_5d,
                "ret_20d_pct": dxy_ret_20d,
                "ret_60d_pct": dxy_ret_60d,
                "hv10_pct": None,
                "hv60_pct": None,
                "vol_accel_ratio": None,
                "vol_regime_shift": False,
            }
        )

    # 1. 吸收率（Absorption Ratio，20日 vs 60日）评估跨资产是否坍缩为同涨同跌脆弱态
    matrix_syms = ["SPY.US", "SOXX.US", "IBIT.US", "GLD.US", "TLT.US", "HYG.US"]
    aligned_20 = _aligned_returns_matrix(series_map, matrix_syms, 20)
    aligned_60 = _aligned_returns_matrix(series_map, matrix_syms, 60)
    ar_20 = _absorption_ratio(aligned_20[1], n_components=2) if (aligned_20 and len(aligned_20[0]) >= 4) else None
    ar_60 = _absorption_ratio(aligned_60[1], n_components=2) if (aligned_60 and len(aligned_60[0]) >= 4) else None
    ar_delta = round(ar_20 - ar_60, 3) if (ar_20 is not None and ar_60 is not None) else None
    fragile = bool(
        (ar_20 is not None and ar_20 >= 0.80)
        or (ar_delta is not None and ar_delta >= 0.12 and (ar_20 or 0.0) >= 0.72)
    )

    # 2. 四组关键跨资产 20日 vs 60日滚动相关性
    pair_specs = (
        ("SPY.US", "GLD.US", "美股 ↔ 黄金", "常态低相关；急升至高位常对应流动性同抛"),
        ("SPY.US", "IBIT.US", "美股 ↔ 比特币", "衡量加密与美股风险偏好的共振紧密度"),
        ("SPY.US", "TLT.US", "美股 ↔ 长债", "转正时意味着股债双杀（通胀/利率主导）"),
        ("SOXX.US", "IBIT.US", "AI算力 ↔ 比特币", "高 Beta 流动性资产同源拥挤度"),
    )
    corr_pairs: list[dict[str, Any]] = []
    for sa, sb, label, hint in pair_specs:
        c20 = _pairwise_corr(series_map, sa, sb, 20)
        c60 = _pairwise_corr(series_map, sa, sb, 60)
        delta = round(c20 - c60, 2) if (c20 is not None and c60 is not None) else None
        spike = bool(delta is not None and delta >= 0.25 and (c20 or 0.0) >= 0.55)
        corr_pairs.append(
            {
                "key": f"{sa.replace('.US', '')}_{sb.replace('.US', '')}",
                "label": label,
                "corr_20d": c20,
                "corr_60d": c60,
                "delta": delta,
                "spike": spike,
                "hint": hint,
            }
        )

    # 3. 三类高波动大类资产专属“叙事锚”
    spy_item = by_sym["SPY.US"]
    soxx_item = by_sym["SOXX.US"]
    ibit_item = by_sym["IBIT.US"]
    gld_item = by_sym["GLD.US"]
    tlt_item = by_sym["TLT.US"]

    soxx_spy_20 = _compute_ratio_change_nd(*series_map["SOXX.US"], *series_map["SPY.US"], 20)
    gld_spy_20 = _compute_ratio_change_nd(*series_map["GLD.US"], *series_map["SPY.US"], 20)
    gld_copx_20 = _compute_ratio_change_nd(*series_map["GLD.US"], *series_map["COPX.US"], 20)
    spy_ibit_60 = next((p["corr_60d"] for p in corr_pairs if p["key"] == "SPY_IBIT"), None)

    gold_20 = gld_item["ret_20d_pct"]
    if gold_20 is not None and real_21d_bp is not None:
        if real_21d_bp >= 15.0 and gold_20 >= 2.0:
            gold_real_state = "央行/地缘溢价主导（逆实际利率走强，谨防高振幅回撤）"
        elif real_21d_bp <= -15.0 and gold_20 >= 1.5:
            gold_real_state = "实际利率下行共振利好黄金"
        elif real_21d_bp >= 15.0 and gold_20 <= -1.5:
            gold_real_state = "实际利率上行压制金价"
        else:
            gold_real_state = "与实际利率节奏温和匹配"
    else:
        gold_real_state = "等待黄金与 10Y TIPS 同步补齐"

    anchors = {
        "btc": {
            "label": "比特币（IBIT）流动性晴雨表",
            "ret_5d_pct": ibit_item["ret_5d_pct"],
            "ret_20d_pct": ibit_item["ret_20d_pct"],
            "vol_accel_ratio": ibit_item["vol_accel_ratio"],
            "corr_spy_60d": spy_ibit_60,
            "net_liquidity_dir": net_liq_dir or "待确认",
            "note": (
                "7×24 加密市场常领先美股高 Beta 风险偏好 1–3 日；周末大幅异动可作周一美股盘前温度计，绝不混入正式日线评分。"
            ),
        },
        "ai": {
            "label": "AI 算力链（SOXX）久期与景气锚",
            "ret_5d_pct": soxx_item["ret_5d_pct"],
            "ret_20d_pct": soxx_item["ret_20d_pct"],
            "rs_vs_spy_20d_pct": soxx_spy_20["change_pct"] if soxx_spy_20["available"] else None,
            "vol_accel_ratio": soxx_item["vol_accel_ratio"],
            "real_rate_21d_bp": real_21d_bp,
            "note": "长久期成长资产对 10Y TIPS 实际利率与大厂 CapEx 预期高度敏感，需叠加日夜拉锯与板块广度防拥挤踩踏。",
        },
        "gold": {
            "label": "黄金（GLD）避险与信用锚",
            "ret_5d_pct": gld_item["ret_5d_pct"],
            "ret_20d_pct": gld_item["ret_20d_pct"],
            "gld_spy_20d_pct": gld_spy_20["change_pct"] if gld_spy_20["available"] else None,
            "gld_copx_20d_pct": gld_copx_20["change_pct"] if gld_copx_20["available"] else None,
            "real_ten_year": real_10y,
            "real_rate_linkage": gold_real_state,
            "note": "结合金股比（GLD/SPY）看资金避险撤离，结合金铜比（GLD/COPX）区分衰退避险与再通胀滞胀。",
        },
    }

    # 4. 跨资产黑天鹅冲击类型严格因果定性
    spy_5, soxx_5, ibit_5, gld_5, tlt_5 = (
        spy_item["ret_5d_pct"],
        soxx_item["ret_5d_pct"],
        ibit_item["ret_5d_pct"],
        gld_item["ret_5d_pct"],
        tlt_item["ret_5d_pct"],
    )
    spy_20, soxx_20, ibit_20, gld_20, tlt_20 = (
        spy_item["ret_20d_pct"],
        soxx_item["ret_20d_pct"],
        ibit_item["ret_20d_pct"],
        gld_item["ret_20d_pct"],
        tlt_item["ret_20d_pct"],
    )
    stress_vol = bool(
        (vix_now is not None and vix_now >= 22.0)
        or (vix_term_ratio is not None and vix_term_ratio > 1.0)
        or fragile
    )
    triggers: list[str] = []

    available_core = sum(1 for s in ("SPY.US", "SOXX.US", "IBIT.US", "GLD.US", "TLT.US") if by_sym[s]["available"])

    all_three_down_5d = (
        spy_5 is not None and gld_5 is not None and ibit_5 is not None
        and spy_5 <= -2.0 and gld_5 <= -1.5 and ibit_5 <= -3.0
    )
    all_three_down_20d = (
        spy_20 is not None and gld_20 is not None and ibit_20 is not None
        and spy_20 <= -4.0 and gld_20 <= -2.5 and ibit_20 <= -6.0 and stress_vol
    )
    flight_to_safety = (
        gld_5 is not None and tlt_5 is not None
        and ((gld_5 >= 1.5 and tlt_5 >= 1.0) or ((gld_20 or 0.0) >= 3.0 and (tlt_20 or 0.0) >= 2.0))
        and (
            (spy_5 is not None and spy_5 <= -1.5)
            or (soxx_5 is not None and soxx_5 <= -3.0)
            or (ibit_5 is not None and ibit_5 <= -4.0)
        )
    )
    rate_shock = (
        ((real_21d_bp is not None and real_21d_bp >= 20.0) or (tlt_5 is not None and tlt_5 <= -2.5) or (tlt_20 is not None and tlt_20 <= -4.5))
        and (
            (soxx_5 is not None and soxx_5 <= -3.0)
            or (soxx_20 is not None and soxx_20 <= -5.0)
            or (spy_5 is not None and spy_5 <= -2.0)
        )
        and (gld_5 is None or gld_5 <= 0.5)
    )
    crowded_unwind = (
        (
            (soxx_5 is not None and soxx_5 <= -5.0)
            or (ibit_5 is not None and ibit_5 <= -7.0)
            or (soxx_item["vol_regime_shift"] and (soxx_5 or 0.0) < -1.5)
            or (ibit_item["vol_regime_shift"] and (ibit_5 or 0.0) < -2.0)
        )
        and credit_light != "red"
        and (rsp_spy_63d is None or rsp_spy_63d > -2.5)
    )

    if available_core < 3:
        shock_code, shock_label, shock_tone = "unavailable", "基准待补齐", "muted"
        shock_summary = "正在补齐 SPY / SOXX / IBIT / GLD / TLT 跨资产基准日线，完成后自动诊断黑天鹅冲击类型。"
        action_hint = "等待跨资产独立基准缓存补齐。"
    elif all_three_down_5d or all_three_down_20d:
        shock_code, shock_label, shock_tone = "liquidity_crunch", "全面流动性挤兑", "danger"
        triggers.append(
            f"股/币/金同步下挫（5日 SPY {spy_5:+.1f}% · IBIT {ibit_5:+.1f}% · GLD {gld_5:+.1f}%）"
            if spy_5 is not None and ibit_5 is not None and gld_5 is not None
            else "跨资产出现无差别同步抛售"
        )
        if vix_term_ratio is not None and vix_term_ratio > 1.0:
            triggers.append(f"期权波动率期限倒挂（VIX/VIX3M {vix_term_ratio:.2f}）")
        if fragile and ar_20 is not None:
            triggers.append(f"跨资产吸收率升至 {ar_20 * 100:.0f}%（同涨同跌高脆弱态）")
        shock_summary = "美股、比特币与黄金同步承压，典型指向机构被动去杠杆或保证金挤兑（连避险黄金亦遭抛售变现）。"
        action_hint = "最高级别防守：暂停机械抄底与激进加仓，待 VIX 期限倒挂修复与黄金/美债企稳后再行复核。"
    elif flight_to_safety:
        shock_code, shock_label, shock_tone = "risk_off_flight", "避险 / 地缘或衰退冲击", "warning"
        triggers.append(
            f"黄金与长债同步走强（5日 GLD {gld_5:+.1f}% · TLT {tlt_5:+.1f}%），资金撤离高 Beta 风险资产"
        )
        shock_summary = "避险资产（黄金 + 长期美债）与高 Beta 风险资产明显背离，市场正在定价地缘冲突或增长放缓风险。"
        action_hint = "紧盯 HYG/IEF 信用利差是否同步恶化；若未演变成长周期信用危机，优质标的待波动收窄再分批观察。"
    elif rate_shock:
        shock_code, shock_label, shock_tone = "reflation_rate_shock", "再通胀 / 利率杀估值", "warning"
        if real_21d_bp is not None and real_21d_bp >= 20.0:
            triggers.append(f"10Y TIPS 实际利率 21 日急升 {real_21d_bp:+.0f}bp")
        if tlt_5 is not None and tlt_5 <= -2.5:
            triggers.append(f"长债 TLT 5日跌 {tlt_5:+.1f}% 压制长久期资产估值")
        shock_summary = "实际利率上行与美债抛售同步压制高久期 AI 科技与无息资产，核心矛盾在折现率抬升而非衰退。"
        action_hint = "警惕高估值拥挤成长股杀估值风险，核对个股实际股债利差与自由现金流安全边际。"
    elif crowded_unwind:
        shock_code, shock_label, shock_tone = "crowded_unwind", "局部拥挤度踩踏 / 风格切换", "warning"
        if soxx_5 is not None and soxx_5 <= -5.0:
            triggers.append(f"AI 算力链 SOXX 5日急跌 {soxx_5:+.1f}%")
        if ibit_5 is not None and ibit_5 <= -7.0:
            triggers.append(f"比特币 ETF IBIT 5日急跌 {ibit_5:+.1f}%（关注是否向科技股外溢）")
        if soxx_item["vol_regime_shift"]:
            triggers.append(f"SOXX 短长波动率跃升（HV10/HV60 {soxx_item['vol_accel_ratio']:.2f}x）")
        if ibit_item["vol_regime_shift"]:
            triggers.append(f"IBIT 短长波动率跃升（HV10/HV60 {ibit_item['vol_accel_ratio']:.2f}x）")
        shock_summary = "单一高 Beta 主线（AI 算力或加密资产）出现剧烈波动或去拥挤，但信用面与市场广度尚未失控。"
        action_hint = "切勿与系统性崩盘混为一谈，但也应避开单日巨震接飞刀，优先用官方 Agent 核对基本面/CapEx 逻辑是否证伪。"
    else:
        shock_code, shock_label, shock_tone = "calm", "跨资产运行平稳", "positive"
        if fragile and ar_20 is not None:
            shock_tone = "warning"
            triggers.append(f"跨资产 20 日吸收率偏高（{ar_20 * 100:.0f}%），市场脆弱度有所抬升")
            shock_summary = "大类资产尚未触发明显黑天鹅踩踏，但跨资产相关性处于偏高区间，需防范突发消息引发共振。"
            action_hint = "维持常规纪律，同时留意持仓是否过度集中在同一高 Beta 因子。"
        else:
            shock_summary = "美股、AI 算力链、比特币、黄金与美债各按自身基本面运行，未出现跨资产无差别挤兑信号。"
            action_hint = "按个股趋势结构、点位赔率与个人计划纪律正常复核即可。"

    as_of_list = [item["as_of"] for item in items if item.get("as_of")]
    return {
        "available": available_core >= 3,
        "as_of": max(as_of_list) if as_of_list else None,
        "source": "独立跨资产基准 ETF（SPY/SOXX/IBIT/GLD/TLT/HYG/COPX）+ FRED（绝不混入自选池）",
        "shock": {
            "code": shock_code,
            "label": shock_label,
            "tone": shock_tone,
            "summary": shock_summary,
            "action_hint": action_hint,
            "triggers": triggers,
        },
        "absorption": {
            "ratio_20d": ar_20,
            "ratio_60d": ar_60,
            "delta": ar_delta,
            "fragile": fragile,
            "label": "高脆弱共振" if fragile else ("常规分散" if ar_20 is not None else "待补齐"),
        },
        "correlations": corr_pairs,
        "anchors": anchors,
        "items": items,
    }


def compute_macro_regime(
    fred_bundle: dict | None,
    curve: dict | None,
    benchmark_frames: dict[str, pd.DataFrame] | None,
    now: datetime,
    demo: bool = False,
) -> dict:
    """严格因果合成六分项指示灯、四象限大势环境与红灯下行风险水位。"""
    series_raw = (fred_bundle or {}).get("series") or {}
    errors = (fred_bundle or {}).get("errors") or {}
    source_label = "合成宏观数据" if demo else "东方财富/腾讯 + FRED"

    def get_pub(sid: str) -> list[tuple[str, float, datetime]]:
        return published_series(sid, series_raw.get(sid), now)

    walcl = get_pub("WALCL")
    wtregen = get_pub("WTREGEN")
    rrp = get_pub("RRPONTSYD")
    wresbal = get_pub("WRESBAL")
    sofr = get_pub("SOFR")
    iorb = get_pub("IORB")
    nfci = get_pub("NFCI")
    anfci = get_pub("ANFCI")
    hy_oas = get_pub("BAMLH0A0HYM2")
    baa10y = get_pub("BAA10Y")
    vix = get_pub("VIXCLS")
    vxv = get_pub("VXVCLS")
    dxy = get_pub("DTWEXBGS")
    dfii10 = get_pub("DFII10")
    t10y3m = get_pub("T10Y3M")

    # ================= ① 央行与财政水位 =================
    net_liq = _net_liquidity_series(walcl, wtregen, rrp)
    sofr_iorb_bp: float | None = None
    sofr_as_of: str | None = None
    if sofr and iorb:
        iorb_map = {d: v for d, v, _ in iorb}
        for d, sv, _ in reversed(sofr):
            iv = iorb_map.get(d)
            if iv is not None:
                sofr_iorb_bp = round((sv - iv) * 100.0, 1)
                sofr_as_of = d
                break

    if net_liq:
        nl_date, nl_now, nl_rel = net_liq[-1]
        nl_fresh = _fresh_within(nl_date, now, 14)
        nl_pct = causal_percentile([v for _, v, _ in net_liq], lookback=520, min_samples=104)
        nl_chg_13w = round(nl_now - net_liq[-14][1], 1) if len(net_liq) >= 14 else None
        # 严格因果：基于过去最多 10 年（520 周）的 13 周滚动变化计算标准差 σ
        nl_diffs = [net_liq[i][1] - net_liq[i - 13][1] for i in range(13, len(net_liq))]
        nl_sigma = (
            float(np.std(nl_diffs[-520:], ddof=0))
            if len(nl_diffs) >= 52
            else None
        )
        res_now_b = round(wresbal[-1][1] / 1000.0, 1) if wresbal else None
        res_chg_13w = round((wresbal[-1][1] - wresbal[-14][1]) / 1000.0, 1) if len(wresbal) >= 14 else None
        pipe_stress = sofr_iorb_bp is not None and sofr_iorb_bp > 0.0

        if pipe_stress or (nl_chg_13w is not None and nl_sigma is not None and nl_chg_13w < -nl_sigma):
            liq_light = "red"
            liq_reason = (
                f"资金管道出现紧绷（SOFR−IORB {sofr_iorb_bp:+.1f}bp > 0）"
                if pipe_stress
                else f"净流动性 13 周收缩 {nl_chg_13w:+.0f}B（超 −1σ={-nl_sigma:.0f}B 警戒）"
            )
        elif nl_chg_13w is not None and nl_chg_13w > 0:
            liq_light = "green"
            liq_reason = f"净流动性 13 周回升 {nl_chg_13w:+.0f}B，隔夜资金管道平稳"
        else:
            liq_light = "yellow"
            liq_reason = (
                f"净流动性 13 周小幅回落 {nl_chg_13w:+.0f}B，未触发 −1σ 警报"
                if nl_chg_13w is not None
                else "净流动性周度样本尚在积累"
            )
        dir_13w = "上行" if (nl_chg_13w or 0) > 10 else ("下行" if (nl_chg_13w or 0) < -10 else "平稳")
        p1 = {
            "key": "liquidity",
            "index": 1,
            "label": "央行与财政水位",
            "light": liq_light,
            "light_label": _light_label(liq_light),
            "primary_metric": f"净流动性 ${nl_now:,.0f}B",
            "percentile_10y": nl_pct,
            "direction_13w": dir_13w,
            "change_13w_text": f"13周 {nl_chg_13w:+.0f}B" if nl_chg_13w is not None else "13周待补",
            "as_of": nl_date,
            "released_at": nl_rel.isoformat(),
            "source": "合成数据" if demo else "FRED H.4.1",
            "fresh": nl_fresh,
            "caveat": "净流动性（WALCL−TGA−RRP）属从业者经验口径，按周四 16:30 ET 发布对齐，不单独驱动结论。",
            "summary": liq_reason,
            "details": [
                {"label": "联储总资产 WALCL", "value": f"${walcl[-1][1] / 1000.0:,.1f}B"},
                {"label": "财政部账户 TGA", "value": f"${wtregen[-1][1] / 1000.0:,.1f}B"},
                {"label": "隔夜逆回购 ON RRP", "value": f"${rrp[-1][1]:,.1f}B"},
                {
                    "label": "银行准备金 WRESBAL",
                    "value": (
                        f"${res_now_b:,.1f}B（13周 {res_chg_13w:+.0f}B）"
                        if res_now_b is not None and res_chg_13w is not None
                        else (f"${res_now_b:,.1f}B" if res_now_b is not None else "—")
                    ),
                },
                {
                    "label": "管道利差 SOFR−IORB",
                    "value": f"{sofr_iorb_bp:+.1f}bp（{sofr_as_of}）" if sofr_iorb_bp is not None else "—",
                },
            ],
        }
    else:
        p1 = {
            "key": "liquidity",
            "index": 1,
            "label": "央行与财政水位",
            "light": "unavailable",
            "light_label": "待补齐",
            "primary_metric": "等待 H.4.1 数据",
            "percentile_10y": None,
            "direction_13w": None,
            "change_13w_text": "等待同步",
            "as_of": None,
            "released_at": None,
            "source": "FRED H.4.1",
            "fresh": False,
            "caveat": "净流动性属从业者经验口径。",
            "summary": "尚未获取到已发布的联储 H.4.1 资产负债表数据。",
            "details": [],
        }

    # ================= ② 金融条件 =================
    if nfci:
        nf_date, nf_now, nf_rel = nfci[-1]
        nf_fresh = _fresh_within(nf_date, now, 16)
        nf_pct = causal_percentile([v for _, v, _ in nfci], lookback=520, min_samples=104)
        nf_chg_13w = round(nf_now - nfci[-14][1], 3) if len(nfci) >= 14 else None
        anf_now = anfci[-1][1] if anfci else None
        fast_tighten = nf_chg_13w is not None and nf_chg_13w >= 0.15
        if nf_now > 0 and fast_tighten:
            fc_light = "red"
            fc_summary = f"NFCI 为 {nf_now:+.2f}（高于0轴偏紧）且 13 周快速上行 {nf_chg_13w:+.2f}，左尾下行风险显著升高。"
        elif nf_now > 0 or fast_tighten:
            fc_light = "yellow"
            fc_summary = (
                f"NFCI 为 {nf_now:+.2f}（处于偏紧区间），金融条件承压。"
                if nf_now > 0
                else f"NFCI 虽在 0 轴下方（{nf_now:+.2f}），但 13 周快速收紧 {nf_chg_13w:+.2f}，须留意转紧迹象。"
            )
        elif nf_chg_13w is not None and nf_chg_13w <= 0.02:
            fc_light = "green"
            fc_summary = f"NFCI 为 {nf_now:+.2f}（宽松区间）且近 13 周平稳/转松（{nf_chg_13w:+.2f}），系统性压力低。"
        else:
            fc_light = "yellow"
            fc_summary = f"NFCI 位于宽松区（{nf_now:+.2f}），但近 13 周温和回升 {nf_chg_13w:+.2f}。"
        fc_dir = "收紧" if (nf_chg_13w or 0) > 0.03 else ("转松" if (nf_chg_13w or 0) < -0.03 else "平稳")
        p2 = {
            "key": "financial_conditions",
            "index": 2,
            "label": "金融条件（NFCI）",
            "light": fc_light,
            "light_label": _light_label(fc_light),
            "primary_metric": f"NFCI {nf_now:+.2f}",
            "percentile_10y": nf_pct,
            "direction_13w": fc_dir,
            "change_13w_text": f"13周 {nf_chg_13w:+.2f}" if nf_chg_13w is not None else "13周待补",
            "as_of": nf_date,
            "released_at": nf_rel.isoformat(),
            "source": "合成数据" if demo else "Chicago Fed / FRED",
            "fresh": nf_fresh,
            "caveat": "周三发布截至上周五数据（后续可能小幅修订）；数值 < 0 代表较历史均值宽松，> 0 代表收紧。",
            "summary": fc_summary,
            "details": [
                {"label": "NFCI 全国金融条件", "value": f"{nf_now:+.3f}"},
                {"label": "ANFCI 周期调整口径", "value": f"{anf_now:+.3f}" if anf_now is not None else "—"},
                {"label": "13 周变动（正=收紧）", "value": f"{nf_chg_13w:+.3f}" if nf_chg_13w is not None else "—"},
            ],
        }
    else:
        p2 = {
            "key": "financial_conditions",
            "index": 2,
            "label": "金融条件（NFCI）",
            "light": "unavailable",
            "light_label": "待补齐",
            "primary_metric": "等待 NFCI 数据",
            "percentile_10y": None,
            "direction_13w": None,
            "change_13w_text": "等待同步",
            "as_of": None,
            "released_at": None,
            "source": "Chicago Fed / FRED",
            "fresh": False,
            "caveat": "周频，每周三发布。",
            "summary": "尚未获取到已发布的 NFCI 金融条件指数。",
            "details": [],
        }

    # ================= ③ 信用利差 =================
    # 实测 BAMLH0A0HYM2 在 FRED 仅含近 3 年授权窗口，不足 10 年时自动以 BAA10Y 计算 10 年历史分位
    use_hy_primary = len(hy_oas) >= 2200
    credit_main = hy_oas if use_hy_primary else (baa10y if baa10y else hy_oas)
    credit_main_name = "高收益 OAS" if (use_hy_primary or not baa10y) else "Baa 企债利差"

    if credit_main:
        cr_date, cr_now, cr_rel = credit_main[-1]
        cr_fresh = _fresh_within(cr_date, now, 10)
        cr_pct = causal_percentile([v for _, v, _ in credit_main], lookback=2520, min_samples=500)
        cr_prior = _lookup_prior_by_days(credit_main, 91)
        cr_chg_bp = round((cr_now - cr_prior[1]) * 100.0, 0) if cr_prior else None

        hy_now = hy_oas[-1][1] if hy_oas else None
        hy_date = hy_oas[-1][0] if hy_oas else None
        hy_prior = _lookup_prior_by_days(hy_oas, 91) if hy_oas else None
        hy_chg_bp = round((hy_now - hy_prior[1]) * 100.0, 0) if (hy_now is not None and hy_prior) else None

        # 走阔幅度优先同时检查 HY OAS（若超 +100bp）与主口径
        widen_red = (hy_chg_bp is not None and hy_chg_bp >= 100) or (cr_chg_bp is not None and cr_chg_bp >= 100)
        if widen_red or (cr_pct is not None and cr_pct >= 80.0):
            cr_light = "red"
            cr_summary = (
                f"信用利差 13 周显著走阔（HY OAS {hy_chg_bp:+.0f}bp）"
                if (hy_chg_bp is not None and hy_chg_bp >= 100)
                else f"{credit_main_name} 处于 10 年高位（{cr_pct:.1f}% 分位），信用违约风险溢价抬升。"
            )
        elif cr_pct is not None and cr_pct < 10.0:
            # López-Salido et al. (2017, QJE): 信用利差过低代表情绪过热，标黄而非标绿
            cr_light = "yellow"
            cr_summary = f"{credit_main_name} 处于 10 年极低分位（{cr_pct:.1f}%），信用情绪偏过热、安全垫偏薄。"
        else:
            cr_light = "green"
            cr_summary = f"信用利差位于 10 年常规区间（{f'{cr_pct:.1f}% 分位' if cr_pct is not None else '正常范围'}），企业融资环境平稳。"

        display_metric = (
            f"HY OAS {hy_now:.2f}%"
            if hy_now is not None
            else f"Baa 利差 {cr_now:.2f}%"
        )
        display_chg = hy_chg_bp if hy_chg_bp is not None else cr_chg_bp
        cr_dir = "走阔" if (display_chg or 0) > 15 else ("收窄" if (display_chg or 0) < -15 else "平稳")
        caveat_text = (
            "ICE 高收益 OAS 在 FRED 仅提供近 3 年窗口，10 年分位自动采用 40 年完整的 BAA10Y 口径；分位 < 10% 标黄提示信用过热。"
            if not use_hy_primary and baa10y
            else "信用利差处于历史低分位（< 10%）标黄提示过热风险而非安全（López-Salido et al. 2017）。"
        )
        p3 = {
            "key": "credit",
            "index": 3,
            "label": "信用利差",
            "light": cr_light,
            "light_label": _light_label(cr_light),
            "primary_metric": display_metric,
            "percentile_10y": cr_pct,
            "direction_13w": cr_dir,
            "change_13w_text": f"13周 {display_chg:+.0f}bp" if display_chg is not None else "13周待补",
            "as_of": hy_date or cr_date,
            "released_at": cr_rel.isoformat(),
            "source": "合成数据" if demo else ("FRED BAA10Y + ICE OAS" if not use_hy_primary and baa10y else "FRED"),
            "fresh": cr_fresh,
            "caveat": caveat_text,
            "summary": cr_summary,
            "details": [
                {"label": "ICE 高收益 OAS", "value": f"{hy_now:.2f}%（{hy_date}）" if hy_now is not None else "—"},
                {"label": "Moody's Baa−10Y", "value": f"{baa10y[-1][1]:.2f}%（{baa10y[-1][0]}）" if baa10y else "—"},
                {"label": "10 年分位主口径", "value": f"{credit_main_name} · {cr_pct:.1f}%" if cr_pct is not None else "样本不足"},
                {"label": "HY OAS 13周变化", "value": f"{hy_chg_bp:+.0f}bp" if hy_chg_bp is not None else "—"},
            ],
        }
    else:
        p3 = {
            "key": "credit",
            "index": 3,
            "label": "信用利差",
            "light": "unavailable",
            "light_label": "待补齐",
            "primary_metric": "等待信用利差",
            "percentile_10y": None,
            "direction_13w": None,
            "change_13w_text": "等待同步",
            "as_of": None,
            "released_at": None,
            "source": "FRED",
            "fresh": False,
            "caveat": "高收益 OAS 与 Baa 企债利差。",
            "summary": "尚未获取到已发布的信用利差数据。",
            "details": [],
        }

    # ================= ④ 利率与曲线 =================
    curve_data = curve or {}
    ten_y = finite(curve_data.get("ten_year"))
    two_y = finite(curve_data.get("two_year"))
    three_m = finite(curve_data.get("three_month"))
    spread_10_2_bp = finite(curve_data.get("spread_bp"))
    spread_10_3m_bp = finite(curve_data.get("spread_10y_3m_bp"))
    if spread_10_3m_bp is None and t10y3m:
        spread_10_3m_bp = round(t10y3m[-1][1] * 100.0, 2)
    recession_prob = finite(curve_data.get("recession_prob_12m_pct"))
    if recession_prob is None and spread_10_3m_bp is not None:
        recession_prob = nyfed_recession_prob_pct(spread_10_3m_bp / 100.0)

    real_10y = dfii10[-1][1] if dfii10 else finite(curve_data.get("real_ten_year"))
    real_10y_date = dfii10[-1][0] if dfii10 else curve_data.get("as_of")
    real_10y_fresh = _fresh_within(real_10y_date, now, 10)
    real_10y_pct = causal_percentile([v for _, v, _ in dfii10], lookback=2520, min_samples=500) if dfii10 else None
    real_21d_bp = round((dfii10[-1][1] - dfii10[-22][1]) * 100.0, 0) if len(dfii10) >= 22 else None
    real_13w_prior = _lookup_prior_by_days(dfii10, 91) if dfii10 else None
    real_13w_bp = round((dfii10[-1][1] - real_13w_prior[1]) * 100.0, 0) if (dfii10 and real_13w_prior) else None

    # 检查近 6 个月（约 126 个交易日）是否仍处于倒挂或刚解除倒挂
    currently_inverted = spread_10_3m_bp is not None and spread_10_3m_bp < 0
    recent_inverted_6m = False
    if t10y3m:
        recent_126 = [v for _, v, _ in t10y3m[-126:]]
        recent_inverted_6m = any(v < 0 for v in recent_126)
    elif currently_inverted:
        recent_inverted_6m = True

    rates_as_of = curve_data.get("as_of") or real_10y_date
    if ten_y is not None or real_10y is not None:
        rates_fresh = _fresh_within(rates_as_of, now, 10)
        if real_21d_bp is not None and real_21d_bp >= 50:
            rt_light = "red"
            rt_summary = f"10Y 实际利率近 21 日急升 {real_21d_bp:+.0f}bp（至 {real_10y:.2f}%），对风险资产估值形成明显压制。"
        elif currently_inverted:
            rt_light = "yellow"
            rt_summary = f"10Y−3M 曲线倒挂（{spread_10_3m_bp:+.0f}bp，NY Fed 12M 衰退概率 {recession_prob:.1f}%），中长期周期承压。"
        elif recent_inverted_6m:
            rt_light = "yellow"
            rt_summary = "10Y−3M 曲线近 6 个月内曾倒挂，历史上倒挂解除初期常伴随降息与增长放缓（倒挂解除≠风险解除）。"
        elif real_21d_bp is not None and real_21d_bp >= 25:
            rt_light = "yellow"
            rt_summary = f"10Y 实际利率近 21 日抬升 {real_21d_bp:+.0f}bp，需留意高估值成长股承压。"
        else:
            rt_light = "green"
            rt_summary = (
                f"10Y−3M 利差为正（{spread_10_3m_bp:+.0f}bp），10Y 实际利率 {real_10y:.2f}% 走势平稳。"
                if spread_10_3m_bp is not None and real_10y is not None
                else "利率曲线保持正向且长端实际利率未出现急升。"
            )
        rt_dir = "上行" if (real_13w_bp or 0) > 15 else ("下行" if (real_13w_bp or 0) < -15 else "平稳")
        p4 = {
            "key": "rates",
            "index": 4,
            "label": "利率与曲线",
            "light": rt_light,
            "light_label": _light_label(rt_light),
            "primary_metric": (
                f"实际10Y {real_10y:.2f}%"
                if real_10y is not None
                else f"10Y {ten_y:.2f}%"
            ),
            "percentile_10y": real_10y_pct,
            "direction_13w": rt_dir,
            "change_13w_text": (
                f"21日 {real_21d_bp:+.0f}bp"
                if real_21d_bp is not None
                else (f"13周 {real_13w_bp:+.0f}bp" if real_13w_bp is not None else "待补")
            ),
            "as_of": rates_as_of,
            "released_at": dfii10[-1][2].isoformat() if dfii10 else None,
            "source": "合成数据" if demo else f"{str((curve or {}).get('source') or '东方财富 (美债)')} + FRED DFII10",
            "fresh": rates_fresh,
            "caveat": "10Y−3M 衰退概率采用纽约联储 Probit 基准公式 Φ(-0.5333 - 0.6330×利差)，仅作周期警示不做择时。",
            "summary": rt_summary,
            "details": [
                {"label": "10Y / 2Y / 3M 名义利率", "value": f"{ten_y:.2f}% / {two_y:.2f}% / {f'{three_m:.2f}%' if three_m is not None else '—'}" if ten_y is not None and two_y is not None else "—"},
                {"label": "10Y−3M 利差", "value": f"{spread_10_3m_bp:+.0f}bp" if spread_10_3m_bp is not None else "—"},
                {"label": "NY Fed 12M 衰退概率", "value": f"{recession_prob:.1f}%" if recession_prob is not None else "—"},
                {"label": "10Y 实际利率 DFII10", "value": f"{real_10y:.2f}%（21日 {real_21d_bp:+.0f}bp）" if real_10y is not None and real_21d_bp is not None else (f"{real_10y:.2f}%" if real_10y is not None else "—")},
                {"label": "10Y−2Y 期限利差", "value": f"{spread_10_2_bp:+.0f}bp" if spread_10_2_bp is not None else "—"},
            ],
        }
    else:
        p4 = {
            "key": "rates",
            "index": 4,
            "label": "利率与曲线",
            "light": "unavailable",
            "light_label": "待补齐",
            "primary_metric": "等待利率数据",
            "percentile_10y": None,
            "direction_13w": None,
            "change_13w_text": "等待同步",
            "as_of": None,
            "released_at": None,
            "source": "东方财富 (美债) + FRED",
            "fresh": False,
            "caveat": "东方财富美债收益率与 FRED 10Y TIPS 实际利率。",
            "summary": "尚未获取到有效美债曲线与实际利率数据。",
            "details": [],
        }

    # ================= ⑤ 趋势与广度（全市场基准 ETF，绝不拿自选池冒充） =================
    bm = benchmark_frames or {}
    spy_dates, spy_closes = _extract_etf_close_map(bm.get("SPY.US"))
    qqq_dates, qqq_closes = _extract_etf_close_map(bm.get("QQQ.US"))
    rsp_dates, rsp_closes = _extract_etf_close_map(bm.get("RSP.US"))
    iwm_dates, iwm_closes = _extract_etf_close_map(bm.get("IWM.US"))
    hyg_dates, hyg_closes = _extract_etf_close_map(bm.get("HYG.US"))
    ief_dates, ief_closes = _extract_etf_close_map(bm.get("IEF.US"))

    spy_hv20 = _compute_spy_hv20(spy_closes)
    spy_above_ma200: bool | None = None
    spy_ma200_gap: float | None = None
    spy_ma210_gap: float | None = None
    spy_mom_12_1: float | None = None
    qqq_above_ma200: bool | None = None
    qqq_ma200_gap: float | None = None
    spy_pos_pct: float | None = None

    if len(spy_closes) >= 200:
        ma200 = float(np.mean(spy_closes[-200:]))
        spy_above_ma200 = spy_closes[-1] >= ma200
        spy_ma200_gap = round((spy_closes[-1] / ma200 - 1.0) * 100.0, 2)
        if len(spy_closes) >= 210:
            ma210 = float(np.mean(spy_closes[-210:]))
            spy_ma210_gap = round((spy_closes[-1] / ma210 - 1.0) * 100.0, 2)
        if len(spy_closes) >= 252:
            spy_mom_12_1 = round((spy_closes[-22] / spy_closes[-252] - 1.0) * 100.0, 1)
        spy_pos_pct = causal_percentile(spy_closes, lookback=1000, min_samples=200)

    if len(qqq_closes) >= 200:
        qma200 = float(np.mean(qqq_closes[-200:]))
        qqq_above_ma200 = qqq_closes[-1] >= qma200
        qqq_ma200_gap = round((qqq_closes[-1] / qma200 - 1.0) * 100.0, 2)

    rsp_spy = _compute_ratio_change_63d(rsp_dates, rsp_closes, spy_dates, spy_closes)
    iwm_spy = _compute_ratio_change_63d(iwm_dates, iwm_closes, spy_dates, spy_closes)
    hyg_ief = _compute_ratio_change_63d(hyg_dates, hyg_closes, ief_dates, ief_closes)
    sectors = compute_sector_rotation(bm, spy_dates, spy_closes, hyg_ief=hyg_ief)
    sec_breadth = sectors["breadth"]
    sec_style = sectors["style"]
    narrow_leadership = bool(sec_breadth.get("narrow_leadership"))

    missing_bm = [
        sym.replace(".US", "")
        for sym, seq in (
            ("SPY.US", spy_closes),
            ("QQQ.US", qqq_closes),
            ("RSP.US", rsp_closes),
            ("IWM.US", iwm_closes),
            ("HYG.US", hyg_closes),
            ("IEF.US", ief_closes),
        )
        if len(seq) < 64
    ]

    if spy_above_ma200 is not None:
        tb_as_of = spy_dates[-1]
        tb_fresh = _fresh_within(tb_as_of, now, 7)
        hyg_down = hyg_ief["available"] and hyg_ief["change_63d_pct"] < -0.5
        rsp_down = rsp_spy["available"] and rsp_spy["change_63d_pct"] < -1.0
        iwm_down = iwm_spy["available"] and iwm_spy["change_63d_pct"] < -1.0
        breadth_diverging = (rsp_down and iwm_down) or narrow_leadership
        defensive_tilt = sec_style.get("code") == "risk_off"

        if (not spy_above_ma200 and (hyg_down or qqq_above_ma200 is False)) or (
            not spy_above_ma200 and not hyg_ief["available"]
        ):
            tb_light = "red"
            tb_summary = (
                f"SPY 跌破 200 日线（{spy_ma200_gap:+.1f}%）"
                + ("且 HYG/IEF 风险偏好下行，大盘趋势承压。" if hyg_down else "且科技基准走弱，大盘趋势偏空。")
            )
            trend_axis = "down"
        elif spy_above_ma200 and not breadth_diverging and not hyg_down and not defensive_tilt:
            tb_light = "green"
            tb_summary = (
                f"SPY 站稳 200 日线（{spy_ma200_gap:+.1f}%），基准参与度与板块风格同步健康。"
                if sec_breadth.get("ma50_ready_count")
                else f"SPY 站稳 200 日线（{spy_ma200_gap:+.1f}%），基准参与度与信用偏好同步健康。"
            )
            trend_axis = "up"
        else:
            tb_light = "yellow"
            if not spy_above_ma200:
                tb_summary = f"SPY 略低于 200 日线（{spy_ma200_gap:+.1f}%），处于多空拉锯观察期。"
                trend_axis = "down"
            elif narrow_leadership:
                tb_summary = (
                    f"SPY 虽在 200 日线上方（{spy_ma200_gap:+.1f}%），但仅 "
                    f"{sec_breadth['above_ma50_count']}/{sec_breadth['ma50_ready_count']} 个一级板块站上 MA50，存在窄幅抱团背离。"
                )
                trend_axis = "up"
            elif breadth_diverging:
                tb_summary = f"SPY 虽在 200 日线上方（{spy_ma200_gap:+.1f}%），但等权 RSP/SPY 与小盘 IWM/SPY 双双走弱，存在广度背离。"
                trend_axis = "up"
            elif defensive_tilt:
                tb_summary = f"SPY 位于 200 日线上方（{spy_ma200_gap:+.1f}%），但消费与科技相对防御板块走弱，风格转向防御避险。"
                trend_axis = "up"
            else:
                tb_summary = f"SPY 位于 200 日线上方（{spy_ma200_gap:+.1f}%），但部分风险偏好或广度指标出现分化。"
                trend_axis = "up"

        spy_chg_63d = (
            round((spy_closes[-1] / spy_closes[-64] - 1.0) * 100.0, 1)
            if len(spy_closes) >= 64
            else None
        )
        tb_dir = "上行" if (spy_chg_63d or 0) > 2 else ("下行" if (spy_chg_63d or 0) < -2 else "震荡")
        caveat_bm = (
            f"基于全市场基准与 11 大 GICS 板块 ETF 已确认日线（暂缺：{', '.join(missing_bm)}），不混用自选池。"
            if missing_bm
            else "基于 6 只大盘基准与 11 大 GICS 板块 ETF 已确认日线，避免自选池选择偏差。"
        )
        sector_breadth_val = (
            f"MA50 {sec_breadth['above_ma50_count']}/{sec_breadth['ma50_ready_count']} · "
            f"跑赢SPY {sec_breadth['beat_spy_20d_count']}/{sec_breadth['total_core_count']}"
            if sec_breadth.get("ma50_ready_count")
            else "待补齐"
        )
        xly_xlp_val = sec_style.get("xly_xlp_20d_pct")
        xlk_xlu_val = sec_style.get("xlk_xlu_20d_pct")
        style_detail_parts = [sec_style.get("label", "待补齐")]
        if xly_xlp_val is not None:
            style_detail_parts.append(f"XLY/XLP {xly_xlp_val:+.1f}%")
        if xlk_xlu_val is not None:
            style_detail_parts.append(f"XLK/XLU {xlk_xlu_val:+.1f}%")
        p5 = {
            "key": "trend_breadth",
            "index": 5,
            "label": "趋势与广度",
            "light": tb_light,
            "light_label": _light_label(tb_light),
            "primary_metric": f"SPY 相对年线 {spy_ma200_gap:+.1f}%",
            "percentile_10y": spy_pos_pct,
            "direction_13w": tb_dir,
            "change_13w_text": f"SPY 13周 {spy_chg_63d:+.1f}%" if spy_chg_63d is not None else "13周待补",
            "as_of": tb_as_of,
            "released_at": None,
            "source": "合成基准日线" if demo else "东方财富/腾讯 基准与板块 ETF",
            "fresh": tb_fresh,
            "caveat": caveat_bm,
            "summary": tb_summary,
            "details": [
                {"label": "SPY 相对 MA200 / 10月线", "value": f"{spy_ma200_gap:+.1f}% / {f'{spy_ma210_gap:+.1f}%' if spy_ma210_gap is not None else '—'}"},
                {"label": "SPY 12-1 月动量", "value": f"{spy_mom_12_1:+.1f}%" if spy_mom_12_1 is not None else "—"},
                {"label": "QQQ 相对 MA200", "value": f"{qqq_ma200_gap:+.1f}%" if qqq_ma200_gap is not None else "—"},
                {"label": "等权广度 RSP/SPY（13周）", "value": f"{rsp_spy['change_63d_pct']:+.1f}%" if rsp_spy["available"] else "待补齐"},
                {"label": "小盘广度 IWM/SPY（13周）", "value": f"{iwm_spy['change_63d_pct']:+.1f}%" if iwm_spy["available"] else "待补齐"},
                {"label": "风险偏好 HYG/IEF（13周）", "value": f"{hyg_ief['change_63d_pct']:+.1f}%" if hyg_ief["available"] else "待补齐"},
                {"label": "11大板块广度（20日）", "value": sector_breadth_val},
                {"label": "进攻/防御风格（20日）", "value": " · ".join(style_detail_parts)},
            ],
        }
    else:
        trend_axis = "unavailable"
        p5 = {
            "key": "trend_breadth",
            "index": 5,
            "label": "趋势与广度",
            "light": "unavailable",
            "light_label": "待补齐",
            "primary_metric": "等待基准 ETF 日线",
            "percentile_10y": None,
            "direction_13w": None,
            "change_13w_text": "等待同步",
            "as_of": None,
            "released_at": None,
            "source": "东方财富/腾讯 基准 ETF",
            "fresh": False,
            "caveat": "使用全市场基准 ETF（SPY/QQQ/RSP/IWM/HYG/IEF）已确认日线。",
            "summary": "正在补齐 SPY 等全市场基准 ETF 的 200 日历史日线。",
            "details": [],
        }

    # ================= ⑥ 波动与美元 =================
    vix_now: float | None = None
    vxv_now: float | None = None
    vix_term_ratio: float | None = None
    vix_term_spread: float | None = None
    vix_term_state = "unavailable"
    vix_term_label = "待补齐"
    vix_inverted = False
    if vix or dxy or vxv:
        vix_date, vix_now, vix_rel = vix[-1] if vix else (None, None, None)
        vxv_date, vxv_now, vxv_rel = vxv[-1] if vxv else (None, None, None)
        dxy_date, dxy_now, dxy_rel = dxy[-1] if dxy else (None, None, None)
        vix_pct = causal_percentile([v for _, v, _ in vix], lookback=2520, min_samples=500) if vix else None
        vix_prior = _lookup_prior_by_days(vix, 91) if vix else None
        vix_chg_13w = round(vix_now - vix_prior[1], 2) if (vix_now is not None and vix_prior) else None

        # 波动率期限结构 VIX / VIX3M：按同日交集优先匹配，严禁跨日错配
        if vix and vxv:
            vxv_map = {d: val for d, val, _ in vxv if val > 0}
            for d_v, val_v, _ in reversed(vix):
                val_3m = vxv_map.get(d_v)
                if val_3m is not None and val_3m > 0:
                    vix_term_ratio = round(val_v / val_3m, 3)
                    vix_term_spread = round(val_v - val_3m, 2)
                    break
        if vix_term_ratio is not None:
            if vix_term_ratio > 1.0:
                vix_inverted = True
                vix_term_state, vix_term_label = "inverted", "恐慌倒挂"
            elif vix_term_ratio >= 0.95:
                vix_term_state, vix_term_label = "flat", "趋平警戒"
            else:
                vix_term_state, vix_term_label = "contango", "正常升水"

        dxy_prior = _lookup_prior_by_days(dxy, 91) if dxy else None
        dxy_chg_13w_pct = (
            round((dxy_now / dxy_prior[1] - 1.0) * 100.0, 2)
            if (dxy_now is not None and dxy_prior and dxy_prior[1] > 0)
            else None
        )

        # VRP ≈ VIX² − (SPY HV20)²（以年化百分点平方衡量方差溢价，同时给出直观 VIX−HV20）
        vrp_var: float | None = None
        vrp_vol_diff: float | None = None
        if vix_now is not None and spy_hv20 is not None:
            vrp_var = round(vix_now * vix_now - spy_hv20 * spy_hv20, 1)
            vrp_vol_diff = round(vix_now - spy_hv20, 1)

        vf_as_of = vix_date or vxv_date or dxy_date
        vf_fresh = _fresh_within(vf_as_of, now, 10)
        if (
            (vix_now is not None and vix_now > 25.0)
            or (vrp_var is not None and vrp_var < 0.0)
            or vix_inverted
        ):
            vf_light = "red"
            if vix_inverted and vix_term_ratio is not None:
                vf_summary = f"波动率期限结构倒挂（VIX/VIX3M {vix_term_ratio:.2f} > 1.0），近月恐慌挤兑显著升温，警惕黑天鹅踩踏。"
            elif vix_now is not None and vix_now > 25.0 and vrp_var is not None and vrp_var < 0.0:
                vf_summary = f"VIX 升至 {vix_now:.1f}（> 25）且方差溢价转负（VRP {vrp_var:+.0f}），市场处于高波动冲击态。"
            elif vix_now is not None and vix_now > 25.0:
                vf_summary = f"VIX 升至 {vix_now:.1f}（高于 25 警戒线），避险情绪升温、组合回撤风险加大。"
            else:
                vf_summary = f"实际波动超过隐含波动（VRP {vrp_var:+.0f} < 0），市场短期波动冲击偏剧烈。"
        elif (
            (dxy_chg_13w_pct is not None and dxy_chg_13w_pct >= 5.0)
            or (vix_now is not None and vix_now >= 20.0)
            or vix_term_state == "flat"
        ):
            vf_light = "yellow"
            if vix_term_state == "flat" and vix_term_ratio is not None:
                vf_summary = f"波动率期限结构趋平（VIX/VIX3M {vix_term_ratio:.2f}），近月避险溢价抬升，留意突发波动。"
            elif dxy_chg_13w_pct is not None and dxy_chg_13w_pct >= 5.0:
                vf_summary = f"广义美元 13 周急涨 {dxy_chg_13w_pct:+.1f}%（≥ +5%），对全球美元流动性构成边际收紧压力。"
            else:
                vf_summary = f"VIX 处于 {vix_now:.1f}（20–25 偏高区间），市场波动率有所抬升。"
        else:
            vf_light = "green"
            vf_summary = (
                f"VIX 为 {vix_now:.1f}（< 20，期限{vix_term_label}）且美元走势温和，波动与汇率环境平稳。"
                if vix_now is not None
                else "美元指数变动温和，汇率压力偏低。"
            )
        vf_dir = "升温" if (vix_chg_13w or 0) > 2 else ("回落" if (vix_chg_13w or 0) < -2 else "平稳")
        p6 = {
            "key": "volatility_fx",
            "index": 6,
            "label": "波动与美元",
            "light": vf_light,
            "light_label": _light_label(vf_light),
            "primary_metric": f"VIX {vix_now:.1f}" if vix_now is not None else f"美元 {dxy_now:.1f}",
            "percentile_10y": vix_pct,
            "direction_13w": vf_dir,
            "change_13w_text": (
                f"VIX/3M {vix_term_ratio:.2f}（{vix_term_label}）"
                if vix_term_ratio is not None
                else (
                    f"美元13周 {dxy_chg_13w_pct:+.1f}%"
                    if dxy_chg_13w_pct is not None
                    else (f"VIX 13周 {vix_chg_13w:+.1f}" if vix_chg_13w is not None else "待补")
                )
            ),
            "as_of": vf_as_of,
            "released_at": (vix_rel or vxv_rel or dxy_rel).isoformat() if (vix_rel or vxv_rel or dxy_rel) else None,
            "source": "合成数据" if demo else "FRED VIXCLS + VXVCLS + DTWEXBGS",
            "fresh": vf_fresh,
            "caveat": "VRP ≈ VIX² − (SPY HV20)² 转负说明实际波动击穿期权预期；VIX/VIX3M > 1.0 为近月期权恐慌倒挂信号。",
            "summary": vf_summary,
            "details": [
                {"label": "CBOE VIX 恐慌指数", "value": f"{vix_now:.2f}（{vix_date}）" if vix_now is not None else "—"},
                {
                    "label": "期限结构 VIX / VIX3M",
                    "value": (
                        f"{vix_term_ratio:.2f} · {vix_term_label}（VIX3M {vxv_now:.2f}）"
                        if vix_term_ratio is not None and vxv_now is not None
                        else "待补齐"
                    ),
                },
                {"label": "SPY 20日年化波动 HV20", "value": f"{spy_hv20:.1f}%" if spy_hv20 is not None else "—"},
                {
                    "label": "方差溢价 VRP（VIX²−HV20²）",
                    "value": f"{vrp_var:+.0f}（VIX−HV20 {vrp_vol_diff:+.1f}pp）" if vrp_var is not None else "—",
                },
                {
                    "label": "广义美元 DTWEXBGS",
                    "value": f"{dxy_now:.2f}（13周 {dxy_chg_13w_pct:+.1f}%）" if dxy_now is not None and dxy_chg_13w_pct is not None else (f"{dxy_now:.2f}" if dxy_now is not None else "—"),
                },
            ],
        }
    else:
        p6 = {
            "key": "volatility_fx",
            "index": 6,
            "label": "波动与美元",
            "light": "unavailable",
            "light_label": "待补齐",
            "primary_metric": "等待 VIX / 美元",
            "percentile_10y": None,
            "direction_13w": None,
            "change_13w_text": "等待同步",
            "as_of": None,
            "released_at": None,
            "source": "FRED",
            "fresh": False,
            "caveat": "VIX 恐慌指数、期限结构 VIX/VIX3M、方差风险溢价与广义美元指数。",
            "summary": "尚未获取到已发布的 VIX 与美元指数数据。",
            "details": [],
        }

    cross_asset = compute_cross_asset_shock(
        bm,
        dxy=dxy,
        vix_now=vix_now,
        vix_term_ratio=vix_term_ratio,
        real_21d_bp=real_21d_bp,
        real_10y=real_10y,
        net_liq_dir=p1.get("direction_13w"),
        credit_light=p3["light"],
        rsp_spy_63d=rsp_spy["change_63d_pct"] if rsp_spy["available"] else None,
    )

    pillars = [p1, p2, p3, p4, p5, p6]
    available_count = sum(1 for p in pillars if p["light"] != "unavailable")
    unavailable_count = 6 - available_count
    missing_pillars = [str(p["key"]) for p in pillars if p["light"] == "unavailable"]
    missing_labels = [str(p["label"]) for p in pillars if p["light"] == "unavailable"]
    red_count = sum(1 for p in pillars if p["light"] == "red")
    yellow_count = sum(1 for p in pillars if p["light"] == "yellow")
    green_count = sum(1 for p in pillars if p["light"] == "green")

    # 流动性方向合成（① 央行水位 + ② 金融条件 + ③ 信用利差）
    liq_lights = [p["light"] for p in (p1, p2, p3) if p["light"] != "unavailable"]
    if len(liq_lights) < 2:
        liquidity_axis = "unavailable"
        liquidity_label = "待确认"
    else:
        score_map = {"green": 1, "yellow": 0, "red": -1}
        liq_sum = sum(score_map[x] for x in liq_lights)
        if "red" in liq_lights or liq_sum < 0:
            liquidity_axis = "tightening"
            liquidity_label = "流动性偏紧"
        else:
            liquidity_axis = "easing"
            liquidity_label = "流动性平稳/宽松"

    trend_label = {"up": "指数多头", "down": "指数承压", "unavailable": "待确认"}[trend_axis]

    # 四象限合成：「流动性方向 × 指数趋势」
    if liquidity_axis == "easing" and trend_axis == "up":
        q_code, q_label, q_tone = "tailwind", "顺风", "positive"
        q_desc = "宏观流动性平稳偏松且指数站稳长期均线，环境整体友好，按个股计划与纪律正常跟踪即可。"
    elif liquidity_axis == "tightening" and trend_axis == "up":
        q_code, q_label, q_tone = "divergence", "背离 · 警惕见顶", "warning"
        q_desc = "指数仍在均线上方，但流动性、金融条件或信用已出现收紧信号，警惕高位背离与追高风险。"
    elif liquidity_axis == "easing" and trend_axis == "down":
        q_code, q_label, q_tone = "repair", "修复 · 观察见底", "neutral"
        q_desc = "宏观流动性与金融条件未见明显恶化但指数走势偏弱，适合耐心观察大盘筑底与右侧企稳信号。"
    elif liquidity_axis == "tightening" and trend_axis == "down":
        q_code, q_label, q_tone = "headwind", "逆风", "danger"
        q_desc = "宏观流动性偏紧且指数跌破长期趋势线，市场下行尾部风险偏高，优先严守仓位与个股止损纪律。"
    else:
        q_code, q_label, q_tone = "unavailable", "数据补齐中", "muted"
        q_desc = "等待 FRED 宏观序列与基准 ETF 日线补齐后自动合成市场大势四象限。"

    if available_count == 0:
        risk_level_label, risk_level_tone = "等待宏观数据", "muted"
    elif red_count >= 3:
        risk_level_label, risk_level_tone = "下行风险偏高", "danger"
    elif red_count >= 1:
        risk_level_label, risk_level_tone = "局部压力提示", "warning"
    elif available_count < 4 or q_code == "unavailable":
        risk_level_label, risk_level_tone = "部分缺失 · 风险待确认", "muted"
    else:
        risk_level_label, risk_level_tone = "常规风险水位", "positive"

    # 流动性与信用同时亮红灯时提示流动性螺旋（Brunnermeier & Pedersen 2009）
    spiral_alert = p3["light"] == "red" and p6["light"] == "red"
    alerts: list[str] = []
    if spiral_alert:
        alerts.append("高波动与信用利差走阔同时亮红灯，需高度警惕流动性螺旋放大短期回撤（Brunnermeier & Pedersen 2009）。")
    if p1["light"] == "red" and sofr_iorb_bp is not None and sofr_iorb_bp > 0:
        alerts.append(f"货币市场隔夜融资利率高于准备金利率（SOFR−IORB {sofr_iorb_bp:+.1f}bp），关注短期资金管道紧张。")
    if currently_inverted or recent_inverted_6m:
        alerts.append("10Y−3M 曲线处于倒挂或近 6 个月内刚解除倒挂，历史经验提示「倒挂解除≠衰退风险解除」。")
    if spy_above_ma200 and narrow_leadership:
        alerts.append(
            f"大盘虽在年线上方，但仅 {sec_breadth['above_ma50_count']}/{sec_breadth['ma50_ready_count']} 个标普一级板块站上 MA50，呈现窄幅抱团背离。"
        )
    if vix_inverted and vix_term_ratio is not None:
        alerts.append(
            f"波动率期限结构倒挂（VIX/VIX3M {vix_term_ratio:.2f} > 1.0），期权市场近月避险溢价剧升，防范短期恐慌踩踏。"
        )
    shock_info = cross_asset["shock"]
    if shock_info["code"] == "liquidity_crunch":
        alerts.append(
            f"跨资产触发「{shock_info['label']}」红灯：{shock_info['summary']}"
        )
    elif cross_asset["absorption"]["fragile"] and cross_asset["absorption"]["ratio_20d"] is not None:
        alerts.append(
            f"跨资产 20 日吸收率升至 {cross_asset['absorption']['ratio_20d'] * 100:.0f}%，大类资产趋于同涨同跌，市场脆弱度偏高。"
        )

    if unavailable_count > 0:
        alerts.append(
            f"宏观分项存在 {unavailable_count}/6 项缺失（{'、'.join(missing_labels)}），缺数不视为风险解除。"
        )
    latest_dates = [p["as_of"] for p in pillars if p.get("as_of")]
    as_of = max(latest_dates) if latest_dates else None

    return {
        "available": available_count > 0,
        "rule_version": MACRO_RULE_VERSION,
        "source": source_label,
        "fetched_at": (fred_bundle or {}).get("fetched_at"),
        "refresh_failed": bool((fred_bundle or {}).get("refresh_failed")),
        "partial_errors": errors,
        "as_of": as_of,
        "quadrant": {
            "code": q_code,
            "label": q_label,
            "tone": q_tone,
            "liquidity_axis": liquidity_axis,
            "liquidity_label": liquidity_label,
            "trend_axis": trend_axis,
            "trend_label": trend_label,
            "description": q_desc,
        },
        "risk_gauge": {
            "red_count": red_count,
            "yellow_count": yellow_count,
            "green_count": green_count,
            "available_count": available_count,
            "unavailable_count": unavailable_count,
            "missing_pillars": missing_pillars,
            "total_count": 6,
            "label": risk_level_label,
            "tone": risk_level_tone,
        },
        "alerts": alerts,
        "real_rate": {
            "ten_year_real": real_10y,
            "as_of": real_10y_date,
            "fresh": real_10y_fresh,
            "change_21d_bp": real_21d_bp,
        },
        "vix_term": {
            "vix": vix_now,
            "vix3m": vxv_now,
            "ratio": vix_term_ratio,
            "spread": vix_term_spread,
            "state": vix_term_state,
            "label": vix_term_label,
            "inverted": vix_inverted,
        },
        "pillars": pillars,
        "sectors": sectors,
        "cross_asset": cross_asset,
        "disclaimer": MACRO_DISCLAIMER,
    }


def demo_fred_bundle(now: datetime) -> dict:
    """为演示模式生成完全确定性的合成宏观序列（无外部联网，标注合成数据）。"""
    today = now.astimezone(NY).date() - timedelta(days=3)
    # 生成近 600 周（~11.5 年）周频与 2700 个工作日合成历史，确保 10 年因果分位与 13 周变化可完整演示
    wed_offset = (today.weekday() - 2) % 7
    last_wed = today - timedelta(days=wed_offset)
    fri_offset = (today.weekday() - 4) % 7
    last_fri = today - timedelta(days=fri_offset)

    weeks_wed = [last_wed - timedelta(weeks=i) for i in range(560, -1, -1)]
    weeks_fri = [last_fri - timedelta(weeks=i) for i in range(560, -1, -1)]
    bdays = pd.bdate_range(end=pd.Timestamp(today), periods=2650)
    days_str = [ts.date().isoformat() for ts in bdays]

    rng = np.random.default_rng(20261123)
    w_len = len(weeks_wed)
    d_len = len(days_str)

    walcl_vals = 4_200_000 + np.linspace(0, 2_750_000, w_len) + np.sin(np.linspace(0, 8, w_len)) * 320_000
    tga_vals = 450_000 + np.linspace(0, 310_000, w_len) + np.cos(np.linspace(0, 10, w_len)) * 90_000
    wres_vals = 2_100_000 + np.linspace(0, 1_050_000, w_len) + np.sin(np.linspace(0, 7, w_len)) * 180_000
    # 末段 13 周净流动性温和扩张（示例顺风/温和环境）
    walcl_vals[-14:] += np.linspace(0, 110_000, 14)
    tga_vals[-14:] -= np.linspace(0, 35_000, 14)

    rrp_vals = np.clip(180.0 + np.sin(np.linspace(0, 12, d_len)) * 140.0 + np.linspace(0, -140, d_len), 8.0, 2200.0)
    sofr_vals = np.clip(3.8 + np.sin(np.linspace(0, 6, d_len)) * 1.2, 0.1, 5.5)
    iorb_vals = sofr_vals + 0.04  # 正常管道状态 SOFR < IORB

    nfci_vals = -0.35 + np.sin(np.linspace(0, 9, len(weeks_fri))) * 0.35 + rng.normal(0, 0.03, len(weeks_fri))
    nfci_vals[-14:] = np.linspace(-0.36, -0.44, 14)
    anfci_vals = nfci_vals - 0.04

    baa_vals = np.clip(2.05 + np.sin(np.linspace(0, 11, d_len)) * 0.65, 1.1, 4.5)
    baa_vals[-65:] = np.linspace(1.92, 1.84, 65)
    hy_vals = np.clip(baa_vals[-780:] + 1.65, 2.5, 9.0)

    vix_vals = np.clip(18.5 + np.sin(np.linspace(0, 18, d_len)) * 6.0 + rng.normal(0, 1.2, d_len), 11.0, 48.0)
    vix_vals[-25:] = np.linspace(17.8, 16.4, 25)
    vxv_vals = np.clip(vix_vals + 2.3 + np.cos(np.linspace(0, 14, d_len)) * 0.6, 13.0, 45.0)
    vxv_vals[-25:] = np.linspace(19.9, 19.1, 25)
    dxy_vals = 108.0 + np.linspace(0, 11.0, d_len) + np.sin(np.linspace(0, 8, d_len)) * 4.0
    dxy_vals[-65:] = np.linspace(118.2, 119.1, 65)
    dfii_vals = np.clip(1.4 + np.linspace(0, 0.65, d_len) + np.sin(np.linspace(0, 7, d_len)) * 0.45, -0.8, 3.2)
    dfii_vals[-25:] = np.linspace(1.96, 1.88, 25)
    t10y3m_vals = np.clip(0.85 + np.sin(np.linspace(0, 9, d_len)) * 1.1, -1.5, 2.5)
    t10y3m_vals[-140:] = np.linspace(0.28, 0.42, 140)
    dtb3_vals = np.clip(sofr_vals - 0.08, 0.05, 6.0)

    return {
        "source": "合成宏观数据",
        "fetched_at": now.isoformat(),
        "series": {
            "WALCL": [[d.isoformat(), round(float(v), 1)] for d, v in zip(weeks_wed, walcl_vals)],
            "WTREGEN": [[d.isoformat(), round(float(v), 1)] for d, v in zip(weeks_wed, tga_vals)],
            "WRESBAL": [[d.isoformat(), round(float(v), 1)] for d, v in zip(weeks_wed, wres_vals)],
            "RRPONTSYD": [[d, round(float(v), 3)] for d, v in zip(days_str, rrp_vals)],
            "SOFR": [[d, round(float(v), 2)] for d, v in zip(days_str, sofr_vals)],
            "IORB": [[d, round(float(v), 2)] for d, v in zip(days_str, iorb_vals)],
            "NFCI": [[d.isoformat(), round(float(v), 3)] for d, v in zip(weeks_fri, nfci_vals)],
            "ANFCI": [[d.isoformat(), round(float(v), 3)] for d, v in zip(weeks_fri, anfci_vals)],
            "BAMLH0A0HYM2": [[d, round(float(v), 2)] for d, v in zip(days_str[-len(hy_vals):], hy_vals)],
            "BAA10Y": [[d, round(float(v), 2)] for d, v in zip(days_str, baa_vals)],
            "VIXCLS": [[d, round(float(v), 2)] for d, v in zip(days_str, vix_vals)],
            "VXVCLS": [[d, round(float(v), 2)] for d, v in zip(days_str, vxv_vals)],
            "DTWEXBGS": [[d, round(float(v), 3)] for d, v in zip(days_str, dxy_vals)],
            "DFII10": [[d, round(float(v), 2)] for d, v in zip(days_str, dfii_vals)],
            "T10Y3M": [[d, round(float(v), 2)] for d, v in zip(days_str, t10y3m_vals)],
            "DTB3": [[d, round(float(v), 2)] for d, v in zip(days_str, dtb3_vals)],
        },
        "errors": {},
        "ok_count": len(FRED_SERIES_IDS),
        "total_count": len(FRED_SERIES_IDS),
        "refresh_failed": False,
    }


MACRO_VINTAGE_NOTE = (
    "宏观历史回放已严格按官方发布时刻截断（如 H.4.1 次周四 16:30 ET、NFCI 次周三 09:30 ET），"
    "10 年分位仅用当日之前的滚动样本；FRED 公开 CSV 不含 ALFRED 历史修订快照，周频宏观序列存在事后修订边界。"
)


def dtb3_daily_rate_map(
    fred_bundle: dict | None,
    dates: list[str],
    *,
    cutoff_time: time = time(16, 0),
) -> dict[str, float]:
    """按 FRED DTB3（若缺失则回退 SOFR）严格因果生成逐日无风险收益率（日频小数，如 0.045/252）。"""
    if not dates:
        return {}
    series_map = (fred_bundle or {}).get("series") or {}
    raw = series_map.get("DTB3") or series_map.get("SOFR") or []
    sid = "DTB3" if series_map.get("DTB3") else "SOFR"
    if not raw:
        return {}
    released: list[tuple[datetime, float]] = []
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        val = finite(row[1])
        if val is None or val < 0.0:
            continue
        try:
            obs_day = date.fromisoformat(str(row[0])[:10])
        except ValueError:
            continue
        released.append((release_datetime(sid, obs_day), max(0.0, float(val)) / 100.0 / 252.0))
    if not released:
        return {}
    released.sort(key=lambda x: x[0])
    out: dict[str, float] = {}
    ptr = 0
    latest: float | None = None
    n_rel = len(released)
    for d_str in sorted(set(dates)):
        try:
            d_obj = date.fromisoformat(d_str[:10])
        except ValueError:
            continue
        cutoff = datetime.combine(d_obj, cutoff_time, tzinfo=NY)
        while ptr < n_rel and released[ptr][0] <= cutoff:
            latest = released[ptr][1]
            ptr += 1
        if latest is not None:
            out[d_str] = latest
    return out


def rolling_macro_regime(
    fred_bundle: dict | None,
    benchmark_frames: dict[str, pd.DataFrame] | None,
    dates: list[str],
    *,
    cutoff_time: time = time(16, 0),
) -> pd.DataFrame:
    """按交易日严格因果回放宏观六分项与四象限（与看板 `compute_macro_regime` 保持逐项同口径，零前视）。

    - 对 FRED 每条序列预先计算 `release_datetime(series_id, obs_day)`，在目标日 `d` 截止时刻
      （默认收盘 `16:00 ET`）仅读取 `release_dt <= cutoff` 的已发布观测；
    - 对基准与板块 ETF（SPY/QQQ/RSP/IWM/HYG/IEF/11 GICS/IBIT/GLD）仅读取 `bar_date <= d` 的已确认常规收盘序列；
    - 六分项亮灯规则、流动性轴、四象限与 `compute_macro_regime(fred, None, bm, cutoff)` 严格一致；
    - 缺失分项显式计入 `unavailable_count` / `missing_pillars`，缺数绝不视作「风险解除」。
    """
    cols = [
        "date",
        "macro_available",
        "quadrant_code",
        "red_count",
        "green_count",
        "available_count",
        "unavailable_count",
        "vix_term_ratio",
        "vix_term_inverted",
        "sector_above_ma50_pct",
        "sector_narrow_divergence",
        "liquidity_crunch",
        "macro_headwind_flag",
        "macro_exposure_multiplier",
    ]
    if not dates:
        return pd.DataFrame(columns=cols)

    series_map = (fred_bundle or {}).get("series") or {}
    bm = benchmark_frames or {}

    # 1. 预处理 FRED 全部相关序列，按 release_dt 升序排列（保持 (obs_date, val, rel_dt) 结构复用看板同款工具函数）
    fred_sids = (
        "WALCL",
        "WTREGEN",
        "RRPONTSYD",
        "SOFR",
        "IORB",
        "NFCI",
        "BAMLH0A0HYM2",
        "BAA10Y",
        "VIXCLS",
        "VXVCLS",
        "DTWEXBGS",
        "DFII10",
        "T10Y3M",
    )
    released_rel: dict[str, list[datetime]] = {}
    released_tuples: dict[str, list[tuple[str, float, datetime]]] = {}
    for sid in fred_sids:
        raw = series_map.get(sid) or []
        items: list[tuple[datetime, str, float]] = []
        for pair in raw:
            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                continue
            try:
                day_s = str(pair[0])
                obs_day = date.fromisoformat(day_s)
                val = float(pair[1])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(val):
                continue
            items.append((release_datetime(sid, obs_day), day_s, val))
        items.sort(key=lambda item: (item[0], item[1]))
        released_rel[sid] = [it[0] for it in items]
        released_tuples[sid] = [(it[1], it[2], it[0]) for it in items]

    def _pub_prefix(sid: str, cutoff: datetime) -> list[tuple[str, float, datetime]]:
        rels = released_rel.get(sid) or []
        if not rels:
            return []
        end = bisect_right(rels, cutoff)
        if end <= 0:
            return []
        seq = released_tuples[sid][:end]
        # 与 published_series 一致按 obs_date 升序（正常发布单调时已自然有序）
        if len(seq) > 1 and any(seq[i][0] > seq[i + 1][0] for i in range(len(seq) - 1)):
            seq = sorted(seq, key=lambda x: x[0])
        return seq

    # 2. 预处理基准与板块 ETF 严格因果分段连续序列（绝不跨越断档或使用未来数据）
    def _prep_bm(symbol: str) -> dict[str, Any]:
        frame = bm.get(symbol)
        if frame is None or frame.empty:
            return {"dates": [], "close": np.array([]), "ma50": np.array([]), "ma200": np.array([]), "r5": np.array([]), "hv20": np.array([]), "seg_len": np.array([])}
        reg = frame[frame["session"] == "regular"] if "session" in frame.columns else frame
        if reg.empty:
            return {"dates": [], "close": np.array([]), "ma50": np.array([]), "ma200": np.array([]), "r5": np.array([]), "hv20": np.array([]), "seg_len": np.array([])}
        ts = pd.to_datetime(reg["timestamp"], utc=True, errors="coerce")
        closes = pd.to_numeric(reg["close"], errors="coerce").to_numpy(dtype=float)
        highs = pd.to_numeric(reg["high"], errors="coerce").to_numpy(dtype=float) if "high" in reg.columns else closes
        lows = pd.to_numeric(reg["low"], errors="coerce").to_numpy(dtype=float) if "low" in reg.columns else closes
        opens = pd.to_numeric(reg["open"], errors="coerce").to_numpy(dtype=float) if "open" in reg.columns else None
        valid = ts.notna().to_numpy(dtype=bool) & np.isfinite(closes) & (closes > 0) & np.isfinite(highs) & (highs > 0) & np.isfinite(lows) & (lows > 0) & (highs >= lows)
        if opens is not None:
            valid = valid & np.isfinite(opens) & (opens > 0) & (highs >= np.maximum(opens, closes) - 1e-9) & (lows <= np.minimum(opens, closes) + 1e-9)
        d_raw = ts.dt.tz_convert(NY).dt.strftime("%Y-%m-%d").to_numpy(dtype=object)
        # 按日期去重保留最后一条（同时保留有效位，让断档行重置连续段长度）
        dedup_idx: dict[str, int] = {}
        ordered_rows: list[tuple[str, float, bool]] = []
        for idx_r in range(len(reg)):
            d_val = d_raw[idx_r]
            if not isinstance(d_val, str) or not d_val:
                continue
            item = (d_val, float(closes[idx_r]) if valid[idx_r] else np.nan, bool(valid[idx_r]))
            if d_val in dedup_idx:
                ordered_rows[dedup_idx[d_val]] = item
            else:
                dedup_idx[d_val] = len(ordered_rows)
                ordered_rows.append(item)
        ordered_rows.sort(key=lambda x: x[0])
        m = len(ordered_rows)
        if m == 0:
            return {"dates": [], "close": np.array([]), "ma50": np.array([]), "ma200": np.array([]), "r5": np.array([]), "hv20": np.array([]), "seg_len": np.array([])}
        d_list = [x[0] for x in ordered_rows]
        c_arr = np.array([x[1] for x in ordered_rows], dtype=float)
        v_arr = np.array([x[2] for x in ordered_rows], dtype=bool)
        ma50 = np.full(m, np.nan, dtype=float)
        ma200 = np.full(m, np.nan, dtype=float)
        r5 = np.full(m, np.nan, dtype=float)
        hv20 = np.full(m, np.nan, dtype=float)
        seg_len = np.zeros(m, dtype=int)
        run_len = 0
        for i in range(m):
            if not v_arr[i]:
                run_len = 0
                continue
            run_len += 1
            seg_len[i] = run_len
            if run_len >= 50:
                ma50[i] = float(np.mean(c_arr[i - 49 : i + 1]))
            if run_len >= 200:
                ma200[i] = float(np.mean(c_arr[i - 199 : i + 1]))
            if run_len >= 6 and c_arr[i - 5] > 0:
                r5[i] = round((c_arr[i] / c_arr[i - 5] - 1.0) * 100.0, 2)
            if run_len >= 21:
                lr = np.diff(np.log(c_arr[i - 20 : i + 1]))
                hv_v = finite(float(np.std(lr, ddof=1) * math.sqrt(252.0) * 100.0))
                if hv_v is not None:
                    hv20[i] = round(hv_v, 2)
        return {"dates": d_list, "close": c_arr, "ma50": ma50, "ma200": ma200, "r5": r5, "hv20": hv20, "seg_len": seg_len}

    core_sector_syms = ("XLK.US", "XLY.US", "XLC.US", "XLF.US", "XLI.US", "XLE.US", "XLB.US", "XLRE.US", "XLV.US", "XLP.US", "XLU.US")
    sector_syms = [s for s in core_sector_syms if s in bm]
    bm_cache: dict[str, dict[str, Any]] = {}
    for sym in ("SPY.US", "QQQ.US", "RSP.US", "IWM.US", "HYG.US", "IEF.US", "IBIT.US", "GLD.US", *sector_syms):
        if sym in bm:
            bm_cache[sym] = _prep_bm(sym)

    def _bm_at(sym: str, day_str: str) -> tuple[float | None, float | None, float | None, float | None, float | None]:
        pack = bm_cache.get(sym)
        if not pack or not pack["dates"]:
            return None, None, None, None, None
        pos = bisect_right(pack["dates"], day_str) - 1
        if pos < 0:
            return None, None, None, None, None
        return (
            finite(pack["close"][pos]),
            finite(pack["ma50"][pos]),
            finite(pack["ma200"][pos]),
            finite(pack["r5"][pos]),
            finite(pack["hv20"][pos]),
        )

    def _prep_ratio_pair(sym_a: str, sym_b: str) -> tuple[list[str], np.ndarray]:
        pa, pb = bm_cache.get(sym_a), bm_cache.get(sym_b)
        if not pa or not pb or not pa["dates"] or not pb["dates"]:
            return [], np.array([])
        mb = {d: float(c) for d, c in zip(pb["dates"], pb["close"]) if math.isfinite(c) and c > 0}
        rd: list[str] = []
        rv: list[float] = []
        for d, ca in zip(pa["dates"], pa["close"]):
            if not (math.isfinite(ca) and ca > 0):
                continue
            cb = mb.get(d)
            if cb is not None and cb > 0:
                rd.append(d)
                rv.append(float(ca) / cb)
        return rd, np.array(rv, dtype=float)

    ratio_pairs = {
        "rsp_spy": _prep_ratio_pair("RSP.US", "SPY.US"),
        "iwm_spy": _prep_ratio_pair("IWM.US", "SPY.US"),
        "hyg_ief": _prep_ratio_pair("HYG.US", "IEF.US"),
        "xly_xlp": _prep_ratio_pair("XLY.US", "XLP.US"),
        "xlk_xlu": _prep_ratio_pair("XLK.US", "XLU.US"),
    }

    def _ratio_chg_at(key: str, day_str: str, window: int) -> float | None:
        rd, rv = ratio_pairs[key]
        if not rd:
            return None
        pos = bisect_right(rd, day_str) - 1
        if pos < window:
            return None
        base = rv[pos - window]
        if not (math.isfinite(base) and base > 0):
            return None
        return round((float(rv[pos]) / float(base) - 1.0) * 100.0, 2)

    # 轻缓存避免周频净流动性与长分位重复运算
    net_liq_cache: dict[tuple[int, int, int], list[tuple[str, float, datetime]]] = {}
    pct_cache: dict[tuple[str, int], float | None] = {}

    def _fast_percentile(tag: str, seq: list[tuple[str, float, datetime]], lookback: int, min_samples: int) -> float | None:
        key = (tag, len(seq))
        if key in pct_cache:
            return pct_cache[key]
        vals = [v for _, v, _ in seq[-lookback:] if math.isfinite(v)]
        if len(vals) < min_samples:
            pct_cache[key] = None
            return None
        arr = np.asarray(vals, dtype=float)
        cur = arr[-1]
        less = int(np.sum(arr < cur))
        equal = int(np.sum(arr == cur))
        res = round((less + 0.5 * equal) / len(arr) * 100.0, 1)
        pct_cache[key] = res
        return res

    rows_out: list[dict[str, Any]] = []
    for day_str in dates:
        try:
            d_obj = date.fromisoformat(str(day_str)[:10])
        except ValueError:
            rows_out.append(
                {
                    "date": str(day_str),
                    "macro_available": False,
                    "quadrant_code": "unavailable",
                    "red_count": 0,
                    "green_count": 0,
                    "available_count": 0,
                    "unavailable_count": 6,
                    "vix_term_ratio": np.nan,
                    "vix_term_inverted": False,
                    "sector_above_ma50_pct": np.nan,
                    "sector_narrow_divergence": False,
                    "liquidity_crunch": False,
                    "macro_headwind_flag": False,
                    "macro_exposure_multiplier": np.nan,
                }
            )
            continue

        cutoff = datetime.combine(d_obj, cutoff_time, tzinfo=NY)

        # ① 央行与财政水位（与 compute_macro_regime 完全一致：WALCL−TGA−RRP 13周变化 vs 10年 -1σ + SOFR−IORB > 0）
        walcl = _pub_prefix("WALCL", cutoff)
        wtregen = _pub_prefix("WTREGEN", cutoff)
        rrp = _pub_prefix("RRPONTSYD", cutoff)
        sofr = _pub_prefix("SOFR", cutoff)
        iorb = _pub_prefix("IORB", cutoff)

        sofr_iorb_bp: float | None = None
        if sofr and iorb:
            iorb_map = {d: v for d, v, _ in iorb[-30:]}
            for d_s, sv, _ in reversed(sofr[-30:]):
                iv = iorb_map.get(d_s)
                if iv is not None:
                    sofr_iorb_bp = round((sv - iv) * 100.0, 1)
                    break

        nl_key = (len(walcl), len(wtregen), len(rrp))
        net_liq = net_liq_cache.get(nl_key)
        if net_liq is None:
            net_liq = _net_liquidity_series(walcl, wtregen, rrp)
            net_liq_cache[nl_key] = net_liq

        p1_light = "unavailable"
        if net_liq:
            nl_now = net_liq[-1][1]
            nl_chg_13w = round(nl_now - net_liq[-14][1], 1) if len(net_liq) >= 14 else None
            nl_diffs = [net_liq[i][1] - net_liq[i - 13][1] for i in range(13, len(net_liq))]
            nl_sigma = float(np.std(nl_diffs[-520:], ddof=0)) if len(nl_diffs) >= 52 else None
            pipe_stress = sofr_iorb_bp is not None and sofr_iorb_bp > 0.0
            if pipe_stress or (nl_chg_13w is not None and nl_sigma is not None and nl_chg_13w < -nl_sigma):
                p1_light = "red"
            elif nl_chg_13w is not None and nl_chg_13w > 0:
                p1_light = "green"
            else:
                p1_light = "yellow"

        # ② 金融条件 NFCI（与 compute_macro_regime 完全一致）
        nfci = _pub_prefix("NFCI", cutoff)
        p2_light = "unavailable"
        if nfci:
            nf_now = nfci[-1][1]
            nf_chg_13w = round(nf_now - nfci[-14][1], 3) if len(nfci) >= 14 else None
            fast_tighten = nf_chg_13w is not None and nf_chg_13w >= 0.15
            if nf_now > 0 and fast_tighten:
                p2_light = "red"
            elif nf_now > 0 or fast_tighten:
                p2_light = "yellow"
            elif nf_chg_13w is not None and nf_chg_13w <= 0.02:
                p2_light = "green"
            else:
                p2_light = "yellow"

        # ③ 信用利差（与 compute_macro_regime 完全一致：HY OAS 满 2200 用 HY，否则自动 BAA10Y 计算 10 年分位；<10% 过热标黄）
        hy_oas = _pub_prefix("BAMLH0A0HYM2", cutoff)
        baa10y = _pub_prefix("BAA10Y", cutoff)
        use_hy_primary = len(hy_oas) >= 2200
        credit_main = hy_oas if use_hy_primary else (baa10y if baa10y else hy_oas)
        p3_light = "unavailable"
        if credit_main:
            cr_now = credit_main[-1][1]
            cr_tag = "hy" if (use_hy_primary or not baa10y) else "baa"
            cr_pct = _fast_percentile(cr_tag, credit_main, 2520, 500)
            cr_prior = _lookup_prior_by_days(credit_main, 91)
            cr_chg_bp = round((cr_now - cr_prior[1]) * 100.0, 0) if cr_prior else None
            hy_now = hy_oas[-1][1] if hy_oas else None
            hy_prior = _lookup_prior_by_days(hy_oas, 91) if hy_oas else None
            hy_chg_bp = round((hy_now - hy_prior[1]) * 100.0, 0) if (hy_now is not None and hy_prior) else None
            widen_red = (hy_chg_bp is not None and hy_chg_bp >= 100) or (cr_chg_bp is not None and cr_chg_bp >= 100)
            if widen_red or (cr_pct is not None and cr_pct >= 80.0):
                p3_light = "red"
            elif cr_pct is not None and cr_pct < 10.0:
                p3_light = "yellow"
            else:
                p3_light = "green"

        # ④ 利率与曲线（与 compute_macro_regime 完全一致：DFII10 21日急升>=50bp 红；10Y-3M 倒挂/近126日曾倒挂/实际利率+25bp 黄）
        dfii10 = _pub_prefix("DFII10", cutoff)
        t10y3m = _pub_prefix("T10Y3M", cutoff)
        real_10y = dfii10[-1][1] if dfii10 else None
        real_21d_bp = round((dfii10[-1][1] - dfii10[-22][1]) * 100.0, 0) if len(dfii10) >= 22 else None
        spread_10_3m_bp = round(t10y3m[-1][1] * 100.0, 2) if t10y3m else None
        currently_inverted = spread_10_3m_bp is not None and spread_10_3m_bp < 0
        recent_inverted_6m = (
            any(v < 0 for _, v, _ in t10y3m[-126:])
            if t10y3m
            else currently_inverted
        )
        p4_light = "unavailable"
        if real_10y is not None:
            if real_21d_bp is not None and real_21d_bp >= 50:
                p4_light = "red"
            elif currently_inverted or recent_inverted_6m or (real_21d_bp is not None and real_21d_bp >= 25):
                p4_light = "yellow"
            else:
                p4_light = "green"

        # ⑤ 指数趋势与广度（与 compute_macro_regime 完全一致：SPY/QQQ MA200 + RSP/IWM/HYG 63日比值 + 11板块 MA50 广度 + 防御风格投票）
        spy_c, _, spy_m200, spy_r5, spy_hv20 = _bm_at("SPY.US", day_str)
        qqq_c, _, qqq_m200, _, _ = _bm_at("QQQ.US", day_str)
        qqq_above_ma200 = (qqq_c >= qqq_m200) if (qqq_c is not None and qqq_m200 is not None) else None
        rsp_spy_63 = _ratio_chg_at("rsp_spy", day_str, 63)
        iwm_spy_63 = _ratio_chg_at("iwm_spy", day_str, 63)
        hyg_ief_63 = _ratio_chg_at("hyg_ief", day_str, 63)
        xly_xlp_20 = _ratio_chg_at("xly_xlp", day_str, 20)
        xlk_xlu_20 = _ratio_chg_at("xlk_xlu", day_str, 20)

        trend_axis = "unavailable"
        p5_light = "unavailable"
        sector_above_pct = np.nan
        narrow_div = False
        if spy_c is not None and spy_m200 is not None:
            spy_above_ma200 = spy_c >= spy_m200
            sec_valid = 0
            sec_above50 = 0
            for s_sym in sector_syms:
                sc, sm50, _, _, _ = _bm_at(s_sym, day_str)
                if sc is not None and sm50 is not None:
                    sec_valid += 1
                    if sc >= sm50:
                        sec_above50 += 1
            if sec_valid > 0:
                sector_above_pct = round(sec_above50 / sec_valid * 100.0, 1)
            narrow_leadership = bool(sec_valid >= 8 and (sec_above50 / sec_valid) <= 0.40)
            narrow_div = bool(spy_above_ma200 and narrow_leadership)

            style_votes = 0
            for val_20 in (xly_xlp_20, xlk_xlu_20):
                if val_20 is not None:
                    if val_20 >= 1.0:
                        style_votes += 1
                    elif val_20 <= -1.0:
                        style_votes -= 1
            if hyg_ief_63 is not None:
                if hyg_ief_63 >= 0.5:
                    style_votes += 1
                elif hyg_ief_63 <= -0.5:
                    style_votes -= 1
            defensive_tilt = style_votes <= -2

            hyg_down = hyg_ief_63 is not None and hyg_ief_63 < -0.5
            rsp_down = rsp_spy_63 is not None and rsp_spy_63 < -1.0
            iwm_down = iwm_spy_63 is not None and iwm_spy_63 < -1.0
            breadth_diverging = (rsp_down and iwm_down) or narrow_leadership

            if (not spy_above_ma200 and (hyg_down or qqq_above_ma200 is False)) or (
                not spy_above_ma200 and hyg_ief_63 is None
            ):
                p5_light = "red"
                trend_axis = "down"
            elif spy_above_ma200 and not breadth_diverging and not hyg_down and not defensive_tilt:
                p5_light = "green"
                trend_axis = "up"
            else:
                p5_light = "yellow"
                trend_axis = "up" if spy_above_ma200 else "down"

        # ⑥ 波动与美元（与 compute_macro_regime 完全一致：VIX > 25 / VRP < 0 / VIX倒挂 红；美元13周>=5% / VIX>=20 / 趋平 黄）
        vix = _pub_prefix("VIXCLS", cutoff)
        vxv = _pub_prefix("VXVCLS", cutoff)
        dxy = _pub_prefix("DTWEXBGS", cutoff)
        vix_now = vix[-1][1] if vix else None
        vix_ratio: float | None = None
        if vix and vxv:
            vxv_map = {d: val for d, val, _ in vxv[-30:] if val > 0}
            for d_v, val_v, _ in reversed(vix[-30:]):
                m_vxv = vxv_map.get(d_v)
                if m_vxv is not None and m_vxv > 0:
                    vix_ratio = round(val_v / m_vxv, 3)
                    break
        vix_inv = bool(vix_ratio is not None and vix_ratio > 1.0)
        vix_flat = bool(vix_ratio is not None and 0.95 <= vix_ratio <= 1.0)
        p6_light = "unavailable"
        if vix or dxy or vxv:
            dxy_now = dxy[-1][1] if dxy else None
            dxy_prior = _lookup_prior_by_days(dxy, 91) if dxy else None
            dxy_chg_13w_pct = (
                round((dxy_now / dxy_prior[1] - 1.0) * 100.0, 2)
                if (dxy_now is not None and dxy_prior and dxy_prior[1] > 0)
                else None
            )
            vrp_var = round(vix_now * vix_now - spy_hv20 * spy_hv20, 1) if (vix_now is not None and spy_hv20 is not None) else None
            if (vix_now is not None and vix_now > 25.0) or (vrp_var is not None and vrp_var < 0.0) or vix_inv:
                p6_light = "red"
            elif (dxy_chg_13w_pct is not None and dxy_chg_13w_pct >= 5.0) or (vix_now is not None and vix_now >= 20.0) or vix_flat:
                p6_light = "yellow"
            else:
                p6_light = "green"

        # 跨资产全面流动性挤兑检测（股 + 金/币同跌且 VIX 飙升或倒挂）
        _, _, _, gld_r5, _ = _bm_at("GLD.US", day_str)
        _, _, _, ibit_r5, _ = _bm_at("IBIT.US", day_str)
        crunch = bool(
            spy_r5 is not None
            and spy_r5 <= -3.0
            and (vix_inv or (vix_now is not None and vix_now >= 26.0))
            and (
                (gld_r5 is not None and gld_r5 <= -1.5)
                or (ibit_r5 is not None and ibit_r5 <= -6.0)
            )
        )

        lights = [p1_light, p2_light, p3_light, p4_light, p5_light, p6_light]
        avail_cnt = sum(1 for x in lights if x != "unavailable")
        unavail_cnt = 6 - avail_cnt
        red_cnt = sum(1 for x in lights if x == "red")
        green_cnt = sum(1 for x in lights if x == "green")

        liq_lights = [x for x in (p1_light, p2_light, p3_light) if x != "unavailable"]
        if len(liq_lights) < 2:
            liq_axis = "unavailable"
        else:
            s_map = {"green": 1, "yellow": 0, "red": -1}
            liq_axis = "tightening" if ("red" in liq_lights or sum(s_map[x] for x in liq_lights) < 0) else "easing"

        if liq_axis == "easing" and trend_axis == "up":
            q_code = "tailwind"
        elif liq_axis == "tightening" and trend_axis == "up":
            q_code = "divergence"
        elif liq_axis == "easing" and trend_axis == "down":
            q_code = "repair"
        elif liq_axis == "tightening" and trend_axis == "down":
            q_code = "headwind"
        else:
            q_code = "unavailable"

        macro_avail = avail_cnt >= 2 and q_code != "unavailable"
        headwind = bool(red_cnt >= 4 or q_code == "headwind" or vix_inv or crunch)
        if not macro_avail and not headwind:
            mult: float = np.nan
        elif headwind:
            mult = 0.70
        elif red_cnt == 3 or q_code == "divergence" or narrow_div:
            mult = 0.85
        else:
            mult = 1.0

        rows_out.append(
            {
                "date": day_str,
                "macro_available": macro_avail,
                "quadrant_code": q_code,
                "red_count": red_cnt,
                "green_count": green_cnt,
                "available_count": avail_cnt,
                "unavailable_count": unavail_cnt,
                "vix_term_ratio": vix_ratio if vix_ratio is not None else np.nan,
                "vix_term_inverted": vix_inv,
                "sector_above_ma50_pct": sector_above_pct,
                "sector_narrow_divergence": narrow_div,
                "liquidity_crunch": crunch,
                "macro_headwind_flag": headwind,
                "macro_exposure_multiplier": mult,
            }
        )

    return pd.DataFrame(rows_out, columns=cols)
