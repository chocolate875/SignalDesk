"""阶段 4（hist-1.0.0）：长桥月度历史 K 线额度治理与免代理直连多源历史底座。

核心设计：
1. 统一只读历史源协议（`ReadOnlyHistorySource`）：
   - 主公共源：东方财富 `push2his.eastmoney.com`（`fqt=1` 原生前复权，美/港/A 股与 22 只宏观 ETF）；
   - 热备公共源：腾讯证券 `web.ifzq.gtimg.cn`（`qfq` 原生前复权，长周期按 2 年分段拼接）；
   - 预留扩展位：后续可零侵入接入 `BaoStock` / `Stooq` 等只读历史源。
2. 两条不可逾越的数据一致性红线：
   - 严禁单标跨源混拼 K 线：按 `(resolved_source, symbol)` 持久化记录当前 `history_provider`，
     增量更新必须同源；一旦切源必须全量拉取并原子 `replace_bars()` 整段替换；
   - 严格因果收盘门禁：所有公开直连源返回的日线均统一经 `calendar.py` `bar_end <= now` 过滤，
     仅落盘已确认收盘日线，绝不前向填充断档。
3. 四级分层历史预算调度（T0 必保 / T1 常看 Top-N / T2 普通自选懒加载 / T3 跨月冷标的冻结）
   与自然月已用名额复用（`history-used:{YYYY-MM}`）+ 自动拉新软上限保护。
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Protocol, runtime_checkable

import httpx
import pandas as pd

from .calendar import bar_end, calendar
from .markets import CN, HK, US, Market, market_for, normalize_symbol
from .models import Allocation, HistorySettings
from .storage import Store

HIST_VERSION = "hist-1.0.0"

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}

# 常用美股大类/行业 ETF 与核心科技股的东方财富静态 secid 加速映射（105=纳斯达克, 106=纽交所, 107=美交所/Arca）
EASTMONEY_STATIC_US_SECID: dict[str, str] = {
    "SPY.US": "107.SPY",
    "QQQ.US": "105.QQQ",
    "RSP.US": "107.RSP",
    "IWM.US": "107.IWM",
    "HYG.US": "107.HYG",
    "IEF.US": "105.IEF",
    "TLT.US": "105.TLT",
    "GLD.US": "107.GLD",
    "IBIT.US": "105.IBIT",
    "COPX.US": "107.COPX",
    "SOXX.US": "105.SOXX",
    "XLK.US": "107.XLK",
    "XLY.US": "107.XLY",
    "XLC.US": "107.XLC",
    "XLF.US": "107.XLF",
    "XLI.US": "107.XLI",
    "XLE.US": "107.XLE",
    "XLB.US": "107.XLB",
    "XLRE.US": "107.XLRE",
    "XLV.US": "107.XLV",
    "XLP.US": "107.XLP",
    "XLU.US": "107.XLU",
    "NVDA.US": "105.NVDA",
    "AAPL.US": "105.AAPL",
    "MSFT.US": "105.MSFT",
    "GOOGL.US": "105.GOOGL",
    "GOOG.US": "105.GOOG",
    "AMZN.US": "105.AMZN",
    "META.US": "105.META",
    "TSLA.US": "105.TSLA",
    "AMD.US": "105.AMD",
    "AVGO.US": "105.AVGO",
    "TSM.US": "106.TSM",
    "BRK.B.US": "106.BRK_B",
}

# 常用美股/ETF 的腾讯代码后缀加速映射（.OQ=纳斯达克, .N=纽交所, .AM=NYSE Arca/美交所 ETF）
TENCENT_STATIC_US_CODE: dict[str, str] = {
    "SPY.US": "usSPY.AM",
    "QQQ.US": "usQQQ.OQ",
    "RSP.US": "usRSP.AM",
    "IWM.US": "usIWM.AM",
    "HYG.US": "usHYG.AM",
    "IEF.US": "usIEF.OQ",
    "TLT.US": "usTLT.OQ",
    "GLD.US": "usGLD.AM",
    "IBIT.US": "usIBIT.OQ",
    "COPX.US": "usCOPX.AM",
    "SOXX.US": "usSOXX.OQ",
    "XLK.US": "usXLK.AM",
    "XLY.US": "usXLY.AM",
    "XLC.US": "usXLC.AM",
    "XLF.US": "usXLF.AM",
    "XLI.US": "usXLI.AM",
    "XLE.US": "usXLE.AM",
    "XLB.US": "usXLB.AM",
    "XLRE.US": "usXLRE.AM",
    "XLV.US": "usXLV.AM",
    "XLP.US": "usXLP.AM",
    "XLU.US": "usXLU.AM",
    "NVDA.US": "usNVDA.OQ",
    "AAPL.US": "usAAPL.OQ",
    "MSFT.US": "usMSFT.OQ",
    "GOOGL.US": "usGOOGL.OQ",
    "AMZN.US": "usAMZN.OQ",
    "META.US": "usMETA.OQ",
    "TSLA.US": "usTSLA.OQ",
    "AMD.US": "usAMD.OQ",
    "AVGO.US": "usAVGO.OQ",
    "TSM.US": "usTSM.N",
    "BRK.B.US": "usBRK_B.N",
}


@runtime_checkable
class ReadOnlyHistorySource(Protocol):
    """统一只读历史日线数据源协议（严禁任何写操作或账户隐私输入）。"""

    provider_id: str
    label: str

    async def fetch_daily(
        self,
        symbol: str,
        *,
        count: int = 1000,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]: ...


def _session_open_utc_iso(day_str: str, market: Market) -> tuple[datetime, str] | None:
    """将 YYYY-MM-DD 交易日映射为该市场标准开盘时刻的 UTC datetime 与 ISO 字符串。"""
    try:
        d = date.fromisoformat(day_str)
    except ValueError:
        return None
    cal = calendar(market)
    ts = pd.Timestamp(d)
    if ts not in cal.sessions:
        return None
    open_dt = cal.session_open(ts).to_pydatetime().astimezone(timezone.utc)
    return open_dt, open_dt.isoformat()


def filter_confirmed_daily_bars(
    raw_rows: list[dict[str, Any]],
    market: Market,
    now: datetime,
    *,
    max_count: int = 1000,
) -> list[dict[str, Any]]:
    """严格因果收盘门禁：仅保留 `bar_end(ts, 'day', market) <= now` 的已确认有效常规日线。"""
    now_utc = now.astimezone(timezone.utc) if now.tzinfo else now.replace(tzinfo=timezone.utc)
    by_day: dict[str, dict[str, Any]] = {}
    for row in raw_rows:
        day_str = str(row.get("date") or "").strip()[:10]
        if not day_str:
            continue
        try:
            op = float(row["open"])
            hi = float(row["high"])
            lo = float(row["low"])
            cl = float(row["close"])
            vol = float(row.get("volume", 0.0) or 0.0)
            turn = float(row.get("turnover", 0.0) or 0.0)
        except (KeyError, TypeError, ValueError):
            continue
        if not all(math.isfinite(x) for x in (op, hi, lo, cl, vol, turn)):
            continue
        if op <= 0 or hi <= 0 or lo <= 0 or cl <= 0 or hi < lo:
            continue
        if vol < 0:
            vol = 0.0
        if turn < 0:
            turn = 0.0

        # 修正偶发数据源高低价微误差，保持 OHLC 几何自洽
        hi = max(hi, op, cl)
        lo = min(lo, op, cl)
        if turn == 0.0 and vol > 0:
            turn = float(vol * cl)

        mapped = _session_open_utc_iso(day_str, market)
        if mapped is None:
            continue
        open_utc, iso_ts = mapped
        # 严格因果红线：盘中当日未收盘 K 线绝不落盘
        if bar_end(open_utc, "day", market) > now_utc:
            continue

        by_day[day_str] = {
            "timestamp": iso_ts,
            "session": "regular",
            "open": round(op, 6),
            "high": round(hi, 6),
            "low": round(lo, 6),
            "close": round(cl, 6),
            "volume": int(round(vol)),
            "turnover": round(turn, 2),
            "confirmed": True,
        }

    ordered_days = sorted(by_day.keys())
    if max_count > 0 and len(ordered_days) > max_count:
        ordered_days = ordered_days[-max_count:]
    return [by_day[d] for d in ordered_days]


def parse_eastmoney_klines(payload: dict[str, Any], market: Market, now: datetime, max_count: int = 1000) -> list[dict[str, Any]]:
    """解析东方财富 `push2his.eastmoney.com` `fqt=1` 前复权日线 JSON 并执行收盘门禁。"""
    data = (payload or {}).get("data")
    if not isinstance(data, dict):
        return []
    klines = data.get("klines")
    if not isinstance(klines, list):
        return []
    # 东财 A 股成交量单位为手（100 股），港股与美股原生为股
    vol_mult = 100.0 if market == CN else 1.0
    raw_rows: list[dict[str, Any]] = []
    for line in klines:
        if not isinstance(line, str):
            continue
        parts = line.split(",")
        if len(parts) < 7:
            continue
        try:
            raw_rows.append(
                {
                    "date": parts[0].strip(),
                    "open": float(parts[1]),
                    "close": float(parts[2]),
                    "high": float(parts[3]),
                    "low": float(parts[4]),
                    "volume": float(parts[5]) * vol_mult,
                    "turnover": float(parts[6]),
                }
            )
        except (TypeError, ValueError):
            continue
    return filter_confirmed_daily_bars(raw_rows, market, now, max_count=max_count)


def parse_tencent_klines(payload: dict[str, Any], tx_code: str, market: Market, now: datetime, max_count: int = 1000) -> list[dict[str, Any]]:
    """解析腾讯证券 `web.ifzq.gtimg.cn` `qfq` 前复权日线 JSON 并执行收盘门禁与量能归一化。"""
    data = (payload or {}).get("data")
    if not isinstance(data, dict):
        return []
    node = data.get(tx_code)
    if not isinstance(node, dict):
        # 兜底取 data 中唯一 dict
        for v in data.values():
            if isinstance(v, dict):
                node = v
                break
    if not isinstance(node, dict):
        return []
    rows = node.get("qfqday") or node.get("day") or []
    if not isinstance(rows, list):
        return []
    # 腾讯 A 股日线成交量单位为手（100 股），港股与美股原生为股
    vol_mult = 100.0 if market == CN else 1.0
    raw_rows: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, list) or len(item) < 6:
            continue
        try:
            cl = float(item[2])
            vol = float(item[5]) * vol_mult
            raw_rows.append(
                {
                    "date": str(item[0]).strip(),
                    "open": float(item[1]),
                    "close": cl,
                    "high": float(item[3]),
                    "low": float(item[4]),
                    "volume": vol,
                    "turnover": float(vol * cl),
                }
            )
        except (TypeError, ValueError):
            continue
    return filter_confirmed_daily_bars(raw_rows, market, now, max_count=max_count)


class EastMoneyHistorySource:
    """中国大陆免代理直连主历史源：东方财富 `push2his.eastmoney.com`（原生 `fqt=1` 前复权）。"""

    provider_id = "eastmoney"
    label = "东方财富前复权（免代理）"
    KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    SEARCH_URL = "https://searchapi.eastmoney.com/api/suggest/get"

    def __init__(self, store: Store, *, min_interval: float = 1.5, timeout: float = 12.0):
        self.store = store
        self.min_interval = max(0.0, float(min_interval))
        self.timeout = float(timeout)
        self._lock = asyncio.Lock()
        self._next_at = 0.0
        self._secid_cache: dict[str, str] = dict(store.get("em-secid-map", {}) or {})

    def _static_secid(self, symbol: str) -> str | None:
        sym = normalize_symbol(symbol)
        if sym.endswith(".SH"):
            return f"1.{sym[:-3]}"
        if sym.endswith(".SZ"):
            return f"0.{sym[:-3]}"
        if sym.endswith(".HK"):
            return f"116.{sym[:-3].zfill(5)}"
        if sym in EASTMONEY_STATIC_US_SECID:
            return EASTMONEY_STATIC_US_SECID[sym]
        if sym in self._secid_cache:
            return self._secid_cache[sym]
        return None

    async def _throttle(self) -> None:
        async with self._lock:
            wait = self._next_at - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_at = time.monotonic() + self.min_interval

    @staticmethod
    def _norm_ticker(code: str) -> str:
        return code.upper().replace(".", "_").replace("-", "_")

    async def _get_json(self, client: httpx.AsyncClient, url: str, params: dict[str, Any]) -> dict[str, Any]:
        last_err: Exception | None = None
        for attempt in range(3):
            await self._throttle()
            try:
                resp = await client.get(
                    url,
                    params=params,
                    headers={**_DEFAULT_HEADERS, "Referer": "https://quote.eastmoney.com/"},
                )
                resp.raise_for_status()
                return resp.json()
            except Exception as err:
                last_err = err
                if attempt < 2:
                    await asyncio.sleep(0.8 * (2**attempt))
        if last_err is not None:
            raise last_err
        return {}

    async def _resolve_us_secid(self, client: httpx.AsyncClient, symbol: str) -> str | None:
        sym = normalize_symbol(symbol)
        ticker = sym[:-3] if sym.endswith(".US") else sym
        target_norm = self._norm_ticker(ticker)
        # 1) 优先尝试搜索接口精准匹配美股代码（兼容 BRK.B / BF-B / BRK_B）
        try:
            payload = await self._get_json(
                client,
                self.SEARCH_URL,
                {
                    "input": ticker,
                    "type": "14",
                    "token": "D43BF722C8E33BDC906FB84D85E326E8",
                    "count": "8",
                },
            )
            rows = ((payload.get("QuotationCodeTable") or {}).get("Data")) or []
            for item in rows:
                code = str(item.get("Code") or "").upper()
                quote_id = str(item.get("QuoteID") or "")
                mkt = str(item.get("MktNum") or "")
                if self._norm_ticker(code) == target_norm and mkt in {"105", "106", "107"} and quote_id:
                    self._secid_cache[sym] = quote_id
                    self.store.set("em-secid-map", dict(self._secid_cache))
                    return quote_id
        except Exception:
            pass
        return None

    async def fetch_daily(
        self,
        symbol: str,
        *,
        count: int = 1000,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        sym = normalize_symbol(symbol)
        venue = market_for(sym)
        now_dt = now or datetime.now(timezone.utc)
        lmt = max(30, min(int(count), 1200))

        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True, trust_env=False) as client:
            secid = self._static_secid(sym)
            candidates: list[str] = []
            if secid:
                candidates.append(secid)
            elif venue == US:
                resolved = await self._resolve_us_secid(client, sym)
                if resolved:
                    candidates.append(resolved)
                ticker = self._norm_ticker(sym[:-3])
                for prefix in ("105", "106", "107"):
                    cand = f"{prefix}.{ticker}"
                    if cand not in candidates:
                        candidates.append(cand)
            for cand in candidates:
                try:
                    payload = await self._get_json(
                        client,
                        self.KLINE_URL,
                        {
                            "secid": cand,
                            "ut": "fa5fd1943c7b386f172d6893dbfba10b",
                            "fields1": "f1,f2,f3,f4,f5,f6",
                            "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                            "klt": "101",
                            "fqt": "1",
                            "end": "20500101",
                            "lmt": str(lmt),
                        },
                    )
                except Exception:
                    continue
                bars = parse_eastmoney_klines(payload, venue, now_dt, max_count=count)
                if bars:
                    if venue == US and self._secid_cache.get(sym) != cand:
                        self._secid_cache[sym] = cand
                        self.store.set("em-secid-map", dict(self._secid_cache))
                    return bars
        return []


class TencentHistorySource:
    """中国大陆免代理直连热备历史源：腾讯证券 `web.ifzq.gtimg.cn`（原生 `qfq` 前复权）。"""

    provider_id = "tencent"
    label = "腾讯证券前复权（免代理备源）"
    KLINE_URL = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get"
    KLINE_URLS = (
        "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get",
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
    )

    def __init__(self, store: Store, *, min_interval: float = 1.5, timeout: float = 12.0):
        self.store = store
        self.min_interval = max(0.0, float(min_interval))
        self.timeout = float(timeout)
        self._lock = asyncio.Lock()
        self._next_at = 0.0
        self._code_cache: dict[str, str] = dict(store.get("tx-secid-map", {}) or {})

    def _candidate_codes(self, symbol: str) -> list[str]:
        sym = normalize_symbol(symbol)
        if sym.endswith(".SH"):
            return [f"sh{sym[:-3]}"]
        if sym.endswith(".SZ"):
            return [f"sz{sym[:-3]}"]
        if sym.endswith(".HK"):
            return [f"hk{sym[:-3].zfill(5)}"]
        out: list[str] = []
        # 已验证的静态映射优先于旧缓存，防止历史错误后缀（如 Arca ETF 误缓存 .N）卡死
        if sym in TENCENT_STATIC_US_CODE:
            out.append(TENCENT_STATIC_US_CODE[sym])
        if sym in self._code_cache and self._code_cache[sym] not in out:
            out.append(self._code_cache[sym])
        ticker = sym[:-3] if sym.endswith(".US") else sym
        variants = [ticker]
        norm_ticker = ticker.replace(".", "_").replace("-", "_")
        if norm_ticker != ticker:
            variants.append(norm_ticker)
        for tk in variants:
            for cand in (f"us{tk}.OQ", f"us{tk}.AM", f"us{tk}.N", f"us{tk}"):
                if cand not in out:
                    out.append(cand)
        return out

    async def _throttle(self) -> None:
        async with self._lock:
            wait = self._next_at - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_at = time.monotonic() + self.min_interval

    async def _fetch_window(
        self,
        client: httpx.AsyncClient,
        tx_code: str,
        start_str: str,
        end_str: str,
        limit: int,
    ) -> dict[str, Any]:
        last_err: Exception | None = None
        for url in self.KLINE_URLS:
            await self._throttle()
            try:
                resp = await client.get(
                    url,
                    params={"param": f"{tx_code},day,{start_str},{end_str},{limit},qfq"},
                    headers=_DEFAULT_HEADERS,
                )
                resp.raise_for_status()
                payload = resp.json()
                if isinstance(payload, dict) and payload.get("data") is not None:
                    return payload
            except Exception as err:
                last_err = err
                continue
        if last_err is not None:
            raise last_err
        return {}

    async def fetch_daily(
        self,
        symbol: str,
        *,
        count: int = 1000,
        now: datetime | None = None,
    ) -> list[dict[str, Any]]:
        sym = normalize_symbol(symbol)
        venue = market_for(sym)
        now_dt = now or datetime.now(timezone.utc)
        end_d = now_dt.astimezone(venue.timezone).date()
        # 腾讯单次约 640 根（~2.5 年），拉 1,000 根拆为两段 2 年窗口拼接
        windows: list[tuple[str, str, int]]
        if count <= 500:
            s0 = (end_d - timedelta(days=int(count * 1.65) + 30)).isoformat()
            windows = [(s0, end_d.isoformat(), min(640, max(count, 100)))]
        else:
            mid_d = end_d - timedelta(days=740)
            start_d = end_d - timedelta(days=1560)
            # 保留约 10 天重叠以平滑衔接并防跨段丢点
            overlap_start = mid_d - timedelta(days=10)
            windows = [
                (start_d.isoformat(), mid_d.isoformat(), 640),
                (overlap_start.isoformat(), end_d.isoformat(), 640),
            ]

        async with httpx.AsyncClient(timeout=self.timeout, follow_redirects=True, trust_env=False) as client:
            for tx_code in self._candidate_codes(sym):
                merged_by_ts: dict[str, dict[str, Any]] = {}
                latest_window_ok = False
                for idx, (s_str, e_str, lim) in enumerate(windows):
                    try:
                        payload = await self._fetch_window(client, tx_code, s_str, e_str, lim)
                    except Exception:
                        continue
                    seg_bars = parse_tencent_klines(payload, tx_code, venue, now_dt, max_count=lim)
                    if seg_bars:
                        if idx == len(windows) - 1:
                            latest_window_ok = True
                        for b in seg_bars:
                            merged_by_ts[b["timestamp"]] = b
                # 严禁近期窗口失败时返回缺失近 2 年的陈旧截断序列，也拒绝全量拉取只返回异常残缺极少根数
                if latest_window_ok and merged_by_ts:
                    if count >= 200 and len(merged_by_ts) < 5:
                        continue
                    if venue == US and self._code_cache.get(sym) != tx_code:
                        self._code_cache[sym] = tx_code
                        self.store.set("tx-secid-map", dict(self._code_cache))
                    ordered = [merged_by_ts[k] for k in sorted(merged_by_ts.keys())]
                    return ordered[-count:] if len(ordered) > count else ordered
        return []


class HistoryBudgetManager:
    """长桥月度历史 K 线四级分层预算调度、热度衰减、已用名额复用与同源追踪器。"""

    VIEW_HALF_LIFE_DAYS = 14.0

    def __init__(self, store: Store):
        self.store = store
        self._lock = threading.RLock()
        self._views_cache: dict[str, dict[str, Any]] = dict(store.get("history-views:live", {}) or {})
        self._providers_cache: dict[str, dict[str, Any]] = dict(store.get("history-providers:live", {}) or {})
        self._used_cache: dict[str, set[str]] = {}

    @staticmethod
    def month_key(now: datetime | None = None) -> str:
        dt = now or datetime.now(timezone.utc)
        return dt.astimezone(HK.timezone).strftime("%Y-%m")

    def _used_kv_key(self, month: str) -> str:
        return f"history-used:{month}"

    def longport_used_symbols(self, now: datetime | None = None) -> set[str]:
        """本月已向长桥成功拉取过历史 K 线的去重标的集合（集合内增量更新 0 额外名额消耗）。"""
        month = self.month_key(now)
        with self._lock:
            cached = self._used_cache.get(month)
            if cached is None:
                raw = self.store.get(self._used_kv_key(month), []) or []
                cached = {normalize_symbol(str(s)) for s in raw if s}
                self._used_cache[month] = cached
            return set(cached)

    def record_longport_used(self, symbol: str, now: datetime | None = None) -> int:
        month = self.month_key(now)
        sym = normalize_symbol(symbol)
        with self._lock:
            used = self._used_cache.get(month)
            if used is None:
                raw = self.store.get(self._used_kv_key(month), []) or []
                used = {normalize_symbol(str(s)) for s in raw if s}
                self._used_cache[month] = used
            if sym not in used:
                used.add(sym)
                snapshot = sorted(used)
                self.store.set(self._used_kv_key(month), snapshot)
            return len(used)

    # ---- 查看热度统计（仅有效停留 >= 2 秒上报，14 天半衰期衰减） ----
    def record_view(self, symbol: str, *, now_ts: float | None = None) -> dict[str, Any]:
        sym = normalize_symbol(symbol)
        ts = float(now_ts if now_ts is not None else time.time())
        with self._lock:
            prev = self._views_cache.get(sym) or {}
            prev_score = float(prev.get("score", 0.0) or 0.0)
            prev_ts = float(prev.get("last_viewed_at", ts) or ts)
            age_days = max(0.0, (ts - prev_ts) / 86400.0)
            decayed = prev_score * (0.5 ** (age_days / self.VIEW_HALF_LIFE_DAYS))
            entry = {
                "last_viewed_at": ts,
                "view_count": int(prev.get("view_count", 0) or 0) + 1,
                "score": round(decayed + 1.0, 4),
                "last_month": datetime.fromtimestamp(ts, tz=HK.timezone).strftime("%Y-%m"),
            }
            self._views_cache[sym] = entry
            self.store.set("history-views:live", dict(self._views_cache))
            return dict(entry)

    def decayed_view_score(self, symbol: str, *, now_ts: float | None = None) -> float:
        sym = normalize_symbol(symbol)
        with self._lock:
            prev = self._views_cache.get(sym)
        if not prev:
            return 0.0
        ts = float(now_ts if now_ts is not None else time.time())
        prev_ts = float(prev.get("last_viewed_at", 0.0) or 0.0)
        age_days = max(0.0, (ts - prev_ts) / 86400.0)
        if age_days > 45.0:
            return 0.0
        return float(prev.get("score", 0.0) or 0.0) * (0.5 ** (age_days / self.VIEW_HALF_LIFE_DAYS))

    def viewed_in_month(self, symbol: str, month: str) -> bool:
        sym = normalize_symbol(symbol)
        with self._lock:
            prev = self._views_cache.get(sym)
        if not prev:
            return False
        if prev.get("last_month") == month:
            return True
        ts = float(prev.get("last_viewed_at", 0.0) or 0.0)
        if ts <= 0:
            return False
        return datetime.fromtimestamp(ts, tz=HK.timezone).strftime("%Y-%m") == month

    # ---- 同源记录（红线：严禁单标跨源混拼） ----
    def _prov_key(self, source: str, symbol: str) -> str:
        resolved = self.store._bar_source(source)
        return f"{resolved}:{normalize_symbol(symbol)}"

    def provider_record(self, source: str, symbol: str) -> dict[str, Any] | None:
        with self._lock:
            rec = self._providers_cache.get(self._prov_key(source, symbol))
            return dict(rec) if rec is not None else None

    def replace_daily(self, source: str, symbol: str, provider: str, bars: list[dict], last_date: str) -> int:
        with self._lock:
            records = dict(self._providers_cache)
            records[self._prov_key(source, symbol)] = {
                "provider": provider, "updated_at": time.time(), "last_bar_date": last_date,
            }
            changed = self.store.replace_bars(source, symbol, "day", bars, providers=records)
            self._providers_cache = records
            return changed

    def record_provider(
        self,
        source: str,
        symbol: str,
        provider: str,
        *,
        last_bar_date: str | None = None,
        now_ts: float | None = None,
    ) -> None:
        key = self._prov_key(source, symbol)
        with self._lock:
            self._providers_cache[key] = {
                "provider": provider,
                "updated_at": float(now_ts if now_ts is not None else time.time()),
                "last_bar_date": last_bar_date or "",
            }
            self.store.set("history-providers:live", dict(self._providers_cache))

    def clear_provider_prefix(self, source: str) -> None:
        prefix = f"{self.store._bar_source(source)}:"
        with self._lock:
            keys = [k for k in self._providers_cache if k.startswith(prefix)]
            if keys:
                for k in keys:
                    self._providers_cache.pop(k, None)
                self.store.set("history-providers:live", dict(self._providers_cache))

    def provider_distribution(self) -> dict[str, int]:
        counts: dict[str, int] = {"longport": 0, "eastmoney": 0, "tencent": 0}
        with self._lock:
            values = list(self._providers_cache.values())
        for rec in values:
            p = str(rec.get("provider") or "")
            if p in counts:
                counts[p] += 1
        return counts

    @staticmethod
    def _group_allowed(alloc: Allocation, allowed_groups: set[str]) -> bool:
        if not allowed_groups:
            return True
        if alloc.manual_watch:
            return True
        return bool(set(alloc.watchlist_groups) & allowed_groups)

    # ---- 四级分层判定（T0 必保 / T1 常看 Top-N / T2 普通自选懒加载 / T3 跨月冷标的冻结） ----
    def classify_allocations(
        self,
        allocations: list[Allocation],
        settings: HistorySettings,
        *,
        has_local_bars: dict[str, bool] | None = None,
        local_last_dates: dict[str, str | None] | None = None,
        now: datetime | None = None,
    ) -> dict[str, str]:
        """返回每个自选/持仓标的的分层等级：T0 / T1 / T2 / T3。"""
        now_dt = now or datetime.now(timezone.utc)
        now_ts = now_dt.timestamp()
        month = self.month_key(now_dt)
        used_this_month = self.longport_used_symbols(now_dt)
        local_map = has_local_bars or {}
        last_dates_map = local_last_dates or {}
        allowed_groups = {g.strip() for g in (settings.auto_watchlist_groups or []) if g.strip()}

        tiers: dict[str, str] = {}
        t1_candidates: list[tuple[float, str]] = []

        def _is_cold_cross_month(sym: str) -> bool:
            if not (
                settings.freeze_cross_month_cold
                and local_map.get(sym, False)
                and sym not in used_this_month
                and not self.viewed_in_month(sym, month)
            ):
                return False
            # 若已知本地末根日期且已属本月（如刚升级至 v1.4.0 当日），不误冻为跨月冷标的
            if sym in last_dates_map:
                ld = str(last_dates_map.get(sym) or "")
                if len(ld) >= 7 and ld[:7] >= month:
                    return False
            return True

        for alloc in allocations:
            sym = alloc.symbol
            # T0 必保层：实盘持仓 / ★ 收藏 / 已设止损或目标计划价
            is_t0 = (
                alloc.broker_quantity > 0
                or alloc.long_quantity > 0
                or alloc.favorite
                or alloc.long_stop_price is not None
                or alloc.long_target_price is not None
            )
            if is_t0:
                tiers[sym] = "T0"
                continue

            group_allowed = self._group_allowed(alloc, allowed_groups)
            if not settings.tiered_budget_enabled:
                tiers[sym] = "T1" if group_allowed else "T2"
                continue

            score = self.decayed_view_score(sym, now_ts=now_ts)
            cold_cross_month = _is_cold_cross_month(sym)
            # 上月已缓存、本月从未查看且非高频常看（score < 1.5）的普通自选，跨月直接冻结为 T3，避免月初白耗新月名额
            if cold_cross_month and (not group_allowed or score < 1.5):
                tiers[sym] = "T3"
                continue
            if group_allowed and score > 0.05:
                t1_candidates.append((score, sym))
            else:
                tiers[sym] = "T3" if cold_cross_month else "T2"

        # 从候选中取热度 Top-N 进入 T1 常看层，其余按 T3/T2 落位
        t1_candidates.sort(key=lambda pair: (-pair[0], pair[1]))
        top_set = {sym for _, sym in t1_candidates[: settings.hot_top_n]}
        for _, sym in t1_candidates:
            if sym in top_set:
                tiers[sym] = "T1"
            elif _is_cold_cross_month(sym):
                tiers[sym] = "T3"
            else:
                tiers[sym] = "T2"

        return tiers

    def can_use_longport(
        self,
        symbol: str,
        settings: HistorySettings,
        quota_blocked: dict[str, str],
        *,
        manual: bool = False,
        now: datetime | None = None,
    ) -> tuple[bool, str]:
        """判断当前是否允许向长桥发起历史拉取（已用名额复用 0 消耗，新标的受软上限与 301607 保护）。"""
        now_dt = now or datetime.now(timezone.utc)
        month = self.month_key(now_dt)
        sym = normalize_symbol(symbol)
        if quota_blocked.get(sym) == month:
            return False, "301607_blocked"
        used = self.longport_used_symbols(now_dt)
        if sym in used:
            return True, "reused_in_month"
        if (not manual) and len(used) >= settings.monthly_new_soft_limit:
            return False, "soft_limit_reached"
        return True, "new_slot"

    def provider_plan(
        self,
        symbol: str,
        source: str,
        settings: HistorySettings,
        *,
        longport_allowed: bool,
        longport_available: bool,
    ) -> list[str]:
        """为指定 (source, symbol) 生成有序历史源尝试计划，落实混合职责分流。"""
        sym = normalize_symbol(symbol)
        venue = market_for(sym)
        resolved = self.store._bar_source(source)

        public_chain = ["eastmoney", "tencent"] if settings.public_fallback_enabled else []
        lp_chain = ["longport"] if (longport_available and longport_allowed) else []

        # 1) 宏观 22 只基准 ETF：强制只走东财/腾讯免代理公开源，绝不调用长桥
        if resolved == "macro-live-fwd-v3":
            return list(public_chain) if public_chain else ["eastmoney", "tencent"]

        # 2) 回测临时试测标的：强制只走东财/腾讯免代理公开源，彻底不走长桥（零消耗长桥月度名额）
        if resolved == "backtest-live-fwd-v3":
            return list(public_chain) if public_chain else ["eastmoney", "tencent"]

        # 3) 港股与沪深 A 股日线：优先免代理直连源
        if venue in (HK, CN) and settings.public_asian_history and public_chain:
            return [*public_chain, *lp_chain]

        # 4) 核心美股（T0/T1/手动加载）：按用户偏好排序，满额或异常自动降级到公共源
        pref = settings.us_core_provider
        if pref == "eastmoney" and public_chain:
            return ["eastmoney", "tencent", *lp_chain]
        if pref == "tencent" and public_chain:
            return ["tencent", "eastmoney", *lp_chain]
        return [*lp_chain, *public_chain]

    def summary_status(
        self,
        allocations: list[Allocation],
        settings: HistorySettings,
        *,
        has_local_bars: dict[str, bool] | None = None,
        local_last_dates: dict[str, str | None] | None = None,
        quota_blocked: dict[str, str] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """供设置页展示的本月长桥历史额度、分层分布与数据源治理状态（零隐私字段）。"""
        now_dt = now or datetime.now(timezone.utc)
        month = self.month_key(now_dt)
        used = self.longport_used_symbols(now_dt)
        tiers = self.classify_allocations(
            allocations,
            settings,
            has_local_bars=has_local_bars,
            local_last_dates=local_last_dates,
            now=now_dt,
        )
        tier_counts = {"T0": 0, "T1": 0, "T2": 0, "T3": 0}
        for t in tiers.values():
            if t in tier_counts:
                tier_counts[t] += 1
        blocked_cnt = sum(1 for v in (quota_blocked or {}).values() if v == month)
        return {
            "version": HIST_VERSION,
            "month": month,
            "longport_used_count": len(used),
            "monthly_new_soft_limit": settings.monthly_new_soft_limit,
            "quota_blocked_count": blocked_cnt,
            "soft_limit_reached": len(used) >= settings.monthly_new_soft_limit,
            "tier_counts": tier_counts,
            "provider_counts": self.provider_distribution(),
            "tiered_budget_enabled": settings.tiered_budget_enabled,
            "public_fallback_enabled": settings.public_fallback_enabled,
        }


def last_bar_date_str(bars: list[dict[str, Any]], market: Market) -> str | None:
    """提取已确认日线序列末根 K 线的本地交易日 YYYY-MM-DD。"""
    if not bars:
        return None
    ts_raw = bars[-1].get("timestamp")
    if not ts_raw:
        return None
    try:
        dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
        return dt.astimezone(market.timezone).date().isoformat()
    except ValueError:
        return None


_CANONICAL_SPLIT_RATIOS: tuple[float, ...] = (
    1.0 / 2.0,
    1.0 / 3.0,
    1.0 / 4.0,
    1.0 / 5.0,
    1.0 / 7.0,
    1.0 / 10.0,
    1.0 / 20.0,
    2.0 / 3.0,
    3.0 / 2.0,
    2.0,
    3.0,
    4.0,
    5.0,
    10.0,
    20.0,
)


def detect_unadjusted_split_gaps(
    bars: list[dict[str, Any]] | pd.DataFrame | None,
    market: Market = US,
    *,
    open_tol: float = 0.04,
    close_tol: float = 0.06,
    max_intraday_move: float = 0.08,
    level_tol: float = 0.12,
) -> list[dict[str, Any]]:
    """检测已确认常规日线内部是否存在未复权的拆股/合股阶跃断点（如 2025-12-05 XLK/XLY/XLU/XLB ~50% 跳断）。

    仅在同时满足以下四项条件时判定为未复权拆股断点，绝不误判已连续复权序列（如 XLE）或单日暴跌事件：
    1. 隔夜开盘比 `open[i] / close[i-1]` 紧贴常见拆股/合股比（1/2, 1/3, ..., 2, 3, ...，相对误差 <= 4%）；
    2. 收盘比 `close[i] / close[i-1]` 同方向贴近该比例（<= 6%）；
    3. 当日盘中波幅 `|close[i] / open[i] - 1| <= 8%`（区分纯除权台阶与剧烈盘中崩盘）；
    4. 若前后各有 >= 3 根有效日线，前后 3 日收盘中位数比亦落在同一台阶区间（<= 12%），排除单日脏数据毛刺。
    """
    if bars is None:
        return []
    rows: list[tuple[str, float, float]] = []
    if isinstance(bars, pd.DataFrame):
        if bars.empty:
            return []
        reg = bars[bars["session"] == "regular"] if "session" in bars.columns else bars
        for _, r in reg.iterrows():
            try:
                ts_raw = r["timestamp"]
                dt = ts_raw.to_pydatetime() if hasattr(ts_raw, "to_pydatetime") else datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
                day_str = dt.astimezone(market.timezone).date().isoformat()
                op = float(r["open"])
                cl = float(r["close"])
            except Exception:
                continue
            if math.isfinite(op) and math.isfinite(cl) and op > 0 and cl > 0:
                rows.append((day_str, op, cl))
    else:
        for b in bars:
            if b.get("session", "regular") != "regular":
                continue
            ts_raw = b.get("timestamp") or b.get("time")
            if not ts_raw:
                continue
            try:
                dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
                day_str = dt.astimezone(market.timezone).date().isoformat()
                op = float(b["open"])
                cl = float(b["close"])
            except Exception:
                continue
            if math.isfinite(op) and math.isfinite(cl) and op > 0 and cl > 0:
                rows.append((day_str, op, cl))

    if len(rows) < 2:
        return []

    gaps: list[dict[str, Any]] = []
    n = len(rows)
    for i in range(1, n):
        _, _, prev_c = rows[i - 1]
        day_str, op, cl = rows[i]
        o_ratio = op / prev_c
        c_ratio = cl / prev_c
        if abs(cl / op - 1.0) > max_intraday_move:
            continue
        matched_ratio: float | None = None
        for r_target in _CANONICAL_SPLIT_RATIOS:
            if abs(o_ratio / r_target - 1.0) <= open_tol and abs(c_ratio / r_target - 1.0) <= close_tol:
                matched_ratio = r_target
                break
        if matched_ratio is None:
            continue
        # 若前后各有至少 3 根 K 线，校验中位数台阶持续性，排除单日异常毛刺
        if i >= 3 and (n - i) >= 3:
            pre_med = sorted(rows[j][2] for j in range(i - 3, i))[1]
            post_med = sorted(rows[j][2] for j in range(i, i + 3))[1]
            if pre_med <= 0 or abs((post_med / pre_med) / matched_ratio - 1.0) > level_tol:
                continue
        gaps.append(
            {
                "date": day_str,
                "index": i,
                "open_ratio": round(o_ratio, 4),
                "close_ratio": round(c_ratio, 4),
                "expected_ratio": round(matched_ratio, 4),
                "prev_close": round(prev_c, 4),
                "open": round(op, 4),
                "close": round(cl, 4),
            }
        )
    return gaps


__all__ = [
    "EASTMONEY_STATIC_US_SECID",
    "EastMoneyHistorySource",
    "HIST_VERSION",
    "HistoryBudgetManager",
    "ReadOnlyHistorySource",
    "TENCENT_STATIC_US_CODE",
    "TencentHistorySource",
    "detect_unadjusted_split_gaps",
    "filter_confirmed_daily_bars",
    "last_bar_date_str",
    "parse_eastmoney_klines",
    "parse_tencent_klines",
]
