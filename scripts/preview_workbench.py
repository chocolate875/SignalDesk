"""Interactive C06 walkthrough using a disposable demo service and a real Agent session."""

import argparse
import asyncio
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import httpx

from signaldesk.app import create_app
from signaldesk.desktop import DesktopServer, server_config

CODE = """UNIVERSE = ["NVDA.US"]
CONFIG = {"fee_model": "fixed_bps", "cost_bps": 10, "initial_capital": 5000}

def on_bar(ctx):
    return {"NVDA.US": 0.5 if ctx.index < 20 else 1.0}
"""

STEPS = [
    (
        "在内置页检查标的和本金",
        dict(
            action="configure", symbols=["MSFT.US"], initial_capital=9999, fee_model="fixed_bps", cost_bps=25
        ),
    ),
    ("查看内置策略的曲线和成交", dict(action="run_backtest", strategy_id="buy_and_hold", active_tab="curve")),
    ("切换到 K 线复盘", dict(action="switch_tab", active_tab="replay", include_replay_symbol="MSFT.US")),
    (
        "查看脚本曲线，脚本声明 10 bps，手动覆盖为 25",
        dict(
            action="run_python_script",
            script_code=CODE,
            cost_bps=25,
            save_experiment=False,
            check_causality=False,
        ),
    ),
    ("运行同一份脚本的多起点矩阵", dict(action="run_horizons", target_view="scripts", horizon_months=12)),
    (
        "更新内置策略，检查是否留在脚本页",
        dict(action="configure", symbols=["NVDA.US"], initial_capital=5000, navigate_to_backtest=False),
    ),
    ("请求不支持的盘外回测，检查错误提示", dict(action="run_backtest", session_mode="extended_24h")),
    ("先在页面输入一段未提交内容，再检查草稿保护", dict(action="configure", initial_capital=7500)),
]


async def preview(port: int, automatic: bool):
    with tempfile.TemporaryDirectory(prefix="signaldesk-preview-") as tmp:
        root = Path(tmp)
        os.environ["SIGNALDESK_DATA_DIR"] = tmp
        os.environ["SIGNALDESK_STRATEGIES_DIR"] = str(root / "strategies")
        app = create_app(root, background=False, port=port)
        app.state.monitor.settings.mode = "demo"
        ready = asyncio.Event()
        stop = root / "stop"
        server = DesktopServer(server_config(app, port), ready.set, stop)
        service = asyncio.create_task(server.serve())
        url = f"http://127.0.0.1:{port}"
        try:
            await asyncio.wait_for(ready.wait(), 15)
            print(f"请打开 {url}/#/backtest/builtin  并关闭首次设置弹窗。")
            async with httpx.AsyncClient(base_url=url, timeout=120, trust_env=False) as client:
                (await client.get("/api/agent/bootstrap")).raise_for_status()
                for i, (hint, action) in enumerate(STEPS, 1):
                    if not automatic:
                        await asyncio.to_thread(input, f"{i}. {hint}，按回车发送，Ctrl+C 退出。")
                    response = await client.post(
                        "/api/backtest/workbench/action",
                        json={"request_id": uuid4().hex, "actor": "演示 Agent", **action},
                    )
                    response.raise_for_status()
                    result = response.json()
                    print(result["action_record"]["summary"])
                    if result["stale"] or result["ok"] != ("session_mode" not in action):
                        raise RuntimeError(f"第 {i} 步结果与预期不符")
                if not automatic:
                    await asyncio.to_thread(input, "检查完毕后按回车关闭临时服务。")
        finally:
            stop.touch()
            await service


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18774)
    parser.add_argument("--auto", action="store_true", help="连续验证接口，不等待人工检查")
    args = parser.parse_args()
    asyncio.run(preview(args.port, args.auto))
