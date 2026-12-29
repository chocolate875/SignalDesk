import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

from signaldesk import market_flow
from signaldesk.app import _agent_route_allowed, create_app
from signaldesk.market_flow import (
    FlowFeed,
    Second,
    Stream,
    distribution,
    flow_line,
    order_book,
    pool_flow,
    pressure,
)
from signaldesk.models import Allocation


def test_pressure_and_price_are_independent():
    bins = {0: Second(101, 101, 60, 40, 20), 59: Second(100, 100)}
    result = pressure(bins, 0, 60, 0)
    assert result["ratio"] == 0.2
    assert round(result["neutral"] * 100, 1) == 16.7
    assert result["trend"] == "买向成交更多，但价格仍在下跌"
    assert "窗口" in pressure(bins, 0, 60, 1)["reason"]
    bins[0] = Second(99, 99, 40, 60)
    assert "但价格仍在上涨" in pressure(bins, 0, 60, 0)["trend"]
    bins[0] = Second(100, 100, 10, 10)
    assert pressure(bins, 0, 60, 0)["trend"] == "买卖成交接近，价格基本持平"
    bins[0] = Second(100, 100, neutral=20)
    assert pressure(bins, 0, 60, 0)["ratio"] is None
    assert "延迟" in pressure(bins, 0, 120, 0)["reason"]
    assert pressure({59: Second(9, 9, 10)}, 0, 60, 0)["change"] is None


def test_depth_and_capital_snapshots():
    now = datetime.now(timezone.utc)
    raw = NS(bids=[NS(price=9, volume=300, position=1)], asks=[NS(price=10, volume=100, position=1)])
    book = order_book(raw, 5, now)
    assert book["levels"] == 1 and book["ratio"] == 0.5
    raw.bids[0].volume = 0
    assert "缺档" in order_book(raw, 1, now)["reason"]
    funds = NS(
        timestamp=now,
        capital_in=NS(large=100, medium=20, small=5),
        capital_out=NS(large=30, medium=20, small=10),
    )
    net = distribution(funds, now, True)
    assert (net["large"], net["medium"], net["small"]) == (70, 0, -5)
    funds.timestamp -= timedelta(days=1)
    assert "reason" in distribution(funds, now, True)
    funds.timestamp, funds.capital_out = now, None
    assert "reason" in distribution(funds, now, True)
    noon = now.replace(hour=12)
    point = NS(timestamp=noon, inflow=50)
    line = flow_line([point, point, NS(timestamp=noon - timedelta(minutes=1), inflow=5)], noon)
    assert [x[1] for x in line["points"]] == [5, 50]


LP = NS(SubType=NS(Trade=1, Depth=2), TradeSession=NS(Intraday=0), TradeDirection=NS(Up=1, Down=2))


def test_stream_split_and_bound():
    stream = Stream(100, cutoff=100)

    def trade(t):
        return NS(
            trade_session=0,
            timestamp=datetime.fromtimestamp(t, timezone.utc),
            price=10,
            volume=3,
            direction=1,
        )

    batch = [trade(99), trade(100), trade(100), trade(101)]
    stream.add(batch, LP, 100, history=True)
    stream.add(batch, LP, 100)
    assert {t: row.buy for t, row in stream.bins.items()} == {99: 30, 100: 60}
    for t in range(101, 2000):
        stream.add([trade(t)], LP, t)
    assert len(stream.bins) <= 920


async def test_shared_subscription_and_pool():
    subscriptions, removals = [], []
    ctx = NS(
        set_on_trades=lambda cb: None,
        set_on_depth=lambda cb: None,
        subscribe=lambda symbols, types: subscriptions.extend(types),
        unsubscribe=lambda symbols, types: removals.extend(types),
    )
    feed = FlowFeed(ctx, LP)
    now = datetime.now(timezone.utc)
    args = ("TEST.US", now, int(now.timestamp()) - 600, 5, 1)
    await asyncio.gather(feed.snapshot(*args), feed.snapshot(*args))
    assert subscriptions == [1, 2]
    stream = feed.streams["TEST.US"]
    await feed._expire("TEST.US", stream, 1)
    assert not removals
    stream.timer.cancel()
    await feed._expire("TEST.US", stream, 2)
    assert removals == subscriptions and not feed.streams
    feed.on_depth("TEST.US", NS())
    assert not feed.streams

    from signaldesk.market_flow import clock

    items = [
        Allocation(symbol=s, in_watchlist=True)
        for s in ("TEST.US", "TEST.US", "AAPL.US", "700.HK", "600000.SH", "000001.SZ")
    ]
    for item in items:
        data = {"large": 5} if item.symbol != "AAPL.US" else {"reason": "无权限"}
        feed.cache[(item.symbol, False)] = (time.monotonic(), clock(item.symbol)[0].date(), data)
    groups = {g["currency"]: g for g in (await pool_flow(items, False, feed))["groups"]}
    assert groups.keys() == {"USD", "HKD", "CNY"}
    assert groups["USD"]["total"] == 2 and groups["USD"]["covered"] == 1
    assert groups["USD"]["net"] == 5 and groups["CNY"]["net"] == 10


def test_flow_api_is_separate_and_scoped(tmp_path):
    with TestClient(create_app(tmp_path, background=False)) as client:
        path = "/api/market-flow"
        assert client.get(path).status_code == 401
        assert not _agent_route_allowed("GET", path + "/TEST.US")
        client.get("/api/bootstrap")
        symbol = client.app.state.monitor.portfolio()[0].symbol
        stock = path + "/" + symbol
        data = client.get(stock + "?minutes=15&levels=5").json()
        assert data["demo"] and data["minutes"] == 15 and data["book"]["levels"] == 5
        assert data["trades"]["trend"] and client.get(path).json()["groups"]
        assert data["line"]["points"] and "line" not in client.get(stock + "?include_line=false").json()
        assert client.get(stock + "?minutes=2").status_code == 400
        assert client.get(path + "/UNKNOWN.US").status_code == 404
        assert "market_flow" not in client.get("/api/dashboard").text


async def test_break_delay_reconnect_and_partial_permissions(monkeypatch):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    stamp = int(now.timestamp())
    item = Allocation(symbol="700.HK")
    subscriptions = []

    def subscribe(symbols, types):
        if types == [LP.SubType.Depth]:
            raise RuntimeError("permission denied SECRET")
        subscriptions.append(symbols)

    def tick(offset):
        return NS(timestamp=now + timedelta(seconds=offset), price=10, volume=1, direction=1, trade_session=0)

    ctx = NS(
        set_on_trades=lambda cb: None,
        set_on_depth=lambda cb: None,
        subscribe=subscribe,
        trades=lambda symbol, count: [tick(-61), tick(-60), tick(-2)],
        capital_flow=lambda symbol: [],
        capital_distribution=lambda symbol: None,
    )
    feed = FlowFeed(ctx, LP)
    monkeypatch.setattr(market_flow, "clock", lambda symbol: (now, "午休", None))
    paused = await market_flow.stock_flow(item, False, feed, 1, 1)
    assert "午休" in paused["trades"]["reason"] and not subscriptions
    monkeypatch.setattr(market_flow, "clock", lambda symbol: (now, "盘中", stamp - 3600))
    args = item, False, feed, 1, 1
    first = await market_flow.stock_flow(*args)
    assert subscriptions == [["700.HK"]] and first["book"] == {"reason": "缺少行情权限"}
    assert "积累" in first["trades"]["reason"]
    stream = feed.streams[item.symbol]
    stream.cutoff = stamp - 3
    feed.on_trades("700.HK", NS(trades=[tick(-2)]))
    ready = await market_flow.stock_flow(*args)
    assert ready["trades"]["total"] == 20 and ready["book"] == first["book"]
    assert ready["trades"]["time"] == tick(-2).timestamp.strftime("%H:%M:%S")
    assert ready["volume_unit"] == "股"
    for symbol in ("600000.SH", "000001.SZ"):
        cn = Allocation(symbol=symbol)
        await market_flow.stock_flow(cn, False, feed, 1, 1)
        feed.streams[symbol].cutoff = stamp - 3
        feed.on_trades(symbol, NS(trades=[tick(-2)]))
        result = await market_flow.stock_flow(cn, False, feed, 1, 1)
        assert result["volume_unit"] == "手"
        assert result["trades"]["total"] == result["trades"]["buy"] == 2000
        assert result["trades"]["ratio"] == ready["trades"]["ratio"]
    feed.on_trades("700.HK", NS(trades=[tick(-900)]))
    assert "延迟" in (await market_flow.stock_flow(*args))["trades"]["reason"]
    feed.close()
    feed.on_trades("700.HK", NS(trades=[tick(-1)]))
    assert not feed.streams and not feed.cache
    new_feed = FlowFeed(ctx, LP)
    reset = await market_flow.stock_flow(item, False, new_feed, 1, 1)
    assert "积累" in reset["trades"]["reason"]
    new_feed.close()


async def test_capital_isolated_shared_and_disconnected(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow(symbol):
        calls.append(symbol)
        entered.set()
        release.wait(4)
        return NS(timestamp=datetime.now(timezone.utc), capital_in=NS(large=1, medium=1, small=1),
                  capital_out=NS(large=0, medium=1, small=1))

    feed = FlowFeed(NS(capital_distribution=slow), LP)
    now = datetime.now(timezone.utc)
    args = "SLOW.US", now, True
    tasks = [asyncio.create_task(feed.capital(*args)) for _ in range(3)]
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        feed.cache[("HOT.US", False)] = (time.monotonic(), now.date(), {"large": 2})
        hit = await asyncio.wait_for(feed.capital("HOT.US", now, True), 1)
        assert hit["large"] == 2 and not tasks[0].done()
        stream = feed.streams["HOT.US"] = Stream(int(now.timestamp()))
        await asyncio.wait_for(feed.snapshot("HOT.US", now, 1, 1, 1), 1)
        stream.timer.cancel()
        await asyncio.wait_for(feed._expire("HOT.US", stream, stream.lease), 1)
        assert not feed.streams
    finally:
        release.set()
    results = await asyncio.gather(*tasks)
    assert calls == ["SLOW.US"] and all(r["large"] == 1 for r in results)
    entered.clear()
    release.clear()
    late = asyncio.create_task(feed.capital("LATE.US", now, True))
    assert await asyncio.to_thread(entered.wait, 2)
    feed.close()
    release.set()
    assert "reason" in await late and not feed.cache


async def test_rolling_pool_covers_forty_and_reports_gaps(monkeypatch):
    tick = [1000]
    calls = []
    def capital(symbol):
        calls.append(symbol)
        if symbol == "TEST0.US" and tick[0] >= 1075:
            raise ValueError("permission denied")
        return NS(timestamp=datetime.now(timezone.utc), capital_in=NS(large=4, medium=1, small=1),
                  capital_out=NS(large=2, medium=1, small=1))

    monkeypatch.setattr(market_flow, "CAPITAL_INTERVAL", 0)
    monkeypatch.setattr(market_flow, "time", NS(monotonic=lambda: tick[0]))
    feed = FlowFeed(NS(capital_distribution=capital), LP)
    pool = [Allocation(symbol=f"TEST{i}.US", in_watchlist=True) for i in range(40)]
    for i in range(5):
        first, second = await asyncio.gather(pool_flow(pool, False, feed), pool_flow(pool, False, feed))
        assert first == second and first["groups"][0]["covered"] == (i + 1) * 8
        tick[0] += 15
    assert len(calls) == len(set(calls)) == 40 and first["groups"][0]["net"] == 80
    group = (await pool_flow(pool, False, feed))["groups"][0]
    assert group["covered"] == 39 and group["missing"] == {"缺少行情权限": 1}
    assert group["net"] == 78
    tick[0] += 130
    group = (await pool_flow(pool, False, feed))["groups"][0]
    assert group["covered"] == 8 and group["missing"]["快照已过期"] == 32
