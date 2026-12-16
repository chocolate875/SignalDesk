
import pytest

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
    await dispatcher.close()
    store.close()
    store = Store(tmp_path)
    assert not store.due(clock[0])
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
    store.close()
