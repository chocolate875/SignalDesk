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
from .execution import ExecutionConfig, simulate_target_weights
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
        "description": "每 21 个交易日按 12-1 月动量对标的池排序并持有前 2 只，绝对动量转负自动转现金；输出自定义领涨动量曲线。",
        "code": '''"""12-1 双动量多股轮动（示范策略：自由选股 + 动态现金 + 自定义绘图线）"""

UNIVERSE = ["NVDA.US", "MSFT.US", "AAPL.US", "QQQ.US", "GLD.US"]
WARMUP_BARS = 60
CONFIG = {
    "initial_capital": 100000,
    "fee_model": "fixed_bps",
    "cost_bps": 10,
    "share_rounding": "fractional",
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
    "initial_capital": 100000,
    "fee_model": "us_tiered",
    "share_rounding": "whole",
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
    "initial_capital": 100000,
    "fee_model": "fixed_bps",
    "cost_bps": 5,
    "share_rounding": "fractional",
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


_ALLOWED_FEE_MODELS = {"fixed_bps", "auto", "us_tiered", "hk_tiered", "cn_a_share", "custom"}
_ALLOWED_ROUNDINGS = {"fractional", "whole", "lot"}
_ALLOWED_SLIPPAGES = {"none", "fixed_bps", "amihud"}
_ALLOWED_BENCHMARKS = {"SPY.US", "QQQ.US", "60_40"}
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
    "CUSTOM_COMMISSION_BPS": "custom_commission_bps",
    "CUSTOM_MIN_FEE": "custom_min_fee",
    "CUSTOM_SELL_STAMP_BPS": "custom_sell_stamp_bps",
    "CUSTOM_PER_SHARE_FEE": "custom_per_share_fee",
}


def _sanitize_script_config(raw: dict[str, Any]) -> dict[str, Any]:
    """仅保留白名单且数值合法的资金/费率/滑点/基准配置字段，绝不执行任意代码。"""
    out: dict[str, Any] = {}
    if "initial_capital" in raw and isinstance(raw["initial_capital"], (int, float)) and not isinstance(raw["initial_capital"], bool):
        val = float(raw["initial_capital"])
        if math.isfinite(val):
            out["initial_capital"] = max(100.0, min(100_000_000.0, val))
    if "fee_model" in raw and isinstance(raw["fee_model"], str):
        fm = raw["fee_model"].strip().lower()
        if fm in _ALLOWED_FEE_MODELS:
            out["fee_model"] = fm
    if "cost_bps" in raw and isinstance(raw["cost_bps"], (int, float)) and not isinstance(raw["cost_bps"], bool):
        val = float(raw["cost_bps"])
        if math.isfinite(val):
            out["cost_bps"] = max(0.0, min(100.0, val))
    if "share_rounding" in raw and isinstance(raw["share_rounding"], str):
        sr = raw["share_rounding"].strip().lower()
        if sr in _ALLOWED_ROUNDINGS:
            out["share_rounding"] = sr
    if "slippage_mode" in raw and isinstance(raw["slippage_mode"], str):
        sm = raw["slippage_mode"].strip().lower()
        if sm in _ALLOWED_SLIPPAGES:
            out["slippage_mode"] = sm
    if "slippage_bps" in raw and isinstance(raw["slippage_bps"], (int, float)) and not isinstance(raw["slippage_bps"], bool):
        val = float(raw["slippage_bps"])
        if math.isfinite(val):
            out["slippage_bps"] = max(0.0, min(50.0, val))
    if "benchmark" in raw and isinstance(raw["benchmark"], str):
        bm_raw = raw["benchmark"].strip().upper()
        bm_map = {"SPY": "SPY.US", "QQQ": "QQQ.US", "60/40": "60_40"}
        bm = bm_map.get(bm_raw, bm_raw)
        if bm in _ALLOWED_BENCHMARKS:
            out["benchmark"] = bm
    if "use_dtb3_rf" in raw and isinstance(raw["use_dtb3_rf"], bool):
        out["use_dtb3_rf"] = raw["use_dtb3_rf"]
    if "cash_interest" in raw and isinstance(raw["cash_interest"], bool):
        out["cash_interest"] = raw["cash_interest"]
    for key, hi in (
        ("custom_commission_bps", 100.0),
        ("custom_min_fee", 100.0),
        ("custom_sell_stamp_bps", 100.0),
        ("custom_per_share_fee", 5.0),
    ):
        if key in raw and isinstance(raw[key], (int, float)) and not isinstance(raw[key], bool):
            val = float(raw[key])
            if math.isfinite(val):
                out[key] = max(0.0, min(hi, val))
    return out


def _extract_config_literal(tree: ast.Module) -> dict[str, Any]:
    """安全提取脚本顶层 CONFIG = {...} 字典及同名大写常量（严格 ast.literal_eval）。"""
    top_consts: dict[str, Any] = {}
    cfg_dict: dict[str, Any] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for tgt in node.targets:
            if not isinstance(tgt, ast.Name):
                continue
            if tgt.id == "CONFIG" and isinstance(node.value, ast.Dict):
                try:
                    parsed = ast.literal_eval(node.value)
                    if isinstance(parsed, dict):
                        for k, v in parsed.items():
                            if isinstance(k, str):
                                cfg_dict[k.strip().lower()] = v
                except (ValueError, TypeError):
                    pass
            elif tgt.id in _TOP_LEVEL_CONFIG_MAP:
                try:
                    top_consts[_TOP_LEVEL_CONFIG_MAP[tgt.id]] = ast.literal_eval(node.value)
                except (ValueError, TypeError):
                    pass
    merged = {**top_consts, **cfg_dict}
    return _sanitize_script_config(merged)


def extract_script_metadata(code: str) -> dict[str, Any]:
    """无异常提取脚本声明的 UNIVERSE 与 CONFIG（供列表、读取与前端回显使用）。"""
    try:
        tree = ast.parse(str(code or ""), mode="exec")
    except SyntaxError:
        return {"declared_universe": [], "declared_config": {}}
    return {
        "declared_universe": _extract_universe_literal(tree),
        "declared_config": _extract_config_literal(tree),
    }


def apply_script_config_defaults(
    request: PythonStrategyRunRequest,
    declared_config: dict[str, Any],
) -> PythonStrategyRunRequest:
    """方案 1 合并契约：未在请求体显式指定的资金/费率/基准字段，自动继承脚本声明的 CONFIG。"""
    if not declared_config:
        return request
    explicit = set(request.model_fields_set)
    updates = {k: v for k, v in declared_config.items() if k not in explicit and hasattr(request, k)}
    return request.model_copy(update=updates) if updates else request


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
    declared_config = _extract_config_literal(tree)
    return {
        "valid": True,
        "declared_universe": universe,
        "declared_config": declared_config,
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
            meta = {"declared_universe": [], "declared_config": {}}
            try:
                mod = ast.parse(text)
                first_doc = (ast.get_docstring(mod) or "").splitlines()[0].strip() if ast.get_docstring(mod) else ""
                meta = {
                    "declared_universe": _extract_universe_literal(mod),
                    "declared_config": _extract_config_literal(mod),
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
    base_cols = ("open", "high", "low", "close", "volume", "ma20", "ma50", "ma200", "rsi", "macd", "macd_signal", "atr", "bb_low", "bb_mid", "bb_high", "score")
    wave_cols = ("channel_pos_pct", "trend_direction", "breakout_level", "last_confirmed_low", "invalidation_price")
    acad_cols = ("high_52w_ratio", "residual_mom_z", "yang_zhang_hv60", "vol_accel_ratio", "info_discreteness", "amihud_20d")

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
        if prep.wave is not None and not prep.wave.empty:
            for col in wave_cols:
                if col in prep.wave.columns:
                    sub = prep.wave[col].iloc[:keep_n].tolist()
                    rec[col] = [
                        (float(x) if isinstance(x, (int, float, np.number)) and math.isfinite(float(x)) else (str(x) if isinstance(x, str) else None))
                        for x in sub
                    ]
        if prep.academic is not None and not prep.academic.empty:
            for col in acad_cols:
                if col in prep.academic.columns:
                    vals = pd.to_numeric(prep.academic[col].iloc[:keep_n], errors="coerce").to_numpy(dtype=float)
                    rec[col] = [float(x) if math.isfinite(x) else None for x in vals]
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


def run_causality_check(
    code: str,
    dates: list[str],
    symbols: list[str],
    prepared_map: dict[str, PreparedSymbolData],
    macro_by_date: dict[str, dict[str, Any]],
    *,
    full_weights: list[dict[str, float] | None] | None = None,
    full_indicator_digest: dict[str, dict[str, list[float | None]]] | None = None,
    warmup_bars: int = 0,
    timeout_seconds: float = 15.0,
) -> dict[str, Any]:
    """自动尾部截断零未来函数体检：截断 K 日之后全部未来 K 线重跑，断言 [0..K] 权重与自定义指标完全一致。"""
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

    if full_weights is None or full_indicator_digest is None:
        full_payload = {
            "code": code,
            "dates": dates,
            "symbols": symbols,
            "frames": _serialize_prepared_for_worker(prepared_map, symbols),
            "macro_by_date": macro_by_date,
            "eval_start_idx": 0,
            "return_indicator_digest": True,
        }
        full_res = _invoke_worker_subprocess(full_payload, timeout_seconds=timeout_seconds)
        if not full_res.get("ok"):
            return {"checked": True, "passed": False, "cut_date": cut_date, "reason": full_res.get("error", "全量执行失败")}
        full_weights = full_res["weights_by_day"]
        full_indicator_digest = full_res.get("indicator_digest") or {}
        if warmup_bars == 0 and int(full_res.get("warmup_bars") or 0) > 0:
            warmup_bars = int(full_res["warmup_bars"])
            cut_idx = max(max(20, warmup_bars + 25), cut_idx)
            if cut_idx >= n - 5:
                return {"checked": False, "passed": False, "reason": "有效样本扣除预热期后不足，无法完成因果体检"}
            cut_date = dates[cut_idx]

    # 截断至 cut_date（剔除全部未来数据），重跑同一脚本并同时校验权重和 compute_indicators 输出
    cut_dates = dates[: cut_idx + 1]
    cut_macro = {d: v for d, v in macro_by_date.items() if d <= cut_date}
    cut_payload = {
        "code": code,
        "dates": cut_dates,
        "symbols": symbols,
        "frames": _serialize_prepared_for_worker(prepared_map, symbols, cutoff_date=cut_date),
        "macro_by_date": cut_macro,
        "eval_start_idx": 0,
        "return_indicator_digest": True,
    }
    cut_res = _invoke_worker_subprocess(cut_payload, timeout_seconds=timeout_seconds)
    if not cut_res.get("ok"):
        return {"checked": True, "passed": False, "cut_date": cut_date, "reason": f"截断重跑失败：{cut_res.get('error', '')}"}

    cut_weights: list[dict[str, float] | None] = cut_res["weights_by_day"]
    cut_ind: dict[str, dict[str, list[float | None]]] = cut_res.get("indicator_digest") or {}
    first_diff: dict[str, Any] | None = None
    max_diff = 0.0
    any_nonzero_weight = False
    any_ind_checked = False

    # 1) 校验 compute_indicators 输出在截断前逐日一致（防止休眠期漏检指标泄露）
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

    # 2) 校验每日目标权重一致（含 None vs 非 None 调仓时点一致）
    for t in range(len(cut_dates)):
        wf = full_weights[t]
        wc = cut_weights[t]
        if wf is None and wc is None:
            continue
        if (wf is None) != (wc is None):
            max_diff = max(max_diff, 1.0)
            if first_diff is None:
                first_diff = {
                    "date": cut_dates[t],
                    "symbol": symbols[0],
                    "full_weight": 0.0 if wf is None else round(sum(wf.values()), 6),
                    "cut_weight": 0.0 if wc is None else round(sum(wc.values()), 6),
                    "diff": 1.0,
                }
            continue
        for s in symbols:
            a = float((wf or {}).get(s, 0.0))
            b = float((wc or {}).get(s, 0.0))
            if a > 1e-9 or b > 1e-9:
                any_nonzero_weight = True
            diff = abs(a - b)
            if diff > max_diff:
                max_diff = diff
            if diff > 1e-12 and first_diff is None:
                first_diff = {
                    "date": cut_dates[t],
                    "symbol": s,
                    "full_weight": round(a, 6),
                    "cut_weight": round(b, 6),
                    "diff": round(diff, 6),
                }

    if first_diff is None and (not any_nonzero_weight) and (not any_ind_checked):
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
            f"零未来函数体检通过（截断 {cut_date} 前 {len(cut_dates)} 个交易日目标权重与指标完全一致）"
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
        request = apply_script_config_defaults(request, ast_info.get("declared_config") or {})
    except (ScriptSecurityError, FileNotFoundError) as exc:
        return {"available": False, "reason": str(exc)}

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

    _emit(68, "沙箱执行", f"隔离进程执行策略脚本（{len(active_syms)} 只标的 · {len(all_dates)} 天）")
    worker_payload = {
        "code": code,
        "dates": all_dates,
        "symbols": active_syms,
        "frames": _serialize_prepared_for_worker(prepared_map, active_syms),
        "macro_by_date": macro_by_date,
        "eval_start_idx": eval_start_idx,
        "return_indicator_digest": bool(request.check_causality),
    }
    w_res = _invoke_worker_subprocess(worker_payload, timeout_seconds=timeout_seconds)
    if not w_res.get("ok"):
        return {
            "available": False,
            "reason": w_res.get("error", "策略脚本执行失败"),
            "traceback": w_res.get("traceback", ""),
        }

    full_weights: list[dict[str, float] | None] = w_res["weights_by_day"]
    full_reasons: list[dict[str, str]] = w_res.get("reasons_by_day") or [{} for _ in all_dates]
    plot_series: dict[str, list[list[Any]]] = w_res.get("plot_series") or {}

    causality_res: dict[str, Any] = {"checked": False, "passed": True, "reason": "未开启自动因果体检"}
    if request.check_causality:
        _emit(80, "因果体检", "执行未来函数截断与扰动一致性校验")
        causality_res = run_causality_check(
            code,
            all_dates,
            active_syms,
            prepared_map,
            macro_by_date,
            full_weights=full_weights,
            full_indicator_digest=w_res.get("indicator_digest") or {},
            warmup_bars=int(w_res.get("warmup_bars") or 0),
            timeout_seconds=timeout_seconds,
        )

    # 切出评价区间并送入通用严格因果撮合引擎
    eval_dates = all_dates[eval_start_idx : eval_end_idx + 1]
    _emit(91, "资金撮合", f"模拟资金仓位、费率与绩效统计（{len(eval_dates)} 个交易日）")
    eval_weights = full_weights[eval_start_idx : eval_end_idx + 1]
    eval_reasons = full_reasons[eval_start_idx : eval_end_idx + 1]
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

    exec_cfg = ExecutionConfig(
        initial_capital=request.initial_capital,
        fee_model=request.fee_model,
        cost_bps=request.cost_bps,
        share_rounding=request.share_rounding,
        slippage_mode=request.slippage_mode,
        slippage_bps=request.slippage_bps,
        use_dtb3_rf=request.use_dtb3_rf,
        cash_interest=request.cash_interest,
        custom_commission_bps=request.custom_commission_bps,
        custom_min_fee=request.custom_min_fee,
        custom_sell_stamp_bps=request.custom_sell_stamp_bps,
        custom_per_share_fee=request.custom_per_share_fee,
    )
    rf_daily_map = (
        dtb3_daily_rate_map(fred_bundle, eval_dates)
        if (request.use_dtb3_rf or request.cash_interest)
        else {}
    )
    rf_arr = np.array([float(rf_daily_map.get(d, 0.0)) for d in eval_dates], dtype=float)
    amihud_map, adv20_map = _build_amihud_adv_maps(eval_dates, active_syms, prepared_map)

    sim = simulate_target_weights(
        eval_dates,
        active_syms,
        open_map,
        close_map,
        valid_map,
        eval_weights,
        exec_cfg,
        reasons_by_day=eval_reasons,
        amihud_map=amihud_map,
        adv20_map=adv20_map,
        rf_daily_series=rf_arr if (request.use_dtb3_rf or request.cash_interest) else None,
        lot_sizes=lot_sizes,
    )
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
    cost_bps: float = 10.0,
    initial_capital: float = 100_000.0,
    fee_model: str = "fixed_bps",
    share_rounding: str = "fractional",
    slippage_mode: str = "none",
    slippage_bps: float = 0.0,
    use_dtb3_rf: bool = False,
    cash_interest: bool = False,
    start_date: str | None = None,
    end_date: str | None = None,
    min_warmup_bars: int = 252,
    lot_sizes: dict[str, int] | None = None,
    strategies_root: Path | None = None,
    timeout_seconds: float = 45.0,
) -> dict[str, Any]:
    """为自由 Python 策略脚本运行多起点、多时间尺度稳健性矩阵（每格从 100% 现金独立起算）。"""
    import calendar as pycal
    from datetime import date as dt_date

    from .backtest import _classify_horizon_cell, _median_or_none

    try:
        code, script_label, code_hash = resolve_script_source(
            base_dir, script_file=script_file, script_code=script_code, strategies_root=strategies_root
        )
        ast_info = validate_python_script_ast(code)
    except (ScriptSecurityError, FileNotFoundError) as exc:
        return {"available": False, "reason": str(exc)}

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
    causality = run_causality_check(
        code, all_dates, active_syms, prepared_map, macro_by_date,
        timeout_seconds=timeout_seconds,
    )
    if not causality.get("passed", False):
        return {"available": False, "reason": causality.get("reason", "未来函数体检未通过"), "causality_check": causality}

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
    rf_daily_map = dtb3_daily_rate_map(fred_bundle, all_dates) if (use_dtb3_rf or cash_interest) else {}
    rf_all = np.array([float(rf_daily_map.get(d, 0.0)) for d in all_dates], dtype=float)

    exec_cfg = ExecutionConfig(
        initial_capital=initial_capital,
        fee_model=fee_model,
        cost_bps=cost_bps,
        share_rounding=share_rounding,
        slippage_mode=slippage_mode,
        slippage_bps=slippage_bps,
        use_dtb3_rf=use_dtb3_rf,
        cash_interest=cash_interest,
    )

    # 切分起点月份列表（修正 m_add - 1 严格对齐自然月数，消除 13 个月 Off-by-One）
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

    # 先收集全部有效窗口，在单次隔离子进程内对每格独立重置 state={} 与 prev_weights={} 批量运行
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
    win_weights_batch: list[list[dict[str, float] | None]] = []
    if valid_win_pairs:
        bw_res = _invoke_worker_subprocess(
            {
                "code": code,
                "dates": all_dates,
                "symbols": active_syms,
                "frames": _serialize_prepared_for_worker(prepared_map, active_syms),
                "macro_by_date": macro_by_date,
                "windows": valid_win_pairs,
            },
            timeout_seconds=timeout_seconds,
        )
        if not bw_res.get("ok"):
            return {"available": False, "reason": bw_res.get("error", "多起点窗口批量执行失败")}
        win_weights_batch = bw_res["window_weights"]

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

        win_w_list = win_weights_batch[batch_ptr]
        batch_ptr += 1
        sl = slice(win_start_idx, win_end_idx + 1)
        w_dates = all_dates[sl]
        w_open = {s: open_map[s][sl] for s in active_syms}
        w_close = {s: close_map[s][sl] for s in active_syms}
        w_valid = {s: valid_map[s][sl] for s in active_syms}
        w_ami = {s: amihud_map[s][sl] for s in active_syms}
        w_adv = {s: adv20_map[s][sl] for s in active_syms}
        w_rf = rf_all[sl] if (use_dtb3_rf or cash_interest) else None

        sim_s = simulate_target_weights(
            w_dates, active_syms, w_open, w_close, w_valid, win_w_list, exec_cfg,
            amihud_map=w_ami, adv20_map=w_adv, rf_daily_series=w_rf, lot_sizes=lot_sizes,
        )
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
        "causality_check": causality,
        "strategy_params": {},
        "overlays_enabled": [],
        "horizon_months": horizon_months,
        "window_mode": window_mode,
        "cost_bps": cost_bps,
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
