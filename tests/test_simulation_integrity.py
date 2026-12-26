"""Regression probes for v1.7.2–3. No live feeds or account data."""

import asyncio
import threading
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pandas as pd
import pytest

from signaldesk import script_runner, service
from signaldesk.computation import checkpoint
from signaldesk.demo import make_bars
from signaldesk.execution import (
    ExecutionConfig,
    PortfolioLedger,
    _solve_affordable_buy_qty,
    estimate_trade_fee,
)
from signaldesk.indicators import enrich
from signaldesk.markets import US
from signaldesk.models import (
    BacktestRequest,
    BacktestWorkbenchActionRequest,
    ComputeJobStartRequest,
    HorizonMatrixRequest,
    PythonStrategyRunRequest,
)
from signaldesk.service import Monitor
from signaldesk.storage import Store

NOW = datetime(2026, 12, 1, 22, tzinfo=timezone.utc)
SYM = "AAPL.US"
BODY = {"strategy_id": "buy_and_hold", "items": [{"symbol": SYM}]}
CODE = """UNIVERSE = ["AAPL.US"]
CONFIG = {"initial_capital": 5000}
def on_bar(ctx):
    return {"AAPL.US": 1.0}
"""


@pytest.fixture
def monitor(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDESK_DATA_DIR", str(tmp_path))
    store = Store(tmp_path)
    m = Monitor(store)
    m.settings.mode = "demo"
    yield m
    store.close()


async def until(condition):
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


def test_fee_conservation_and_affordable_units():
    cfg = ExecutionConfig(initial_capital=100)
    assert _solve_affordable_buy_qty(SYM, 10000, 10, 100, cfg, None)[0] == 9
    assert 90 + estimate_trade_fee(SYM, "BUY", 9, 10, cfg) == pytest.approx(92.017)
    for mode, unit in [("whole", 1), ("lot", 5), ("fractional", 0.1)]:
        conf = ExecutionConfig(share_rounding=mode, qty_step=0.1)
        for budget in (1, 12, 50, 100, 289):
            qty = _solve_affordable_buy_qty(SYM, 10000, 10, budget, conf, {SYM: 5})[0]
            expected = max(
                (
                    v
                    for i in range(1, 301)
                    if (v := i * unit) * 10 + estimate_trade_fee(SYM, "BUY", v, 10, conf) <= budget + 1e-9
                ),
                default=0,
            )
            assert qty == pytest.approx(expected)
    for count in (1, 98):
        ledger = PortfolioLedger(["2026-01-05", "2026-01-06", "2026-01-07"], [SYM], cfg)
        for t in range(3):
            before = (ledger.cash, ledger.shares[SYM])
            ledger.step_open(t, {SYM: 1}, {SYM: True})
            ledger.step_close(t, {SYM: 1}, {SYM: True})
            if t < 2:
                ledger.submit_orders(
                    ledger.dates[t],
                    [dict(symbol=SYM, side=["BUY", "SELL"][t], shares=count if t == 0 else 1)],
                )
        assert ledger.cash + ledger.shares[SYM] == pytest.approx(100 - ledger.total_commission)
        if count == 1:
            assert ledger.cash == pytest.approx(95.98)
            assert ledger.shares[SYM] == 0
        else:
            assert ledger.last_unfilled and (ledger.cash, ledger.shares[SYM]) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("tail", [5, 120])
async def test_no_truncated_replacement(monitor, monkeypatch, tail):
    old = make_bars(SYM, "day", NOW)[-500:]
    shifted = [{**b, **{k: b[k] / 2 for k in ("open", "close", "high", "low")}} for b in old]
    monitor.store.replace_bars("live", SYM, "day", old)
    budget = monitor.history_budget
    provider = "longport" if tail == 5 else "eastmoney"
    budget.record_provider("live", SYM, provider)
    prior = budget.provider_record("live", SYM)
    monkeypatch.setattr(budget, "provider_plan", lambda *a, **kw: [provider])
    monitor.feed = object()
    for candidate in (TimeoutError(), [], shifted[-300:], shifted[:-1], shifted):
        fetch = AsyncMock(side_effect=[shifted[-tail:], candidate])
        monkeypatch.setattr(monitor, "_read_daily", fetch)
        monkeypatch.setattr(monitor.public_history_sources["eastmoney"], "fetch_daily", fetch)
        reasons = {}
        result = await monitor._fetch_and_persist_daily(
            SYM, "live", action="incremental", manual=True, reasons_out=reasons
        )
        if candidate is shifted:
            assert result == (True, provider, True)
            assert monitor.store.bars("live", SYM, "day") == shifted
        else:
            assert result == (False, None, False) and reasons[SYM]
            assert monitor.store.bars("live", SYM, "day") == old
            assert budget.provider_record("live", SYM) == prior


@pytest.mark.asyncio
async def test_shared_cancel_clear_and_retry(monitor, monkeypatch):
    inputs = AsyncMock(return_value=({SYM: pd.DataFrame({"close": [1, 2]})}, {}, None, {}))
    monkeypatch.setattr(monitor, "_collect_backtest_inputs", inputs)
    started, release, exited = threading.Event(), threading.Event(), threading.Event()
    calls = []

    def run(*args, **kwargs):
        calls.append(1)
        started.set()
        try:
            while not release.wait(0.01):
                checkpoint()
            return {"available": True}
        finally:
            exited.set()

    monkeypatch.setattr(service, "run_backtest", run)
    job = ComputeJobStartRequest(kind="strategy_backtest", payload=BODY)
    try:
        ids = [monitor.start_compute_job(job)["job_id"] for _ in range(4)]
        await until(started.is_set)
        monitor.delete_compute_job(ids[0])
        await until(lambda: ids[0] not in monitor.script_job_tasks)
        assert not exited.is_set() and inputs.await_count == len(calls) == 1
        monitor.clear_backtest_cache()
        release.set()
        await until(lambda: not monitor.script_job_tasks)
        assert all(monitor.get_compute_job(k)["status"] == "done" for k in ids[1:])
        assert monitor.store.sim_cache_stats()["snapshots"] == 0 and not monitor.backtest_result_cache

        started.clear()
        exited.clear()
        release.clear()
        jid = monitor.start_compute_job(job)["job_id"]
        await until(started.is_set)
        monitor.delete_compute_job(jid)
        monitor.delete_compute_job(jid)
        assert monitor.get_compute_job(jid)["stage"] == "取消中"
        await until(lambda: not monitor.script_job_tasks)
        assert exited.is_set() and not monitor.scheduler.flights
        assert monitor.get_compute_job(jid)["stage"] == "已取消"
        assert monitor.store.sim_cache_stats()["snapshots"] == 0
        release.set()
        await monitor.run_backtest_job(BacktestRequest(**BODY))
        assert len(calls) == 3 and monitor.store.sim_cache_stats()["snapshots"] == 1
    finally:
        release.set()


@pytest.mark.asyncio
async def test_job_capacity_and_paging(monitor, monkeypatch):
    gate = asyncio.Event()
    active = 0
    peak = 0

    async def collect(*args, **kwargs):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        await gate.wait()
        active -= 1
        return {}, {}, None, {}

    monkeypatch.setattr(monitor, "_collect_backtest_inputs", collect)
    monkeypatch.setattr(service, "run_backtest", lambda *a, **kw: {"available": True})
    ids = [
        monitor.start_compute_job(
            ComputeJobStartRequest(kind="strategy_backtest", payload={**BODY, "initial_capital": 5000 + i})
        )["job_id"]
        for i in range(32)
    ]
    try:
        await until(lambda: active == 4)
        assert len(monitor.list_compute_jobs(limit=1)) == 32
        with pytest.raises(ValueError, match="队列已满"):
            monitor.start_compute_job(ComputeJobStartRequest(kind="strategy_backtest", payload=BODY))
    finally:
        gate.set()
    await until(lambda: not monitor.script_job_tasks)
    assert peak == 4 and len(monitor.list_compute_jobs()) == 25
    assert len(monitor.list_compute_jobs(offset=20, limit=10)) == 5
    assert all(monitor.get_compute_job(jid)["status"] == "done" for jid in ids)


@pytest.mark.asyncio
async def test_script_freeze_and_save_on_hit(monitor, monkeypatch):
    source = [CODE]
    calls = []

    def read_script(*a, **kw):
        return {"filename": "demo.py", "code": source[0]}

    async def frame(*a, **kw):
        source[0] = CODE.replace("5000", "7500")
        return pd.DataFrame({"close": [1, 2]})

    def sandbox(req, *a, **kw):
        calls.append(req.script_code)
        return {
            "available": True,
            "effective_config": {"initial_capital": 5000 if "5000" in req.script_code else 7500},
        }

    monkeypatch.setattr(script_runner, "read_local_script", read_script)
    monkeypatch.setattr(monitor, "ensure_backtest_frame", frame)
    monkeypatch.setattr(service, "run_python_strategy", sandbox)
    req = PythonStrategyRunRequest(script_file="demo.py", save_experiment=False)
    await asyncio.gather(*(monitor.run_python_strategy_job(req) for _ in range(3)))
    assert calls == [CODE] and not monitor.store.list_experiments()
    assert (await monitor.run_python_strategy_job(req))["effective_config"]["initial_capital"] == 7500
    source[0] = CODE
    save = req.model_copy(update={"save_experiment": True})
    results = await asyncio.gather(*(monitor.run_python_strategy_job(save) for _ in range(3)))
    assert all(r["cached_hit"] for r in results) and len(calls) == 2
    assert len({r["experiment"]["id"] for r in results}) == len(monitor.store.list_experiments()) == 1
    source[0] = CODE
    await monitor.run_python_strategy_job(save.model_copy(update={"experiment_key": "another"}))
    assert len(monitor.store.list_experiments()) == 2
    assert all(e["script_code"] == CODE for e in monitor.store.list_experiments())


@pytest.mark.asyncio
async def test_revisions_and_execution_gates(monitor, monkeypatch):
    frame = pd.DataFrame({"open": [1.0, 2.0, 3.0], "close": [1.0, 2.0, 3.0], "volume": [1.0, 2.0, 3.0]})
    monkeypatch.setattr(
        monitor, "_collect_backtest_inputs", AsyncMock(return_value=({SYM: frame}, {}, None, {}))
    )
    monkeypatch.setattr(service, "run_backtest", lambda *a, **kw: {"available": True})
    req = BacktestRequest(**BODY)
    for key in ("open", "volume"):
        await monitor.run_backtest_job(req)
        assert (await monitor.run_backtest_job(req))["cached_hit"]
        frame.loc[1, key] *= 1.08
        monitor.backtest_result_cache.clear()
        assert not (await monitor.run_backtest_job(req)).get("cached_hit")
    assert monitor._fred_content_signature(
        {"series": {"x": [1, 3]}}, mode="demo"
    ) != monitor._fred_content_signature({"series": {"x": [2, 3]}}, mode="demo")
    for sym, ccy in [("00700.HK", "HKD"), ("600519.SH", "CNY")]:
        result = await monitor.run_backtest_job(BacktestRequest(items=[{"symbol": sym}]))
        assert not result["available"] and ccy in result["reason"]
    params = {"session_mode": "extended_24h"}
    results = [
        await monitor.run_backtest_job(BacktestRequest(**BODY, **params)),
        await monitor.run_horizon_matrix_job(HorizonMatrixRequest(symbols=[SYM], **params)),
        await monitor.run_python_strategy_job(PythonStrategyRunRequest(script_code=CODE, **params)),
        await monitor.run_horizon_matrix_job(HorizonMatrixRequest(script_code=CODE, **params)),
        (
            await monitor.execute_workbench_action(
                BacktestWorkbenchActionRequest(action="run_backtest", symbols=[SYM], **params)
            )
        )["result"],
    ]
    assert all(not r["available"] and "23h" in r["reason"] for r in results)


def test_cache_bytes_and_warning_boundary(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monitor = Monitor(store)
    assert store.sim_cache_stats()["bytes_estimate"] == 0
    store.set("exp-result:x", "旧")
    store.set("exp-result:x", "中文😀")
    store.set("unrelated", "ignored")
    store.replace_bars("backtest-demo", SYM, "day", [{"timestamp": "2026-01-01", "label": "测试"}])
    size = len('"中文😀"'.encode()) + len(store.db.execute("SELECT payload FROM bars").fetchone()[0].encode())
    monkeypatch.setattr(service, "BACKTEST_CACHE_WARN_MB", (size + 1) / 1024**2)
    stats = monitor.backtest_cache_stats()
    assert stats["total_bytes_estimate"] == size and not stats["over_limit"]
    assert not monitor.backtest_cache_warning_summary()["over_limit"]
    store.set("exp-result:x", "中文😀!")
    assert monitor.backtest_cache_warning_summary(force=True)["over_limit"]
    monitor.clear_backtest_cache()
    assert monitor.backtest_cache_stats()["total_bytes_estimate"] == 0
    store.close()


def test_size_and_lru_restart(tmp_path):
    store = Store(tmp_path)
    prefix = "bt-sim-cache:"
    for key in "ABC":
        store.put_sim_cache(prefix, "bt-sim-cache-index", key, {"available": True}, max_entries=2)
        if key == "B":
            store.get_sim_cache(prefix, "A")
    assert store.get_sim_cache(prefix, "A") and store.get_sim_cache(prefix, "B") is None
    store.put_sim_cache(prefix, "bt-sim-cache-index", "X", {"title": "测" * 100}, max_bytes=50)
    assert not store.get_sim_cache(prefix, "X")
    store.save_experiment({"id": "kept"}, {"available": True})
    for i in range(63):
        store.put_sim_cache("python-sim-cache:", "python-sim-cache-index", str(i), {"i": i}, max_entries=60)
    store.close()
    store = Store(tmp_path)
    keys = store.get("python-sim-cache-index")
    assert len(keys) == 60 and store.sim_cache_stats()["snapshots"] == 61
    expected = sum(len(value.encode()) for key, value in store.db.execute("SELECT key,value FROM kv")
                   if key.startswith(("bt-sim-cache", "python-sim-cache", "exp-result:")))
    assert store.sim_cache_stats()["bytes_estimate"] == expected
    assert store.get_experiment_result("kept") and all(
        store.get_sim_cache("python-sim-cache:", k) for k in keys
    )
    store.close()


def test_late_leak_and_warmup(monitor):
    code = """UNIVERSE = ["AAPL.US"]
def compute_indicators(data):
    out = {}
    for sym, df in data.items():
        c = df["close"]
        out[sym] = {"future": c.shift(-1).where(df["date"] > "2026-03-01", c)}
    return out
def on_bar(ctx):
    return {"AAPL.US": 1.0}
"""
    frame = enrich(make_bars(SYM, "day", NOW), "day", NOW, monitor.settings.rules, US)
    res = script_runner.run_python_strategy(
        PythonStrategyRunRequest(script_code=code, start_date="2025-01-01", end_date="2026-11-20"),
        monitor.store.directory,
        {SYM: frame},
    )
    check = res["causality_check"]
    assert check["checked"] and not check["passed"]
    assert len(check["cut_dates"]) >= 3 and "2026-03-01" < check["first_diff"]["date"] < "2026-11-20"
    assert not script_runner.run_causality_check(CODE, ["2026-01-01"], [], {}, {})["checked"]


@pytest.mark.asyncio
async def test_cancel_sandbox_reaps_only_last_subscriber(monitor, monkeypatch):
    frame = enrich(make_bars(SYM, "day", NOW), "day", NOW, monitor.settings.rules, US)
    monkeypatch.setattr(monitor, "ensure_backtest_frame", AsyncMock(return_value=frame))
    job = ComputeJobStartRequest(kind="python_script", payload={"script_code": CODE})
    ids = [monitor.start_compute_job(job)["job_id"] for _ in range(3)]
    await until(lambda: bool(script_runner._ACTIVE_WORKERS))
    with script_runner._ACTIVE_WORKERS_LOCK:
        (worker,) = script_runner._ACTIVE_WORKERS
    monitor.delete_compute_job(ids[0])
    await until(lambda: ids[0] not in monitor.script_job_tasks)
    assert worker.poll() is None
    for key in ids[1:]:
        monitor.delete_compute_job(key)
    await until(lambda: not monitor.script_job_tasks)
    assert worker.poll() is not None and not script_runner._ACTIVE_WORKERS
    assert not monitor.store.list_experiments() and not monitor.store.sim_cache_stats()["snapshots"]


@pytest.mark.asyncio
async def test_matrix_configuration_identity(monitor, monkeypatch):
    frame = pd.DataFrame({"close": [1.0, 2.0, 3.0]})
    monkeypatch.setattr(monitor, "ensure_backtest_frame", AsyncMock(return_value=frame))
    monkeypatch.setattr(service, "prepare_symbol_data", lambda *a, **kw: object())
    monkeypatch.setattr(service, "run_horizon_matrix", lambda *a, **kw: {"available": True})
    monkeypatch.setattr(service, "run_python_horizon_matrix", lambda *a, **kw: {"available": True})
    for script in (None, CODE):
        base = HorizonMatrixRequest(
            symbols=[SYM], script_code=script, fee_model="custom", share_rounding="fractional"
        )
        for field, value in [
            ("qty_step", 0.1),
            ("custom_min_fee", 2.0),
            ("custom_sell_stamp_bps", 5.0),
            ("custom_per_share_fee", 0.01),
            ("custom_commission_bps", 1.0),
            ("custom_fee", {"min_fee": 5.0, "commission_bps": 4.0}),
        ]:
            req = base.model_copy(update={field: value})
            assert not (await monitor.run_horizon_matrix_job(req)).get("cached")
            if isinstance(value, dict):
                req = base.model_copy(update={field: dict(reversed(value.items()))})
            assert (await monitor.run_horizon_matrix_job(req))["cached"]


@pytest.mark.asyncio
async def test_failed_flight_can_be_retried(monitor, monkeypatch):
    collect = AsyncMock(side_effect=[ValueError("unavailable"), ({}, {}, None, {})])
    monkeypatch.setattr(monitor, "_collect_backtest_inputs", collect)
    monkeypatch.setattr(service, "run_backtest", lambda *a, **kw: {"available": True})
    req = BacktestRequest(**BODY)
    errors = await asyncio.gather(*(monitor.run_backtest_job(req) for _ in range(3)), return_exceptions=True)
    assert all(isinstance(err, ValueError) for err in errors)
    assert not monitor.scheduler.flights
    assert (await monitor.run_backtest_job(req))["available"]


@pytest.mark.parametrize("model", ["fixed_bps", "longbridge"])
@pytest.mark.slow
def test_windows_and_marginals_share_execution(monitor, monkeypatch, model):
    from signaldesk import backtest

    frame = enrich(make_bars(SYM, "day", NOW), "day", NOW, monitor.settings.rules, US)
    kwargs = dict(initial_capital=1234, fee_model=model, strategy_id="ma200_trend")
    original = backtest._run_portfolio_pass
    configs = []

    def capture(*a, **kw):
        configs.append((kw["exec_cfg"], kw["rf_daily_map"], kw["lot_sizes"]))
        return original(*a, **kw)

    monkeypatch.setattr(backtest, "_run_portfolio_pass", capture)
    request = BacktestRequest(
        **kwargs,
        items=BODY["items"],
        compute_marginal_overlays=True,
        compute_robustness=True,
        overlays={"macro_headwind_defense": True},
    )
    lots = {SYM: 2}
    report = backtest.run_backtest(request, {SYM: frame}, lot_sizes=lots)
    assert len(configs) >= 4 and all(c == configs[0] for c in configs)
    assert configs[0][0].initial_capital == 1234 and configs[0][0].fee_model == model
    assert configs[0][-1] == lots
    assert report["marginal_overlays"][0]["delta_max_dd_pct"] == 0
    assert report["marginal_overlays"][0]["delta_cagr_pct"] == 0
    matrix = backtest.run_horizon_matrix(
        HorizonMatrixRequest(**kwargs, symbols=[SYM], horizon_months=12, window_mode="disjoint"),
        {SYM: frame},
        lot_sizes=lots,
    )
    cells = [c for c in matrix["rows"][0]["cells"] if c["status"] != "missing"]
    assert cells
    for cell in cells:
        single = backtest.run_backtest(
            BacktestRequest(
                **kwargs, items=BODY["items"], start_date=cell["start_date"], end_date=cell["end_date"]
            ),
            {SYM: frame},
            lot_sizes=lots,
        )
        assert single["headline"]["total_return_pct"] == cell["strategy_return_pct"]
        assert single["headline"]["max_drawdown_pct"] == cell["strategy_max_dd_pct"]
        assert single["capital_summary"]["total_cost"] == cell["total_cost"]
        assert len(single["fill_trades"]) == cell["fill_count"]
    low = backtest.run_horizon_matrix(
        HorizonMatrixRequest(
            initial_capital=100, symbols=[SYM], strategy_id="buy_and_hold", window_mode="disjoint"
        ),
        {SYM: frame},
    )
    for cell in low["rows"][0]["cells"]:
        if cell["status"] != "missing":
            assert cell["ending_cash"] == cell["hold_ending_cash"] == 100
            assert cell["fill_count"] == cell["hold_fill_count"] == cell["avg_exposure_pct"] == 0


@pytest.mark.asyncio
async def test_generation_is_captured_before_task_runs(monitor, monkeypatch):
    monkeypatch.setattr(monitor, "_collect_backtest_inputs", AsyncMock(return_value=({}, {}, None, {})))
    monkeypatch.setattr(service, "run_backtest", lambda *a, **kw: {"available": True})
    monitor.start_compute_job(ComputeJobStartRequest(kind="strategy_backtest", payload=BODY))
    monitor.clear_backtest_cache()
    await until(lambda: not monitor.script_job_tasks)
    assert not monitor.store.sim_cache_stats()["snapshots"] and not monitor.backtest_result_cache


@pytest.mark.asyncio
async def test_monitor_shutdown_drains_worker(tmp_path, monkeypatch):
    m = Monitor(Store(tmp_path))
    frame = enrich(make_bars(SYM, "day", NOW), "day", NOW, m.settings.rules, US)
    monkeypatch.setattr(m, "ensure_backtest_frame", AsyncMock(return_value=frame))
    m.start_compute_job(ComputeJobStartRequest(kind="python_script", payload={"script_code": CODE}))
    await until(lambda: bool(script_runner._ACTIVE_WORKERS))
    await asyncio.wait_for(m.stop(), timeout=5)
    assert not script_runner._ACTIVE_WORKERS and not m.scheduler.flights and not m.script_job_tasks


@pytest.mark.parametrize("field", ["cash", "last_fills", "positions"])
def test_causality_detects_ledger_only_offset(monkeypatch, field):
    dates = [str(d.date()) for d in pd.date_range("2026-01-01", periods=60)]

    calls = []
    source = {"date": dates[::2], "close": [100] * 30}

    def serialize(*args, **kwargs):
        calls.append(kwargs["cutoff_date"])
        return {SYM: source}

    def simulate(payload, **kwargs):
        baseline, *prefixes, perturbed = payload["checks"]
        assert baseline["frames"][SYM]["close"] == [100] * 30
        assert perturbed["frames"][SYM]["close"][-1] == 127
        for case in prefixes:
            assert case["frames"][SYM]["date"] == case["dates"][::2]
        outputs = []
        for i, case in enumerate(payload["checks"]):
            days = [dict(cash=100, last_fills=[], positions={}) for _ in case["dates"]]
            if i == 2:
                days[5][field] = 99
            outputs.append(
                {
                    "warmup_bars": 0,
                    "actions_by_day": [None] * len(days),
                    "indicator_digest": {},
                    "ledger_days": days,
                }
            )
        return {"ok": True, "checks": outputs}

    monkeypatch.setattr(script_runner, "_invoke_worker_subprocess", simulate)
    monkeypatch.setattr(script_runner, "_serialize_prepared_for_worker", serialize)
    check = script_runner.run_causality_check(CODE, dates, [SYM], {}, {})
    assert calls == [dates[-1]] and source["close"] == [100] * 30
    assert check["checked"] and not check["passed"] and check["first_diff"]["object"] == field


@pytest.mark.asyncio
async def test_idle_dashboard_disconnect_exits_before_heartbeat(tmp_path, monkeypatch):
    from starlette.websockets import WebSocket

    from signaldesk import app as web

    monkeypatch.setattr(web, "session_token", lambda: "demo-session")
    app = web.create_app(tmp_path, background=False)
    monitor = app.state.monitor
    monkeypatch.setattr(monitor, "snapshot", AsyncMock(return_value={}))
    endpoint = next(route.endpoint for route in app.routes if route.path == "/api/stream")
    scope = {
        "type": "websocket",
        "client": ("127.0.0.1", 40000),
        "headers": [(b"host", b"127.0.0.1"), (b"cookie", b"signaldesk_session=demo-session")],
    }
    receive = AsyncMock(side_effect=[{"type": "websocket.connect"}, {"type": "websocket.disconnect", "code": 1000}])
    send = AsyncMock()
    try:
        await asyncio.wait_for(endpoint(WebSocket(scope, receive, send)), timeout=1)
        assert send.await_args_list[0].args[0]["type"] == "websocket.accept"
        assert receive.await_count == 2
    finally:
        await monitor.stop()


@pytest.mark.asyncio
async def test_matrix_file_frozen_at_acceptance(monitor, monkeypatch):
    source = [CODE]
    ran = []

    def read_file(*a, **kw):
        return {"filename": "matrix.py", "code": source[0]}

    def matrix(**kwargs):
        ran.append(kwargs["script_code"])
        return {"available": True, "script_hash": script_runner.validate_python_script_ast(ran[-1])["code_hash"]}

    monkeypatch.setattr(script_runner, "read_local_script", read_file)
    monkeypatch.setattr(service, "run_python_horizon_matrix", matrix)
    monkeypatch.setattr(monitor, "ensure_backtest_frame", AsyncMock(return_value=pd.DataFrame({"close": [1, 2]})))
    req = ComputeJobStartRequest(kind="horizon_matrix", payload={"script_file": "matrix.py"})
    first = monitor.start_compute_job(req)
    source[0] = CODE.replace("5000", "7500")
    await until(lambda: not monitor.script_job_tasks)
    second = monitor.start_compute_job(req)
    await until(lambda: not monitor.script_job_tasks)
    assert ran == [CODE, source[0]]
    source[0] = CODE
    final = monitor.start_compute_job(req)
    await until(lambda: not monitor.script_job_tasks)
    a, b, c = [monitor.get_compute_job(job["job_id"])["result"] for job in (first, second, final)]
    assert a["script_hash"] == c["script_hash"] != b["script_hash"]
    assert c["cached"] and len(ran) == 2


@pytest.mark.asyncio
async def test_revised_bars_after_restart(tmp_path, monkeypatch):
    req = BacktestRequest(**BODY)
    bars = make_bars(SYM, "day", NOW)[-320:]

    def simulate(req, frames, **kw):
        return {"available": True, "price": float(frames[SYM]["open"].iloc[1])}

    monkeypatch.setattr(service, "run_backtest", simulate)
    for phase in range(4):
        store = Store(tmp_path)
        monitor = Monitor(store)
        try:
            if phase == 0:
                store.replace_bars("backtest-demo", SYM, "day", bars)
            if phase == 2:
                bars[1]["open"] *= 1.08
                bars[1]["high"] *= 1.08
                store.put_bars("backtest-demo", SYM, "day", bars)
            if phase == 3:
                store.clear_simulation_caches()
            report = await monitor.run_backtest_job(req)
            assert report["price"] == bars[1]["open"]
            assert bool(report.get("cached_hit")) == (phase == 1)
        finally:
            store.close()


async def test_cached_lookup_shared_off_loop_and_discarded_after_clear(tmp_path, monkeypatch):
    from signaldesk.app import create_app

    app = create_app(tmp_path, background=False)
    monitor = app.state.monitor
    route = next(r.endpoint for r in app.routes if r.path == "/api/backtest/scripts/cached-lookup")
    entered, release = threading.Event(), threading.Event()
    calls = []

    def pause(req):
        calls.append(req.script_code)
        entered.set()
        release.wait(4)
        return {"found": True, "match_kind": "exact"}

    monkeypatch.setattr(monitor, "lookup_python_script_cached_result", pause)
    req = PythonStrategyRunRequest(script_code=CODE)
    # Even with every simulation slot occupied a read must make progress.
    for _ in range(4):
        await monitor.scheduler.slots.acquire()
    tasks = [asyncio.create_task(route(req)) for _ in range(4)]
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        assert not release.is_set() and not tasks[0].done()
        tasks[0].cancel()
        await asyncio.gather(tasks[0], return_exceptions=True)
        assert len(monitor.scheduler.flights) == 1 and monitor.scheduler.lookup_slot.locked()
        await asyncio.wait_for(monitor.snapshot(), 2)
        monitor.clear_backtest_cache()
        release.set()
        assert await asyncio.gather(*tasks[1:]) == [{"found": False}] * 3
        assert calls == [CODE] and not monitor.scheduler.flights
    finally:
        release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        for _ in range(4):
            monitor.scheduler.slots.release()
        await monitor.stop()


async def test_socket_round_shared_and_separately_redacted(tmp_path, monkeypatch):
    import json

    from starlette.websockets import WebSocket

    from signaldesk import app as web

    monkeypatch.setattr(web, "session_token", lambda: "demo-session")
    app = web.create_app(tmp_path, background=False, lan=True)
    monitor = app.state.monitor
    monkeypatch.setattr(app.state.lan_auth, "verify_token", lambda *a, **kw: "paired")
    monkeypatch.setattr(app.state.lan_auth, "is_device_active", lambda device: True)
    endpoint = next(r.endpoint for r in app.routes if r.path == "/api/stream")
    snapshots, sent = [], []
    release = asyncio.Event()

    async def snapshot():
        snapshots.append(1)
        await release.wait()
        return {"mode": "demo", "stocks": [{"cost_price": 1}], "summary": {}, "workbench_meta": {"revision": 7}}

    async def connect(remote):
        queue = asyncio.Queue()
        await queue.put({"type": "websocket.connect"})
        scope = {"type": "websocket", "client": ("192.168.1.20" if remote else "127.0.0.1", 40000),
                 "headers": [(b"host", b"192.168.1.10:8765" if remote else b"127.0.0.1"),
                             (b"cookie", b"signaldesk_session=demo-session")]}
        async def send(msg):
            if msg["type"] == "websocket.send":
                sent.append((remote, json.loads(msg["text"])))
                await queue.put({"type": "websocket.disconnect", "code": 1000})
        await endpoint(WebSocket(scope, queue.get, send))

    monkeypatch.setattr(monitor, "snapshot", snapshot)
    sockets = [asyncio.create_task(connect(remote)) for remote in (True, False, False)]
    try:
        await until(lambda: snapshots)
        release.set()
        await asyncio.wait_for(asyncio.gather(*sockets), 3)
        assert len(snapshots) == 1 and len(sent) == 3
        for remote, payload in sent:
            assert ("cost_price" in payload["stocks"][0]) != remote
            assert ("workbench_meta" in payload) != remote
        await connect(False)
        assert len(snapshots) == 2
    finally:
        release.set()
        await monitor.stop()


def test_script_empty_cache_skips_bars_but_keeps_saved_experiment(monitor, monkeypatch):
    req = PythonStrategyRunRequest(script_code=CODE)
    calls = []
    monkeypatch.setattr(monitor, "_peek_cached_backtest_frame", lambda sym, **kw: calls.append(sym))
    experiments = []
    monkeypatch.setattr(monitor.store, "list_experiments", lambda limit: experiments)
    assert not monitor.lookup_python_script_cached_result(req)["found"]
    assert not calls
    info = script_runner.validate_python_script_ast(CODE)
    _, cfg, _ = service.resolve_script_config_with_sources(req, info["declared_config"])
    experiments.append(dict(id="example", mode="python_script", symbols=[SYM],
                            script_hash=info["code_hash"], capital_config=cfg))
    monitor.store.set("exp-result:example", {"available": True})
    assert monitor.lookup_python_script_cached_result(req)["match_kind"] == "stale_bars"
    assert not calls
    monitor.store.set("python-sim-cache:legacy", {"available": True})
    assert monitor.store.has_script_simulation()
    monitor.lookup_python_script_cached_result(req)
    assert calls.count(SYM) == 1 and calls.count("SPY.US") == 1
