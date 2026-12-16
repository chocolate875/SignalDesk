"""bt-2.0.0 开放式 Python 策略脚本管理、AST 安全审查、DataPortal、子进程沙箱与自动未来函数体检引擎。"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import pickle
import re
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .backtest import (
    BACKTEST_DISCLAIMER,
    BACKTEST_VERSION,
    PreparedSymbolData,
    _align_benchmark,
    _build_amihud_adv_maps,
    _compute_period_metrics,
    _convert_sim_to_port,
    _in_out_sample_diagnosis,
    _monthly_yearly_matrix,
    _rolling_12m_series,
    _trade_summary,
    prepare_symbol_data,
)
from .execution import (
    ExecutionConfig,
    simulate_target_weights,
    validate_custom_fee,
)
from .macro import MACRO_VINTAGE_NOTE, dtb3_daily_rate_map, rolling_macro_regime
from .markets import normalize_symbol
from .models import PythonStrategyRunRequest
from .security import strategy_worker_environment

SCRIPT_FILENAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}\.py$")

ALLOWED_ROOT_IMPORTS: frozenset[str] = frozenset(
    {
        "math",
        "statistics",
        "numpy",
        "pandas",
        "ta",
        "typing",
        "dataclasses",
        "collections",
        "itertools",
        "functools",
        "datetime",
        "decimal",
    }
)

ALLOWED_EXACT_IMPORTS: tuple[str, ...] = ("signaldesk.operators",)

FORBIDDEN_CALLS: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "__import__",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "breakpoint",
        "input",
        "memoryview",
    }
)

FORBIDDEN_ATTRS: frozenset[str] = frozenset(
    {
        "tb_frame",
        "tb_next",
        "f_back",
        "f_globals",
        "f_locals",
        "f_builtins",
        "f_code",
        "gi_frame",
        "gi_code",
        "cr_frame",
        "ag_frame",
        "ctypeslib",
        "compat",
        "io",
        "sys",
        "_sys",
        "os",
        "_os",
        "subprocess",
        "socket",
        "read_csv",
        "to_csv",
        "read_pickle",
        "to_pickle",
        "read_json",
        "to_json",
        "read_parquet",
        "to_parquet",
        "read_excel",
        "to_excel",
        "read_sql",
        "to_sql",
        "read_feather",
        "to_feather",
        "fromfile",
        "tofile",
        "memmap",
        "save",
        "savez",
        "savez_compressed",
        "savetxt",
        "load",
        "loadtxt",
        "genfromtxt",
        "_frames",
        "_custom",
        "_valid_pos",
    }
)

STARTER_SCRIPTS: list[dict[str, str]] = [
    {
        "id": "dual_momentum_rotation.py",
        "title": "12-1 双动量多股轮动（含现金避险）",
        "description": "每 21 个交易日按 12-1 月动量对标的池排序并持有前 2 只，绝对动量转负自动转现金；默认 5,000 美元、长桥费率与整股/整手取整。",
        "code": '''"""12-1 双动量多股轮动（示范策略：自由选股 + 动态现金 + 自定义绘图线）"""

UNIVERSE = ["NVDA.US", "MSFT.US", "AAPL.US", "QQQ.US", "GLD.US"]
WARMUP_BARS = 60
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "slippage_mode": "none",
    "benchmark": "SPY.US",
}


def on_bar(ctx):
    # 每 21 个交易日调仓一次（非调仓日返回 None 让既有股数自然漂移，避免逐日虚假再平衡）
    if ctx.index % 21 != 0:
        return None

    scored = []
    for sym in ctx.available_symbols:
        hist = ctx.history(sym, window=130, cols=["close"])
        if len(hist) < 126:
            continue
        c = hist["close"].to_numpy(dtype=float)
        mom_6_1 = c[-21] / c[-126] - 1.0
        abs_6m = c[-1] / c[-126] - 1.0
        scored.append((mom_6_1, abs_6m, sym))

    scored.sort(reverse=True)
    chosen = [sym for mom, abs_r, sym in scored[:2] if mom > 0 and abs_r > 0]
    w = {s: (1.0 / len(chosen) if s in chosen else 0.0) for s in ctx.symbols}
    top_mom = round(scored[0][0] * 100.0, 2) if scored else 0.0
    return {
        "weights": w,
        "reasons": {s: ("双动量前2入选" if w[s] > 0 else "轮出/现金避险") for s in ctx.symbols},
        "plot": {"领涨6-1动量%": top_mom, "目标总仓位%": round(sum(w.values()) * 100.0, 1)},
    }
''',
    },
    {
        "id": "vol_managed_trend.py",
        "title": "自建 EMA 趋势 + 波动率目标控仓",
        "description": "在 compute_indicators 中自建 EMA20/EMA60 与 20 日波动率指标，趋势向上时按 18% 目标年化波动连续缩放仓位。",
        "code": '''"""自建 EMA 趋势 + 波动率目标动态控仓（示范策略：compute_indicators + 连续仓位）"""

import numpy as np
import pandas as pd

UNIVERSE = ["NVDA.US", "AAPL.US", "MSFT.US", "QQQ.US"]
WARMUP_BARS = 65
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "slippage_mode": "none",
    "benchmark": "QQQ.US",
}


def compute_indicators(data):
    out = {}
    for sym, df in data.items():
        c = df["close"].astype(float)
        ema20 = c.ewm(span=20, adjust=False).mean()
        ema60 = c.ewm(span=60, adjust=False).mean()
        ret = c.pct_change()
        hv20 = ret.rolling(20, min_periods=15).std(ddof=1) * np.sqrt(252.0)
        out[sym] = {"ema20": ema20.to_numpy(), "ema60": ema60.to_numpy(), "hv20": hv20.to_numpy()}
    return out


def on_bar(ctx):
    n = max(1, len(ctx.symbols))
    base_slot = 1.0 / n
    weights = {}
    avg_hv = []
    for sym in ctx.symbols:
        e20 = ctx.indicator(sym, "ema20")
        e60 = ctx.indicator(sym, "ema60")
        hv = ctx.indicator(sym, "hv20")
        if e20 is not None and e60 is not None and hv is not None and hv > 0.01 and e20 > e60:
            scale = min(1.0, 0.18 / hv)
            weights[sym] = round(base_slot * scale, 4)
            avg_hv.append(hv * 100.0)
        else:
            weights[sym] = 0.0
    return {
        "weights": weights,
        "plot": {
            "总仓位%": round(sum(weights.values()) * 100.0, 1),
            "组合均波%": round(float(np.mean(avg_hv)), 1) if avg_hv else 0.0,
        },
    }
''',
    },
    {
        "id": "macro_barbell_adaptive.py",
        "title": "宏观红灯感知 · 波浪通道哑铃自适应",
        "description": "直接读取系统预计算的宏观六分项红灯与波浪通道分位，在宏观逆风时自动降仓并把仓位向低波/防御资产倾斜。",
        "code": '''"""宏观红灯感知 + 波浪通道哑铃自适应（示范策略：调用内置波浪与宏观因果因子）"""

UNIVERSE = ["SPY.US", "QQQ.US", "GLD.US", "TLT.US"]
WARMUP_BARS = 40
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "benchmark": "60_40",
    "use_dtb3_rf": True,
    "cash_interest": True,
}


def on_bar(ctx):
    m = ctx.macro
    red_cnt = int(m.get("red_count", 0) or 0)
    macro_mult = 0.55 if (m.get("macro_headwind_flag") or red_cnt >= 4) else (0.80 if red_cnt >= 3 else 1.0)

    candidates = []
    for sym in ctx.available_symbols:
        ch = ctx.indicator(sym, "channel_pos_pct")
        c = ctx.close(sym)
        ma200 = ctx.indicator(sym, "ma200")
        if c is None or ma200 is None:
            continue
        # 站稳年线且未处于通道极度过热区
        if c > ma200 and (ch is None or ch < 85.0):
            candidates.append(sym)

    w = {s: (macro_mult / len(candidates) if s in candidates else 0.0) for s in ctx.symbols}
    return {
        "weights": w,
        "plot": {"宏观红灯数": red_cnt, "目标总仓位%": round(sum(w.values()) * 100.0, 1)},
    }
''',
    },
    {
        "id": "staged_tranche_entry.py",
        "title": "分批建仓与分批止盈（成交反馈）",
        "description": "演示 orders 显式单标的指令：按已成交批次对核心成长股分 3 批建仓，同时保留底仓 ETF 股数不动，盈利或破位后分 2 批退出。",
        "code": '''"""分批建仓与分批止盈（示范策略：orders 模式 + 真实模拟成交反馈）"""

UNIVERSE = ["NVDA.US", "QQQ.US"]
WARMUP_BARS = 60
CONFIG = {
    "initial_capital": 5000,
    "fee_model": "longbridge",
    "share_rounding": "lot",
    "benchmark": "SPY.US",
}


def on_bar(ctx):
    core, swing = "QQQ.US", "NVDA.US"
    orders = []

    # 1) 底仓 QQQ 首次建仓 30% 资金后长期持有，后续对 NVDA 下单不会误清 QQQ
    if ctx.shares(core) <= 0 and ctx.close(core) is not None and not ctx.state.get("core_done"):
        orders.append({
            "symbol": core,
            "side": "BUY",
            "equity_pct": 0.30,
            "tranche_id": "QQQ-CORE",
            "reason": "建立 QQQ 底仓",
        })
        ctx.state["core_done"] = True

    c = ctx.close(swing)
    ma20 = ctx.indicator(swing, "ma20")
    ma50 = ctx.indicator(swing, "ma50")
    if c is None or ma20 is None or ma50 is None:
        return {"orders": orders} if orders else None

    # 仅按已成交批次推进建仓，未成交不会跳过批次
    filled_buys = [tr for tr in ctx.tranches(swing) if tr["side"] == "BUY" and tr["filled_qty"] > 0]
    cycle_base = int(ctx.state.get("cycle_buy_offset", 0))
    stage = len(filled_buys) - cycle_base
    last_bar = int(ctx.state.get("last_order_bar", -999))

    if c > ma50 and stage < 3 and (ctx.index - last_bar) >= 10:
        # 三批预算按 20% / 20% / 25% 组合净值阶梯投入
        pct_map = [0.20, 0.20, 0.25]
        orders.append({
            "symbol": swing,
            "side": "BUY",
            "equity_pct": pct_map[stage],
            "tranche_id": f"NVDA-B{stage + 1}",
            "reason": f"站稳MA50第{stage + 1}批建仓",
        })
        ctx.state["last_order_bar"] = ctx.index
    elif ctx.shares(swing) > 0:
        avg_c = ctx.avg_cost(swing)
        gain_pct = (c / avg_c - 1.0) * 100.0 if avg_c > 0 else 0.0
        if gain_pct >= 25.0 and not ctx.state.get("tp1_done"):
            orders.append({
                "symbol": swing,
                "side": "SELL",
                "position_pct": 0.50,
                "tranche_id": "NVDA-TP1",
                "reason": "盈利超25%先兑现半仓",
            })
            ctx.state["tp1_done"] = True
        elif c < ma50:
            orders.append({
                "symbol": swing,
                "side": "SELL",
                "position_pct": 1.0,
                "tranche_id": "NVDA-EXIT",
                "reason": "跌破MA50清仓",
            })
            ctx.state["tp1_done"] = False
            ctx.state["cycle_buy_offset"] = len(filled_buys)
            ctx.state["last_order_bar"] = ctx.index

    return {
        "orders": orders,
        "plot": {
            "NVDA实际仓位%": round(ctx.actual_weight(swing) * 100.0, 1),
            "现金占比%": round((ctx.cash / ctx.equity) * 100.0, 1) if ctx.equity > 0 else 100.0,
        },
    }
''',
    },
]


class ScriptSecurityError(ValueError):
    """AST 静态安全审查或文件名路径安全校验失败。"""


def strategies_dir(base_dir: Path, *, strategies_root: Path | None = None) -> Path:
    d = strategies_root.resolve() if strategies_root is not None else (base_dir / "strategies")
    d.mkdir(parents=True, exist_ok=True)
    return d


def validate_script_filename(filename: str) -> str:
    clean = str(filename or "").strip()
    if not clean.endswith(".py"):
        clean = f"{clean}.py"
    if not SCRIPT_FILENAME_RE.match(clean):
        raise ScriptSecurityError("脚本文件名仅允许 1–64 位字母、数字、下划线或连字符，且以 .py 结尾")
    return clean


_ALLOWED_FEE_MODELS = {
    "longbridge",
    "longbridge_promo",
    "fixed_bps",
    "auto",
    "us_tiered",
    "hk_tiered",
    "cn_a_share",
    "custom",
}
_ALLOWED_ROUNDINGS = {"fractional", "whole", "lot"}
_ALLOWED_SLIPPAGES = {"none", "fixed_bps", "amihud"}
_ALLOWED_BENCHMARKS = {"SPY.US", "QQQ.US", "60_40"}
_ALLOWED_SESSIONS = {"regular_daily", "extended_24h"}
_TOP_LEVEL_CONFIG_MAP = {
    "INITIAL_CAPITAL": "initial_capital",
    "FEE_MODEL": "fee_model",
    "COST_BPS": "cost_bps",
    "SHARE_ROUNDING": "share_rounding",
    "SLIPPAGE_MODE": "slippage_mode",
    "SLIPPAGE_BPS": "slippage_bps",
    "BENCHMARK": "benchmark",
    "USE_DTB3_RF": "use_dtb3_rf",
    "CASH_INTEREST": "cash_interest",
    "QTY_STEP": "qty_step",
    "SESSION_MODE": "session_mode",
    "CUSTOM_FEE": "custom_fee",
    "CUSTOM_COMMISSION_BPS": "custom_commission_bps",
    "CUSTOM_MIN_FEE": "custom_min_fee",
    "CUSTOM_SELL_STAMP_BPS": "custom_sell_stamp_bps",
    "CUSTOM_PER_SHARE_FEE": "custom_per_share_fee",
}

_TRACKED_CONFIG_FIELDS: tuple[str, ...] = (
    "initial_capital",
    "fee_model",
    "cost_bps",
    "share_rounding",
    "qty_step",
    "slippage_mode",
    "slippage_bps",
    "benchmark",
    "use_dtb3_rf",
    "cash_interest",
    "custom_fee",
    "custom_commission_bps",
    "custom_min_fee",
    "custom_sell_stamp_bps",
    "custom_per_share_fee",
    "session_mode",
)


def _validate_script_config(raw: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """严格校验脚本 CONFIG 字典：合法字段保留原样，不支持或越界声明返回具体字段错误并阻断运行。"""
    out: dict[str, Any] = {}
    errors: list[dict[str, str]] = []

    known_keys = set(_TRACKED_CONFIG_FIELDS) | {"fee"}
    for raw_key, raw_val in raw.items():
        key = str(raw_key).strip().lower()
        if key not in known_keys:
            errors.append({"field": key, "message": f"脚本 CONFIG 包含引擎不支持的字段：{key}"})
            continue
        if key == "initial_capital":
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
                errors.append({"field": "initial_capital", "message": "initial_capital 必须为有效数值（100 ~ 100,000,000）"})
            elif float(raw_val) < 100.0 or float(raw_val) > 100_000_000.0:
                errors.append({"field": "initial_capital", "message": "initial_capital 超出范围 [100, 100,000,000]"})
            else:
                out["initial_capital"] = float(raw_val)
        elif key == "fee_model":
            if not isinstance(raw_val, str) or raw_val.strip().lower() not in _ALLOWED_FEE_MODELS:
                errors.append(
                    {
                        "field": "fee_model",
                        "message": f"不支持的 fee_model：{raw_val!r}（可选：{', '.join(sorted(_ALLOWED_FEE_MODELS))}）",
                    }
                )
            else:
                out["fee_model"] = raw_val.strip().lower()
        elif key == "cost_bps":
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
                errors.append({"field": "cost_bps", "message": "cost_bps 必须为 0 ~ 100 之间的数值"})
            elif float(raw_val) < 0.0 or float(raw_val) > 100.0:
                errors.append({"field": "cost_bps", "message": "cost_bps 超出范围 [0, 100]"})
            else:
                out["cost_bps"] = float(raw_val)
        elif key == "share_rounding":
            if not isinstance(raw_val, str) or raw_val.strip().lower() not in _ALLOWED_ROUNDINGS:
                errors.append(
                    {
                        "field": "share_rounding",
                        "message": f"不支持的 share_rounding：{raw_val!r}（可选：lot / whole / fractional）",
                    }
                )
            else:
                out["share_rounding"] = raw_val.strip().lower()
        elif key == "qty_step":
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
                errors.append({"field": "qty_step", "message": "qty_step 必须为 0 ~ 1 之间的数值"})
            elif float(raw_val) < 0.0 or float(raw_val) > 1.0:
                errors.append({"field": "qty_step", "message": "qty_step 超出范围 [0, 1]"})
            else:
                out["qty_step"] = float(raw_val)
        elif key == "slippage_mode":
            if not isinstance(raw_val, str) or raw_val.strip().lower() not in _ALLOWED_SLIPPAGES:
                errors.append(
                    {
                        "field": "slippage_mode",
                        "message": f"不支持的 slippage_mode：{raw_val!r}（可选：none / fixed_bps / amihud）",
                    }
                )
            else:
                out["slippage_mode"] = raw_val.strip().lower()
        elif key == "slippage_bps":
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
                errors.append({"field": "slippage_bps", "message": "slippage_bps 必须为 0 ~ 50 之间的数值"})
            elif float(raw_val) < 0.0 or float(raw_val) > 50.0:
                errors.append({"field": "slippage_bps", "message": "slippage_bps 超出范围 [0, 50]"})
            else:
                out["slippage_bps"] = float(raw_val)
        elif key == "benchmark":
            if not isinstance(raw_val, str):
                errors.append({"field": "benchmark", "message": "benchmark 必须为字符串（SPY.US / QQQ.US / 60_40）"})
            else:
                bm_raw = raw_val.strip().upper()
                bm = {"SPY": "SPY.US", "QQQ": "QQQ.US", "60/40": "60_40"}.get(bm_raw, bm_raw)
                if bm not in _ALLOWED_BENCHMARKS:
                    errors.append({"field": "benchmark", "message": f"不支持的 benchmark：{raw_val!r}"})
                else:
                    out["benchmark"] = bm
        elif key in ("use_dtb3_rf", "cash_interest"):
            if not isinstance(raw_val, bool):
                errors.append({"field": key, "message": f"{key} 必须为布尔值 True / False"})
            else:
                out[key] = raw_val
        elif key == "session_mode":
            if not isinstance(raw_val, str) or raw_val.strip().lower() not in _ALLOWED_SESSIONS:
                errors.append(
                    {
                        "field": "session_mode",
                        "message": f"不支持的 session_mode：{raw_val!r}（当前仅支持 regular_daily）",
                    }
                )
            else:
                out["session_mode"] = raw_val.strip().lower()
        elif key in ("custom_fee", "fee"):
            cleaned_cf, cf_errs = validate_custom_fee(raw_val)
            errors.extend(cf_errs)
            if cleaned_cf:
                out["custom_fee"] = cleaned_cf
        elif key in ("custom_commission_bps", "custom_min_fee", "custom_sell_stamp_bps", "custom_per_share_fee"):
            hi = 5.0 if key == "custom_per_share_fee" else 200.0
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
                errors.append({"field": key, "message": f"{key} 必须为有效数值"})
            elif float(raw_val) < 0.0 or float(raw_val) > hi:
                errors.append({"field": key, "message": f"{key} 超出范围 [0, {hi}]"})
            else:
                out[key] = float(raw_val)

    return out, errors


def _extract_config_literal(tree: ast.Module) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """安全提取脚本顶层 CONFIG = {...} 字典及同名大写常量（严格 ast.literal_eval 并返回校验错误）。"""
    top_consts: dict[str, Any] = {}
    cfg_dict: dict[str, Any] = {}
    parse_errors: list[dict[str, str]] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for tgt in node.targets:
            if not isinstance(tgt, ast.Name):
                continue
            if tgt.id == "CONFIG":
                if not isinstance(node.value, ast.Dict):
                    parse_errors.append({"field": "CONFIG", "message": "CONFIG 必须为字面量字典对象 {...}"})
                    continue
                try:
                    parsed = ast.literal_eval(node.value)
                    if isinstance(parsed, dict):
                        for k, v in parsed.items():
                            if isinstance(k, str):
                                cfg_dict[k.strip().lower()] = v
                            else:
                                parse_errors.append({"field": "CONFIG", "message": "CONFIG 的键必须为字符串"})
                except (ValueError, TypeError):
                    parse_errors.append({"field": "CONFIG", "message": "CONFIG 仅支持静态字面量，禁止包含动态表达式"})
            elif tgt.id in _TOP_LEVEL_CONFIG_MAP:
                try:
                    top_consts[_TOP_LEVEL_CONFIG_MAP[tgt.id]] = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    parse_errors.append(
                        {"field": _TOP_LEVEL_CONFIG_MAP[tgt.id], "message": f"{tgt.id} 必须为静态字面量"}
                    )
    merged = {**top_consts, **cfg_dict}
    valid_cfg, val_errors = _validate_script_config(merged)
    return valid_cfg, [*parse_errors, *val_errors]


def extract_script_metadata(code: str) -> dict[str, Any]:
    """无异常提取脚本声明的 UNIVERSE、CONFIG 与校验错误（供列表、读取与前端回显使用）。"""
    try:
        tree = ast.parse(str(code or ""), mode="exec")
    except SyntaxError as exc:
        return {
            "declared_universe": [],
            "declared_config": {},
            "declared_config_errors": [{"field": "syntax", "message": f"第 {exc.lineno} 行语法错误：{exc.msg}"}],
        }
    declared_cfg, cfg_errors = _extract_config_literal(tree)
    return {
        "declared_universe": _extract_universe_literal(tree),
        "declared_config": declared_cfg,
        "declared_config_errors": cfg_errors,
    }


def resolve_script_config_with_sources(
    request: PythonStrategyRunRequest,
    declared_config: dict[str, Any],
) -> tuple[PythonStrategyRunRequest, dict[str, Any], dict[str, str]]:
    """逐字段合并优先级：用户显式覆盖（request.model_fields_set）> 脚本 CONFIG 声明 > 系统默认值。

    同时返回 (合并后请求, 生效配置字典, 逐字段来源字典 {'override' | 'script' | 'default'})。
    """
    explicit = set(request.model_fields_set)
    updates: dict[str, Any] = {}
    sources: dict[str, str] = {}

    for field in _TRACKED_CONFIG_FIELDS:
        if field in explicit:
            sources[field] = "override"
        elif field in declared_config and hasattr(request, field):
            updates[field] = declared_config[field]
            sources[field] = "script"
        else:
            sources[field] = "default"

    # 若脚本声明了 custom_fee 但未显式指定 fee_model，且用户也没覆盖 fee_model，自动激活 custom
    if (
        "custom_fee" in declared_config
        and "fee_model" not in declared_config
        and "fee_model" not in explicit
    ):
        updates["fee_model"] = "custom"
        sources["fee_model"] = "script"

    merged = request.model_copy(update=updates) if updates else request
    # 切换费率模型后仅应用当前模型参数：非 custom 模型不携带残留 custom_fee
    if merged.fee_model != "custom" and merged.custom_fee is not None:
        merged = merged.model_copy(update={"custom_fee": None})

    effective_config = {
        field: getattr(merged, field)
        for field in _TRACKED_CONFIG_FIELDS
        if hasattr(merged, field)
    }
    return merged, effective_config, sources


def apply_script_config_defaults(
    request: PythonStrategyRunRequest,
    declared_config: dict[str, Any],
) -> PythonStrategyRunRequest:
    """兼容旧调用：返回合并后的请求对象。"""
    merged, _, _ = resolve_script_config_with_sources(request, declared_config)
    return merged


def _extract_universe_literal(tree: ast.Module) -> list[str]:
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "UNIVERSE":
                    if isinstance(node.value, (ast.List, ast.Tuple)):
                        out = []
                        for elt in node.value.elts:
                            if isinstance(elt, ast.Constant) and isinstance(elt.value, str) and elt.value.strip():
                                out.append(normalize_symbol(elt.value))
                        return list(dict.fromkeys(out))[:30]
    return []


def validate_python_script_ast(code: str) -> dict[str, Any]:
    """前置 AST 安全审查：严格限制导入白名单、拦截系统/文件/网络 IO 与反射逃逸。"""
    text = str(code or "")
    if not text.strip():
        raise ScriptSecurityError("策略脚本不能为空")
    if len(text) > 60_000:
        raise ScriptSecurityError("策略脚本长度超过上限（60,000 字符）")
    try:
        tree = ast.parse(text, mode="exec")
    except SyntaxError as exc:
        raise ScriptSecurityError(f"Python 语法错误（第 {exc.lineno} 行）：{exc.msg}") from exc

    has_on_bar = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "on_bar":
            has_on_bar = True
        elif isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in ALLOWED_ROOT_IMPORTS and not any(
                    alias.name == p or alias.name.startswith(p + ".") for p in ALLOWED_EXACT_IMPORTS
                ):
                    raise ScriptSecurityError(f"安全沙箱禁止导入模块：{alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level != 0 or not node.module:
                raise ScriptSecurityError("安全沙箱禁止相对导入")
            root = node.module.split(".")[0]
            if root not in ALLOWED_ROOT_IMPORTS and not any(
                node.module == p or node.module.startswith(p + ".") for p in ALLOWED_EXACT_IMPORTS
            ):
                raise ScriptSecurityError(f"安全沙箱禁止导入模块：{node.module}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                raise ScriptSecurityError(f"安全沙箱禁止调用内置函数：{node.func.id}()")
        elif isinstance(node, ast.Attribute):
            if (node.attr.startswith("__") and node.attr.endswith("__")) or node.attr in FORBIDDEN_ATTRS:
                raise ScriptSecurityError(f"安全沙箱禁止访问敏感属性：{node.attr}")

    if not has_on_bar:
        raise ScriptSecurityError("策略脚本必须定义入口函数 def on_bar(ctx):")

    universe = _extract_universe_literal(tree)
    declared_config, declared_config_errors = _extract_config_literal(tree)
    return {
        "valid": True,
        "declared_universe": universe,
        "declared_config": declared_config,
        "declared_config_errors": declared_config_errors,
        "code_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
    }


def list_local_scripts(base_dir: Path, *, strategies_root: Path | None = None) -> dict[str, Any]:
    sdir = strategies_dir(base_dir, strategies_root=strategies_root)
    files: list[dict[str, Any]] = []
    for p in sorted(sdir.glob("*.py")):
        if not p.is_file() or p.is_symlink() or not SCRIPT_FILENAME_RE.match(p.name):
            continue
        try:
            text = p.read_text(encoding="utf-8")
            stat = p.stat()
            first_doc = ""
            meta = {"declared_universe": [], "declared_config": {}, "declared_config_errors": []}
            try:
                mod = ast.parse(text)
                first_doc = (ast.get_docstring(mod) or "").splitlines()[0].strip() if ast.get_docstring(mod) else ""
                d_cfg, d_errs = _extract_config_literal(mod)
                meta = {
                    "declared_universe": _extract_universe_literal(mod),
                    "declared_config": d_cfg,
                    "declared_config_errors": d_errs,
                }
            except SyntaxError:
                first_doc = ""
            files.append(
                {
                    "filename": p.name,
                    "size_bytes": int(stat.st_size),
                    "updated_at": float(stat.st_mtime),
                    "code_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
                    "summary": first_doc,
                    "declared_universe": meta["declared_universe"],
                    "declared_config": meta["declared_config"],
                    "declared_config_errors": meta["declared_config_errors"],
                }
            )
        except OSError:
            continue
    enriched_starters = []
    for st in STARTER_SCRIPTS:
        st_meta = extract_script_metadata(st["code"])
        enriched_starters.append(
            {
                **st,
                "declared_universe": st_meta["declared_universe"],
                "declared_config": st_meta["declared_config"],
                "declared_config_errors": st_meta["declared_config_errors"],
            }
        )
    return {
        "directory": str(sdir),
        "files": files,
        "starters": enriched_starters,
    }


def read_local_script(base_dir: Path, filename: str, *, strategies_root: Path | None = None) -> dict[str, Any]:
    clean = validate_script_filename(filename)
    sdir = strategies_dir(base_dir, strategies_root=strategies_root).resolve()
    path = (sdir / clean).resolve()
    if path.parent != sdir or not path.is_file():
        raise FileNotFoundError(f"未找到本地策略脚本：{clean}")
    text = path.read_text(encoding="utf-8")
    meta = extract_script_metadata(text)
    return {
        "filename": clean,
        "path": str(path),
        "code": text,
        "code_hash": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
        "updated_at": float(path.stat().st_mtime),
        "declared_universe": meta["declared_universe"],
        "declared_config": meta["declared_config"],
        "declared_config_errors": meta["declared_config_errors"],
    }


def save_local_script(
    base_dir: Path,
    filename: str,
    code: str,
    *,
    overwrite: bool = True,
    strategies_root: Path | None = None,
) -> dict[str, Any]:
    clean = validate_script_filename(filename)
    info = validate_python_script_ast(code)
    sdir = strategies_dir(base_dir, strategies_root=strategies_root).resolve()
    path = (sdir / clean).resolve()
    if path.parent != sdir:
        raise ScriptSecurityError("非法脚本路径")
    if path.exists() and not overwrite:
        raise FileExistsError(f"策略脚本已存在：{clean}")
    path.write_text(code, encoding="utf-8")
    return {
        "filename": clean,
        "path": str(path),
        "code_hash": info["code_hash"],
        "declared_universe": info["declared_universe"],
        "declared_config": info["declared_config"],
        "declared_config_errors": info["declared_config_errors"],
    }


def delete_local_script(base_dir: Path, filename: str, *, strategies_root: Path | None = None) -> bool:
    clean = validate_script_filename(filename)
    sdir = strategies_dir(base_dir, strategies_root=strategies_root).resolve()
    path = (sdir / clean).resolve()
    if path.parent != sdir or not path.is_file():
        return False
    path.unlink()
    return True


def resolve_script_source(
    base_dir: Path,
    *,
    script_file: str | None = None,
    script_code: str | None = None,
    strategies_root: Path | None = None,
) -> tuple[str, str, str]:
    """返回 (source_code, display_file_or_inline, code_hash)。"""
    if script_code and script_code.strip():
        code = script_code
        label = script_file or "inline_strategy.py"
    elif script_file:
        rec = read_local_script(base_dir, script_file, strategies_root=strategies_root)
        code = rec["code"]
        label = rec["filename"]
    else:
        raise ScriptSecurityError("请提供本地脚本文件名或策略代码")
    info = validate_python_script_ast(code)
    return code, label, info["code_hash"]


def _serialize_prepared_for_worker(
    prepared_map: dict[str, PreparedSymbolData],
    symbols: list[str],
    cutoff_date: str | None = None,
) -> dict[str, dict[str, list[Any]]]:
    """将统一只读 DataPortal 指标打包为按符号索引的纯基础列字典，供沙箱子进程零依赖读取。"""
    out: dict[str, dict[str, list[Any]]] = {}
    base_cols = (
        "open", "high", "low", "close", "volume",
        "ma20", "ma50", "ma200", "ema20", "ema50",
        "rsi", "macd", "macd_signal", "macd_hist", "atr",
        "bb_lower", "bb_middle", "bb_upper", "vwap", "rvol", "score",
    )
    wave_cols = (
        "channel_pos_pct", "channel_upper", "channel_mid", "channel_lower",
        "trend_direction", "breakout_level", "last_confirmed_low", "invalidation_level",
    )
    acad_cols = (
        "high_52w_ratio", "residual_mom_z",
        "yang_zhang_hv10_pct", "yang_zhang_hv20_pct", "yang_zhang_hv60_pct",
        "vol_accel_ratio", "info_discreteness", "max5_21d_pct", "realized_skew_60d", "amihud_20d",
    )

    for sym in symbols:
        prep = prepared_map[sym]
        df = prep.frame
        dates = prep.dates
        if cutoff_date is not None:
            keep_n = sum(1 for d in dates if d <= cutoff_date)
        else:
            keep_n = len(dates)
        rec: dict[str, list[Any]] = {"date": list(dates[:keep_n])}
        for col in base_cols:
            if col in df.columns:
                vals = pd.to_numeric(df[col].iloc[:keep_n], errors="coerce").to_numpy(dtype=float)
                rec[col] = [float(x) if math.isfinite(x) else None for x in vals]
        # 兼容别名（bb_low/bb_mid/bb_high）
        if "bb_lower" in rec:
            rec["bb_low"] = rec["bb_lower"]
        if "bb_middle" in rec:
            rec["bb_mid"] = rec["bb_middle"]
        if "bb_upper" in rec:
            rec["bb_high"] = rec["bb_upper"]
        if prep.wave is not None and not prep.wave.empty:
            for col in wave_cols:
                if col in prep.wave.columns:
                    sub = prep.wave[col].iloc[:keep_n].tolist()
                    rec[col] = [
                        (float(x) if isinstance(x, (int, float, np.number)) and math.isfinite(float(x)) else (str(x) if isinstance(x, str) else None))
                        for x in sub
                    ]
            if "invalidation_level" in rec:
                rec["invalidation_price"] = rec["invalidation_level"]
        if prep.academic is not None and not prep.academic.empty:
            for col in acad_cols:
                if col in prep.academic.columns:
                    vals = pd.to_numeric(prep.academic[col].iloc[:keep_n], errors="coerce").to_numpy(dtype=float)
                    rec[col] = [float(x) if math.isfinite(x) else None for x in vals]
            if "yang_zhang_hv60_pct" in rec:
                rec["yang_zhang_hv60"] = [
                    (round(v / 100.0, 6) if v is not None else None) for v in rec["yang_zhang_hv60_pct"]
                ]
        out[sym] = rec
    return out


_ACTIVE_WORKERS_LOCK = threading.Lock()
_ACTIVE_WORKERS: set[subprocess.Popen] = set()


def terminate_active_workers() -> int:
    """服务退出时立即终止仍在运行的沙箱子进程，避免拖住托盘或进程退出。"""
    with _ACTIVE_WORKERS_LOCK:
        procs = list(_ACTIVE_WORKERS)
    killed = 0
    for proc in procs:
        if proc.poll() is not None:
            continue
        try:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
            killed += 1
        except OSError:
            pass
    return killed


def _invoke_worker_subprocess(
    payload: dict[str, Any],
    *,
    timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    """在独立短生命周期隔离子进程中运行策略脚本，超时强杀并剥离全部敏感环境变量。"""
    repo_root = str(Path(__file__).resolve().parent.parent)

    with tempfile.TemporaryDirectory(prefix="sd_py_strat_") as td:
        env = strategy_worker_environment(td)
        env["PYTHONPATH"] = repo_root + (";" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        in_p = Path(td) / "in.pkl"
        out_p = Path(td) / "out.json"
        with in_p.open("wb") as fh:
            pickle.dump(payload, fh, protocol=pickle.HIGHEST_PROTOCOL)

        cmd = [sys.executable, "-m", "signaldesk._script_worker", str(in_p), str(out_p)]
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "env": env,
            "cwd": td,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
        except OSError as exc:
            return {"ok": False, "error": f"启动沙箱子进程失败：{exc}"}

        with _ACTIVE_WORKERS_LOCK:
            _ACTIVE_WORKERS.add(proc)
        try:
            stdout_txt, stderr_txt = proc.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.communicate(timeout=2.0)
            except Exception:
                pass
            return {"ok": False, "error": f"策略脚本执行超时（>{timeout_seconds:.0f}s），已被安全沙箱终止"}
        finally:
            with _ACTIVE_WORKERS_LOCK:
                _ACTIVE_WORKERS.discard(proc)

        if not out_p.exists():
            err_txt = (stderr_txt or stdout_txt or "").strip()[-400:]
            return {"ok": False, "error": f"策略沙箱异常退出（code={proc.returncode}）：{err_txt}"}
        try:
            return json.loads(out_p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return {"ok": False, "error": f"解析沙箱输出失败：{exc}"}


def _exec_cfg_to_dict(cfg: ExecutionConfig) -> dict[str, Any]:
    return {
        "initial_capital": float(cfg.initial_capital),
        "fee_model": cfg.fee_model,
        "cost_bps": float(cfg.cost_bps),
        "share_rounding": cfg.share_rounding,
        "slippage_mode": cfg.slippage_mode,
        "slippage_bps": float(cfg.slippage_bps),
        "use_dtb3_rf": bool(cfg.use_dtb3_rf),
        "cash_interest": bool(cfg.cash_interest),
        "qty_step": float(cfg.qty_step),
        "custom_commission_bps": float(cfg.custom_commission_bps),
        "custom_min_fee": float(cfg.custom_min_fee),
        "custom_sell_stamp_bps": float(cfg.custom_sell_stamp_bps),
        "custom_per_share_fee": float(cfg.custom_per_share_fee),
        "custom_fee": dict(cfg.custom_fee) if cfg.custom_fee else None,
    }


def _array_map_to_lists(arr_map: dict[str, np.ndarray] | None) -> dict[str, list[float | None]]:
    if not arr_map:
        return {}
    out: dict[str, list[float | None]] = {}
    for sym, arr in arr_map.items():
        out[sym] = [float(x) if math.isfinite(float(x)) else None for x in arr.tolist()]
    return out


def _hydrate_sim_arrays(sim: dict[str, Any]) -> dict[str, Any]:
    out = dict(sim)
    for k in ("nav", "capital_curve", "exposure"):
        if k in out and not isinstance(out[k], np.ndarray):
            out[k] = np.asarray(out[k], dtype=float)
    return out


def _actions_equal(a: dict[str, Any] | None, b: dict[str, Any] | None) -> tuple[bool, float]:
    if a is None and b is None:
        return True, 0.0
    if (a is None) != (b is None):
        return False, 1.0
    assert a is not None and b is not None
    if a.get("kind") != b.get("kind"):
        return False, 1.0
    if a.get("kind") == "weights":
        wa = a.get("weights") or {}
        wb = b.get("weights") or {}
        keys = set(wa.keys()) | set(wb.keys())
        max_d = 0.0
        for k in keys:
            d = abs(float(wa.get(k, 0.0)) - float(wb.get(k, 0.0)))
            if d > max_d:
                max_d = d
        return max_d <= 1e-12, max_d
    # orders 模式逐字段精确比对
    oa = a.get("orders") or []
    ob = b.get("orders") or []
    if len(oa) != len(ob):
        return False, 1.0
    for xa, xb in zip(oa, ob):
        if xa != xb:
            return False, 1.0
    return True, 0.0


def run_causality_check(
    code: str,
    dates: list[str],
    symbols: list[str],
    prepared_map: dict[str, PreparedSymbolData],
    macro_by_date: dict[str, dict[str, Any]],
    *,
    full_weights: list[dict[str, float] | None] | None = None,
    full_actions: list[dict[str, Any] | None] | None = None,
    full_indicator_digest: dict[str, dict[str, list[float | None]]] | None = None,
    exec_cfg: ExecutionConfig | None = None,
    amihud_by_sym: dict[str, list[float | None]] | None = None,
    adv20_by_sym: dict[str, list[float | None]] | None = None,
    rf_daily_list: list[float] | None = None,
    lot_sizes: dict[str, int] | None = None,
    warmup_bars: int = 0,
    timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    """自动尾部截断零未来函数体检：截断 K 日之后全部未来 K 线重跑，断言 [0..K] 指令、成交与指标完全一致。"""
    n = len(dates)
    if n < 30:
        return {"checked": False, "passed": False, "reason": "样本少于 30 个交易日，无法执行因果体检"}

    min_cut = max(20, int(warmup_bars) + 25)
    if min_cut >= n - 5:
        return {
            "checked": False,
            "passed": False,
            "reason": f"样本扣除预热期（{warmup_bars} 根）后不足，无法完成零未来函数截断校验",
        }
    cut_idx = max(min_cut, min(n - 10, int(n * 0.65)))
    cut_date = dates[cut_idx]
    cfg_dict = _exec_cfg_to_dict(exec_cfg or ExecutionConfig())

    if (full_actions is None and full_weights is None) or full_indicator_digest is None:
        full_payload = {
            "code": code,
            "dates": dates,
            "symbols": symbols,
            "frames": _serialize_prepared_for_worker(prepared_map, symbols),
            "macro_by_date": macro_by_date,
            "eval_start_idx": 0,
            "eval_end_idx": n - 1,
            "exec_cfg": cfg_dict,
            "amihud_by_sym": amihud_by_sym,
            "adv20_by_sym": adv20_by_sym,
            "rf_daily_list": rf_daily_list,
            "lot_sizes": lot_sizes,
            "return_indicator_digest": True,
        }
        full_res = _invoke_worker_subprocess(full_payload, timeout_seconds=timeout_seconds)
        if not full_res.get("ok"):
            return {"checked": True, "passed": False, "cut_date": cut_date, "reason": full_res.get("error", "全量执行失败")}
        full_actions = full_res.get("actions_by_day")
        full_weights = full_res.get("weights_by_day")
        full_indicator_digest = full_res.get("indicator_digest") or {}
        if warmup_bars == 0 and int(full_res.get("warmup_bars") or 0) > 0:
            warmup_bars = int(full_res["warmup_bars"])
            cut_idx = max(max(20, warmup_bars + 25), cut_idx)
            if cut_idx >= n - 5:
                return {"checked": False, "passed": False, "reason": "有效样本扣除预热期后不足，无法完成因果体检"}
            cut_date = dates[cut_idx]

    cut_dates = dates[: cut_idx + 1]
    cut_macro = {d: v for d, v in macro_by_date.items() if d <= cut_date}
    cut_ami = {s: vals[: cut_idx + 1] for s, vals in (amihud_by_sym or {}).items()} if amihud_by_sym else None
    cut_adv = {s: vals[: cut_idx + 1] for s, vals in (adv20_by_sym or {}).items()} if adv20_by_sym else None
    cut_rf = rf_daily_list[: cut_idx + 1] if rf_daily_list else None
    cut_payload = {
        "code": code,
        "dates": cut_dates,
        "symbols": symbols,
        "frames": _serialize_prepared_for_worker(prepared_map, symbols, cutoff_date=cut_date),
        "macro_by_date": cut_macro,
        "eval_start_idx": 0,
        "eval_end_idx": len(cut_dates) - 1,
        "exec_cfg": cfg_dict,
        "amihud_by_sym": cut_ami,
        "adv20_by_sym": cut_adv,
        "rf_daily_list": cut_rf,
        "lot_sizes": lot_sizes,
        "return_indicator_digest": True,
    }
    cut_res = _invoke_worker_subprocess(cut_payload, timeout_seconds=timeout_seconds)
    if not cut_res.get("ok"):
        return {"checked": True, "passed": False, "cut_date": cut_date, "reason": f"截断重跑失败：{cut_res.get('error', '')}"}

    cut_actions: list[dict[str, Any] | None] = cut_res.get("actions_by_day") or []
    cut_ind: dict[str, dict[str, list[float | None]]] = cut_res.get("indicator_digest") or {}
    first_diff: dict[str, Any] | None = None
    max_diff = 0.0
    any_nonzero_action = False
    any_ind_checked = False

    # 1) 校验 compute_indicators 输出在截断前逐日一致
    for s in symbols:
        f_cols = (full_indicator_digest or {}).get(s) or {}
        c_cols = cut_ind.get(s) or {}
        for cname, c_vals in c_cols.items():
            f_vals = f_cols.get(cname) or []
            lim = min(len(f_vals), len(c_vals))
            for k in range(lim):
                fa, fb = f_vals[k], c_vals[k]
                if fa is None and fb is None:
                    continue
                any_ind_checked = True
                if (fa is None) != (fb is None):
                    max_diff = max(max_diff, 1.0)
                    if first_diff is None:
                        first_diff = {
                            "date": prepared_map[s].dates[k] if k < len(prepared_map[s].dates) else cut_date,
                            "symbol": f"{s}({cname})",
                            "full_weight": fa if fa is not None else -1.0,
                            "cut_weight": fb if fb is not None else -1.0,
                            "diff": 1.0,
                        }
                    break
                diff = abs(float(fa) - float(fb))
                if diff > max_diff:
                    max_diff = diff
                if diff > 1e-9 and first_diff is None:
                    first_diff = {
                        "date": prepared_map[s].dates[k] if k < len(prepared_map[s].dates) else cut_date,
                        "symbol": f"{s}({cname})",
                        "full_weight": round(float(fa), 6),
                        "cut_weight": round(float(fb), 6),
                        "diff": round(diff, 6),
                    }
                    break

    # 2) 校验每日输出指令（兼容 weights 与 orders 两种模式）
    eff_full_actions: list[dict[str, Any] | None]
    if full_actions is not None:
        eff_full_actions = full_actions
    else:
        eff_full_actions = [
            ({"kind": "weights", "weights": w} if w is not None else None)
            for w in (full_weights or [])
        ]

    for t in range(len(cut_dates)):
        af = eff_full_actions[t] if t < len(eff_full_actions) else None
        ac = cut_actions[t] if t < len(cut_actions) else None
        if af is not None:
            if af.get("kind") == "orders" and af.get("orders"):
                any_nonzero_action = True
            elif af.get("kind") == "weights" and any(float(v) > 1e-9 for v in (af.get("weights") or {}).values()):
                any_nonzero_action = True
        if ac is not None:
            if ac.get("kind") == "orders" and ac.get("orders"):
                any_nonzero_action = True
            elif ac.get("kind") == "weights" and any(float(v) > 1e-9 for v in (ac.get("weights") or {}).values()):
                any_nonzero_action = True
        same, d_val = _actions_equal(af, ac)
        if d_val > max_diff:
            max_diff = d_val
        if not same and first_diff is None:
            first_diff = {
                "date": cut_dates[t],
                "symbol": symbols[0],
                "full_weight": round(sum((af or {}).get("weights", {}).values()), 6) if (af and af.get("kind") == "weights") else (len((af or {}).get("orders", [])) if af else 0.0),
                "cut_weight": round(sum((ac or {}).get("weights", {}).values()), 6) if (ac and ac.get("kind") == "weights") else (len((ac or {}).get("orders", [])) if ac else 0.0),
                "diff": round(d_val, 6),
            }

    if first_diff is None and (not any_nonzero_action) and (not any_ind_checked):
        return {
            "checked": False,
            "passed": False,
            "cut_date": cut_date,
            "checked_days": len(cut_dates),
            "reason": f"截断日 {cut_date} 前策略全程空仓且无自定义指标输出，无法确认是否存在未来函数",
        }

    passed = first_diff is None
    return {
        "checked": True,
        "passed": passed,
        "cut_date": cut_date,
        "checked_days": len(cut_dates),
        "max_diff": round(max_diff, 12),
        "first_diff": first_diff,
        "reason": (
            f"零未来函数体检通过（截断 {cut_date} 前 {len(cut_dates)} 个交易日指令、成交与指标完全一致）"
            if passed
            else f"检测到未来函数泄露：首次偏移发生于 {first_diff['date']} {first_diff['symbol']}（全量 {first_diff['full_weight']} vs 截断 {first_diff['cut_weight']}）"
        ),
    }


def run_python_strategy(
    request: PythonStrategyRunRequest,
    base_dir: Path,
    frames_by_symbol: dict[str, pd.DataFrame],
    *,
    strategies_root: Path | None = None,
    benchmark_frames: dict[str, pd.DataFrame] | None = None,
    fred_bundle: dict | None = None,
    names_by_symbol: dict[str, str] | None = None,
    lot_sizes: dict[str, int] | None = None,
    timeout_seconds: float = 15.0,
    progress_cb: Callable[[int, str, str], None] | None = None,
) -> dict[str, Any]:
    """端到端运行自由 Python 策略脚本：AST 审查 → DataPortal → 子进程沙箱 → 自动因果体检 → 真实资金撮合。"""
    def _emit(pct: int, stage: str, detail: str) -> None:
        if progress_cb is not None:
            try:
                progress_cb(int(pct), stage, detail)
            except Exception:
                pass

    try:
        code, script_label, code_hash = resolve_script_source(
            base_dir,
            script_file=request.script_file,
            script_code=request.script_code,
            strategies_root=strategies_root,
        )
        ast_info = validate_python_script_ast(code)
        cfg_errors = ast_info.get("declared_config_errors") or []
        if cfg_errors:
            err_desc = "；".join(f"{e['field']}: {e['message']}" for e in cfg_errors[:4])
            return {
                "available": False,
                "reason": f"脚本 CONFIG 声明存在无效配置，已阻止运行：{err_desc}",
                "config_errors": cfg_errors,
            }
        request, effective_config, config_sources = resolve_script_config_with_sources(
            request, ast_info.get("declared_config") or {}
        )
        if request.custom_fee is not None:
            cleaned_cf, cf_errs = validate_custom_fee(request.custom_fee)
            if cf_errs:
                err_desc = "；".join(f"{e['field']}: {e['message']}" for e in cf_errs[:4])
                return {"available": False, "reason": f"自定义费率参数无效：{err_desc}", "config_errors": cf_errs}
            request = request.model_copy(update={"custom_fee": cleaned_cf or None})
            effective_config["custom_fee"] = request.custom_fee
    except (ScriptSecurityError, FileNotFoundError) as exc:
        return {"available": False, "reason": str(exc)}

    if request.session_mode == "extended_24h":
        return {
            "available": False,
            "reason": (
                "当前免费免代理公开数据源（东方财富/腾讯）仅提供常规盘前复权日线，缺少历史 23h/盘前/盘后/夜盘分时 K 线；"
                "系统严禁用日线或实时快照伪造盘外成交，请保持 regular_daily 常规盘日线模式。"
            ),
            "effective_config": effective_config,
            "config_sources": config_sources,
        }

    bm_frames = benchmark_frames or {}
    names = names_by_symbol or {}

    raw_syms = [normalize_symbol(s) for s in (request.symbols or ast_info["declared_universe"])]
    symbols = list(dict.fromkeys(s for s in raw_syms if s))[:30]
    if not symbols:
        return {"available": False, "reason": "请在请求中指定 symbols 或在脚本中声明 UNIVERSE = [...]"}

    spy_frame = bm_frames.get("SPY.US") if bm_frames.get("SPY.US") is not None else frames_by_symbol.get("SPY.US")
    prepared_map: dict[str, PreparedSymbolData] = {}
    missing_symbols: list[str] = []
    total_syms = max(1, len(symbols))
    for idx, sym in enumerate(symbols, start=1):
        pct = 35 + int(23 * (idx - 1) / total_syms)
        _emit(pct, "计算因子", f"准备技术/学术/波浪特征 ({idx}/{total_syms})：{sym}")
        f = frames_by_symbol.get(sym)
        if f is None:
            f = bm_frames.get(sym)
        prep = prepare_symbol_data(sym, f, spy_frame=spy_frame, need_wave=True, need_levels=False, need_academic=True)
        if prep is None:
            missing_symbols.append(sym)
        else:
            prepared_map[sym] = prep

    active_syms = [s for s in symbols if s in prepared_map]
    if not active_syms:
        return {"available": False, "reason": f"未获取到有效前复权历史日线（{', '.join(missing_symbols)}）"}

    all_dates = sorted({d for s in active_syms for d in prepared_map[s].dates})
    if len(all_dates) < 20:
        return {"available": False, "reason": "可用交易日不足 20 天"}

    # 计算严格因果宏观序列供脚本 ctx.macro 直接读取
    _emit(60, "宏观对齐", f"对齐历史宏观四象限状态（{len(all_dates)} 个交易日）")
    m_df = rolling_macro_regime(fred_bundle, bm_frames, all_dates)
    macro_by_date: dict[str, dict[str, Any]] = {
        str(row["date"]): {
            "macro_available": bool(row["macro_available"]),
            "quadrant_code": str(row["quadrant_code"]),
            "red_count": int(row["red_count"]),
            "macro_headwind_flag": bool(row["macro_headwind_flag"]),
            "macro_exposure_multiplier": float(row["macro_exposure_multiplier"])
            if pd.notna(row["macro_exposure_multiplier"])
            else 1.0,
        }
        for _, row in m_df.iterrows()
    }

    eval_start_idx = 0
    if request.start_date:
        for i, d_s in enumerate(all_dates):
            if d_s >= request.start_date:
                eval_start_idx = i
                break
        else:
            return {"available": False, "reason": f"请求开始日期 {request.start_date} 晚于标的可用最新交易日 {all_dates[-1]}"}
    eval_end_idx = len(all_dates) - 1
    if request.end_date:
        for i in range(len(all_dates) - 1, -1, -1):
            if all_dates[i] <= request.end_date:
                eval_end_idx = i
                break
        else:
            return {"available": False, "reason": f"请求结束日期 {request.end_date} 早于标的可用最早交易日 {all_dates[0]}"}
    if eval_end_idx - eval_start_idx < 10:
        return {"available": False, "reason": "指定起止区间内可用交易日不足 10 天"}

    eval_dates = all_dates[eval_start_idx : eval_end_idx + 1]
    exec_cfg = ExecutionConfig(
        initial_capital=request.initial_capital,
        fee_model=request.fee_model,
        cost_bps=request.cost_bps,
        share_rounding=request.share_rounding,
        slippage_mode=request.slippage_mode,
        slippage_bps=request.slippage_bps,
        use_dtb3_rf=request.use_dtb3_rf,
        cash_interest=request.cash_interest,
        qty_step=request.qty_step,
        custom_commission_bps=request.custom_commission_bps,
        custom_min_fee=request.custom_min_fee,
        custom_sell_stamp_bps=request.custom_sell_stamp_bps,
        custom_per_share_fee=request.custom_per_share_fee,
        custom_fee=request.custom_fee if request.fee_model == "custom" else None,
    )
    rf_all_map = (
        dtb3_daily_rate_map(fred_bundle, all_dates)
        if (request.use_dtb3_rf or request.cash_interest)
        else {}
    )
    rf_all_list = [float(rf_all_map.get(d, 0.0)) for d in all_dates] if rf_all_map else None
    amihud_all_map, adv20_all_map = _build_amihud_adv_maps(all_dates, active_syms, prepared_map)
    amihud_lists = _array_map_to_lists(amihud_all_map)
    adv20_lists = _array_map_to_lists(adv20_all_map)

    _emit(68, "沙箱执行", f"隔离进程逐日撮合并执行策略脚本（{len(active_syms)} 只标的 · {len(eval_dates)} 天）")
    worker_payload = {
        "code": code,
        "dates": all_dates,
        "symbols": active_syms,
        "frames": _serialize_prepared_for_worker(prepared_map, active_syms),
        "macro_by_date": macro_by_date,
        "eval_start_idx": eval_start_idx,
        "eval_end_idx": eval_end_idx,
        "exec_cfg": _exec_cfg_to_dict(exec_cfg),
        "amihud_by_sym": amihud_lists,
        "adv20_by_sym": adv20_lists,
        "rf_daily_list": rf_all_list,
        "lot_sizes": lot_sizes,
        "return_indicator_digest": bool(request.check_causality),
    }
    w_res = _invoke_worker_subprocess(worker_payload, timeout_seconds=timeout_seconds)
    if not w_res.get("ok"):
        return {
            "available": False,
            "reason": w_res.get("error", "策略脚本执行失败"),
            "traceback": w_res.get("traceback", ""),
            "effective_config": effective_config,
            "config_sources": config_sources,
        }

    plot_series: dict[str, list[list[Any]]] = w_res.get("plot_series") or {}
    sim = _hydrate_sim_arrays(w_res["sim"])

    causality_res: dict[str, Any] = {"checked": False, "passed": True, "reason": "未开启自动因果体检"}
    if request.check_causality:
        _emit(80, "因果体检", "执行未来函数截断与扰动一致性校验")
        reuse_full = eval_start_idx == 0 and eval_end_idx == len(all_dates) - 1
        causality_res = run_causality_check(
            code,
            all_dates,
            active_syms,
            prepared_map,
            macro_by_date,
            full_actions=w_res.get("actions_by_day") if reuse_full else None,
            full_indicator_digest=(w_res.get("indicator_digest") or {}) if reuse_full else None,
            exec_cfg=exec_cfg,
            amihud_by_sym=amihud_lists,
            adv20_by_sym=adv20_lists,
            rf_daily_list=rf_all_list,
            lot_sizes=lot_sizes,
            warmup_bars=int(w_res.get("warmup_bars") or 0),
            timeout_seconds=timeout_seconds,
        )

    _emit(91, "资金撮合", f"汇总资金、费率、批次记录与绩效统计（{len(eval_dates)} 个交易日）")
    n_eval = len(eval_dates)
    d_idx = {d: i for i, d in enumerate(eval_dates)}

    open_map: dict[str, np.ndarray] = {}
    close_map: dict[str, np.ndarray] = {}
    valid_map: dict[str, np.ndarray] = {}
    for sym in active_syms:
        prep = prepared_map[sym]
        o_arr = np.full(n_eval, np.nan, dtype=float)
        c_arr = np.full(n_eval, np.nan, dtype=float)
        v_arr = np.zeros(n_eval, dtype=bool)
        p_o = prep.frame["open"].to_numpy(dtype=float)
        p_c = prep.frame["close"].to_numpy(dtype=float)
        for j, d_s in enumerate(prep.dates):
            k = d_idx.get(d_s)
            if k is not None:
                o_arr[k] = p_o[j]
                c_arr[k] = p_c[j]
                v_arr[k] = True
        open_map[sym] = o_arr
        close_map[sym] = c_arr
        valid_map[sym] = v_arr

    rf_daily_map = (
        dtb3_daily_rate_map(fred_bundle, eval_dates)
        if (request.use_dtb3_rf or request.cash_interest)
        else {}
    )
    rf_arr = np.array([float(rf_daily_map.get(d, 0.0)) for d in eval_dates], dtype=float)
    amihud_map, adv20_map = _build_amihud_adv_maps(eval_dates, active_syms, prepared_map)

    port = _convert_sim_to_port(sim, active_syms)
    if not port.get("available"):
        return {"available": False, "reason": port.get("reason", "撮合失败")}

    # 同标的等权买入持有基线对照（仅首日建仓，后续传 None 让股数自然漂移，绝不逐日再平衡）
    eq_w = 1.0 / len(active_syms)
    bh_weights: list[dict[str, float] | None] = [{s: eq_w for s in active_syms}] + [None] * (len(eval_dates) - 1)
    bh_sim = simulate_target_weights(
        eval_dates,
        active_syms,
        open_map,
        close_map,
        valid_map,
        bh_weights,
        exec_cfg,
        amihud_map=amihud_map,
        adv20_map=adv20_map,
        rf_daily_series=rf_arr if (request.use_dtb3_rf or request.cash_interest) else None,
        lot_sizes=lot_sizes,
    )
    bh_nav = bh_sim["nav"] if bh_sim.get("available") else None

    bench_nav, bench_label = _align_benchmark(request.benchmark, eval_dates, {**frames_by_symbol, **bm_frames})
    rf_metric_arr = rf_arr if (request.use_dtb3_rf and rf_daily_map) else None
    strat_nav: np.ndarray = port["nav"]
    metrics = _compute_period_metrics(strat_nav, bench_nav, rf_daily_series=rf_metric_arr)
    bh_metrics = _compute_period_metrics(bh_nav, bench_nav, rf_daily_series=rf_metric_arr) if bh_nav is not None else None
    bench_metrics = _compute_period_metrics(bench_nav, None, rf_daily_series=rf_metric_arr) if bench_nav is not None else None
    trade_stats = _trade_summary(port["trades"], len(eval_dates), port["turnover"], port["exposure"], port["cost_drag"])
    split_diag = _in_out_sample_diagnosis(eval_dates, strat_nav, bench_nav)

    excess_vs_bh = (
        round(metrics["total_return_pct"] - bh_metrics["total_return_pct"], 2)
        if (metrics["total_return_pct"] is not None and bh_metrics and bh_metrics["total_return_pct"] is not None)
        else None
    )
    excess_vs_bench = (
        round(metrics["total_return_pct"] - bench_metrics["total_return_pct"], 2)
        if (metrics["total_return_pct"] is not None and bench_metrics and bench_metrics["total_return_pct"] is not None)
        else None
    )

    s_norm = strat_nav / max(float(strat_nav[0]), 1e-12)
    s_dd = (s_norm / np.maximum.accumulate(s_norm) - 1.0) * 100.0
    bh_norm = (bh_nav / max(float(bh_nav[0]), 1e-12)) if bh_nav is not None else None
    bh_dd = ((bh_norm / np.maximum.accumulate(bh_norm) - 1.0) * 100.0) if bh_norm is not None else None
    bm_norm = (bench_nav / max(float(bench_nav[0]), 1e-12)) if bench_nav is not None else None
    bm_dd = ((bm_norm / np.maximum.accumulate(bm_norm) - 1.0) * 100.0) if bm_norm is not None else None

    equity_curve = [
        {
            "date": d_s,
            "strategy": round(float(s_norm[i]), 4),
            "strategy_dd_pct": round(float(s_dd[i]), 2),
            "buy_hold": round(float(bh_norm[i]), 4) if bh_norm is not None else None,
            "buy_hold_dd_pct": round(float(bh_dd[i]), 2) if bh_dd is not None else None,
            "benchmark": round(float(bm_norm[i]), 4) if bm_norm is not None else None,
            "benchmark_dd_pct": round(float(bm_dd[i]), 2) if bm_dd is not None else None,
            "exposure_pct": round(float(port["exposure"][i]) * 100.0, 1),
        }
        for i, d_s in enumerate(eval_dates)
    ]

    monthly_matrix, yearly_returns = _monthly_yearly_matrix(eval_dates, strat_nav)
    rolling_12m = _rolling_12m_series(eval_dates, strat_nav)

    # 对权重堆叠做适度采样（<= 280 点）控制响应体积并保持曲线平滑
    wh_full = port.get("weights_history") or []
    step_wh = max(1, len(wh_full) // 260)
    wh_sampled = wh_full[::step_wh]
    if wh_full and (not wh_sampled or wh_sampled[-1]["date"] != wh_full[-1]["date"]):
        wh_sampled.append(wh_full[-1])

    display_name = request.name.strip() or f"Python 策略 · {script_label}"
    avg_exposure_pct = round(float(np.mean(port["exposure"])) * 100.0, 1)

    items_summary = [
        {
            "symbol": sym,
            "name": names.get(sym, sym),
            "strategy_id": "python_script",
            "strategy_name": script_label,
            "weight_pct": port["weights_pct"].get(sym, 0.0),
            "available": True,
            "bars": len(prepared_map[sym].dates),
            "total_return_pct": None,
            "max_drawdown_pct": None,
            "trade_count": sum(1 for tr in port["fill_trades"] if tr["symbol"] == sym),
        }
        for sym in active_syms
    ]

    data_notes: list[str] = []
    if not causality_res.get("passed", True):
        data_notes.append(f"⚠️ {causality_res.get('reason')}")
    cap_sum = port.get("capital_summary") or {}
    if cap_sum.get("leverage_clamped_days", 0) > 0:
        data_notes.append(f"有 {cap_sum['leverage_clamped_days']} 个交易日脚本输出总权重超过 100%，已按纯多头零杠杆约束等比归一化。")
    if cap_sum.get("unfilled_lot_events", 0) > 0:
        data_notes.append(f"受当前资金量与整股/整手约束，有 {cap_sum['unfilled_lot_events']} 次小额目标不足 1 股/1 手未能成交。")

    if cap_sum.get("currency_note"):
        data_notes.append(str(cap_sum["currency_note"]))

    return {
        "available": True,
        "version": BACKTEST_VERSION,
        "mode": "python_script",
        "name": display_name,
        "strategy_id": "python_script",
        "strategy_name": f"Python 策略（{script_label}）",
        "script_file": script_label,
        "script_hash": code_hash,
        "hypothesis": request.hypothesis,
        "effective_config": effective_config,
        "config_sources": config_sources,
        "causality_check": causality_res,
        "benchmark": request.benchmark,
        "benchmark_label": bench_label,
        "weight_mode": "custom",
        "rebalance": "none",
        "cost_bps": request.cost_bps,
        "start_date": eval_dates[0],
        "end_date": eval_dates[-1],
        "available_start_date": all_dates[0],
        "available_end_date": all_dates[-1],
        "requested_start_date": request.start_date,
        "requested_end_date": request.end_date,
        "date_adjusted_note": "",
        "data_notes": data_notes,
        "sparse_signal": None,
        "trading_days": len(eval_dates),
        "missing_symbols": missing_symbols,
        "items": items_summary,
        "cash_reserve_pct": port["cash_reserve_pct"],
        "avg_exposure_pct": avg_exposure_pct,
        "overlays_enabled": [],
        "headline": {
            "total_return_pct": metrics["total_return_pct"],
            "cagr_pct": metrics["cagr_pct"],
            "excess_vs_buy_hold_pct": excess_vs_bh,
            "excess_vs_benchmark_pct": excess_vs_bench,
            "buy_hold_total_return_pct": bh_metrics["total_return_pct"] if bh_metrics else None,
            "benchmark_total_return_pct": bench_metrics["total_return_pct"] if bench_metrics else None,
            "max_drawdown_pct": metrics["max_drawdown_pct"],
            "max_underwater_days": metrics["max_underwater_days"],
            "trade_count": len(port["fill_trades"]),
            "win_rate_pct": trade_stats["win_rate_pct"],
            "payoff_ratio": trade_stats["payoff_ratio"],
            "avg_hold_days": trade_stats["avg_hold_days"],
            "avg_exposure_pct": avg_exposure_pct,
            "split_status": split_diag["status"],
            "split_label": split_diag["label"],
            "split_tone": split_diag["tone"],
        },
        "metrics": metrics,
        "buy_hold_metrics": bh_metrics,
        "benchmark_metrics": bench_metrics,
        "trade_stats": trade_stats,
        "split_diagnosis": split_diag,
        "equity_curve": equity_curve,
        "monthly_matrix": monthly_matrix,
        "yearly_returns": yearly_returns,
        "rolling_12m": rolling_12m,
        "marginal_overlays": [],
        "robustness": None,
        "trades": port["trades"][-120:],
        "fill_trades": port["fill_trades"][-160:],
        "tranches": (sim.get("tranches") or [])[-200:],
        "unfilled_orders": (sim.get("unfilled_orders") or [])[-120:],
        "open_positions": port["open_positions"],
        "replay": None,
        "weights_history": wh_sampled,
        "plot_series": plot_series,
        "capital_summary": cap_sum,
        "macro_vintage_note": MACRO_VINTAGE_NOTE,
        "disclaimer": BACKTEST_DISCLAIMER,
    }


def run_python_horizon_matrix(
    *,
    base_dir: Path,
    script_file: str | None,
    script_code: str | None,
    symbols: list[str],
    frames_by_symbol: dict[str, pd.DataFrame],
    benchmark_frames: dict[str, pd.DataFrame] | None = None,
    fred_bundle: dict | None = None,
    names_by_symbol: dict[str, str] | None = None,
    horizon_months: int = 12,
    window_mode: str = "rolling",
    cost_bps: float | None = None,
    initial_capital: float | None = None,
    fee_model: str | None = None,
    share_rounding: str | None = None,
    slippage_mode: str | None = None,
    slippage_bps: float | None = None,
    use_dtb3_rf: bool | None = None,
    cash_interest: bool | None = None,
    qty_step: float | None = None,
    custom_commission_bps: float | None = None,
    custom_min_fee: float | None = None,
    custom_sell_stamp_bps: float | None = None,
    custom_per_share_fee: float | None = None,
    custom_fee: dict[str, float] | None = None,
    session_mode: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    min_warmup_bars: int = 252,
    lot_sizes: dict[str, int] | None = None,
    strategies_root: Path | None = None,
    timeout_seconds: float = 45.0,
) -> dict[str, Any]:
    """为自由 Python 策略脚本运行多起点、多时间尺度稳健性矩阵（每格从 100% 现金与独立成交账本起算）。"""
    import calendar as pycal
    from datetime import date as dt_date

    from .backtest import _classify_horizon_cell, _median_or_none

    try:
        code, script_label, code_hash = resolve_script_source(
            base_dir, script_file=script_file, script_code=script_code, strategies_root=strategies_root
        )
        ast_info = validate_python_script_ast(code)
        cfg_errors = ast_info.get("declared_config_errors") or []
        if cfg_errors:
            err_desc = "；".join(f"{e['field']}: {e['message']}" for e in cfg_errors[:4])
            return {"available": False, "reason": f"脚本 CONFIG 声明存在无效配置：{err_desc}", "config_errors": cfg_errors}
    except (ScriptSecurityError, FileNotFoundError) as exc:
        return {"available": False, "reason": str(exc)}

    # 统一走与单次回测完全相同的「覆盖 > 脚本 > 默认」配置合并逻辑
    override_kwargs: dict[str, Any] = {"script_file": script_file, "script_code": script_code}
    for k, v in (
        ("initial_capital", initial_capital),
        ("fee_model", fee_model),
        ("cost_bps", cost_bps),
        ("share_rounding", share_rounding),
        ("slippage_mode", slippage_mode),
        ("slippage_bps", slippage_bps),
        ("use_dtb3_rf", use_dtb3_rf),
        ("cash_interest", cash_interest),
        ("qty_step", qty_step),
        ("custom_commission_bps", custom_commission_bps),
        ("custom_min_fee", custom_min_fee),
        ("custom_sell_stamp_bps", custom_sell_stamp_bps),
        ("custom_per_share_fee", custom_per_share_fee),
        ("custom_fee", custom_fee),
        ("session_mode", session_mode),
    ):
        if v is not None:
            override_kwargs[k] = v
    probe_req = PythonStrategyRunRequest(**override_kwargs)
    merged_req, effective_config, config_sources = resolve_script_config_with_sources(
        probe_req, ast_info.get("declared_config") or {}
    )
    if merged_req.session_mode == "extended_24h":
        return {
            "available": False,
            "reason": "当前公开免费源缺少 23h/盘外分时历史 K 线，不支持跨时段多起点回测，请使用 regular_daily。",
            "effective_config": effective_config,
            "config_sources": config_sources,
        }

    bm_frames = benchmark_frames or {}
    raw_syms = [normalize_symbol(s) for s in (symbols or ast_info["declared_universe"])]
    syms = list(dict.fromkeys(s for s in raw_syms if s))[:24]
    if not syms:
        return {"available": False, "reason": "请指定标的池或在脚本中声明 UNIVERSE"}

    spy_frame = bm_frames.get("SPY.US") if bm_frames.get("SPY.US") is not None else frames_by_symbol.get("SPY.US")
    prepared_map: dict[str, PreparedSymbolData] = {}
    for sym in syms:
        f = frames_by_symbol.get(sym) if frames_by_symbol.get(sym) is not None else bm_frames.get(sym)
        prep = prepare_symbol_data(sym, f, spy_frame=spy_frame, need_wave=True, need_levels=False, need_academic=True)
        if prep is not None:
            prepared_map[sym] = prep
    active_syms = [s for s in syms if s in prepared_map]
    if not active_syms:
        return {"available": False, "reason": "无有效历史日线标的"}

    all_dates = sorted({d for s in active_syms for d in prepared_map[s].dates})
    if len(all_dates) < max(60, min_warmup_bars + 20):
        return {"available": False, "reason": "可用历史交易日不足，无法构建多起点矩阵"}

    m_df = rolling_macro_regime(fred_bundle, bm_frames, all_dates)
    macro_by_date = {
        str(row["date"]): {
            "macro_available": bool(row["macro_available"]),
            "quadrant_code": str(row["quadrant_code"]),
            "red_count": int(row["red_count"]),
            "macro_headwind_flag": bool(row["macro_headwind_flag"]),
            "macro_exposure_multiplier": float(row["macro_exposure_multiplier"])
            if pd.notna(row["macro_exposure_multiplier"])
            else 1.0,
        }
        for _, row in m_df.iterrows()
    }

    n_all = len(all_dates)
    d_idx = {d: i for i, d in enumerate(all_dates)}
    open_map: dict[str, np.ndarray] = {}
    close_map: dict[str, np.ndarray] = {}
    valid_map: dict[str, np.ndarray] = {}
    for sym in active_syms:
        prep = prepared_map[sym]
        o_arr = np.full(n_all, np.nan, dtype=float)
        c_arr = np.full(n_all, np.nan, dtype=float)
        v_arr = np.zeros(n_all, dtype=bool)
        p_o = prep.frame["open"].to_numpy(dtype=float)
        p_c = prep.frame["close"].to_numpy(dtype=float)
        for j, d_s in enumerate(prep.dates):
            k = d_idx.get(d_s)
            if k is not None:
                o_arr[k] = p_o[j]
                c_arr[k] = p_c[j]
                v_arr[k] = True
        open_map[sym] = o_arr
        close_map[sym] = c_arr
        valid_map[sym] = v_arr

    amihud_map, adv20_map = _build_amihud_adv_maps(all_dates, active_syms, prepared_map)
    amihud_lists = _array_map_to_lists(amihud_map)
    adv20_lists = _array_map_to_lists(adv20_map)
    rf_daily_map = (
        dtb3_daily_rate_map(fred_bundle, all_dates)
        if (merged_req.use_dtb3_rf or merged_req.cash_interest)
        else {}
    )
    rf_all = np.array([float(rf_daily_map.get(d, 0.0)) for d in all_dates], dtype=float)
    rf_all_list = [float(x) for x in rf_all.tolist()] if rf_daily_map else None

    exec_cfg = ExecutionConfig(
        initial_capital=merged_req.initial_capital,
        fee_model=merged_req.fee_model,
        cost_bps=merged_req.cost_bps,
        share_rounding=merged_req.share_rounding,
        slippage_mode=merged_req.slippage_mode,
        slippage_bps=merged_req.slippage_bps,
        use_dtb3_rf=merged_req.use_dtb3_rf,
        cash_interest=merged_req.cash_interest,
        qty_step=merged_req.qty_step,
        custom_commission_bps=merged_req.custom_commission_bps,
        custom_min_fee=merged_req.custom_min_fee,
        custom_sell_stamp_bps=merged_req.custom_sell_stamp_bps,
        custom_per_share_fee=merged_req.custom_per_share_fee,
        custom_fee=merged_req.custom_fee if merged_req.fee_model == "custom" else None,
    )

    causality = run_causality_check(
        code,
        all_dates,
        active_syms,
        prepared_map,
        macro_by_date,
        exec_cfg=exec_cfg,
        amihud_by_sym=amihud_lists,
        adv20_by_sym=adv20_lists,
        rf_daily_list=rf_all_list,
        lot_sizes=lot_sizes,
        timeout_seconds=timeout_seconds,
    )
    if not causality.get("passed", False):
        return {
            "available": False,
            "reason": causality.get("reason", "未来函数体检未通过"),
            "causality_check": causality,
            "effective_config": effective_config,
            "config_sources": config_sources,
        }

    eff_start = start_date or all_dates[min(min_warmup_bars, n_all - 1)]
    eff_end = end_date or all_dates[-1]
    months_present = sorted({d[:7] for d in all_dates if eff_start <= d <= eff_end})
    if not months_present:
        return {"available": False, "reason": "指定区间内无可用月度窗口"}

    def _add_months(ym: str, m_add: int) -> str:
        y, m = int(ym[:4]), int(ym[5:7])
        tot = y * 12 + (m - 1) + max(0, m_add - 1)
        ny, nm = divmod(tot, 12)
        nm += 1
        last_d = pycal.monthrange(ny, nm)[1]
        return dt_date(ny, nm, last_d).isoformat()

    step_m = 1 if window_mode == "rolling" or horizon_months == 0 else max(1, horizon_months)
    selected_months = months_present[:1] if horizon_months == 0 else months_present[::step_m]

    window_specs: list[tuple[str, int, int, bool]] = []
    for ym in selected_months:
        win_start_idx = next((i for i, d in enumerate(all_dates) if d[:7] >= ym), None)
        if win_start_idx is None:
            continue
        if horizon_months == 0:
            win_end_idx = next((i for i in range(n_all - 1, -1, -1) if all_dates[i] <= eff_end), n_all - 1)
            if win_end_idx <= win_start_idx + 10:
                continue
        else:
            target_end_str = _add_months(ym, horizon_months)
            if target_end_str > eff_end:
                continue
            win_end_idx = next((i for i in range(n_all - 1, -1, -1) if all_dates[i] <= target_end_str), None)
            if win_end_idx is None or win_end_idx <= win_start_idx + 15:
                continue
        window_specs.append((ym, win_start_idx, win_end_idx, win_start_idx >= min_warmup_bars))

    valid_win_pairs = [[ws, we] for _, ws, we, ok in window_specs if ok]
    win_sims_batch: list[dict[str, Any]] = []
    if valid_win_pairs:
        bw_res = _invoke_worker_subprocess(
            {
                "code": code,
                "dates": all_dates,
                "symbols": active_syms,
                "frames": _serialize_prepared_for_worker(prepared_map, active_syms),
                "macro_by_date": macro_by_date,
                "windows": valid_win_pairs,
                "exec_cfg": _exec_cfg_to_dict(exec_cfg),
                "amihud_by_sym": amihud_lists,
                "adv20_by_sym": adv20_lists,
                "rf_daily_list": rf_all_list,
                "lot_sizes": lot_sizes,
            },
            timeout_seconds=timeout_seconds,
        )
        if not bw_res.get("ok"):
            return {"available": False, "reason": bw_res.get("error", "多起点窗口批量执行失败")}
        win_sims_batch = bw_res["window_sims"]

    cells: list[dict[str, Any]] = []
    start_months: list[str] = []
    eq_w = 1.0 / len(active_syms)
    batch_ptr = 0

    for ym, win_start_idx, win_end_idx, has_warmup in window_specs:
        start_months.append(ym)
        if not has_warmup:
            cells.append(
                {
                    "symbol": "PORTFOLIO",
                    "start_month": ym,
                    "start_date": all_dates[win_start_idx],
                    "end_date": all_dates[win_end_idx],
                    "trading_days": win_end_idx - win_start_idx + 1,
                    "status": "missing",
                    "missing_reason": f"预热不足（仅 {win_start_idx} 根 < {min_warmup_bars}）",
                    "active": False,
                    "dual_pass": False,
                    "strategy_return_pct": None,
                    "hold_return_pct": None,
                    "excess_return_pp": None,
                    "strategy_max_dd_pct": None,
                    "hold_max_dd_pct": None,
                    "dd_improvement_pp": None,
                    "avg_exposure_pct": None,
                    "closed_trades": 0,
                }
            )
            continue

        sim_s = _hydrate_sim_arrays(win_sims_batch[batch_ptr])
        batch_ptr += 1
        sl = slice(win_start_idx, win_end_idx + 1)
        w_dates = all_dates[sl]
        w_open = {s: open_map[s][sl] for s in active_syms}
        w_close = {s: close_map[s][sl] for s in active_syms}
        w_valid = {s: valid_map[s][sl] for s in active_syms}
        w_ami = {s: amihud_map[s][sl] for s in active_syms}
        w_adv = {s: adv20_map[s][sl] for s in active_syms}
        w_rf = rf_all[sl] if (merged_req.use_dtb3_rf or merged_req.cash_interest) else None

        bh_w: list[dict[str, float] | None] = [{s: eq_w for s in active_syms}] + [None] * (len(w_dates) - 1)
        sim_b = simulate_target_weights(
            w_dates, active_syms, w_open, w_close, w_valid, bh_w, exec_cfg,
            amihud_map=w_ami, adv20_map=w_adv, rf_daily_series=w_rf, lot_sizes=lot_sizes,
        )
        if not sim_s.get("available") or not sim_b.get("available"):
            continue
        nav_s = sim_s["nav"]
        nav_b = sim_b["nav"]
        ret_s = round((float(nav_s[-1]) - 1.0) * 100.0, 2)
        ret_b = round((float(nav_b[-1]) - 1.0) * 100.0, 2)
        dd_s = round(float(np.min(nav_s / np.maximum.accumulate(nav_s) - 1.0)) * 100.0, 2)
        dd_b = round(float(np.min(nav_b / np.maximum.accumulate(nav_b) - 1.0)) * 100.0, 2)
        exc = round(ret_s - ret_b, 2)
        dd_imp = round(dd_s - dd_b, 2)
        avg_exp = round(float(np.mean(sim_s["exposure"])) * 100.0, 1)
        active = avg_exp > 0.1 or len(sim_s["trades"]) > 0
        status, dual = _classify_horizon_cell(active, exc, dd_imp)
        cells.append(
            {
                "symbol": "PORTFOLIO",
                "start_month": ym,
                "start_date": w_dates[0],
                "end_date": w_dates[-1],
                "trading_days": len(w_dates),
                "status": status,
                "missing_reason": None,
                "active": active,
                "dual_pass": dual,
                "strategy_return_pct": ret_s,
                "hold_return_pct": ret_b,
                "excess_return_pp": exc,
                "strategy_max_dd_pct": dd_s,
                "hold_max_dd_pct": dd_b,
                "dd_improvement_pp": dd_imp,
                "avg_exposure_pct": avg_exp,
                "closed_trades": len(sim_s["trades"]),
            }
        )

    comp_cells = [c for c in cells if c["status"] != "missing"]
    active_cells = [c for c in comp_cells if c["active"]]
    dual_cnt = sum(1 for c in comp_cells if c["dual_pass"])
    beat_cnt = sum(1 for c in active_cells if (c["excess_return_pp"] or 0.0) > 0)
    no_entry_cnt = sum(1 for c in comp_cells if c["status"] == "no_entry")
    comp_n = len(comp_cells)

    row_obj = {
        "symbol": "PORTFOLIO",
        "name": f"组合（{len(active_syms)}只 · {script_label}）",
        "comparable_count": comp_n,
        "dual_pass_count": dual_cnt,
        "dual_pass_rate_pct": round(dual_cnt / comp_n * 100.0, 1) if comp_n else None,
        "error": None,
        "cells": cells,
    }
    return {
        "available": bool(start_months),
        "version": BACKTEST_VERSION,
        "strategy_id": "python_script",
        "strategy_name": f"Python 策略（{script_label}）",
        "script_file": script_label,
        "script_hash": code_hash,
        "effective_config": effective_config,
        "config_sources": config_sources,
        "causality_check": causality,
        "strategy_params": {},
        "overlays_enabled": [],
        "horizon_months": horizon_months,
        "window_mode": window_mode,
        "cost_bps": merged_req.cost_bps,
        "min_warmup_bars": min_warmup_bars,
        "start_months": start_months,
        "rows": [row_obj],
        "summary": {
            "symbol_count": 1,
            "month_count": len(start_months),
            "total_cells": len(cells),
            "comparable_count": comp_n,
            "missing_count": len(cells) - comp_n,
            "active_count": len(active_cells),
            "no_entry_count": no_entry_cnt,
            "dual_pass_count": dual_cnt,
            "dual_pass_rate_pct": round(dual_cnt / comp_n * 100.0, 1) if comp_n else None,
            "beat_return_count": beat_cnt,
            "beat_return_rate_pct": round(beat_cnt / comp_n * 100.0, 1) if comp_n else None,
            "entry_rate_pct": round(len(active_cells) / comp_n * 100.0, 1) if comp_n else None,
            "median_excess_pp": _median_or_none([float(c["excess_return_pp"]) for c in comp_cells if c["excess_return_pp"] is not None]),
            "median_dd_improvement_pp": _median_or_none([float(c["dd_improvement_pp"]) for c in comp_cells if c["dd_improvement_pp"] is not None]),
            "median_exposure_pct": _median_or_none([float(c["avg_exposure_pct"]) for c in comp_cells if c["avg_exposure_pct"] is not None]),
        },
        "data_notes": [f"自由 Python 策略组合多起点验证（标的池：{', '.join(active_syms)}）"],
        "overlapping_warning": "滚动多起点窗口存在时间重叠，统计胜率仅供参考；可切至不重叠窗口校验独立样本。" if window_mode == "rolling" else "",
        "disclaimer": BACKTEST_DISCLAIMER,
    }
