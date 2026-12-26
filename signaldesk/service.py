from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import math
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from threading import RLock
from uuid import uuid4

from . import demo
from .backtest import (
    BACKTEST_DISCLAIMER,
    BACKTEST_VERSION,
    OVERLAY_SPECS,
    STRATEGY_CATALOG,
    _compute_period_metrics,
    _in_out_sample_diagnosis,
    compare_backtests,
    prepare_symbol_data,
    run_backtest,
    run_horizon_matrix,
)
from .broker_oauth import BrokerOAuth, OAuthError
from .calendar import NY, bar_end, calendar, latest_expected_end, session_for
from .computation import Scheduler, accepted_job, compute_thread, current, generation_for, scheduled
from .events import EventEngine
from .execution import (
    CUSTOM_FEE_FIELD_SPECS,
    DEFAULT_FEE_MODEL,
    DEFAULT_INITIAL_CAPITAL,
    DEFAULT_SHARE_ROUNDING,
    FEE_MODEL_LABELS,
    FEE_SCHEDULES,
    SHARE_ROUNDING_LABELS,
    SLIPPAGE_MODE_LABELS,
    execution_issue,
)
from .extended_hours import summarize_extended_hours
from .factor_eval import evaluate_factor_panel
from .factors import compute_academic_factors, compute_portfolio_correlation_risk
from .forecast import classify_unprofitable_profile, compute_forecast
from .history_sources import (
    EastMoneyHistorySource,
    HistoryBudgetManager,
    TencentHistorySource,
    detect_unadjusted_split_gaps,
    last_bar_date_str,
)
from .indicators import chart_rows, enrich, summarize
from .instruments import ASIAN_REFERENCE_NAMES, classify_instrument, compute_fund_metrics
from .macro import (
    MACRO_BENCHMARK_SYMBOLS,
    compute_macro_regime,
    demo_fred_bundle,
    fetch_fred_bundle,
)
from .markets import CN, HK, US, Market, market_for, normalize_symbol
from .models import (
    Allocation,
    BacktestCompareRequest,
    BacktestOverlayOptions,
    BacktestRequest,
    BacktestWorkbenchActionRequest,
    ComputeJobStartRequest,
    ExperimentCompareRequest,
    FactorAuditRequest,
    HorizonMatrixRequest,
    PythonCausalityCheckRequest,
    PythonScriptSaveRequest,
    PythonStrategyRunRequest,
    RuleSettings,
    Settings,
    StrategyPortfolio,
    StrategyPortfolioItem,
    utcnow,
)
from .notifications import NotificationDispatcher
from .providers import LongPortFeed, probe_fastest_broker_domain
from .research import (
    enrich_curve_with_fred,
    fetch_comex_gold,
    fetch_curve,
    gold_context,
    research_context,
)
from .script_runner import (
    delete_local_script,
    list_local_scripts,
    read_local_script,
    resolve_script_config_with_sources,
    resolve_script_source,
    run_python_horizon_matrix,
    run_python_strategy,
    save_local_script,
    terminate_active_workers,
    validate_python_script_ast,
)
from .security import Vault, default_strategies_directory, resolve_strategies_directory
from .storage import Store
from .wave_trend import compute_wave_trend
from .workbench import (
    EXECUTION,
    WorkbenchConflict,
    contract,
    schema_details,
    target_for,
    with_execution_config,
)

# History is limited independently of the SDK's general QuoteContext rate limiter.
HISTORY_REQUEST_INTERVAL = 0.55
ACCOUNT_ACTIVE_INTERVAL = 5 * 60
ACCOUNT_CLOSED_INTERVAL = 30 * 60
WATCHLIST_INTERVAL = 15 * 60
QUOTE_RETRY_INTERVAL = 5 * 60
HISTORY_RETRY_INTERVAL = 5 * 60
VALUATION_MAX_AGE = timedelta(days=3)
SYNC_INTERVAL = 15
BACKTEST_CACHE_WARN_MB = 512.0


class Monitor:
    def __init__(self, store: Store):
        self.store = store
        self.scheduler = Scheduler()
        self._cache_generation = store.get("simulation-generation", 0)
        self.vault = Vault(store.directory)
        self.oauth = BrokerOAuth(self.vault)
        self.settings = Settings.model_validate(store.get("settings", {}))
        self.ensure_strategies_directory()
        # 一次性平滑迁移旧默认规则权重（0.40/0.30/0.30 -> 0.45/0.40/0.15），用户自定义权重保留不动
        if not store.get("migration:fusion_2_weights"):
            cur_rules = self.settings.rules
            if (
                abs(cur_rules.trend_weight - 0.4) < 1e-6
                and abs(cur_rules.momentum_weight - 0.3) < 1e-6
                and abs(cur_rules.volume_weight - 0.3) < 1e-6
            ):
                self.settings.rules = RuleSettings()
                if store.get("settings") is not None:
                    store.set("settings", self.settings.model_dump())
            store.set("migration:fusion_2_weights", True)
        self.engine = EventEngine(store)
        self.notifications = NotificationDispatcher(store, self.vault, self.settings.qq)
        self.notifications.delivery_enabled = self.settings.mode == "live"
        self.notifications.pause_ordinary = self.settings.pause_ordinary
        self.frames = {}
        self.summaries = {}
        self.wave_trends = {}
        self.fund_metrics = {}
        self.academic_factors = {}
        self.forecast_cache = {}
        self.live_eval_cache = {}
        self.horizon_prepared_cache: dict[tuple, object] = {}
        self.horizon_result_cache: dict[str, dict] = {}
        self.backtest_result_cache: dict[str, dict] = {}
        self.python_result_cache: dict[str, dict] = {}
        self._cache_warn_cache: tuple[float, dict] | None = None
        self._script_worker_sem: asyncio.Semaphore | None = None
        self.workbench_revision = 0
        self.workbench_configs = {key: self._initial_workbench_state()["config"] for key in ("builtin", "scripts")}
        self.workbench_archive: dict = {}
        self.workbench_results: dict[tuple[str, str], tuple[str, int]] = {}
        self.workbench_pending: dict = {}
        self.workbench_latest = None
        self.workbench_failure = None
        self.workbench_notify: Callable = lambda: None
        self.workbench_instance = uuid4().hex
        self.workbench_state: dict[str, object] = self._initial_workbench_state()
        self.script_jobs: dict[str, dict] = {}
        self.pending_delivery: dict[str, dict] = {}
        self.script_job_tasks: dict[str, asyncio.Task] = {}
        self.frame_lock = RLock()
        self.quotes = {}
        self.feed = None
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=5000)
        self.tasks = []
        self.status = "starting"
        self.detail = "正在加载本机数据"
        self.last_sync = None
        self.last_probe = 0
        self.reconnect_at = 0
        self.failures = 0
        self.active_mode = self.settings.mode
        self.unsupported = []
        self.loop = None
        self.account_retry_at = 0.0
        self.watchlist_retry_at = 0.0
        self.subscription_retry_at = 0.0
        self.subscription_target: tuple[str, ...] = ()
        self.history_retry_at: dict[str, float] = {}
        self.history_quota = store.get("history-quota:live", {})
        self.history_budget = HistoryBudgetManager(store)
        self.public_history_sources = {
            "eastmoney": EastMoneyHistorySource(store),
            "tencent": TencentHistorySource(store),
        }
        self._history_fetch_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self.next_history_request = 0.0
        self.next_history_check = 0.0
        self.broker_sync_lock = asyncio.Lock()
        self.valuations = store.get("valuations:live", {})
        self.curve = store.get("treasury:live", {})
        self.demo_curve = {}
        self.gold = store.get("comex_gold:live", {})
        self.demo_gold = {}
        self.fred = store.get("macro-fred:live", {})
        self.demo_fred = {}
        self.macro_frames = {}
        self.macro_cache = None
        self.portfolio_risk_cache = None
        self.watchlist_groups = store.get("watchlist-groups:live", [])
        self.watchlist_unsupported = []
        self.watchlist_sync_error = ""
        self.last_watchlist_sync = store.get("watchlist-last-sync:live")
        self.broker_domain: str | None = None
        self.failed_domain: str | None = None
        self.quote_resync: set[str] = set()
        self.quote_retry_at: dict[str, float] = {}
        self.last_push: dict[tuple[str, str], float] = {}
        self.history_backfill_task: asyncio.Task | None = None
        self.broker_sync_task: asyncio.Task | None = None

    def portfolio(self, mode: str | None = None) -> list[Allocation]:
        mode = mode or self.settings.mode
        raw = self.store.get(f"portfolio:{mode}")
        if raw is None:
            raw = [a.model_dump() for a in demo.allocations()] if mode == "demo" else []
            self.store.set(f"portfolio:{mode}", raw)
        return [Allocation.model_validate(a) for a in raw]

    def save_allocation(self, incoming: Allocation):
        if (
            incoming.long_stop_price
            and incoming.long_target_price
            and incoming.long_stop_price >= incoming.long_target_price
        ):
            raise ValueError("长期计划失效价应低于目标价")
        current = {a.symbol: a for a in self.portfolio()}
        old = current.get(incoming.symbol)
        actual = old.broker_quantity if old else 0
        if incoming.long_quantity + incoming.short_quantity > actual + 1e-6:
            raise ValueError("分类数量不能超过券商持仓数量；观察股请保持数量为0")
        data = incoming.model_dump()
        data.update(
            currency=old.currency if old else None,
            broker_quantity=actual,
            available_quantity=old.available_quantity if old else 0,
            cost_price=old.cost_price if old else None,
            watch_only=actual == 0,
            favorite=(
                incoming.favorite
                if (old is None or "favorite" in incoming.model_fields_set)
                else old.favorite
            ),
            in_watchlist=old.in_watchlist if old else False,
            watchlist_groups=old.watchlist_groups if old else [],
            manual_watch=old.manual_watch if old else (actual == 0),
        )
        current[incoming.symbol] = Allocation.model_validate(data)
        self.store.set(f"portfolio:{self.settings.mode}", [a.model_dump() for a in current.values()])
        return current[incoming.symbol]

    def set_favorite(self, symbol: str, favorite: bool) -> Allocation:
        items = self.portfolio()
        target = None
        for item in items:
            if item.symbol == symbol:
                item.favorite = favorite
                target = item
                break
        if target is None:
            raise ValueError("股票不在当前监控列表")
        self.store.set(f"portfolio:{self.settings.mode}", [a.model_dump() for a in items])
        return target

    def update_settings(self, value: Settings):
        prev_history = self.settings.history
        self.settings = value
        self.store.set("settings", value.model_dump())
        self.notifications.qq.configure(value.qq)
        self.notifications.delivery_enabled = value.mode == "live"
        self.notifications.pause_ordinary = value.pause_ordinary
        self.last_probe = 0
        self.watchlist_retry_at = 0
        if value.history != prev_history:
            self.history_retry_at.clear()
            self.next_history_check = 0

    def _load_cached_macro_benchmarks(self, mode: str = "live"):
        """从独立 SQLite 分区加载宏观基准 ETF 日线，不触碰用户自选列表。"""
        now = utcnow()
        source = f"macro-{mode}"
        for sym in MACRO_BENCHMARK_SYMBOLS:
            bars = self.store.bars(source, sym, "day")
            if not bars:
                continue
            frame = enrich(bars, "day", now, self.settings.rules)
            self._mark_history_source(frame, source, sym)
            with self.frame_lock:
                self.macro_frames[(mode, sym)] = frame
        with self.frame_lock:
            self.macro_cache = None
            for key in [k for k in self.academic_factors if k[0] == mode]:
                self.academic_factors.pop(key, None)

    def _spy_frame(self, mode: str):
        """优先获取自选池或宏观基准分区中的 SPY 已确认日线序列。"""
        with self.frame_lock:
            return self._benchmark_frame(mode, "SPY.US")

    def _benchmark_frame(self, mode: str, symbol: str):
        macro_frame = self.macro_frames.get((mode, symbol))
        if macro_frame is not None and len(macro_frame) >= 200:
            return macro_frame
        frames = (macro_frame, self.frames.get((mode, symbol, "day")))
        return max(
            (frame for frame in frames if frame is not None and not frame.empty),
            key=lambda frame: (len(frame) >= 200, frame["timestamp"].iloc[-1], len(frame)),
            default=None,
        )

    def _seed_quote_from_frame(self, symbol: str, mode: str = "live"):
        """实盘启动在首次券商报价到达前，用本机已确认日线收盘预填参考价与昨收，避免满屏「待更新」。"""
        if (mode, symbol) in self.quotes:
            return
        with self.frame_lock:
            frame = self.frames.get((mode, symbol, "day"))
        if frame is None or frame.empty:
            return
        reg = frame[frame["session"] == "regular"] if "session" in frame.columns else frame
        if reg.empty:
            return
        last_row = reg.iloc[-1]
        try:
            close_last = float(last_row["close"])
            if not math.isfinite(close_last) or close_last <= 0:
                return
            ts = bar_end(last_row["timestamp"].to_pydatetime(), "day", market_for(symbol)).isoformat()
            prev_close = None
            if len(reg) >= 2:
                prev_val = float(reg.iloc[-2]["close"])
                if math.isfinite(prev_val) and prev_val > 0:
                    prev_close = prev_val
        except Exception:
            return
        self.quotes[(mode, symbol)] = {
            "last": close_last,
            "prev_close": prev_close,
            "timestamp": ts,
            "trade_status": "normal",
            "session": "regular",
            "seeded": True,
        }

    async def start(self, background: bool = True):
        self.loop = asyncio.get_running_loop()
        if self.settings.mode == "demo":
            await asyncio.to_thread(self.prepare_demo)
        else:
            self.status, self.detail = "unconfigured", "请在本机设置LongPort凭据；不会加载演示持仓到实盘"
            for item in self.portfolio():
                await asyncio.to_thread(self.rebuild, item.symbol, True)
                self._seed_quote_from_frame(item.symbol, "live")
            await asyncio.to_thread(self._load_cached_macro_benchmarks, "live")
        if background:
            self.tasks = [
                asyncio.create_task(self.run()),
                asyncio.create_task(self.notifications.run()),
                asyncio.create_task(self.refresh_macro()),
            ]

    def prepare_demo(self):
        now = utcnow()
        end = latest_expected_end(now, "day", "regular")
        self.demo_curve = demo.yield_curve(end)
        self.demo_gold = demo.comex_gold(end)
        self.demo_fred = demo_fred_bundle(now)
        # Seed the new demo examples once in existing demo portfolios; preserve local edits and deletions.
        if not self.store.get("demo-markets-seeded-v1"):
            existing = {a.symbol: a for a in self.portfolio("demo")}
            for example in demo.allocations():
                if market_for(example.symbol) != US:
                    existing.setdefault(example.symbol, example)
            self.store.set("portfolio:demo", [a.model_dump() for a in existing.values()])
            self.store.set("demo-markets-seeded-v1", True)
        for sym in MACRO_BENCHMARK_SYMBOLS:
            bm_bars = demo.make_benchmark_bars(sym, now)
            frame = enrich(bm_bars, "day", now, self.settings.rules)
            with self.frame_lock:
                self.macro_frames[("demo", sym)] = frame
        self.macro_cache = None
        for item in self.portfolio("demo"):
            if item.symbol not in {d[0] for d in demo.DEMO_NAMES}:
                continue
            bars = demo.make_bars(item.symbol, "day", now)
            self.store.put_bars("demo", item.symbol, "day", bars)
            venue = market_for(item.symbol)
            regular = enrich(bars, "day", now, self.settings.rules, venue)
            self._mark_history_source(regular, "demo", item.symbol)
            with self.frame_lock:
                self.frames[("demo", item.symbol, "day")] = regular
            if not regular.empty:
                row = regular.iloc[-1]
                reg_end = bar_end(row["timestamp"].to_pydatetime(), "day", venue)
                reg_close = float(row["close"])
                demo_ext = demo.demo_extended_quote(item.symbol, reg_close, reg_end, now)
                quote_entry = {
                    "last": reg_close,
                    "prev_close": float(regular.iloc[-2]["close"]),
                    "timestamp": reg_end.isoformat(),
                    "spread_ratio": 0.0005,
                    "trade_status": "normal",
                    "session": "regular",
                }
                if demo_ext:
                    quote_entry["extended"] = demo_ext
                self.quotes[("demo", item.symbol)] = quote_entry
            # Replay actual factor crossings from synthetic history; no fabricated signal cards.
            key = f"daily-demo-seeded:{item.symbol}:{now.date()}"
            if not self.store.get(key):
                for sleeve in item.sleeves():
                    if sleeve != "long":
                        continue
                    tf = "day"
                    frame = regular
                    self.store.set(f"state:demo:{item.symbol}:{sleeve}:{tf}:regular", None)
                    indexes = frame.index[frame["session"] == "regular"][-45:]
                    for ix in indexes:
                        end = bar_end(frame.loc[ix, "timestamp"].to_pydatetime(), tf, venue)
                        summary = summarize(
                            frame.loc[:ix],
                            tf,
                            "regular",
                            end,
                            self.settings.rules,
                            self.quotes.get(("demo", item.symbol)),
                            demo=True,
                            market=venue,
                        )
                        self.engine.fusion(
                            item.symbol, sleeve, summary, self.settings.rules, "demo", historical=True
                        )
                self.store.set(key, True)
            # Establish current state for future live-like updates, with no historical notifications.
            self.rebuild(item.symbol, initial=True, mode="demo")
        self.status, self.detail = "demo", "合成行情与示例持仓 · 不代表真实市场 · 不自动对外发送"

    def rebuild(self, symbol: str, initial=False, catchup=False, mode=None) -> list[dict]:
        mode, settings, now = mode or self.settings.mode, self.settings, utcnow()
        quote = self.quotes.get((mode, symbol), {})
        bars = self.store.bars(mode, symbol, "day")
        venue = market_for(symbol)
        frame = enrich(bars, "day", now, settings.rules, venue)
        self._mark_history_source(frame, mode, symbol)
        summary = summarize(frame, "day", "regular", now, settings.rules, demo=mode == "demo", market=venue)
        wave_trend = compute_wave_trend(frame, summary, venue)
        fund_metrics = compute_fund_metrics(frame, summary)
        frame_sig = (id(frame), summary.get("as_of"), summary.get("rule_version"))
        with self.frame_lock:
            self.frames[(mode, symbol, "day")] = frame
            self.summaries[(mode, symbol, "day", "regular")] = summary
            self.wave_trends[(mode, symbol)] = (frame_sig, wave_trend)
            self.fund_metrics[(mode, symbol)] = (frame_sig, fund_metrics)
            self.academic_factors.pop((mode, symbol), None)
            if symbol == "SPY.US":
                for key in [k for k in self.academic_factors if k[0] == mode]:
                    self.academic_factors.pop(key, None)
            self.forecast_cache.pop((mode, symbol), None)
            self.live_eval_cache.pop((mode, symbol), None)
            self.horizon_prepared_cache = {
                k: v for k, v in self.horizon_prepared_cache.items() if not (k[0] == mode and k[1] == symbol)
            }
            self.horizon_result_cache.clear()
            if symbol in MACRO_BENCHMARK_SYMBOLS:
                self.macro_cache = None
        allocation = next((a for a in self.portfolio(mode) if a.symbol == symbol), None)
        if (
            not allocation
            or not allocation.reconciled
            or "long" not in allocation.sleeves()
            or quote.get("trade_status", "normal").lower()
            not in {"normal", "normaltrade", "normal_trade", ""}
        ):
            return []
        historical = bool(
            catchup
            and summary.get("as_of")
            and now.timestamp() - datetime.fromisoformat(summary["as_of"]).timestamp() > 120
        )
        event = self.engine.fusion(
            symbol, "long", summary, settings.rules, mode, initial=initial, historical=historical
        )
        return [event] if event else []

    def macro_regime(self) -> dict:
        """合成当前模式下的六分项宏观水位与市场大势四象限（带分钟级签名缓存）。"""
        mode = self.settings.mode
        now = utcnow()
        fred = self.demo_fred if mode == "demo" else self.fred
        curve = self.demo_curve if mode == "demo" else self.curve
        bm_frames = {}
        bm_sigs = []
        with self.frame_lock:
            for sym in MACRO_BENCHMARK_SYMBOLS:
                frame = self._benchmark_frame(mode, sym)
                if frame is not None and not frame.empty:
                    bm_frames[sym] = frame
                    bm_sigs.append((sym, id(frame), len(frame)))
                else:
                    bm_sigs.append((sym, 0, 0))
            cached = self.macro_cache

        ny_minute = now.astimezone(NY).strftime("%Y-%m-%d %H:%M")
        sig = (
            mode,
            ny_minute,
            (fred or {}).get("fetched_at"),
            (fred or {}).get("ok_count"),
            (fred or {}).get("refresh_failed"),
            (curve or {}).get("as_of"),
            (curve or {}).get("three_month"),
            (curve or {}).get("ten_year"),
            (curve or {}).get("refresh_failed"),
            tuple(bm_sigs),
        )
        if cached is not None and cached[0] == sig:
            return cached[1]
        result = compute_macro_regime(fred, curve, bm_frames, now, demo=mode == "demo")
        with self.frame_lock:
            self.macro_cache = (sig, result)
        return result

    def stock(
        self,
        allocation: Allocation,
        macro: dict | None = None,
        *,
        tiers: dict[str, str] | None = None,
    ) -> dict:
        mode = self.settings.mode
        quote = dict(self.quotes.get((mode, allocation.symbol), {}))
        with self.frame_lock:
            frame = self.frames.get((mode, allocation.symbol, "day"))
            summaries = {
                f"{tf}:{session}": dict(summary)
                for (source, symbol, tf, session), summary in self.summaries.items()
                if source == mode and symbol == allocation.symbol
            }
            cached_wt = self.wave_trends.get((mode, allocation.symbol))
            cached_fm = self.fund_metrics.get((mode, allocation.symbol))
            cached_fc = self.forecast_cache.get((mode, allocation.symbol))
        if str(quote.get("trade_status", "normal")).lower() not in {
            "normal",
            "normaltrade",
            "normal_trade",
            "",
        }:
            for value in summaries.values():
                value.update(
                    valid=False,
                    confirmed_price_available=False,
                    score=None,
                    state="unavailable",
                    opportunity_allowed=False,
                    contributions={},
                    contribution_changes={},
                )
                value["risks"] = ["停牌或交易状态受限"] + [
                    r for r in value.get("risks", []) if r != "停牌或交易状态受限"
                ]
        now = utcnow()
        venue = market_for(allocation.symbol)
        market = session_for(now, venue)
        expected = latest_expected_end(now, "day", "regular", venue) if mode == "live" else None
        primary = "day:regular"
        day = summaries.get(primary)
        if mode == "live" and day and day.get("confirmed_price_available") and day.get("as_of"):
            if expected is None or datetime.fromisoformat(day["as_of"]) < expected:
                day.update(
                    valid=False,
                    confirmed_price_available=False,
                    state="unavailable",
                    score=None,
                    opportunity_allowed=False,
                    contributions={},
                    contribution_changes={},
                )
                day["risks"] = ["行情过期：最近应完成K线缺失", *day.get("risks", [])]
        default_summary = {
            "timeframe": "day",
            "session": "regular",
            "valid": False,
            "confirmed_price_available": False,
            "score": None,
            "dimensions": {},
            "indicators": {},
            "risks": ["等待有效日线"],
            "state": "unavailable",
            "as_of": None,
            "rule_version": "",
            "opportunity_allowed": False,
            "evidence": [],
        }
        summary = {**default_summary, **summaries.get(primary, {})}
        summary["risks"] = list(summary.get("risks") or [])
        with self.frame_lock:
            quota_month = self.history_quota.get(allocation.symbol)
        if (mode == "live" and not summary.get("confirmed_price_available")
                and quota_month == now.astimezone(HK.timezone).strftime("%Y-%m")):
            summary["risks"].insert(0, "长桥本月历史 K 线标的额度已满")
        quote_stale = False
        if mode == "live":
            try:
                stamp = datetime.fromisoformat(quote["timestamp"])
                reference = now if market["session"] == "regular" else expected
                if market["session"] == "break":
                    reference = datetime.fromisoformat(market["break_start"])
                elif market["session"] == "closing_auction":
                    reference = datetime.fromisoformat(market["regular_close"])
                elif market["session"] == "closed" and expected is not None:
                    # Securities without an auction can have their final print at continuous close.
                    reference = expected - venue.closing_auction
                quote_stale = stamp > now or reference is None or (reference - stamp).total_seconds() > 120
            except (ValueError, KeyError, TypeError):
                quote_stale = True
        quote["stale"] = quote_stale
        if quote_stale and "报价过期或尚未确认" not in summary["risks"]:
            summary["risks"] = ["报价过期或尚未确认"] + summary["risks"]
        last = quote.get("last")
        qty = allocation.broker_quantity
        stop, target = allocation.long_levels()
        cached = self.valuations.get(allocation.symbol, {}) if mode == "live" else {}
        name = cached.get("name_cn") or ASIAN_REFERENCE_NAMES.get(allocation.symbol) or allocation.name
        instrument = classify_instrument(
            allocation.symbol, name, board=cached.get("board", ""), name_en=cached.get("name_en", ""),
        )
        is_fund = instrument["is_fund"]
        company_valuation = instrument["company_valuation_applicable"]
        valuation = {k: v for k, v in cached.items() if k not in {"name_cn", "name_en", "board", "currency"}}
        if not company_valuation:
            for key in ("pe_ttm", "pb"):
                valuation.pop(key, None)
        currency = cached.get("currency") or allocation.currency
        if not currency:
            currency = {US: "USD", CN: "CNY", HK: "HKD" if mode == "demo" else None}[venue]
        account = self.store.get(f"account:{mode}", {})
        net = account.get("net_assets") if currency == "USD" else account.get("net_assets_by_currency", {}).get(currency)
        if mode == "demo" and currency == "USD":
            net = 50_000
        curve = self.curve if mode == "live" else self.demo_curve
        if mode == "demo" and summary.get("as_of") and company_valuation:
            index = next((i for i, d in enumerate(demo.DEMO_NAMES) if d[0] == allocation.symbol), None)
            if index is not None:
                valuation = {
                    "pe_ttm": 19.0 + index * 3,
                    "pb": 3.5 + index,
                    "dividend_yield_pct": index / 3,
                    "turnover_rate_pct": round(1.2 + index * 0.4, 2),
                    "market_cap": float(max(80, 800 - index * 80) * 1_000_000_000),
                    "fetched_at": summary["as_of"],
                }
        macro_data = {}
        if venue == US:
            macro_data = macro if macro is not None else self.macro_regime()
        else:
            curve = {}
        real_rate = macro_data.get("real_rate") or {}
        research = research_context(
            valuation,
            curve,
            now,
            mode == "demo",
            real_ten_year=real_rate.get("ten_year_real"),
            real_rate_fresh=real_rate.get("fresh"),
        )
        close = summary.get("close")
        if not allocation.reconciled:
            review = "核对持仓分类"
        elif "long" not in allocation.sleeves():
            review = "未纳入长期计划"
        elif not summary.get("confirmed_price_available") or close is None:
            review = "等待有效日线"
        elif stop is not None and close <= stop:
            review = "复核计划失效价"
        elif target is not None and close >= target:
            review = "复核计划目标价"
        elif (
            company_valuation
            and research["valuation"]["fresh"]
            and valuation.get("pe_ttm") is not None
            and valuation["pe_ttm"] <= 0
        ):
            review = "复核盈利情况"
        elif venue == US and company_valuation and research["yield_gap_pp"] is None:
            review = "补齐估值或利率依据"
        else:
            review = "按计划观察" if allocation.watch_only else "例行持仓复核"
        long_plan = {
            "status": review,
            "stop": stop,
            "target": target,
            "basis": "regular_daily_close",
            "close": close,
            "as_of": summary.get("as_of"),
            "watch_only": allocation.watch_only,
            "stop_distance_percent": ((close / stop - 1) * 100) if close and stop else None,
            "target_distance_percent": ((close / target - 1) * 100) if close and target else None,
        }

        frame_sig = (id(frame), summary.get("as_of"), summary.get("rule_version"))
        if cached_wt is not None and cached_wt[0] == frame_sig:
            wave_trend = cached_wt[1]
        else:
            wave_trend = compute_wave_trend(frame, summary, venue)
            with self.frame_lock:
                self.wave_trends[(mode, allocation.symbol)] = (frame_sig, wave_trend)

        if cached_fm is not None and cached_fm[0] == frame_sig:
            fund_metrics = cached_fm[1]
        else:
            fund_metrics = compute_fund_metrics(frame, summary)
            with self.frame_lock:
                self.fund_metrics[(mode, allocation.symbol)] = (frame_sig, fund_metrics)

        spy_frame = self._spy_frame(mode) if venue == US else None
        factor_sig = (
            frame_sig,
            id(spy_frame) if spy_frame is not None else 0,
            len(spy_frame) if spy_frame is not None else 0,
            is_fund,
            bool(instrument.get("is_leveraged")),
            valuation.get("turnover_rate_pct"),
            valuation.get("market_cap"),
            currency,
        )
        with self.frame_lock:
            cached_af = self.academic_factors.get((mode, allocation.symbol))
        if cached_af is not None and cached_af[0] == factor_sig:
            factors = cached_af[1]
        else:
            factors = compute_academic_factors(
                frame,
                spy_frame=spy_frame,
                usd_turnover=currency == "USD",
                valuation=valuation,
                is_fund=is_fund,
                is_leveraged=bool(instrument.get("is_leveraged")),
            )
            with self.frame_lock:
                self.academic_factors[(mode, allocation.symbol)] = (factor_sig, factors)

        self._append_academic_risks(summary, factors, is_fund=is_fund)

        macro_red = (macro_data.get("risk_gauge") or {}).get("red_count")
        wt_trend = (wave_trend or {}).get("trend") or {}
        forecast_sig = (
            frame_sig,
            factor_sig,
            macro_red,
            wt_trend.get("direction"),
            wt_trend.get("breakout_level"),
            wt_trend.get("invalidation_level"),
            summary.get("valid"),
            summary.get("confirmed_price_available"),
            summary.get("score"),
            summary.get("state"),
            tuple(summary.get("risks") or ()),
            close,
            stop,
            target,
            instrument.get("asset_type"),
            instrument.get("is_inverse"),
            research["valuation"].get("fresh"),
            research["valuation"].get("pe_ttm"),
            research["valuation"].get("pb"),
            research["valuation"].get("market_cap"),
            research["valuation"].get("dividend_yield_pct"),
            research["curve"].get("fresh"),
            research["curve"].get("as_of"),
            research["curve"].get("ten_year"),
            research["curve"].get("ten_change_bp"),
            research.get("yield_gap_pp"),
            research.get("real_yield_gap_pp"),
            ((macro_data or {}).get("cross_asset") or {}).get("shock", {}).get("code"),
            self.settings.rules.allow_unprofitable_growth_buy,
        )
        if cached_fc is not None and cached_fc[0] == forecast_sig:
            forecast = cached_fc[1]
        else:
            forecast = compute_forecast(
                frame,
                summary,
                research,
                long_plan,
                instrument=instrument,
                fund_metrics=fund_metrics,
                factors=factors,
                wave_trend=wave_trend,
                macro=macro_data,
                allow_unprofitable_growth_buy=self.settings.rules.allow_unprofitable_growth_buy,
            )
            with self.frame_lock:
                self.forecast_cache[(mode, allocation.symbol)] = (forecast_sig, forecast)

        verdict = self._build_verdict(
            allocation,
            summary,
            research,
            long_plan,
            instrument=instrument,
            fund_metrics=fund_metrics,
            factors=factors,
            forecast=forecast,
        )
        extended_hours = summarize_extended_hours(
            quote if venue == US else {},
            market,
            long_plan,
            wave_trend,
            forecast,
            now,
            demo=mode == "demo",
            factors=factors,
        )
        result = {
            **allocation.model_dump(),
            "name": name,
            "market": {k: market[k] for k in ("code", "name", "timezone", "session", "label", "early_close")},
            "currency": currency,
            "sleeves": allocation.sleeves(),
            "reconciled": allocation.reconciled,
            "instrument": instrument,
            "fund_metrics": fund_metrics,
            "academic_factors": factors,
            "quote": quote,
            "extended_hours": extended_hours,
            "summaries": summaries,
            "primary_key": primary,
            "primary": summary,
            "research": research,
            "long_plan": long_plan,
            "verdict": verdict,
            "forecast": forecast,
            "wave_trend": wave_trend,
            "weight_percent": (qty * last / net * 100) if last and net else None,
            "pnl_percent": ((last / allocation.cost_price - 1) * 100)
            if last and allocation.cost_price
            else None,
            "distance_to_stop_percent": ((last / allocation.stop_price - 1) * 100)
            if last and allocation.stop_price
            else None,
            "change_percent": ((last / quote["prev_close"] - 1) * 100)
            if last and quote.get("prev_close")
            else None,
            "history_meta": self._history_meta_for(
                allocation,
                frame,
                mode,
                now,
                confirmed_fresh=bool(summary.get("confirmed_price_available")),
                tiers=tiers,
            ),
        }
        return result

    @staticmethod
    def _frame_last_date(frame, symbol: str) -> str | None:
        if frame is None or frame.empty:
            return None
        try:
            ts = frame["timestamp"].iloc[-1]
            dt = ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else datetime.fromisoformat(str(ts))
            return dt.astimezone(market_for(symbol).timezone).date().isoformat()
        except Exception:
            return None

    def _live_tier_map(
        self,
        now: datetime,
        allocs: list[Allocation] | None = None,
        mode: str = "live",
    ) -> tuple[dict[str, str], dict[str, bool], dict[str, str | None]]:
        items = allocs if allocs is not None else self.portfolio(mode)
        local_map: dict[str, bool] = {}
        local_last_dates: dict[str, str | None] = {}
        with self.frame_lock:
            for a in items:
                f = self.frames.get((mode, a.symbol, "day"))
                has_f = f is not None and not f.empty
                local_map[a.symbol] = has_f
                if has_f:
                    local_last_dates[a.symbol] = self._frame_last_date(f, a.symbol)
        tiers = self.history_budget.classify_allocations(
            items,
            self.settings.history,
            has_local_bars=local_map,
            local_last_dates=local_last_dates,
            now=now,
        )
        return tiers, local_map, local_last_dates

    def _history_meta_for(
        self,
        allocation: Allocation,
        frame,
        mode: str,
        now: datetime,
        *,
        confirmed_fresh: bool = True,
        tiers: dict[str, str] | None = None,
    ) -> dict:
        """生成零隐私的历史 K 线分层与来源元数据，供前端展示 T2 懒加载 / T3 跨月冻结提示。"""
        if mode != "live":
            return {
                "tier": "T0",
                "provider": "demo",
                "last_bar_date": None,
                "stale_frozen": False,
                "lazy_pending": False,
            }
        has_bars = frame is not None and not frame.empty
        if tiers is None:
            tiers, _, _ = self._live_tier_map(now)
        tier = tiers.get(allocation.symbol, "T2")
        prov_rec = self.history_budget.provider_record("live", allocation.symbol) or {}
        last_date = self._frame_last_date(frame, allocation.symbol) or prov_rec.get("last_bar_date") or None
        # T3 跨月冻结，或 T2 标的虽有旧缓存但缺失最新应收盘日线，均保留「点击更新」入口防卡死
        stale_frozen = has_bars and (tier == "T3" or (tier == "T2" and not confirmed_fresh))
        return {
            "tier": tier,
            "provider": str(prov_rec.get("provider") or ("longport" if has_bars else "")),
            "last_bar_date": last_date,
            "stale_frozen": stale_frozen,
            "lazy_pending": tier in {"T2", "T3"} and not has_bars,
        }

    @staticmethod
    def _append_academic_risks(summary: dict, factors: dict | None, is_fund: bool) -> None:
        """将高确定性实证尾部与流动性风险补充到 summary['risks']（不重复追加）。"""
        if not factors or not factors.get("available"):
            return
        extra_risks: list[str] = []
        if not is_fund and factors.get("lottery_overheated"):
            max5 = factors.get("max5_21d_pct")
            extra_risks.append(
                f"近月单日急涨过热（MAX5 {max5:.1f}%）"
                if max5 is not None
                else "近月单日急涨过热（MAX5 偏高）"
            )
        downside_beta = factors.get("downside_beta")
        if not is_fund and downside_beta is not None and downside_beta >= 1.5:
            extra_risks.append(f"大盘下跌敏感度高（下行Beta {downside_beta:.2f}）")
        if factors.get("vol_regime_shift"):
            accel = factors.get("vol_accel_ratio")
            extra_risks.append(
                f"短期波动跃升切换（HV10/HV60 {accel:.2f}x）"
                if accel is not None
                else "短期波动状态切换（HV10/HV60 偏高）"
            )
        if factors.get("illiquid_flag"):
            extra_risks.append("流动性偏弱（冲击成本偏高）")
        risks = summary.setdefault("risks", [])
        for item in extra_risks:
            if item not in risks:
                risks.append(item)

    @staticmethod
    def _build_verdict(
        allocation: Allocation,
        summary: dict,
        research: dict,
        long_plan: dict,
        instrument: dict | None = None,
        fund_metrics: dict | None = None,
        factors: dict | None = None,
        forecast: dict | None = None,
    ) -> dict:
        close = long_plan.get("close")
        stop = long_plan.get("stop")
        target = long_plan.get("target")
        stop_dist = long_plan.get("stop_distance_percent")
        target_dist = long_plan.get("target_distance_percent")
        confirmed = bool(summary.get("confirmed_price_available")) and close is not None
        valid = bool(summary.get("valid"))
        score = summary.get("score")
        state = summary.get("state", "unavailable")
        risks = list(summary.get("risks") or [])
        indicators = summary.get("indicators") or {}
        val = research.get("valuation") or {}
        pe = val.get("pe_ttm")
        val_fresh = bool(val.get("fresh"))
        ey = research.get("earnings_yield_pct")
        gap = research.get("yield_gap_pp")
        held = allocation.broker_quantity > 0
        watch_only = allocation.watch_only
        in_long = "long" in allocation.sleeves()

        inst = instrument or classify_instrument(allocation.symbol, allocation.name)
        is_fund = bool(inst.get("is_fund"))
        company_valuation = inst.get("company_valuation_applicable", not is_fund)
        is_leveraged = bool(inst.get("is_leveraged"))
        is_inverse = bool(inst.get("is_inverse"))
        type_label = inst.get("type_label", "个股")
        fm = fund_metrics or {}
        dd_high = fm.get("drawdown_from_high_pct")
        pos_52w = fm.get("range_position_pct")
        hv60 = fm.get("hv60_pct")

        # Plan pillar
        if stop is not None and target is not None and close is not None:
            if close <= stop:
                plan_status, plan_tone = "已破失效价", "danger"
            elif close >= target:
                plan_status, plan_tone = "已达目标价", "warning"
            else:
                plan_status, plan_tone = "区间内运行", "positive"
            plan_detail = (
                f"失效 {stop:.2f}（{stop_dist:+.1f}%）· 目标 {target:.2f}（{target_dist:+.1f}%）"
            )
        elif stop is not None:
            if close is not None and close <= stop:
                plan_status, plan_tone = "已破失效价", "danger"
            else:
                plan_status, plan_tone = "已设失效价", "neutral"
            dist = f"（{stop_dist:+.1f}%）" if stop_dist is not None else ""
            plan_detail = f"失效 {stop:.2f}{dist} · 建议补充目标价"
        elif target is not None:
            if close is not None and close >= target:
                plan_status, plan_tone = "已达目标价", "warning"
            else:
                plan_status, plan_tone = "已设目标价", "neutral"
            dist = f"（{target_dist:+.1f}%）" if target_dist is not None else ""
            plan_detail = f"目标 {target:.2f}{dist} · 建议补充失效价"
        else:
            plan_status, plan_tone = "未设计划价", "muted"
            plan_detail = "点击「编辑计划」设置失效价与目标价"

        loss_profile = (
            ((forecast or {}).get("rating") or {}).get("loss_profile")
            or (classify_unprofitable_profile(summary, val, factors) if company_valuation else None)
        )
        # Second pillar: 个股看估值利率，ETF/基金看回撤分位与波动率
        if is_fund:
            second_label = "杠杆波动" if is_leveraged else "回撤波动"
            if dd_high is not None and pos_52w is not None:
                if is_inverse:
                    val_status, val_tone = f"{type_label}", "warning"
                    vol_part = f"年化波动 {hv60:.1f}%" if hv60 is not None else f"年内分位 {pos_52w:.0f}%"
                    val_detail = f"短线对冲 · {vol_part} · 日度损耗"
                elif is_leveraged:
                    val_status = f"回撤 {dd_high:+.1f}%"
                    val_tone = "warning" if (hv60 is not None and hv60 >= 55) or dd_high <= -25 else "neutral"
                    vol_part = f" · 年化波动 {hv60:.1f}%" if hv60 is not None else ""
                    val_detail = f"{type_label} · 年内分位 {pos_52w:.0f}%{vol_part}"
                else:
                    val_status = f"回撤 {dd_high:+.1f}%"
                    val_tone = (
                        "positive"
                        if 25 <= pos_52w <= 75 and dd_high >= -18
                        else ("warning" if pos_52w >= 92 or dd_high <= -25 else "neutral")
                    )
                    vol_part = f" · 年化波动 {hv60:.1f}%" if hv60 is not None else ""
                    val_detail = f"年内分位 {pos_52w:.0f}%{vol_part}"
            else:
                val_status = type_label
                val_tone = "warning" if is_leveraged else "muted"
                val_detail = "有效日线不足60日，等待补齐区间回撤与波动率"
        elif not company_valuation:
            second_label, val_status, val_tone = "证券类型", type_label, "muted"
            val_detail = inst.get("risk_notice") or "等待券商资料确认证券类型"
        else:
            second_label = "估值利率"
            if not val_fresh:
                val_status = "估值待更新"
                val_tone = "muted"
                val_detail = f"最近 PE {pe:.1f}x（超过4天未更新）" if pe is not None else "暂无有效券商估值"
            elif loss_profile is not None:
                if loss_profile["tier"] == "growth_observing":
                    second_label = "未盈利替代"
                    val_status, val_tone = "未盈利·观察", "warning"
                    val_detail = str(loss_profile["detail"])
                else:
                    val_status, val_tone = "盈利为负", "danger"
                    val_detail = f"PE {pe:.1f}x · 需复核亏损与现金流"
            elif gap is not None and pe is not None and ey is not None:
                val_tone = "positive" if gap >= 1.0 else ("warning" if gap < -1.0 else "neutral")
                val_status = f"利差 {gap:+.2f}pp"
                val_detail = f"PE {pe:.1f}x · 盈利收益率 {ey:.2f}%"
            elif pe is not None:
                val_status, val_tone = f"PE {pe:.1f}x", "neutral"
                val_detail = "等待完整美债利率以计算股债利差" if market_for(allocation.symbol) == US else "按本地市场估值观察"
            else:
                val_status, val_tone = "估值缺失", "muted"
                val_detail = "等待券商更新滚动市盈率"

        # Technical pillar
        if not valid or score is None:
            tech_status, tech_tone = "数据待确认", "muted"
            tech_detail = risks[0] if risks else "日线预热或收盘尚未确认"
        else:
            tech_status = {"strong": "结构偏强", "weak": "结构偏弱", "neutral": "结构中性"}.get(
                state, "待确认"
            )
            tech_tone = (
                "positive"
                if state == "strong" and not risks
                else ("warning" if state == "weak" or risks else "neutral")
            )
            risk_note = f"{len(risks)} 项风险" if risks else "无额外风险"
            tech_detail = f"{score:.1f} 分 · {risk_note}"

        pillars = [
            {"key": "plan", "label": "计划价位", "status": plan_status, "tone": plan_tone, "detail": plan_detail},
            {"key": "valuation", "label": second_label, "status": val_status, "tone": val_tone, "detail": val_detail},
            {"key": "technical", "label": "日线结构", "status": tech_status, "tone": tech_tone, "detail": tech_detail},
        ]

        # Plain-language dimension notes
        ma200 = indicators.get("ma200")
        ema20 = indicators.get("ema20")
        ema50 = indicators.get("ema50")
        price_noun = "净值/价格" if is_fund else "股价"
        if close is not None and ma200 is not None and ema20 is not None and ema50 is not None:
            if close >= ma200 and ema20 >= ema50:
                trend_note = f"收盘高于200日线（{ma200:.2f}），EMA20强于EMA50，中长期趋势完整"
            elif close >= ma200:
                trend_note = f"收盘高于200日线（{ma200:.2f}），但EMA20弱于EMA50，短期偏整理"
            elif ema20 >= ema50:
                trend_note = f"{price_noun}仍在200日线（{ma200:.2f}）下方，EMA20上穿呈修复态势"
            else:
                trend_note = f"{price_noun}位于200日线（{ma200:.2f}）下方且均线空头排列，趋势偏弱"
        else:
            trend_note = "日线样本不足200根，暂无法评估200日长期均线"

        rsi = indicators.get("rsi")
        macd_hist = indicators.get("macd_hist")
        if rsi is not None and macd_hist is not None:
            rsi_zone = (
                "超买警戒区"
                if rsi >= 70
                else "偏强区"
                if rsi >= 55
                else "超卖弱势区"
                if rsi <= 30
                else "偏弱区"
                if rsi <= 45
                else "中性区间"
            )
            macd_desc = "MACD柱为正，多头动能占优" if macd_hist >= 0 else "MACD柱为负，动能偏弱"
            momentum_note = f"RSI14 为 {rsi:.1f}（{rsi_zone}），{macd_desc}"
        else:
            momentum_note = "动量指标窗口尚未就绪"

        rvol = indicators.get("rvol")
        ret1 = indicators.get("return_1")
        if rvol is not None and ret1 is not None:
            vol_desc = (
                "显著放量"
                if rvol >= 1.5
                else "温和放量"
                if rvol >= 1.1
                else "明显缩量"
                if rvol <= 0.7
                else "量能平稳"
            )
            dir_desc = f"收涨 {ret1:+.2%}" if ret1 >= 0 else f"收跌 {ret1:+.2%}"
            volume_note = f"成交量为20日均量的 {rvol:.2f} 倍（{vol_desc}），当日{dir_desc}"
        else:
            volume_note = "成交量基准窗口尚未就绪"

        dimension_notes = {
            "trend": trend_note,
            "momentum": momentum_note,
            "volume_score": volume_note,
        }

        if is_fund:
            parts = [type_label]
            if dd_high is not None:
                parts.append(f"距52周高点 {dd_high:+.1f}%")
            if hv60 is not None:
                parts.append(f"年化波动 {hv60:.1f}%")
            val_brief = "，".join(parts)
        else:
            pe_text = f"PE {pe:.1f}x" if pe is not None else "估值待补"
            gap_text = f"股债利差 {gap:+.2f}pp" if gap is not None else ""
            val_brief = f"{pe_text}，{gap_text}" if gap_text else pe_text

        # Deterministic verdict priority 0..9 (plain-language labels + meaning tooltips)
        if in_long and stop is not None and confirmed and close <= stop:
            action, tone, priority = "跌破止损", "danger", 0
            action_meaning = "最新收盘已跌破您设定的止损/失效价，建议立即复核是否止损或减仓"
            headline = f"收盘价 {close:.2f} 已跌破计划失效价 {stop:.2f}（{stop_dist:+.1f}%），需立即复核持有逻辑。"
            next_step = (
                f"核对宏观利率与追踪赛道趋势是否走坏；若后续收盘仍未能收回 {stop:.2f} 上方，按计划评估止损或减仓。"
                if is_fund
                else f"核对基本面是否恶化；若后续收盘仍未能收回 {stop:.2f} 上方，按长期计划评估止损或减仓。"
            )
        elif in_long and target is not None and confirmed and close >= target:
            action, tone, priority = "触及目标", "warning", 1
            action_meaning = "最新收盘已达到或超过您设定的目标价，可评估分批止盈或上移目标"
            headline = f"收盘价 {close:.2f} 已达到计划目标价 {target:.2f}（{target_dist:+.1f}%），当前 {val_brief}。"
            next_step = "评估是否分批兑现收益；若继续看好趋势延续，可在「编辑计划」上移目标价与保护线。"
        elif not allocation.reconciled:
            action, tone, priority = "仓位待核", "warning", 2
            action_meaning = "券商实际持仓股数与本地分配的长期/其他股数合计不一致"
            headline = f"券商持仓 {allocation.broker_quantity:g} 股与本地长期/其他分配合计不一致，暂不出具仓位判断。"
            next_step = "点击「编辑计划」调整长期底仓股数，使合计等于券商持仓。"
        elif not in_long:
            action, tone, priority = "未入长期", "muted", 9
            action_meaning = "该持仓尚未划入长期底仓计划，仅保留持仓股数核对"
            headline = "该持仓未划入长期底仓计划，仅保留数量核对。"
            next_step = "如需纳入长期跟踪，请在「编辑计划」中为其分配长期数量。"
        elif not company_valuation and not is_fund:
            action, tone, priority = "行情观察", "neutral", 8
            action_meaning = type_label
            headline = inst.get("risk_notice") or "证券类型待确认，可查看行情与技术指标。"
            next_step = ""
        elif company_valuation and loss_profile is not None:
            if loss_profile["tier"] == "growth_observing":
                action, tone, priority = "未盈利·观察", "warning", 5
                action_meaning = (
                    "公司尚未盈利（滚动 PE ≤ 0），但体量、流动性与趋势结构相对稳健，按替代估值口径审慎观察"
                )
                headline = (
                    f"未盈利但趋势结构尚可（PE {pe:.1f}x 失效，已切替代估值口径）："
                    f"{loss_profile['detail']}。"
                )
                next_step = "重点核对财报营收增速、经营现金流与增发稀释风险，严守止损防守位。"
            else:
                action, tone, priority = "亏损警示", "danger", 3
                action_meaning = "滚动市盈率 PE ≤ 0 且叠加弱势结构、低流动性或高波动，存在较高基本面与回撤风险"
                headline = f"滚动市盈率为负（PE {pe:.1f}x），公司当前盈利与趋势承压，长期安全边际需重新确认。"
                next_step = "复核最新财报、现金跑道与亏损原因，并确认当前失效价保护是否充足。"
        elif not confirmed or not valid or score is None:
            action, tone, priority = "数据不足", "muted", 9
            action_meaning = "已确认日线样本不足 200 根或最新收盘待确认，暂无法给出强弱判断"
            reason = risks[0] if risks else "等待日线历史补齐或常规收盘确认"
            headline = f"有效日线或指标窗口尚未完成（{reason}），暂不给出强弱结论。"
            next_step = "待交易日收盘确认且指标预热完成后，系统将自动刷新技术结构与计划价距离。"
        elif is_inverse and not held:
            action, tone, priority = "对冲观察", "warning", 7
            action_meaning = "反向做空杠杆 ETF 仅适合短期对冲或波段交易，长期持有存在每日再平衡损耗"
            headline = f"{type_label}当前呈{tech_status}（{val_brief}），仅适合作为短期做空对冲工具，不按长期多头配置评估。"
            next_step = "仅在明确看空对应标的指数或对冲组合回撤时短线使用，并严格设定止盈止损位。"
        else:
            fac = factors or {}
            res_mom = fac.get("residual_mom_z")
            id_label = fac.get("id_label")
            traits: list[str] = []
            if res_mom is not None and not is_inverse:
                if res_mom >= 0.4:
                    traits.append("显著跑赢大盘")
                elif res_mom <= -0.4:
                    traits.append("相对大盘走弱")
            if id_label and id_label != "节奏均衡":
                traits.append(str(id_label))
            trait_suffix = f"（{' · '.join(traits)}）" if traits else ""
            rb = (forecast or {}).get("risk_budget") or {}
            exp_note = (
                f" 当前波动下参考敞口 {rb['suggested_exposure_ratio']:.2f}x。"
                if rb.get("available") and rb.get("suggested_exposure_ratio") is not None
                else ""
            )

            cooling = ((forecast or {}).get("rating") or {}).get("cooling_off") or {}
            cooling_active = bool(cooling.get("active"))
            stock_cooling = bool(
                cooling.get("stock_shock")
                if "stock_shock" in cooling
                else (cooling_active and cooling.get("macro_shock_code") != "liquidity_crunch")
            )
            macro_cooling_only = bool(cooling_active and not stock_cooling)
            if stock_cooling and not held:
                action, tone, priority = "巨震冷静", "warning", 4
                action_meaning = "个股触发单日巨震或短波跃升急跌，防接飞刀冷静期暂不提示低吸"
                c_reason = (cooling.get("reasons") or ["近期波动剧烈"])[0]
                headline = f"防接飞刀冷静期：{c_reason}（{val_brief}）。"
                next_step = f"暂缓机械低吸，等待连续 2–3 日不破新低或短波回落，并结合基本面与事件公告核对归因。{exp_note}"
            elif held and (state == "weak" or len(risks) >= 2):
                action, tone, priority = "转弱警惕", "warning", 4
                action_meaning = "持仓标的当前日线结构走弱或技术风险提示较多，需关注回撤防守"
                risk_brief = "；".join(risks[:2]) if risks else "趋势与动能走弱"
                headline = f"持仓需关注：{risk_brief}（{val_brief}）。"
                next_step = (
                    f"重点盯住失效价 {stop:.2f}（距离 {stop_dist:+.1f}%），观察量价能否企稳修复。{exp_note}"
                    if stop is not None and stop_dist is not None
                    else (
                        f"高波动基金建议尽快设置止损防守位并控制杠杆仓位。{exp_note}"
                        if is_leveraged
                        else f"建议补充计划失效价并观察后续日线能否止跌走强，必要时结合基本面复核。{exp_note}"
                    )
                )
            elif watch_only and state == "strong" and not risks and macro_cooling_only:
                action, tone, priority = "暂缓低吸", "warning", 5
                action_meaning = "个股日线趋势偏强，但全市场触发流动性挤兑红灯，暂缓低吸追买"
                headline = f"个股趋势偏强{trait_suffix}，但全市场处于「全面流动性挤兑」红灯，暂缓低吸（{val_brief}）。"
                next_step = f"保留观察跟踪，待全市场流动性挤兑红灯解除或大盘/黄金企稳后再评估分批介入。{exp_note}"
            elif watch_only and state == "strong" and not risks:
                action, tone, priority = "关注买点", "positive", 5
                action_meaning = "观察标的日线趋势偏强且无明显技术风险，可结合参考买点关注入场节奏"
                headline = f"趋势与动能结构偏强{trait_suffix}，无额外技术风险（{val_brief}）。"
                next_step = (
                    f"结合趋势通道与参考买点区间（目标 {target:.2f}）评估分批介入节奏。{exp_note}"
                    if target is not None
                    else (
                        f"可结合回撤分位与美债利率环境分批关注回踩买点；杠杆类产品须严设止损。{exp_note}"
                        if is_fund
                        else f"可结合估值水平与参考买点设定观察计划，并按收盘节奏复核。{exp_note}"
                    )
                )
            elif held and state == "strong" and not risks:
                action, tone, priority = "趋势向好", "positive", 6
                action_meaning = "持仓标的处于上升趋势且无明显技术风险，可顺势持有跟踪"
                headline = f"多头结构完整{trait_suffix}，趋势与量价健康（{val_brief}）。"
                next_step = (
                    f"继续按计划持有，上方关注目标价 {target:.2f}（距当前 {target_dist:+.1f}%）。{exp_note}"
                    if target is not None and target_dist is not None
                    else (
                        f"趋势结构良好，留意回撤分位与美债利率变动；可参考移动保护位防范回吐。{exp_note}"
                        if is_fund
                        else f"趋势结构良好，可继续持有并跟踪动态移动保护位与估值变化。{exp_note}"
                    )
                )
            elif held:
                action, tone, priority = "持有观察", "neutral", 7
                action_meaning = "持仓标的日线结构中性平稳，继续按既定计划跟踪即可"
                extra = f"存在提示：{risks[0]}" if risks else "结构处于中性区间"
                headline = f"日线结构中性平稳{trait_suffix}，{extra}（{val_brief}）。"
                next_step = (
                    f"维持计划跟踪：失效价 {stop:.2f} / 目标价 {target:.2f}。{exp_note}"
                    if stop is not None and target is not None
                    else f"建议补齐计划失效价与目标价，后续收盘按计划复核即可。{exp_note}"
                )
            else:
                if state == "weak":
                    action, tone, priority = "弱势观望", "warning", 8
                    action_meaning = "观察标的当前日线走弱或处于空头区，暂不急于介入"
                    headline = f"观察标的趋势结构偏弱{trait_suffix}，暂不急于介入（{val_brief}）。"
                    next_step = (
                        "等待指数重新站稳均线且回撤企稳后再评估定投或波段介入节奏。"
                        if is_fund
                        else "等待日线重新站稳均线且动量企稳回升后再跟踪。"
                    )
                else:
                    action, tone, priority = "震荡观望", "neutral", 8
                    action_meaning = "观察标的走势中性震荡，等待趋势方向或回踩买点更清晰"
                    headline = f"观察标的走势中性震荡{trait_suffix}（{val_brief}）。"
                    next_step = (
                        "持续跟踪回撤分位、趋势通道与美债利率变化。"
                        if is_fund
                        else "持续跟踪趋势方向演变及估值性价比。"
                    )

        return {
            "action": action,
            "action_meaning": action_meaning,
            "tone": tone,
            "priority": priority,
            "headline": headline,
            "next_step": next_step,
            "pillars": pillars,
            "dimension_notes": dimension_notes,
        }

    def gold_snapshot(self, macro: dict | None = None) -> dict:
        """合成当前模式下的 COMEX 黄金公开市场上下文，并结合 10Y TIPS 实际利率输出联动解读。"""
        mode = self.settings.mode
        macro_data = macro if macro is not None else self.macro_regime()
        real_rate = macro_data.get("real_rate") or {}
        raw = self.demo_gold if mode == "demo" else self.gold
        return gold_context(
            raw,
            utcnow(),
            demo=mode == "demo",
            real_ten_year=real_rate.get("ten_year_real"),
            real_rate_fresh=bool(real_rate.get("fresh")),
        )

    def stocks(self, macro: dict | None = None) -> list[dict]:
        macro_data = macro if macro is not None else self.macro_regime()
        allocs = self.portfolio()
        tiers = self._live_tier_map(utcnow(), allocs=allocs)[0] if self.settings.mode == "live" else None
        return [self.stock(a, macro=macro_data, tiers=tiers) for a in allocs]

    def invalidate_forecast_caches(self, mode: str | None = None) -> None:
        """清空预测点位、评级与实时试算内存缓存，不重算底层 K 线技术指标。"""
        target_mode = mode or self.settings.mode
        with self.frame_lock:
            for key in [k for k in self.forecast_cache if k[0] == target_mode]:
                self.forecast_cache.pop(key, None)
            for key in [k for k in self.live_eval_cache if k[0] == target_mode]:
                self.live_eval_cache.pop(key, None)

    def portfolio_correlation_risk(self, mode: str | None = None) -> dict:
        """测算当前观察池/持仓标的的 60 日隐形同源相关性风险（仅用代码、名称与前复权日线，零隐私泄露）。"""
        target_mode = mode or self.settings.mode
        items = self.portfolio(target_mode)
        # 优先纳入持仓与收藏标的，避免海量自选下丢失核心关注标的
        ordered = sorted(
            items,
            key=lambda a: (0 if a.broker_quantity > 0 else (1 if a.favorite else 2), a.symbol),
        )[:24]
        frames_map: dict[str, object] = {}
        names_map: dict[str, str] = {}
        sigs: list[tuple[str, int, int]] = []
        with self.frame_lock:
            for item in ordered:
                frame = self.frames.get((target_mode, item.symbol, "day"))
                if frame is not None and not frame.empty:
                    frames_map[item.symbol] = frame
                    names_map[item.symbol] = item.name or item.symbol
                    sigs.append((item.symbol, id(frame), len(frame)))
            cached = self.portfolio_risk_cache
        sig = (target_mode, tuple(sigs))
        if cached is not None and cached[0] == sig:
            return cached[1]
        result = compute_portfolio_correlation_risk(frames_map, names_map)
        with self.frame_lock:
            self.portfolio_risk_cache = (sig, result)
        return result

    def _snapshot_sync_part(self) -> dict:
        """在工作线程中聚合同步快照数据，避免大自选池下阻塞主 asyncio 事件循环。"""
        macro = self.macro_regime()
        real_rate = macro.get("real_rate") or {}
        gold = self.gold_snapshot(macro=macro)
        stocks = self.stocks(macro=macro)
        portfolio_risk = self.portfolio_correlation_risk()
        scores = [s["primary"]["score"] for s in stocks if s["primary"].get("valid")]
        # Split a dual-sleeve position proportionally, never count it twice.
        weights = {
            sleeve: sum(
                (s["weight_percent"] or 0) * s[f"{sleeve}_quantity"] / s["broker_quantity"]
                for s in stocks
                if s["broker_quantity"] > 0
            )
            for sleeve in ["long", "short"]
        }
        for sleeve in weights:
            if any(s[f"{sleeve}_quantity"] > 0 and s["weight_percent"] is None for s in stocks):
                weights[sleeve] = None
        return {
            "rules": self.settings.rules.model_dump(),
            "curve": research_context(
                {},
                self.demo_curve if self.settings.mode == "demo" else self.curve,
                utcnow(),
                self.settings.mode == "demo",
                real_ten_year=real_rate.get("ten_year_real"),
                real_rate_fresh=real_rate.get("fresh"),
            )["curve"],
            "gold": gold,
            "macro": macro,
            "portfolio_risk": portfolio_risk,
            "mode": self.settings.mode,
            "status": self.status,
            "detail": self.detail,
            "now": utcnow().isoformat(),
            "market": session_for(utcnow()),
            "last_sync": self.last_sync if self.settings.mode == "live" else None,
            "stocks": stocks,
            "watchlist_groups": (
                demo.watchlist_groups() if self.settings.mode == "demo" else self.watchlist_groups
            ),
            "watchlist_sync": {
                "enabled": self.settings.sync_watchlist,
                "last_sync": self.last_watchlist_sync if self.settings.mode == "live" else None,
                "error": self.watchlist_sync_error if self.settings.mode == "live" else "",
                "unsupported_count": (
                    len(self.watchlist_unsupported) if self.settings.mode == "live" else 0
                ),
                "unsupported": (
                    self.watchlist_unsupported[:20] if self.settings.mode == "live" else []
                ),
            },
            "events": self.store.events(self.settings.mode, 70, sleeve="long"),
            "channels": {
                "agent_api": {
                    "status": "ready" if self.settings.agent_api.enabled else "disabled",
                    "detail": (
                        "本机脱敏 Agent 接口已启用（/api/agent/bootstrap）"
                        if self.settings.agent_api.enabled
                        else "本机 Agent 接口已在设置中停用"
                    ),
                },
            },
            "summary": {
                "count": len(stocks),
                "strong": sum(s["primary"].get("state") == "strong" for s in stocks),
                "weak": sum(s["primary"].get("state") == "weak" for s in stocks),
                "average": sum(scores) / len(scores) if scores else None,
                "risk_count": sum(bool(s["primary"].get("risks")) or not s["reconciled"] for s in stocks),
                "sleeve_weights": weights,
                "buy_rated": sum(
                    (s.get("forecast") or {}).get("rating", {}).get("code") in {"strong_buy", "buy"}
                    for s in stocks
                ),
                "hold_rated": sum(
                    (s.get("forecast") or {}).get("rating", {}).get("code") == "hold"
                    for s in stocks
                ),
                "sell_rated": sum(
                    (s.get("forecast") or {}).get("rating", {}).get("code") in {"reduce", "sell"}
                    for s in stocks
                ),
            },
            "unsupported": self.unsupported if self.settings.mode == "live" else [],
            "workbench_meta": self.workbench_meta(),
            "backtest_cache_warning": self.backtest_cache_warning_summary(),
        }

    async def snapshot(self) -> dict:
        payload = await asyncio.to_thread(self._snapshot_sync_part)
        payload["channels"]["qq"] = await self.notifications.qq.health()
        payload["channels"]["desktop"] = await self.notifications.desktop.health()
        return payload

    @staticmethod
    def _forming_daily_row(stock: dict, rows: list[dict], now: datetime) -> dict | None:
        """在当地交易日盘中或收盘确认前，基于实时常规报价生成当日未收盘 K 线（仅用于图表展示，不污染正式指标）。"""
        quote = stock.get("quote") or {}
        if quote.get("seeded"):
            return None
        try:
            last = float(quote.get("last"))
            if not math.isfinite(last) or last <= 0:
                return None
            ts_str = quote.get("timestamp")
            if not isinstance(ts_str, str) or not ts_str:
                return None
            q_dt = datetime.fromisoformat(ts_str)
        except (TypeError, ValueError):
            return None

        venue = market_for(stock.get("symbol", "SPY.US"))
        q_day = q_dt.astimezone(venue.timezone).date()
        if rows:
            try:
                last_row_day = datetime.fromisoformat(rows[-1]["timestamp"]).astimezone(venue.timezone).date()
                if q_day <= last_row_day:
                    return None
            except (KeyError, TypeError, ValueError):
                pass
        import pandas as pd

        cal = calendar(venue)
        if pd.Timestamp(q_day) not in cal.sessions or q_dt > now:
            return None
        # 当日尚未到开盘时间（例如盘前仅停留在旧常规时间戳）不生成今日常规 K 线
        session_open = cal.session_open(pd.Timestamp(q_day)).to_pydatetime()
        if q_dt < session_open or now < session_open:
            return None

        def _pos(val) -> float | None:
            try:
                f = float(val)
                return f if math.isfinite(f) and f > 0 else None
            except (TypeError, ValueError):
                return None

        o = _pos(quote.get("open")) or last
        h = max(_pos(quote.get("high")) or last, o, last)
        lo = min(_pos(quote.get("low")) or last, o, last)
        vol_raw = quote.get("volume")
        vol = int(vol_raw) if isinstance(vol_raw, (int, float)) and math.isfinite(vol_raw) and vol_raw >= 0 else 0
        turn_raw = quote.get("turnover")
        turn = float(turn_raw) if isinstance(turn_raw, (int, float)) and math.isfinite(turn_raw) and turn_raw >= 0 else 0.0
        prev_close = _pos(quote.get("prev_close")) or (_pos(rows[-1].get("close")) if rows else None)
        ret1 = (last / prev_close - 1.0) if prev_close else None

        return {
            "timestamp": session_open.isoformat(),
            "open": round(o, 4),
            "high": round(h, 4),
            "low": round(lo, 4),
            "close": round(last, 4),
            "volume": vol,
            "turnover": round(turn, 2),
            "return_1": ret1,
            "intraday_forming": True,
        }

    @staticmethod
    def _detect_split_adjustment(
        existing_bars: list[dict], incoming_bars: list[dict], tolerance: float = 0.005, market: Market = US
    ) -> bool:
        """比对重叠交易日的已确认前复权收盘价，若变动超过容差（0.5%）说明发生拆股/合股/大额除权，需全量重写历史。"""
        if not existing_bars or not incoming_bars:
            return False
        existing_by_day: dict[str, float] = {}
        for b in existing_bars[-30:]:
            try:
                day_key = datetime.fromisoformat(b["timestamp"]).astimezone(market.timezone).date().isoformat()
                close = float(b["close"])
                if math.isfinite(close) and close > 0:
                    existing_by_day[day_key] = close
            except (KeyError, TypeError, ValueError):
                continue
        for b in incoming_bars:
            if not b.get("confirmed"):
                continue
            try:
                day_key = datetime.fromisoformat(b["timestamp"]).astimezone(market.timezone).date().isoformat()
                new_close = float(b["close"])
            except (KeyError, TypeError, ValueError):
                continue
            old_close = existing_by_day.get(day_key)
            if old_close and math.isfinite(new_close) and new_close > 0:
                if abs(new_close / old_close - 1.0) > tolerance:
                    return True
        return False

    def live_evaluation_for(self, symbol: str, now: datetime | None = None) -> dict:
        """基于最新盘中或盘外行情临时拼装当日未收盘 K 线，复用完整系统规则引擎实时试算指标、评级、买卖点与波浪（绝不污染正式日线与告警）。"""
        now = now or utcnow()
        venue = market_for(symbol)
        mode = self.settings.mode
        allocation = next((a for a in self.portfolio(mode) if a.symbol == symbol), None)
        if allocation is None:
            raise ValueError("股票不在本机监控列表")
        if mode != "live":
            return {"available": False, "reason": "演示模式无实盘未收盘行情，请切换实盘模式体验实时试算"}

        with self.frame_lock:
            frame = self.frames.get((mode, symbol, "day"))
            stock = self.stock(allocation)

        if frame is None or frame.empty:
            return {"available": False, "reason": "已确认前复权日线尚未就绪，暂无法试算最新行情"}

        base_bars = self.store.bars(mode, symbol, "day", count=360)
        confirmed_bars = [b for b in base_bars if b.get("confirmed")]
        if len(confirmed_bars) < 60:
            return {"available": False, "reason": "已确认连续日线不足 60 根，暂不进行实时试算"}

        last_confirmed = confirmed_bars[-1]
        ref_close = float(last_confirmed["close"]) if last_confirmed.get("close") else None
        forming = self._forming_daily_row(stock, [last_confirmed], now)

        basis_kind = ""
        basis_label = ""
        liquid = True
        quote_ts: str | None = None
        prov_bar: dict | None = None
        if forming is not None:
            basis_kind = "regular_live"
            basis_label = "盘中实时试算"
            liquid = True
            quote_ts = (stock.get("quote") or {}).get("timestamp") or forming["timestamp"]
            prov_bar = {
                "timestamp": forming["timestamp"],
                "open": float(forming["open"]),
                "high": float(forming["high"]),
                "low": float(forming["low"]),
                "close": float(forming["close"]),
                "volume": int(forming.get("volume") or 0),
                "turnover": float(forming.get("turnover") or 0.0),
                "session": "regular",
                "confirmed": True,
            }
        else:
            ext = stock.get("extended_hours") or {}
            active_sess = ext.get("active_session")
            ext_price = ext.get("price")
            if (
                ext.get("available")
                and active_sess in {"pre", "post", "overnight"}
                and isinstance(ext_price, (int, float))
                and math.isfinite(ext_price)
                and ext_price > 0
            ):
                import pandas as pd

                cal = calendar(venue)
                last_day = datetime.fromisoformat(last_confirmed["timestamp"]).astimezone(venue.timezone).date()
                next_sess_day = cal.next_session(pd.Timestamp(last_day))
                next_open = cal.session_open(next_sess_day).to_pydatetime()
                sess_map = ext.get("sessions") or {}
                sess_item = sess_map.get(active_sess) or {}
                p = float(ext_price)
                hi = max(float(sess_item.get("high") or p), p)
                lo = min(float(sess_item.get("low") or p), p)
                vol = int(sess_item.get("volume") or 0)
                turn = float(sess_item.get("turnover") or 0.0)
                basis_kind = f"ext_{active_sess}"
                basis_label = f"{ext.get('active_label') or '盘外'}价格试算"
                liquid = bool(ext.get("liquid", False))
                quote_ts = ext.get("timestamp") or next_open.isoformat()
                prov_bar = {
                    "timestamp": next_open.isoformat(),
                    "open": round(p, 4),
                    "high": round(hi, 4),
                    "low": round(lo, 4),
                    "close": round(p, 4),
                    "volume": max(0, vol),
                    "turnover": round(max(0.0, turn), 2),
                    "session": "regular",
                    "confirmed": True,
                }

        if prov_bar is None:
            return {"available": False, "reason": "当前最新报价已反映在最近已确认收盘日线中"}

        macro_data = self.macro_regime() if venue == US else {}
        cache_sig = (
            id(frame),
            basis_kind,
            round(prov_bar["open"], 3),
            round(prov_bar["high"], 3),
            round(prov_bar["low"], 3),
            round(prov_bar["close"], 3),
            prov_bar["volume"] // 10000,
            stock["long_plan"].get("stop"),
            stock["long_plan"].get("target"),
            allocation.broker_quantity,
            (stock.get("primary") or {}).get("rule_version", ""),
            (macro_data.get("risk_gauge") or {}).get("red_count"),
        )
        with self.frame_lock:
            cached = self.live_eval_cache.get((mode, symbol))
            if cached is not None and cached[0] == cache_sig:
                return cached[1]

        prov_dt = datetime.fromisoformat(prov_bar["timestamp"])
        eval_now = max(now, bar_end(prov_dt, "day", venue))
        prov_bars = [*confirmed_bars, prov_bar]
        prov_frame = enrich(prov_bars, "day", eval_now, self.settings.rules, venue)
        prov_quote = {
            **(stock.get("quote") or {}),
            "last": prov_bar["close"],
            "timestamp": quote_ts or eval_now.isoformat(),
            "stale": False,
        }
        prov_summary = summarize(
            prov_frame,
            "day",
            "regular",
            eval_now,
            self.settings.rules,
            prov_quote,
            demo=False,
            market=venue,
        )
        prov_close = prov_bar["close"]
        stop, target = allocation.long_levels()
        prov_long_plan = {
            **stock["long_plan"],
            "basis": "live_provisional",
            "close": prov_close,
            "as_of": quote_ts or prov_summary.get("as_of"),
            "stop_distance_percent": ((prov_close / stop - 1) * 100) if prov_close and stop else None,
            "target_distance_percent": ((prov_close / target - 1) * 100) if prov_close and target else None,
        }
        instrument = stock["instrument"]
        is_fund = bool(instrument.get("is_fund"))
        research = stock["research"]
        valuation = self.valuations.get(symbol, {}) if mode == "live" else (research.get("valuation") or {})
        prov_wave_trend = compute_wave_trend(prov_frame, prov_summary, venue)
        prov_fund_metrics = compute_fund_metrics(prov_frame, prov_summary)
        prov_factors = compute_academic_factors(
            prov_frame,
            spy_frame=self._spy_frame(mode) if venue == US else None,
            usd_turnover=stock["currency"] == "USD",
            valuation=valuation,
            is_fund=is_fund,
            is_leveraged=bool(instrument.get("is_leveraged")),
        )
        self._append_academic_risks(prov_summary, prov_factors, is_fund=is_fund)
        prov_forecast = compute_forecast(
            prov_frame,
            prov_summary,
            research,
            prov_long_plan,
            instrument=instrument,
            fund_metrics=prov_fund_metrics,
            factors=prov_factors,
            wave_trend=prov_wave_trend,
            macro=macro_data,
            allow_unprofitable_growth_buy=self.settings.rules.allow_unprofitable_growth_buy,
        )
        prov_verdict = self._build_verdict(
            allocation,
            prov_summary,
            research,
            prov_long_plan,
            instrument=instrument,
            fund_metrics=prov_fund_metrics,
            factors=prov_factors,
            forecast=prov_forecast,
        )

        # 提取当日试算 K 线完整指标行，便于在试算口径下同步在 K 线图延续均线/布林/MACD/RSI
        live_rows = chart_rows(prov_frame, "regular", count=1)
        live_row = {**live_rows[-1], "intraday_forming": True} if live_rows else None

        base_score = (stock.get("primary") or {}).get("score")
        prov_score = prov_summary.get("score")
        score_delta = (
            round(float(prov_score) - float(base_score), 1)
            if base_score is not None and prov_score is not None
            else None
        )
        base_rating = (stock.get("forecast") or {}).get("rating") or {}
        prov_rating = (prov_forecast or {}).get("rating") or {}
        base_r_score = base_rating.get("score")
        prov_r_score = prov_rating.get("score")
        rating_delta = (
            round(float(prov_r_score) - float(base_r_score), 1)
            if base_r_score is not None and prov_r_score is not None
            else None
        )
        base_r_code = base_rating.get("code")
        prov_r_code = prov_rating.get("code")
        rating_changed = bool(base_r_code and prov_r_code and base_r_code != prov_r_code)
        change_pct = ((prov_close / ref_close - 1.0) * 100.0) if ref_close and ref_close > 0 else None

        disclaimer = (
            "基于最新未收盘行情临时试算（盘外成交偏薄时参考性更低），用于盘中/盘外即时参考；正式复核、风控告警与历史记录仍以当地已确认收盘日线为准。"
            if not liquid
            else "基于最新未收盘行情临时试算，用于盘中/盘外即时参考；正式复核、风控告警与历史记录仍以当地已确认收盘日线为准。"
        )
        payload = {
            "available": True,
            "reason": "",
            "basis_kind": basis_kind,
            "basis_label": basis_label,
            "liquid": liquid,
            "price": round(prov_close, 4),
            "ref_close": round(ref_close, 4) if ref_close is not None else None,
            "change_pct": round(change_pct, 2) if change_pct is not None else None,
            "timestamp": quote_ts,
            "summary": prov_summary,
            "score_delta": score_delta,
            "forecast": prov_forecast,
            "rating_delta": rating_delta,
            "rating_changed": rating_changed,
            "prev_rating_label": base_rating.get("label") or "",
            "wave_trend": prov_wave_trend,
            "fund_metrics": prov_fund_metrics,
            "academic_factors": prov_factors,
            "verdict": prov_verdict,
            "long_plan": prov_long_plan,
            "live_row": live_row,
            "disclaimer": disclaimer,
        }
        with self.frame_lock:
            self.live_eval_cache[(mode, symbol)] = (cache_sig, payload)
        return payload

    def detail_for(self, symbol: str, timeframe: str, session: str):
        allocation = next((a for a in self.portfolio() if a.symbol == symbol), None)
        if allocation is None:
            raise ValueError("股票不在本机监控列表")
        with self.frame_lock:
            frame = self.frames.get((self.settings.mode, symbol, timeframe))
            stock = self.stock(allocation)
        # Older clients can still open intraday history explicitly; it drives no long-term decisions.
        if timeframe == "15m" and frame is None:
            bars = self.store.bars(self.settings.mode, symbol, timeframe)
            if not bars and self.settings.mode == "demo" and symbol in {d[0] for d in demo.DEMO_NAMES}:
                bars = demo.make_bars(symbol, timeframe, utcnow())
            frame = enrich(bars, timeframe, utcnow(), self.settings.rules, market_for(symbol))
        now = utcnow()
        rows = chart_rows(frame, session, count=1000) if frame is not None else []
        if timeframe == "day" and session == "regular" and self.settings.mode == "live":
            forming = self._forming_daily_row(stock, rows, now)
            if forming is not None:
                rows = [*rows, forming]
        live_eval = (
            self.live_evaluation_for(symbol, now=now)
            if timeframe == "day" and session == "regular"
            else {"available": False, "reason": ""}
        )
        summary = stock["summaries"].get(f"{timeframe}:{session}")
        if summary is None and timeframe == "15m":
            summary = summarize(
                frame,
                timeframe,
                session,
                now,
                self.settings.rules,
                stock["quote"],
                demo=self.settings.mode == "demo",
                market=market_for(symbol),
            )
        return {
            "stock": stock,
            "mode": self.settings.mode,
            "rows": rows,
            "summary": summary,
            "live_eval": live_eval,
            "timeframe": timeframe,
            "session": session,
        }

    def emit(self, value: dict):
        def enqueue():
            if not self.queue.full():
                self.queue.put_nowait(value)
            else:
                self.status, self.detail = "degraded", "行情队列溢出，正在等待重同步"
                symbol = value["symbol"]
                self.quote_resync.add(symbol)
                self.quote_retry_at[symbol] = min(self.quote_retry_at.get(symbol, 0), time.monotonic() + SYNC_INTERVAL)

        if self.loop and not self.loop.is_closed():
            self.loop.call_soon_threadsafe(enqueue)

    async def on_events(self, events: list[dict]):
        if self.settings.mode != "live":
            return
        for event in events:
            if event["historical"] or event["source"] != "live" or event["sleeve"] != "long":
                continue
            if event["sleeve"] == "long" and event["severity"] == "info":
                continue  # Ordinary long-horizon changes go into the closing digest.
            if self.settings.pause_ordinary and event["severity"] != "critical":
                continue
            allocation = next((a for a in self.portfolio() if a.symbol == event["symbol"]), None)
            if allocation is None or not allocation.reconciled or event.get("sleeve") == "unassigned":
                continue
            self.notifications.enqueue(event, self.settings.desktop_notifications, self.settings.qq.enabled)

    def _ordered_symbols(self, mode: str = "live") -> list[str]:
        ordered = sorted(
            self.portfolio(mode),
            key=lambda item: (item.broker_quantity > 0, item.favorite),
            reverse=True,
        )
        return [item.symbol for item in ordered]

    @staticmethod
    def _history_action(frame, expected: datetime, venue: Market, *, min_bars: int = 20) -> str | None:
        """Decide from the exchange calendar whether a five-bar window can overlap the cache."""
        if frame is None or frame.empty or len(frame) < min_bars:
            return "full"
        dates = set(frame["timestamp"].tail(200).dt.tz_convert(venue.timezone).dt.date)
        expected_date = expected.astimezone(venue.timezone).date()
        if min(dates) > expected_date:
            return None
        sessions = calendar(venue).sessions_in_range(min(dates), expected_date)
        missing = [day.date() for day in sessions if day.date() not in dates]
        if not missing:
            return None
        if any(day < max(dates) for day in missing) or len(missing) >= 4:
            return "full"
        return "incremental"

    async def _create_feed_with_fallback(self, credentials: dict) -> LongPortFeed:
        """优先选择同品牌延迟更低的网关（国内自动优先 .cn），失败时自动回退同品牌备用节点。"""
        platform = credentials.get("platform", "longport")
        primary = await asyncio.to_thread(
            probe_fastest_broker_domain, platform, 1.5, self.failed_domain
        )
        try:
            feed = await asyncio.to_thread(LongPortFeed, credentials, self.emit, primary)
            self.broker_domain = feed.domain
            self.failed_domain = None
            return feed
        except asyncio.CancelledError:
            raise
        except Exception:
            fallback = await asyncio.to_thread(
                probe_fastest_broker_domain, platform, 1.5, primary
            )
            if fallback == primary:
                self.failed_domain = primary
                raise
            feed = await asyncio.to_thread(LongPortFeed, credentials, self.emit, fallback)
            self.broker_domain = feed.domain
            self.failed_domain = None
            return feed

    async def _read_daily(self, feed, symbol: str, *, full: bool) -> list[dict]:
        await asyncio.sleep(max(0, self.next_history_request - time.monotonic()))
        try:
            bars = await asyncio.to_thread(feed.history, symbol, "day", full)
        finally:
            self.next_history_request = time.monotonic() + HISTORY_REQUEST_INTERVAL
        return [bar for bar in bars if bar.get("confirmed")]

    async def _rebuild_history(self, symbol: str, *, initial: bool) -> list[dict]:
        # Let the rebuild finish its SQLite work before shutdown closes the store.
        task = asyncio.create_task(asyncio.to_thread(self.rebuild, symbol, initial=initial, catchup=True, mode="live"))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise

    async def _fetch_and_persist_daily(
        self,
        symbol: str,
        source: str,
        *,
        action: str = "full",
        manual: bool = False,
        reasons_out: dict[str, str] | None = None,
    ) -> tuple[bool, str | None, bool]:
        """统一多源只读历史日线拉取与落盘入口（严守同源红线：切源强制全量 replace_bars）。

        返回 `(changed, provider_used, full_replaced)`。
        """
        sym = normalize_symbol(symbol)
        lock_key = (self.store._bar_source(source), sym)
        lock = self._history_fetch_locks.setdefault(lock_key, asyncio.Lock())
        async with lock:
            return await self._fetch_and_persist_daily_locked(
                sym, source, action=action, manual=manual, reasons_out=reasons_out
            )

    async def _fetch_and_persist_daily_locked(
        self,
        sym: str,
        source: str,
        *,
        action: str = "full",
        manual: bool = False,
        reasons_out: dict[str, str] | None = None,
    ) -> tuple[bool, str | None, bool]:
        venue = market_for(sym)
        now = utcnow()
        month = self.history_budget.month_key(now)
        hist_cfg = self.settings.history

        prev_rec = self.history_budget.provider_record(source, sym)
        prev_provider = str(prev_rec.get("provider")) if (prev_rec and prev_rec.get("provider")) else None
        # 取近 260 根检查缓存长度与潜在未复权拆股断点（如 2025-12-05 板块 ETF 2:1 未复权台阶）
        existing = self.store.bars(source, sym, "day", count=260)
        prev_last_date = last_bar_date_str(existing, venue) if existing else None
        existing_split_gaps = detect_unadjusted_split_gaps(existing, market=venue) if existing else []
        if prev_provider is None and existing:
            # 历史旧缓存（阶段 4 升级前）默认视作 longport 来源
            prev_provider = "longport"

        with self.frame_lock:
            quota_snapshot = dict(self.history_quota)
        lp_ok, lp_reason = self.history_budget.can_use_longport(
            sym, hist_cfg, quota_snapshot, manual=manual, now=now
        )
        plan = self.history_budget.provider_plan(
            sym,
            source,
            hist_cfg,
            longport_allowed=lp_ok,
            longport_available=(self.feed is not None),
        )

        last_err_msg = ""
        split_tail_fallback: tuple[str, list[dict]] | None = None
        for prov in plan:
            switching = prev_provider is not None and prev_provider != prov
            need_full = (action == "full") or switching or (len(existing) < 60) or bool(existing_split_gaps)

            bars: list[dict] = []
            if prov == "longport":
                feed = self.feed
                if feed is None:
                    continue
                if time.monotonic() < self.history_retry_at.get(sym, 0) and not manual:
                    continue
                try:
                    bars = await self._read_daily(feed, sym, full=need_full)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    code = getattr(error, "code", None)
                    if code == 301606:
                        self.next_history_request = time.monotonic() + 30
                        self.next_history_check = self.next_history_request
                        self.history_retry_at[sym] = time.monotonic() + 30
                        last_err_msg = "触发长桥历史行情限流（301606），请约 30 秒后重试"
                        # 301606 为 30 秒级临时限流，直接中止本次计划等待冷却，不切源震荡
                        break
                    if code == 301607:
                        with self.frame_lock:
                            self.history_quota = {k: v for k, v in self.history_quota.items() if v == month}
                            self.history_quota[sym] = month
                            quota_to_save = dict(self.history_quota)
                        self.store.set("history-quota:live", quota_to_save)
                        last_err_msg = "受长桥月度历史 K 线额度限制（301607），本月暂无法拉取该新标的，可先选用已缓存标的或开启免代理公开源"
                        # 301607 满额时自动降级继续尝试后续免代理公开源（东财/腾讯）
                        continue
                    self.history_retry_at[sym] = time.monotonic() + 1800
                    last_err_msg = f"拉取历史日线失败（{f'错误码 {code}' if isinstance(code, int) else type(error).__name__}）"
                    continue
                if bars:
                    self.history_budget.record_longport_used(sym, now)
            else:
                adapter = self.public_history_sources.get(prov)
                if adapter is None:
                    continue
                try:
                    bars = await adapter.fetch_daily(sym, count=1000 if need_full else 120, now=now)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    last_err_msg = f"{adapter.label}暂不可用（{type(error).__name__}）"
                    continue

            if not bars:
                continue

            # 未复权拆股断点质检：候选源自身若含未复权阶跃断点（如 2025-12-05 2:1 拆股），优先尝试其他干净复权源；
            # 若本地缓存残缺（< 20 根），暂存“最后拆股日之后”的干净无断点尾段兜底，避免长期卡在 1 根待补齐
            incoming_split_gaps = detect_unadjusted_split_gaps(bars, market=venue)
            if incoming_split_gaps:
                last_gap_date = str(incoming_split_gaps[-1].get("date") or "")
                if last_gap_date and len(existing) < 20:
                    post_tail = [
                        b
                        for b in bars
                        if str(b.get("timestamp") or "")[:10] >= last_gap_date
                    ]
                    if len(post_tail) >= 60 and not detect_unadjusted_split_gaps(post_tail, market=venue):
                        if split_tail_fallback is None or len(post_tail) > len(split_tail_fallback[1]):
                            split_tail_fallback = (prov, post_tail)
                last_err_msg = (
                    f"候选源 {prov} 检测到未复权拆股断点（{last_gap_date}），"
                    "已跳过并尝试其他干净复权源"
                )
                continue

            # 切源安全阀：禁止用明显残缺或显著倒退的数据覆写本地既有完整缓存
            new_last_date = last_bar_date_str(bars, venue)
            if switching and len(existing) >= 60:
                min_required = min(60, len(existing))
                date_regressed = False
                if prev_last_date and new_last_date:
                    try:
                        d_old = datetime.fromisoformat(prev_last_date).date()
                        d_new = datetime.fromisoformat(new_last_date).date()
                        if (d_old - d_new).days > 10:
                            date_regressed = True
                    except ValueError:
                        pass
                if len(bars) < min_required or date_regressed:
                    last_err_msg = f"候选源 {prov} 返回样本不足或末日显著滞后，已保留本地既有完整缓存"
                    continue

            # 同源拆股检测；若未切源但检测到复权漂移，补全量并原子替换
            shifted = False
            if (not switching) and existing:
                shifted = self._detect_split_adjustment(existing[-30:], bars, market=venue)
                if shifted and not need_full:
                    try:
                        if prov == "longport" and self.feed is not None:
                            bars = await self._read_daily(self.feed, sym, full=True)
                        else:
                            bars = await self.public_history_sources[prov].fetch_daily(sym, count=1000, now=now)
                    except Exception:
                        bars = []

            full_replace = switching or shifted or bool(existing_split_gaps) or (not existing) or (len(existing) < 20)
            if full_replace and len(existing) >= 20:
                old = self.store.bars(source, sym, "day")
                old_dates = {str(b["timestamp"])[:10] for b in old if b.get("confirmed", True)}
                new_dates = [str(b.get("timestamp", ""))[:10] for b in bars or []]
                try:
                    complete = all(
                        b.get("confirmed", False)
                        and all(math.isfinite(float(b[k])) and float(b[k]) > 0 for k in ("open", "high", "low", "close"))
                        and math.isfinite(float(b["volume"])) and float(b["volume"]) >= 0
                        for b in bars or []
                    )
                except (KeyError, TypeError, ValueError):
                    complete = False
                if (not complete or not bars or len(bars) < len(old) or new_dates != sorted(set(new_dates))
                        or not old_dates.issubset(new_dates)
                        or (last_bar_date_str(bars, venue) or "") < (prev_last_date or "")
                        or detect_unadjusted_split_gaps(bars, market=venue)):
                    last_err_msg = f"{prov} 全量复权数据不完整，已保留原历史，待重试"
                    if shifted:
                        break
                    continue
            if source == "backtest-live" and not current(self.store):
                return False, None, False
            last_date = last_bar_date_str(bars, venue)
            if full_replace:
                changed = self.history_budget.replace_daily(source, sym, prov, bars, last_date)
            else:
                changed = self.store.put_bars(source, sym, "day", bars)
                self.history_budget.record_provider(source, sym, prov, last_bar_date=last_date)
            return bool(changed), prov, full_replace

        if source == "backtest-live" and not current(self.store):
            return False, None, False
        if split_tail_fallback is not None:
            fb_prov, fb_bars = split_tail_fallback
            changed = self.store.replace_bars(source, sym, "day", fb_bars)
            self.history_budget.record_provider(
                source, sym, fb_prov, last_bar_date=last_bar_date_str(fb_bars, venue)
            )
            return bool(changed), fb_prov, True

        if reasons_out is not None:
            if last_err_msg:
                reasons_out[sym] = last_err_msg
            elif self.store._bar_source(source) == "macro-live-fwd-v3":
                reasons_out[sym] = "东方财富与腾讯公开历史源暂未返回数据，将在后台自动重试"
            elif lp_reason == "301607_blocked":
                reasons_out[sym] = "受长桥月度历史 K 线额度限制（301607）且公开源暂未返回数据，可先选用已缓存标的回测"
            elif lp_reason == "soft_limit_reached":
                reasons_out[sym] = "已达本月长桥自动拉新软上限且公开源暂未返回数据，可在设置中调整上限或手动加载"
            elif self.feed is None:
                reasons_out[sym] = "实盘行情未连接且公开历史源暂未返回足够前复权日线"
            else:
                reasons_out[sym] = "暂未获取到足够的前复权历史日线"
        return False, None, False

    async def _backfill_missing_history(self, symbols: list[str]):
        """四级分层历史预算与混合多源后台维护器（绝不无差别预拉普通自选或打爆 301607）。"""
        feed = self.feed
        if feed is None:
            return
        now = utcnow()
        venues = {market_for(symbol) for symbol in symbols} | {US}
        expected = {
            venue: latest_expected_end(now - timedelta(seconds=30), "day", "regular", venue)
            for venue in venues
        }
        month = self.history_budget.month_key(now)
        tiers, local_map, local_last_dates = self._live_tier_map(now)
        used_this_month = self.history_budget.longport_used_symbols(now)

        # 仅自动维护 T0 必保层、T1 常看层，以及本月已激活（已用名额或本月已有本地缓存）的标的；未加载 T2 与跨月冻结 T3 严格跳过
        targets: list[tuple[str, str]] = []
        for symbol in symbols:
            tier = tiers.get(symbol, "T1")
            last_d = local_last_dates.get(symbol) or ""
            same_month_local = len(last_d) >= 7 and last_d[:7] >= month
            if tier in {"T0", "T1"} or (
                tier == "T2"
                and local_map.get(symbol)
                and (symbol in used_this_month or same_month_local)
            ):
                targets.append((symbol, "live"))

        # 宏观 22 只基准 ETF 由 refresh_macro() 独立经东财/腾讯拉取，严禁走长桥历史链路
        for symbol, source in targets:
            await asyncio.sleep(0)
            if self.feed is not feed or self.settings.mode != "live":
                return
            if time.monotonic() + HISTORY_REQUEST_INTERVAL + 1.0 < self.next_history_request:
                return
            venue = market_for(symbol)
            end = expected[venue]
            if end is None or time.monotonic() < self.history_retry_at.get(symbol, 0):
                continue
            with self.frame_lock:
                frame = (
                    self.frames.get(("live", symbol, "day"))
                    if source == "live"
                    else self.macro_frames.get(("live", symbol))
                )
                benchmark = self._benchmark_frame("live", symbol) if symbol in MACRO_BENCHMARK_SYMBOLS else None
            min_required = 250 if source == "macro-live" else 20
            if benchmark is not None and benchmark is not frame and self._history_action(benchmark, end, venue, min_bars=min_required) is None:
                if source == "macro-live":
                    continue
                if frame is None or frame.empty:
                    cached = self.store.bars("macro-live", symbol, "day")
                    if cached:
                        self.store.replace_bars("live", symbol, "day", cached)
                        bm_prov = self.history_budget.provider_record("macro-live", symbol)
                        if bm_prov and bm_prov.get("provider"):
                            self.history_budget.record_provider(
                                "live", symbol, str(bm_prov["provider"]), last_bar_date=bm_prov.get("last_bar_date")
                            )
                        await self._rebuild_history(symbol, initial=True)
                        continue
            action = self._history_action(frame, end, venue, min_bars=min_required)
            if action is None:
                continue

            changed, prov_used, full_replaced = await self._fetch_and_persist_daily(
                symbol, source, action=action, manual=False
            )
            if self.feed is not feed or self.settings.mode != "live":
                return
            if prov_used is None:
                if time.monotonic() >= self.history_retry_at.get(symbol, 0):
                    self.history_retry_at[symbol] = time.monotonic() + HISTORY_RETRY_INTERVAL
                if time.monotonic() + HISTORY_REQUEST_INTERVAL + 1.0 < self.next_history_request:
                    return
                continue
            if changed and source == "live":
                events = await self._rebuild_history(symbol, initial=action == "full" or full_replaced)
                await self.on_events(events)
            elif changed:
                all_bars = self.store.bars(source, symbol, "day")
                enriched = await asyncio.to_thread(enrich, all_bars, "day", utcnow(), self.settings.rules)
                self._mark_history_source(enriched, "macro-live", symbol)
                with self.frame_lock:
                    self.macro_frames[("live", symbol)] = enriched
                    self.macro_cache = None
                    if symbol == "SPY.US":
                        self.academic_factors.clear()
                        self.forecast_cache.clear()
                        self.live_eval_cache.clear()
            with self.frame_lock:
                updated = (
                    self.frames.get(("live", symbol, "day"))
                    if source == "live"
                    else self.macro_frames.get(("live", symbol))
                )
            outstanding = self._history_action(updated, end, venue, min_bars=min_required)
            if outstanding:
                delay = 3600 if outstanding == "full" else HISTORY_RETRY_INTERVAL
                self.history_retry_at[symbol] = time.monotonic() + delay

    async def _connect(self):
        if not self.vault.configured("longport"):
            self.status, self.detail = "unconfigured", "实盘等待本机LongPort凭据；可先手动添加观察股票"
            return
        self.status, self.detail = "connecting", "正在选择最快券商网关并建立只读连接"
        credentials = await self.oauth.credentials()
        self.feed = await self._create_feed_with_fallback(credentials)
        self.subscription_retry_at = 0.0
        self.last_push.clear()
        async with self.broker_sync_lock:
            if time.monotonic() >= self.account_retry_at:
                await self._sync_account()
            else:
                await self._sync_watchlist()
            symbols = self._ordered_symbols("live")
            quote_targets = self._quote_targets(symbols, utcnow())
            try:
                await self._fetch_quotes(quote_targets)
            except Exception as error:
                if getattr(error, "code", None) != 301602 and not isinstance(error, OSError):
                    raise
                # The first snapshot is optional when the push connection still works.
                self.quote_resync.update(quote_targets)
            await self._reconcile_subscriptions(symbols)
        self.last_probe = 0
        self.next_history_check = 0
        self._start_history(symbols)
        node_note = f"（{self.broker_domain}）" if self.broker_domain else ""
        self.status, self.detail = "live", f"LongPort只读连接已建立{node_note}"
        self.failures = 0

    def _start_history(self, symbols: list[str]):
        if self.feed is None or (self.history_backfill_task and not self.history_backfill_task.done()):
            return
        self.next_history_check = time.monotonic() + SYNC_INTERVAL
        self.history_backfill_task = asyncio.create_task(self._backfill_missing_history(symbols))

    async def _refresh_macro_benchmarks_public(self) -> None:
        """独立于 LongPort 刷新 22 只市场大势基准与行业 ETF（仅走东财/腾讯免代理公开源）。"""
        now_utc = utcnow()
        end = latest_expected_end(now_utc - timedelta(minutes=2), "day", "regular", US)
        if end is None:
            return
        for symbol in MACRO_BENCHMARK_SYMBOLS:
            await asyncio.sleep(0)
            if self.settings.mode != "live":
                return
            if time.monotonic() < self.history_retry_at.get(f"macro:{symbol}", 0):
                continue
            with self.frame_lock:
                frame = self.macro_frames.get(("live", symbol))
            action = self._history_action(frame, end, US, min_bars=250)
            if action is None:
                continue
            changed, prov_used, _ = await self._fetch_and_persist_daily(
                symbol, "macro-live", action=action, manual=False
            )
            if prov_used is None:
                self.history_retry_at[f"macro:{symbol}"] = time.monotonic() + 600
                continue
            if changed:
                all_bars = self.store.bars("macro-live", symbol, "day")
                if all_bars:
                    enriched = await asyncio.to_thread(enrich, all_bars, "day", utcnow(), self.settings.rules)
                    self._mark_history_source(enriched, "macro-live", symbol)
                    with self.frame_lock:
                        self.macro_frames[("live", symbol)] = enriched
                        self.macro_cache = None
                        if symbol == "SPY.US":
                            self.academic_factors.clear()
                            self.forecast_cache.clear()
                            self.live_eval_cache.clear()
            with self.frame_lock:
                updated = self.macro_frames.get(("live", symbol))
            if self._history_action(updated, end, US, min_bars=250) is not None:
                self.history_retry_at[f"macro:{symbol}"] = time.monotonic() + 900

    async def refresh_macro(self):
        curve_retry = 0.0
        fred_retry = 0.0
        gold_retry = 0.0
        bench_retry = 0.0
        while True:
            if self.settings.mode == "live":
                now_mono = time.monotonic()
                if now_mono >= bench_retry:
                    try:
                        await self._refresh_macro_benchmarks_public()
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        pass
                    bench_retry = time.monotonic() + 300
                if now_mono >= curve_retry:
                    try:
                        now_utc = utcnow()
                        curve = await fetch_curve(now_utc)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        self.curve = {**self.curve, "refresh_failed": True}
                        curve_retry = time.monotonic() + 900
                    else:
                        curve = enrich_curve_with_fred(curve, self.fred, now_utc)
                        self.curve = curve
                        self.store.set("treasury:live", curve)
                        with self.frame_lock:
                            self.macro_cache = None
                        curve_retry = time.monotonic() + 21600
                if time.monotonic() >= fred_retry:
                    try:
                        now_utc = utcnow()
                        fred = await fetch_fred_bundle(now_utc, self.fred)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        self.fred = {**self.fred, "refresh_failed": True}
                        fred_retry = time.monotonic() + 900
                    else:
                        self.fred = fred
                        self.store.set("macro-fred:live", fred)
                        # FRED 到位后同步补齐东财美债曲线缺少的 3M / 10Y-3M 衰退概率
                        if self.curve and self.curve.get("three_month") is None:
                            enriched_curve = enrich_curve_with_fred(self.curve, fred, now_utc)
                            if enriched_curve.get("three_month") is not None:
                                self.curve = enriched_curve
                                self.store.set("treasury:live", enriched_curve)
                        with self.frame_lock:
                            self.macro_cache = None
                        fred_retry = time.monotonic() + (900 if fred.get("refresh_failed") else 21600)
                if time.monotonic() >= gold_retry:
                    try:
                        gold = await fetch_comex_gold(utcnow())
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        self.gold = {**self.gold, "refresh_failed": True}
                        gold_retry = time.monotonic() + 180
                    else:
                        # 若直连快照暂缺 21 日期货历史，用 GLD.US 前复权 21 日变动补齐参考值（保留东财/腾讯来源）
                        if gold.get("change_21d_pct") is None:
                            gld_frame = self._benchmark_frame("live", "GLD.US")
                            if gld_frame is not None and len(gld_frame) >= 22:
                                try:
                                    c_now = float(gld_frame["close"].iloc[-1])
                                    c_prev = float(gld_frame["close"].iloc[-22])
                                    if c_now > 0 and c_prev > 0:
                                        gold["change_21d_pct"] = round((c_now / c_prev - 1.0) * 100.0, 2)
                                except Exception:
                                    pass
                        self.gold = gold
                        self.store.set("comex_gold:live", gold)
                        gold_retry = time.monotonic() + 300
            await asyncio.sleep(15)

    def _save_valuations(self, updates: dict):
        for symbol, incoming in updates.items():
            previous = self.valuations.get(symbol, {})
            current = {**previous, **incoming} if incoming.get("refresh_failed") else dict(incoming)
            for field in ("currency", "name_cn", "name_en", "board", "lot_size", "profile_fetched_at"):
                if previous.get(field) and not current.get(field):
                    current[field] = previous[field]
            current["checked_at"] = utcnow().isoformat()
            self.valuations[symbol] = current
        self.store.set("valuations:live", self.valuations)

    async def _refresh_valuations(self, symbols: list[str]):
        now = utcnow()
        ends = {venue: latest_expected_end(now - timedelta(minutes=2), "day", "regular", venue)
                for venue in {market_for(symbol) for symbol in symbols}}
        due = []
        for symbol in symbols:
            cached = self.valuations.get(symbol, {})
            stamp = cached.get("checked_at") or cached.get("fetched_at")
            if stamp:
                checked = datetime.fromisoformat(stamp)
                age = now - checked
                if cached.get("refresh_failed"):
                    if age < timedelta(minutes=30):
                        continue
                else:
                    end = ends[market_for(symbol)]
                    if age < timedelta(minutes=15) or (age < VALUATION_MAX_AGE and (end is None or checked >= end)):
                        continue
            due.append(symbol)
        if not due:
            return
        try:
            updates = await asyncio.to_thread(self.feed.valuations, due, self.valuations)
        except Exception:
            updates = {}
        self._save_valuations({symbol: updates.get(symbol, {"refresh_failed": True}) for symbol in due})

    async def _fetch_quotes(self, symbols: list[str]):
        if not symbols:
            return
        self.quote_resync.difference_update(symbols)
        deadline = time.monotonic() + QUOTE_RETRY_INTERVAL
        self.quote_retry_at.update(dict.fromkeys(symbols, deadline))
        for item in await asyncio.to_thread(self.feed.quotes, symbols):
            await self._quote(item["symbol"], item["quote"])

    async def _reconcile_subscriptions(self, symbols: list[str]):
        desired = tuple(symbols[:500])
        if desired != self.subscription_target:
            self.subscription_target = desired
            self.subscription_retry_at = 0.0
        if set(desired) == self.feed.symbols or time.monotonic() < self.subscription_retry_at:
            return
        self.subscription_retry_at = time.monotonic() + 1800
        try:
            await asyncio.to_thread(self.feed.subscribe, list(desired))
        except Exception as error:
            if getattr(error, "code", None) != 301605:
                raise
            return
        if set(desired) == self.feed.symbols:
            self.subscription_retry_at = 0.0

    def _quote_targets(self, symbols: list[str], now: datetime) -> list[str]:
        phases = {venue: session_for(now, venue)["session"] for venue in {market_for(s) for s in symbols}}
        due = []
        mono = time.monotonic()
        for symbol in symbols:
            if mono < self.quote_retry_at.get(symbol, 0):
                continue
            quote = self.quotes.get(("live", symbol), {})
            if symbol in self.quote_resync or not quote.get("last") or quote.get("seeded"):
                due.append(symbol)
                continue
            phase = phases[market_for(symbol)]
            if phase in {"regular", "pre", "post", "overnight", "closing_auction"}:
                push_session = "regular" if phase == "closing_auction" else phase
                if mono - self.last_push.get((symbol, push_session), float("-inf")) >= 120:
                    due.append(symbol)
        return due

    async def _sync_account(self):
        account = await asyncio.to_thread(self.feed.account)
        now = utcnow()
        venues = {market_for(symbol) for symbol in self._ordered_symbols()}
        venues.update(market_for(p["symbol"]) for p in account["positions"])
        active = any(session_for(now, venue)["session"] not in {"closed", "unknown"} for venue in venues)
        interval = ACCOUNT_ACTIVE_INTERVAL if active else ACCOUNT_CLOSED_INTERVAL
        self.account_retry_at = time.monotonic() + interval
        current = {a.symbol: a.model_dump() for a in self.portfolio("live")}
        seen = set()
        for incoming in account["positions"]:
            old = current.get(incoming["symbol"], Allocation(symbol=incoming["symbol"]).model_dump())
            current[incoming["symbol"]] = {**old, **incoming, "watch_only": False}
            seen.add(incoming["symbol"])
        for symbol, old in current.items():
            if symbol not in seen:
                old.update(broker_quantity=0, available_quantity=0, watch_only=True)
        self.store.set("portfolio:live", list(current.values()))
        self.store.set("account:live", {"net_assets": account["net_assets"], "cash": account["cash"],
                                        "net_assets_by_currency": account.get("net_assets_by_currency", {})})
        self.unsupported = account["unsupported"]
        self.last_sync = utcnow().isoformat()
        await self._sync_watchlist()

    async def _sync_watchlist(self, force: bool = False):
        if (
            (not force and (not self.settings.sync_watchlist or time.monotonic() < self.watchlist_retry_at))
            or self.feed is None
            or not hasattr(self.feed, "watchlist")
        ):
            return
        self.watchlist_retry_at = time.monotonic() + WATCHLIST_INTERVAL
        try:
            payload = await asyncio.to_thread(self.feed.watchlist)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.watchlist_sync_error = f"自选同步失败（{type(error).__name__}）"
            return
        current = {a.symbol: a.model_dump() for a in self.portfolio("live")}
        seen = set()
        for sec in payload.get("securities", []):
            sym = sec["symbol"]
            seen.add(sym)
            groups = list(sec.get("groups", []))
            if sym in current:
                old = current[sym]
                current[sym] = {
                    **old,
                    "name": old.get("name") or sec.get("name", ""),
                    "in_watchlist": True,
                    "watchlist_groups": groups,
                }
            else:
                current[sym] = Allocation(
                    symbol=sym,
                    name=sec.get("name", ""),
                    watch_only=True,
                    watch_sleeve="long",
                    in_watchlist=True,
                    watchlist_groups=groups,
                    manual_watch=False,
                ).model_dump()
        cleaned = {}
        for sym, item in current.items():
            if sym not in seen:
                item["in_watchlist"] = False
                item["watchlist_groups"] = []
                if (
                    item.get("broker_quantity", 0) == 0
                    and not item.get("manual_watch")
                    and not item.get("favorite")
                    and item.get("long_stop_price") is None
                    and item.get("long_target_price") is None
                ):
                    continue
            cleaned[sym] = item
        groups = [g for g in payload.get("groups", []) if g.get("symbols")]
        self.store.set("portfolio:live", list(cleaned.values()))
        self.watchlist_groups = groups
        self.watchlist_unsupported = list(payload.get("unsupported", []))
        self.watchlist_sync_error = ""
        self.last_watchlist_sync = utcnow().isoformat()
        self.store.set("watchlist-groups:live", self.watchlist_groups)
        self.store.set("watchlist-last-sync:live", self.last_watchlist_sync)

    async def sync_watchlist_now(self) -> dict:
        if self.settings.mode == "demo":
            groups = demo.watchlist_groups()
            watchlist_count = sum(1 for a in self.portfolio("demo") if a.in_watchlist)
            return {
                "ok": True,
                "mode": "demo",
                "groups_count": len(groups),
                "watchlist_count": watchlist_count,
                "unsupported_count": 0,
                "last_sync": None,
                "message": "演示模式已载入示例自选分组；切换实盘后将自动同步您的 LongPort 账号自选股单",
            }
        if self.feed is None:
            self.reconnect_at = 0
            self.last_probe = 0
            return {
                "ok": False,
                "mode": "live",
                "message": "尚未连接到 LongPort，请先在设置中配置凭据并切换为实盘",
            }
        async with self.broker_sync_lock:
            if self.feed is None or self.settings.mode != "live":
                return {"ok": False, "mode": "live", "message": "当前没有可用的长桥连接"}
            # An explicit request refreshes only the watchlist. New symbols are picked up by the scheduler.
            await self._sync_watchlist(force=True)
        if self.watchlist_sync_error:
            return {
                "ok": False,
                "mode": "live",
                "message": self.watchlist_sync_error,
                "last_sync": self.last_watchlist_sync,
            }
        self.next_history_check = 0.0
        self.last_probe = 0.0
        watchlist_count = sum(1 for a in self.portfolio("live") if a.in_watchlist)
        unsupported_count = len(self.watchlist_unsupported)
        msg = f"已同步 {len(self.watchlist_groups)} 个自选分组，共 {watchlist_count} 只标的"
        if unsupported_count:
            msg += f"（已忽略 {unsupported_count} 个暂不支持或无效的代码）"
        return {
            "ok": True,
            "mode": "live",
            "groups_count": len(self.watchlist_groups),
            "watchlist_count": watchlist_count,
            "unsupported_count": unsupported_count,
            "last_sync": self.last_watchlist_sync,
            "message": msg,
        }

    async def _poll(self):
        async with self.broker_sync_lock:
            if self.feed is None or self.settings.mode != "live":
                return
            if time.monotonic() >= self.account_retry_at:
                await self._sync_account()
            else:
                await self._sync_watchlist()
            symbols = self._ordered_symbols("live")
            self.quote_resync.intersection_update(symbols)
            await self._fetch_quotes(self._quote_targets(symbols, utcnow()))
            await self._reconcile_subscriptions(symbols)
            await self._refresh_valuations(symbols)
        if self.settings.mode == "live" and not self.quote_resync:
            node_note = f"（{self.broker_domain}）" if self.broker_domain else ""
            self.status, self.detail = "live", f"数据同步正常{node_note}"
            self.failures = 0

    @staticmethod
    def _merge_extended_maps(old_ext: dict | None, new_ext: dict | None) -> dict:
        """按盘外分段（overnight/pre/post）合并报价，拒绝乱序旧时间戳回退。"""
        merged: dict[str, dict] = {
            k: dict(v) for k, v in (old_ext or {}).items() if isinstance(v, dict)
        }
        for key, incoming in (new_ext or {}).items():
            if not isinstance(incoming, dict):
                continue
            prev = merged.get(key)
            if prev and prev.get("timestamp") and incoming.get("timestamp"):
                try:
                    if datetime.fromisoformat(incoming["timestamp"]) < datetime.fromisoformat(prev["timestamp"]):
                        continue
                except ValueError:
                    pass
            base = dict(prev) if prev else {}
            for field, val in incoming.items():
                if val is not None:
                    base[field] = val
            merged[key] = base
        return merged

    async def _extended_quote(self, symbol: str, session_key: str, ext_quote: dict):
        """接收夜盘/盘前/盘后实时推送，仅更新独立 extended 字段，绝不修改常规主价或触发常规盘计划价穿越。"""
        mode = "live"
        if self.settings.mode != mode or market_for(symbol) != US or session_key not in {"overnight", "pre", "post"}:
            return
        try:
            last = float(ext_quote.get("last"))
            if not math.isfinite(last) or last <= 0:
                return
        except (TypeError, ValueError):
            return
        old = dict(self.quotes.get((mode, symbol), {}))
        cleaned = dict(ext_quote)
        cleaned["last"] = last
        if cleaned.get("prev_close") is None and old.get("last"):
            cleaned["prev_close"] = old["last"]
        old["extended"] = self._merge_extended_maps(old.get("extended"), {session_key: cleaned})
        self.quotes[(mode, symbol)] = old

    def _fallback_prev_close(self, mode: str, symbol: str, trade_day) -> float | None:
        """跨交易日实时推送缺少 prev_close 时，从本机已确认常规日线回退取上一交易日收盘。"""
        with self.frame_lock:
            frame = self.frames.get((mode, symbol, "day"))
        if frame is None or frame.empty:
            return None
        reg = frame[frame["session"] == "regular"] if "session" in frame.columns else frame
        if reg.empty:
            return None
        try:
            dates = reg["timestamp"].dt.tz_convert(market_for(symbol).timezone).dt.date
            prior = reg[dates < trade_day]
            if prior.empty:
                return None
            val = float(prior.iloc[-1]["close"])
            return val if math.isfinite(val) and val > 0 else None
        except Exception:
            return None

    async def _quote(self, symbol: str, quote: dict):
        mode = "live"
        if self.settings.mode != mode:
            return
        old = self.quotes.get((mode, symbol), {})
        zone = market_for(symbol).timezone
        merged_ext = self._merge_extended_maps(old.get("extended"), quote.get("extended"))
        value = {**old, **quote}
        if not quote.get("seeded"):
            value.pop("seeded", None)
        if merged_ext:
            value["extended"] = merged_ext
        try:
            last = float(value.get("last"))
            if not math.isfinite(last) or last <= 0:
                last = None
        except (ValueError, TypeError):
            last = None
        value["last"] = last
        try:
            stamp = datetime.fromisoformat(quote["timestamp"])
            if old.get("timestamp"):
                previous = datetime.fromisoformat(old["timestamp"])
                if stamp < previous:
                    # 常规主价不回退，但若有更新的盘外行情仍可保留
                    if merged_ext and merged_ext != old.get("extended"):
                        self.quotes[(mode, symbol)] = {**old, "extended": merged_ext}
                    return  # Late delivery must not rewind price crossing state or the displayed quote.
                if stamp.astimezone(zone).date() != previous.astimezone(zone).date():
                    # 跨交易日时清理上一交易日的盘中 OHLCV，避免旧日开高低混入新一日实时 K 线
                    for k in ("open", "high", "low", "volume", "turnover"):
                        if quote.get(k) is None:
                            value.pop(k, None)
                    if "prev_close" not in quote:
                        fallback = self._fallback_prev_close(mode, symbol, stamp.astimezone(zone).date())
                        if fallback is not None:
                            value["prev_close"] = fallback
                        else:
                            value.pop("prev_close", None)
                            self.quote_resync.add(symbol)
                else:
                    # 同交易日内合并盘中 OHLCV：保留已有开盘价，高低价与成交量不因缺失字段回退
                    if value.get("open") is None and old.get("open") is not None:
                        value["open"] = old["open"]
                    for k, fn in (("high", max), ("low", min)):
                        cand = [x for x in (old.get(k), quote.get(k), last) if isinstance(x, (int, float)) and math.isfinite(x) and x > 0]
                        if cand:
                            value[k] = fn(cand)
                    for k in ("volume", "turnover"):
                        cand = [x for x in (old.get(k), quote.get(k)) if isinstance(x, (int, float)) and math.isfinite(x) and x >= 0]
                        if cand:
                            value[k] = max(cand)
            elif "prev_close" not in quote and value.get("prev_close") is None:
                fallback = self._fallback_prev_close(mode, symbol, stamp.astimezone(zone).date())
                if fallback is not None:
                    value["prev_close"] = fallback
                else:
                    self.quote_resync.add(symbol)
            fresh = 0 <= (utcnow() - stamp).total_seconds() <= 120
        except (ValueError, TypeError, KeyError):
            fresh = False
        self.quotes[(mode, symbol)] = value
        if not fresh or last is None or str(value.get("trade_status", "normal")).lower() != "normal":
            return
        for allocation in self.portfolio():
            if allocation.symbol != symbol or not allocation.reconciled or "long" not in allocation.sleeves():
                continue
            for kind, level in zip(("stop", "target"), allocation.long_levels()):
                if level is None:
                    continue
                event = self.engine.price(
                    symbol,
                    "long",
                    value["last"],
                    level,
                    kind,
                    value["timestamp"],
                    mode,
                    value.get("session", "regular"),
                )
                if event:
                    await self.on_events([event])

    async def _closing_digest(self):
        if self.settings.mode != "live" or self.settings.pause_ordinary:
            return
        now = utcnow()
        for venue in (US, HK, CN):
            cal = calendar(venue)
            day = now.astimezone(venue.timezone).date().isoformat()
            if day not in cal.sessions:
                continue
            close = cal.session_close(day).to_pydatetime() + venue.closing_auction
            key = f"closing-digest:{day}" if venue == US else f"closing-digest:{venue.code}:{day}"
            if now.timestamp() < close.timestamp() + 600 or self.store.get(key):
                continue
            allocations = [a for a in self.portfolio() if market_for(a.symbol) == venue and "long" in a.sleeves()]
            if not allocations:
                continue
            lines = [f"{a.symbol} {self.stock(a)['long_plan']['status']}" for a in allocations]
            event = EventEngine._event(
                "live", "PORTFOLIO" if venue == US else f"PORTFOLIO.{venue.code}", "long", "day", "regular", close.isoformat(),
                "closing_digest", "info", f"{venue.name}长期仓收盘摘要", "；".join(lines)[:350],
                None, [], False, "digest-1.0.0",
            )
            self.store.event(event)
            self.notifications.enqueue(event, self.settings.desktop_notifications, self.settings.qq.enabled)
            self.store.set(key, True)

    async def _stop_broker_workers(self):
        workers = [task for task in (self.broker_sync_task, self.history_backfill_task) if task is not None]
        for task in workers:
            task.cancel()
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        self.broker_sync_task = self.history_backfill_task = None

    async def run(self):
        while True:
            try:
                if self.active_mode != self.settings.mode:
                    await self._stop_broker_workers()
                    if self.feed:
                        self.feed.close()
                        self.feed = None
                    self.active_mode = self.settings.mode
                    while not self.queue.empty():
                        self.queue.get_nowait()
                    self.reconnect_at = 0
                    self.account_retry_at = self.watchlist_retry_at = 0
                    self.quote_resync.clear()
                    self.last_push.clear()
                    if self.settings.mode == "demo":
                        await asyncio.to_thread(self.prepare_demo)
                if self.settings.mode == "live":
                    if self.feed and self.feed.renew_at and time.time() >= self.feed.renew_at:
                        await self._stop_broker_workers()
                        self.feed.close()
                        self.feed = None
                        self.reconnect_at = 0
                    if self.feed is None and time.monotonic() >= self.reconnect_at:
                        self.reconnect_at = time.monotonic() + 30
                        await self._connect()
                    for _ in range(min(self.queue.qsize(), 200)):
                        item = self.queue.get_nowait()
                        symbol = item["symbol"]
                        self.last_push[(symbol, item.get("session", "regular"))] = time.monotonic()
                        if item["type"] == "quote":
                            await self._quote(symbol, item["quote"])
                        elif item["type"] == "extended_quote":
                            await self._extended_quote(symbol, item["session"], item["quote"])
                    if self.broker_sync_task and self.broker_sync_task.done():
                        completed, self.broker_sync_task = self.broker_sync_task, None
                        completed.result()
                    if self.history_backfill_task and self.history_backfill_task.done():
                        completed, self.history_backfill_task = self.history_backfill_task, None
                        completed.result()
                    mono = time.monotonic()
                    if self.feed and self.broker_sync_task is None and mono - self.last_probe >= SYNC_INTERVAL:
                        self.last_probe = mono
                        self.broker_sync_task = asyncio.create_task(self._poll())
                    if self.feed and mono >= self.next_history_check:
                        self._start_history(self._ordered_symbols())
                    await self._closing_digest()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.failures += 1
                self.status = "degraded"
                if self.broker_domain:
                    self.failed_domain = self.broker_domain
                code = getattr(error, "code", None)
                if code == 301606:
                    self.detail = "长桥请求限流，后台同步将在冷却后恢复"
                    self.last_probe = time.monotonic() + 30
                    await asyncio.sleep(0.25)
                    continue
                if isinstance(error, OAuthError):
                    self.detail = str(error)
                elif code == 401004:
                    self.detail = "长桥认证失败（401004），请重新登录或核对 API Key 签发网站"
                elif code == 403308:
                    self.detail = "长桥授权缺少所需权限（403308），请核对账户读取及自选股授权"
                elif isinstance(code, int):
                    self.detail = f"长桥请求失败（错误码 {code}），正在重试"
                elif isinstance(error, (TypeError, AttributeError, ValueError)):
                    self.detail = f"本机数据处理出错（{type(error).__name__}），正在重试"
                else:
                    self.detail = f"数据同步失败（{type(error).__name__}），正在重试"
                await self._stop_broker_workers()
                if self.feed:
                    self.feed.close()
                    self.feed = None
                self.reconnect_at = time.monotonic() + min(120, self.failures * 15)
            await asyncio.sleep(0 if not self.queue.empty() else 0.25)

    async def stop(self):
        terminate_active_workers()
        for task in self.tasks:
            task.cancel()
        bg_tasks = list(self.script_job_tasks.values())
        bg_tasks.extend(task for _, task, _ in self.workbench_pending.values())
        for task in bg_tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, *bg_tasks, return_exceptions=True)
        await self.scheduler.close()
        self.script_job_tasks.clear()
        await self._stop_broker_workers()
        if self.feed:
            self.feed.close()
        await self.notifications.close()
        self.store.close()

    # ------------------------------------------------------------------
    # 阶段 3：策略组合模拟管理、回测按需只读补数与独立回测缓存清理
    # ------------------------------------------------------------------
    def _strategy_portfolios_key(self, mode: str | None = None) -> str:
        return f"strategy_portfolios:{mode or self.settings.mode}"

    def strategy_portfolios(self, mode: str | None = None) -> list[dict]:
        """读取独立于实盘持仓的模拟策略组合列表（strategy_portfolios:{mode}）。"""
        raw = self.store.get(self._strategy_portfolios_key(mode), []) or []
        out: list[dict] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            cleaned = {k: v for k, v in item.items() if k != "custom_script"}
            if cleaned.get("default_strategy_id") == "custom_script":
                cleaned["default_strategy_id"] = "wave_pullback"
            raw_items = cleaned.get("items")
            if isinstance(raw_items, list):
                norm_raw = []
                for it in raw_items:
                    if not isinstance(it, dict):
                        continue
                    c_it = {k: v for k, v in it.items() if k != "custom_script"}
                    if c_it.get("strategy_id") == "custom_script":
                        c_it["strategy_id"] = None
                    norm_raw.append(c_it)
                cleaned["items"] = norm_raw
            try:
                out.append(StrategyPortfolio.model_validate(cleaned).model_dump())
            except ValueError:
                continue
        out.sort(key=lambda p: p.get("updated_at", 0.0), reverse=True)
        return out

    def save_strategy_portfolio(
        self,
        portfolio: StrategyPortfolio,
        *,
        portfolio_id: str | None = None,
        mode: str | None = None,
    ) -> dict:
        """创建或更新模拟策略组合，严禁触碰实盘 portfolio:{mode}。"""
        from uuid import uuid4

        existing = self.strategy_portfolios(mode)
        target_id = (portfolio_id or portfolio.id or "").strip() or str(uuid4())[:12]
        now_ts = time.time()

        norm_items: list[StrategyPortfolioItem] = []
        seen: set[str] = set()
        for it in portfolio.items:
            sym = normalize_symbol(it.symbol)
            if sym in seen:
                continue
            seen.add(sym)
            norm_items.append(
                StrategyPortfolioItem(
                    symbol=sym,
                    weight=round(float(it.weight), 4),
                    strategy_id=it.strategy_id,
                    strategy_version=it.strategy_version,
                    effective_start_date=it.effective_start_date,
                    effective_end_date=it.effective_end_date,
                )
            )
        if not norm_items:
            raise ValueError("组合中至少需要 1 只有效证券代码")
        if portfolio.weight_mode == "custom" and sum(it.weight for it in norm_items) > 1.001:
            raise ValueError("自定义权重总和不能超过 100%")

        prev = next((p for p in existing if p["id"] == target_id), None)
        saved = StrategyPortfolio(
            id=target_id,
            name=portfolio.name.strip(),
            description=portfolio.description.strip(),
            default_strategy_id=portfolio.default_strategy_id,
            weight_mode=portfolio.weight_mode,
            rebalance=portfolio.rebalance,
            start_date=portfolio.start_date,
            end_date=portfolio.end_date,
            items=norm_items,
            created_at=float(prev["created_at"]) if prev else now_ts,
            updated_at=now_ts,
        ).model_dump()

        updated = [p for p in existing if p["id"] != target_id]
        updated.insert(0, saved)
        self.store.set(self._strategy_portfolios_key(mode), updated[:40])
        return saved

    def delete_strategy_portfolio(self, portfolio_id: str, *, mode: str | None = None) -> bool:
        existing = self.strategy_portfolios(mode)
        remaining = [p for p in existing if p["id"] != portfolio_id]
        if len(remaining) == len(existing):
            return False
        self.store.set(self._strategy_portfolios_key(mode), remaining)
        return True

    def backtest_catalog(self) -> dict:
        return {
            "version": BACKTEST_VERSION,
            "strategies": STRATEGY_CATALOG,
            "overlays": OVERLAY_SPECS,
            "fee_models": [{"id": k, "label": v} for k, v in FEE_MODEL_LABELS.items()],
            "fee_schedules": FEE_SCHEDULES,
            "custom_fee_fields": {
                k: {"min": v[0], "max": v[1], "unit": v[2], "label": v[3]}
                for k, v in CUSTOM_FEE_FIELD_SPECS.items()
            },
            "share_roundings": [{"id": k, "label": v} for k, v in SHARE_ROUNDING_LABELS.items()],
            "defaults": {
                "initial_capital": DEFAULT_INITIAL_CAPITAL,
                "fee_model": DEFAULT_FEE_MODEL,
                "share_rounding": DEFAULT_SHARE_ROUNDING,
            },
            "slippage_modes": [{"id": k, "label": v} for k, v in SLIPPAGE_MODE_LABELS.items()],
            "disclaimer": BACKTEST_DISCLAIMER,
        }

    def _lot_sizes_lookup(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for sym, val in (self.valuations or {}).items():
            if isinstance(val, dict):
                ls = val.get("lot_size")
                if isinstance(ls, (int, float)) and int(ls) > 0:
                    out[sym] = int(ls)
        return out

    def _get_script_worker_sem(self) -> asyncio.Semaphore:
        if self._script_worker_sem is None:
            self._script_worker_sem = asyncio.Semaphore(2)
        return self._script_worker_sem

    def _sync_simulation_generation(self):
        generation = self.store.get("simulation-generation", 0)
        if self._cache_generation != generation:
            self.horizon_prepared_cache.clear()
            self.horizon_result_cache.clear()
            self.backtest_result_cache.clear()
            self.python_result_cache.clear()
            self._cache_warn_cache = None
            self._cache_generation = generation

    def _cached_simulation(self, memory, kind, key):
        with self.frame_lock, self.store.lock:
            self._sync_simulation_generation()
            if not current(self.store):
                return None
            value = memory.pop(key, None)
            if value is not None:
                self.store.touch_sim_cache(kind + ":", key)
            else:
                value = self.store.get_sim_cache(kind + ":", key)
            if not value or not value.get("available"):
                return None
            if len(memory) >= 32:
                memory.pop(next(iter(memory)))
            memory[key] = value
            return value

    def _cache_simulation(self, memory, kind, key, result, limit):
        if not result.get("available"):
            return
        with self.frame_lock, self.store.lock:
            self._sync_simulation_generation()
            if not current(self.store):
                return
            self.store.put_sim_cache(kind + ":", kind + "-index", key, result, max_entries=limit)
            retained = set(self.store.get(kind + "-index", []))
            for obsolete in memory.keys() - retained:
                memory.pop(obsolete)
            if key in retained:
                if len(memory) >= 32:
                    memory.pop(next(iter(memory)))
                memory[key] = dict(result)
            self._cache_warn_cache = None

    def backtest_cache_stats(self) -> dict:
        live_stat = self.store.bar_source_stats("backtest-live")
        demo_stat = self.store.bar_source_stats("backtest-demo")
        sim_stat = self.store.sim_cache_stats()
        with self.frame_lock:
            mem_counts = {
                "builtin": len(self.backtest_result_cache),
                "python": len(self.python_result_cache),
                "horizons": len(self.horizon_result_cache),
                "prepared": len(self.horizon_prepared_cache),
            }
        total_bytes = live_stat["bytes_estimate"] + demo_stat["bytes_estimate"] + sim_stat["bytes_estimate"]
        total_mb = round(total_bytes / (1024 * 1024), 2)
        return {
            "live": live_stat,
            "demo": demo_stat,
            "sim_cache": {**sim_stat, "memory": mem_counts},
            "total_rows": live_stat["rows"] + demo_stat["rows"],
            "total_symbols": live_stat["symbols"] + demo_stat["symbols"],
            "total_bytes_estimate": total_bytes,
            "total_mb_estimate": total_mb,
            "warn_threshold_mb": BACKTEST_CACHE_WARN_MB,
            "over_limit": total_bytes >= BACKTEST_CACHE_WARN_MB * 1024**2,
        }

    def backtest_cache_warning_summary(self, *, force: bool = False) -> dict:
        """返回回测与持久化仿真缓存占用是否超过 512 MB 阈值（20 秒轻量缓存）。"""
        now_mono = time.monotonic()
        with self.frame_lock:
            cached = self._cache_warn_cache
            if not force and cached is not None and (now_mono - cached[0]) < 20.0:
                return dict(cached[1])
        stats = self.backtest_cache_stats()
        summary = {
            "total_mb": stats["total_mb_estimate"],
            "threshold_mb": stats["warn_threshold_mb"],
            "over_limit": stats["over_limit"],
        }
        with self.frame_lock:
            self._cache_warn_cache = (now_mono, summary)
        return dict(summary)

    def clear_backtest_cache(self) -> dict:
        """清空回测临时 K 线缓存、持久化仿真结果快照及全部内存回测缓存，保留自选持仓与实验账本元数据。"""
        with self.frame_lock:
            r_live = self.store.clear_bar_source("backtest-live")
            r_demo = self.store.clear_bar_source("backtest-demo")
            r_sim = self.store.clear_simulation_caches()
            self.history_budget.clear_provider_prefix("backtest-live")
            self._sync_simulation_generation()
        return {
            "ok": True,
            "deleted_rows": r_live["deleted_rows"] + r_demo["deleted_rows"],
            "deleted_symbols": r_live["deleted_symbols"] + r_demo["deleted_symbols"],
            "deleted_sim_snapshots": r_sim["deleted_snapshots"],
            "stats": self.backtest_cache_stats(),
        }

    def record_stock_view(self, symbol: str) -> dict:
        """记录用户在单个标的停留 >= 2 秒的有效查看热度，驱动 T1 常看层分层（仅实盘监控列表生效）。"""
        sym = normalize_symbol(symbol)
        mode = self.settings.mode
        known = {a.symbol for a in self.portfolio(mode)}
        if sym not in known:
            raise ValueError("股票不在当前监控列表")
        if mode != "live":
            return {"ok": True, "symbol": sym, "ignored": True}
        entry = self.history_budget.record_view(sym)
        return {"ok": True, "symbol": sym, **entry}

    async def load_stock_history_on_demand(self, symbol: str) -> dict:
        """T2 普通自选懒加载 / T3 跨月冷标的手动按需更新历史 K 线并立刻重建指标。"""
        sym = normalize_symbol(symbol)
        mode = self.settings.mode
        known = {a.symbol for a in self.portfolio(mode)}
        if sym not in known:
            raise ValueError("股票不在当前监控列表")
        if mode != "live":
            return {"ok": True, "symbol": sym, "provider": "demo", "detail": "演示模式已内置完整合成历史日线"}
        self.history_budget.record_view(sym)
        reasons: dict[str, str] = {}
        _, prov, full_replaced = await self._fetch_and_persist_daily(
            sym, "live", action="full", manual=True, reasons_out=reasons
        )
        if prov is None:
            raise ValueError(reasons.get(sym) or "暂未能拉取该标的的历史 K 线，请稍后重试")
        events = await self._rebuild_history(sym, initial=True if full_replaced else False)
        await self.on_events(events)
        prov_label = {"longport": "长桥前复权", "eastmoney": "东方财富前复权", "tencent": "腾讯前复权"}.get(prov, prov)
        return {
            "ok": True,
            "symbol": sym,
            "provider": prov,
            "detail": f"已通过 {prov_label} 更新 {sym} 历史日线",
        }

    def history_governance_status(self) -> dict:
        """返回本月长桥历史额度、T0–T3 分层分布、多源占比与可选自选分组列表。"""
        mode = self.settings.mode
        now = utcnow()
        allocs = self.portfolio(mode)
        _, local_map, local_last_dates = self._live_tier_map(now, allocs=allocs, mode=mode)
        with self.frame_lock:
            quota_snapshot = dict(self.history_quota)
        summary = self.history_budget.summary_status(
            allocs,
            self.settings.history,
            has_local_bars=local_map,
            local_last_dates=local_last_dates,
            quota_blocked=quota_snapshot,
            now=now,
        )
        groups = [
            g["name"]
            for g in (self.watchlist_groups if mode == "live" else demo.watchlist_groups())
            if isinstance(g, dict) and g.get("name")
        ]
        return {
            **summary,
            "mode": mode,
            "available_groups": list(dict.fromkeys(groups)),
        }

    def _names_lookup(self, mode: str) -> dict[str, str]:
        out: dict[str, str] = {
            "SPY.US": "标普500 ETF",
            "QQQ.US": "纳指100 ETF",
            "IEF.US": "美国7-10年国债 ETF",
            "RSP.US": "标普500等权 ETF",
            "IWM.US": "罗素2000 ETF",
            "SOXX.US": "半导体行业 ETF",
            "GLD.US": "黄金 ETF",
            "TLT.US": "20年+美债 ETF",
            "IBIT.US": "比特币现货 ETF",
            **ASIAN_REFERENCE_NAMES,
        }
        for sym, cname, *_ in demo.DEMO_NAMES:
            out.setdefault(sym, cname)
        for item in self.portfolio(mode):
            if item.name:
                out[item.symbol] = item.name
        return out

    async def _enrich_history(self, bars, sym, src, now, venue):
        frame = await compute_thread(enrich, bars, "day", now, self.settings.rules, venue)
        self._mark_history_source(frame, src, sym)
        return frame

    def _mark_history_source(self, frame, src, sym):
        provider = self.history_budget.provider_record(src, sym) or {}
        frame.attrs["history_source"] = (self.store._bar_source(src), provider.get("provider", ""))

    async def ensure_backtest_frame(
        self,
        symbol: str,
        *,
        mode: str | None = None,
        reasons_out: dict[str, str] | None = None,
    ):
        """只读获取并缓存回测用前复权日线（唯一回测补数入口，绝不写入实盘持仓或改变自选池）。"""
        sym = normalize_symbol(symbol)
        active_mode = mode or self.settings.mode
        venue = market_for(sym)
        now = utcnow()

        # 1) 优先复用内存中已富化的看盘/宏观日线
        with self.frame_lock:
            mem = self.frames.get((active_mode, sym, "day"))
            if mem is not None and len(mem) >= 60:
                return mem
            bm = self.macro_frames.get((active_mode, sym))
            if bm is not None and len(bm) >= 60:
                return bm

        # 2) 检查 SQLite 已有前复权缓存（live / macro / backtest）
        bt_source = "backtest-live" if active_mode == "live" else "backtest-demo"
        stale_bt_bars: list[dict] | None = None
        for src in (active_mode, f"macro-{active_mode}", bt_source):
            bars = self.store.bars(src, sym, "day", count=2000)
            if len(bars) >= 60:
                # 实盘回测临时分区仅走免代理公开源（东财/腾讯），绝不调用长桥；末根超 5 日时尝试刷新，失败优雅回退缓存
                can_refresh_bt = bool(self.settings.history.public_fallback_enabled)
                if src == "backtest-live" and active_mode == "live" and can_refresh_bt:
                    try:
                        last_dt = datetime.fromisoformat(str(bars[-1]["timestamp"]).replace("Z", "+00:00"))
                        if (now - last_dt).days > 5:
                            stale_bt_bars = bars
                            break
                    except (KeyError, ValueError, TypeError):
                        pass
                return await self._enrich_history(bars, sym, src, now, venue)

        # 3) 演示模式按需生成 1,000 根确定性合成日线并缓存至 backtest-demo
        if active_mode == "demo":
            bars = (
                demo.make_benchmark_bars(sym, now)
                if sym in demo.DEMO_BENCHMARKS
                else demo.make_bars(sym, "day", now)
            )
            if bars:
                if current(self.store):
                    self.store.replace_bars("backtest-demo", sym, "day", bars)
                return await self._enrich_history(bars, sym, bt_source, now, venue)
            if reasons_out is not None:
                reasons_out[sym] = "演示合成数据生成失败"
            return None

        # 4) 实盘模式统一走多源只读历史引擎（优先免代理直连源分流，严禁跨源混拼，零消耗实盘自选）
        _, prov_used, _ = await self._fetch_and_persist_daily(
            sym, "backtest-live", action="full", manual=True, reasons_out=reasons_out
        )
        if prov_used is not None:
            fresh_bars = self.store.bars("backtest-live", sym, "day", count=2000)
            if len(fresh_bars) >= 60:
                return await self._enrich_history(fresh_bars, sym, bt_source, now, venue)
        if stale_bt_bars is not None:
            return await self._enrich_history(stale_bt_bars, sym, bt_source, now, venue)
        return None

    def _resolve_backtest_request(self, req: BacktestRequest, mode: str) -> BacktestRequest:
        if req.items:
            return req
        if req.portfolio_id:
            found = next((p for p in self.strategy_portfolios(mode) if p["id"] == req.portfolio_id), None)
            if not found:
                raise ValueError("未找到指定的模拟策略组合")
            fields_set = req.model_fields_set
            updates: dict[str, object] = {
                "name": req.name or found["name"],
                "items": [StrategyPortfolioItem.model_validate(it) for it in found["items"]],
            }
            if "strategy_id" not in fields_set:
                updates["strategy_id"] = found["default_strategy_id"]
            if "weight_mode" not in fields_set:
                updates["weight_mode"] = found["weight_mode"]
            if "rebalance" not in fields_set:
                updates["rebalance"] = found["rebalance"]
            if "start_date" not in fields_set and found.get("start_date"):
                updates["start_date"] = found["start_date"]
            if "end_date" not in fields_set and found.get("end_date"):
                updates["end_date"] = found["end_date"]
            return req.model_copy(update=updates)
        raise ValueError("请至少选择 1 只标的或指定一个已保存组合")

    async def _collect_backtest_inputs(
        self,
        requests: list[BacktestRequest],
        mode: str,
        *,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ):
        def _emit(pct: int, stage: str, detail: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(int(pct), stage, detail)
                except Exception:
                    pass

        symbols: list[str] = []
        need_macro = False
        benchmarks: set[str] = {"SPY.US"}
        for r in requests:
            for it in r.items:
                sym = normalize_symbol(it.symbol)
                if sym not in symbols:
                    symbols.append(sym)
            if r.benchmark == "QQQ.US":
                benchmarks.add("QQQ.US")
            elif r.benchmark == "60_40":
                benchmarks.add("IEF.US")
            if r.overlays.macro_headwind_defense or r.use_dtb3_rf or r.cash_interest:
                need_macro = True

        frames_by_symbol: dict[str, object] = {}
        missing_reasons: dict[str, str] = {}
        total_syms = max(1, len(symbols))
        for idx, sym in enumerate(symbols, start=1):
            _emit(10 + int(35 * (idx - 1) / total_syms), "拉取行情", f"加载标的日线 ({idx}/{total_syms})：{sym}")
            frame = await self.ensure_backtest_frame(sym, mode=mode, reasons_out=missing_reasons)
            if frame is not None:
                frames_by_symbol[sym] = frame

        _emit(48, "加载基准", "准备基准与宏观数据")
        benchmark_frames: dict[str, object] = {}
        with self.frame_lock:
            for bm_sym, bm_df in self.macro_frames.items():
                if bm_sym[0] == mode and bm_df is not None and not bm_df.empty:
                    benchmark_frames[bm_sym[1]] = bm_df
        for bm_sym in benchmarks:
            if bm_sym not in benchmark_frames:
                bm_df = await self.ensure_backtest_frame(bm_sym, mode=mode)
                if bm_df is not None:
                    benchmark_frames[bm_sym] = bm_df

        fred_bundle = None
        if need_macro:
            if mode == "demo":
                fred_bundle = demo_fred_bundle(utcnow())
            else:
                fred_bundle = self.store.get("macro-fred:live")
        return frames_by_symbol, benchmark_frames, fred_bundle, missing_reasons

    def _freeze_request(self, req):
        frozen = req.model_copy(deep=True)
        if getattr(frozen, "script_file", None) and not (frozen.script_code or "").strip():
            code, _, _ = resolve_script_source(
                self.store.directory, script_file=frozen.script_file, strategies_root=self.strategies_directory()
            )
            frozen.script_code = code
        return frozen

    @with_execution_config
    @scheduled
    async def run_backtest_job(
        self,
        req: BacktestRequest,
        *,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ) -> dict:
        def _emit(pct: int, stage: str, detail: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(int(pct), stage, detail)
                except Exception:
                    pass

        mode = self.settings.mode
        resolved = self._resolve_backtest_request(req, mode)
        if issue := execution_issue([it.symbol for it in resolved.items], resolved.session_mode, resolved.capital_currency):
            return issue
        frames_by_symbol, benchmark_frames, fred_bundle, missing_reasons = await self._collect_backtest_inputs(
            [resolved], mode, progress_cb=progress_cb
        )
        names = self._names_lookup(mode)
        lot_sizes = self._lot_sizes_lookup()

        # 构造严格因果仿真缓存键：同一策略/参数/标的/时间区间且底层行情与宏观未变化时直接读取，免重复计算
        sym_sigs = {sym: self._frame_fingerprint(frames_by_symbol.get(sym)) for sym in sorted(frames_by_symbol)}
        bm_sigs = {sym: self._frame_fingerprint(benchmark_frames.get(sym)) for sym in sorted(benchmark_frames)}
        bt_key_payload = json.dumps(
            {
                "v": BACKTEST_VERSION,
                "mode": mode,
                "rules": self.settings.rules.model_dump(),
                "req": resolved.model_dump(),
                "sym_sigs": sym_sigs,
                "bm_sigs": bm_sigs,
                "fred_sig": self._fred_content_signature(fred_bundle, mode=mode),
                "lot_sizes": {s: lot_sizes.get(s) for s in sorted(frames_by_symbol)},
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        bt_cache_key = hashlib.sha256(bt_key_payload.encode("utf-8")).hexdigest()
        cached_bt = self._cached_simulation(self.backtest_result_cache, "bt-sim-cache", bt_cache_key)
        if cached_bt is not None:
            _emit(100, "已完成", "命中相同仿真缓存，已直接读取结果")
            return {**cached_bt, "cached_hit": True}

        _emit(62, "执行回测", f"模拟 {len(frames_by_symbol)} 只标的策略信号与资金曲线")
        result = await compute_thread(
            run_backtest,
            resolved,
            frames_by_symbol,
            benchmark_frames=benchmark_frames,
            fred_bundle=fred_bundle,
            names_by_symbol=names,
            lot_sizes=lot_sizes,
        )
        if missing_reasons:
            result["missing_reasons"] = missing_reasons
            if not result.get("available"):
                details = "；".join(f"{sym}：{msg}" for sym, msg in missing_reasons.items())
                result["reason"] = details
        self._cache_simulation(self.backtest_result_cache, "bt-sim-cache", bt_cache_key, result, 40)
        _emit(100, "已完成", "策略回测完成")
        return result

    @scheduled
    async def compare_backtest_jobs(
        self,
        req: BacktestCompareRequest,
        *,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ) -> dict:
        def _emit(pct: int, stage: str, detail: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(int(pct), stage, detail)
                except Exception:
                    pass

        mode = self.settings.mode
        resolved_runs = [self._resolve_backtest_request(r, mode) for r in req.runs]
        for run in resolved_runs:
            if issue := execution_issue([it.symbol for it in run.items], run.session_mode, run.capital_currency):
                return issue
        frames_by_symbol, benchmark_frames, fred_bundle, missing_reasons = await self._collect_backtest_inputs(
            resolved_runs, mode, progress_cb=progress_cb
        )
        names = self._names_lookup(mode)
        _emit(64, "多方案 PK", f"并行对比 {len(resolved_runs)} 套方案")
        result = await compute_thread(
            compare_backtests,
            resolved_runs,
            frames_by_symbol,
            benchmark_frames=benchmark_frames,
            fred_bundle=fred_bundle,
            names_by_symbol=names, lot_sizes=self._lot_sizes_lookup(),
        )
        if missing_reasons:
            result["missing_reasons"] = missing_reasons
            if not result.get("available"):
                result["reason"] = "；".join(f"{sym}：{msg}" for sym, msg in missing_reasons.items())
        _emit(100, "已完成", "多方案 PK 完成")
        return result

    @staticmethod
    def _fred_content_signature(fred_bundle: dict | None, *, mode: str) -> str | None:
        """构造严格基于 FRED 宏观观测点内容（而非易变 fetched_at）的确定性指纹。"""
        if not isinstance(fred_bundle, dict):
            return None
        raw = json.dumps(fred_bundle.get("series"), sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest()

    @staticmethod
    def _frame_fingerprint(frame) -> tuple:
        import pandas as pd

        if frame is None or frame.empty:
            return (0, "")
        digest = hashlib.sha256(str(list(zip(frame.columns, frame.dtypes))).encode())
        try:
            digest.update(pd.util.hash_pandas_object(frame, index=True).values.tobytes())
        except TypeError:
            digest.update(frame.to_json(date_unit="ns", double_precision=15).encode())
        return len(frame), digest.hexdigest(), frame.attrs.get("history_source", "")

    @with_execution_config
    @scheduled
    async def run_horizon_matrix_job(
        self,
        req: HorizonMatrixRequest,
        *,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ) -> dict:
        """运行多起点、多时间尺度回测矩阵，并在本机复用日线、因果指标与矩阵结果缓存。"""
        def _emit(pct: int, stage: str, detail: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(int(pct), stage, detail)
                except Exception:
                    pass

        mode = self.settings.mode
        resolved = req

        # 支持 bt-2.0.0 自由 Python 策略脚本直跑多起点矩阵
        if resolved.script_file or (resolved.script_code and resolved.script_code.strip()):
            _emit(8, "解析脚本", "校验脚本与多起点标的池")
            s_root = self.strategies_directory()
            code, _, _ = resolve_script_source(
                self.store.directory,
                script_file=resolved.script_file,
                script_code=resolved.script_code,
                strategies_root=s_root,
            )
            ast_info = validate_python_script_ast(code)
            declared_cfg = ast_info.get("declared_config") or {}
            hm_explicit = set(resolved.model_fields_set)
            hm_updates = {k: v for k, v in declared_cfg.items() if k not in hm_explicit and hasattr(resolved, k)}
            if hm_updates:
                resolved = resolved.model_copy(update=hm_updates)
            raw_syms = [normalize_symbol(s) for s in (resolved.symbols or ast_info["declared_universe"])]
            symbols_py = list(dict.fromkeys(s for s in raw_syms if s))[:24]
            if issue := execution_issue(symbols_py, resolved.session_mode, resolved.capital_currency):
                return issue
            if not symbols_py:
                raise ValueError("请指定标的池或在脚本中声明 UNIVERSE = [...]")
            frames_by_symbol_py: dict[str, object] = {}
            total_py = max(1, len(symbols_py))
            for idx, sym in enumerate(symbols_py, start=1):
                _emit(12 + int(28 * (idx - 1) / total_py), "拉取行情", f"加载日线 ({idx}/{total_py})：{sym}")
                fr = await self.ensure_backtest_frame(sym, mode=mode)
                if fr is not None:
                    frames_by_symbol_py[sym] = fr
            bm_py: dict[str, object] = {}
            with self.frame_lock:
                for bm_k, bm_df in self.macro_frames.items():
                    if bm_k[0] == mode and bm_df is not None and not bm_df.empty:
                        bm_py[bm_k[1]] = bm_df
            if "SPY.US" not in bm_py:
                spy_df = await self.ensure_backtest_frame("SPY.US", mode=mode)
                if spy_df is not None:
                    bm_py["SPY.US"] = spy_df
            fred_py = demo_fred_bundle(utcnow()) if mode == "demo" else self.store.get("macro-fred:live")
            req_fields = set(req.model_fields_set)
            lot_sizes_py = self._lot_sizes_lookup()

            # 为 Python 多起点矩阵建立严格因果内存缓存：同脚本/参数/期限/滚动模式直接命中免重算
            hm_py_key_payload = json.dumps(
                {
                    "v": BACKTEST_VERSION,
                    "kind": "python_horizon",
                    "script_file": resolved.script_file,
                    "rules": self.settings.rules.model_dump(),
                    "mode": mode,
                    "code_hash": ast_info.get("code_hash") or "",
                    "symbols": symbols_py,
                    "horizon_months": resolved.horizon_months,
                    "window_mode": resolved.window_mode,
                    "start_date": resolved.start_date,
                    "end_date": resolved.end_date,
                    "min_warmup_bars": resolved.min_warmup_bars,
                    "overrides": {
                        k: getattr(resolved, k)
                        for k in (
                            "cost_bps",
                            "initial_capital",
                            "fee_model",
                            "share_rounding",
                            "slippage_mode",
                            "slippage_bps",
                            "use_dtb3_rf",
                            "cash_interest",
                            "qty_step",
                            "custom_commission_bps",
                            "custom_min_fee",
                            "custom_sell_stamp_bps",
                            "custom_per_share_fee",
                            "custom_fee",
                            "capital_currency",
                            "session_mode",
                        )
                        if k in req_fields
                    },
                    "sym_sigs": {s: self._frame_fingerprint(frames_by_symbol_py.get(s)) for s in sorted(frames_by_symbol_py)},
                    "bm_sigs": {s: self._frame_fingerprint(bm_py.get(s)) for s in sorted(bm_py)},
                    "fred_sig": self._fred_content_signature(fred_py, mode=mode),
                    "lot_sizes": {s: lot_sizes_py.get(s) for s in sorted(frames_by_symbol_py)},
                },
                sort_keys=True,
                ensure_ascii=False,
            )
            hm_py_cache_key = hashlib.sha256(hm_py_key_payload.encode("utf-8")).hexdigest()
            cached_py_hm = self._cached_simulation(self.horizon_result_cache, "horizon-cache", hm_py_cache_key)
            if cached_py_hm is not None:
                _emit(100, "已完成", "命中相同多起点缓存，已直接读取结果")
                return {**cached_py_hm, "cached": True}

            sem = self._get_script_worker_sem()
            if sem.locked():
                _emit(42, "排队等待", "另一项脚本计算进行中，正在等待沙箱并发槽位")
            async with sem:
                _emit(50, "多起点模拟", f"沙箱逐月独立模拟（{len(symbols_py)} 只标的）")
                res_py = await compute_thread(
                    run_python_horizon_matrix,
                    base_dir=self.store.directory,
                    script_file=resolved.script_file,
                    script_code=resolved.script_code,
                    symbols=symbols_py,
                    frames_by_symbol=frames_by_symbol_py,
                    benchmark_frames=bm_py,
                    fred_bundle=fred_py,
                    names_by_symbol=self._names_lookup(mode),
                    horizon_months=resolved.horizon_months,
                    window_mode=resolved.window_mode,
                    cost_bps=resolved.cost_bps if "cost_bps" in req_fields else None,
                    initial_capital=resolved.initial_capital if "initial_capital" in req_fields else None,
                    fee_model=resolved.fee_model if "fee_model" in req_fields else None,
                    share_rounding=resolved.share_rounding if "share_rounding" in req_fields else None,
                    slippage_mode=resolved.slippage_mode if "slippage_mode" in req_fields else None,
                    slippage_bps=resolved.slippage_bps if "slippage_bps" in req_fields else None,
                    use_dtb3_rf=resolved.use_dtb3_rf if "use_dtb3_rf" in req_fields else None,
                    cash_interest=resolved.cash_interest if "cash_interest" in req_fields else None,
                    qty_step=resolved.qty_step if "qty_step" in req_fields else None,
                    custom_commission_bps=resolved.custom_commission_bps if "custom_commission_bps" in req_fields else None,
                    custom_min_fee=resolved.custom_min_fee if "custom_min_fee" in req_fields else None,
                    custom_sell_stamp_bps=resolved.custom_sell_stamp_bps if "custom_sell_stamp_bps" in req_fields else None,
                    custom_per_share_fee=resolved.custom_per_share_fee if "custom_per_share_fee" in req_fields else None,
                    custom_fee=resolved.custom_fee if "custom_fee" in req_fields else None,
                    capital_currency=resolved.capital_currency if "capital_currency" in req_fields else None,
                    session_mode=resolved.session_mode if "session_mode" in req_fields else None,
                    start_date=resolved.start_date,
                    end_date=resolved.end_date,
                    min_warmup_bars=resolved.min_warmup_bars,
                    lot_sizes=lot_sizes_py,
                    strategies_root=s_root,
                )
            res_py["cached"] = False
            self._cache_simulation(self.horizon_result_cache, "horizon-cache", hm_py_cache_key, res_py, 30)
            _emit(100, "已完成", "脚本多起点矩阵完成")
            return res_py
        if not req.symbols and req.portfolio_id:
            found = next((p for p in self.strategy_portfolios(mode) if p["id"] == req.portfolio_id), None)
            if not found:
                raise ValueError("未找到指定的模拟策略组合")
            fields_set = req.model_fields_set
            updates: dict[str, object] = {"symbols": [it["symbol"] for it in found["items"]]}
            if "strategy_id" not in fields_set:
                updates["strategy_id"] = found["default_strategy_id"]
            resolved = req.model_copy(update=updates)

        symbols = list(
            dict.fromkeys(
                normalize_symbol(s)
                for s in (resolved.symbols or [it.symbol for it in resolved.items])
                if normalize_symbol(s)
            )
        )
        if issue := execution_issue(symbols, resolved.session_mode, resolved.capital_currency):
            return issue
        if not symbols:
            raise ValueError("请至少选择 1 只标的进行多起点回测")
        resolved = resolved.model_copy(update={"symbols": symbols})

        need_macro = bool(resolved.overlays.macro_headwind_defense or resolved.use_dtb3_rf or resolved.cash_interest)
        item_sids = {it.strategy_id for it in (resolved.items or []) if it.strategy_id}
        all_sids = {resolved.strategy_id, *item_sids}
        need_wave = bool(all_sids & {"wave_pullback", "wave_breakout", "level_band"})
        need_levels = "level_band" in all_sids
        need_academic = any(
            (
                resolved.overlays.residual_mom_positive,
                resolved.overlays.avoid_fip_jump,
                resolved.overlays.avoid_max5_lottery,
                resolved.overlays.avoid_tug_of_war,
                resolved.overlays.vol_target_sizing,
            )
        ) or (
            "cross_section_rotation" in all_sids
            and str((resolved.strategy_params or {}).get("rank_factor", "mom_12_1")) == "residual_mom"
        )

        frames_by_symbol: dict[str, object] = {}
        missing_reasons: dict[str, str] = {}
        total_syms = max(1, len(symbols))
        for idx, sym in enumerate(symbols, start=1):
            _emit(10 + int(25 * (idx - 1) / total_syms), "拉取行情", f"加载日线 ({idx}/{total_syms})：{sym}")
            frame = await self.ensure_backtest_frame(sym, mode=mode, reasons_out=missing_reasons)
            if frame is not None:
                frames_by_symbol[sym] = frame

        benchmark_frames: dict[str, object] = {}
        with self.frame_lock:
            for bm_sym, bm_df in self.macro_frames.items():
                if bm_sym[0] == mode and bm_df is not None and not bm_df.empty:
                    benchmark_frames[bm_sym[1]] = bm_df
        if "SPY.US" not in benchmark_frames:
            spy_df = await self.ensure_backtest_frame("SPY.US", mode=mode)
            if spy_df is not None:
                benchmark_frames["SPY.US"] = spy_df

        fred_bundle = None
        if need_macro:
            fred_bundle = demo_fred_bundle(utcnow()) if mode == "demo" else self.store.get("macro-fred:live")

        # 构造严格因果缓存键（覆盖标的、复权数据版本、规则与参数版本、脚本、起点、期限与成本）
        lot_sizes = self._lot_sizes_lookup()
        spy_sig = self._frame_fingerprint(benchmark_frames.get("SPY.US"))
        sym_sigs = {sym: self._frame_fingerprint(frames_by_symbol.get(sym)) for sym in symbols}
        fred_sig = self._fred_content_signature(fred_bundle, mode=mode) if need_macro else None
        key_payload = json.dumps(
            {
                "v": BACKTEST_VERSION,
                "mode": mode,
                "rules": self.settings.rules.model_dump(),
                "symbols": symbols,
                "req": resolved.model_dump(),
                "lot_sizes": {s: lot_sizes.get(s) for s in symbols},
                "sym_sigs": sym_sigs,
                "bm_sigs": {s: self._frame_fingerprint(f) for s, f in benchmark_frames.items()},
                "fred_sig": fred_sig,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        cache_key = hashlib.sha256(key_payload.encode("utf-8")).hexdigest()
        cached = self._cached_simulation(self.horizon_result_cache, "horizon-cache", cache_key)
        if cached is not None:
            _emit(100, "已完成", "命中相同多起点缓存，已直接读取结果")
            return {**cached, "cached": True}

        # 复用单标的因果预计算（切换 3/6/12/24/36/60/120 月与滚动/不重叠不重算波浪与学术因子）
        prepared_override: dict[str, object] = {}
        spy_frame = benchmark_frames.get("SPY.US")
        total_prep = max(1, len(frames_by_symbol))
        for idx, (sym, frame) in enumerate(frames_by_symbol.items(), start=1):
            _emit(38 + int(28 * (idx - 1) / total_prep), "计算特征", f"预计算指标 ({idx}/{total_prep})：{sym}")
            p_key = (
                mode,
                sym,
                sym_sigs[sym],
                need_wave,
                need_levels,
                need_academic,
                spy_sig if need_academic else (),
            )
            with self.frame_lock:
                prep = self.horizon_prepared_cache.pop(p_key, None)
                if prep is not None:
                    self.horizon_prepared_cache[p_key] = prep
            if prep is None:
                prep = await compute_thread(
                    prepare_symbol_data,
                    sym,
                    frame,
                    spy_frame=spy_frame,
                    need_wave=need_wave,
                    need_levels=need_levels,
                    need_academic=need_academic,
                )
                if prep is not None:
                    with self.frame_lock, self.store.lock:
                        if not current(self.store):
                            prepared_override[sym] = prep
                            continue
                        if len(self.horizon_prepared_cache) >= 64:
                            self.horizon_prepared_cache.pop(next(iter(self.horizon_prepared_cache)))
                        self.horizon_prepared_cache[p_key] = prep
            if prep is not None:
                prepared_override[sym] = prep

        names = self._names_lookup(mode)
        _emit(72, "多起点模拟", f"逐月滚动模拟（{len(prepared_override)} 只标的）")
        result = await compute_thread(
            run_horizon_matrix,
            resolved,
            frames_by_symbol,
            benchmark_frames=benchmark_frames,
            fred_bundle=fred_bundle,
            names_by_symbol=names,
            prepared_override=prepared_override, lot_sizes=lot_sizes,
        )
        if missing_reasons:
            result["missing_reasons"] = missing_reasons
            if not result.get("available"):
                details = "；".join(f"{sym}：{msg}" for sym, msg in missing_reasons.items())
                result["reason"] = details
        result["cached"] = False
        self._cache_simulation(self.horizon_result_cache, "horizon-cache", cache_key, result, 30)
        _emit(100, "已完成", "多起点矩阵计算完成")
        return result

    # ------------------------------------------------------------------
    # bt-1.2.0 / bt-2.0.0：因子体检、自由 Python 脚本管理/执行/因果体检与实验账本
    # ------------------------------------------------------------------
    @scheduled
    async def run_factor_audit_job(
        self,
        req: FactorAuditRequest,
        *,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ) -> dict:
        """运行扩展因子体检（RankIC/ICIR/衰减/五分位/换手/分板块集中度归因），零账户隐私接触。"""
        def _emit(pct: int, stage: str, detail: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(int(pct), stage, detail)
                except Exception:
                    pass

        mode = self.settings.mode
        bars_by_symbol: dict[str, list[dict]] = {}
        target_syms = [normalize_symbol(s) for s in req.symbols if normalize_symbol(s)]
        _emit(12, "读取日线", "批量读取本地前复权日线缓存")

        if target_syms:
            us_targets = [sym for sym in list(dict.fromkeys(target_syms))[:150] if sym.endswith(".US")]
            live_map = self.store.bars_batch(mode, us_targets, "day", max_per_symbol=2000)
            missing_macro = [s for s in us_targets if len(live_map.get(s, [])) < 265]
            macro_map = self.store.bars_batch(f"macro-{mode}", missing_macro, "day", max_per_symbol=2000) if missing_macro else {}
            missing_bt = [s for s in missing_macro if len(macro_map.get(s, [])) < 265]
            bt_map = self.store.bars_batch(f"backtest-{mode}", missing_bt, "day", max_per_symbol=2000) if missing_bt else {}

            for sym in us_targets:
                bars = live_map.get(sym) or []
                if len(bars) < 265:
                    bars = macro_map.get(sym) or []
                if len(bars) < 265:
                    bars = bt_map.get(sym) or []
                if len(bars) < 265:
                    fr = await self.ensure_backtest_frame(sym, mode=mode)
                    if fr is not None and not fr.empty:
                        bars = self.store.bars(mode, sym, "day", count=2000) or self.store.bars(
                            f"backtest-{mode}", sym, "day", count=2000
                        )
                if len(bars) >= 265:
                    bars_by_symbol[sym] = bars
        else:
            # 默认批量扫描当前模式本地已缓存美股（实盘缓存 + 演示合成兜底），不触发额外券商额度消耗
            cached_syms = [s for s in self.store.list_bar_symbols(mode) if s.endswith(".US")]
            if mode == "demo" and len(cached_syms) < 12:
                now = utcnow()
                for sym, *_ in demo.DEMO_NAMES:
                    if sym.endswith(".US"):
                        bars_by_symbol[sym] = demo.make_bars(sym, "day", now)
                for extra in ("AMD.US", "AVGO.US", "META.US", "GOOGL.US", "JPM.US", "XOM.US", "LLY.US", "CAT.US", "PG.US", "NEE.US", "UNH.US", "V.US"):
                    if extra not in bars_by_symbol:
                        bars_by_symbol[extra] = demo.make_bars(extra, "day", now)
            else:
                batch = self.store.bars_batch(mode, cached_syms[:200], "day", max_per_symbol=2000)
                for sym, bars in batch.items():
                    if len(bars) >= 265:
                        bars_by_symbol[sym] = bars

        spy_bars = (
            self.store.bars(f"macro-{mode}", "SPY.US", "day", count=2000)
            or self.store.bars(mode, "SPY.US", "day", count=2000)
            or bars_by_symbol.get("SPY.US")
        )
        if not spy_bars and mode == "demo":
            spy_bars = demo.make_benchmark_bars("SPY.US", utcnow())

        if len(bars_by_symbol) < 5:
            return {
                "available": False,
                "reason": f"本地满 280 根前复权美股日线的标的仅 {len(bars_by_symbol)} 只（至少需要 5 只才能做横截面因子体检）",
            }
        _emit(42, "横截面评估", f"计算 {len(bars_by_symbol)} 只美股的 16 项因子 IC、衰减与分板块集中度")
        res = await compute_thread(
            evaluate_factor_panel,
            bars_by_symbol,
            spy_bars=spy_bars,
            step=req.step,
            min_bars=req.min_bars,
        )
        _emit(100, "已完成", "因子体检完成")
        return res

    def default_strategies_dir(self):
        return default_strategies_directory(self.store.directory)

    def strategies_directory(self):
        return resolve_strategies_directory(self.store.directory, self.settings.strategies_dir)

    def ensure_strategies_directory(self):
        """冷启动与更新设置时自动确保本地策略目录存在（不依赖 git 追踪空目录）。"""
        sdir = self.strategies_directory()
        try:
            sdir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return sdir

    def list_python_scripts(self) -> dict:
        s_root = self.strategies_directory()
        res = list_local_scripts(self.store.directory, strategies_root=s_root)
        res["is_custom"] = bool(str(self.settings.strategies_dir or "").strip())
        res["default_directory"] = str(self.default_strategies_dir())
        return res

    def read_python_script(self, filename: str) -> dict:
        return read_local_script(self.store.directory, filename, strategies_root=self.strategies_directory())

    def save_python_script(self, req: PythonScriptSaveRequest) -> dict:
        return save_local_script(
            self.store.directory,
            req.filename,
            req.code,
            overwrite=req.overwrite,
            strategies_root=self.strategies_directory(),
        )

    def delete_python_script(self, filename: str) -> bool:
        return delete_local_script(self.store.directory, filename, strategies_root=self.strategies_directory())

    def _record_experiment(
        self,
        *,
        result: dict,
        actor: str,
        hypothesis: str,
        mode_tag: str,
        script_file: str | None,
        script_code: str | None,
        symbols: list[str],
        capital_config: dict,
        requested_start_date: str | None = None,
        requested_end_date: str | None = None,
        identity: str = "",
    ) -> dict:
        from uuid import uuid4

        norm_syms = sorted(set(normalize_symbol(s) for s in symbols if s))
        universe_key = hashlib.sha1(",".join(norm_syms).encode("utf-8")).hexdigest()[:12]
        prev_trials = self.store.count_experiments_by_universe(universe_key)
        trial_count = prev_trials + 1
        hl = result.get("headline") or {}
        met = result.get("metrics") or {}
        split = result.get("split_diagnosis") or {}
        cap_sum = result.get("capital_summary") or {}
        causality = result.get("causality_check") or {"checked": False, "passed": True}

        # 多重检验 / Deflated Sharpe 风险提示（同标的池累计试错 >= 10 次提示过拟合风险）
        sharpe_v = met.get("sharpe")
        overfit_warning = ""
        if trial_count >= 10:
            overfit_warning = (
                f"同标的池累计试错已达 {trial_count} 次（多重检验过拟合风险偏高），建议用多起点矩阵与独立样本外验证。"
            )
            if isinstance(sharpe_v, (int, float)) and sharpe_v > 0:
                # 近似多重检验折损参考：期望最大随机夏普约为 sqrt(2 * ln(N)) / sqrt(T_years)
                years = max(1.0, float(result.get("trading_days", 252)) / 252.0)
                noise_sr = math.sqrt(2.0 * math.log(max(2, trial_count))) / math.sqrt(years * 4.0)
                if sharpe_v < noise_sr + 0.35:
                    overfit_warning += f" 当前夏普 {sharpe_v:.2f} 接近随机试错基准（~{noise_sr:.2f}），谨防数据窥探。"

        # 采样保留精简净值曲线（<= 240 点），供后续实验直接拉入同屏 PK
        eq_raw = result.get("equity_curve") or []
        step_eq = max(1, len(eq_raw) // 240)
        eq_compact = [
            {"date": p["date"], "strategy": p["strategy"], "strategy_dd_pct": p.get("strategy_dd_pct", 0.0)}
            for p in eq_raw[::step_eq]
        ]
        if eq_raw and (not eq_compact or eq_compact[-1]["date"] != eq_raw[-1]["date"]):
            eq_compact.append(
                {
                    "date": eq_raw[-1]["date"],
                    "strategy": eq_raw[-1]["strategy"],
                    "strategy_dd_pct": eq_raw[-1].get("strategy_dd_pct", 0.0),
                }
            )

        now_ts = time.time()
        exp_id = identity or f"exp-{int(now_ts)}-{str(uuid4())[:6]}"
        if existing := self.store.get_experiment(exp_id):
            if not self.store.has_experiment_result_ids([exp_id]):
                self.store.save_experiment_result(exp_id, {**result, "experiment_id": exp_id})
            return existing
        record = {
            "id": exp_id,
            "created_ts": now_ts,
            "created_at": utcnow().isoformat(),
            "name": str(result.get("name") or script_file or "策略实验"),
            "actor": actor,
            "hypothesis": hypothesis,
            "mode": mode_tag,
            "strategy_id": str(result.get("strategy_id") or mode_tag),
            "script_file": script_file,
            "script_hash": result.get("script_hash") or "",
            "script_code": script_code if (script_code and len(script_code) <= 30_000) else None,
            "symbols": norm_syms,
            "universe_key": universe_key,
            "trial_count": trial_count,
            "overfit_warning": overfit_warning,
            "start_date": result.get("start_date"),
            "end_date": result.get("end_date"),
            "requested_start_date": requested_start_date,
            "requested_end_date": requested_end_date,
            "trading_days": int(result.get("trading_days") or 0),
            "capital_config": capital_config,
            "causality_check": causality,
            "metrics": {
                "total_return_pct": hl.get("total_return_pct"),
                "cagr_pct": hl.get("cagr_pct"),
                "max_drawdown_pct": hl.get("max_drawdown_pct"),
                "sharpe": met.get("sharpe"),
                "oos_cagr_pct": (split.get("out_sample") or {}).get("cagr_pct"),
                "split_label": split.get("label"),
                "split_tone": split.get("tone"),
                "trade_count": hl.get("trade_count"),
                "win_rate_pct": hl.get("win_rate_pct"),
                "avg_exposure_pct": hl.get("avg_exposure_pct"),
                "total_cost": cap_sum.get("total_cost"),
                "final_capital": cap_sum.get("final_capital"),
            },
            "equity_curve": eq_compact,
        }
        self.store.save_experiment(record, {**result, "experiment_id": exp_id})
        self._cache_warn_cache = None
        return record

    def _peek_cached_backtest_frame(self, symbol: str, *, mode: str):
        """零网络读取已缓存的回测日线 DataFrame（仅检查内存与 SQLite 本地分区）。"""
        sym = normalize_symbol(symbol)
        venue = market_for(sym)
        now = utcnow()
        with self.frame_lock:
            mem = self.frames.get((mode, sym, "day"))
            if mem is not None and len(mem) >= 60:
                return mem
            bm = self.macro_frames.get((mode, sym))
            if bm is not None and len(bm) >= 60:
                return bm
        bt_source = "backtest-live" if mode == "live" else "backtest-demo"
        for src in (mode, f"macro-{mode}", bt_source):
            bars = self.store.bars(src, sym, "day", count=2000)
            if len(bars) >= 60:
                frame = enrich(bars, "day", now, self.settings.rules, venue)
                self._mark_history_source(frame, src, sym)
                return frame
        return None

    def _build_python_sim_cache_key(
        self,
        *,
        mode: str,
        ast_info: dict,
        symbols: list[str],
        req: PythonStrategyRunRequest,
        eff_cfg: dict,
        eff_sources: dict,
        frames_by_symbol: dict,
        benchmark_frames: dict,
        fred_bundle: dict | None,
        lot_sizes: dict[str, int],
    ) -> str | None:
        if ast_info.get("declared_config_errors"):
            return None
        py_key_payload = json.dumps(
            {
                "v": BACKTEST_VERSION,
                "mode": mode,
                "code_hash": ast_info.get("code_hash") or "",
                "script_file": req.script_file,
                "include_replay_symbol": req.include_replay_symbol,
                "symbols": symbols,
                "start_date": req.start_date,
                "end_date": req.end_date,
                "rules": self.settings.rules.model_dump(),
                "effective_config": eff_cfg,
                "config_sources": eff_sources,
                "check_causality": bool(req.check_causality),
                "sym_sigs": {s: self._frame_fingerprint(frames_by_symbol.get(s)) for s in sorted(frames_by_symbol)},
                "bm_sigs": {s: self._frame_fingerprint(benchmark_frames.get(s)) for s in sorted(benchmark_frames)},
                "fred_sig": self._fred_content_signature(fred_bundle, mode=mode),
                "lot_sizes": {s: lot_sizes.get(s) for s in sorted(frames_by_symbol)},
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return hashlib.sha256(py_key_payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _effective_config_matches_experiment(eff_cfg: dict, cap_cfg: dict | None) -> bool:
        return eff_cfg == cap_cfg

    def lookup_python_script_cached_result(self, req: PythonStrategyRunRequest) -> dict:
        """零网络/零沙箱查找当前脚本是否已有匹配的历史持久化仿真快照（切脚本或刷新页面时自动回显）。"""
        mode = self.settings.mode
        s_root = self.strategies_directory()
        try:
            code, _, _ = resolve_script_source(
                self.store.directory,
                script_file=req.script_file,
                script_code=req.script_code,
                strategies_root=s_root,
            )
            ast_info = validate_python_script_ast(code)
        except Exception:
            return {"found": False}

        eff_req, eff_cfg_preview, eff_sources_preview = resolve_script_config_with_sources(
            req, ast_info.get("declared_config") or {}
        )
        raw_syms = [normalize_symbol(s) for s in (req.symbols or ast_info.get("declared_universe") or [])]
        symbols = list(dict.fromkeys(s for s in raw_syms if s))[:30]
        if issue := execution_issue(symbols, eff_req.session_mode, eff_req.capital_currency):
            return {"found": False, **issue}
        if not symbols:
            return {"found": False}

        # No simulation rows means no exact match, but an independently saved
        # experiment may still be available below.
        if self.python_result_cache or self.store.has_script_simulation():
            frames_by_symbol: dict[str, object] = {}
            local_frames = {}

            def lookup(sym):
                if sym not in local_frames:
                    local_frames[sym] = self._peek_cached_backtest_frame(sym, mode=mode)
                return local_frames[sym]

            for sym in symbols:
                fr = lookup(sym)
                if fr is not None:
                    frames_by_symbol[sym] = fr

            benchmark_frames: dict[str, object] = {}
            with self.frame_lock:
                for bm_sym, bm_df in self.macro_frames.items():
                    if bm_sym[0] == mode and bm_df is not None and not bm_df.empty:
                        benchmark_frames[bm_sym[1]] = bm_df
            for bm_sym in {
                "SPY.US",
                "QQQ.US" if eff_req.benchmark == "QQQ.US" else "SPY.US",
                "IEF.US" if eff_req.benchmark == "60_40" else "SPY.US",
            }:
                if bm_sym not in benchmark_frames:
                    bm_df = lookup(bm_sym)
                    if bm_df is not None:
                        benchmark_frames[bm_sym] = bm_df

            if mode == "demo":
                now = utcnow()
                # The synthetic series only changes at New York midnight.
                stamp = self.demo_fred.get("fetched_at")
                same_day = stamp and datetime.fromisoformat(stamp).astimezone(NY).date() == now.astimezone(NY).date()
                fred_bundle = self.demo_fred if same_day else demo_fred_bundle(now)
            else:
                fred_bundle = self.store.get("macro-fred:live")
            lot_sizes = self._lot_sizes_lookup()
            py_sim_key = self._build_python_sim_cache_key(
                mode=mode,
                ast_info=ast_info,
                symbols=symbols,
                req=req,
                eff_cfg=eff_cfg_preview,
                eff_sources=eff_sources_preview,
                frames_by_symbol=frames_by_symbol,
                benchmark_frames=benchmark_frames,
                fred_bundle=fred_bundle,
                lot_sizes=lot_sizes,
            )

            # 1) 精确缓存命中（代码、参数、起止日与底层行情指纹完全一致）
            if py_sim_key:
                cached_py = self._cached_simulation(self.python_result_cache, "python-sim-cache", py_sim_key)
                if isinstance(cached_py, dict) and cached_py.get("available"):
                    out = copy.deepcopy(cached_py)
                    out["cached_hit"] = True
                    return {
                        "found": True,
                        "match_kind": "exact",
                        "matched_start_date": out.get("start_date"),
                        "matched_end_date": out.get("end_date"),
                        "requested_start_date": req.start_date,
                        "requested_end_date": req.end_date,
                        "result": out,
                    }

        # 2) 同源码 + 同配置最新实验快照回退（例如跨零点导致「近2年」滚动了一天或行情感知更新）
        code_hash = str(ast_info.get("code_hash") or "")
        if code_hash:
            for exp in self.store.list_experiments(limit=80):
                if exp.get("mode") != "python_script":
                    continue
                if sorted(symbols) != sorted(exp.get("symbols", [])):
                    continue
                if str(exp.get("script_hash") or "") != code_hash:
                    continue
                if not self._effective_config_matches_experiment(eff_cfg_preview, exp.get("capital_config")):
                    continue
                snap = self.store.get_experiment_result(str(exp["id"]))
                if not isinstance(snap, dict) or not snap.get("available"):
                    continue
                exp_req_start = str(exp.get("requested_start_date") or exp.get("start_date") or "")
                exp_req_end = str(exp.get("requested_end_date") or exp.get("end_date") or "")
                cur_req_start = str(req.start_date or "")
                cur_req_end = str(req.end_date or "")
                date_diff = (cur_req_start != exp_req_start) or (cur_req_end != exp_req_end)
                out = copy.deepcopy(snap)
                out["cached_hit"] = False
                out["experiment"] = {k: v for k, v in exp.items() if k not in {"equity_curve", "script_code"}}
                return {
                    "found": True,
                    "match_kind": "date_diff" if date_diff else "stale_bars",
                    "matched_start_date": exp.get("start_date"),
                    "matched_end_date": exp.get("end_date"),
                    "matched_requested_start_date": exp_req_start or None,
                    "matched_requested_end_date": exp_req_end or None,
                    "requested_start_date": req.start_date,
                    "requested_end_date": req.end_date,
                    "result": out,
                }

        return {"found": False}

    async def run_python_strategy_job(
        self,
        req: PythonStrategyRunRequest,
        *,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ) -> dict:
        req = self._freeze_request(req)
        generation = generation_for(self.store)
        result = await self._compute_python(req, progress_cb=progress_cb)
        key = result.pop("_simulation_key", None)
        symbols = result.pop("_requested_symbols", [])
        if result.get("available") and req.save_experiment and key:
            label = req.script_file or "inline_strategy.py"
            identity = json.dumps([key, req.actor, req.hypothesis, label, req.experiment_key])
            with self.store.lock:
                if self.store.get("simulation-generation", 0) != generation:
                    return result
                exp = self._record_experiment(
                    result=result, actor=req.actor, hypothesis=req.hypothesis,
                    mode_tag="python_script", script_file=label, script_code=req.script_code,
                    symbols=symbols, capital_config=result.get("effective_config") or {},
                    requested_start_date=req.start_date, requested_end_date=req.end_date,
                    identity="exp-" + hashlib.sha256(identity.encode()).hexdigest()[:24],
                )
            result["experiment"] = {k: v for k, v in exp.items() if k not in {"equity_curve", "script_code"}}
        return result

    @scheduled
    async def _compute_python(self, req, *, progress_cb=None):
        def _emit(pct: int, stage: str, detail: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(int(pct), stage, detail)
                except Exception:
                    pass

        mode = self.settings.mode
        s_root = self.strategies_directory()
        _emit(5, "解析脚本", "校验脚本语法与安全沙箱规则")
        code, script_label, _ = resolve_script_source(
            self.store.directory,
            script_file=req.script_file,
            script_code=req.script_code,
            strategies_root=s_root,
        )
        ast_info = validate_python_script_ast(code)
        eff_req, eff_cfg_preview, eff_sources_preview = resolve_script_config_with_sources(
            req, ast_info.get("declared_config") or {}
        )
        raw_syms = [normalize_symbol(s) for s in (req.symbols or ast_info["declared_universe"])]
        symbols = list(dict.fromkeys(s for s in raw_syms if s))[:30]
        if issue := execution_issue(symbols, eff_req.session_mode, eff_req.capital_currency):
            return issue
        if not symbols:
            raise ValueError("请在请求中指定标的列表或在脚本中声明 UNIVERSE = [...]")

        frames_by_symbol: dict[str, object] = {}
        missing_reasons: dict[str, str] = {}
        total_syms = max(1, len(symbols))
        for idx, sym in enumerate(symbols, start=1):
            pct = 10 + int(20 * (idx - 1) / total_syms)
            _emit(pct, "拉取行情", f"加载标的日线 ({idx}/{total_syms})：{sym}")
            fr = await self.ensure_backtest_frame(sym, mode=mode, reasons_out=missing_reasons)
            if fr is not None:
                frames_by_symbol[sym] = fr

        _emit(32, "拉取行情", "加载基准与宏观日线数据")
        benchmark_frames: dict[str, object] = {}
        with self.frame_lock:
            for bm_sym, bm_df in self.macro_frames.items():
                if bm_sym[0] == mode and bm_df is not None and not bm_df.empty:
                    benchmark_frames[bm_sym[1]] = bm_df
        for bm_sym in {
            "SPY.US",
            "QQQ.US" if eff_req.benchmark == "QQQ.US" else "SPY.US",
            "IEF.US" if eff_req.benchmark == "60_40" else "SPY.US",
        }:
            if bm_sym not in benchmark_frames:
                bm_df = await self.ensure_backtest_frame(bm_sym, mode=mode)
                if bm_df is not None:
                    benchmark_frames[bm_sym] = bm_df

        fred_bundle = demo_fred_bundle(utcnow()) if mode == "demo" else self.store.get("macro-fred:live")
        lot_sizes = self._lot_sizes_lookup()

        # 相同脚本 + 相同生效参数 + 相同时间区间 + 相同底层行情：直接命中仿真缓存，免重复跑沙箱与因果体检
        py_sim_key = self._build_python_sim_cache_key(
            mode=mode,
            ast_info=ast_info,
            symbols=symbols,
            req=req,
            eff_cfg=eff_cfg_preview,
            eff_sources=eff_sources_preview,
            frames_by_symbol=frames_by_symbol,
            benchmark_frames=benchmark_frames,
            fred_bundle=fred_bundle,
            lot_sizes=lot_sizes,
        )
        if py_sim_key:
            cached_py = self._cached_simulation(self.python_result_cache, "python-sim-cache", py_sim_key)
            if cached_py and cached_py.get("available"):
                _emit(100, "已完成", "命中相同仿真缓存，已直接读取结果")
                return {**cached_py, "cached_hit": True, "_simulation_key": py_sim_key, "_requested_symbols": symbols}

        sem = self._get_script_worker_sem()
        if sem.locked():
            _emit(38, "排队等待", "另一项脚本计算进行中，正在等待沙箱并发槽位")
        async with sem:
            result = await compute_thread(
                run_python_strategy,
                req,
                self.store.directory,
                frames_by_symbol,
                strategies_root=s_root,
                benchmark_frames=benchmark_frames,
                fred_bundle=fred_bundle,
                names_by_symbol=self._names_lookup(mode),
                lot_sizes=lot_sizes,
                progress_cb=progress_cb,
            )
        if missing_reasons:
            result["missing_reasons"] = missing_reasons

        if result.get("available") and py_sim_key and current(self.store):
            self._cache_simulation(self.python_result_cache, "python-sim-cache", py_sim_key, result, 60)
            result.update(_simulation_key=py_sim_key, _requested_symbols=symbols)
        _emit(100, "已完成", "脚本回测完成")
        return result

    def _serialize_compute_job(self, job: dict, *, include_result: bool = False) -> dict:
        started_mono = float(job.get("_started_mono") or time.monotonic())
        finished_mono = job.get("_finished_mono")
        elapsed = (
            float(finished_mono) - started_mono
            if finished_mono is not None
            else max(0.0, time.monotonic() - started_mono)
        )
        payload = {
            "job_id": job["job_id"],
            "kind": job.get("kind") or "python_script",
            "title": job.get("title") or job.get("script_file") or "后台计算",
            "script_file": job.get("script_file") or "",
            "status": job["status"],
            "progress": int(job["progress"]),
            "stage": job["stage"],
            "detail": job["detail"],
            "started_at": job["started_at"],
            "updated_at": job["updated_at"],
            "elapsed_sec": round(elapsed, 1),
            "error": job.get("error") or "",
        }
        if include_result and job.get("result") is not None:
            payload["result"] = job["result"]
        return payload

    def _spawn_compute_job(
        self,
        *,
        kind: str,
        title: str,
        initial_detail: str,
        coro_factory: Callable[[Callable[[int, str, str], None]], object],
        script_file: str = "",
        is_success: Callable[[dict], bool] | None = None,
    ) -> dict:
        """在后端独立事件循环中异步启动任意重计算任务，切页或刷新不中断。"""
        generation = generation_for(self.store)
        job_id = uuid4().hex[:12]
        now_iso = utcnow().isoformat()
        now_mono = time.monotonic()
        job_entry: dict = {
            "job_id": job_id,
            "kind": kind,
            "title": title,
            "script_file": script_file,
            "status": "running",
            "progress": 5,
            "stage": "已启动",
            "detail": initial_detail,
            "started_at": now_iso,
            "updated_at": now_iso,
            "_started_mono": now_mono,
            "_finished_mono": None,
            "result": None,
            "error": "",
        }
        with self.frame_lock:
            if len(self.script_job_tasks) >= self.scheduler.capacity:
                raise ValueError("计算队列已满，请稍后重试")
            self.script_jobs[job_id] = job_entry

        def _on_progress(pct: int, stage: str, detail: str) -> None:
            with self.frame_lock:
                cur = self.script_jobs.get(job_id)
                if cur is None or cur.get("status") != "running" or cur.get("stage") == "取消中":
                    return
                cur["progress"] = max(int(cur.get("progress") or 0), min(99, int(pct)))
                cur["stage"] = stage
                cur["detail"] = detail
                cur["updated_at"] = utcnow().isoformat()

        check_ok = is_success or (lambda res: bool(res.get("available")))

        async def _runner() -> None:
            try:
                res = await accepted_job(generation, coro_factory, _on_progress)
                ok = check_ok(res) if isinstance(res, dict) else False
                with self.frame_lock:
                    cur = self.script_jobs.get(job_id)
                    if cur is not None:
                        cur["result"] = res
                        cur["progress"] = 100
                        cur["stage"] = "已完成" if ok else "运行未完成"
                        reason = str(res.get("reason") or "任务未能生成结果") if isinstance(res, dict) else "任务失败"
                        cur["detail"] = f"已完成「{title}」" if ok else reason
                        cur["status"] = "done" if ok else "error"
                        cur["error"] = "" if ok else reason
                        cur["_finished_mono"] = time.monotonic()
                        cur["updated_at"] = utcnow().isoformat()
            except asyncio.CancelledError:
                with self.frame_lock:
                    cur = self.script_jobs.get(job_id)
                    if cur is not None:
                        cur["status"] = "error"
                        cur["stage"] = "已取消"
                        cur["detail"] = "任务已取消"
                        cur["error"] = "任务已取消"
                        cur["_finished_mono"] = time.monotonic()
                        cur["updated_at"] = utcnow().isoformat()
                raise
            except Exception as exc:
                with self.frame_lock:
                    cur = self.script_jobs.get(job_id)
                    if cur is not None:
                        cur["status"] = "error"
                        cur["stage"] = "执行失败"
                        cur["detail"] = str(exc)
                        cur["error"] = str(exc)
                        cur["_finished_mono"] = time.monotonic()
                        cur["updated_at"] = utcnow().isoformat()
            finally:
                self.script_job_tasks.pop(job_id, None)
                with self.frame_lock:
                    finished = sorted((j["_finished_mono"], k) for k, j in self.script_jobs.items()
                                      if j.get("_finished_mono") is not None and j["status"] != "running")
                    for _, old in finished[:-25]:
                        evicted = self.script_jobs.pop(old)
                        if not evicted.get("_collected"):
                            self.pending_delivery[old] = evicted
                    while len(self.pending_delivery) > self.scheduler.capacity - 25:
                        self.pending_delivery.pop(next(iter(self.pending_delivery)))

        task = asyncio.create_task(_runner(), name=f"signaldesk-{kind}-{job_id}")
        self.script_job_tasks[job_id] = task
        return self._serialize_compute_job(job_entry, include_result=False)

    def start_compute_job(self, req: ComputeJobStartRequest) -> dict:
        """统一异步任务入口：支持策略回测、多方案 PK、脚本回测、因果体检、多起点与因子体检。"""
        from pydantic import ValidationError

        kind = req.kind
        payload = req.payload or {}
        try:
            if kind == "strategy_backtest":
                typed = BacktestRequest.model_validate(payload)
                title = req.title.strip() or typed.name.strip() or typed.strategy_id
                return self._spawn_compute_job(
                    kind=kind,
                    title=title,
                    initial_detail=f"准备回测「{title}」",
                    coro_factory=lambda cb: self.run_backtest_job(typed, progress_cb=cb),
                )
            if kind == "strategy_compare":
                typed = BacktestCompareRequest.model_validate(payload)
                title = req.title.strip() or f"多方案 PK（{len(typed.runs)} 套）"
                return self._spawn_compute_job(
                    kind=kind,
                    title=title,
                    initial_detail=f"准备并行对比 {len(typed.runs)} 套方案",
                    coro_factory=lambda cb: self.compare_backtest_jobs(typed, progress_cb=cb),
                )
            if kind == "python_script":
                typed = PythonStrategyRunRequest.model_validate(payload)
                return self.start_python_strategy_task(typed, title_override=req.title.strip())
            if kind == "causality_check":
                typed = PythonCausalityCheckRequest.model_validate(payload)
                s_root = self.strategies_directory()
                code, script_label, _ = resolve_script_source(
                    self.store.directory,
                    script_file=typed.script_file,
                    script_code=typed.script_code,
                    strategies_root=s_root,
                )
                typed.script_code = code
                ast_info = validate_python_script_ast(code)
                raw_syms = [normalize_symbol(s) for s in (typed.symbols or ast_info["declared_universe"])]
                if not [s for s in raw_syms if s]:
                    raise ValueError("请在脚本中声明 UNIVERSE = [...]")
                title = req.title.strip() or f"因果体检 · {script_label}"
                return self._spawn_compute_job(
                    kind=kind,
                    title=title,
                    script_file=script_label,
                    initial_detail=f"准备校验「{script_label}」是否存在未来函数",
                    coro_factory=lambda cb: self.check_python_causality_job(typed, progress_cb=cb),
                    is_success=lambda res: bool(res.get("checked")),
                )
            if kind == "horizon_matrix":
                typed = self._freeze_request(HorizonMatrixRequest.model_validate(payload))
                is_py = bool(typed.script_file or (typed.script_code and typed.script_code.strip()))
                title = req.title.strip() or (
                    f"脚本多起点 · {typed.script_file or '当前脚本'}"
                    if is_py
                    else f"多起点回测 · {typed.horizon_months or '全样本'}月"
                )
                return self._spawn_compute_job(
                    kind=kind,
                    title=title,
                    script_file=typed.script_file or "",
                    initial_detail="准备多起点独立窗口模拟",
                    coro_factory=lambda cb: self.run_horizon_matrix_job(typed, progress_cb=cb),
                )
            if kind == "factor_audit":
                typed = FactorAuditRequest.model_validate(payload)
                title = req.title.strip() or f"因子体检（每 {typed.step} 日采样）"
                return self._spawn_compute_job(
                    kind=kind,
                    title=title,
                    initial_detail="准备读取本地美股日线并评估 16 项因子",
                    coro_factory=lambda cb: self.run_factor_audit_job(typed, progress_cb=cb),
                )
        except ValidationError as exc:
            raise ValueError(f"任务参数校验失败：{exc.errors()[0].get('msg', str(exc))}") from None
        raise ValueError(f"不支持的异步任务类型：{kind}")

    def start_python_strategy_task(
        self,
        req: PythonStrategyRunRequest,
        *,
        title_override: str = "",
    ) -> dict:
        """在后端独立事件循环中异步启动 Python 策略脚本，前端切换页面或刷新均不会中断。"""
        s_root = self.strategies_directory()
        code, script_label, _ = resolve_script_source(
            self.store.directory,
            script_file=req.script_file,
            script_code=req.script_code,
            strategies_root=s_root,
        )
        ast_info = validate_python_script_ast(code)
        raw_syms = [normalize_symbol(s) for s in (req.symbols or ast_info["declared_universe"])]
        symbols = list(dict.fromkeys(s for s in raw_syms if s))[:30]
        if not symbols:
            raise ValueError("请在脚本中声明 UNIVERSE = [...]（例如 UNIVERSE = ['NVDA.US', 'MSFT.US']）")

        return self._spawn_compute_job(
            kind="python_script",
            title=title_override or script_label,
            script_file=script_label,
            initial_detail=f"准备运行「{script_label}」（{len(symbols)} 只标的）",
            coro_factory=lambda cb: self.run_python_strategy_job(req.model_copy(update={"script_code": code}), progress_cb=cb),
        )

    def get_compute_job(self, job_id: str, *, restore: bool = False) -> dict | None:
        with self.frame_lock:
            job = self.script_jobs.get(job_id) or self.pending_delivery.get(job_id)
            if job is None:
                return None
            if job["status"] != "running":
                job["_collected"] = True
            result = self._serialize_compute_job(job, include_result=True)
            if restore and job.get("_restore") and job["status"] == "done":
                raw = job["_restore"]
                config = self._initial_workbench_state()["config"]
                config.update({k: v for k, v in raw.items() if k in config or k in EXECUTION})
                config["overrides"] = sorted((EXECUTION | {"benchmark"}) & raw.keys())
                config["script_symbols"] = raw.get("symbols", [])
                config["horizon_window_mode"] = raw.get("window_mode", "rolling")
                config["include_portfolio_row"] = raw.get("include_portfolio_row", False)
                config.update((job.get("result") or {}).get("effective_config") or {})
                result["restore"] = config
            return result

    def list_compute_jobs(self, *, kind: str | None = None, offset: int = 0, limit: int = 25) -> list[dict]:
        with self.frame_lock:
            jobs = list(self.script_jobs.values())
            if kind:
                jobs = [j for j in jobs if j.get("kind") == kind]
            jobs.sort(key=lambda j: float(j.get("_started_mono") or 0.0), reverse=True)
            active = [j for j in jobs if j["status"] == "running"]
            done = [j for j in jobs if j["status"] != "running"]
            start = max(offset, 0)
            page = done[start:start + max(0, min(limit, 25))]
            return [self._serialize_compute_job(j, include_result=False) for j in active + page]

    def delete_compute_job(self, job_id: str) -> bool:
        with self.frame_lock:
            job = self.script_jobs.get(job_id)
            if not job:
                return self.pending_delivery.pop(job_id, None) is not None
            task = self.script_job_tasks.get(job_id)
            if task and not task.done():
                if job["stage"] != "取消中":
                    job.update(stage="取消中", detail="等待计算退出或解除订阅")
                    task.get_loop().call_soon_threadsafe(task.cancel)
            else:
                self.script_jobs.pop(job_id, None)
            return True

    def get_python_strategy_job(self, job_id: str) -> dict | None:
        return self.get_compute_job(job_id)

    def list_python_strategy_jobs(self) -> list[dict]:
        return self.list_compute_jobs(kind="python_script")

    @scheduled
    async def check_python_causality_job(
        self,
        req: PythonCausalityCheckRequest,
        *,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ) -> dict:
        def _emit(pct: int, stage: str, detail: str) -> None:
            if progress_cb is not None:
                try:
                    progress_cb(int(pct), stage, detail)
                except Exception:
                    pass

        mode = self.settings.mode
        _emit(8, "解析脚本", "校验脚本语法与标的池")
        code, script_label, code_hash = resolve_script_source(
            self.store.directory,
            script_file=req.script_file,
            script_code=req.script_code,
            strategies_root=self.strategies_directory(),
        )
        ast_info = validate_python_script_ast(code)
        raw_syms = [normalize_symbol(s) for s in (req.symbols or ast_info["declared_universe"])]
        symbols = list(dict.fromkeys(s for s in raw_syms if s))[:30]
        if not symbols:
            raise ValueError("请指定标的列表或在脚本中声明 UNIVERSE = [...]")

        frames_by_symbol: dict[str, object] = {}
        total_syms = max(1, len(symbols))
        for idx, sym in enumerate(symbols, start=1):
            _emit(12 + int(24 * (idx - 1) / total_syms), "拉取行情", f"加载日线 ({idx}/{total_syms})：{sym}")
            fr = await self.ensure_backtest_frame(sym, mode=mode)
            if fr is not None:
                frames_by_symbol[sym] = fr
        benchmark_frames: dict[str, object] = {}
        with self.frame_lock:
            for bm_sym, bm_df in self.macro_frames.items():
                if bm_sym[0] == mode and bm_df is not None and not bm_df.empty:
                    benchmark_frames[bm_sym[1]] = bm_df
        if "SPY.US" not in benchmark_frames:
            spy_df = await self.ensure_backtest_frame("SPY.US", mode=mode)
            if spy_df is not None:
                benchmark_frames["SPY.US"] = spy_df
        fred_bundle = demo_fred_bundle(utcnow()) if mode == "demo" else self.store.get("macro-fred:live")

        check = PythonStrategyRunRequest(
            script_code=code, script_file=req.script_file, symbols=symbols,
            start_date=req.start_date, end_date=req.end_date, save_experiment=False,
        )
        async with self._get_script_worker_sem():
            result = await compute_thread(
                run_python_strategy, check, self.store.directory, frames_by_symbol,
                benchmark_frames=benchmark_frames, fred_bundle=fred_bundle, lot_sizes=self._lot_sizes_lookup(),
                causality_only=True, progress_cb=progress_cb,
            )
        _emit(100, "已完成", "未来函数体检完成")
        return {"checked": False, "passed": False, **result, "script_file": script_label,
                "script_hash": code_hash, "symbols": symbols}

    def list_experiments(self, limit: int = 80) -> dict:
        rows = self.store.list_experiments(limit=limit)
        snap_ids = self.store.has_experiment_result_ids([str(r.get("id") or "") for r in rows])
        # 列表接口省略大净值曲线，保留代码与快照状态供前端一键回看与代码回滚
        slim = [
            {**{k: v for k, v in r.items() if k != "equity_curve"}, "has_snapshot": str(r.get("id") or "") in snap_ids}
            for r in rows
        ]
        universe_counts: dict[str, int] = {}
        for r in slim:
            uk = str(r.get("universe_key") or "")
            if uk:
                universe_counts[uk] = max(universe_counts.get(uk, 0), int(r.get("trial_count") or 0))
        return {
            "experiments": slim,
            "total": len(slim),
            "max_universe_trials": max(universe_counts.values()) if universe_counts else 0,
        }

    def get_experiment_result(self, exp_id: str) -> dict | None:
        exp = self.store.get_experiment(exp_id)
        if exp is None:
            return None
        snap = self.store.get_experiment_result(exp_id)
        if snap is None:
            return {
                "available": False,
                "reason": "完整快照已清理或未归档，可点击「回滚载入代码」重新运行。",
                "experiment": {k: v for k, v in exp.items() if k != "equity_curve"},
            }
        if not (exp.get("capital_config") or {}).get("capital_currency"):
            snap["data_notes"] = [*(snap.get("data_notes") or []), "旧口径实验，未确认本金单位，未按历史汇率折算。"]
        return {
            **snap,
            "cached_hit": True,
            "experiment": {k: v for k, v in exp.items() if k != "equity_curve"},
        }

    def delete_experiment(self, exp_id: str) -> bool:
        return self.store.delete_experiment(exp_id)

    def compare_experiments_job(self, req: ExperimentCompareRequest) -> dict:
        """直接基于实验账本持久化净值曲线构建多方案同屏 PK 对比。"""
        import numpy as np

        recs = []
        for eid in req.experiment_ids:
            r = self.store.get_experiment(eid)
            if r and r.get("equity_curve"):
                recs.append(r)
        currencies = {(r.get("capital_config") or {}).get("capital_currency") for r in recs}
        if len(currencies) > 1 or any(
            execution_issue(r.get("symbols", []), "regular_daily", (r.get("capital_config") or {}).get("capital_currency", "USD"))
            for r in recs
        ):
            return {"available": False, "reason": "缺少历史汇率或本金单位不一致，请按币种分别对比。"}
        if len(recs) < 2:
            return {"available": False, "reason": "至少需要 2 条含有效净值曲线的实验记录才能同屏 PK"}

        common_dates = sorted(set.intersection(*(set(p["date"] for p in r["equity_curve"]) for r in recs)))
        if len(common_dates) < 5:
            return {"available": False, "reason": "所选实验的共同交易日不足 5 天，无法同屏对比"}

        series_list = []
        c_start = common_dates[0]
        for idx, r in enumerate(recs):
            pt_map = {p["date"]: p for p in r["equity_curve"]}
            base_v = float(pt_map[c_start]["strategy"] or 1.0)
            nav_vals = np.array([float(pt_map[d]["strategy"]) / base_v for d in common_dates], dtype=float)
            dd_vals = (nav_vals / np.maximum.accumulate(nav_vals) - 1.0) * 100.0
            m = _compute_period_metrics(nav_vals, None)
            split_c = _in_out_sample_diagnosis(common_dates, nav_vals, None)
            met_r = r.get("metrics") or {}
            series_list.append(
                {
                    "orig_index": idx,
                    "experiment_id": r["id"],
                    "label": r.get("name") or r.get("script_file") or r["id"],
                    "strategy_id": r.get("strategy_id", "python_script"),
                    "strategy_name": r.get("script_file") or r.get("name") or "实验方案",
                    "total_return_pct": m["total_return_pct"],
                    "cagr_pct": m["cagr_pct"],
                    "max_drawdown_pct": m["max_drawdown_pct"],
                    "sharpe": m["sharpe"],
                    "trade_count": int(met_r.get("trade_count") or 0),
                    "win_rate_pct": met_r.get("win_rate_pct"),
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

    # ------------------------------------------------------------------
    # 策略与回测工作台：本机 Agent 实时操控接口与前端可视化同步状态
    # ------------------------------------------------------------------
    def _initial_workbench_state(self) -> dict[str, object]:
        return {
            "revision": 0,
            "updated_at": None,
            "last_actor": "",
            "last_action": "",
            "last_summary": "",
            "navigate_requested": False,
            "target_view": "builtin",
            "config": {
                "portfolio_id": None,
                "name": "",
                "strategy_id": "wave_pullback",
                "items": [{"symbol": "NVDA.US", "weight": 1.0, "strategy_id": None}],
                "weight_mode": "equal",
                "rebalance": "none",
                "cost_bps": 10.0,
                "initial_capital": DEFAULT_INITIAL_CAPITAL,
                "fee_model": DEFAULT_FEE_MODEL,
                "share_rounding": DEFAULT_SHARE_ROUNDING,
                "slippage_mode": "none",
                "slippage_bps": 0.0,
                "use_dtb3_rf": False,
                "cash_interest": False,
                "script_file": None,
                "script_code": None,
                "benchmark": "SPY.US",
                "start_date": None,
                "end_date": None,
                "strategy_params": {},
                "overlays": BacktestOverlayOptions().model_dump(),
                "include_replay_symbol": "NVDA.US",
                "compute_robustness": False,
                "active_tab": "curve",
                "horizon_months": 12,
                "horizon_window_mode": "rolling",
                "min_warmup_bars": 252,
            },
            "last_backtest": None,
            "last_builtin_backtest": None,
            "last_script_backtest": None,
            "last_horizons": None,
            "last_script_horizons": None,
            "last_factor_audit": None,
            "last_causality": None,
            "compare_runs": [],
            "last_compare": None,
            "last_script_compare": None,
            "actions": [],
        }

    def workbench_meta(self) -> dict:
        """轻量级工作台同步摘要（随 WebSocket 快照推送，绝不携带大体积净值数组或账户隐私）。"""
        with self.frame_lock:
            st = self.workbench_state
            cfg = st["config"]
            actions = list(st["actions"])
            return {
                "revision": int(st["revision"]),
                "updated_at": st["updated_at"],
                "last_actor": st["last_actor"],
                "last_action": st["last_action"],
                "last_summary": st["last_summary"],
                "active_tab": cfg.get("active_tab", "curve"),
                "target_view": str(st.get("target_view") or "builtin"),
                "navigate_requested": bool(st["navigate_requested"]),
                "instance": self.workbench_instance,
                "action_count": len(actions),
                "pending": self.workbench_pending[self.workbench_latest][2]
                if self.workbench_latest in self.workbench_pending else None,
                "failure": self.workbench_failure,
                "recent_actions": actions[-5:],
            }

    @staticmethod
    def _result_digest(config: dict, kind: str) -> str:
        # One websocket notification may cover a calculation and a subsequent tab change.
        ignored = {"active_tab", "config_sources"}
        if kind != "horizons":
            ignored.update(("horizon_months", "horizon_window_mode", "min_warmup_bars", "include_portfolio_row"))
        payload = {key: value for key, value in config.items() if key not in ignored}
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def backtest_workbench_state(self) -> dict:
        """返回完整策略工作台状态（供前端同步渲染与本机 Agent 读取当前上下文）。"""
        with self.frame_lock:
            st = self.workbench_state
            return {
                "revision": int(st["revision"]),
                "updated_at": st["updated_at"],
                "last_actor": st["last_actor"],
                "last_action": st["last_action"],
                "last_summary": st["last_summary"],
                "target_view": str(st.get("target_view") or "builtin"),
                "navigate_requested": bool(st["navigate_requested"]),
                "config": dict(st["config"]),
                "result_revisions": {
                    kind: revision
                    for (view, kind), (digest, revision) in self.workbench_results.items()
                    if view == st["target_view"] and digest == self._result_digest(st["config"], kind)
                },
                "last_backtest": st["last_backtest"],
                "last_builtin_backtest": st.get("last_builtin_backtest"),
                "last_script_backtest": st.get("last_script_backtest"),
                "last_horizons": st["last_horizons"],
                "last_script_horizons": st.get("last_script_horizons"),
                "last_factor_audit": st.get("last_factor_audit"),
                "last_causality": st.get("last_causality"),
                "compare_runs": list(st["compare_runs"]),
                "last_compare": st["last_compare"],
                "last_script_compare": st.get("last_script_compare"),
                "actions": list(st["actions"]),
                "archived": [r["action_record"] for _, r in self.workbench_archive.values() if r["stale"]],
                "portfolios": self.strategy_portfolios(),
            }

    def clear_backtest_workbench_log(self) -> dict:
        with self.frame_lock:
            self.workbench_revision += 1
            st = self.workbench_state
            st["revision"] = self.workbench_revision
            st["updated_at"] = utcnow().isoformat()
            st["last_actor"] = "用户"
            st["last_action"] = "clear_log"
            st["last_summary"] = ""
            st["navigate_requested"] = False
            st["actions"] = []
        return {"ok": True, "revision": self.workbench_revision}

    def backtest_workbench_schema(self) -> dict:
        """面向本机 Agent 的自描述接口契约（严格只读/模拟隔离，零交易权限）。"""
        return {
            **schema_details(),
            "endpoint": "/api/backtest/workbench/action",
            "state_endpoint": "/api/backtest/workbench",
            "auth": "仅限 127.0.0.1 本机访问；先 GET /api/agent/bootstrap 获取独立脱敏 agent 作用域 signaldesk_session Cookie（局域网一律 403，无法读取个人资金与改设置）。",
            "safety": "严格模拟回测与本机可视化同步；Agent 作用域可读取脱敏实盘行情与操控全套回测，绝不暴露个人持仓股数/成本/资金量或提供下单写操作。",
            "actions": [
                {"action": "configure", **contract("configure"), "desc": "更新标的、策略、参数、区间、成本或增强开关，并实时回显到前端界面"},
                {"action": "run_backtest", **contract("run_backtest"), "desc": "应用配置并执行单次回测，实时更新前端收益曲线、成绩单与 K 线买卖复盘"},
                {"action": "run_horizons", **contract("run_horizons"), "desc": "应用配置并执行多起点多周期回测矩阵，自动切换至「多起点回测」并展示结果"},
                {"action": "add_to_compare", **contract("add_to_compare"), "desc": "将当前配置加入多方案同屏 PK 队列（满 2 套自动对比并切至多方案 PK）"},
                {"action": "clear_compare", **contract("clear_compare"), "desc": "清空当前多方案 PK 队列"},
                {"action": "switch_tab", **contract("switch_tab"), "desc": "切换右侧分析页签（curve / replay / horizons / compare / factors / experiments / report）或切换复盘标的"},
                {"action": "save_portfolio", **contract("save_portfolio"), "desc": "将当前配置保存为本地模拟策略组合（strategy_portfolios，不污染实盘）"},
                {"action": "load_portfolio", **contract("load_portfolio"), "desc": "加载指定 portfolio_id 的模拟策略组合到工作台"},
                {"action": "list_scripts", **contract("list_scripts"), "desc": "列出本机 strategies/*.py 自由策略脚本与内置示范模板"},
                {"action": "run_python_script", **contract("run_python_script"), "desc": "在安全子进程沙箱中运行本地 .py 或内联 Python 策略（含真实资金/费率/自动零未来函数体检与实验入账）并实时推送前端展示"},
                {"action": "check_causality", **contract("check_causality"), "desc": "对指定 Python 策略脚本执行自动尾部截断零未来函数体检"},
                {"action": "run_factor_audit", **contract("run_factor_audit"), "desc": "执行 16 项现役/经典因子横截面 RankIC/ICIR/衰减/五分位/换手与分板块集中度归因并切至「因子体检」页"},
                {"action": "compare_experiments", **contract("compare_experiments"), "desc": "将实验账本中的 2–4 轮实验直接拉入「多方案 PK」同屏对比"},
            ],
            "strategies": [s["id"] for s in STRATEGY_CATALOG],
            "tabs": ["curve", "replay", "horizons", "compare", "factors", "experiments", "report"],
            "fee_models": list(FEE_MODEL_LABELS.keys()),
            "fee_schedules": FEE_SCHEDULES,
            "share_roundings": list(SHARE_ROUNDING_LABELS.keys()),
            "slippage_modes": list(SLIPPAGE_MODE_LABELS.keys()),
            "defaults": {
                "initial_capital": DEFAULT_INITIAL_CAPITAL,
                "fee_model": DEFAULT_FEE_MODEL,
                "share_rounding": DEFAULT_SHARE_ROUNDING,
            },
            "horizons": [0, 3, 6, 12, 24, 36, 60, 120],
            "window_modes": ["rolling", "disjoint"],
            "overlays": [o["key"] for o in OVERLAY_SPECS],
            "examples": {
                "run_horizons_wave": {
                    "action": "run_horizons",
                    "actor": "Agent",
                    "note": "检验波浪回踩在核心科技股上的 12 个月多起点稳健性",
                    "symbols": ["NVDA.US", "AAPL.US", "MSFT.US"],
                    "strategy_id": "wave_pullback",
                    "horizon_months": 12,
                    "horizon_window_mode": "rolling",
                    "cost_bps": 10,
                },
                "run_single_backtest": {
                    "action": "run_backtest",
                    "actor": "Agent",
                    "note": "对比 NVDA 波浪回踩策略最近 2 年表现并打开 K 线复盘",
                    "symbols": ["NVDA.US"],
                    "strategy_id": "wave_pullback",
                    "start_date": "2024-12-01",
                    "active_tab": "replay",
                },
            },
        }

    async def execute_workbench_action(self, req: BacktestWorkbenchActionRequest) -> dict:
        """执行本机 Agent 发起的策略与回测工作台操作，更新共享状态供前端实时联动展示。"""
        rid = req.request_id or uuid4().hex
        signature = hashlib.sha256(json.dumps(req.model_dump(exclude_unset=True), sort_keys=True).encode()).hexdigest()
        with self.frame_lock:
            cached = self.workbench_archive.get(rid)
            pending = self.workbench_pending.get(rid)
            if cached or pending:
                if (cached or pending)[0] != signature:
                    raise WorkbenchConflict("同一 request_id 不能用于不同参数")
                if cached:
                    return cached[1]
                task = pending[1]
            else:
                target = target_for(req, self.workbench_state["target_view"])
                if req.expected_revision is not None and req.expected_revision != self.workbench_revision:
                    raise WorkbenchConflict("工作台版本已变化，请重新读取配置")
                if len(self.workbench_pending) >= 16:
                    raise WorkbenchConflict("工作台任务过多，请稍后重试")
                cfg = dict(self.workbench_configs[target])
                admission = {
                    "request_id": rid, "base_revision": self.workbench_revision, "target_view": target,
                    "actor": req.actor.strip() or "Agent", "action": req.action, "started_at": utcnow().isoformat(),
                }
                task = asyncio.create_task(self._finish_workbench(req, cfg, admission, signature))
                self.workbench_pending[rid] = (signature, task, admission)
                self.workbench_latest = rid
                self.workbench_failure = None
                self.workbench_notify()
        return await asyncio.shield(task)

    async def _finish_workbench(self, req, cfg, admission, signature):
        rid = admission["request_id"]
        try:
            response = await self._apply_workbench_action(req, cfg, admission)
            with self.frame_lock:
                self.workbench_archive[rid] = (signature, response)
                while len(self.workbench_archive) > 20:
                    del self.workbench_archive[next(iter(self.workbench_archive))]
            return response
        except Exception:
            if self.workbench_latest == rid:
                self.workbench_failure = {**admission, "summary": "操作未完成，请检查输入、脚本和行情数据"}
            raise
        finally:
            with self.frame_lock:
                self.workbench_pending.pop(rid, None)
                self.workbench_notify()

    async def _apply_workbench_action(self, req, cfg, admission):
        target_view = admission["target_view"]
        t0 = time.monotonic()
        mode = self.settings.mode
        fields_set = req.model_fields_set

        with self.frame_lock:
            prev_compare = list(self.workbench_state["compare_runs"])

        # 1) 合并本次动作携带的配置覆写
        if req.action == "load_portfolio":
            if not req.portfolio_id:
                raise ValueError("load_portfolio 需要提供 portfolio_id")
            found = next((p for p in self.strategy_portfolios(mode) if p["id"] == req.portfolio_id), None)
            if not found:
                raise ValueError("未找到指定的模拟策略组合")
            cfg["portfolio_id"] = found["id"]
            cfg["name"] = found["name"]
            cfg["strategy_id"] = found["default_strategy_id"]
            cfg["weight_mode"] = found["weight_mode"]
            cfg["rebalance"] = found["rebalance"]
            cfg["items"] = [dict(it) for it in found["items"]]
            cfg["start_date"] = found.get("start_date")
            cfg["end_date"] = found.get("end_date")
            if cfg["items"]:
                cfg["include_replay_symbol"] = cfg["items"][0]["symbol"]

        if "items" in fields_set and req.items is not None:
            norm_items: list[dict] = []
            seen_s: set[str] = set()
            for it in req.items:
                sym = normalize_symbol(it.symbol)
                if sym and sym not in seen_s:
                    seen_s.add(sym)
                    dumped = it.model_dump()
                    dumped["symbol"] = sym
                    norm_items.append(dumped)
            if not norm_items:
                raise ValueError("items 中至少需要 1 只有效证券代码")
            cfg["items"] = norm_items
            cfg["portfolio_id"] = None
            if "include_replay_symbol" not in fields_set:
                cfg["include_replay_symbol"] = norm_items[0]["symbol"]
        elif "symbols" in fields_set and req.symbols is not None:
            syms = list(dict.fromkeys(normalize_symbol(s) for s in req.symbols if normalize_symbol(s)))
            if not syms:
                raise ValueError("symbols 中至少需要 1 只有效证券代码")
            eq_w = round(1.0 / len(syms), 4)
            cfg["items"] = [{"symbol": s, "weight": eq_w, "strategy_id": None} for s in syms]
            cfg["portfolio_id"] = None
            if "weight_mode" not in fields_set:
                cfg["weight_mode"] = "equal"
            if "include_replay_symbol" not in fields_set:
                cfg["include_replay_symbol"] = syms[0]

        if "strategy_id" in fields_set and req.strategy_id is not None:
            cfg["strategy_id"] = req.strategy_id
            strat_meta = next((s for s in STRATEGY_CATALOG if s["id"] == req.strategy_id), None)
            if "strategy_params" not in fields_set and strat_meta is not None:
                cfg["strategy_params"] = dict(strat_meta.get("default_params") or {})
        if "strategy_params" in fields_set and req.strategy_params is not None:
            cfg["strategy_params"] = dict(req.strategy_params)
        if "overlays" in fields_set and req.overlays is not None:
            cfg["overlays"] = req.overlays.model_dump()
        if "weight_mode" in fields_set and req.weight_mode is not None:
            cfg["weight_mode"] = req.weight_mode
        if "rebalance" in fields_set and req.rebalance is not None:
            cfg["rebalance"] = req.rebalance
        if "cost_bps" in fields_set and req.cost_bps is not None:
            cfg["cost_bps"] = float(req.cost_bps)
        if "benchmark" in fields_set and req.benchmark is not None:
            cfg["benchmark"] = req.benchmark
        if "start_date" in fields_set:
            cfg["start_date"] = req.start_date
        if "end_date" in fields_set:
            cfg["end_date"] = req.end_date
        if "include_replay_symbol" in fields_set and req.include_replay_symbol:
            cfg["include_replay_symbol"] = normalize_symbol(req.include_replay_symbol)
        if "compute_robustness" in fields_set and req.compute_robustness is not None:
            cfg["compute_robustness"] = bool(req.compute_robustness)
        if "name" in fields_set and req.name is not None:
            cfg["name"] = req.name
        if "horizon_months" in fields_set and req.horizon_months is not None:
            cfg["horizon_months"] = int(req.horizon_months)
        if "horizon_window_mode" in fields_set and req.horizon_window_mode is not None:
            cfg["horizon_window_mode"] = req.horizon_window_mode
        if "min_warmup_bars" in fields_set and req.min_warmup_bars is not None:
            cfg["min_warmup_bars"] = int(req.min_warmup_bars)
        if "active_tab" in fields_set and req.active_tab is not None:
            cfg["active_tab"] = req.active_tab
        if "initial_capital" in fields_set and req.initial_capital is not None:
            cfg["initial_capital"] = float(req.initial_capital)
        if "fee_model" in fields_set and req.fee_model is not None:
            cfg["fee_model"] = req.fee_model
        if "share_rounding" in fields_set and req.share_rounding is not None:
            cfg["share_rounding"] = req.share_rounding
        if "slippage_mode" in fields_set and req.slippage_mode is not None:
            cfg["slippage_mode"] = req.slippage_mode
        if "slippage_bps" in fields_set and req.slippage_bps is not None:
            cfg["slippage_bps"] = float(req.slippage_bps)
        if "use_dtb3_rf" in fields_set and req.use_dtb3_rf is not None:
            cfg["use_dtb3_rf"] = bool(req.use_dtb3_rf)
        if "cash_interest" in fields_set and req.cash_interest is not None:
            cfg["cash_interest"] = bool(req.cash_interest)
        execution_options = ("qty_step", "custom_fee", "custom_commission_bps", "custom_min_fee",
                             "custom_sell_stamp_bps", "custom_per_share_fee", "session_mode", "capital_currency")
        for option in execution_options:
            if option in fields_set:
                cfg[option] = getattr(req, option)
        extra = {k: cfg[k] for k in execution_options if cfg.get(k) is not None}
        for option in ("compute_marginal_overlays", "include_portfolio_row"):
            if getattr(req, option) is not None:
                cfg[option] = getattr(req, option)
        if "script_file" in fields_set or "script_code" in fields_set:
            cfg.update(script_file=None, script_code=None, script_symbols=[], resolved_code=None, declared_config={})
        if target_view == "scripts" and req.symbols is not None:
            cfg["script_symbols"] = [it["symbol"] for it in cfg["items"]]
        if "script_file" in fields_set:
            cfg["script_file"] = req.script_file
        if "script_code" in fields_set:
            cfg["script_code"] = req.script_code

        if target_view == "scripts" and req.action in {"run_python_script", "check_causality", "run_horizons", "configure"}:
            if cfg.get("script_file") or cfg.get("script_code"):
                code, _, _ = resolve_script_source(
                    self.store.directory, script_file=cfg.get("script_file"), script_code=cfg.get("script_code"),
                    strategies_root=self.strategies_directory(),
                )
                cfg["resolved_code"] = code
                analysis = validate_python_script_ast(code)
                cfg["declared_config"] = analysis.get("declared_config") or {}
                if not cfg.get("script_symbols"):
                    sym_list_declared = analysis.get("declared_universe") or []
                    cfg["items"] = [{"symbol": sym, "weight": 1 / len(sym_list_declared)} for sym in sym_list_declared]
        if target_view == "scripts":
            # Supplying a script starts a fresh run. An omitted source reuses the panel overrides.
            overrides = set(cfg.get("overrides", []))
            if {"script_file", "script_code"} & fields_set:
                overrides.clear()
            for field in fields_set & (EXECUTION | {"benchmark"}):
                if getattr(req, field) is None:
                    overrides.discard(field)
                else:
                    overrides.add(field)
            cfg["overrides"] = sorted(overrides)
            if cfg.get("resolved_code") and req.action == "configure":
                probe = PythonStrategyRunRequest(script_code=cfg["resolved_code"], **{k: cfg[k] for k in overrides})
                _, values, sources = resolve_script_config_with_sources(probe, cfg["declared_config"])
                cfg.update(values)
                cfg["config_sources"] = sources
        else:
            cfg["overrides"] = sorted(set(cfg.get("overrides", [])) | (fields_set & (EXECUTION | {"benchmark"})))
        if req.action == "configure" and cfg.get("session_mode") not in {None, "regular_daily"}:
            raise ValueError("缺少历史 23h 分时数据，不支持盘外撮合")
        admission["config_digest"] = hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]

        strat_name = next(
            (s["name"] for s in STRATEGY_CATALOG if s["id"] == cfg["strategy_id"]),
            str(cfg["strategy_id"]),
        )
        sym_list = [it["symbol"] for it in cfg["items"]]
        sym_preview = "、".join(s.replace(".US", "") for s in sym_list[:4]) + (
            f" 等 {len(sym_list)} 只" if len(sym_list) > 4 else ""
        )

        eff_sids = {it.get("strategy_id") or cfg["strategy_id"] for it in cfg["items"]}
        is_mixed_strat = len(eff_sids) > 1
        default_run_name = (
            f"分股策略组合（{len(cfg['items'])}只）"
            if is_mixed_strat
            else f"{strat_name} · {sym_preview}"
        )

        def _build_bt_request() -> BacktestRequest:
            return BacktestRequest(
                **extra,
                name=str(cfg.get("name") or "") or default_run_name,
                strategy_id=cfg["strategy_id"],
                items=[StrategyPortfolioItem.model_validate(it) for it in cfg["items"]],
                weight_mode=cfg["weight_mode"],
                rebalance=cfg["rebalance"],
                cost_bps=float(cfg["cost_bps"]),
                benchmark=cfg["benchmark"],
                start_date=cfg.get("start_date"),
                end_date=cfg.get("end_date"),
                strategy_params=dict(cfg.get("strategy_params") or {}),
                overlays=BacktestOverlayOptions.model_validate(cfg.get("overlays") or {}),
                include_replay_symbol=cfg.get("include_replay_symbol") or (sym_list[0] if sym_list else None),
                compute_marginal_overlays=cfg.get("compute_marginal_overlays", True),
                compute_robustness=bool(cfg.get("compute_robustness", False)),
                initial_capital=float(cfg.get("initial_capital", DEFAULT_INITIAL_CAPITAL)),
                fee_model=cfg.get("fee_model", DEFAULT_FEE_MODEL),
                share_rounding=cfg.get("share_rounding", DEFAULT_SHARE_ROUNDING),
                slippage_mode=cfg.get("slippage_mode", "none"),
                slippage_bps=float(cfg.get("slippage_bps", 0.0)),
                use_dtb3_rf=bool(cfg.get("use_dtb3_rf", False)),
                cash_interest=bool(cfg.get("cash_interest", False)),
            )

        action_result: dict | None = None
        status = "ok"
        summary = ""
        new_backtest: dict | None = None
        new_builtin_backtest: dict | None = None
        new_script_backtest: dict | None = None
        new_horizons: dict | None = None
        new_script_horizons: dict | None = None
        new_factor_audit: dict | None = None
        new_causality: dict | None = None
        new_compare_runs = prev_compare
        new_compare_res: dict | None = None
        new_script_compare_res: dict | None = None
        update_bt = False
        update_builtin_bt = False
        update_script_bt = False
        update_hm = False
        update_script_hm = False
        update_fa = False
        update_ca = False
        update_cmp = False
        update_script_cmp = False


        if req.action == "configure":
            summary = f"已配置「{str(cfg.get('name') or '') or (default_run_name if is_mixed_strat else strat_name)}」· {sym_preview}"
            action_result = {"config": cfg}

        elif req.action == "run_backtest":
            target_view = "builtin"
            bt_req = _build_bt_request()
            res = await self.run_backtest_job(bt_req)
            action_result = res
            if res.get("available"):
                new_backtest = res
                new_builtin_backtest = res
                update_bt = True
                update_builtin_bt = True
                if "active_tab" not in fields_set and cfg.get("active_tab") in {"horizons", "compare", "experiments"}:
                    cfg["active_tab"] = "curve"
                hl = res.get("headline") or {}
                ret_v = hl.get("total_return_pct")
                dd_v = hl.get("max_drawdown_pct")
                ret_txt = f"{ret_v:+.1f}%" if isinstance(ret_v, (int, float)) else "—"
                dd_txt = f"{dd_v:.1f}%" if isinstance(dd_v, (int, float)) else "—"
                summary = f"完成单次回测「{strat_name}」({sym_preview})：累计 {ret_txt} · 最大回撤 {dd_txt}"
            else:
                status = "error"
                summary = f"单次回测未完成：{res.get('reason') or '历史数据不足'}"

        elif req.action == "run_horizons":
            is_script_hm = target_view == "scripts"
            cfg.setdefault("include_portfolio_row", False)
            if is_script_hm and not (cfg.get("script_file") or cfg.get("resolved_code")):
                raise ValueError("脚本矩阵需要 script_file 或 script_code")
            target_view = "scripts" if is_script_hm else "builtin"
            hm_kwargs: dict[str, object] = {
                "symbols": sym_list,
                "strategy_id": cfg["strategy_id"],
                "strategy_params": dict(cfg.get("strategy_params") or {}),
                "overlays": BacktestOverlayOptions.model_validate(cfg.get("overlays") or {}),
                "horizon_months": int(cfg.get("horizon_months", 12)),
                "window_mode": cfg.get("horizon_window_mode", "rolling"),
                "start_date": cfg.get("start_date"),
                "end_date": cfg.get("end_date"),
                "min_warmup_bars": int(cfg.get("min_warmup_bars", 252)),
                "script_file": cfg.get("script_file") if is_script_hm else None,
                "script_code": cfg.get("resolved_code") if is_script_hm else None,
            }
            if is_script_hm:
                hm_kwargs["symbols"] = cfg.get("script_symbols", [])
                hm_kwargs.update({k: cfg[k] for k in cfg["overrides"] if k != "benchmark"})
            else:
                hm_kwargs.update(
                    **extra,
                    items=cfg["items"], weight_mode=cfg["weight_mode"], rebalance=cfg["rebalance"],
                    include_portfolio_row=cfg.get("include_portfolio_row", False),
                    cost_bps=float(cfg.get("cost_bps", 10.0)),
                    initial_capital=float(cfg.get("initial_capital", DEFAULT_INITIAL_CAPITAL)),
                    fee_model=cfg.get("fee_model", DEFAULT_FEE_MODEL),
                    share_rounding=cfg.get("share_rounding", DEFAULT_SHARE_ROUNDING),
                    slippage_mode=cfg.get("slippage_mode", "none"),
                    slippage_bps=float(cfg.get("slippage_bps", 0.0)),
                    use_dtb3_rf=bool(cfg.get("use_dtb3_rf", False)),
                    cash_interest=bool(cfg.get("cash_interest", False)),
                )
            hm_req = HorizonMatrixRequest(**hm_kwargs)
            res = await self.run_horizon_matrix_job(hm_req)
            action_result = res
            if res.get("available"):
                if is_script_hm:
                    new_script_horizons = res
                    update_script_hm = True
                else:
                    new_horizons = res
                    update_hm = True
                if "active_tab" not in fields_set:
                    cfg["active_tab"] = "horizons"
                sm = res.get("summary") or {}
                h_lbl = f"{hm_req.horizon_months}个月" if hm_req.horizon_months > 0 else "完整样本"
                m_lbl = "滚动" if hm_req.window_mode == "rolling" else "不重叠"
                summary = (
                    f"完成多起点回测（{h_lbl}{m_lbl} · {sym_preview}）："
                    f"双达标 {sm.get('dual_pass_count', 0)}/{sm.get('comparable_count', 0)}"
                )
            else:
                status = "error"
                summary = f"多起点回测未完成：{res.get('reason') or '窗口不足'}"

        elif req.action == "add_to_compare":
            target_view = "builtin"
            bt_req = _build_bt_request()
            label = str(req.name or f"{strat_name.split(' · ')[0]} · {sym_preview}")
            payload_dict = bt_req.model_copy(update={"name": label}).model_dump()
            new_compare_runs = [*prev_compare[-3:], {"label": label, "payload": payload_dict}]
            update_cmp = True
            if len(new_compare_runs) >= 2:
                cmp_req = BacktestCompareRequest(
                    runs=[BacktestRequest.model_validate(r["payload"]) for r in new_compare_runs]
                )
                cmp_res = await self.compare_backtest_jobs(cmp_req)
                new_compare_res = cmp_res
                action_result = cmp_res
                if cmp_res.get("available"):
                    if "active_tab" not in fields_set:
                        cfg["active_tab"] = "compare"
                    summary = f"已加入 PK 并完成 {len(new_compare_runs)} 套方案同屏对比"
                else:
                    status = "error"
                    summary = f"多方案 PK 未完成：{cmp_res.get('reason') or '共同交易日不足'}"
            else:
                summary = f"已将「{label}」加入 PK 队列（当前 1 套，再加入 1 套即可对比）"
                action_result = {"queued": len(new_compare_runs), "label": label}

        elif req.action == "clear_compare":
            target_view = "builtin"
            new_compare_runs = []
            new_compare_res = None
            update_cmp = True
            if cfg.get("active_tab") == "compare":
                cfg["active_tab"] = "curve"
            summary = "已清空多方案 PK 队列"
            action_result = {"cleared": True}

        elif req.action == "switch_tab":
            target_tab = cfg.get("active_tab", "curve")
            if target_tab == "experiments":
                target_view = "scripts"
            elif target_tab in {"replay", "factors"}:
                target_view = "builtin"
            if target_tab == "replay" and "include_replay_symbol" in fields_set:
                bt_req = _build_bt_request()
                res = await self.run_backtest_job(bt_req)
                if res.get("available"):
                    new_backtest = res
                    new_builtin_backtest = res
                    update_bt = True
                    update_builtin_bt = True
                action_result = res
            else:
                action_result = {"active_tab": target_tab, "replay_symbol": cfg.get("include_replay_symbol")}
            tab_names = {
                "curve": "收益与回撤曲线",
                "replay": "K 线买卖复盘",
                "horizons": "多起点回测",
                "compare": "多方案 PK",
                "factors": "因子体检",
                "experiments": "实验账本",
                "report": "专业量化报告",
            }
            summary = f"已切换至「{tab_names.get(str(target_tab), str(target_tab))}」"

        elif req.action == "save_portfolio":
            pf_name = (req.name or str(cfg.get("name") or "") or f"{strat_name.split(' · ')[0]}组合").strip()
            pf = StrategyPortfolio(
                id=str(cfg.get("portfolio_id") or ""),
                name=pf_name,
                description=(req.description or req.note or "由本机 Agent 创建的模拟策略组合").strip(),
                default_strategy_id=cfg["strategy_id"],
                weight_mode=cfg["weight_mode"],
                rebalance=cfg["rebalance"],
                start_date=cfg.get("start_date"),
                end_date=cfg.get("end_date"),
                items=[StrategyPortfolioItem.model_validate(it) for it in cfg["items"]],
            )
            saved = self.save_strategy_portfolio(pf, mode=mode)
            cfg["portfolio_id"] = saved["id"]
            cfg["name"] = saved["name"]
            summary = f"已保存模拟组合「{saved['name']}」（{len(saved['items'])} 只，与实盘隔离）"
            action_result = {"portfolio": saved}

        elif req.action == "load_portfolio":
            summary = f"已加载模拟组合「{cfg.get('name') or req.portfolio_id}」（{sym_preview}）"
            action_result = {"config": cfg}

        elif req.action == "list_scripts":
            target_view = "scripts"
            res_scripts = self.list_python_scripts()
            action_result = res_scripts
            summary = f"已列出本地 Python 策略脚本（{len(res_scripts['files'])} 个文件 + {len(res_scripts['starters'])} 个模板）"

        elif req.action == "run_python_script":
            target_view = "scripts"
            py_kwargs: dict[str, object] = {
                "script_file": cfg.get("script_file"),
                "script_code": cfg.get("resolved_code"),
                "name": str(req.name or cfg.get("name") or ""),
                "hypothesis": str(req.hypothesis or req.note or ""),
                "actor": req.actor.strip() or "Agent",
                "symbols": cfg.get("script_symbols", []),
                "start_date": cfg.get("start_date"),
                "end_date": cfg.get("end_date"),
                "check_causality": bool(req.check_causality if req.check_causality is not None else True),
                "save_experiment": bool(req.save_experiment if req.save_experiment is not None else True),
            }
            py_kwargs.update({k: cfg[k] for k in cfg["overrides"]})
            py_req = PythonStrategyRunRequest(**py_kwargs)
            res = await self.run_python_strategy_job(py_req)
            action_result = res
            if res.get("available"):
                new_backtest = res
                new_script_backtest = res
                update_bt = True
                update_script_bt = True
                if res.get("causality_check"):
                    new_causality = res["causality_check"]
                    update_ca = True
                if "active_tab" not in fields_set:
                    cfg["active_tab"] = "curve"
                hl = res.get("headline") or {}
                ret_v = hl.get("total_return_pct")
                dd_v = hl.get("max_drawdown_pct")
                c_ok = "零未来函数✓" if (res.get("causality_check") or {}).get("passed", True) else "⚠️未来函数告警"
                if not (res.get("causality_check") or {}).get("checked"):
                    c_ok = "未执行因果体检"
                summary = (
                    f"完成 Python 策略「{res.get('name')}」({c_ok})："
                    f"累计 {ret_v:+.1f}% · 最大回撤 {dd_v:.1f}%"
                    if isinstance(ret_v, (int, float)) and isinstance(dd_v, (int, float))
                    else f"完成 Python 策略「{res.get('name')}」({c_ok})"
                )
            else:
                status = "error"
                summary = f"Python 策略未完成：{res.get('reason') or '运行失败'}"

        elif req.action == "check_causality":
            target_view = "scripts"
            ca_req = PythonCausalityCheckRequest(
                script_file=cfg.get("script_file"),
                script_code=cfg.get("resolved_code"),
                symbols=cfg.get("script_symbols", []),
                start_date=cfg.get("start_date"),
                end_date=cfg.get("end_date"),
            )
            res = await self.check_python_causality_job(ca_req)
            action_result = res
            new_causality = res
            update_ca = True
            if res.get("passed"):
                summary = f"零未来函数体检通过：{res.get('script_file')}（截断 {res.get('cut_date')} 前 {res.get('checked_days')} 日完全一致）"
            else:
                status = "error"
                summary = str(res.get("reason") or "检测到未来函数泄露")

        elif req.action == "run_factor_audit":
            target_view = "builtin"
            fa_req = FactorAuditRequest(
                symbols=sym_list if ("symbols" in fields_set or "items" in fields_set) else [],
            )
            res = await self.run_factor_audit_job(fa_req)
            action_result = res
            if res.get("available"):
                new_factor_audit = res
                update_fa = True
                if "active_tab" not in fields_set:
                    cfg["active_tab"] = "factors"
                summary = f"完成 16 因子横截面与分板块体检（{res.get('included_symbols_count', 0)} 只美股 / {res.get('panel_observations', 0)} 截面）"
            else:
                status = "error"
                summary = f"因子体检未完成：{res.get('reason') or '样本不足'}"

        elif req.action == "compare_experiments":
            target_view = "scripts"
            eids = list(req.experiment_ids or [])
            if len(eids) < 2:
                raise ValueError("compare_experiments 至少需要 2 个 experiment_ids")
            cmp_res = self.compare_experiments_job(ExperimentCompareRequest(experiment_ids=eids[:4]))
            action_result = cmp_res
            if cmp_res.get("available"):
                new_script_compare_res = cmp_res
                update_script_cmp = True
                if "active_tab" not in fields_set:
                    cfg["active_tab"] = "compare"
                summary = f"已将 {len(cmp_res.get('series', []))} 轮实验拉入同屏 PK 对比"
            else:
                status = "error"
                summary = f"实验对比未完成：{cmp_res.get('reason') or '无共同交易日'}"

        duration_ms = int((time.monotonic() - t0) * 1000)
        now_iso = utcnow().isoformat()
        if action_result and action_result.get("effective_config"):
            if target_view == "scripts":
                cfg.update({k: v for k, v in action_result["effective_config"].items()
                            if not (k == "benchmark" and req.action == "run_horizons")})
                cfg["config_sources"] = action_result["config_sources"]
            else:
                sources = {k: "override" if k in cfg["overrides"] else "default"
                           for k in action_result["effective_config"]}
                action_result["config_sources"] = sources
                cfg["config_sources"] = sources
        if req.action == "switch_tab" and action_result and action_result.get("available") is False:
            status = "error"
            summary = action_result.get("reason") or "复盘未完成"

        with self.frame_lock:
            stale = (
                self.workbench_latest != admission["request_id"]
                or self.workbench_revision != admission["base_revision"] or self.settings.mode != mode
            )
            if not stale:
                self.workbench_revision += 1
            rev = self.workbench_revision
            record = {
                **admission,
                "stale": stale,
                "updated": [k for k, flag in (("backtest", update_bt), ("horizons", update_hm or update_script_hm),
                            ("causality", update_ca), ("compare", update_cmp or update_script_cmp),
                            ("factors", update_fa)) if flag],
                "id": f"wb-{rev}" if not stale else f"archived-{admission['request_id']}",
                "revision": rev,
                "timestamp": now_iso,
                "actor": req.actor.strip() or "Agent",
                "action": req.action,
                "status": status,
                "summary": summary,
                "tab": cfg.get("active_tab", "curve"),
                "duration_ms": duration_ms,
                "note": req.note.strip(),
            }
            st = self.workbench_state
            if stale:
                return {"ok": status == "ok", "stale": True, "revision": rev, "action_record": record,
                        "workbench_meta": self.workbench_meta(), "result": action_result}
            if status == "ok":
                self.workbench_configs[target_view] = cfg
                for kind in record["updated"]:
                    self.workbench_results[target_view, kind] = (self._result_digest(cfg, kind), rev)
            st["revision"] = rev
            st["updated_at"] = now_iso
            st["last_actor"] = record["actor"]
            st["last_action"] = req.action
            st["last_summary"] = summary
            st["target_view"] = target_view
            st["navigate_requested"] = status == "ok" and bool(req.navigate_to_backtest)
            st["config"] = self.workbench_configs[target_view]
            if update_bt:
                st["last_backtest"] = new_backtest
            if update_builtin_bt:
                st["last_builtin_backtest"] = new_builtin_backtest
            if update_script_bt:
                st["last_script_backtest"] = new_script_backtest
            if update_hm:
                st["last_horizons"] = new_horizons
            if update_script_hm:
                st["last_script_horizons"] = new_script_horizons
            if update_fa:
                st["last_factor_audit"] = new_factor_audit
            if update_ca:
                st["last_causality"] = new_causality
            if update_cmp:
                st["compare_runs"] = new_compare_runs
                st["last_compare"] = new_compare_res
            if update_script_cmp:
                st["last_script_compare"] = new_script_compare_res
            actions_list = list(st["actions"])
            actions_list.append(record)
            st["actions"] = actions_list[-20:]

        return {
            "stale": False,
            "ok": status == "ok",
            "revision": rev,
            "action_record": record,
            "workbench_meta": {**self.workbench_meta(), "pending": None},
            "result": action_result,
        }
