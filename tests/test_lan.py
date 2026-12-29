import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from signaldesk.app import create_app


def test_lan_login_read_only_and_websocket(tmp_path, monkeypatch):
    from signaldesk import service

    async def no_start(self, background):
        pass

    monkeypatch.setattr(service.Monitor, "start", no_start)
    app = create_app(tmp_path, background=False, lan=True)
    host = "http://192.168.1.10:8765"
    stream = "ws://192.168.1.10:8765/api/stream"
    headers = {"Origin": host}
    remote = TestClient(app, base_url=host, client=("192.168.1.11", 54321))
    with TestClient(app) as local:
        assert remote.get("/api/bootstrap").status_code == 401
        assert remote.get("/api/market-flow/NVDA.US").status_code == 401
        assert remote.get("/api/settings").status_code == 403
        assert remote.get("/", headers={"Host": "untrusted.example"}).status_code == 403
        assert remote.get("/api/bootstrap", headers={"Host": "localhost"}).status_code == 403
        with pytest.raises(WebSocketDisconnect):
            with remote.websocket_connect(stream, headers=headers):
                pass

        local_stock = local.get("/api/bootstrap").json()["stocks"][0]
        assert "broker_quantity" in local_stock
        code = local.get("/api/settings").json()["lan"]["code"]
        assert remote.post("/api/lan/login", json={"code": "wrong"}, headers=headers).status_code == 401
        assert remote.post("/api/lan/login", json={"code": code}, headers={"Origin": "http://other"}).status_code == 403
        assert remote.post("/api/lan/login", json={"code": code}, headers=headers).status_code == 200
        snapshot = remote.get("/api/bootstrap")
        assert snapshot.status_code == 200
        assert "ws://192.168.1.10:8765" in snapshot.headers["content-security-policy"]
        assert "broker_quantity" not in snapshot.json()["stocks"][0]
        stock = remote.get("/api/stock/NVDA.US").json()["stock"]
        assert "cost_price" not in stock and "verdict" not in stock
        flow = remote.get("/api/market-flow/NVDA.US")
        assert flow.json()["trades"]["trend"] and remote.get("/api/market-flow").json()["groups"]
        assert "cost_price" not in flow.text and "broker_quantity" not in flow.text
        assert remote.put("/api/favorites/NVDA.US", json={"favorite": True}, headers=headers).status_code == 403
        assert remote.post("/api/channels/bark/test", headers=headers).status_code == 403
        assert remote.post("/api/channels/serverchan/test", headers=headers).status_code == 403
        assert remote.get("/api/settings").status_code == 403
        with remote.websocket_connect(stream, headers=headers) as socket:
            assert "broker_quantity" not in socket.receive_json()["stocks"][0]

        public = TestClient(app, base_url=host, client=("203.0.113.16", 54321))
        assert public.get("/api/health", headers={"X-Forwarded-For": "192.168.1.11"}).status_code == 403


def test_loopback_default_rejects_lan_requests(tmp_path):
    app = create_app(tmp_path, background=False)
    try:
        client = TestClient(app, base_url="http://192.168.1.10:8765", client=("192.168.1.11", 54321))
        assert client.get("/api/health").status_code == 400
    finally:
        app.state.monitor.store.close()


def test_lan_settings_toggle_pair_code_persistence_and_revocation(tmp_path, monkeypatch):
    from signaldesk import service

    async def no_start(self, background):
        pass

    monkeypatch.setattr(service.Monitor, "start", no_start)

    host = "http://192.168.1.10:8765"
    stream = "ws://192.168.1.10:8765/api/stream"
    headers = {"Origin": host}

    app1 = create_app(tmp_path, background=False, lan=False)
    with TestClient(app1) as local:
        assert local.get("/api/bootstrap").status_code == 200
        remote = TestClient(app1, base_url=host, client=("192.168.1.25", 50001))
        # 默认关闭：局域网访问直接被拒绝
        assert remote.get("/api/bootstrap").status_code == 400

        # 设置页热开启局域网只读访问
        enabled_res = local.put("/api/lan/enabled", json={"enabled": True})
        assert enabled_res.status_code == 200
        assert enabled_res.json()["enabled"] is True

        # 局域网端严禁调用任何本机管理接口
        assert remote.get("/api/lan/status").status_code == 403
        assert remote.put("/api/lan/enabled", json={"enabled": False}, headers=headers).status_code == 403
        assert remote.post("/api/lan/pair-code", headers=headers).status_code == 403
        assert remote.delete("/api/lan/devices", headers=headers).status_code == 403

        # 本机签发一次性 6 位配对码
        pair_res = local.post("/api/lan/pair-code")
        assert pair_res.status_code == 200
        pair_info = pair_res.json()["pair"]
        assert pair_info is not None and len(pair_info["code"]) == 6
        formatted_code = pair_info["formatted"]

        # 手机端使用格式化短码配对并附自定义设备名
        paired = remote.post(
            "/api/lan/pair",
            json={"code": formatted_code, "device_name": "我的 iPhone"},
            headers=headers,
        )
        assert paired.status_code == 200
        device_id = paired.json()["device"]["id"]
        session_cookie = remote.cookies.get("signaldesk_session")
        assert session_cookie

        # 一次性短码用完即焚，再次复用必须失败
        reuse = remote.post("/api/lan/pair", json={"code": formatted_code}, headers=headers)
        assert reuse.status_code == 401

        # 本机查看已配对设备列表，绝不暴露 token_hash
        status_json = local.get("/api/lan/status").json()
        assert status_json["device_count"] == 1
        assert status_json["devices"][0]["name"] == "我的 iPhone"
        assert "token_hash" not in status_json["devices"][0]

        # 本机修改设备备注名
        renamed = local.patch(f"/api/lan/devices/{device_id}", json={"name": "客厅 iPad"})
        assert renamed.status_code == 200
        assert renamed.json()["device"]["name"] == "客厅 iPad"

        # 已配对设备可读取脱敏只读看板，但写操作被拦截
        snap = remote.get("/api/bootstrap")
        assert snap.status_code == 200
        assert "broker_quantity" not in snap.json()["stocks"][0]
        assert remote.get("/api/lan/session").json()["paired"] is True

    # 模拟服务重启：在同一数据目录重建应用，无需再次输入配对码即可免密续连
    app2 = create_app(tmp_path, background=False, lan=False)
    with TestClient(app2) as local2:
        assert local2.get("/api/bootstrap").status_code == 200
        assert local2.get("/api/lan/status").json()["enabled"] is True
        remote2 = TestClient(app2, base_url=host, client=("192.168.1.25", 50002))
        remote2.cookies.set("signaldesk_session", session_cookie)
        assert remote2.get("/api/bootstrap").status_code == 200

        # 本机踢出设备后，令牌与 WebSocket 立即失效
        revoked = local2.delete(f"/api/lan/devices/{device_id}")
        assert revoked.status_code == 200
        assert remote2.get("/api/bootstrap").status_code == 401
        with pytest.raises(WebSocketDisconnect):
            with remote2.websocket_connect(stream, headers=headers):
                pass

        # 暴力试错限流：前 4 次返回 401，第 5 次达到阈值即刻触发 429 限流并拒绝后续尝试
        attacker = TestClient(app2, base_url=host, client=("192.168.1.99", 50003))
        for _ in range(4):
            assert attacker.post("/api/lan/pair", json={"code": "000000"}, headers={"Origin": host}).status_code == 401
        assert attacker.post("/api/lan/pair", json={"code": "000000"}, headers={"Origin": host}).status_code == 429
        assert attacker.post("/api/lan/pair", json={"code": "000000"}, headers={"Origin": host}).status_code == 429

        # 关闭开关后非本机访问恢复拦截
        assert local2.put("/api/lan/enabled", json={"enabled": False}).status_code == 200
        assert remote2.get("/api/health").status_code == 400
