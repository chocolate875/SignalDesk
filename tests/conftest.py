"""Pytest 会话级演示模板缓存：消除 ~15 次重复冷建完全相同演示库造成的 ~100s 无效耗时，
同时保持每个测试用例 100% 独立的 tmp_path SQLite 数据库与 Monitor 实例。
"""

from __future__ import annotations

import copy
import shutil
import sqlite3
from pathlib import Path

import pytest

from signaldesk.models import RuleSettings
from signaldesk.service import Monitor
from signaldesk.storage import Store

_ORIG_PREPARE_DEMO = Monitor.prepare_demo


@pytest.fixture(scope="session", autouse=True)
def _session_demo_seed_cache(tmp_path_factory):
    """每轮 pytest 会话仅真正执行一次完整 prepare_demo() 作为只读模板，后续同规则新库毫秒级克隆。"""
    template_dir = tmp_path_factory.mktemp("demo_seed_template")
    cache: dict[str, object] = {}
    default_rules_dump = RuleSettings().model_dump()

    def _build_template():
        store = Store(template_dir)
        mon = Monitor(store)
        _ORIG_PREPARE_DEMO(mon)
        # 确保 WAL 刷回主库文件以便安全字节拷贝
        with store.lock:
            store.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            store.db.commit()
        cache["db_path"] = template_dir / "signaldesk.sqlite3"
        cache["demo_curve"] = copy.deepcopy(mon.demo_curve)
        cache["demo_gold"] = copy.deepcopy(mon.demo_gold)
        cache["demo_fred"] = copy.deepcopy(mon.demo_fred)
        cache["frames"] = {k: v for k, v in mon.frames.items() if k[0] == "demo"}
        cache["macro_frames"] = {k: v for k, v in mon.macro_frames.items() if k[0] == "demo"}
        cache["summaries"] = {k: copy.deepcopy(v) for k, v in mon.summaries.items() if k[0] == "demo"}
        cache["wave_trends"] = {k: copy.deepcopy(v) for k, v in mon.wave_trends.items() if k[0] == "demo"}
        cache["fund_metrics"] = {k: copy.deepcopy(v) for k, v in mon.fund_metrics.items() if k[0] == "demo"}
        cache["quotes"] = {k: copy.deepcopy(v) for k, v in mon.quotes.items() if k[0] == "demo"}
        cache["status"] = mon.status
        cache["detail"] = mon.detail
        store.close()

    def _fast_prepare_demo(self: Monitor):
        # 仅在默认规则、标准演示池且尚未写入自定义数据时复用会话模板；其余走完整原始逻辑
        if (
            self.settings.rules.model_dump() != default_rules_dump
            or self.store.get("demo-markets-seeded-v1")
            or self.store.get("portfolio:demo") is not None
        ):
            return _ORIG_PREPARE_DEMO(self)

        if not cache:
            _build_template()

        # 保留目标库里在 prepare_demo 前可能已写入的自定义 kv（如 settings/lan 等）
        with self.store.lock:
            existing_kv = self.store.db.execute("SELECT key, value FROM kv").fetchall()
            db_path = Path(self.store.directory) / "signaldesk.sqlite3"
            self.store.db.close()
            for suffix in ("-wal", "-shm"):
                Path(f"{db_path}{suffix}").unlink(missing_ok=True)
            shutil.copy2(cache["db_path"], db_path)
            conn = sqlite3.connect(db_path, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            for k, v in existing_kv:
                conn.execute("INSERT OR REPLACE INTO kv(key, value) VALUES (?, ?)", (k, v))
            conn.commit()
            self.store.db = conn

        self.demo_curve = copy.deepcopy(cache["demo_curve"])
        self.demo_gold = copy.deepcopy(cache["demo_gold"])
        self.demo_fred = copy.deepcopy(cache["demo_fred"])
        with self.frame_lock:
            self.frames.update(cache["frames"])
            self.macro_frames.update(cache["macro_frames"])
            self.summaries.update(copy.deepcopy(cache["summaries"]))
            self.wave_trends.update(copy.deepcopy(cache["wave_trends"]))
            self.fund_metrics.update(copy.deepcopy(cache["fund_metrics"]))
            self.macro_cache = None
        self.quotes.update(copy.deepcopy(cache["quotes"]))
        self.status = str(cache["status"])
        self.detail = str(cache["detail"])

    mp = pytest.MonkeyPatch()
    mp.setattr(Monitor, "prepare_demo", _fast_prepare_demo)
    yield
    mp.undo()
