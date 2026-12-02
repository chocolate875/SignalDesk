"""局域网只读看板热启停监听、短时效一次性配对与持久化可信设备管理。

设计原则：
1. 仅接受 RFC 1918 私有 IPv4 网段访问，严禁暴露账户数量、成本价、资产金额或管理写接口；
2. 采用类 OpenCode Pair 机制：本机生成 3 分钟有效的一次性 6 位配对短码（用完即焚 + 错误限流），
   配对后签发高熵随机长期设备令牌（Cookie HttpOnly; SameSite=Strict），后端仅持久化 SHA-256 哈希，
   跨重启自动记住已配对设备并支持按设备一键吊销；
3. 支持在设置页一键热启停局域网监听（无须命令行重启），同时保持 `--lan` CLI 向后兼容。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import socket
import threading
import time
from datetime import datetime, timezone
from ipaddress import IPv4Address, IPv4Network
from typing import Any
from uuid import uuid4

import uvicorn

LAN_NETWORKS = tuple(
    IPv4Network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)
PAIR_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
PAIR_CODE_LENGTH = 6
PAIR_TTL_SECONDS = 180
DEVICE_TTL_DAYS = 30
DEVICE_TTL_SECONDS = DEVICE_TTL_DAYS * 86400
MAX_FAILED_ATTEMPTS = 5
RATE_LIMIT_WINDOW_SECONDS = 300
LAST_SEEN_TOUCH_INTERVAL = 300.0
STORE_DEVICES_KEY = "lan_paired_devices_v1"


def is_lan_ip(value: str) -> bool:
    """判断给定字符串是否为 RFC 1918 私有 IPv4 地址。"""
    try:
        address = IPv4Address(value)
    except ValueError:
        return False
    return any(address in network for network in LAN_NETWORKS)


def discover_lan_ipv4_addresses() -> list[str]:
    """探测本机可用的私有 IPv4 局域网地址列表（主出口优先、自动去重）。"""
    found: list[str] = []

    def add_if_private(ip: str):
        ip = (ip or "").strip()
        if ip and is_lan_ip(ip) and ip not in found:
            found.append(ip)

    # 通过不真正发包的 UDP 路由探测确定默认局域网出口 IPv4
    for probe in ("192.0.2.1", "10.255.255.255", "192.168.1.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(0.15)
                sock.connect((probe, 80))
                add_if_private(sock.getsockname()[0])
        except OSError:
            continue

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add_if_private(info[4][0])
    except OSError:
        pass

    return found


def parse_device_name(user_agent: str) -> str:
    """根据 HTTP User-Agent 生成简洁可读的设备与浏览器名称。"""
    ua = (user_agent or "").strip()
    low = ua.lower()
    if not low:
        return "局域网设备"
    if "iphone" in low:
        device = "iPhone"
    elif "ipad" in low:
        device = "iPad"
    elif "android" in low:
        device = "Android 手机"
    elif "macintosh" in low or "mac os x" in low:
        device = "Mac"
    elif "windows" in low:
        device = "Windows 设备"
    elif "linux" in low:
        device = "Linux 设备"
    else:
        device = "移动/桌面浏览器"

    if "edg/" in low or "edga/" in low or "edgios/" in low:
        browser = "Edge"
    elif "crios/" in low or ("chrome/" in low and "edg/" not in low):
        browser = "Chrome"
    elif "firefox/" in low or "fxios/" in low:
        browser = "Firefox"
    elif "micromessenger" in low:
        browser = "微信内置浏览器"
    elif "safari/" in low:
        browser = "Safari"
    else:
        browser = ""

    return f"{device} · {browser}" if browser else device


def format_pair_code(raw: str) -> str:
    """将 6 位短码格式化为 `XXX-XXX` 便于手机核对输入。"""
    clean = normalize_pair_code(raw)
    if len(clean) == 6:
        return f"{clean[:3]}-{clean[3:]}"
    return clean


def normalize_pair_code(raw: str) -> str:
    """清理配对码中的横杠与空格并统一大写。"""
    return "".join(ch for ch in (raw or "").strip().upper() if ch.isalnum())


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _utc_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


class LanAuthManager:
    """管理局域网一次性配对码、错误限流与持久化可信设备令牌。"""

    def __init__(self, store, *, legacy_code: str = ""):
        self.store = store
        self.lock = threading.RLock()
        self.legacy_code = legacy_code
        self._pair_code: str = ""
        self._pair_expires_at: float = 0.0
        self._failed_by_ip: dict[str, list[float]] = {}
        self._devices: dict[str, dict[str, Any]] = {}
        self._by_hash: dict[str, str] = {}
        self._last_touch: dict[str, float] = {}
        self._load_devices()

    def _load_devices(self):
        saved = self.store.get(STORE_DEVICES_KEY, [])
        now = time.time()
        changed = False
        with self.lock:
            self._devices.clear()
            self._by_hash.clear()
            for item in saved if isinstance(saved, list) else []:
                if not isinstance(item, dict):
                    changed = True
                    continue
                dev_id = str(item.get("id") or "")
                token_hash = str(item.get("token_hash") or "")
                expires_at = float(item.get("expires_at") or 0)
                if not dev_id or not token_hash or expires_at <= now:
                    changed = True
                    continue
                self._devices[dev_id] = dict(item)
                self._by_hash[token_hash] = dev_id
        if changed:
            self._save_devices()

    def _save_devices(self):
        with self.lock:
            payload = sorted(
                self._devices.values(),
                key=lambda item: float(item.get("created_at") or 0),
                reverse=True,
            )
        self.store.set(STORE_DEVICES_KEY, payload)

    def _prune_expired(self, now: float | None = None):
        now = time.time() if now is None else now
        expired_ids = []
        with self.lock:
            for dev_id, item in list(self._devices.items()):
                if float(item.get("expires_at") or 0) <= now:
                    expired_ids.append(dev_id)
            for dev_id in expired_ids:
                removed = self._devices.pop(dev_id, None)
                if removed:
                    self._by_hash.pop(str(removed.get("token_hash") or ""), None)
                    self._last_touch.pop(dev_id, None)
        if expired_ids:
            self._save_devices()

    def issue_pair_code(self, ttl_seconds: int = PAIR_TTL_SECONDS) -> dict[str, Any]:
        """签发新的短时效一次性 6 位配对码（覆盖旧未核销码）。"""
        now = time.time()
        raw = "".join(secrets.choice(PAIR_ALPHABET) for _ in range(PAIR_CODE_LENGTH))
        with self.lock:
            self._pair_code = raw
            self._pair_expires_at = now + max(30, int(ttl_seconds))
            expires_at = self._pair_expires_at
        return {
            "code": raw,
            "formatted": format_pair_code(raw),
            "expires_at": _utc_iso(expires_at),
            "remaining_seconds": max(0, int(round(expires_at - now))),
        }

    def current_pair_code(self) -> dict[str, Any] | None:
        """返回当前仍在有效期内的配对码状态，过期自动清空。"""
        now = time.time()
        with self.lock:
            if not self._pair_code or self._pair_expires_at <= now:
                self._pair_code = ""
                self._pair_expires_at = 0.0
                return None
            return {
                "code": self._pair_code,
                "formatted": format_pair_code(self._pair_code),
                "expires_at": _utc_iso(self._pair_expires_at),
                "remaining_seconds": max(0, int(round(self._pair_expires_at - now))),
            }

    def _is_rate_limited(self, client_ip: str, now: float) -> bool:
        key = client_ip or "unknown"
        history = [t for t in self._failed_by_ip.get(key, []) if now - t < RATE_LIMIT_WINDOW_SECONDS]
        self._failed_by_ip[key] = history
        return len(history) >= MAX_FAILED_ATTEMPTS

    def _record_failure(self, client_ip: str, now: float):
        key = client_ip or "unknown"
        history = [t for t in self._failed_by_ip.get(key, []) if now - t < RATE_LIMIT_WINDOW_SECONDS]
        history.append(now)
        self._failed_by_ip[key] = history

    def _clear_failures(self, client_ip: str):
        self._failed_by_ip.pop(client_ip or "unknown", None)

    def pair_with_code(
        self,
        submitted_code: str,
        *,
        client_ip: str = "",
        user_agent: str = "",
        device_name: str = "",
    ) -> tuple[str | None, dict[str, Any] | None, int, str]:
        """核销一次性短配对码或兼容访问码，签发长期持久设备令牌。

        返回 (raw_token, device_public, status_code, error_message)。
        """
        now = time.time()
        candidate_raw = (submitted_code or "").strip()
        candidate_norm = normalize_pair_code(candidate_raw)
        with self.lock:
            if self._is_rate_limited(client_ip, now):
                return None, None, 429, "配对尝试次数过多，请 5 分钟后再试"

            matched_pair = (
                bool(self._pair_code)
                and self._pair_expires_at > now
                and bool(candidate_norm)
                and secrets.compare_digest(candidate_norm.encode("utf-8"), self._pair_code.encode("utf-8"))
            )
            matched_legacy = (
                not matched_pair
                and bool(self.legacy_code)
                and bool(candidate_raw)
                and secrets.compare_digest(candidate_raw.encode("utf-8"), self.legacy_code.encode("utf-8"))
            )

            if not (matched_pair or matched_legacy):
                self._record_failure(client_ip, now)
                if self._is_rate_limited(client_ip, now):
                    return None, None, 429, "配对尝试次数过多，请 5 分钟后再试"
                return None, None, 401, "配对码无效或已过期，请在本机重新生成"

            # 一次性短码成功核销后立即销毁
            if matched_pair:
                self._pair_code = ""
                self._pair_expires_at = 0.0
            self._clear_failures(client_ip)

            raw_token = secrets.token_urlsafe(32)
            token_hash = _hash_token(raw_token)
            dev_id = uuid4().hex[:12]
            clean_name = (device_name or "").strip()[:48] or parse_device_name(user_agent)
            record = {
                "id": dev_id,
                "name": clean_name,
                "token_hash": token_hash,
                "created_at": now,
                "last_seen_at": now,
                "expires_at": now + DEVICE_TTL_SECONDS,
                "last_ip": client_ip or "",
                "user_agent": (user_agent or "")[:160],
            }
            self._devices[dev_id] = record
            self._by_hash[token_hash] = dev_id
            self._last_touch[dev_id] = now

        self._save_devices()
        return raw_token, self._public_device(record), 200, ""

    def verify_token(self, raw_token: str, *, client_ip: str = "") -> str | None:
        """校验设备 Cookie 令牌是否有效；命中返回 device_id 并节流续期。"""
        if not raw_token:
            return None
        now = time.time()
        digest = _hash_token(raw_token)
        need_save = False
        with self.lock:
            dev_id = self._by_hash.get(digest)
            if not dev_id:
                return None
            record = self._devices.get(dev_id)
            if not record or float(record.get("expires_at") or 0) <= now:
                if record:
                    self._devices.pop(dev_id, None)
                    self._by_hash.pop(digest, None)
                    need_save = True
                dev_id = None
            elif not secrets.compare_digest(str(record.get("token_hash") or ""), digest):
                dev_id = None
            else:
                last_touch = self._last_touch.get(dev_id, 0.0)
                if now - last_touch >= LAST_SEEN_TOUCH_INTERVAL or (
                    client_ip and client_ip != record.get("last_ip")
                ):
                    record["last_seen_at"] = now
                    record["expires_at"] = now + DEVICE_TTL_SECONDS
                    if client_ip:
                        record["last_ip"] = client_ip
                    self._last_touch[dev_id] = now
                    need_save = True
        if need_save:
            self._save_devices()
        return dev_id

    def is_device_active(self, device_id: str) -> bool:
        """快速判断指定设备是否仍处于有效未吊销状态（供 WebSocket 推送周期复检）。"""
        if not device_id:
            return False
        now = time.time()
        with self.lock:
            record = self._devices.get(device_id)
            return bool(record and float(record.get("expires_at") or 0) > now)

    @staticmethod
    def _public_device(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["id"],
            "name": record["name"],
            "created_at": _utc_iso(float(record["created_at"])),
            "last_seen_at": _utc_iso(float(record["last_seen_at"])),
            "expires_at": _utc_iso(float(record["expires_at"])),
            "last_ip": record.get("last_ip") or "",
        }

    def list_devices(self) -> list[dict[str, Any]]:
        self._prune_expired()
        with self.lock:
            ordered = sorted(
                self._devices.values(),
                key=lambda item: float(item.get("last_seen_at") or 0),
                reverse=True,
            )
            return [self._public_device(item) for item in ordered]

    def rename_device(self, device_id: str, new_name: str) -> dict[str, Any] | None:
        clean = (new_name or "").strip()[:48]
        if not clean:
            raise ValueError("设备名称不能为空")
        with self.lock:
            record = self._devices.get(device_id)
            if not record:
                return None
            record["name"] = clean
            public = self._public_device(record)
        self._save_devices()
        return public

    def revoke_device(self, device_id: str) -> bool:
        with self.lock:
            record = self._devices.pop(device_id, None)
            if not record:
                return False
            self._by_hash.pop(str(record.get("token_hash") or ""), None)
            self._last_touch.pop(device_id, None)
        self._save_devices()
        return True

    def revoke_all(self) -> int:
        with self.lock:
            count = len(self._devices)
            self._devices.clear()
            self._by_hash.clear()
            self._last_touch.clear()
        if count:
            self._save_devices()
        return count


class LanListenerController:
    """在运行期热启停局域网只读 HTTP/WebSocket 监听套接字，无须重启主进程。"""

    def __init__(self, app, *, main_port: int, main_binds_all: bool = False):
        self.app = app
        self.main_port = int(main_port)
        self.main_binds_all = bool(main_binds_all)
        self._lock = asyncio.Lock()
        self._servers: list[tuple[uvicorn.Server, asyncio.Task]] = []
        self.active_port: int | None = main_port if main_binds_all else None
        self.bound_hosts: list[str] = ["0.0.0.0"] if main_binds_all else []
        self.error: str = ""

    def _silent_log_options(self) -> dict[str, Any]:
        import sys

        if sys.stdout is None or sys.stderr is None:
            return {
                "log_config": {
                    "version": 1,
                    "disable_existing_loggers": False,
                    "handlers": {"silent": {"class": "logging.NullHandler"}},
                    "loggers": {
                        name: {"handlers": ["silent"], "level": "WARNING", "propagate": False}
                        for name in ["uvicorn", "uvicorn.error", "uvicorn.access"]
                    },
                }
            }
        return {}

    async def start(self, preferred_port: int | None = None) -> dict[str, Any]:
        """启用局域网只读监听。"""
        async with self._lock:
            self.error = ""
            if self.main_binds_all:
                self.active_port = self.main_port
                self.bound_hosts = ["0.0.0.0"]
                return self.state()

            await self._stop_locked()
            ips = discover_lan_ipv4_addresses()
            if not ips:
                self.error = "未检测到可用的私有局域网 IPv4 网卡，请先连接同一 Wi-Fi / 路由器。"
                return self.state()

            # 优先尝试与主服务同端口在具体私有网卡上绑定；若系统独占则自动回退到指定或 +1 端口
            candidate_ports: list[int] = []
            if preferred_port is not None:
                candidate_ports.append(int(preferred_port))
            for p in (self.main_port, self.main_port + 1 if self.main_port < 65535 else 8766):
                if p not in candidate_ports:
                    candidate_ports.append(p)

            selected_sockets: list[tuple[str, socket.socket]] = []
            chosen_port: int | None = None
            last_err = ""

            for port in candidate_ports:
                sockets_for_port: list[tuple[str, socket.socket]] = []
                for ip in ips:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    option = socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR
                    sock.setsockopt(socket.SOL_SOCKET, option, 1)
                    try:
                        sock.bind((ip, port))
                        sock.listen(128)
                        sockets_for_port.append((ip, sock))
                    except OSError as exc:
                        last_err = str(exc)
                        sock.close()
                if sockets_for_port:
                    selected_sockets = sockets_for_port
                    chosen_port = port
                    break

            if not selected_sockets or chosen_port is None:
                self.error = f"局域网端口绑定失败：{last_err or '请检查防火墙或端口占用'}"
                return self.state()

            log_opts = self._silent_log_options()
            for ip, sock in selected_sockets:
                config = uvicorn.Config(
                    self.app,
                    host=ip,
                    port=chosen_port,
                    lifespan="off",
                    timeout_graceful_shutdown=1,
                    log_level="warning",
                    access_log=False,
                    proxy_headers=False,
                    **log_opts,
                )
                server = uvicorn.Server(config)
                server.install_signal_handlers = lambda: None
                task = asyncio.create_task(server.serve(sockets=[sock]))
                self._servers.append((server, task))

            self.active_port = chosen_port
            self.bound_hosts = [ip for ip, _ in selected_sockets]
            return self.state()

    async def stop(self) -> dict[str, Any]:
        """关闭动态局域网监听并释放端口。"""
        async with self._lock:
            await self._stop_locked()
            return self.state()

    async def _stop_locked(self):
        servers = list(self._servers)
        self._servers.clear()
        for server, _ in servers:
            server.should_exit = True
        if servers:
            async def _wait_one(task: asyncio.Task) -> None:
                try:
                    await asyncio.wait_for(task, timeout=1.5)
                except Exception:
                    task.cancel()
                    try:
                        await task
                    except BaseException:
                        pass

            await asyncio.gather(*(_wait_one(task) for _, task in servers), return_exceptions=True)
        if not self.main_binds_all:
            self.active_port = None
            self.bound_hosts = []
        self.error = ""

    def state(self) -> dict[str, Any]:
        ips = discover_lan_ipv4_addresses()
        port = self.active_port or self.main_port
        urls = [f"http://{ip}:{port}" for ip in (self.bound_hosts if (self.bound_hosts and self.bound_hosts != ["0.0.0.0"]) else ips)]
        return {
            "listening": self.main_binds_all or bool(self._servers),
            "main_binds_all": self.main_binds_all,
            "port": port,
            "ips": ips,
            "urls": urls,
            "error": self.error,
        }
