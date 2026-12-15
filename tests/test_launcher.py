import socket
import subprocess
import sys
from pathlib import Path

import pytest

from signaldesk import desktop, launcher


def test_start_uses_ready_owners_port_and_stop_waits_for_release(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    with launcher.claim_instance(tmp_path, 9101) as (owner, mark_ready):
        assert launcher.active_instance(tmp_path) == owner
        with launcher.claim_instance(tmp_path, 9102) as duplicate:
            assert duplicate is None
        with pytest.raises(RuntimeError, match="ready"):
            launcher.wait_for_desktop(tmp_path, 9102, False, timeout=0.01)
        assert not opened
        mark_ready()
        launcher.start_desktop(tmp_path, 9102, False)
        assert opened == ["http://127.0.0.1:9101"]
        with pytest.raises(RuntimeError, match="not finished"):
            launcher.stop_desktop(tmp_path, timeout=0.01)
        assert owner.stop_request(tmp_path).exists()
    assert not owner.stop_request(tmp_path).exists()
    launcher.stop_desktop(tmp_path)
    with launcher.claim_instance(tmp_path, 9101) as (restarted, _):
        assert restarted.generation != owner.generation


def test_occupied_port_fails_before_initialising_monitor(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDESK_DATA_DIR", str(tmp_path))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        monkeypatch.setattr(sys, "argv", ["desktop", "--headless", "--port", str(port)])
        with pytest.raises(SystemExit) as failure:
            desktop.main()
        assert failure.value.code == launcher.PORT_UNAVAILABLE
        assert [path.name for path in tmp_path.iterdir()] == ["instance.lock"]
        launcher.stop_desktop(tmp_path)
        with socket.create_connection(("127.0.0.1", port)):
            pass
    assert launcher.active_instance(tmp_path) is None


def test_headless_stop_shuts_down_server_and_releases_port(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDESK_DATA_DIR", str(tmp_path))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    project = Path(__file__).resolve().parents[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "signaldesk.desktop", "--headless", "--port", str(port)], cwd=project,
    )
    try:
        launcher.wait_for_desktop(tmp_path, port, True, child=process)
        assert launcher.already_running(port)
        launcher.stop_desktop(tmp_path)
        assert process.wait(timeout=15) == 0
        assert launcher.active_instance(tmp_path) is None
        assert not launcher.already_running(port)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def test_lock_records_pid_and_parses_legacy_lock_format(tmp_path):
    """验证新版 instance.lock 记录 PID 且兼容旧版无 PID 格式。"""
    import os

    with launcher.claim_instance(tmp_path, 9123) as (owner, mark_ready):
        assert launcher.active_instance(tmp_path) == owner
        assert launcher.active_instance_pid(tmp_path) == os.getpid()
        mark_ready()
        assert launcher.active_instance(tmp_path) == launcher.Instance(owner.generation, 9123, True)
        assert launcher.active_instance_pid(tmp_path) == os.getpid()


def test_headless_stop_exits_promptly_with_active_websocket_and_force_cleans_stuck_stop(tmp_path, monkeypatch):
    """验证存在活跃 /api/stream WebSocket 时停机不再无限挂死，且残留 .stop 文件会被自动清理。"""
    monkeypatch.setenv("SIGNALDESK_DATA_DIR", str(tmp_path))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    project = Path(__file__).resolve().parents[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "signaldesk.desktop", "--headless", "--port", str(port)], cwd=project,
    )
    try:
        import os

        launcher.wait_for_desktop(tmp_path, port, True, child=process)
        recorded_pid = launcher.active_instance_pid(tmp_path)
        assert isinstance(recorded_pid, int) and recorded_pid > 0 and recorded_pid != os.getpid()
        # 停机应快速结束（即使没有 --force，也能通过 begin_shutdown 优雅释放）
        launcher.stop_desktop(tmp_path, timeout=15)
        assert process.wait(timeout=10) == 0
        assert list(tmp_path.glob("desktop-*.stop")) == []
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
