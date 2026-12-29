
import asyncio
import json
from urllib.parse import parse_qs

import pytest
from fastapi.testclient import TestClient

from signaldesk.app import create_app
from signaldesk.models import QQSettings, Settings, utcnow
from signaldesk.notifications import DeliveryResult, NotificationDispatcher
from signaldesk.storage import Store


@pytest.mark.asyncio
async def test_notification_pause_priority_batch_and_demo_boundary(tmp_path):
    class FakeVault:
        def configured(self, service):
            return True

    store = Store(tmp_path)
    dispatcher = NotificationDispatcher(
        store, FakeVault(), QQSettings(enabled=True, app_id="demo-app", target_openid="target")
    )
    sent = []

    async def sender(envelope):
        sent.append(envelope)
        return DeliveryResult("delivered", "mock receipt")

    dispatcher.qq.send = sender
    target = "demo-app:user:target"
    for index, severity in enumerate(["info", "info", "critical"]):
        payload = {
            "event_id": str(index),
            "symbol": "TEST.US",
            "timeframe": "15m",
            "session": "regular",
            "severity": severity,
            "title": "测试",
            "message": "synthetic",
            "score": 75,
            "data_as_of": utcnow().isoformat(),
            "source": "live",
        }
        store.enqueue(str(index), "qq", target, payload)
    dispatcher.delivery_enabled = False
    await dispatcher.tick()
    assert not sent
    dispatcher.delivery_enabled = True
    dispatcher.pause_ordinary = True
    await dispatcher.tick()
    assert len(sent) == 1 and sent[0].severity == "critical"
    dispatcher.pause_ordinary = False
    await dispatcher.tick()
    assert len(sent) == 2 and sent[1].symbol == "MULTI"
    assert all(d["status"] == "delivered" for d in store.deliveries())
    await dispatcher.close()
    store.close()


@pytest.mark.asyncio
async def test_notification_retry_is_bounded_and_survives_restart(tmp_path, monkeypatch):
    class FakeVault:
        def configured(self, service):
            return True

    clock = [1_000_000_000.0]
    monkeypatch.setattr("signaldesk.notifications.time.time", lambda: clock[0])
    store = Store(tmp_path)
    dispatcher = NotificationDispatcher(
        store, FakeVault(), QQSettings(enabled=True, app_id="test", target_openid="target")
    )
    calls = []

    async def limited(envelope):
        calls.append(envelope.event_id)
        return DeliveryResult("limited", "synthetic quota", True, 30)

    dispatcher.qq.send = limited
    store.enqueue("invalid", "qq", "test:user:target", {"severity": "critical"})
    store.enqueue(
        "retry",
        "qq",
        "test:user:target",
        {
            "event_id": "retry",
            "symbol": "TEST.US",
            "timeframe": "15m",
            "session": "regular",
            "severity": "critical",
            "title": "测试",
            "message": "合成",
            "data_as_of": utcnow().isoformat(),
        },
    )
    for _ in range(4):
        await dispatcher.tick()
        clock[0] += 60
    assert len(calls) == 3
    assert store.deliveries()[0]["status"] == "limited"
    assert store.deliveries()[1]["status"] == "cancelled"
    store.enqueue("obsolete", "unknown", "local", {})
    await dispatcher.close()
    store.close()
    store = Store(tmp_path)
    assert not store.due(clock[0])
    assert store.deliveries()[0]["status"] == "cancelled"
    store.close()


def test_legacy_settings_with_codex_and_antigravity_loads_cleanly(tmp_path):
    """验证旧版 SQLite 中残留 codex/antigravity/default_agent 字段可无损加载。"""
    store = Store(tmp_path)
    store.set(
        "settings",
        {
            "mode": "demo",
            "default_agent": "antigravity",
            "codex": {"enabled": True, "automatic": False, "daily_limit": 24, "cooldown_minutes": 30, "timeout_seconds": 600},
            "antigravity": {"enabled": True, "timeout_seconds": 600},
        },
    )
    loaded = Settings.model_validate(store.get("settings"))
    assert loaded.mode == "demo"
    assert loaded.agent_api.enabled is True
    assert not loaded.push.bark_enabled and not loaded.push.serverchan_enabled
    store.close()


def test_mobile_credentials_and_platform_receipts(tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("SIGNALDESK_VAULT_KEY", Fernet.generate_key().decode())
    sent = []
    code = 0

    class Connection:
        status = 200

        def __init__(self, host, timeout):
            self.host = host

        def connect(self):
            pass

        def request(self, method, path, body, headers):
            sent.append((self.host, path, body))

        def getresponse(self):
            return self

        def read(self, size):
            if code is None:
                raise TimeoutError("synthetic-sensitive-value")
            return json.dumps({"code": code, "message": "synthetic-sensitive-value"}).encode()

        def close(self):
            pass

    monkeypatch.setattr("signaldesk.notifications.HTTPSConnection", Connection)
    app = create_app(tmp_path, background=False)
    with TestClient(app) as client:
        client.get("/api/bootstrap")
        cfg = client.get("/api/settings").json()["settings"]
        cfg["push"].update(bark_enabled=True, serverchan_enabled=True)
        assert client.put("/api/settings", json=cfg).is_success
        for name, success in (("serverchan", 0), ("bark", 200)):
            url = f"/api/channels/{name}/test"
            assert client.post(url).json()["status"] == "blocked"
            secret = "SCT-test-only-12345"
            body = {"service": name, "app_secret": secret}
            invalid = client.post("/api/credentials", json={**body, "app_secret": [secret]})
            assert invalid.status_code == 422 and secret not in invalid.text
            assert client.post("/api/credentials", json={**body, "app_secret": "https://invalid"}).status_code == 400
            assert client.post("/api/credentials", json=body).is_success
            assert secret not in client.get("/api/settings").text
            code = success
            assert client.post(url).json()["status"] == "submitted"
            host, path, data = sent[-1]
            if name == "serverchan":
                assert (host, path) == ("sctapi.ftqq.com", f"/{secret}.send")
                assert "测试" in parse_qs(data)["title"][0]
            else:
                assert (host, path) == ("api.day.app", "/push")
                assert json.loads(data)["device_key"] == secret
            for code, expected in ((400, "blocked"), (None, "unknown")):
                response = client.post(url)
                assert response.json()["status"] == expected
                assert "synthetic-sensitive" not in response.text


async def test_push_filters_grouping_and_isolation(tmp_path, monkeypatch):
    from types import SimpleNamespace

    store = Store(tmp_path)
    vault = SimpleNamespace(configured=lambda _: True, load=lambda _: {"app_secret": "secret-key"})
    dispatch = NotificationDispatcher(store, vault, QQSettings())
    cfg = Settings(mode="live", desktop_notifications=False)
    cfg.push.bark_enabled = cfg.push.serverchan_enabled = True
    cfg.push.serverchan.detail = "private"
    cfg.push.bark.events.remove("price_target")
    messages = {"bark": [], "serverchan": []}
    for name, channel in dispatch.mobile.items():
        dispatch.credentials_changed(name)
        def send(secret, title, body, name=name):
            messages[name].append((title, body))
            return DeliveryResult("submitted", "ok")
        monkeypatch.setattr(channel, "_post", send)
    dispatch.configure(cfg)
    now = utcnow()
    clock = [now.timestamp()]
    monkeypatch.setattr("signaldesk.notifications.time.time", lambda: clock[0])

    def enqueue(i, **kwargs):
        event = dict(id=str(i), event_id=str(i), source="live", symbol="TEST.US", timeframe="day",
                     session="regular", severity="info", title="上穿", message="测试", data_as_of=now.isoformat())
        dispatch.enqueue({**event, **kwargs})

    enqueue(90, source="demo")
    enqueue(91, historical=True)
    for i in range(8):
        enqueue(i)
        enqueue(i)
    enqueue(8, kind="price_stop", severity="critical")
    enqueue(9, kind="price_target", severity="warning")
    assert len(store.deliveries()) == 19
    assert "secret-key" not in str(store.due(clock[0] + 60))
    clock[0] += 31
    await asyncio.gather(dispatch.tick(), dispatch.tick())
    assert len(messages["bark"]) == 9 and len(messages["serverchan"]) == 3
    assert "TEST.US" in str(messages["bark"]) and "TEST.US" not in str(messages["serverchan"])
    assert "上穿" not in str(messages["serverchan"])
    enqueue(10)
    dispatch.credentials_changed("bark")
    cfg.push.serverchan_enabled = False
    dispatch.configure(cfg)
    clock[0] += 40
    await dispatch.tick()
    assert all(x["status"] == "cancelled" for x in store.deliveries()[:2])
    await dispatch.close()
    store.close()
