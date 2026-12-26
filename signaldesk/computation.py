"""Bounded per-monitor scheduling. Only the last subscriber stops a shared worker."""

import asyncio
import copy
import hashlib
import json
import threading
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial, wraps

_generation = ContextVar("simulation_generation", default=None)
_stop = ContextVar("simulation_stop", default=None)


def checkpoint():
    event = _stop.get()
    if event is not None and event.is_set():
        raise asyncio.CancelledError


def generation_for(store):
    accepted = _generation.get()
    return store.get("simulation-generation", 0) if accepted is None else accepted


async def accepted_job(generation, factory, progress):
    token = _generation.set(generation)
    try:
        return await factory(progress)
    finally:
        _generation.reset(token)


def current(store):
    checkpoint()
    gen = _generation.get()
    return gen is None or gen == store.get("simulation-generation", 0)


async def compute_thread(fn, *args, **kwargs):
    """Keep the semaphore until the thread (including any child process) exits."""
    checkpoint()
    worker = asyncio.create_task(asyncio.to_thread(fn, *args, **kwargs))
    try:
        result = await asyncio.shield(worker)
    except asyncio.CancelledError:
        if event := _stop.get():
            event.set()
        await asyncio.gather(worker, return_exceptions=True)
        raise
    checkpoint()
    return result


@dataclass
class Flight:
    subscribers: dict = field(default_factory=dict)
    stop: threading.Event = field(default_factory=threading.Event)
    task: asyncio.Task | None = None

    def emit(self, *args):
        for cb in self.subscribers.copy().values():
            if cb:
                try:
                    cb(*args)
                except Exception:
                    continue


class Scheduler:
    def __init__(self, concurrency=4, capacity=32):
        self.slots = asyncio.Semaphore(concurrency)
        # A cache probe must not queue behind four long simulations. Keep just
        # one read in progress, sharing the same flight cap and cancellation.
        self.lookup_slot = asyncio.Semaphore(1)
        self.flights = {}
        self.capacity = capacity

    async def run(self, key, fn, progress, *, cache_lookup=False):
        flight = self.flights.get(key)
        if not flight or flight.task.done() or flight.stop.is_set():
            if len(self.flights) >= self.capacity:
                raise ValueError("计算队列已满，请稍后重试")
            flight = self.flights[key] = Flight()

            async def execute():
                _stop.set(flight.stop)
                slots = self.lookup_slot if cache_lookup else self.slots
                if slots.locked():
                    flight.emit(1, "排队等待", "等待计算槽位")
                async with slots:
                    return await fn(flight.emit)

            flight.task = asyncio.create_task(execute())
        ticket = object()
        flight.subscribers[ticket] = progress
        try:
            return copy.deepcopy(await asyncio.shield(flight.task))
        finally:
            flight.subscribers.pop(ticket, None)
            if not flight.subscribers:
                if not flight.task.done():
                    flight.stop.set()
                    flight.task.cancel()
                    await asyncio.gather(flight.task, return_exceptions=True)
                if self.flights.get(key) is flight:
                    self.flights.pop(key, None)

    async def close(self):
        tasks = []
        for flight in list(self.flights.values()):
            if not flight.stop.is_set():
                flight.stop.set()
                flight.task.cancel()
            tasks.append(flight.task)
        await asyncio.gather(*tasks, return_exceptions=True)


def scheduled(fn=None, *, cache_lookup=False):
    if fn is None:
        return partial(scheduled, cache_lookup=cache_lookup)

    @wraps(fn)
    async def submit(self, req, *, progress_cb=None):
        req = self._freeze_request(req)
        generation = generation_for(self.store)
        token = _generation.set(generation)
        try:
            data = req.model_dump()
            explicit = set(req.model_fields_set)
            if not hasattr(req, "script_code") and not getattr(req, "portfolio_id", None):
                explicit.clear()
            if fn.__name__ == "_compute_python":
                for k in ("save_experiment", "actor", "hypothesis", "experiment_key"):
                    data.pop(k, None)
                    explicit.discard(k)
            payload = [
                fn.__name__,
                generation,
                self.settings.mode,
                self.settings.rules.model_dump(),
                data,
                sorted(explicit),
                self._lot_sizes_lookup(),
                self.store.history_revision,
            ]
            key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).digest()
            return await self.scheduler.run(
                key, lambda cb: fn(self, req, progress_cb=cb), progress_cb, cache_lookup=cache_lookup
            )
        finally:
            _generation.reset(token)

    return submit
