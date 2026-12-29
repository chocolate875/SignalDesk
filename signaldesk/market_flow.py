"""On-demand, read-only intraday observations. Never used as scoring inputs."""

from __future__ import annotations

import asyncio
import math
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd

from .calendar import calendar, regular_intervals, session_for
from .execution import currency_for_symbol
from .instruments import sector_for_symbol
from .markets import CN, broker_symbol, market_for, normalize_symbol


def unavailable(reason):
    return {"reason": reason}


def failure(exc):
    message = str(exc).lower()
    if any(key in message for key in ("permission", "privilege", "entitle", "权限", "denied")):
        return unavailable("缺少行情权限")
    if "limit" in message or "频率" in message:
        return unavailable("请求限频，稍后刷新")
    return unavailable("行情暂不可用")


def amount(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError("无效金额")
    return number


def distribution(raw, now, regular):
    try:
        stamp = raw.timestamp.astimezone(now.tzinfo)
        if stamp.date() != now.date() or stamp > now:
            return unavailable("非当日资金快照")
        if regular and (now - stamp).total_seconds() > 600:
            return unavailable("资金数据延迟或过期")
        values = {
            size: amount(getattr(raw.capital_in, size)) - amount(getattr(raw.capital_out, size))
            for size in ("large", "medium", "small")
        }
        return {**values, "time": stamp.strftime("%H:%M")}
    except (AttributeError, ValueError, TypeError):
        return unavailable("资金分布不完整")


def flow_line(rows, now, regular=False):
    # Each value is the vendor's line point. Never sum successive snapshots.
    points = {}
    for row in rows:
        stamp = row.timestamp.astimezone(now.tzinfo)
        if stamp.date() == now.date() and stamp <= now and math.isfinite(float(row.inflow)):
            points[stamp] = float(row.inflow)
    if len(points) < 2:
        return unavailable("当日走势样本不足")
    if regular and (now - max(points)).total_seconds() > 600:
        return unavailable("全单资金走势已过期")
    return {"points": [[t.strftime("%H:%M"), points[t]] for t in sorted(points)]}


def order_book(raw, levels, received):
    try:
        sides = []
        for side in (raw.bids, raw.asks):
            slots = {x.position: x for x in side if x.price and x.price > 0 and x.volume > 0}
            if 1 not in slots:
                return unavailable("买一或卖一缺档")
            sides.append(slots)
        n = levels if all(i in side for side in sides for i in range(1, levels + 1)) else 1
        bid, ask = (amount(side[1].price) for side in sides)
        if ask < bid:
            return unavailable("买卖报价交叉")
        buy, sell = (sum(amount(side[i].volume) for i in range(1, n + 1)) for side in sides)
        ratio = (buy - sell) / (buy + sell)
        label = "买单更厚" if ratio >= 0.1 else "卖单更厚" if ratio <= -0.1 else "挂单接近"
        return dict(
            bid=bid,
            ask=ask,
            buy=buy,
            sell=sell,
            levels=n,
            ratio=ratio,
            label=label,
            time=received.strftime("%H:%M:%S"),
        )
    except (AttributeError, TypeError, ValueError, ZeroDivisionError):
        return unavailable("盘口数据不完整")


@dataclass
class Second:
    first: float
    last: float
    buy: float = 0
    sell: float = 0
    neutral: float = 0


def pressure(bins, start, end, covered):
    if covered > start:
        return unavailable(f"窗口还差 {covered - start} 秒，正在积累成交")
    times = sorted(t for t in bins if start <= t < end)
    if not times:
        return unavailable("窗口内暂无成交")
    if end - times[-1] > 30:
        return unavailable("逐笔延迟或成交稀疏")
    rows = [bins[t] for t in times]
    buy, sell, neutral = (sum(getattr(row, k) for row in rows) for k in ("buy", "sell", "neutral"))
    total = buy + sell + neutral
    if not total:
        return unavailable("没有有效成交额")
    ratio = (buy - sell) / (buy + sell) if buy + sell else None
    change = None
    if rows[0].first > 0 and times[0] - start <= 30 and len(times) > 1:
        change = round(rows[-1].last / rows[0].first - 1, 10)
    unclear = ratio is None or neutral > total / 2
    if unclear:
        direction = "多数成交方向不明"
    else:
        direction = "买向成交更多" if ratio >= 0.1 else "卖向成交更多" if ratio <= -0.1 else "买卖成交接近"
    if change is None:
        trend = direction + "，价格端点不足"
    else:
        price = "上涨" if change >= 0.001 else "下跌" if change <= -0.001 else "基本持平"
        divergence = not unclear and abs(ratio) >= 0.1 and abs(change) >= 0.001 and ratio * change < 0
        trend = direction + ("，但价格仍在" if divergence else "，价格") + price
    return dict(
        buy=buy,
        sell=sell,
        last_timestamp=times[-1],
        neutral=neutral / total,
        total=total,
        ratio=ratio,
        change=change,
        first=rows[0].first if change is not None else None,
        last=rows[-1].last,
        trend=trend,
        direction=direction,
    )


@dataclass
class Stream:
    start: int
    shares_per_unit: int = 1
    bins: dict[int, Second] = field(default_factory=dict)
    book: tuple | None = None
    errors: dict = field(default_factory=dict)
    types: list = field(default_factory=list)
    timer: asyncio.TimerHandle | None = None
    cutoff: int = 0
    seeded: bool = False
    lease: int = 0
    delayed: bool = False

    def add(self, trades, lp, now, history=False):
        for trade in trades:
            if trade.trade_session != lp.TradeSession.Intraday:
                continue
            t = int(trade.timestamp.timestamp())
            if not history:
                self.delayed = t < now - 30
            if not now - 905 <= t <= now or (t < self.cutoff) != history:
                continue
            price = float(trade.price)
            if not math.isfinite(price) or price <= 0 or trade.volume <= 0:
                continue
            if history:
                self.start = min(self.start, t + 1)
            row = self.bins.setdefault(t, Second(price, price))
            row.last = price
            # The mainland equity feed reports lots. Apply the same conversion
            # to the initial history and the push stream, never to capital data.
            value = price * trade.volume * self.shares_per_unit
            if trade.direction == lp.TradeDirection.Up:
                row.buy += value
            elif trade.direction == lp.TradeDirection.Down:
                row.sell += value
            else:
                row.neutral += value
        if len(self.bins) > 920:
            self.bins = {t: v for t, v in self.bins.items() if t >= now - 905}


CAPITAL_INTERVAL = 0.25


class FlowFeed:
    """One instance per quote connection. SDK workers never call the event loop."""

    def __init__(self, ctx, lp):
        self.ctx, self.lp = ctx, lp
        self.streams = {}
        self.cache = {}
        self.lock = threading.Lock()
        self.requests = asyncio.Lock()
        # Only subscription changes use requests. A slow capital read must not
        # hold up depth, trade windows or lease expiry.
        self.capital_slots = asyncio.Semaphore(2)
        self.capital_pending = {}
        self.next_capital = 0.0
        self.next_pool = 0.0
        self.pool_task = None
        self.listening = False

    def close(self):
        with self.lock:
            self.ctx = None
            self.streams.clear()
            self.cache.clear()

    def on_depth(self, symbol, push):
        with self.lock:
            stream = self.streams.get(normalize_symbol(symbol, broker=True))
            if stream:
                stream.book = (push, time.time())

    def on_trades(self, symbol, push):
        with self.lock:
            stream = self.streams.get(normalize_symbol(symbol, broker=True))
            if stream:
                stream.add(push.trades, self.lp, int(time.time()))

    async def _expire(self, symbol, stream, lease):
        async with self.requests:
            with self.lock:
                if self.streams.get(symbol) is not stream or lease != stream.lease:
                    return
                self.streams.pop(symbol)
            if self.ctx and stream.types:
                try:
                    await asyncio.to_thread(self.ctx.unsubscribe, [broker_symbol(symbol)], stream.types)
                except Exception:
                    # A disconnected context is discarded by the monitor.
                    pass

    async def _subscribe(self, symbol):
        ctx, lp = self.ctx, self.lp
        if not self.listening:
            ctx.set_on_trades(self.on_trades)
            ctx.set_on_depth(self.on_depth)
            self.listening = True
        stream = Stream(int(time.time()) + 1, shares_per_unit=100 if market_for(symbol) == CN else 1)
        with self.lock:
            self.streams[symbol] = stream
        for kind, flag in (("trades", lp.SubType.Trade), ("book", lp.SubType.Depth)):
            try:
                await asyncio.to_thread(ctx.subscribe, [broker_symbol(symbol)], [flag])
                stream.types.append(flag)
            except Exception as exc:
                stream.errors[kind] = failure(exc)
        # Split at a whole second. A history response can overlap the subscription,
        # but each second comes from exactly one source, preserving identical prints.
        with self.lock:
            stream.start = stream.cutoff = int(time.time()) + 1
            stream.bins.clear()
        return stream

    async def snapshot(self, symbol, now, opening, minutes, levels):
        async with self.requests:
            stream = self.streams.get(symbol)
            if not self.ctx:
                return unavailable("行情未连接"), unavailable("行情未连接")
            if not stream:
                if len(self.streams) >= 12:
                    error = unavailable("同时查看的标的过多，请稍后再试")
                    return error, error
                try:
                    stream = await self._subscribe(symbol)
                except Exception as exc:
                    return failure(exc), failure(exc)
            if stream.timer:
                stream.timer.cancel()
            stream.lease += 1
            lease = stream.lease
            stream.timer = asyncio.get_running_loop().call_later(
                16, lambda: asyncio.create_task(self._expire(symbol, stream, lease))
            )
            end = int(now.timestamp())
            if end > stream.cutoff and not stream.seeded and "trades" not in stream.errors:
                stream.seeded = True
                try:
                    trades = await asyncio.to_thread(self.ctx.trades, broker_symbol(symbol), 1000)
                    with self.lock:
                        stream.add(sorted(trades, key=lambda t: t.timestamp), self.lp, end, history=True)
                except Exception:
                    pass  # Start with actual pushes when history isn't available.
            with self.lock:
                if self.streams.get(symbol) is not stream:
                    return unavailable("行情连接已变更"), unavailable("行情连接已变更")
                book = stream.book
                trades = stream.errors.get("trades")
                if not trades:
                    trades = (
                        unavailable("逐笔行情延迟")
                        if stream.delayed
                        else pressure(stream.bins, end - minutes * 60, end, max(opening, stream.start))
                    )
            if "last_timestamp" in trades:
                trades["time"] = datetime.fromtimestamp(trades.pop("last_timestamp"), now.tzinfo).strftime("%H:%M:%S")
            if "book" in stream.errors:
                depth = stream.errors["book"]
            elif not book or end - book[1] > 30 or book[1] < opening:
                depth = unavailable("盘口已过期" if book else "等待盘口更新")
            else:
                depth = order_book(book[0], levels, datetime.fromtimestamp(book[1], now.tzinfo))
            return trades, depth

    async def capital(self, symbol, now, regular, line=False):
        key = (symbol, line)
        saved = self.cache.get(key)
        if saved and saved[1] == now.date() and time.monotonic() - saved[0] < 60:
            return saved[2]
        if self.ctx is None:
            return unavailable("行情未连接")
        flight = (key, now.date())
        task = self.capital_pending.get(flight)
        if task is None:
            if len(self.capital_pending) >= 32:
                return unavailable("请求繁忙，稍后刷新")
            task = asyncio.create_task(self._fetch_capital(key, now, regular))
            self.capital_pending[flight] = task
            task.add_done_callback(lambda _: self.capital_pending.pop(flight, None))
        return await asyncio.shield(task)

    async def _fetch_capital(self, key, now, regular):
        symbol, line = key
        ctx = self.ctx
        async with self.capital_slots:
            # One local budget for all windows, pool and individual symbols.
            loop = asyncio.get_running_loop()
            slot = max(loop.time(), self.next_capital)
            self.next_capital = slot + CAPITAL_INTERVAL
            await asyncio.sleep(max(0, slot - loop.time()))
            if ctx is None or ctx is not self.ctx:
                return unavailable("行情未连接")
            try:
                fetch = ctx.capital_flow if line else ctx.capital_distribution
                raw = await asyncio.to_thread(fetch, broker_symbol(symbol))
                received = datetime.now(now.tzinfo)
                result = flow_line(raw, received, regular) if line else distribution(raw, received, regular)
            except Exception as exc:
                result = failure(exc)
            if ctx is not self.ctx or datetime.now(now.tzinfo).date() != now.date():
                return unavailable("行情连接或交易日已变更")
            if key not in self.cache and len(self.cache) >= 1024:
                self.cache.pop(next(iter(self.cache)))
            self.cache[key] = (time.monotonic(), now.date(), result)
            return result

    async def refresh_pool(self, pool, clocks):
        if self.pool_task and not self.pool_task.done():
            await asyncio.shield(self.pool_task)
            return
        tick = time.monotonic()
        if tick < self.next_pool:
            return

        def age(symbol):
            saved = self.cache.get((symbol, False))
            date = clocks[market_for(symbol)][0].date()
            return tick - saved[0] if saved and saved[1] == date else math.inf

        # Target five polls per rotation, leaving headroom before the 120s cutoff.
        batch = min(12, max(4, math.ceil(len(pool) / 5)))
        due = sorted((s for s in pool if age(s) >= 60), key=age, reverse=True)[:batch]
        if not due:
            return
        self.next_pool = tick + 12

        async def refresh(symbol):
            now, _, opening = clocks[market_for(symbol)]
            await self.capital(symbol, now, bool(opening))

        self.pool_task = asyncio.gather(*(refresh(s) for s in due))
        await asyncio.shield(self.pool_task)


def demo_large(symbol):
    return (sum(map(ord, symbol)) % 7 - 3) * 1264000


def demo_data(symbol, now, minutes, levels):
    """Deterministic examples, deliberately independent of actual quotes and trading hours."""
    seed = sum(map(ord, symbol))
    bias = seed % 7 - 3
    large = demo_large(symbol)
    funds = dict(large=large, medium=-bias * 403000, small=165000, time="14:55")
    points = [
        [f"{13 + i // 12:02}:{i % 12 * 5:02}", round((large * i / 24) + 380000 * math.sin(i / 2))]
        for i in range(24)
    ]
    side = (seed + {1: 0, 5: 1, 15: 3}[minutes]) % 5 - 2
    last = 100 + ((seed + minutes * 2) % 7 - 3) * 0.25
    bins = {
        0: Second(100, 100, 450000 + side * 130000, 450000, 90000),
        minutes * 60 - 1: Second(last, last, 250000, 250000, 80000),
    }
    trades = pressure(bins, 0, minutes * 60, 0)
    trades.pop("last_timestamp", None)
    trades["time"] = "14:55:00"
    for key in ("buy", "sell", "total"):
        trades[key] *= minutes / 5

    def side_rows(bid):
        return [
            SimpleNamespace(
                price=last + (-i if bid else i) * 0.01,
                position=i,
                volume=1200 + (bias * 240 if bid else 0) + i * 110,
            )
            for i in range(1, levels + 1)
        ]

    book = order_book(
        SimpleNamespace(bids=side_rows(True), asks=side_rows(False)),
        levels,
        now.replace(hour=14, minute=55, second=0),
    )
    return dict(funds=funds, trades=trades, book=book, line={"points": points})


def clock(symbol):
    market = market_for(symbol)
    now = datetime.now(timezone.utc).astimezone(market.timezone)
    session = session_for(now, market)
    opening = None
    if session["session"] == "regular":
        intervals = regular_intervals(calendar(market), pd.Timestamp(now.date()))
        opening = next((int(a.timestamp()) for a, b in intervals if a <= now < b), None)
    return now, session["label"], opening


async def stock_flow(item, demo, feed, minutes, levels, include_line=True):
    symbol = item.symbol
    now, label, opening = clock(symbol)
    result = dict(
        symbol=symbol,
        currency=item.currency or currency_for_symbol(symbol),
        volume_unit="手" if market_for(symbol) == CN else "股",
        date=str(now.date()),
        time="14:55:00" if demo else now.strftime("%H:%M:%S"),
        demo=demo,
        session="演示" if demo else label,
        minutes=minutes,
    )
    if demo:
        data = demo_data(symbol, now, minutes, levels)
        if not include_line:
            data.pop("line")
        return {**result, **data}
    if not opening:
        result["refresh_seconds"] = 60
        cal = calendar(market_for(symbol))
        day = pd.Timestamp(now.date())
        if day in cal.sessions:
            for start, _ in regular_intervals(cal, day):
                if start > now:
                    result["refresh_seconds"] = min(60, max(1, math.ceil((start - now).total_seconds())))
                    break
    if not feed:
        return {**result, "reason": "行情未连接"}
    trades = book = unavailable(f"{label}，仅连续交易时段统计")
    if opening:
        trades, book = await feed.snapshot(symbol, now, opening, minutes, levels)
    funds = await feed.capital(symbol, now, bool(opening))
    if include_line:
        result["line"] = await feed.capital(symbol, now, bool(opening), line=True)
    return {**result, "funds": funds, "trades": trades, "book": book}


async def pool_flow(items, demo, feed):
    pool = {item.symbol: item for item in items if item.in_watchlist or item.manual_watch}
    if not demo and not feed:
        return {"demo": False, "groups": [], "reason": "行情未连接"}
    clocks = {}
    for symbol in pool:
        market = market_for(symbol)
        if market not in clocks:
            clocks[market] = clock(symbol)
    if not demo:
        await feed.refresh_pool(pool, clocks)
    groups = {}
    for symbol, item in pool.items():
        now, _, _ = clocks[market_for(symbol)]
        market = market_for(symbol).name
        currency = item.currency or currency_for_symbol(symbol)
        key = (market, currency)
        group = groups.setdefault(
            key, dict(market=market, currency=currency, date=str(now.date()), sectors={})
        )
        sector = group["sectors"].setdefault(sector_for_symbol(symbol)["label"], {})
        if demo:
            net = demo_large(symbol)
        else:
            saved = feed.cache.get((symbol, False))
            net = (
                saved[2].get("large")
                if saved and saved[1] == now.date() and time.monotonic() - saved[0] < 120
                else None
            )
            if net is None:
                reason = "分批更新中"
                if saved and saved[1] == now.date() and time.monotonic() - saved[0] < 120:
                    reason = saved[2].get("reason", "资金数据不完整")
                elif saved:
                    reason = "快照已过期"
                reasons = group.setdefault("missing", {})
                reasons[reason] = reasons.get(reason, 0) + 1
        for row in (group, sector):
            row["total"] = row.get("total", 0) + 1
            row["covered"] = row.get("covered", 0) + int(net is not None)
            row["positive"] = row.get("positive", 0) + int(net is not None and net > 0)
            row["net"] = row.get("net")
            if net is not None:
                row["net"] = (row["net"] or 0) + net
    return {"demo": demo, "groups": list(groups.values())}
