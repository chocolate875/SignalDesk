import pytest
from fastapi.testclient import TestClient

from signaldesk.app import create_app


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    app = create_app(tmp_path_factory.mktemp("api"), background=False)
    with TestClient(app) as value:
        yield value


def test_api_local_session_and_cross_origin_boundary(client):
    assert client.get("/api/health").json()["app"] == "SignalDesk"
    assert client.get("/api/settings").status_code == 401
    response = client.get("/api/bootstrap")
    assert response.status_code == 200 and response.json()["mode"] == "demo"
    assert {s["market"]["code"] for s in response.json()["stocks"]} == {"US", "HK", "CN"}
    assert client.get("/api/settings").status_code == 200
    assert client.get("/api/dashboard", headers={"Origin": "https://evil.invalid"}).status_code == 403
    assert client.get("/api/bootstrap", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_detail_and_send_preview_do_not_expose_account_fields(client):
    client.get("/api/bootstrap")
    detail = client.get("/api/stock/NVDA.US?timeframe=15m&session=regular").json()
    assert detail["rows"] and detail["summary"]["score"] is not None
    preview = client.get("/api/analysis/preview/NVDA.US").json()
    assert preview["source"] == "demo"
    assert "broker_quantity" not in str(preview) and "cost_price" not in str(preview)
    assert client.get("/api/stock/NVDA.US?timeframe=1s").status_code == 400
    assert client.post("/api/orders", json={}).status_code in [404, 405]


def test_multi_market_detail_and_manual_watch(client):
    client.get("/api/bootstrap")
    for symbol, currency in (("00700.HK", "HKD"), ("600519.SH", "CNY"), ("000001.SZ", "CNY")):
        detail = client.get(f"/api/stock/{symbol}").json()
        stock = detail["stock"]
        assert stock["currency"] == currency and detail["summary"]["valid"] and detail["rows"]
        assert stock["wave_trend"]["available"]
        assert stock["academic_factors"]["beta_spy"] is None
        assert stock["forecast"]["risk_budget"]["macro_red_count"] is None
        assert stock["research"]["yield_gap_pp"] is None
    added = client.put("/api/allocations", json={"symbol": "00941.hk", "watch_only": True})
    assert added.status_code == 200 and added.json()["symbol"] == "00941.HK"
    assert client.put("/api/favorites/00941.HK", json={"favorite": True}).json()["symbol"] == "00941.HK"
    assert client.delete("/api/watchlist/00941.HK").status_code == 200
    assert client.put("/api/allocations", json={"symbol": "000001"}).status_code == 422


def test_weights_invalid_and_oversubscribed_allocation_rejected(client):
    client.get("/api/bootstrap")
    settings = client.get("/api/settings").json()["settings"]
    settings["rules"]["trend_weight"] = 0.9
    assert client.put("/api/settings", json=settings).status_code == 422
    result = client.put(
        "/api/allocations", json={"symbol": "NVDA.US", "long_quantity": 999999, "short_quantity": 0}
    )
    assert result.status_code == 400
    assert client.get("/api/settings").json()["credentials"] == {"longport": False, "qq": False}


def test_default_daily_view_quote_and_codex_share_the_same_close(client):
    dashboard = client.get("/api/bootstrap").json()
    detail = client.get("/api/stock/NVDA.US").json()
    current, previous = detail["rows"][-1], detail["rows"][-2]
    stock = detail["stock"]
    assert len(detail["rows"]) > 750 and detail["timeframe"] == "day"
    assert stock["quote"]["last"] == stock["long_plan"]["close"] == current["close"]
    assert stock["quote"]["prev_close"] == previous["close"]
    assert stock["quote"]["timestamp"] == detail["summary"]["as_of"]
    preview = client.get("/api/analysis/preview/NVDA.US").json()
    assert preview["investment_horizon"] == "long"
    assert preview["technical"]["day:regular"]["as_of"] == detail["summary"]["as_of"]
    assert preview["research"]["curve"]["as_of"] == dashboard["curve"]["as_of"]
    assert dashboard["gold"]["available"] is True and dashboard["gold"]["price"] > 0
    assert preview["research"]["gold"]["available"] is True
    assert preview["research"]["gold"]["price"] == dashboard["gold"]["price"]
    assert all(event["sleeve"] == "long" for event in dashboard["events"])


def test_favorites_toggle_and_watchlist_sync_endpoints(client):
    dashboard = client.get("/api/bootstrap").json()
    assert len(dashboard["watchlist_groups"]) >= 1
    assert all("verdict" in stock and "action" in stock["verdict"] for stock in dashboard["stocks"])

    fav = client.put("/api/favorites/MSFT.US", json={"favorite": True})
    assert fav.status_code == 200 and fav.json() == {"symbol": "MSFT.US", "favorite": True}
    msft = next(s for s in client.get("/api/dashboard").json()["stocks"] if s["symbol"] == "MSFT.US")
    assert msft["favorite"] is True

    # Updating plan without specifying favorite preserves favorite=True.
    saved = client.put(
        "/api/allocations",
        json={
            "symbol": "MSFT.US",
            "name": "微软",
            "long_quantity": 12,
            "short_quantity": 0,
            "long_stop_price": 390,
            "long_target_price": 470,
        },
    )
    assert saved.status_code == 200 and saved.json()["favorite"] is True

    unfav = client.put("/api/favorites/MSFT.US", json={"favorite": False})
    assert unfav.status_code == 200 and unfav.json()["favorite"] is False

    sync_res = client.post("/api/watchlist/sync")
    assert sync_res.status_code == 200 and sync_res.json()["ok"] is True
    assert sync_res.json()["groups_count"] >= 1

    # Broker watchlist stock cannot be deleted locally, whereas manual local watch stock can.
    assert client.delete("/api/watchlist/META.US").status_code == 400
    assert (
        client.put(
            "/api/allocations",
            json={"symbol": "ORCL.US", "name": "甲骨文", "watch_only": True},
        ).status_code
        == 200
    )
    assert client.delete("/api/watchlist/ORCL.US").status_code == 200


def test_forecast_levels_rating_and_safe_snapshot_privacy(client):
    dashboard = client.get("/api/bootstrap").json()
    summary = dashboard["summary"]
    assert {"buy_rated", "hold_rated", "sell_rated"}.issubset(summary)
    assert (
        summary["buy_rated"] + summary["hold_rated"] + summary["sell_rated"]
        <= summary["count"]
    )

    for stock in dashboard["stocks"]:
        fc = stock["forecast"]
        lv = fc["levels"]
        rt = fc["rating"]
        assert lv["available"] is True and rt["available"] is True
        close = stock["long_plan"]["close"]
        assert (
            0
            < lv["stop_loss"]
            < lv["buy_low"]
            < lv["buy_high"]
            <= close
            < lv["sell_low"]
            < lv["sell_high"]
        )
        assert rt["code"] in {"strong_buy", "buy", "hold", "reduce", "sell"}
        wt = stock["wave_trend"]
        assert wt["available"] is True
        assert wt["trend"]["direction"] in {"uptrend", "downtrend", "sideways"}
        assert wt["trend"]["channel"]["available"] is True

    preview = client.get("/api/analysis/preview/NVDA.US").json()
    assert "forecast" in preview
    assert "wave_trend" in preview and preview["wave_trend"]["available"] is True
    assert preview["forecast"]["rating"]["code"] in {"strong_buy", "buy", "hold", "reduce", "sell"}
    assert "broker_quantity" not in str(preview)
    assert "cost_price" not in str(preview)
    assert "net_assets" not in str(preview)


def test_favicon_routes_return_icon_media_types(client):
    """验证网页图标路由返回真实图标类型，不会被 SPA 兜底成 text/html。"""
    expected = {
        "/favicon.svg": "image/svg+xml",
        "/favicon.ico": "image/x-icon",
        "/apple-touch-icon.png": "image/png",
    }
    for path, mime in expected.items():
        res = client.get(path)
        assert res.status_code == 200, f"{path} 返回了非 200 状态码：{res.status_code}"
        assert res.headers["content-type"].startswith(mime)
        assert len(res.content) > 64


def test_put_settings_skips_unnecessary_rebuild_and_invalidates_forecast_only(client, monkeypatch):
    """修改通知、局域网或未盈利开关时不应同步重建全池日线技术指标，确保保存设置瞬时返回。"""
    monitor = client.app.state.monitor
    rebuild_calls: list[str] = []
    orig_rebuild = monitor.rebuild

    def spy_rebuild(symbol: str, *args, **kwargs):
        rebuild_calls.append(symbol)
        return orig_rebuild(symbol, *args, **kwargs)

    monkeypatch.setattr(monitor, "rebuild", spy_rebuild)

    # 1) 仅修改通知开关 -> 零 rebuild
    settings_data = client.get("/api/settings").json()["settings"]
    settings_data["pause_ordinary"] = not settings_data["pause_ordinary"]
    res1 = client.put("/api/settings", json=settings_data)
    assert res1.status_code == 200
    assert res1.json() == {"saved": True, "rebuilding": False}
    assert rebuild_calls == []

    # 2) 仅修改未盈利成长股开关 -> 仅清空 forecast_cache，零 rebuild
    monitor.forecast_cache[("demo", "NVDA.US")] = ("dummy", {})
    settings_data["rules"]["allow_unprofitable_growth_buy"] = not settings_data["rules"]["allow_unprofitable_growth_buy"]
    res2 = client.put("/api/settings", json=settings_data)
    assert res2.status_code == 200
    assert res2.json() == {"saved": True, "rebuilding": False}
    assert rebuild_calls == []
    assert ("demo", "NVDA.US") not in monitor.forecast_cache

    # 3) 修改融合权重 -> 触发重建
    settings_data["rules"]["trend_weight"] = 0.5
    settings_data["rules"]["momentum_weight"] = 0.35
    settings_data["rules"]["volume_weight"] = 0.15
    res3 = client.put("/api/settings", json=settings_data)
    assert res3.status_code == 200
    assert len(rebuild_calls) == len(monitor.portfolio())
