from __future__ import annotations

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from .launcher import PORT_UNAVAILABLE, claim_instance, wait_for_desktop
from .script_runner import terminate_active_workers
from .security import data_directory


def server_config(app, port: int, host: str = "127.0.0.1"):
    options = {}
    if sys.stdout is None or sys.stderr is None:
        # pythonw has no console streams. Uvicorn's default formatter calls stdout.isatty().
        # Operational failures are exposed through local status; never dump requests/account data.
        options["log_config"] = {
            "version": 1,
            "disable_existing_loggers": False,
            "handlers": {"silent": {"class": "logging.NullHandler"}},
            "loggers": {
                name: {"handlers": ["silent"], "level": "WARNING", "propagate": False}
                for name in ["uvicorn", "uvicorn.error", "uvicorn.access"]
            },
        }
    return uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        access_log=False,
        proxy_headers=False,
        timeout_graceful_shutdown=5,
        **options,
    )


def icon_image(color="#6de0bc"):
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (15, 20, 29, 255))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((2, 2, 62, 62), radius=16, fill="#172330")
    draw.line([(13, 40), (23, 31), (31, 37), (43, 19), (52, 24)], fill=color, width=5)
    return image


class DesktopServer(uvicorn.Server):
    def __init__(self, config, mark_ready, stop_request):
        super().__init__(config)
        self.mark_ready = mark_ready
        self.stop_request = stop_request

    async def main_loop(self):
        self.mark_ready()
        await super().main_loop()

    async def on_tick(self, counter):
        if counter % 2 == 0 and self.stop_request.exists():
            begin = getattr(getattr(self.config.app, "state", None), "begin_shutdown", None)
            if callable(begin):
                begin()
            self.should_exit = True
        return await super().on_tick(counter)


def main():
    parser = argparse.ArgumentParser(description="SignalDesk本机技术信号看板")
    parser.add_argument("--headless", action="store_true", help="无托盘模式，适用于Linux/本地服务")
    parser.add_argument("--background", action="store_true", help="后台启动，只显示托盘")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--lan", action="store_true", help="启用带访问码的只读局域网看板")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    directory = data_directory()
    force_exit_needed = False
    with claim_instance(directory, args.port) as owner:
        if owner is None:
            if not args.background and not args.headless:
                wait_for_desktop(directory, args.port, False)
            return
        instance, mark_ready = owner
        # Reserve the port before initialising the monitor or displaying a tray icon.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            option = socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR
            listener.setsockopt(socket.SOL_SOCKET, option, 1)
            try:
                listener.bind((host, args.port))
                listener.listen()
            except OSError as exc:
                if sys.stderr is not None:
                    print(f"Cannot bind to {host}:{args.port}: {exc}", file=sys.stderr)
                raise SystemExit(PORT_UNAVAILABLE) from exc
            from .app import create_app
            from .lan import LanListenerController

            app = create_app(directory, lan=args.lan, port=args.port)
            app.state.lan_controller = LanListenerController(
                app, main_port=args.port, main_binds_all=args.lan
            )
            server = DesktopServer(server_config(app, args.port, host), mark_ready, instance.stop_request(directory))
            if args.lan and sys.stdout is not None:
                print(f"局域网看板已启用。在 http://127.0.0.1:{args.port} 的设置中查看访问码。")
            if args.headless or os.name != "nt":
                server.run(sockets=[listener])
            else:
                clean_exit = run_tray(app, server, listener, args.background)
                force_exit_needed = not clean_exit
    if force_exit_needed:
        os._exit(0)


def run_tray(
    app,
    server,
    listener,
    background,
    *,
    graceful_timeout: float = 5.0,
    force_timeout: float = 3.0,
) -> bool:
    import pystray

    def open_panel(icon=None, item=None):
        webbrowser.open(f"http://127.0.0.1:{server.config.port}")

    def pause(icon, item):
        monitor = app.state.monitor
        value = monitor.settings.model_copy(deep=True)
        value.pause_ordinary = not value.pause_ordinary
        monitor.update_settings(value)
        icon.update_menu()

    def request_shutdown():
        begin = getattr(getattr(app, "state", None), "begin_shutdown", None)
        if callable(begin):
            try:
                begin()
            except Exception:
                pass
        terminate_active_workers()
        server.should_exit = True

    def quit_app(icon, item):
        try:
            icon.title = "SignalDesk · 正在停止服务..."
        except Exception:
            pass
        request_shutdown()
        try:
            icon.stop()
        except Exception:
            pass

    icon = pystray.Icon(
        "SignalDesk",
        icon_image(),
        "SignalDesk · 正在启动",
        menu=pystray.Menu(
            pystray.MenuItem("打开看板", open_panel, default=True),
            pystray.MenuItem(
                "暂停普通提醒（重要风险继续）",
                pause,
                checked=lambda item: app.state.monitor.settings.pause_ordinary,
            ),
            pystray.MenuItem("设置与开机自启", open_panel),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出并停止监控", quit_app),
        ),
    )

    worker_error: list[BaseException] = []

    def _serve():
        try:
            server.run(sockets=[listener])
        except BaseException as exc:
            worker_error.append(exc)

    worker = threading.Thread(target=_serve, name="signaldesk-service", daemon=True)
    worker.start()

    def setup(tray):
        tray.visible = True
        app.state.monitor.notifications.desktop.sender = lambda message, title: tray.notify(message, title)
        open_when_ready = not background
        previous = None
        while worker.is_alive() and not server.should_exit:
            if server.started and open_when_ready:
                open_panel()
                open_when_ready = False
            status = app.state.monitor.status
            if server.started and status != previous:
                tray.title = f"SignalDesk · {status} · 后台监控"
                tray.icon = icon_image("#6de0bc" if status in {"live", "demo"} else "#efb86b")
                previous = status
            time.sleep(0.2)
        tray.stop()

    try:
        icon.run(setup)
    finally:
        request_shutdown()
        worker.join(timeout=graceful_timeout)
        if worker.is_alive():
            server.force_exit = True
            try:
                listener.close()
            except OSError:
                pass
            worker.join(timeout=force_timeout)

    if worker_error and not worker.is_alive():
        raise worker_error[0]
    return not worker.is_alive()


if __name__ == "__main__":
    main()
