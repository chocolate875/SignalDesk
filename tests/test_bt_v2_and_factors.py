"""bt-1.2.0（多股轮动、20因子分板块体检、Amihud滑点、DTB3）与 bt-2.0.0（自由Python策略沙箱、自动未来函数体检、真实资金费率、实验账本与LAN门禁）全量测试。"""

from __future__ import annotations

import copy
from datetime import datetime, timezone

import numpy as np
import pytest
from fastapi.testclient import TestClient

from signaldesk.app import create_app
from signaldesk.backtest import run_backtest
from signaldesk.demo import make_bars, make_benchmark_bars
from signaldesk.execution import (
    ExecutionConfig,
    estimate_slippage_rate,
    estimate_trade_fee,
    simulate_target_weights,
)
from signaldesk.factor_eval import FACTOR_LABELS, evaluate_factor_panel
from signaldesk.indicators import enrich
from signaldesk.macro import demo_fred_bundle, dtb3_daily_rate_map
from signaldesk.markets import US
from signaldesk.models import BacktestRequest, PythonStrategyRunRequest, RuleSettings, StrategyPortfolioItem
from signaldesk.script_runner import (
    ScriptSecurityError,
    run_python_strategy,
    save_local_script,
    validate_python_script_ast,
    validate_script_filename,
)

NOW = datetime(2026, 12, 1, 22, 0, tzinfo=timezone.utc)


def _perturb_bars(bars: list[dict], cut: int) -> list[dict]:
    out = copy.deepcopy(bars)
    for i in range(cut, len(out)):
        for k in ("open", "high", "low", "close"):
            out[i][k] = round(float(out[i][k]) * 5.0, 6)
    return out


# ---------------------------------------------------------------------------
# 1. 多市场真实手续费、整手取整、Amihud 滑点与 DTB3 闲置现金计息
# ---------------------------------------------------------------------------
def test_multimarket_fees_lot_rounding_amihud_slippage_and_cash_interest():
    us_cfg = ExecutionConfig(fee_model="us_tiered")
    hk_cfg = ExecutionConfig(fee_model="hk_tiered")
    cn_cfg = ExecutionConfig(fee_model="cn_a_share")

    # 美股阶梯最低收费 $1.99（小额交易显性费远高于 10 bps）
    f_us_small = estimate_trade_fee("AAPL.US", "BUY", 5, 100.0, us_cfg)
    assert f_us_small >= 1.99
    f_us_sell = estimate_trade_fee("AAPL.US", "SELL", 100, 200.0, us_cfg)
    f_us_buy = estimate_trade_fee("AAPL.US", "BUY", 100, 200.0, us_cfg)
    assert f_us_sell > f_us_buy  # 卖出含 SEC + TAF 规费

    # 港股含印花税与平台费
    f_hk = estimate_trade_fee("00700.HK", "BUY", 100, 400.0, hk_cfg)
    assert f_hk >= 55.0

    # A 股最低 ¥5 佣金，卖出叠加 0.05% 印花税
    f_cn_buy = estimate_trade_fee("600519.SH", "BUY", 100, 100.0, cn_cfg)
    f_cn_sell = estimate_trade_fee("600519.SH", "SELL", 100, 100.0, cn_cfg)
    assert f_cn_buy >= 5.0
    assert f_cn_sell > f_cn_buy

    # Amihud 滑点随订单规模单调递增
    ami_cfg = ExecutionConfig(slippage_mode="amihud")
    s_small = estimate_slippage_rate(10_000, ami_cfg, amihud_prev=0.02, adv20_prev=5_000_000)
    s_large = estimate_slippage_rate(500_000, ami_cfg, amihud_prev=0.02, adv20_prev=5_000_000)
    assert s_large > s_small

    # A 股整手 100 股取整 + 现金 DTB3 计息
    dates = [f"2026-01-{d:02d}" for d in range(1, 11)]
    open_m = {"600519.SH": np.full(10, 150.0)}
    close_m = {"600519.SH": np.full(10, 150.0)}
    valid_m = {"600519.SH": np.ones(10, dtype=bool)}
    # 初始资金 20,000，每股 150，100 股 = 15,000（最多买 1 手 100 股）
    sim_lot = simulate_target_weights(
        dates,
        ["600519.SH"],
        open_m,
        close_m,
        valid_m,
        [{"600519.SH": 1.0} for _ in dates],
        ExecutionConfig(initial_capital=20_000.0, fee_model="cn_a_share", share_rounding="lot"),
    )
    assert sim_lot["available"] is True
    assert sim_lot["open_positions"][0]["shares"] == 100.0
    assert sim_lot["capital_summary"]["commission_total"] >= 5.0

    # 100% 空仓开启 DTB3 现金计息时净值严格单调递增
    rf_series = np.full(10, 0.05 / 252.0)
    sim_cash = simulate_target_weights(
        dates,
        ["600519.SH"],
        open_m,
        close_m,
        valid_m,
        [{"600519.SH": 0.0} for _ in dates],
        ExecutionConfig(initial_capital=100_000.0, cash_interest=True),
        rf_daily_series=rf_series,
    )
    assert sim_cash["capital_summary"]["cash_interest_total"] > 0.0
    assert sim_cash["nav"][-1] > 1.0


# ---------------------------------------------------------------------------
# 2. 横截面多股轮动策略 + DTB3 无风险利率 + 尾部篡改零未来函数不变量
# ---------------------------------------------------------------------------
def test_cross_section_rotation_zero_lookahead_and_dtb3_rf():
    rules = RuleSettings()
    fred = demo_fred_bundle(NOW)
    syms = ["NVDA.US", "AAPL.US", "MSFT.US", "AMZN.US"]
    raw_bars = {s: make_bars(s, "day", NOW) for s in syms}
    frames = {s: enrich(raw_bars[s], "day", NOW, rules, US) for s in syms}
    spy_f = enrich(make_benchmark_bars("SPY.US", NOW), "day", NOW, rules, US)

    # 验证 dtb3_daily_rate_map 有效
    sample_dates = [b["timestamp"][:10] for b in raw_bars["NVDA.US"][-30:]]
    rf_map = dtb3_daily_rate_map(fred, sample_dates)
    assert len(rf_map) == len(set(sample_dates))
    assert all(v > 0 for v in rf_map.values())

    req = BacktestRequest(
        strategy_id="cross_section_rotation",
        items=[StrategyPortfolioItem(symbol=s, weight=0.25) for s in syms],
        strategy_params={"rank_factor": "mom_12_1", "top_n": 2, "rebalance_days": 21, "dual_momentum": True},
        initial_capital=50_000.0,
        fee_model="us_tiered",
        share_rounding="whole",
        slippage_mode="amihud",
        use_dtb3_rf=True,
        compute_marginal_overlays=False,
    )
    res_full = run_backtest(req, frames, benchmark_frames={"SPY.US": spy_f}, fred_bundle=fred)
    assert res_full["available"] is True
    assert res_full["capital_summary"]["initial_capital"] == 50_000.0
    assert res_full["capital_summary"]["fee_model"] == "us_tiered"
    assert res_full["capital_summary"]["slippage_mode"] == "amihud"
    assert len(res_full["weights_history"]) >= 50

    # 与关闭 DTB3 相比，夏普比率应体现无风险利率扣减差异
    res_no_rf = run_backtest(req.model_copy(update={"use_dtb3_rf": False}), frames, benchmark_frames={"SPY.US": spy_f})
    assert res_full["metrics"]["sharpe"] != res_no_rf["metrics"]["sharpe"]

    # 尾部篡改零未来函数门禁：篡改第 700 根之后全部行情，截断日前曲线净值必须完全一致
    cut = 700
    cut_date = raw_bars["NVDA.US"][cut - 1]["timestamp"][:10]
    mut_frames = {s: enrich(_perturb_bars(raw_bars[s], cut), "day", NOW, rules, US) for s in syms}
    res_mut = run_backtest(req, mut_frames, benchmark_frames={"SPY.US": spy_f}, fred_bundle=fred)
    assert res_mut["available"] is True
    map_full = {p["date"]: p["strategy"] for p in res_full["equity_curve"] if p["date"] <= cut_date}
    map_mut = {p["date"]: p["strategy"] for p in res_mut["equity_curve"] if p["date"] <= cut_date}
    assert len(map_full) > 100
    for d_s, v_full in map_full.items():
        assert abs(v_full - map_mut[d_s]) <= 1e-9, f"Look-ahead leak detected on {d_s}"


# ---------------------------------------------------------------------------
# 3. 20 因子体检：5 项传统因子 + IC 衰减 + 五分位 + 换手 + 分板块集中度归因
# ---------------------------------------------------------------------------
def test_extended_factor_audit_with_traditional_and_sector_attribution():
    syms = [
        "NVDA.US", "AAPL.US", "MSFT.US", "AMD.US", "AVGO.US",
        "JPM.US", "BAC.US", "GS.US",
        "LLY.US", "UNH.US", "JNJ.US",
        "XOM.US", "CVX.US", "PG.US", "KO.US",
    ]
    bars_map = {s: make_bars(s, "day", NOW) for s in syms}
    spy_bars = make_benchmark_bars("SPY.US", NOW)
    res = evaluate_factor_panel(bars_map, spy_bars=spy_bars, step=10)
    assert res["available"] is True
    assert res["included_symbols_count"] == len(syms)
    assert res["elapsed_ms"] >= 0
    assert set(res["factor_ic"].keys()) == set(FACTOR_LABELS.keys())
    assert len(FACTOR_LABELS) == 16
    for obsolete in ("zscore20", "rank20", "corr20", "volume_v1_1d"):
        assert obsolete not in res["factor_ic"]
    assert all(lbl.startswith(("技术:", "学术:", "经典:")) for lbl in FACTOR_LABELS.values())
    for trad in ("mom_12_1", "rev_1m", "neg_low_vol_60d", "neg_beta_126d", "ma200_dist_pct"):
        item = res["factor_ic"][trad]
        assert len(item["ic_decay"]) == 5
        assert len(item["quintiles_20d_pct"]) == 5
        assert item["long_short_20d_pct"] is not None
        assert item["rank_turnover_20d_pct"] is not None
        assert item["sector_concentration"]["hhi"] is not None
        assert len(item["sector_ic"]) >= 2  # tech / financials / healthcare 均 >= 3 只


# ---------------------------------------------------------------------------
# 4. bt-2.0.0 AST 安全拦截 + 子进程沙箱隔离 + 自动未来函数体检（精准抓出泄露）
# ---------------------------------------------------------------------------
def test_python_sandbox_security_isolation_and_causality_gate(tmp_path, monkeypatch):
    # 1) AST 安全与文件名防穿越校验
    for bad_name in ("../evil.py", "a/b.py", "bad name.py", ".hidden.py"):
        with pytest.raises(ScriptSecurityError):
            validate_script_filename(bad_name)

    bad_codes = [
        "import os\ndef on_bar(ctx): return {}",
        "import socket\ndef on_bar(ctx): return {}",
        "def on_bar(ctx):\n    open('x.txt','w')\n    return {}",
        "def on_bar(ctx):\n    eval('1+1')\n    return {}",
        "def on_bar(ctx):\n    ().__class__.__subclasses__()\n    return {}",
        "def on_bar(ctx):\n    pd.io.common\n    return {}",
        "def on_bar(ctx):\n    np.ctypeslib\n    return {}",
        "import dataclasses\ndef on_bar(ctx):\n    dataclasses.sys\n    return {}",
        "def on_bar(ctx):\n    ctx._frames\n    return {}",
        "x = 1",  # 缺少 on_bar
    ]
    for code in bad_codes:
        with pytest.raises(ScriptSecurityError):
            validate_python_script_ast(code)

    # 校验 strategy_worker_environment 彻底剥离 LLM Key 与 AppData 路径
    from signaldesk.security import strategy_worker_environment

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-test-secret")
    worker_env = strategy_worker_environment(str(tmp_path))
    assert "OPENAI_API_KEY" not in worker_env
    assert "GEMINI_API_KEY" not in worker_env
    assert "LOCALAPPDATA" not in worker_env
    assert "APPDATA" not in worker_env

    # 2) 子进程环境隔离（绝不泄露券商密钥环境变量）+ 合法因果策略通过体检
    monkeypatch.setenv("LONGPORT_APP_SECRET", "SUPER_SECRET_DO_NOT_LEAK")
    rules = RuleSettings()
    frames = {
        "NVDA.US": enrich(make_bars("NVDA.US", "day", NOW), "day", NOW, rules, US),
        "AAPL.US": enrich(make_bars("AAPL.US", "day", NOW), "day", NOW, rules, US),
    }
    spy_f = enrich(make_benchmark_bars("SPY.US", NOW), "day", NOW, rules, US)
    fred = demo_fred_bundle(NOW)

    good_code = """
import numpy as np

WARMUP_BARS = 50

def compute_indicators(data):
    out = {}
    for sym, df in data.items():
        c = df["close"].astype(float)
        out[sym] = {"ema10": c.ewm(span=10, adjust=False).mean().to_numpy()}
    return out

def on_bar(ctx):
    w = {}
    for s in ctx.available_symbols:
        e10 = ctx.indicator(s, "ema10")
        c = ctx.close(s)
        w[s] = 0.5 if (e10 is not None and c is not None and c > e10) else 0.0
    return {"weights": w, "plot": {"总仓位%": sum(w.values()) * 100.0}}
"""
    save_local_script(tmp_path, "good_ema.py", good_code)
    req_good = PythonStrategyRunRequest(
        script_file="good_ema.py",
        symbols=["NVDA.US", "AAPL.US"],
        initial_capital=100_000.0,
        fee_model="us_tiered",
        share_rounding="whole",
        check_causality=True,
    )
    res_good = run_python_strategy(
        req_good, tmp_path, frames, benchmark_frames={"SPY.US": spy_f}, fred_bundle=fred
    )
    assert res_good["available"] is True
    assert res_good["causality_check"]["checked"] is True
    assert res_good["causality_check"]["passed"] is True
    assert res_good["causality_check"]["max_diff"] <= 1e-12
    assert "总仓位%" in res_good["plot_series"]
    assert res_good["capital_summary"]["fee_model"] == "us_tiered"

    # 3) 故意植入未来函数（在 compute_indicators 里偷看未来 5 日收盘价）必须被 causality_check 精准拦截
    leaky_code = """
def compute_indicators(data):
    out = {}
    for sym, df in data.items():
        c = df["close"].astype(float)
        # 故意偷看未来 5 日收益
        fut = (c.shift(-5) / c - 1.0).fillna(0.0)
        out[sym] = {"future_ret": fut.to_numpy()}
    return out

def on_bar(ctx):
    w = {}
    for s in ctx.available_symbols:
        fr = ctx.indicator(s, "future_ret")
        w[s] = 0.5 if (fr is not None and fr > 0.01) else 0.0
    return w
"""
    req_leak = PythonStrategyRunRequest(
        script_code=leaky_code,
        symbols=["NVDA.US", "AAPL.US"],
        check_causality=True,
    )
    res_leak = run_python_strategy(
        req_leak, tmp_path, frames, benchmark_frames={"SPY.US": spy_f}, fred_bundle=fred
    )
    assert res_leak["available"] is True
    assert res_leak["causality_check"]["checked"] is True
    assert res_leak["causality_check"]["passed"] is False
    assert res_leak["causality_check"]["first_diff"] is not None


# ---------------------------------------------------------------------------
# 5. API 端到端测试：本地脚本 CRUD、实验账本 PK、因子体检、Agent 动作与 LAN 403 门禁
# ---------------------------------------------------------------------------
def test_bt_v2_api_scripts_experiments_factor_audit_agent_and_lan_403(tmp_path):
    app = create_app(directory=tmp_path, background=False)
    with TestClient(app) as client:
        assert client.get("/api/bootstrap").status_code == 200

        # 1) 列出模板 & 保存/读取/删除本地 .py 策略
        ls1 = client.get("/api/backtest/scripts")
        assert ls1.status_code == 200
        starters = ls1.json()["starters"]
        assert len(starters) >= 3

        code = starters[0]["code"]
        sv = client.post("/api/backtest/scripts", json={"filename": "agent_alpha.py", "code": code})
        assert sv.status_code == 200
        assert sv.json()["script"]["filename"] == "agent_alpha.py"

        rd = client.get("/api/backtest/scripts/agent_alpha.py")
        assert rd.status_code == 200
        assert "def on_bar" in rd.json()["code"]

        # 2) 独立未来函数体检接口 + Agent 工作台动作：list_scripts / check_causality / run_python_script / run_factor_audit / compare_experiments
        ca_http = client.post(
            "/api/backtest/check-causality",
            json={"script_file": "agent_alpha.py", "symbols": ["NVDA.US", "AAPL.US"]},
        )
        assert ca_http.status_code == 200
        assert ca_http.json()["passed"] is True

        a_ls = client.post("/api/backtest/workbench/action", json={"action": "list_scripts", "actor": "Antigravity"})
        assert a_ls.status_code == 200 and a_ls.json()["ok"] is True

        a_run1 = client.post(
            "/api/backtest/workbench/action",
            json={
                "action": "run_python_script",
                "actor": "Antigravity",
                "hypothesis": "测试双动量 10 万美股阶梯费率",
                "script_file": "agent_alpha.py",
                "symbols": ["NVDA.US", "AAPL.US", "MSFT.US"],
                "initial_capital": 100_000,
                "fee_model": "us_tiered",
                "share_rounding": "whole",
            },
        )
        assert a_run1.status_code == 200
        d_run1 = a_run1.json()
        assert d_run1["ok"] is True
        assert d_run1["result"]["causality_check"]["passed"] is True
        exp1_id = d_run1["result"]["experiment"]["id"]

        a_run2 = client.post(
            "/api/backtest/workbench/action",
            json={
                "action": "run_python_script",
                "actor": "Codex",
                "hypothesis": "对照等权波动率目标策略",
                "script_code": starters[1]["code"],
                "symbols": ["NVDA.US", "AAPL.US", "MSFT.US"],
            },
        )
        assert a_run2.status_code == 200 and a_run2.json()["ok"] is True
        exp2_id = a_run2.json()["result"]["experiment"]["id"]

        # 实验账本列出 & 直接拉入 PK 对比
        exps = client.get("/api/backtest/experiments").json()
        assert exps["total"] >= 2
        assert any(e["metrics"]["oos_cagr_pct"] is not None for e in exps["experiments"])

        a_cmp = client.post(
            "/api/backtest/workbench/action",
            json={"action": "compare_experiments", "experiment_ids": [exp1_id, exp2_id]},
        )
        assert a_cmp.status_code == 200
        assert a_cmp.json()["ok"] is True
        assert a_cmp.json()["workbench_meta"]["active_tab"] == "compare"

        # 因子体检工作台动作
        a_fa = client.post("/api/backtest/workbench/action", json={"action": "run_factor_audit", "actor": "Agent"})
        assert a_fa.status_code == 200
        assert a_fa.json()["ok"] is True
        assert a_fa.json()["workbench_meta"]["active_tab"] == "factors"
        assert "mom_12_1" in a_fa.json()["result"]["factor_ic"]

        # Python 策略直接跑多起点矩阵
        hm_py = client.post(
            "/api/backtest/horizons",
            json={
                "script_file": "agent_alpha.py",
                "symbols": ["NVDA.US", "AAPL.US"],
                "horizon_months": 12,
                "window_mode": "disjoint",
            },
        )
        assert hm_py.status_code == 200
        assert hm_py.json()["available"] is True

        # 自定义策略目录配置：默认隔离在 tmp_path/strategies，改配后立即切换至自定义目录并支持保存/列表/运行
        from signaldesk.security import (
            default_strategies_directory,
            default_system_data_directory,
            project_root,
        )

        assert default_strategies_directory(default_system_data_directory()) == (project_root() / "strategies").resolve()
        # 冷启动保障：新建隔离目录的 Monitor 在尚未调用脚本接口前即自动创建 strategies 目录
        assert (tmp_path / "strategies").is_dir()
        custom_sdir = tmp_path / "custom_quant_strategies"
        s_get = client.get("/api/settings")
        assert s_get.status_code == 200
        cur_settings = s_get.json()["settings"]
        cur_settings["strategies_dir"] = str(custom_sdir)
        s_put = client.put("/api/settings", json=cur_settings)
        assert s_put.status_code == 200
        save_custom = client.post(
            "/api/backtest/scripts",
            json={"filename": "custom_dir_demo.py", "code": code},
        )
        assert save_custom.status_code == 200
        assert (custom_sdir / "custom_dir_demo.py").is_file()
        lst_custom = client.get("/api/backtest/scripts").json()
        assert lst_custom["is_custom"] is True
        assert lst_custom["directory"] == str(custom_sdir.resolve())
        assert any(f["filename"] == "custom_dir_demo.py" for f in lst_custom["files"])
        # 清空恢复默认策略目录
        cur_settings["strategies_dir"] = ""
        assert client.put("/api/settings", json=cur_settings).status_code == 200
        assert client.get("/api/backtest/scripts").json()["is_custom"] is False

        # 异步后台任务启动 + 进度轮询 + 列表查询
        start_resp = client.post(
            "/api/backtest/run-python/start",
            json={
                "script_file": "agent_alpha.py",
                "symbols": ["NVDA.US", "MSFT.US"],
                "check_causality": True,
                "save_experiment": False,
            },
        )
        assert start_resp.status_code == 200
        job_id = start_resp.json()["job_id"]
        assert job_id
        jobs_list = client.get("/api/backtest/run-python/jobs")
        assert jobs_list.status_code == 200
        assert any(j["job_id"] == job_id for j in jobs_list.json()["jobs"])
        import time as _time

        final_job = None
        for _ in range(80):
            jr = client.get(f"/api/backtest/run-python/jobs/{job_id}")
            assert jr.status_code == 200
            final_job = jr.json()
            if final_job["status"] in {"done", "error"}:
                break
            _time.sleep(0.1)
        assert final_job is not None
        assert final_job["status"] == "done", final_job
        assert final_job["progress"] == 100
        assert final_job["result"]["available"] is True

        # 统一异步任务中心：覆盖内置策略回测 + 多起点 + 因子体检 + 任务清理
        bt_job_start = client.post(
            "/api/backtest/jobs/start",
            json={
                "kind": "strategy_backtest",
                "title": "买入持有测试",
                "payload": {
                    "strategy_id": "buy_and_hold",
                    "items": [{"symbol": "NVDA.US", "weight": 1.0}],
                    "start_date": "2025-01-01",
                },
            },
        )
        assert bt_job_start.status_code == 200
        bt_jid = bt_job_start.json()["job_id"]
        bt_final = None
        for _ in range(60):
            r = client.get(f"/api/backtest/jobs/{bt_jid}")
            assert r.status_code == 200
            bt_final = r.json()
            if bt_final["status"] in {"done", "error"}:
                break
            _time.sleep(0.1)
        assert bt_final is not None and bt_final["status"] == "done", bt_final
        assert bt_final["result"]["available"] is True
        all_jobs = client.get("/api/backtest/jobs")
        assert all_jobs.status_code == 200
        assert any(j["job_id"] == bt_jid for j in all_jobs.json()["jobs"])
        assert client.delete(f"/api/backtest/jobs/{bt_jid}").status_code == 200
        assert client.get(f"/api/backtest/jobs/{bt_jid}").status_code == 404

        # 删除脚本与实验
        assert client.delete("/api/backtest/scripts/agent_alpha.py").status_code == 200
        assert client.delete(f"/api/backtest/experiments/{exp1_id}").status_code == 200

    # 3) LAN 严格 403 门禁覆盖全部新增端点
    app_lan = create_app(directory=tmp_path, background=False, lan=True)
    host = "http://192.168.1.88:8765"
    headers = {"Origin": host}
    with TestClient(app_lan, client=("192.168.1.88", 50000), base_url=host) as lan_client:
        assert lan_client.get("/api/backtest/scripts").status_code == 403
        assert lan_client.post("/api/backtest/scripts", json={"filename": "a.py", "code": "def on_bar(c): return {}"}, headers=headers).status_code == 403
        assert lan_client.post("/api/backtest/run-python", json={"script_code": "def on_bar(c): return {}"}, headers=headers).status_code == 403
        assert lan_client.post("/api/backtest/run-python/start", json={"script_code": "def on_bar(c): return {}"}, headers=headers).status_code == 403
        assert lan_client.get("/api/backtest/run-python/jobs").status_code == 403
        assert lan_client.post("/api/backtest/jobs/start", json={"kind": "factor_audit", "payload": {}}, headers=headers).status_code == 403
        assert lan_client.get("/api/backtest/jobs").status_code == 403
        assert lan_client.post("/api/backtest/check-causality", json={"script_code": "def on_bar(c): return {}"}, headers=headers).status_code == 403
        assert lan_client.post("/api/backtest/factor-audit", json={}, headers=headers).status_code == 403
        assert lan_client.get("/api/backtest/experiments").status_code == 403
        assert lan_client.post("/api/backtest/experiments/compare", json={"experiment_ids": ["a", "b"]}, headers=headers).status_code == 403


def test_script_declared_config_echo_and_override(tmp_path):
    from signaldesk.models import PythonStrategyRunRequest
    from signaldesk.script_runner import (
        apply_script_config_defaults,
        extract_script_metadata,
        read_local_script,
        save_local_script,
    )

    code = (
        'UNIVERSE = ["nvda", "00700.hk", "600519.SH"]\n'
        'INITIAL_CAPITAL = 250000\n'
        'CONFIG = {\n'
        '    "fee_model": "us_tiered",\n'
        '    "share_rounding": "whole",\n'
        '    "benchmark": "QQQ",\n'
        '    "use_dtb3_rf": True,\n'
        '}\n'
        'def on_bar(ctx):\n'
        '    return {"NVDA.US": 0.5}\n'
    )
    meta = extract_script_metadata(code)
    assert meta["declared_universe"] == ["NVDA.US", "00700.HK", "600519.SH"]
    assert meta["declared_config"]["initial_capital"] == 250000.0
    assert meta["declared_config"]["fee_model"] == "us_tiered"
    assert meta["declared_config"]["share_rounding"] == "whole"
    assert meta["declared_config"]["benchmark"] == "QQQ.US"
    assert meta["declared_config"]["use_dtb3_rf"] is True

    # 保存与读取均携带 declared_universe / declared_config
    saved = save_local_script(tmp_path, "cfg_demo.py", code)
    assert saved["declared_config"]["benchmark"] == "QQQ.US"
    loaded = read_local_script(tmp_path, "cfg_demo.py")
    assert loaded["declared_universe"] == ["NVDA.US", "00700.HK", "600519.SH"]
    assert loaded["declared_config"]["fee_model"] == "us_tiered"

    # 未显式传参时自动继承脚本 CONFIG；显式传参（如面板修改）优先生效
    req_default = PythonStrategyRunRequest(script_file="cfg_demo.py")
    eff_default = apply_script_config_defaults(req_default, meta["declared_config"])
    assert eff_default.initial_capital == 250000.0
    assert eff_default.fee_model == "us_tiered"
    assert eff_default.benchmark == "QQQ.US"

    req_override = PythonStrategyRunRequest(
        script_file="cfg_demo.py",
        fee_model="fixed_bps",
        benchmark="60_40",
    )
    eff_override = apply_script_config_defaults(req_override, meta["declared_config"])
    assert eff_override.initial_capital == 250000.0  # 未覆写字段仍继承脚本
    assert eff_override.fee_model == "fixed_bps"     # 面板显式修改字段优先
    assert eff_override.benchmark == "60_40"         # 面板显式修改字段优先
