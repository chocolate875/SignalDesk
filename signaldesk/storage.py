from __future__ import annotations

import json
import os
import sqlite3
import threading
from pathlib import Path

from .markets import normalize_symbol


def _byte_length(column: str) -> str:
    # SQLite 3.43+ reads the byte count from the record header, even for overflow pages.
    if sqlite3.sqlite_version_info >= (3, 43, 0):
        return f"octet_length({column})"
    return f"length(CAST({column} AS BLOB))"


class Store:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            directory.chmod(0o700)
        self.lock = threading.RLock()
        self.history_revision = 0
        self.db = sqlite3.connect(directory / "signaldesk.sqlite3", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS kv(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS bars(
                source TEXT, symbol TEXT, timeframe TEXT, timestamp TEXT, payload TEXT NOT NULL,
                PRIMARY KEY(source,symbol,timeframe,timestamp));
            CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, created REAL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS outbox(
                id INTEGER PRIMARY KEY, event_id TEXT, channel TEXT, target TEXT, payload TEXT,
                status TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0, due REAL DEFAULT 0,
                result TEXT DEFAULT '', UNIQUE(event_id,channel,target));
            CREATE TABLE IF NOT EXISTS analyses(
                id TEXT PRIMARY KEY, symbol TEXT, created REAL, status TEXT, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS backtest_experiments(
                id TEXT PRIMARY KEY, created REAL, universe_key TEXT NOT NULL, payload TEXT NOT NULL);
        """)
        # Interrupted sends have uncertain delivery: never blindly re-send after restart.
        self.db.execute(
            "UPDATE outbox SET status='unknown',result='进程中断，投递结果未知，请核对后重试' WHERE status='sending'"
        )
        self.db.execute("""UPDATE outbox SET status='cancelled',result='未知通知渠道，已停止投递'
                           WHERE status='pending' AND channel NOT IN ('desktop','qq','serverchan','bark')""")
        self.db.execute("UPDATE analyses SET status='failed' WHERE status IN ('queued','running')")
        self.db.execute("""UPDATE outbox SET status='cancelled',result='短线提醒已停用'
                           WHERE status='pending' AND event_id IN
                           (SELECT id FROM events WHERE json_extract(payload,'$.sleeve')='short')""")
        self.db.commit()
        self._migrate_asian_symbols()

    def _migrate_asian_symbols(self):
        marker = "migration:hk-five-digit-v1"
        if self.get(marker):
            return
        with self.lock, self.db:
            self.db.execute("DELETE FROM bars WHERE substr(symbol, -3) IN ('.HK', '.SH', '.SZ')")
            for mode in ("live", "demo"):
                key = f"portfolio:{mode}"
                if (items := self.get(key)) is not None:
                    for item in items:
                        if item["symbol"].endswith(".HK"):
                            item["symbol"] = normalize_symbol(item["symbol"])
                    self._write_kv(key, items)
            if (groups := self.get("watchlist-groups:live")) is not None:
                for group in groups:
                    group["symbols"] = list(dict.fromkeys(normalize_symbol(s) for s in group["symbols"]))
                self._write_kv("watchlist-groups:live", groups)
            if (valuations := self.get("valuations:live")) is not None:
                self._write_kv("valuations:live", {normalize_symbol(s): v for s, v in valuations.items()})
            for key, value in self.db.execute("SELECT key, value FROM kv WHERE key LIKE 'state:%:%.HK:%'").fetchall():
                parts = key.split(":")
                parts[2] = normalize_symbol(parts[2])
                self.db.execute("INSERT OR IGNORE INTO kv VALUES(?, ?)", (":".join(parts), value))
            self.db.execute(
                """UPDATE events
                   SET payload = json_set(payload, '$.symbol', printf('%05d.HK', json_extract(payload, '$.symbol')))
                   WHERE json_extract(payload, '$.symbol') GLOB '[0-9]*.HK'"""
            )
            self.db.execute(
                """UPDATE analyses
                   SET symbol = printf('%05d.HK', symbol),
                       payload = json_set(payload, '$.symbol', printf('%05d.HK', symbol))
                   WHERE symbol GLOB '[0-9]*.HK'"""
            )
            self._write_kv(marker, True)

    def get(self, key: str, default=None):
        with self.lock:
            row = self.db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key: str, value):
        with self.lock, self.db:
            self._write_kv(key, value)

    def _write_kv(self, key: str, value):
        self.db.execute(
            "INSERT INTO kv VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False, allow_nan=False)),
        )

    @staticmethod
    def _bar_source(source: str) -> str:
        """隔离不同历史数据口径版本：v3 起全面采用前复权（ForwardAdjust）以消除拆股/合股跳空。"""
        if source == "live":
            return "live-fwd-v3"
        if source == "macro-live":
            return "macro-live-fwd-v3"
        if source == "backtest-live":
            return "backtest-live-fwd-v3"
        return source

    def put_bars(self, source: str, symbol: str, timeframe: str, bars: list[dict]):
        source = self._bar_source(source)
        with self.lock, self.db:
            cursor = self.db.executemany(
                """INSERT INTO bars VALUES(?,?,?,?,?) ON CONFLICT(source,symbol,timeframe,timestamp)
                   DO UPDATE SET payload=excluded.payload
                   WHERE excluded.payload != bars.payload AND
                   (json_extract(excluded.payload,'$.confirmed') OR NOT json_extract(bars.payload,'$.confirmed'))""",
                [(source, symbol, timeframe, b["timestamp"], json.dumps(b, allow_nan=False)) for b in bars],
            )
            if cursor.rowcount:
                self.history_revision += 1
            return cursor.rowcount

    def replace_bars(self, source: str, symbol: str, timeframe: str, bars: list[dict], *, providers: dict | None = None) -> int:
        """检测到拆股/合股/除权因子变化时，原子清空并重写该标的整段前复权历史 K 线。"""
        source = self._bar_source(source)
        with self.lock, self.db:
            self.db.execute(
                "DELETE FROM bars WHERE source=? AND symbol=? AND timeframe=?",
                (source, symbol, timeframe),
            )
            if providers is not None:
                self._write_kv("history-providers:live", providers)
            if not bars:
                return 0
            cursor = self.db.executemany(
                "INSERT OR REPLACE INTO bars VALUES(?,?,?,?,?)",
                [(source, symbol, timeframe, b["timestamp"], json.dumps(b, allow_nan=False)) for b in bars],
            )
            if cursor.rowcount:
                self.history_revision += 1
            return cursor.rowcount

    def bars(self, source: str, symbol: str, timeframe: str, count: int = 6000) -> list[dict]:
        source = self._bar_source(source)
        with self.lock:
            rows = self.db.execute(
                "SELECT payload FROM bars WHERE source=? AND symbol=? AND timeframe=? ORDER BY timestamp DESC LIMIT ?",
                (source, symbol, timeframe, count),
            ).fetchall()
        return [json.loads(r[0]) for r in reversed(rows)]

    def bars_batch(
        self,
        source: str,
        symbols: list[str],
        timeframe: str = "day",
        max_per_symbol: int = 2000,
    ) -> dict[str, list[dict]]:
        """单次批量读取多只标的的本地 K 线（锁外反序列化 JSON），显著减少因子体检 SQLite 往返开销。"""
        clean_syms = list(dict.fromkeys(s for s in symbols if s))
        if not clean_syms:
            return {}
        resolved = self._bar_source(source)
        raw_by_sym: dict[str, list[str]] = {}
        chunk_size = 200
        with self.lock:
            for offset in range(0, len(clean_syms), chunk_size):
                chunk = clean_syms[offset : offset + chunk_size]
                placeholders = ",".join("?" for _ in chunk)
                rows = self.db.execute(
                    f"SELECT symbol, payload FROM bars WHERE source=? AND timeframe=? AND symbol IN ({placeholders}) ORDER BY symbol, timestamp",
                    (resolved, timeframe, *chunk),
                ).fetchall()
                for sym, payload in rows:
                    raw_by_sym.setdefault(str(sym), []).append(payload)
        out: dict[str, list[dict]] = {}
        for sym, payloads in raw_by_sym.items():
            sliced = payloads[-max_per_symbol:] if len(payloads) > max_per_symbol else payloads
            out[sym] = [json.loads(p) for p in sliced]
        return out

    def bar_source_stats(self, source: str | None = None) -> dict:
        """统计指定或全部 K 线分区的记录数、标的数量与近似磁盘占用（字节）。"""
        with self.lock:
            if source is not None:
                resolved = self._bar_source(source)
                row = self.db.execute(
                    f"""SELECT COUNT(*) AS rows, COUNT(DISTINCT symbol) AS symbols,
                              COALESCE(SUM({_byte_length('payload')}), 0) AS bytes_estimate
                       FROM bars WHERE source=?""",
                    (resolved,),
                ).fetchone()
                return {
                    "source": resolved,
                    "rows": int(row["rows"]) if row else 0,
                    "symbols": int(row["symbols"]) if row else 0,
                    "bytes_estimate": int(row["bytes_estimate"]) if row else 0,
                }
            rows = self.db.execute(
                f"""SELECT source, COUNT(*) AS rows, COUNT(DISTINCT symbol) AS symbols,
                          COALESCE(SUM({_byte_length('payload')}), 0) AS bytes_estimate
                   FROM bars GROUP BY source ORDER BY source"""
            ).fetchall()
            sources = [
                {
                    "source": str(r["source"]),
                    "rows": int(r["rows"]),
                    "symbols": int(r["symbols"]),
                    "bytes_estimate": int(r["bytes_estimate"]),
                }
                for r in rows
            ]
            return {
                "rows": sum(item["rows"] for item in sources),
                "symbols": sum(item["symbols"] for item in sources),
                "bytes_estimate": sum(item["bytes_estimate"] for item in sources),
                "sources": sources,
            }

    def clear_bar_source(self, source: str) -> dict:
        """仅清空指定 K 线缓存分区（例如回测临时缓存 backtest-live-fwd-v3），绝不触碰其他分区或持仓配置。"""
        resolved = self._bar_source(source)
        with self.lock, self.db:
            before = self.db.execute(
                "SELECT COUNT(*) AS rows, COUNT(DISTINCT symbol) AS symbols FROM bars WHERE source=?",
                (resolved,),
            ).fetchone()
            deleted_rows = self.db.execute("DELETE FROM bars WHERE source=?", (resolved,)).rowcount
            return {
                "source": resolved,
                "deleted_rows": int(deleted_rows if deleted_rows >= 0 else (before["rows"] if before else 0)),
                "deleted_symbols": int(before["symbols"]) if before else 0,
            }

    def event(self, event: dict) -> bool:
        with self.lock, self.db:
            cursor = self.db.execute(
                "INSERT OR IGNORE INTO events VALUES(?,?,?)",
                (event["id"], event["created"], json.dumps(event, ensure_ascii=False, allow_nan=False)),
            )
        return cursor.rowcount == 1

    def events(self, source: str | None = None, count: int = 100, sleeve: str | None = None) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                """SELECT payload FROM events WHERE (? IS NULL OR json_extract(payload,'$.source')=?)
                   AND (? IS NULL OR json_extract(payload,'$.sleeve')=?) ORDER BY created DESC LIMIT ?""",
                (source, source, sleeve, sleeve, count),
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def enqueue(self, event_id: str, channel: str, target: str, payload: dict, due: float = 0):
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO outbox(event_id,channel,target,payload,due) VALUES(?,?,?,?,?)",
                (event_id, channel, target, json.dumps(payload, ensure_ascii=False, allow_nan=False), due),
            )

    def cancel_notifications(self, channel: str):
        with self.lock, self.db:
            self.db.execute(
                "UPDATE outbox SET status='cancelled',result='通知设置已变更，旧提醒已取消' "
                "WHERE channel=? AND status='pending'", (channel,)
            )

    def due(self, now: float, critical_only: bool = False, channel: str | None = None) -> list[dict]:
        with self.lock:
            condition = " AND json_extract(payload,'$.severity')='critical'" if critical_only else ""
            return [
                dict(r)
                for r in self.db.execute(
                    "SELECT * FROM outbox WHERE status='pending' AND due<=? AND (? IS NULL OR channel=?)"
                    + condition
                    + " ORDER BY CASE json_extract(payload,'$.severity') WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,id LIMIT 30",
                    (now, channel, channel),
                ).fetchall()
            ]

    def delivery(self, row_id: int, status: str, result: str, attempts: int, due: float = 0):
        with self.lock, self.db:
            self.db.execute(
                "UPDATE outbox SET status=?,result=?,attempts=?,due=? WHERE id=?",
                (status, result, attempts, due, row_id),
            )

    def deliveries(self) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT id,event_id,channel,status,attempts,result FROM outbox ORDER BY id DESC LIMIT 60"
            ).fetchall()
        return [dict(r) for r in rows]

    def analysis(self, job: dict):
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO analyses VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,payload=excluded.payload",
                (
                    job["id"],
                    job["symbol"],
                    job["created"],
                    job["status"],
                    json.dumps(job, ensure_ascii=False, allow_nan=False),
                ),
            )

    def analyses(self, count: int = 50, source: str | None = None) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                """SELECT status,payload FROM analyses WHERE (? IS NULL OR json_extract(payload,'$.source')=?)
                   ORDER BY created DESC LIMIT ?""", (source, source, count)
            ).fetchall()
        return [{**json.loads(r["payload"]), "status": r["status"]} for r in rows]

    def save_experiment(self, record: dict, snapshot: dict | None = None):
        with self.lock, self.db:
            self.db.execute(
                """INSERT INTO backtest_experiments(id, created, universe_key, payload)
                   VALUES(?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET created=excluded.created,
                   universe_key=excluded.universe_key, payload=excluded.payload""",
                (
                    str(record["id"]),
                    float(record.get("created_ts", 0.0)),
                    str(record.get("universe_key", "")),
                    json.dumps(record, ensure_ascii=False, allow_nan=False),
                ),
            )

            if snapshot is not None:
                self._write_kv(f"exp-result:{record['id']}", snapshot)

    def list_experiments(self, limit: int = 80) -> list[dict]:
        with self.lock:
            rows = self.db.execute(
                "SELECT payload FROM backtest_experiments ORDER BY created DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [json.loads(r[0]) for r in rows]

    def get_experiment(self, exp_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute(
                "SELECT payload FROM backtest_experiments WHERE id=?",
                (exp_id,),
            ).fetchone()
        return json.loads(row[0]) if row else None

    def delete_experiment(self, exp_id: str) -> bool:
        with self.lock, self.db:
            cur = self.db.execute("DELETE FROM backtest_experiments WHERE id=?", (exp_id,))
            legacy = self.get("python-sim-cache-index")
            if isinstance(legacy, dict) and exp_id in legacy.values():
                self._write_kv("python-sim-cache-index", {k: v for k, v in legacy.items() if v != exp_id})
            self.db.execute("DELETE FROM kv WHERE key=?", (f"exp-result:{exp_id}",))
            return cur.rowcount > 0

    def save_experiment_result(self, exp_id: str, result: dict) -> None:
        """持久化实验完整回测快照，供「回看结果」与相同仿真缓存零重算直读。"""
        self.set(f"exp-result:{exp_id}", result)

    def get_experiment_result(self, exp_id: str) -> dict | None:
        val = self.get(f"exp-result:{exp_id}")
        return val if isinstance(val, dict) else None

    def has_experiment_result_ids(self, exp_ids: list[str]) -> set[str]:
        if not exp_ids:
            return set()
        keys = [f"exp-result:{eid}" for eid in exp_ids]
        placeholders = ",".join("?" for _ in keys)
        with self.lock:
            rows = self.db.execute(
                f"SELECT key FROM kv WHERE key IN ({placeholders})",
                keys,
            ).fetchall()
        prefix_len = len("exp-result:")
        return {str(r[0])[prefix_len:] for r in rows}

    def touch_sim_cache(self, prefix: str, key: str):
        index = prefix.rstrip(":") + "-index"
        with self.lock, self.db:
            keys = self.get(index, [])
            if isinstance(keys, list) and key in keys and keys[-1] != key:
                keys.remove(key)
                self._write_kv(index, [*keys, key])

    def has_script_simulation(self) -> bool:
        """Probe keys only. Legacy rows may exist without an eviction index."""
        with self.lock:
            return self.db.execute(
                "SELECT 1 FROM kv WHERE key GLOB 'python-sim-cache:*' LIMIT 1"
            ).fetchone() is not None

    def get_sim_cache(self, prefix: str, key: str) -> dict | None:
        with self.lock:
            val = self.get(prefix + key)
            if isinstance(val, dict):
                self.touch_sim_cache(prefix, key)
                return val
        return None

    def put_sim_cache(
        self, prefix: str, index_key: str, key: str, value: dict, *,
        max_entries: int = 40, max_bytes: int = 256 * 1024 * 1024,
    ) -> None:
        """Evict derived snapshots only. Saved experiments have independent ownership."""
        from .computation import current

        with self.lock, self.db:
            if not current(self):
                return
            self._write_kv(prefix + key, value)
            sizes = {k[len(prefix):]: size for k, size in self.db.execute(
                f"SELECT key, {_byte_length('value')} FROM kv WHERE key GLOB ?", (prefix + "*",)
            )}
            index = self.get(index_key, [])
            keys = [k for k in index if k in sizes and k != key] if isinstance(index, list) else []
            keys = [k for k in sizes if k not in keys and k != key] + keys + [key]
            total = sum(sizes.values())
            while keys and (len(keys) > max_entries or total > max_bytes):
                evict = keys.pop(0)
                total -= sizes[evict]
                self.db.execute("DELETE FROM kv WHERE key=?", (prefix + evict,))
            self._write_kv(index_key, keys)

    def sim_cache_stats(self) -> dict:
        """统计 SQLite 中持久化的全部仿真结果快照（脚本/内置/多起点）与缓存索引条目及占用估算。"""
        with self.lock:
            row = self.db.execute(
                f"""SELECT COUNT(*), COALESCE(SUM({_byte_length('value')}), 0),
                          COUNT(CASE WHEN instr(key, ':') > 0 THEN 1 END)
                   FROM kv
                   WHERE key LIKE 'exp-result:%'
                      OR key LIKE 'python-sim-cache:%'
                      OR key LIKE 'bt-sim-cache:%'
                      OR key LIKE 'horizon-cache:%'
                      OR key IN ('python-sim-cache-index', 'bt-sim-cache-index', 'horizon-cache-index')"""
            ).fetchone()
        kv_rows, bytes_est, snapshots = row
        return {
            "snapshots": snapshots,
            "kv_rows": kv_rows,
            "bytes_estimate": bytes_est,
            "mb_estimate": round(bytes_est / (1024 * 1024), 2),
        }

    def clear_simulation_caches(self) -> dict:
        """清理 SQLite 中持久化的全部仿真结果快照与同仿真索引，保留实验账本元数据与组合配置。"""
        with self.lock, self.db:
            self._write_kv("simulation-generation", self.get("simulation-generation", 0) + 1)
            snap_count = self.db.execute(
                """DELETE FROM kv
                   WHERE key LIKE 'exp-result:%'
                      OR key LIKE 'python-sim-cache:%'
                      OR key LIKE 'bt-sim-cache:%'
                      OR key LIKE 'horizon-cache:%'"""
            ).rowcount
            idx_count = self.db.execute(
                """DELETE FROM kv
                   WHERE key IN ('python-sim-cache-index', 'bt-sim-cache-index', 'horizon-cache-index')"""
            ).rowcount
        return {
            "deleted_snapshots": int(snap_count or 0),
            "deleted_index_rows": int(idx_count or 0),
            "deleted_kv_rows": int((snap_count or 0) + (idx_count or 0)),
        }

    def count_experiments_by_universe(self, universe_key: str) -> int:
        with self.lock:
            row = self.db.execute(
                "SELECT COUNT(*) FROM backtest_experiments WHERE universe_key=?",
                (universe_key,),
            ).fetchone()
        return int(row[0]) if row else 0

    def list_bar_symbols(self, source: str, timeframe: str = "day") -> list[str]:
        resolved = self._bar_source(source)
        with self.lock:
            rows = self.db.execute(
                "SELECT DISTINCT symbol FROM bars WHERE source=? AND timeframe=? ORDER BY symbol",
                (resolved, timeframe),
            ).fetchall()
        return [str(r[0]) for r in rows]

    def close(self):
        with self.lock:
            self.db.close()
