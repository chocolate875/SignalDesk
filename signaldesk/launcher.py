"""Start, stop, and restart the desktop instance that owns the current data directory."""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import signal
import subprocess
import sys
import time
import webbrowser
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4

from .security import data_directory

PORT_UNAVAILABLE = 98
_LOCK_PATTERN = re.compile(rb"([a-f0-9]{32}) (\d{1,5})(?: pid=(\d+))?( ready)?")
_STARTUP_LOG_NAME = "startup-error.log"


class Instance(NamedTuple):
    generation: str
    port: int
    ready: bool

    def stop_request(self, directory: Path) -> Path:
        return directory / f"desktop-{self.generation}.stop"


def _try_lock(stream) -> bool:
    stream.seek(0)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EAGAIN):
            return False
        raise
    return True


def _cleanup_stale_stop_files(directory: Path) -> None:
    if not directory.exists():
        return
    for path in directory.glob("desktop-*.stop"):
        path.unlink(missing_ok=True)


@contextmanager
def claim_instance(directory: Path, port: int):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "instance.lock").open("a+b", buffering=0) as stream:
        # A status reader briefly acquires an idle lock to check for a dead owner.
        if not _try_lock(stream):
            time.sleep(0.05)
            if not _try_lock(stream):
                yield None
                return
        # Byte zero is the original desktop lock. The rest is readable while locked.
        instance = Instance(uuid4().hex, port, False)
        stream.truncate(1)
        stream.seek(1)
        stream.write(f"{instance.generation} {port} pid={os.getpid()}".encode("ascii"))

        def mark_ready():
            stream.write(b" ready")

        try:
            yield instance, mark_ready
        finally:
            stream.truncate(1)
            instance.stop_request(directory).unlink(missing_ok=True)


def _read_lock_record(directory: Path) -> tuple[Instance, int | None] | None:
    try:
        stream = (directory / "instance.lock").open("r+b", buffering=0)
    except FileNotFoundError:
        return None
    with stream:
        if _try_lock(stream):
            return None
        stream.seek(1)
        raw = stream.read(96)
        match = _LOCK_PATTERN.fullmatch(raw)
        if match is None:
            return Instance("", 0, False), None  # Older desktop or a launch still publishing its identity.
        pid = int(match[3]) if match[3] else None
        return Instance(match[1].decode("ascii"), int(match[2]), bool(match[4])), pid


def active_instance(directory: Path) -> Instance | None:
    record = _read_lock_record(directory)
    return record[0] if record is not None else None


def active_instance_pid(directory: Path) -> int | None:
    record = _read_lock_record(directory)
    return record[1] if record is not None else None


def _find_legacy_desktop_pids(port: int) -> list[int]:
    """仅在旧版 instance.lock 未记录 PID 且优雅停机超时时，按命令行精确查找 signaldesk.desktop 进程。"""
    if os.name != "nt":
        return []
    ps_script = (
        "Get-CimInstance Win32_Process | "
        "Where-Object { $_.CommandLine -and $_.CommandLine -match 'signaldesk\\.desktop' } | "
        "Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    raw = (proc.stdout or "").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    rows = parsed if isinstance(parsed, list) else [parsed]
    matched: list[int] = []
    fallback: list[int] = []
    port_token = f"--port {port}"
    for row in rows:
        if not isinstance(row, dict):
            continue
        pid = row.get("ProcessId")
        cmd = str(row.get("CommandLine") or "")
        if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
            continue
        if port > 0 and (port_token in cmd or (port == 8765 and "--port" not in cmd)):
            matched.append(pid)
        else:
            fallback.append(pid)
    return matched or (fallback if len(fallback) == 1 else [])


def _terminate_pid(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            return result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        os.kill(pid, signal.SIGTERM)
        time.sleep(0.5)
        os.kill(pid, signal.SIGKILL)
        return True
    except ProcessLookupError:
        return True
    except OSError:
        return False


def _wait_until_stopped(directory: Path, generation: str, timeout: float) -> bool:
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        current = active_instance(directory)
        if current is None or (current.generation and current.generation != generation):
            return True
        time.sleep(0.15)
    current = active_instance(directory)
    return current is None or (current.generation and current.generation != generation)


def stop_desktop(
    directory: Path,
    timeout: float = 60,
    *,
    force: bool = False,
    graceful_timeout: float = 10,
) -> None:
    record = _read_lock_record(directory)
    if record is None:
        _cleanup_stale_stop_files(directory)
        print("SignalDesk is already stopped.")
        return
    instance, pid = record
    if not instance.generation:
        if not force:
            raise RuntimeError(
                "Instance is starting or predates this script. Retry or exit it from its tray/console."
            )
    elif instance.port == 0:
        raise RuntimeError("SignalDesk 正在清理本地数据。")

    request = instance.stop_request(directory) if instance.generation else None
    if request is not None:
        request.touch()

    graceful_wait = min(timeout, graceful_timeout) if force else timeout
    if _wait_until_stopped(directory, instance.generation, graceful_wait):
        if request is not None:
            request.unlink(missing_ok=True)
        _cleanup_stale_stop_files(directory)
        print("SignalDesk stopped.")
        return

    if force:
        pids = [pid] if pid else _find_legacy_desktop_pids(instance.port)
        killed: list[int] = []
        for target_pid in pids:
            if _terminate_pid(target_pid):
                killed.append(target_pid)
        if killed and _wait_until_stopped(directory, instance.generation, 6.0):
            if request is not None:
                request.unlink(missing_ok=True)
            _cleanup_stale_stop_files(directory)
            print(f"SignalDesk stopped (forced cleanup of stuck PID {', '.join(map(str, killed))}).")
            return

    raise RuntimeError("Stop requested. SignalDesk has not finished shutting down.")


def _read_startup_error_tail(log_file: Path | None) -> str:
    if log_file is None or not log_file.exists():
        return ""
    try:
        text = log_file.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if not text:
        return ""
    lines = [line for line in text.splitlines() if line.strip()]
    return "\n".join(lines[-8:])


def start_desktop(
    directory: Path,
    port: int,
    background: bool,
    *,
    lan: bool = False,
    force_recover: bool = False,
) -> None:
    child = None
    err_log: Path | None = None
    existing = active_instance(directory)

    if existing is not None and existing.generation and existing.stop_request(directory).exists():
        print("Detected a previous SignalDesk instance stuck while stopping; cleaning up...", flush=True)
        stop_desktop(directory, timeout=15, force=force_recover, graceful_timeout=5)
        existing = active_instance(directory)

    if existing is None:
        directory.mkdir(parents=True, exist_ok=True)
        _cleanup_stale_stop_files(directory)
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if not pythonw.exists():
            pythonw = Path(sys.executable)
        print(f"Starting SignalDesk on http://127.0.0.1:{port} ...", flush=True)
        arguments = [str(pythonw), "-m", "signaldesk.desktop", "--background", "--port", str(port)]
        if lan:
            arguments.append("--lan")
        err_log = directory / _STARTUP_LOG_NAME
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            with err_log.open("wb") as err_stream:
                child = subprocess.Popen(
                    arguments,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=err_stream,
                    creationflags=creationflags,
                )
        except OSError:
            err_log = None
            child = subprocess.Popen(
                arguments,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
    wait_for_desktop(directory, port, background, child, log_file=err_log)


def already_running(port: int) -> bool:
    connection = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        payload = json.loads(response.read(1024))
        return response.status == 200 and isinstance(payload, dict) and payload.get("app") == "SignalDesk"
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        connection.close()


def wait_for_desktop(
    directory: Path,
    port: int,
    background: bool,
    child=None,
    timeout: float = 120,
    *,
    log_file: Path | None = None,
) -> None:
    started_at = time.monotonic()
    deadline = started_at + timeout
    next_notice = started_at + 10.0
    while time.monotonic() < deadline:
        instance = active_instance(directory)
        if instance and instance.ready and not instance.stop_request(directory).exists():
            url = f"http://127.0.0.1:{instance.port}"
            print(f"SignalDesk is ready at {url}", flush=True)
            if not background:
                webbrowser.open(url)
            return
        exit_code = child.poll() if child is not None else None
        if exit_code == PORT_UNAVAILABLE:
            raise RuntimeError(
                f"Cannot bind to 127.0.0.1:{port}. Check the port or use Start-SignalDesk.cmd --port PORT."
            )
        if exit_code not in (None, 0):
            tail = _read_startup_error_tail(log_file)
            extra = f"\n--- Startup stderr ---\n{tail}" if tail else ""
            raise RuntimeError(
                f"SignalDesk failed to start (exit={exit_code}). Check port {port}, or run "
                fr".venv\Scripts\python.exe -m signaldesk.desktop --headless --port {port} for details.{extra}"
            )
        if not instance and (child is None or exit_code is not None):
            tail = _read_startup_error_tail(log_file)
            extra = f"\n--- Startup stderr ---\n{tail}" if tail else ""
            raise RuntimeError(
                f"SignalDesk exited before it was ready. Run Start-SignalDesk.cmd again.{extra}"
            )
        # An older running version only publishes the health endpoint.
        if instance and not instance.generation and already_running(port):
            url = f"http://127.0.0.1:{port}"
            print(f"SignalDesk is ready at {url}", flush=True)
            if not background:
                webbrowser.open(url)
            return
        now_mono = time.monotonic()
        if now_mono >= next_notice:
            elapsed = int(now_mono - started_at)
            print(f"Still initializing local cache & indicators ({elapsed}s)...", flush=True)
            next_notice = now_mono + 10.0
        time.sleep(0.2)
    tail = _read_startup_error_tail(log_file)
    extra = f"\n--- Startup stderr ---\n{tail}" if tail else ""
    raise RuntimeError(
        f"SignalDesk has not reported ready yet. Run Stop-SignalDesk.cmd and then Start-SignalDesk.cmd.{extra}"
    )


def main():
    parser = argparse.ArgumentParser(description="SignalDesk本机实例启停管理器")
    commands = parser.add_subparsers(dest="action", required=True)
    for cmd_name in ("start", "restart"):
        sub = commands.add_parser(cmd_name)
        sub.add_argument("--port", type=int, default=8765)
        sub.add_argument("--background", action="store_true")
        sub.add_argument("--lan", action="store_true")
    stop_cmd = commands.add_parser("stop")
    stop_cmd.add_argument("--force", action="store_true", help="优雅停机超时后自动结束残留桌面进程")
    stop_cmd.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args()
    try:
        directory = data_directory()
        if args.action == "stop":
            stop_desktop(directory, timeout=args.timeout, force=args.force)
        elif not 1 <= args.port <= 65535:
            parser.error("port must be between 1 and 65535")
        elif args.action == "restart":
            stop_desktop(directory, timeout=20, force=True, graceful_timeout=8)
            start_desktop(directory, args.port, args.background, lan=args.lan, force_recover=True)
        else:
            start_desktop(directory, args.port, args.background, lan=args.lan, force_recover=True)
    except (OSError, RuntimeError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
