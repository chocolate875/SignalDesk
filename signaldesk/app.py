from __future__ import annotations

import asyncio
import hashlib
import json
import math
import secrets
import time
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, startup
from .broker_oauth import CALLBACK, FLOW_SECONDS
from .computation import compute_thread, generation_for, scheduled
from .lan import (
    DEVICE_TTL_SECONDS,
    LanAuthManager,
    discover_lan_ipv4_addresses,
    is_lan_ip,
)
from .market_flow import pool_flow, stock_flow
from .models import (
    Allocation,
    BacktestCompareRequest,
    BacktestRequest,
    BacktestWorkbenchActionRequest,
    ComputeJobStartRequest,
    Credentials,
    ExperimentCompareRequest,
    FactorAuditRequest,
    HorizonMatrixRequest,
    NotificationEnvelope,
    PythonCausalityCheckRequest,
    PythonScriptSaveRequest,
    PythonStrategyRunRequest,
    Settings,
    StrategyPortfolio,
    utcnow,
)
from .operators import REGISTRY
from .security import data_directory, session_token
from .service import Monitor
from .storage import Store
from .workbench import WorkbenchConflict


def local_origin(origin: str | None, host: str | None) -> bool:
    if not origin:
        return True
    parsed = urlparse(origin)
    return parsed.scheme in {"http", "https"} and parsed.netloc == host


def _sanitize_json(value):
    """递归清理意外的 NaN / Inf 浮点值，避免浏览器 JSON.parse 异常或渲染崩溃。"""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _sanitize_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_json(v) for v in value]
    return value


@scheduled(cache_lookup=True)
async def _cached_script_response(monitor: Monitor, req: PythonStrategyRunRequest, *, progress_cb=None):
    # Immutable bytes can be shared by the scheduler without cloning large results on the loop.
    def read():
        result = monitor.lookup_python_script_cached_result(req)
        return JSONResponse(_sanitize_json(result)).body

    return await compute_thread(read)


def _snapshot_fingerprint(payload: dict) -> str:
    """计算快照业务指纹（忽略每秒跳动的时钟字段），避免静止状态下重复推送大包。"""
    stable = {k: v for k, v in payload.items() if k not in {"now", "market"}}
    market = payload.get("market") or {}
    stable["market_state"] = (
        market.get("session"),
        market.get("label"),
        market.get("early_close"),
    )
    encoded = json.dumps(stable, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return hashlib.sha1(encoded.encode("utf-8")).hexdigest()


class FavoriteRequest(BaseModel):
    favorite: bool


class StartupRequest(BaseModel):
    enabled: bool


class LanLogin(BaseModel):
    code: str
    device_name: str = Field(default="", max_length=64)


class LanEnabledRequest(BaseModel):
    enabled: bool
    port: int | None = Field(default=None, ge=1024, le=65535)


class LanDeviceRenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=48)


LOCAL_HOSTS = {"127.0.0.1", "localhost", "testserver"}


_AGENT_STOCK_STRIP_FIELDS = (
    "broker_quantity",
    "available_quantity",
    "long_quantity",
    "short_quantity",
    "cost_price",
    "weight_percent",
    "pnl_percent",
    "net_assets",
    "cash",
    "total_assets",
    "buying_power",
    "equity",
    "account",
    "account_id",
    "reconciled",
    "sleeves",
    "watch_sleeve",
    "stop_price",
    "target_price",
    "long_stop_price",
    "long_target_price",
    "long_plan",
)

_AGENT_TOP_STRIP_FIELDS = (
    "net_assets",
    "cash",
    "total_assets",
    "buying_power",
    "equity",
    "account",
    "account_id",
    "channels",
    "analyses",
    "backtest_cache_warning",
)


def _for_lan(payload: dict) -> dict:
    for key in ("stocks", "stock"):
        stocks = payload.get(key)
        if isinstance(stocks, dict):
            stocks = [stocks]
        for stock in stocks or []:
            for field in ("broker_quantity", "available_quantity", "long_quantity", "short_quantity",
                          "cost_price", "weight_percent", "pnl_percent", "verdict"):
                stock.pop(field, None)
    if payload.get("live_eval"):
        payload["live_eval"] = {key: value for key, value in payload["live_eval"].items() if key != "verdict"}
    if "stocks" in payload:
        payload.update(events=[], channels={})
        payload.pop("analyses", None)
        payload["summary"].pop("sleeve_weights", None)
    payload.pop("workbench_meta", None)
    payload.pop("backtest_cache_warning", None)
    return payload


def _for_agent(payload: dict) -> dict:
    """本机 Agent 专用脱敏过滤器：剥离资金量、持仓股数、成本、仓位权重与账户标识，保留全量行情/指标/宏观。"""
    clean = deepcopy(payload)
    for field in _AGENT_TOP_STRIP_FIELDS:
        clean.pop(field, None)
    for key in ("stocks", "stock"):
        stocks = clean.get(key)
        if isinstance(stocks, dict):
            stocks = [stocks]
        for stock in stocks or []:
            if isinstance(stock, dict):
                for field in _AGENT_STOCK_STRIP_FIELDS:
                    stock.pop(field, None)
    if isinstance(clean.get("live_eval"), dict):
        for field in _AGENT_STOCK_STRIP_FIELDS:
            clean["live_eval"].pop(field, None)
    if isinstance(clean.get("summary"), dict):
        for field in ("sleeve_weights", "net_assets", "cash", "total_assets", "buying_power", "equity", "account", "account_id"):
            clean["summary"].pop(field, None)
    return clean


def _agent_route_allowed(method: str, path: str) -> bool:
    """本机 Agent 作用域白名单：仅放行脱敏只读实盘行情/宏观与策略回测工作台，硬性拒绝设置/凭据/局域网/自选修改。"""
    upper = method.upper()
    if upper == "GET" and path in {
        "/api/health",
        "/api/agent/bootstrap",
        "/api/dashboard",
        "/api/macro",
        "/api/history/status",
        "/api/cache/backtest",
    }:
        return True
    if upper == "GET" and path.startswith("/api/stock/"):
        return True
    if path == "/api/backtest" or path.startswith("/api/backtest/"):
        return True
    if path == "/api/strategy-portfolios" or path.startswith("/api/strategy-portfolios/"):
        return True
    return False


def create_app(
    directory: Path | None = None,
    background: bool = True,
    *,
    lan: bool = False,
    port: int = 8765,
) -> FastAPI:
    monitor = Monitor(Store(directory or data_directory()))
    token = session_token()
    agent_token = session_token()
    cli_lan = bool(lan)
    lan_runtime_override: bool | None = True if cli_lan else None
    lan_auth = LanAuthManager(
        monitor.store,
        legacy_code=secrets.token_urlsafe(12) if cli_lan else "",
    )

    def is_lan_enabled() -> bool:
        if lan_runtime_override is not None:
            return lan_runtime_override
        return bool(monitor.settings.lan.enabled)

    def lan_status_payload() -> dict:
        controller = getattr(app.state, "lan_controller", None)
        if controller is not None:
            listener = controller.state()
        else:
            ips = discover_lan_ipv4_addresses()
            eff_port = monitor.settings.lan.port or port
            listener = {
                "listening": is_lan_enabled(),
                "main_binds_all": cli_lan,
                "port": eff_port,
                "ips": ips,
                "urls": [f"http://{ip}:{eff_port}" for ip in ips],
                "error": "",
            }
        devices = lan_auth.list_devices()
        pair = lan_auth.current_pair_code()
        pair_urls: list[str] = []
        if pair and listener.get("urls"):
            pair_urls = [f"{base}/?pair={pair['code']}" for base in listener["urls"]]
        return {
            "enabled": is_lan_enabled(),
            "cli_forced": cli_lan,
            "code": lan_auth.legacy_code,
            "pair": {**pair, "urls": pair_urls} if pair else None,
            "devices": devices,
            "device_count": len(devices),
            "listener": listener,
            "preferred_port": monitor.settings.lan.port,
        }

    def access_scope(connection) -> str | None:
        host_header = connection.headers.get("host", "")
        host, separator, port_text = host_header.partition(":")
        if separator and (not port_text.isascii() or not port_text.isdecimal()):
            return None
        peer = connection.client.host if connection.client else ""
        if host in LOCAL_HOSTS and peer in {"127.0.0.1", "::1", "testclient"}:
            return "local"
        if is_lan_enabled() and is_lan_ip(host) and (peer == "127.0.0.1" or is_lan_ip(peer)):
            return "lan"
        return None

    async def sync_lan_listener():
        controller = getattr(app.state, "lan_controller", None)
        if controller is None:
            return
        if is_lan_enabled():
            await controller.start(monitor.settings.lan.port)
        else:
            await controller.stop()

    @asynccontextmanager
    async def lifespan(application):
        application.state.shutting_down = False
        await monitor.start(background)
        await sync_lan_listener()
        yield
        application.state.shutting_down = True
        shutdown_event.set()
        await _close_active_sockets()
        if settings_rebuild_task is not None and not settings_rebuild_task.done():
            settings_rebuild_task.cancel()
            try:
                await settings_rebuild_task
            except BaseException:
                pass
        controller = getattr(application.state, "lan_controller", None)
        if controller is not None:
            try:
                await asyncio.wait_for(controller.stop(), timeout=5.0)
            except BaseException:
                pass
        try:
            await asyncio.wait_for(monitor.stop(), timeout=8.0)
        except BaseException:
            pass

    active_sockets: set[WebSocket] = set()
    socket_wake_events: set[asyncio.Event] = set()
    shutdown_event = asyncio.Event()

    # Share only work in progress. Each scope gets its own sanitized tree and fingerprint.
    pending_snapshot = None
    snapshot_epoch = 0

    async def stream_snapshot(scope):
        nonlocal pending_snapshot
        key = (asyncio.get_running_loop(), snapshot_epoch, id(monitor.settings),
               monitor.settings.mode, monitor.workbench_revision, monitor._cache_generation)
        if not pending_snapshot or pending_snapshot[0] != key or pending_snapshot[1].done():
            task = asyncio.create_task(monitor.snapshot())
            pending_snapshot = (key, task, {})
        _, task, prepared = pending_snapshot
        try:
            raw = await asyncio.shield(task)
        finally:
            if task.done() and pending_snapshot and pending_snapshot[1] is task:
                pending_snapshot = None
        if scope not in prepared:
            payload = _sanitize_json(raw)
            if scope == "lan":
                payload = _for_lan(payload)
            prepared[scope] = (payload, _snapshot_fingerprint(payload))
        return prepared[scope]

    def _wake_all_sockets():
        nonlocal snapshot_epoch
        snapshot_epoch += 1
        for ev in list(socket_wake_events):
            ev.set()

    async def _close_active_sockets():
        sockets = list(active_sockets)
        active_sockets.clear()
        _wake_all_sockets()
        for ws in sockets:
            try:
                await asyncio.wait_for(ws.close(code=1001), timeout=1.0)
            except BaseException:
                pass

    def begin_shutdown():
        app.state.shutting_down = True
        shutdown_event.set()
        loop = monitor.loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(shutdown_event.set)
                loop.call_soon_threadsafe(lambda: asyncio.create_task(_close_active_sockets()))
            except RuntimeError:
                pass

    settings_rebuild_task: asyncio.Task | None = None
    app = FastAPI(title="SignalDesk", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    monitor.workbench_notify = _wake_all_sockets
    app.state.monitor = monitor
    app.state.lan_auth = lan_auth
    app.state.lan_controller = None
    app.state.shutting_down = False
    app.state.begin_shutdown = begin_shutdown

    @app.middleware("http")
    async def local_session(request: Request, call_next):
        scope = access_scope(request)
        if scope is None:
            return JSONResponse(
                {"detail": "当前地址无法访问 SignalDesk"},
                status_code=403 if is_lan_enabled() else 400,
            )
        path = request.url.path
        request.state.lan = scope == "lan"
        request.state.lan_device_id = None
        request.state.agent = False
        if request.state.lan and (
            path == CALLBACK
            or (
                path.startswith("/api/")
                and path not in {"/api/lan/login", "/api/lan/pair"}
                and not (
                    request.method == "GET"
                    and (
                        path in {"/api/bootstrap", "/api/health", "/api/dashboard", "/api/macro", "/api/lan/session"}
                        or path.startswith("/api/stock/")
                        or path == "/api/market-flow"
                        or path.startswith("/api/market-flow/")
                    )
                )
            )
        ):
            return JSONResponse({"detail": "局域网看板为只读，管理操作请在主机上进行"}, status_code=403)
        if path.startswith("/api/"):
            if (
                not local_origin(request.headers.get("origin"), request.headers.get("host"))
                or request.headers.get("sec-fetch-site") == "cross-site"
            ):
                return JSONResponse({"detail": "只接受同源请求"}, status_code=403)
            cookie_val = request.cookies.get("signaldesk_session", "")
            # 已持有 Agent 作用域会话 Cookie 时，禁止借 /api/bootstrap 提权为浏览器管理会话
            if (
                not request.state.lan
                and path == "/api/bootstrap"
                and cookie_val
                and secrets.compare_digest(cookie_val, agent_token)
            ):
                return JSONResponse(
                    {"detail": "Agent 会话无权切换到本机管理会话，请使用 /api/agent/bootstrap"},
                    status_code=403,
                    headers={"Cache-Control": "no-store"},
                )
            public = (
                {"/api/health", "/api/lan/login", "/api/lan/pair"}
                if request.state.lan
                else {"/api/bootstrap", "/api/agent/bootstrap", "/api/health"}
            )
            if path not in public:
                if request.state.lan:
                    peer = request.client.host if request.client else ""
                    dev_id = lan_auth.verify_token(cookie_val, client_ip=peer)
                    if not dev_id:
                        return JSONResponse(
                            {"detail": "请输入本机配对码完成设备配对"},
                            status_code=401,
                            headers={"Cache-Control": "no-store"},
                        )
                    request.state.lan_device_id = dev_id
                elif secrets.compare_digest(cookie_val, token):
                    request.state.agent = False
                elif secrets.compare_digest(cookie_val, agent_token):
                    if not monitor.settings.agent_api.enabled:
                        return JSONResponse(
                            {"detail": "本机 Agent 接口已在设置中停用，当前会话已失效"},
                            status_code=403,
                            headers={"Cache-Control": "no-store"},
                        )
                    request.state.agent = True
                    if not _agent_route_allowed(request.method, path):
                        return JSONResponse(
                            {"detail": "本机 Agent 会话无权访问系统设置、凭据、局域网或自选持仓管理接口"},
                            status_code=403,
                            headers={"Cache-Control": "no-store"},
                        )
                else:
                    return JSONResponse(
                        {"detail": "请从本机看板或 /api/agent/bootstrap 建立会话"},
                        status_code=401,
                        headers={"Cache-Control": "no-store"},
                    )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        websocket_origin = f"ws://{request.headers['host']}"
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; connect-src 'self' {websocket_origin}; img-src 'self' data:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'"
        )
        if request.url.path.startswith("/api/") or request.url.path == CALLBACK:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        if request.url.path == "/api/credentials":
            return JSONResponse({"detail": "凭据格式不正确，请检查后重试。"}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(ValueError)
    async def value_error(request, exc):
        return JSONResponse({"detail": str(exc)[:300]}, status_code=400)

    @app.get("/api/health")
    async def health():
        return {"app": "SignalDesk", "version": __version__, "status": monitor.status, "lan": is_lan_enabled()}

    async def _handle_lan_pair(request: Request, value: LanLogin):
        if not request.state.lan:
            raise HTTPException(404, "请从局域网地址访问")
        peer = request.client.host if request.client else ""
        ua = request.headers.get("user-agent", "")
        raw_token, device, status_code, err = lan_auth.pair_with_code(
            value.code,
            client_ip=peer,
            user_agent=ua,
            device_name=value.device_name,
        )
        if not raw_token or device is None:
            raise HTTPException(status_code, err or "配对码不正确")
        response = JSONResponse({"ok": True, "device": device})
        response.set_cookie(
            "signaldesk_session",
            raw_token,
            max_age=DEVICE_TTL_SECONDS,
            path="/",
            httponly=True,
            samesite="strict",
        )
        return response

    @app.post("/api/lan/login")
    async def login(request: Request, value: LanLogin):
        return await _handle_lan_pair(request, value)

    @app.post("/api/lan/pair")
    async def pair_device(request: Request, value: LanLogin):
        return await _handle_lan_pair(request, value)

    @app.get("/api/lan/session")
    async def lan_session_info(request: Request):
        if not request.state.lan:
            return {"lan": False, "paired": True}
        dev_id = getattr(request.state, "lan_device_id", None)
        dev = next((d for d in lan_auth.list_devices() if d["id"] == dev_id), None)
        return {"lan": True, "paired": dev is not None, "device": dev}

    @app.get("/api/lan/status")
    async def lan_status():
        return lan_status_payload()

    @app.put("/api/lan/enabled")
    async def set_lan_enabled(value: LanEnabledRequest):
        nonlocal lan_runtime_override
        updated = monitor.settings.model_copy(deep=True)
        updated.lan.enabled = bool(value.enabled)
        if value.port is not None:
            updated.lan.port = value.port
        monitor.update_settings(updated)
        lan_runtime_override = bool(value.enabled)
        await sync_lan_listener()
        return lan_status_payload()

    @app.post("/api/lan/pair-code")
    async def create_lan_pair_code():
        if not is_lan_enabled():
            raise HTTPException(400, "请先启用局域网只读访问开关，再生成配对码")
        lan_auth.issue_pair_code()
        return lan_status_payload()

    @app.patch("/api/lan/devices/{device_id}")
    async def rename_lan_device(device_id: str, value: LanDeviceRenameRequest):
        device = lan_auth.rename_device(device_id, value.name)
        if device is None:
            raise HTTPException(404, "未找到该已配对设备")
        return {"device": device, "lan": lan_status_payload()}

    @app.delete("/api/lan/devices/{device_id}")
    async def revoke_lan_device(device_id: str):
        if not lan_auth.revoke_device(device_id):
            raise HTTPException(404, "未找到该已配对设备")
        return {"revoked": device_id, "lan": lan_status_payload()}

    @app.delete("/api/lan/devices")
    async def revoke_all_lan_devices():
        count = lan_auth.revoke_all()
        return {"revoked_count": count, "lan": lan_status_payload()}

    @app.get("/api/bootstrap")
    async def bootstrap(request: Request):
        payload = await monitor.snapshot()
        response = JSONResponse(_sanitize_json(_for_lan(payload) if request.state.lan else payload))
        if not request.state.lan:
            response.set_cookie("signaldesk_session", token, httponly=True, samesite="strict")
        return response

    @app.get("/api/agent/bootstrap")
    async def agent_bootstrap(request: Request):
        if request.state.lan:
            raise HTTPException(403, "本机 Agent 接口仅限 127.0.0.1 访问")
        if not monitor.settings.agent_api.enabled:
            raise HTTPException(403, "本机 Agent 接口已在设置中关闭")
        body = _sanitize_json(
            {
                "ok": True,
                "scope": "agent",
                "app": "SignalDesk",
                "version": __version__,
                "mode": monitor.settings.mode,
                "status": monitor.status,
                "permissions": {
                    "live_market_read": True,
                    "backtest_full": True,
                    "account_capital_exposed": False,
                    "settings_write": False,
                    "order_execution": False,
                },
                "endpoints": {
                    "dashboard": "/api/dashboard",
                    "macro": "/api/macro",
                    "stock": "/api/stock/{symbol}",
                    "live_eval": "/api/stock/{symbol}/live-eval",
                    "history_status": "/api/history/status",
                    "workbench": "/api/backtest/workbench",
                    "workbench_schema": "/api/backtest/workbench/schema",
                    "workbench_action": "/api/backtest/workbench/action",
                    "scripts": "/api/backtest/scripts",
                    "run_python": "/api/backtest/run-python",
                    "experiments": "/api/backtest/experiments",
                    "portfolios": "/api/strategy-portfolios",
                },
                "workbench_meta": monitor.workbench_meta(),
            }
        )
        response = JSONResponse(body)
        response.set_cookie("signaldesk_session", agent_token, httponly=True, samesite="strict")
        return response

    @app.get("/api/dashboard")
    async def dashboard(request: Request):
        payload = await monitor.snapshot()
        if request.state.lan:
            payload = _for_lan(payload)
        elif request.state.agent:
            payload = _for_agent(payload)
        return _sanitize_json(payload)

    @app.get("/api/macro")
    async def macro_regime(request: Request):
        payload = monitor.macro_regime()
        if request.state.agent:
            payload = _for_agent(payload)
        return _sanitize_json(payload)

    @app.get("/api/market-flow")
    async def market_flow_pool():
        mode, feed = monitor.settings.mode, monitor.feed
        data = await pool_flow(monitor.portfolio(), mode == "demo", getattr(feed, "market_flow", None))
        if mode != monitor.settings.mode or feed is not monitor.feed:
            raise HTTPException(409, "行情连接已变更")
        return _sanitize_json(data)

    @app.get("/api/market-flow/{symbol}")
    async def market_flow(symbol: str, minutes: int = 5, levels: int = 1, include_line: bool = True):
        if minutes not in (1, 5, 15) or levels not in (1, 5):
            raise HTTPException(400, "不支持的观察窗口或盘口档数")
        mode, feed = monitor.settings.mode, monitor.feed
        item = next((a for a in monitor.portfolio() if a.symbol == symbol.upper()), None)
        if not item:
            raise HTTPException(404, "标的不在当前看板")
        data = await stock_flow(item, mode == "demo", getattr(feed, "market_flow", None), minutes, levels, include_line)
        if mode != monitor.settings.mode or feed is not monitor.feed:
            raise HTTPException(409, "行情连接已变更")
        return _sanitize_json(data)

    @app.get("/api/stock/{symbol}")
    async def stock(request: Request, symbol: str, timeframe: str = "day", session: str = "regular"):
        if timeframe not in {"15m", "day"} or session not in {"regular", "pre", "post", "overnight"}:
            raise HTTPException(400, "不支持的周期或时段")
        normalized = Allocation(symbol=symbol).symbol
        payload = monitor.detail_for(normalized, timeframe, "regular" if timeframe == "day" else session)
        if request.state.lan:
            payload = _for_lan(payload)
        elif request.state.agent:
            payload = _for_agent(payload)
        return _sanitize_json(payload)

    @app.get("/api/stock/{symbol}/live-eval")
    async def stock_live_eval(request: Request, symbol: str):
        normalized = Allocation(symbol=symbol).symbol
        payload = monitor.live_evaluation_for(normalized)
        if request.state.lan:
            payload = {key: value for key, value in payload.items() if key != "verdict"}
        elif request.state.agent:
            payload = _for_agent(payload)
        return _sanitize_json(payload)

    @app.put("/api/allocations")
    async def allocation(value: Allocation):
        saved = monitor.save_allocation(value)
        if monitor.settings.mode == "demo" and saved.symbol in {
            d[0] for d in __import__("signaldesk.demo", fromlist=["DEMO_NAMES"]).DEMO_NAMES
        }:
            await asyncio.to_thread(monitor.rebuild, saved.symbol, True)
        monitor.last_probe = 0
        return saved.model_dump()

    @app.delete("/api/watchlist/{symbol}")
    async def remove_watch(symbol: str):
        normalized = Allocation(symbol=symbol).symbol
        stocks = monitor.portfolio()
        item = next((a for a in stocks if a.symbol == normalized), None)
        if item and item.broker_quantity > 0:
            raise ValueError("券商持仓不能从监控列表删除，可调整分类和提醒规则")
        if item and item.in_watchlist:
            raise ValueError("该股票来自账号自选股单，请在长桥 App 移出自选；或取消本地收藏")
        monitor.store.set(
            f"portfolio:{monitor.settings.mode}", [a.model_dump() for a in stocks if a.symbol != normalized]
        )
        return {"removed": normalized}

    @app.put("/api/favorites/{symbol}")
    async def favorite_stock(symbol: str, value: FavoriteRequest):
        normalized = Allocation(symbol=symbol).symbol
        saved = monitor.set_favorite(normalized, value.favorite)
        return {"symbol": normalized, "favorite": saved.favorite}

    @app.post("/api/watchlist/sync")
    async def sync_watchlist():
        return await monitor.sync_watchlist_now()

    @app.get("/api/settings")
    async def settings():
        return {
            "lan": lan_status_payload(),
            "settings": monitor.settings.model_dump(),
            "credentials": {service: monitor.vault.configured(service) for service in ("longport", "qq", "serverchan", "bark")},
            "broker_platform": monitor.vault.load("longport").get("platform", "longport"),
            "broker_auth": monitor.oauth.status(),
            "startup": startup.state(),
            "operators": [op.metadata() for op in REGISTRY.values()],
            "history_status": monitor.history_governance_status(),
            "strategies_directory": str(monitor.strategies_directory()),
            "default_strategies_directory": str(monitor.default_strategies_dir()),
        }

    @app.put("/api/settings")
    async def update_settings(value: Settings):
        nonlocal lan_runtime_override, settings_rebuild_task, agent_token
        if value.strategies_dir:
            from .security import resolve_strategies_directory

            try:
                target_sdir = resolve_strategies_directory(monitor.store.directory, value.strategies_dir)
                target_sdir.mkdir(parents=True, exist_ok=True)
            except (OSError, ValueError) as exc:
                raise HTTPException(400, f"策略目录无效或不可写入：{exc}") from exc
        prev = monitor.settings
        prev_lan_enabled = prev.lan.enabled
        prev_lan_port = prev.lan.port
        prev_agent_enabled = prev.agent_api.enabled
        core_rule_fields = (
            "trend_weight",
            "momentum_weight",
            "volume_weight",
            "strong_threshold",
            "weak_threshold",
        )
        rules_changed = any(getattr(prev.rules, f) != getattr(value.rules, f) for f in core_rule_fields)
        forecast_only_changed = (
            prev.rules.allow_unprofitable_growth_buy != value.rules.allow_unprofitable_growth_buy
        )
        mode_changed = prev.mode != value.mode

        monitor.update_settings(value)
        if prev_agent_enabled and not value.agent_api.enabled:
            # 停用本机 Agent 接口时立即轮换会话令牌，让存量 Agent Cookie 永久失效
            agent_token = session_token()
            monitor.workbench_latest = None
        if value.lan.enabled != prev_lan_enabled or value.lan.port != prev_lan_port:
            lan_runtime_override = bool(value.lan.enabled)
            await sync_lan_listener()

        if forecast_only_changed and not rules_changed and not mode_changed:
            monitor.invalidate_forecast_caches()
            return {"saved": True, "rebuilding": False}

        if not rules_changed and not mode_changed:
            return {"saved": True, "rebuilding": False}

        # 模式切换在后台运行态由后台异步加载本地缓存并交由 Monitor.run() 接管，避免 HTTP 保存请求阻塞几十秒。
        if mode_changed and background and not rules_changed:
            monitor.invalidate_forecast_caches(value.mode)
            if value.mode == "live":
                if settings_rebuild_task is not None and not settings_rebuild_task.done():
                    settings_rebuild_task.cancel()
                symbols = [item.symbol for item in monitor.portfolio("live")]

                async def _preload_live_in_background() -> None:
                    for sym in symbols:
                        if monitor.settings.mode != "live":
                            return
                        await asyncio.to_thread(monitor.rebuild, sym, True, False, "live")
                        monitor._seed_quote_from_frame(sym, "live")
                        await asyncio.sleep(0)
                    await asyncio.to_thread(monitor._load_cached_macro_benchmarks, "live")

                settings_rebuild_task = asyncio.create_task(_preload_live_in_background())
            return {"saved": True, "rebuilding": True}

        # 融合权重或强弱阈值变动：大自选池在后台异步刷新，避免前端保存按钮长时间转圈。
        items = monitor.portfolio()
        if background and len(items) > 12:
            if settings_rebuild_task is not None and not settings_rebuild_task.done():
                settings_rebuild_task.cancel()
            symbols = [item.symbol for item in items]
            target_mode = value.mode

            async def _rebuild_in_background() -> None:
                for sym in symbols:
                    if monitor.settings.mode != target_mode:
                        return
                    await asyncio.to_thread(monitor.rebuild, sym, True, False, target_mode)
                    await asyncio.sleep(0)

            settings_rebuild_task = asyncio.create_task(_rebuild_in_background())
            return {"saved": True, "rebuilding": True}

        for item in items:
            await asyncio.to_thread(monitor.rebuild, item.symbol, True)
        return {"saved": True, "rebuilding": False}

    @app.post("/api/credentials")
    async def credentials(value: Credentials):
        if value.service in monitor.notifications.mobile:
            import re

            secret = value.app_secret.strip()
            pattern = r"SCT[A-Za-z0-9_-]{5,250}" if value.service == "serverchan" else r"[A-Za-z0-9_-]{8,256}"
            if not re.fullmatch(pattern, secret):
                raise HTTPException(400, "密钥格式不正确，请仅填写 SendKey 或 Bark 设备密钥，不含网址。")
            monitor.vault.save(value.service, {"app_secret": secret})
            monitor.notifications.credentials_changed(value.service)
            return {"configured": True, "service": value.service}
        async with monitor.oauth.lock:
            old = monitor.vault.load(value.service)
            if old.get("method") == "oauth":
                old = {}
            updates = {k: v for k, v in value.model_dump().items() if k != "service" and v}
            merged = {**old, **updates}
            required = (
                {"app_key", "app_secret", "access_token"} if value.service == "longport" else {"app_secret"}
            )
            if not all(merged.get(k) for k in required):
                raise ValueError("凭据不完整，请在本机填写。")
            monitor.vault.save(value.service, merged)
            if value.service == "longport":
                monitor.oauth.pending, monitor.oauth.message = None, ""
        if value.service == "qq":
            monitor.notifications.credentials_changed("qq")
        elif monitor.settings.mode == "live":
            monitor.active_mode = None  # Use the saved gateway and credentials on the next connection.
        monitor.reconnect_at = 0
        return {"configured": True, "service": value.service}

    @app.post("/api/broker/oauth/start")
    async def start_oauth(request: Request):
        if request.url.hostname not in {"localhost", "127.0.0.1"}:
            raise HTTPException(400, "请从本机地址打开看板后授权。")
        redirect_uri = str(request.url.replace(path=CALLBACK, query=""))
        url, browser = await monitor.oauth.start(redirect_uri)
        response = JSONResponse({"url": url})
        response.set_cookie(
            "broker_login", browser, max_age=FLOW_SECONDS, path=CALLBACK, httponly=True, samesite="lax"
        )
        return response

    @app.get("/api/broker/oauth/status")
    async def oauth_status():
        return monitor.oauth.status()

    @app.get(CALLBACK)
    async def broker_callback(request: Request):
        query = request.query_params
        result = await monitor.oauth.finish(
            query.get("state", ""),
            request.cookies.get("broker_login", ""),
            query.get("code", ""),
            "error" in query,
        )
        if result == "success" and monitor.settings.mode == "live":
            monitor.active_mode = None
            monitor.reconnect_at = 0
        response = RedirectResponse(f"/?broker-result={result}", status_code=303)
        if result != "invalid":
            response.delete_cookie("broker_login", path=CALLBACK)
        return response

    @app.put("/api/startup")
    async def set_startup(value: StartupRequest):
        try:
            return startup.set_enabled(value.enabled)
        except OSError:
            raise HTTPException(400, "无法设置当前用户启动项，请检查系统权限") from None

    @app.post("/api/channels/{channel}/test")
    async def test_channel(channel: str):
        if channel not in monitor.notifications.channels:
            raise HTTPException(404, "未知通知渠道")
        envelope = NotificationEnvelope(
            event_id=str(uuid4()),
            symbol="TEST",
            timeframe="test",
            session="test",
            severity="info",
            title="SignalDesk 通知测试",
            message="本消息由你在本机点击测试发送，不包含持仓数据。",
            data_as_of=utcnow().isoformat(),
            source="test",
        )
        result = await monitor.notifications.test(channel, envelope)
        return {"status": result.status, "detail": result.detail}

    @app.get("/api/deliveries")
    async def deliveries():
        return monitor.store.deliveries()

    # ------------------------------------------------------------------
    # 阶段 3：策略与回测独立工作台 API（仅本机可用，LAN 只读自动返回 403）
    # ------------------------------------------------------------------
    @app.get("/api/backtest/strategies")
    async def backtest_strategies():
        return _sanitize_json(monitor.backtest_catalog())

    @app.get("/api/backtest/docs/python-guide")
    async def python_strategy_guide_doc():
        guide_path = Path(__file__).resolve().parent.parent / "docs" / "python-strategy-guide.md"
        if not guide_path.is_file():
            raise HTTPException(404, "未找到离线 Python 策略开发手册")
        return {
            "title": "SignalDesk Python 策略开发手册",
            "path": "docs/python-strategy-guide.md",
            "content": guide_path.read_text(encoding="utf-8"),
        }

    @app.get("/api/strategy-portfolios")
    async def list_strategy_portfolios():
        return _sanitize_json({"portfolios": monitor.strategy_portfolios()})

    @app.post("/api/strategy-portfolios")
    async def create_strategy_portfolio(portfolio: StrategyPortfolio):
        try:
            saved = monitor.save_strategy_portfolio(portfolio)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json({"ok": True, "portfolio": saved, "portfolios": monitor.strategy_portfolios()})

    @app.put("/api/strategy-portfolios/{portfolio_id}")
    async def update_strategy_portfolio(portfolio_id: str, portfolio: StrategyPortfolio):
        try:
            saved = monitor.save_strategy_portfolio(portfolio, portfolio_id=portfolio_id)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json({"ok": True, "portfolio": saved, "portfolios": monitor.strategy_portfolios()})

    @app.delete("/api/strategy-portfolios/{portfolio_id}")
    async def delete_strategy_portfolio(portfolio_id: str):
        if not monitor.delete_strategy_portfolio(portfolio_id):
            raise HTTPException(404, "未找到指定的模拟策略组合")
        return _sanitize_json({"ok": True, "portfolios": monitor.strategy_portfolios()})

    @app.post("/api/backtest")
    async def run_backtest_endpoint(payload: BacktestRequest):
        try:
            result = await monitor.run_backtest_job(payload)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json(result)

    @app.post("/api/backtest/compare")
    async def compare_backtest_endpoint(payload: BacktestCompareRequest):
        try:
            result = await monitor.compare_backtest_jobs(payload)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json(result)

    @app.post("/api/backtest/horizons")
    async def horizon_matrix_endpoint(payload: HorizonMatrixRequest):
        try:
            result = await monitor.run_horizon_matrix_job(payload)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json(result)

    @app.post("/api/backtest/factor-audit")
    async def factor_audit_endpoint(payload: FactorAuditRequest):
        try:
            result = await monitor.run_factor_audit_job(payload)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json(result)

    @app.post("/api/backtest/scripts/cached-lookup")
    async def lookup_python_script_cached_endpoint(payload: PythonStrategyRunRequest):
        settings, mode = monitor.settings, monitor.settings.mode
        generation = generation_for(monitor.store)
        if payload.script_file and not (payload.script_code or "").strip():
            try:
                payload = await asyncio.to_thread(monitor._freeze_request, payload)
            except (OSError, ValueError):
                return {"found": False}
        try:
            body = await _cached_script_response(monitor, payload)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        if (settings is not monitor.settings or mode != monitor.settings.mode
                or generation != generation_for(monitor.store)):
            return {"found": False}
        return Response(content=body, media_type="application/json")

    @app.get("/api/backtest/scripts")
    async def list_python_scripts_endpoint():
        return _sanitize_json(monitor.list_python_scripts())

    @app.get("/api/backtest/scripts/{filename}")
    async def read_python_script_endpoint(filename: str):
        try:
            return _sanitize_json(monitor.read_python_script(filename))
        except FileNotFoundError as error:
            raise HTTPException(404, str(error)) from None
        except ValueError as error:
            raise HTTPException(400, str(error)) from None

    @app.post("/api/backtest/scripts")
    async def save_python_script_endpoint(payload: PythonScriptSaveRequest):
        try:
            saved = monitor.save_python_script(payload)
        except FileExistsError as error:
            raise HTTPException(409, str(error)) from None
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json({"ok": True, "script": saved, "scripts": monitor.list_python_scripts()})

    @app.delete("/api/backtest/scripts/{filename}")
    async def delete_python_script_endpoint(filename: str):
        try:
            deleted = monitor.delete_python_script(filename)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        if not deleted:
            raise HTTPException(404, "未找到指定的本地策略脚本")
        return _sanitize_json({"ok": True, "scripts": monitor.list_python_scripts()})

    @app.post("/api/backtest/run-python")
    async def run_python_strategy_endpoint(payload: PythonStrategyRunRequest):
        try:
            result = await monitor.run_python_strategy_job(payload)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json(result)

    @app.post("/api/backtest/jobs/start")
    async def start_compute_job_endpoint(request: Request, payload: ComputeJobStartRequest):
        try:
            job = monitor.start_compute_job(payload)
            if not request.state.agent:
                with monitor.frame_lock:
                    monitor.script_jobs[job["job_id"]]["_restore"] = payload.payload
        except (ValueError, FileNotFoundError) as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json(job)

    @app.get("/api/backtest/jobs")
    async def list_compute_jobs_endpoint(kind: str | None = None, offset: int = 0, limit: int = 25):
        return _sanitize_json({"jobs": monitor.list_compute_jobs(kind=kind, offset=offset, limit=limit)})

    @app.get("/api/backtest/jobs/{job_id}")
    async def get_compute_job_endpoint(request: Request, job_id: str, restore: bool = False):
        job = monitor.get_compute_job(job_id, restore=restore and not request.state.agent)
        if job is None:
            raise HTTPException(404, "未找到对应的计算任务")
        return _sanitize_json(job)

    @app.delete("/api/backtest/jobs/{job_id}")
    async def delete_compute_job_endpoint(job_id: str):
        monitor.delete_compute_job(job_id)
        return _sanitize_json({"ok": True})

    @app.post("/api/backtest/run-python/start")
    async def start_python_strategy_job_endpoint(payload: PythonStrategyRunRequest):
        try:
            job = monitor.start_python_strategy_task(payload)
        except (ValueError, FileNotFoundError) as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json(job)

    @app.get("/api/backtest/run-python/jobs")
    async def list_python_strategy_jobs_endpoint():
        return _sanitize_json({"jobs": monitor.list_python_strategy_jobs()})

    @app.get("/api/backtest/run-python/jobs/{job_id}")
    async def get_python_strategy_job_endpoint(job_id: str):
        job = monitor.get_python_strategy_job(job_id)
        if job is None:
            raise HTTPException(404, "未找到对应的脚本回测任务")
        return _sanitize_json(job)

    @app.post("/api/backtest/check-causality")
    async def check_python_causality_endpoint(payload: PythonCausalityCheckRequest):
        try:
            result = await monitor.check_python_causality_job(payload)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json(result)

    @app.get("/api/backtest/experiments")
    async def list_experiments_endpoint():
        return _sanitize_json(monitor.list_experiments())

    @app.get("/api/backtest/experiments/{exp_id}/result")
    async def get_experiment_result_endpoint(exp_id: str):
        res = monitor.get_experiment_result(exp_id)
        if res is None:
            raise HTTPException(404, "未找到指定的实验记录")
        return _sanitize_json(res)

    @app.delete("/api/backtest/experiments/{exp_id}")
    async def delete_experiment_endpoint(exp_id: str):
        if not monitor.delete_experiment(exp_id):
            raise HTTPException(404, "未找到指定的实验记录")
        return _sanitize_json({"ok": True, **monitor.list_experiments()})

    @app.post("/api/backtest/experiments/compare")
    async def compare_experiments_endpoint(payload: ExperimentCompareRequest):
        try:
            result = monitor.compare_experiments_job(payload)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        return _sanitize_json(result)

    @app.get("/api/backtest/workbench")
    async def backtest_workbench_get(request_id: str | None = None):
        if request_id is not None:
            entry = monitor.workbench_archive.get(request_id)
            if not entry:
                raise HTTPException(404, "操作尚未完成或已移出最近记录")
            return _sanitize_json(entry[1])
        return _sanitize_json(monitor.backtest_workbench_state())

    @app.get("/api/backtest/workbench/schema")
    async def backtest_workbench_schema():
        return _sanitize_json(monitor.backtest_workbench_schema())

    @app.post("/api/backtest/workbench/action")
    async def backtest_workbench_action(payload: BacktestWorkbenchActionRequest):
        try:
            result = await monitor.execute_workbench_action(payload)
        except FileNotFoundError:
            raise HTTPException(400, "指定的策略脚本不存在") from None
        except WorkbenchConflict as error:
            raise HTTPException(409, str(error)) from None
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        _wake_all_sockets()
        return _sanitize_json(result)

    @app.post("/api/backtest/workbench/clear-log")
    async def backtest_workbench_clear_log():
        result = monitor.clear_backtest_workbench_log()
        _wake_all_sockets()
        return _sanitize_json(result)

    @app.get("/api/cache/backtest")
    async def backtest_cache_info():
        return _sanitize_json(monitor.backtest_cache_stats())

    @app.post("/api/cache/backtest/clear")
    async def clear_backtest_cache_endpoint():
        return _sanitize_json(monitor.clear_backtest_cache())

    # ------------------------------------------------------------------
    # 阶段 4：历史 K 线额度治理、查看热度上报与 T2/T3 按需加载（本机专用）
    # ------------------------------------------------------------------
    @app.get("/api/history/status")
    async def history_status_endpoint(request: Request):
        payload = monitor.history_governance_status()
        if request.state.agent:
            payload = _for_agent(payload)
        return _sanitize_json(payload)

    @app.post("/api/stock/{symbol}/view")
    async def record_stock_view_endpoint(symbol: str):
        try:
            return _sanitize_json(monitor.record_stock_view(symbol))
        except ValueError as error:
            raise HTTPException(400, str(error)) from None

    @app.post("/api/stock/{symbol}/history/load")
    async def load_stock_history_endpoint(symbol: str):
        try:
            return _sanitize_json(await monitor.load_stock_history_on_demand(symbol))
        except ValueError as error:
            raise HTTPException(400, str(error)) from None

    @app.websocket("/api/stream")
    async def stream(socket: WebSocket):
        scope = access_scope(socket)
        cookie_val = socket.cookies.get("signaldesk_session", "")
        lan_device_id: str | None = None
        if scope is None or not local_origin(
            socket.headers.get("origin"), socket.headers.get("host")
        ):
            await socket.close(code=1008)
            return
        if scope == "lan":
            peer = socket.client.host if socket.client else ""
            lan_device_id = lan_auth.verify_token(cookie_val, client_ip=peer)
            if not lan_device_id:
                await socket.close(code=1008)
                return
        elif not secrets.compare_digest(cookie_val, token):
            await socket.close(code=1008)
            return
        if app.state.shutting_down:
            await socket.close(code=1001)
            return
        await socket.accept()
        active_sockets.add(socket)
        wake_ev = asyncio.Event()
        socket_wake_events.add(wake_ev)
        last_digest = ""
        last_sent = 0.0

        async def wait_for_disconnect():
            # ASGI may not raise on send after the peer disappears. Read the disconnect
            # event so server shutdown need not wait for the next dashboard heartbeat.
            while True:
                if (await socket.receive())["type"] == "websocket.disconnect":
                    return

        disconnected = asyncio.create_task(wait_for_disconnect())
        try:
            while not app.state.shutting_down and not disconnected.done():
                wake_ev.clear()
                if scope == "lan" and (
                    not is_lan_enabled()
                    or not lan_device_id
                    or not lan_auth.is_device_active(lan_device_id)
                ):
                    await socket.close(code=1008)
                    return
                payload, digest = await stream_snapshot(scope)
                if app.state.shutting_down or disconnected.done():
                    break
                if wake_ev.is_set() or payload.get("mode") != monitor.settings.mode:
                    continue
                if scope == "lan" and (not is_lan_enabled() or not lan_auth.is_device_active(lan_device_id)):
                    await socket.close(code=1008)
                    return
                now_mono = time.monotonic()
                # 仅在业务数据变化或心跳超过20秒时推送，避免休市/静止时每2秒灌入数百KB重复JSON
                if digest != last_digest or (now_mono - last_sent) >= 20.0:
                    text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
                    await socket.send_text(text)
                    last_digest = digest
                    last_sent = now_mono
                wait_tasks = [
                    asyncio.create_task(shutdown_event.wait()),
                    asyncio.create_task(wake_ev.wait()),
                ]
                try:
                    await asyncio.wait(
                        [*wait_tasks, disconnected], timeout=2.0, return_when=asyncio.FIRST_COMPLETED
                    )
                finally:
                    for wt in wait_tasks:
                        if not wt.done():
                            wt.cancel()
                if shutdown_event.is_set():
                    break
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            return
        finally:
            socket_wake_events.discard(wake_ev)
            active_sockets.discard(socket)
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)

    frontend = Path(__file__).resolve().parent.parent / "frontend/dist"
    if (frontend / "assets").exists():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")

    # 网页标签图标静态白名单，避免浏览器请求 /favicon.* 被 SPA 兜底成 index.html
    icon_files = {
        "favicon.svg": "image/svg+xml",
        "favicon.ico": "image/x-icon",
        "apple-touch-icon.png": "image/png",
    }

    @app.get("/{path:path}")
    async def index(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "接口不存在")
        if path in icon_files:
            icon_path = frontend / path
            if not icon_path.exists():
                raise HTTPException(404, "图标资源不存在")
            return FileResponse(
                icon_path,
                media_type=icon_files[path],
                headers={"Cache-Control": "public, max-age=86400"},
            )
        if not (frontend / "index.html").exists():
            return JSONResponse({"detail": "请先在frontend运行npm ci和npm run build"}, status_code=503)
        return FileResponse(
            frontend / "index.html",
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    return app
