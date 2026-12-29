"""阶段 6（v1.6.0 / agent-api-1.0.0）本机 Agent 脱敏接口、权限隔离、回测零长桥与旧库兼容测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from signaldesk.app import create_app
from signaldesk.history_sources import HistoryBudgetManager
from signaldesk.models import HistorySettings, Settings
from signaldesk.storage import Store

_PRIVATE_KEYS = (
    "broker_quantity",
    "available_quantity",
    "long_quantity",
    "short_quantity",
    "cost_price",
    "weight_percent",
    "pnl_percent",
    "net_assets",
    "sleeve_weights",
)


def test_agent_bootstrap_scope_sanitizes_live_data_and_blocks_management_routes(tmp_path):
    app = create_app(tmp_path, background=False)
    with TestClient(app) as agent_client:
        # 1) 建立 agent 作用域会话
        boot = agent_client.get("/api/agent/bootstrap")
        assert boot.status_code == 200
        body = boot.json()
        assert body["ok"] is True
        assert body["scope"] == "agent"
        assert body["permissions"]["live_market_read"] is True
        assert body["permissions"]["backtest_full"] is True
        assert body["permissions"]["account_capital_exposed"] is False
        assert body["permissions"]["settings_write"] is False

        # 2) 允许读取脱敏实盘行情、宏观、个股详情、实时试算与历史治理状态
        dash_res = agent_client.get("/api/dashboard")
        assert dash_res.status_code == 200
        dash = dash_res.json()
        assert dash["stocks"]
        assert "channels" not in dash
        assert "analyses" not in dash
        assert "sleeve_weights" not in dash["summary"]
        for st in dash["stocks"]:
            assert st["quote"]["last"] is not None
            assert st["forecast"]["rating"]["code"] in {"strong_buy", "buy", "hold", "reduce", "sell"}
            assert st["wave_trend"]["available"] is True
            for key in _PRIVATE_KEYS:
                assert key not in st

        macro_res = agent_client.get("/api/macro")
        assert macro_res.status_code == 200 and macro_res.json()["available"] is True

        stock_res = agent_client.get("/api/stock/NVDA.US")
        assert stock_res.status_code == 200
        detail = stock_res.json()
        assert detail["rows"] and detail["summary"]["score"] is not None
        for key in _PRIVATE_KEYS:
            assert key not in detail["stock"]

        live_eval_res = agent_client.get("/api/stock/NVDA.US/live-eval")
        assert live_eval_res.status_code == 200

        hist_res = agent_client.get("/api/history/status")
        assert hist_res.status_code == 200

        # 3) 允许全量操控策略与回测接口
        assert agent_client.get("/api/backtest/strategies").status_code == 200
        assert agent_client.get("/api/backtest/workbench/schema").status_code == 200
        assert agent_client.get("/api/strategy-portfolios").status_code == 200
        act = agent_client.post(
            "/api/backtest/workbench/action",
            json={"action": "list_scripts", "actor": "AgentTest"},
        )
        assert act.status_code == 200 and act.json()["ok"] is True

        # 4) 硬性禁止访问系统设置、凭据、OAuth、局域网、开机自启、自选/持仓修改、通知与管理会话提权
        forbidden_calls = [
            ("GET", "/api/bootstrap", None),
            ("GET", "/api/settings", None),
            ("PUT", "/api/settings", {"mode": "demo"}),
            ("POST", "/api/credentials", {"service": "qq", "app_secret": "x"}),
            ("POST", "/api/broker/oauth/start", None),
            ("GET", "/api/broker/oauth/status", None),
            ("PUT", "/api/startup", {"enabled": False}),
            ("GET", "/api/lan/status", None),
            ("PUT", "/api/lan/enabled", {"enabled": True}),
            ("PUT", "/api/allocations", {"symbol": "ORCL.US", "watch_only": True}),
            ("DELETE", "/api/watchlist/NVDA.US", None),
            ("PUT", "/api/favorites/NVDA.US", {"favorite": True}),
            ("POST", "/api/watchlist/sync", None),
            ("POST", "/api/channels/qq/test", None),
            ("POST", "/api/channels/bark/test", None),
            ("POST", "/api/channels/serverchan/test", None),
            ("GET", "/api/deliveries", None),
        ]
        for method, path, payload in forbidden_calls:
            res = agent_client.request(method, path, json=payload)
            assert res.status_code == 403, f"Expected 403 for agent {method} {path}, got {res.status_code}"

        # 旧版 AI 复核路由已彻底移除
        assert agent_client.get("/api/analysis/preview/NVDA.US").status_code in {403, 404}
        assert agent_client.post("/api/analysis/NVDA.US", json={}).status_code in {403, 404}


def test_agent_api_disable_switch_immediately_revokes_session_and_blocks_lan(tmp_path):
    app = create_app(tmp_path, background=False, lan=True)
    # 两个独立 cookie 会话共用一次应用生命周期。
    with TestClient(app) as browser_client:
        agent_client = TestClient(app)
        assert browser_client.get("/api/bootstrap").status_code == 200
        assert agent_client.get("/api/agent/bootstrap").status_code == 200
        assert agent_client.get("/api/dashboard").status_code == 200

        # LAN 永远无法调用 /api/agent/bootstrap
        lan_headers = {"host": "192.168.1.20:8765"}
        assert browser_client.get("/api/agent/bootstrap", headers=lan_headers).status_code == 403

        # 在本机设置中关闭本机 Agent 接口
        settings = browser_client.get("/api/settings").json()["settings"]
        settings["agent_api"]["enabled"] = False
        assert browser_client.put("/api/settings", json=settings).status_code == 200

        # 存量 Agent 会话立即失效，且新 bootstrap 被拒绝
        assert agent_client.get("/api/dashboard").status_code in {401, 403}
        assert agent_client.get("/api/agent/bootstrap").status_code == 403


def test_legacy_sqlite_settings_upgrade_and_backtest_never_uses_longport(tmp_path):
    store = Store(tmp_path)
    legacy_payload = {
        "mode": "demo",
        "default_agent": "codex",
        "codex": {"enabled": True, "automatic": True, "daily_limit": 24, "cooldown_minutes": 30, "timeout_seconds": 600},
        "antigravity": {"enabled": True, "timeout_seconds": 600},
    }
    loaded = Settings.model_validate(legacy_payload)
    assert loaded.agent_api.enabled is True
    assert "codex" not in loaded.model_dump()
    assert "antigravity" not in loaded.model_dump()
    assert "default_agent" not in loaded.model_dump()

    mgr = HistoryBudgetManager(store)
    # 即使显式把 public_backtest_history 置 False，backtest-live 仍严禁使用长桥
    cfg = HistorySettings(public_backtest_history=False, public_fallback_enabled=True)
    assert mgr.provider_plan("AVGO.US", "backtest-live", cfg, longport_allowed=True, longport_available=True) == [
        "eastmoney",
        "tencent",
    ]
    store.close()
