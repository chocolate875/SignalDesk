from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from http.client import HTTPSConnection
from typing import Protocol
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx

from .models import NotificationEnvelope, PushSettings, QQSettings, Settings
from .security import Vault
from .storage import Store


@dataclass
class DeliveryResult:
    status: str
    detail: str
    retryable: bool = False
    retry_after: float = 0


class QQPlatformError(ValueError):
    def __init__(self, code: int, status: int):
        self.code, self.status = code, status
        super().__init__(f"QQ平台错误码 {code or status}")


class NotificationChannel(Protocol):
    async def send(self, envelope: NotificationEnvelope) -> DeliveryResult: ...
    async def health(self) -> dict: ...


def qq_text(event: NotificationEnvelope) -> str:
    if event.detail != "full":
        return "SignalDesk · " + "\n".join(notification_text(event))
    # Allowlisted fields only. Never append a raw portfolio object or arbitrary analysis context.
    source = "【测试】" if event.source == "test" else "【演示】" if event.source == "demo" else ""
    score = f"\n技术结构评分 {event.score:.1f}/100" if event.score is not None else ""
    evidence = "\n证据 " + "；".join(event.evidence[:3])[:240] if event.evidence else ""
    return (
        f"{source}SignalDesk · {event.title}\n{event.symbol} · {event.timeframe} · {event.session}"
        f"{score}\n{event.message[:350]}{evidence}\n数据时间 {event.data_as_of}\n事件 {event.event_id[:8]}\n仅监控提醒，未执行交易"
    )[:1500]


class QQOfficial:
    API = "https://api.bot.qq.com"

    def __init__(self, vault: Vault, settings: QQSettings, client: httpx.AsyncClient | None = None):
        self.vault, self.settings = vault, settings
        self.client = client
        self.access_token = ""
        self.expires_at = 0.0
        self._lock = asyncio.Lock()
        self.last_status = "disabled" if not settings.enabled else "unconfigured"
        self.last_detail = "QQ通道未启用" if not settings.enabled else "等待本机配置和平台授权"

    def configure(self, settings: QQSettings):
        if settings.app_id != self.settings.app_id:
            self.access_token, self.expires_at = "", 0
        self.settings = settings
        self.last_status = "ready" if self.ready() else "disabled" if not settings.enabled else "unconfigured"
        self.last_detail = (
            "已配置，等待平台投递验证"
            if self.ready()
            else "QQ通道未启用"
            if not settings.enabled
            else "等待本机配置与授权"
        )

    def ready(self):
        return bool(
            self.settings.enabled
            and self.settings.app_id
            and self.settings.target_openid
            and self.vault.configured("qq")
        )

    def receipt(self, result: DeliveryResult) -> DeliveryResult:
        self.last_status, self.last_detail = result.status, result.detail
        return result

    async def _token(self, force=False) -> str:
        async with self._lock:
            if not force and self.access_token and time.monotonic() < self.expires_at - 50:
                return self.access_token
            # 仅首次投递加载证书。复用令牌锁，避免并发重复初始化或阻塞看板。
            if self.client is None:
                self.client = await asyncio.to_thread(httpx.AsyncClient, timeout=12, trust_env=False)
            credentials = self.vault.load("qq")
            response = await self.client.post(
                f"{self.API}/app/getAppAccessToken",
                json={"appId": self.settings.app_id, "clientSecret": credentials.get("app_secret", "")},
            )
            payload = response.json()
            if (
                response.is_error
                or payload.get("code", 0) not in [0, None]
                or not payload.get("access_token")
            ):
                raise QQPlatformError(int(payload.get("code", 0) or 0), response.status_code)
            self.access_token = payload["access_token"]
            self.expires_at = time.monotonic() + max(0, float(payload.get("expires_in", 0)))
            return self.access_token

    async def send(self, envelope: NotificationEnvelope) -> DeliveryResult:
        if not self.ready():
            return self.receipt(DeliveryResult("blocked", "QQ未配置完整或未启用"))
        # An OpenID belongs to this AppID; it must never be treated as a raw QQ numeric UIN.
        from urllib.parse import quote

        target = quote(self.settings.target_openid, safe="")
        kind = "users" if self.settings.target_kind == "user" else "groups"
        try:
            for attempt in range(2):
                token = await self._token(force=attempt == 1)
                response = await self.client.post(
                    f"{self.API}/v2/{kind}/{target}/messages",
                    headers={"Authorization": f"QQBot {token}", "X-Union-Appid": self.settings.app_id},
                    json={"content": qq_text(envelope), "msg_type": 0},
                )
                payload = response.json()
                code = int(payload.get("err_code", payload.get("code", 0)) or 0)
                if (response.status_code == 401 or code in {11241, 11243}) and attempt == 0:
                    continue
                if code in {11253, 304064, 40034105, 40034101, 40054003}:
                    result = DeliveryResult("blocked", f"QQ待授权/目标不可用，平台错误码 {code}")
                elif response.status_code == 429 or code in {40034100, 100001, 1100100}:
                    try:
                        retry_after = min(3600, max(5, float(response.headers.get("Retry-After", 30))))
                    except ValueError:
                        retry_after = 30
                    result = DeliveryResult("limited", f"QQ平台限流，错误码 {code or 429}", True, retry_after)
                elif response.is_success and code == 0 and payload.get("id"):
                    result = DeliveryResult("delivered", f"平台已接收，消息ID {str(payload['id'])[:48]}")
                elif response.status_code >= 500 or code in {50055001, 50055006}:
                    result = DeliveryResult(
                        "failed", f"QQ暂时不可用，错误码 {code or response.status_code}", True, 10
                    )
                else:
                    result = DeliveryResult(
                        "blocked", f"QQ发送未成功，平台错误码 {code or response.status_code}"
                    )
                return self.receipt(result)
        except QQPlatformError as error:
            if error.status == 429 or error.code == 100001:
                return self.receipt(DeliveryResult("limited", "QQ凭据请求限流，请稍后重试", True, 30))
            if error.status >= 500:
                return self.receipt(DeliveryResult("failed", "QQ凭据服务暂时不可用", True, 10))
            return self.receipt(
                DeliveryResult("blocked", f"QQ凭据验证失败，错误码 {error.code or error.status}")
            )
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return self.receipt(DeliveryResult("failed", "QQ连接失败", True, 10))
        except (httpx.ReadTimeout, httpx.WriteTimeout, httpx.RemoteProtocolError):
            return self.receipt(DeliveryResult("unknown", "QQ请求结果未知，请核对接收端后重试"))
        except (ValueError, KeyError):
            return self.receipt(DeliveryResult("blocked", "QQ认证或响应格式异常，请检查本机凭据与平台权限"))
        return self.receipt(DeliveryResult("blocked", "QQ认证失败"))

    async def health(self) -> dict:
        return {
            "configured": self.ready(),
            "status": self.last_status,
            "detail": self.last_detail,
            "target_kind": self.settings.target_kind,
        }


class DesktopChannel:
    def __init__(self):
        self.sender = None

    async def send(self, envelope: NotificationEnvelope) -> DeliveryResult:
        if self.sender is None:
            return DeliveryResult("unavailable", "托盘未运行，提醒已保留在本机看板")
        try:
            title, body = notification_text(envelope)
            await asyncio.to_thread(self.sender, body[:240], title)
            return DeliveryResult("submitted", "已提交Windows本地通知；是否显示由系统通知设置决定")
        except Exception:
            return DeliveryResult("failed", "系统通知不可用，提醒已保留在看板")

    async def health(self):
        return {"status": "ready" if self.sender else "unavailable", "configured": self.sender is not None}


def notification_text(event: NotificationEnvelope) -> tuple[str, str]:
    prefix = "【测试】" if event.source == "test" else ""
    if event.detail == "private":
        return prefix + "SignalDesk", "有新的待查看事项，请打开本机看板。"
    title = prefix + event.title
    if event.detail == "brief":
        summary = event.message if event.symbol == "MULTI" else event.symbol
        return title, f"{summary} · {event.data_as_of}"
    score = f" · 评分 {event.score:.1f}" if event.score is not None else ""
    evidence = " · ".join(event.evidence[:3])[:240]
    return title, f"{event.symbol}{score}\n{event.message[:350]}\n{evidence}\n{event.data_as_of}"


class MobileChannel:
    """Fixed HTTPS endpoints. Never log the SendKey path or echo provider responses."""

    def __init__(self, name: str, vault: Vault):
        self.name, self.vault = name, vault
        self.enabled = False
        self.receipt: DeliveryResult | None = None

    def ready(self):
        return self.enabled and self.vault.configured(self.name)

    async def health(self):
        ready = self.ready()
        if not ready:
            return dict(configured=False, status="unconfigured" if self.enabled else "disabled",
                        detail="请在本机填写密钥" if self.enabled else "未启用")
        last = self.receipt or DeliveryResult("ready", "已配置，等待测试")
        return dict(configured=True, status=last.status, detail=last.detail)

    def _post(self, secret, title, body):
        # Keep credentials out of HTTP request logs and never follow redirects.
        if self.name == "serverchan":
            host, path = "sctapi.ftqq.com", f"/{secret}.send"
            payload = urlencode({"title": title[:32], "desp": body})
            mime = "application/x-www-form-urlencoded"
        else:
            host, path = "api.day.app", "/push"
            payload = json.dumps({"device_key": secret, "title": title, "body": body, "group": "SignalDesk"})
            mime = "application/json"
        conn = HTTPSConnection(host, timeout=8)
        try:
            try:
                conn.connect()
            except OSError:
                return DeliveryResult("failed", "连接失败，稍后重试", True, 10)
            conn.request("POST", path, payload, {"Content-Type": mime})
            response = conn.getresponse()
            if response.status == 429:
                return DeliveryResult("limited", "平台限流，请稍后重试", True, 30)
            if 500 <= response.status < 600:
                return DeliveryResult("failed", "平台暂不可用", True, 30)
            if not 200 <= response.status < 300:
                return DeliveryResult("blocked", f"平台拒绝请求（HTTP {response.status}），请检查密钥或额度")
            result = json.loads(response.read(65536))
            code = result.get("code")
            if type(code) is not int:
                return DeliveryResult("unknown", "平台回执不完整，请核对设备")
            if code != (0 if self.name == "serverchan" else 200):
                return DeliveryResult("blocked", f"平台未受理（{code}），请检查密钥或额度")
            return DeliveryResult("submitted", "平台已受理，请在接收设备确认")
        finally:
            conn.close()

    async def send(self, envelope):
        if not self.ready():
            return DeliveryResult("blocked", "未启用或未配置密钥")
        try:
            secret = self.vault.load(self.name)["app_secret"]
        except Exception:
            return DeliveryResult("blocked", "无法读取本机凭据，请重新设置")
        try:
            result = await asyncio.to_thread(self._post, secret, *notification_text(envelope))
        except Exception:
            result = DeliveryResult("unknown", "发送结果未知，请先核对设备，未自动重发")
        self.receipt = result
        return result


def category(event: NotificationEnvelope):
    if event.kind in {"price_stop", "price_target", "closing_digest"}:
        return event.kind
    # v1.7.7 outbox entries have no kind.
    if event.timeframe == "quote":
        return "price_stop" if event.severity == "critical" else "price_target"
    return "closing_digest" if event.symbol.startswith("PORTFOLIO") else "technical"


class NotificationDispatcher:
    def __init__(self, store: Store, vault: Vault, settings: QQSettings):
        self.store = store
        self.qq = QQOfficial(vault, settings)
        self.desktop = DesktopChannel()
        self.mobile = {name: MobileChannel(name, vault) for name in ("serverchan", "bark")}
        self.channels = {"desktop": self.desktop, "qq": self.qq, **self.mobile}
        self.options = PushSettings()
        self.desktop_enabled = True
        self.delivery_enabled = True
        self.pause_ordinary = False
        self._busy = set()

    def configure(self, settings: Settings):
        old_qq = self.qq.settings
        if (old_qq.app_id, old_qq.target_kind, old_qq.target_openid) != (
            settings.qq.app_id, settings.qq.target_kind, settings.qq.target_openid
        ):
            self.store.cancel_notifications("qq")
        self.delivery_enabled = settings.mode == "live"
        self.pause_ordinary = settings.pause_ordinary
        self.desktop_enabled = settings.desktop_notifications
        self.options = settings.push
        self.qq.configure(settings.qq)
        for name, channel in self.mobile.items():
            channel.enabled = getattr(self.options, name + "_enabled")
        for name in self.channels:
            if not self.target(name):
                self.store.cancel_notifications(name)

    def target(self, name):
        if name == "desktop":
            return "local" if self.desktop_enabled else None
        if name == "qq" and self.qq.ready():
            q = self.qq.settings
            return f"{q.app_id}:{q.target_kind}:{q.target_openid}"
        if name in self.mobile and self.mobile[name].ready():
            return self.store.get(f"push_target:{name}")

    def credentials_changed(self, name):
        self.store.cancel_notifications(name)
        if name == "qq":
            self.qq.access_token, self.qq.expires_at = "", 0
        else:
            self.store.set(f"push_target:{name}", str(uuid4()))
            self.mobile[name].receipt = None

    def enqueue(self, event: dict):
        if not self.delivery_enabled or event.get("source") != "live" or event.get("historical"):
            return
        envelope = NotificationEnvelope(
            **{k: v for k, v in event.items() if k in NotificationEnvelope.model_fields}
        )
        for name in self.channels:
            options = getattr(self.options, name)
            target = self.target(name)
            if target and category(envelope) in options.events:
                batch = envelope.severity == "info" and category(envelope) == "technical" and options.merge
                self.store.enqueue(event["id"], name, target, envelope.model_dump(),
                                   time.time() + 30 if batch else 0)

    async def test(self, name, envelope):
        if name not in self.channels or not self.target(name):
            return DeliveryResult("blocked", "请先启用该渠道并完成配置")
        return await self.channels[name].send(
            envelope.model_copy(update={"detail": getattr(self.options, name).detail})
        )

    async def _drain(self, name):
        if name in self._busy or not self.delivery_enabled:
            return
        self._busy.add(name)
        try:
            groups = {}
            for item in self.store.due(time.time(), self.pause_ordinary, name):
                try:
                    envelope = NotificationEnvelope.model_validate_json(item["payload"])
                    age = (datetime.now(timezone.utc) - datetime.fromisoformat(envelope.data_as_of)).total_seconds()
                except (ValueError, TypeError):
                    self.store.delivery(item["id"], "cancelled", "提醒内容或时间无效", item["attempts"])
                    continue
                if age > (86400 if envelope.severity == "critical" else 3600):
                    self.store.delivery(item["id"], "expired", "历史提醒已过期", item["attempts"])
                    continue
                merge = (getattr(self.options, name).merge and envelope.severity == "info"
                         and category(envelope) == "technical")
                key = (item["target"], "ordinary" if merge else item["id"])
                groups.setdefault(key, []).append((item, envelope))
            for group in groups.values():
                await self._send_group(name, group)
        finally:
            self._busy.discard(name)

    async def _send_group(self, name, group):
        item, envelope = group[0]
        options = getattr(self.options, name)
        if (not self.delivery_enabled or item["target"] != self.target(name)
                or category(envelope) not in options.events
                or self.pause_ordinary and envelope.severity != "critical"):
            for entry, _ in group:
                self.store.delivery(entry["id"], "cancelled", "设置或目标已变更", entry["attempts"])
            return
        if len(group) > 1:
            envelope = envelope.model_copy(update={
                "event_id": str(uuid5(NAMESPACE_URL, ":".join(e.event_id for _, e in group))),
                "symbol": "MULTI",
                "title": f"{len(group)}项普通技术信号汇总",
                "message": "；".join(f"{e.symbol} {e.title}" for _, e in group)[:350],
                "score": None, "evidence": [],
            })
        envelope = envelope.model_copy(update={"detail": options.detail})
        for entry, _ in group:
            self.store.delivery(entry["id"], "sending", "发送中", entry["attempts"] + 1)
        try:
            result = await self.channels[name].send(envelope)
        except Exception:
            result = DeliveryResult("unknown", "投递结果未知，请核对接收端")
        for entry, _ in group:
            attempts = entry["attempts"] + 1
            retry = result.retryable and attempts < 3 and self.target(name) == entry["target"]
            self.store.delivery(entry["id"], "pending" if retry else result.status, result.detail,
                                attempts, time.time() + max(result.retry_after, 2**attempts))

    async def tick(self):
        await asyncio.gather(*(self._drain(name) for name in self.channels))

    async def run(self):
        async def worker(name):
            while True:
                try:
                    await self._drain(name)
                except Exception:
                    pass  # A broken channel must not stop other deliveries.
                await asyncio.sleep(1)
        await asyncio.gather(*(worker(name) for name in self.channels))

    async def close(self):
        if self.qq.client is not None:
            await self.qq.client.aclose()
