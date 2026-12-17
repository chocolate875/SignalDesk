"""Isolated workbench, job and websocket contract tests."""

import asyncio
import time
from typing import get_args

import pytest
from fastapi.testclient import TestClient

from signaldesk.app import create_app
from signaldesk.models import BacktestWorkbenchActionRequest as Action
from signaldesk.models import WorkbenchActionKind
from signaldesk.service import Monitor
from signaldesk.storage import Store
from signaldesk.workbench import WorkbenchConflict

WB = "/api/backtest/workbench"
CODE = """UNIVERSE = ["NVDA.US"]
CONFIG = {"fee_model": "fixed_bps", "cost_bps": 10}
def on_bar(ctx):
    return {"NVDA.US": 1.0}
"""


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["run_backtest", "run_horizons"])
async def test_latest_intent_and_idempotency(tmp_path, monkeypatch, kind):
    monitor = Monitor(Store(tmp_path))
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def paused(req):
        calls.append(req)
        started.set()
        await release.wait()
        return {"available": True, "headline": {}, "tag": "NVDA"}

    monkeypatch.setattr(
        monitor, "run_backtest_job" if kind == "run_backtest" else "run_horizon_matrix_job", paused
    )
    run = monitor.execute_workbench_action
    first = Action(action=kind, actor="A", request_id="race", initial_capital=5000, symbols=["NVDA.US"])
    task = asyncio.create_task(run(first))
    await asyncio.wait_for(started.wait(), 2)
    assert monitor.workbench_meta()["pending"]["request_id"] == "race"
    retry = asyncio.create_task(run(first))
    with pytest.raises(WorkbenchConflict):
        await run(first.model_copy(update={"initial_capital": 2000}))
    latest = await run(
        Action(
            action="configure",
            actor="B",
            symbols=["MSFT.US"],
            initial_capital=9999,
            navigate_to_backtest=False,
            expected_revision=0,
        )
    )
    release.set()
    result = await task
    assert await retry == await run(first) == result
    assert len(calls) == 1 and result["stale"] and result["result"]["tag"] == "NVDA"
    state = monitor.backtest_workbench_state()
    assert state["revision"] == latest["revision"] == 1 and not state["navigate_requested"]
    assert state["config"]["items"][0]["symbol"] == "MSFT.US" and state["config"]["initial_capital"] == 9999
    assert state["archived"][0]["request_id"] == "race"
    assert state["last_backtest"] is None and state["last_horizons"] is None
    monitor.store.close()


def test_agent_contract_and_socket(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDESK_STRATEGIES_DIR", str(tmp_path / "strategies"))
    app = create_app(tmp_path, background=False)
    with TestClient(app) as browser:
        browser.get("/api/bootstrap").raise_for_status()
        with browser.websocket_connect("/api/stream") as ws:
            assert ws.receive_json()["workbench_meta"]["revision"] == 0
            browser.cookies.clear()
            browser.get("/api/agent/bootstrap").raise_for_status()
            schema = browser.get(WB + "/schema").json()
            assert {row["action"] for row in schema["actions"]} == set(get_args(WorkbenchActionKind))
            for row in schema["actions"]:
                assert set(row["fields"]) <= set(schema["request"]["properties"])
                invalid = (
                    {"action": row["action"], "experiment_ids": []}
                    if row["action"] != "compare_experiments"
                    else {"action": "compare_experiments", "initial_capital": 8888}
                )
                assert browser.post(WB + "/action", json=invalid).status_code == 400
            assert browser.post(WB + "/action", json={"action": "configure", "typo": True}).status_code == 422
            body = {
                "action": "configure",
                "symbols": ["MSFT.US"],
                "initial_capital": 9999,
                "request_id": "abc",
                "actor": "C04",
                "navigate_to_backtest": False,
            }
            response = browser.post(WB + "/action", json=body).json()
            for _ in range(4):
                meta = ws.receive_json()["workbench_meta"]
                if meta["revision"] == 1:
                    break
            assert meta["last_actor"] == "C04" and not meta["navigate_requested"]
            assert meta["recent_actions"][-1]["request_id"] == "abc" and "config" not in meta
            assert browser.get(WB + "?request_id=abc").json() == response
            assert browser.post(WB + "/action", json={**body, "initial_capital": 100}).status_code == 409
            assert (
                browser.post(
                    WB + "/action", json={"action": "list_scripts", "expected_revision": 0}
                ).status_code
                == 409
            )


def test_agent_direct_and_job_execution(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDESK_STRATEGIES_DIR", str(tmp_path / "strategies"))
    with TestClient(create_app(tmp_path, background=False)) as c:
        c.get("/api/agent/bootstrap").raise_for_status()
        opts = {
            "fee_model": "custom",
            "custom_fee": {"min_fee": 1, "platform_fee_per_order": 1.5},
            "share_rounding": "fractional",
            "qty_step": 0.1,
            "initial_capital": 5000,
        }
        inputs = {"strategy_id": "buy_and_hold", "items": [{"symbol": "NVDA.US"}], **opts}
        for path, extra in [("/api/backtest", {}), (WB + "/action", {"action": "run_backtest"})]:
            bad = c.post(path, json={**inputs, **extra, "custom_fee": {"typo": 0}})
            assert bad.status_code == 422
        direct = c.post("/api/backtest", json=inputs).json()
        result = c.post(WB + "/action", json={"action": "run_backtest", **inputs}).json()["result"]
        assert (
            direct["available"] and direct["fill_trades"] == result["fill_trades"] and result["fill_trades"]
        )
        for k, v in opts.items():
            assert result["effective_config"][k] == v
        job = c.post("/api/backtest/jobs/start", json={"kind": "strategy_backtest", "payload": inputs}).json()
        for _ in range(200):
            full = c.get("/api/backtest/jobs/" + job["job_id"] + "?restore=true").json()
            if full["status"] != "running":
                break
            time.sleep(0.05)
        assert "restore" not in full and full["result"]["fill_trades"] == direct["fill_trades"]
        script = {
            "action": "run_python_script",
            "script_code": CODE,
            "save_experiment": False,
            "check_causality": False,
        }
        for fields, bps, source in [({"cost_bps": 25}, 25, "override"), ({}, 10, "script")]:
            for body in [
                {**script, **fields},
                {"action": "run_horizons", "target_view": "scripts", "horizon_months": 0},
            ]:
                res = c.post(WB + "/action", json=body).json()["result"]
                assert res["available"] and res["effective_config"]["cost_bps"] == bps
                assert res["config_sources"]["cost_bps"] == source
        matrix = c.post(WB + "/action", json={"action": "run_horizons", "horizon_months": 0}).json()
        assert matrix["workbench_meta"]["target_view"] == "builtin"
        assert matrix["result"]["effective_config"]["qty_step"] == 0.1
        denied = c.post(
            WB + "/action", json={"action": "run_backtest", "session_mode": "extended_24h"}
        ).json()
        assert not denied["ok"] and "23h" in denied["result"]["reason"]
        assert not denied["workbench_meta"]["navigate_requested"]


def test_agent_all_documented_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALDESK_STRATEGIES_DIR", str(tmp_path / "strategies"))
    with TestClient(create_app(tmp_path, background=False)) as client:
        client.get("/api/agent/bootstrap").raise_for_status()
        actions = {row["action"]: row for row in client.get(WB + "/schema").json()["actions"]}
        seen = set()

        def run(action, **kwargs):
            view = kwargs.get("target_view")
            fields = "script_fields" if view == "scripts" else "fields"
            assert set(kwargs) <= set(actions[action][fields])
            response = client.post(WB + "/action", json={"action": action, **kwargs})
            response.raise_for_status()
            data = response.json()
            assert data["ok"] and not data["stale"], data["action_record"]["summary"]
            assert data["action_record"]["action"] == action
            assert data["workbench_meta"]["revision"] == data["revision"]
            seen.add(action)
            return data["result"]

        run("configure", symbols=["NVDA.US"], strategy_id="buy_and_hold", initial_capital=5000)
        run("run_backtest")
        run("switch_tab", active_tab="replay")
        state = client.get(WB).json()
        assert state["result_revisions"]["backtest"] == state["revision"] - 1
        run("configure", initial_capital=7500)
        assert "backtest" not in client.get(WB).json()["result_revisions"]
        run("run_horizons", horizon_months=0)
        run("add_to_compare")
        run("clear_compare")
        saved = run("save_portfolio", name="test")
        run("load_portfolio", portfolio_id=saved["portfolio"]["id"])
        run("list_scripts")
        run("check_causality", script_code=CODE)
        ids = [run("run_python_script", script_code=CODE, cost_bps=bps)["experiment"]["id"] for bps in (10, 25)]
        run("compare_experiments", experiment_ids=ids)
        run("run_factor_audit")
        assert seen == set(actions)
