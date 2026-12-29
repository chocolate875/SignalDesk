import sqlite3
import sys

from signaldesk.cleanup import clean_data, main
from signaldesk.launcher import claim_instance
from signaldesk.storage import Store


def test_clear_k_lines_preserves_local_settings_and_credentials(tmp_path):
    store = Store(tmp_path)
    store.set("settings", {"mode": "live"})
    store.set("portfolio:live", [{"symbol": "00700.HK", "favorite": True}])
    bar = {"timestamp": "2026-11-25T00:00:00+00:00", "confirmed": True}
    store.put_bars("live", "00700.HK", "day", [bar])
    store.put_bars("macro-live", "SPY.US", "day", [bar])
    store.close()
    credentials = tmp_path / "credentials"
    credentials.mkdir()
    secret = credentials / "longport.encrypted"
    secret.write_bytes(b"fake")

    assert "2 条" in clean_data(tmp_path, cache_only=True)

    with sqlite3.connect(tmp_path / "signaldesk.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM bars").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM kv WHERE key IN ('settings', 'portfolio:live')").fetchone()[0] == 2
    assert secret.read_bytes() == b"fake"


def test_reset_removes_app_data_and_preserves_other_files(tmp_path):
    store = Store(tmp_path)
    store.close()
    for suffix in ("-wal", "-shm"):
        (tmp_path / f"signaldesk.sqlite3{suffix}").touch()
    credentials = tmp_path / "credentials"
    credentials.mkdir()
    for name in ("longport.encrypted", "qq.encrypted", "longbridge_client.encrypted", "qq.tmp",
                 "serverchan.encrypted", "bark.tmp", "other.txt"):
        (credentials / name).touch()
    for name in ("codex-exports", "agent-exports"):
        job = tmp_path / name / "job"
        job.mkdir(parents=True)
        (job / "result.json").touch()
    (tmp_path / "notes.txt").touch()

    assert "已重置" in clean_data(tmp_path, cache_only=False)

    assert {path.name for path in tmp_path.iterdir()} == {"instance.lock", "credentials", "notes.txt"}
    assert [path.name for path in credentials.iterdir()] == ["other.txt"]
    assert "已重置" in clean_data(tmp_path, cache_only=False)


def test_cancelling_cleanup_leaves_active_instance_untouched(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDESK_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["cleanup", "all"])
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    store = Store(tmp_path)
    store.close()
    with claim_instance(tmp_path, 8765) as (owner, _):
        main()
        assert not owner.stop_request(tmp_path).exists()
        assert (tmp_path / "signaldesk.sqlite3").is_file()


def test_backtest_cache_and_cache_cleanup_remove_simulation_snapshots(tmp_path):
    store = Store(tmp_path)
    store.set("settings", {"mode": "live"})
    bar = {"timestamp": "2026-11-25T00:00:00+00:00", "confirmed": True}
    store.put_bars("live", "NVDA.US", "day", [bar])
    store.put_bars("backtest-live", "AAPL.US", "day", [bar])
    store.save_experiment({"id": "exp-1", "created_ts": 1.0, "universe_key": "u1", "name": "test"})
    store.save_experiment_result("exp-1", {"available": True, "headline": {"total_return_pct": 12.3}})
    store.set("python-sim-cache-index", {"hash1": "exp-1"})
    store.close()

    msg = clean_data(tmp_path, cache_only=False, backtest_only=True)
    assert "1 条回测临时 K 线缓存" in msg
    assert "2 条仿真结果缓存" in msg

    with sqlite3.connect(tmp_path / "signaldesk.sqlite3") as db:
        # 实盘 K 线、设置、实验元数据全部保留；回测临时 K 线与仿真快照/索引均已清理
        assert db.execute("SELECT count(*) FROM bars WHERE source='live-fwd-v3'").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM bars WHERE source='backtest-live-fwd-v3'").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM backtest_experiments").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM kv WHERE key LIKE 'exp-result:%' OR key='python-sim-cache-index'").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM kv WHERE key='settings'").fetchone()[0] == 1
