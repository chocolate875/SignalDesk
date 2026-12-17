"""独立短生命周期子进程沙箱执行器（由 signaldesk.script_runner 调用，严禁在主进程 exec）。

纵深防御说明：
1. 环境变量经 `strategy_worker_environment()` 彻底剥离所有 API Key、AppData 与用户目录；
2. 提前打开输出文件句柄并导入内部 `PortfolioLedger` 后，在 `exec()` 前安装不可撤销的 CPython `sys.addaudithook`，
   硬拦截 `subprocess.*`、`socket.*`、`ctypes.*`、`os.system`/`os.posix_spawn` 与一切写文件/非运行库读文件操作；
3. `BarContext` 通过闭包私有化行情与指标表，实例属性不暴露未截断全历史 DataFrame；
4. 逐日执行 T 日开盘模拟撮合 → T 日收盘向 `on_bar(ctx)` 反馈真实模拟持仓、现金、均价、成交与未成交原因，
   兼容旧目标权重返回、`None` 自然持有与阶段 7.2 显式单标的分批建仓/退出指令（`orders`）。
"""

from __future__ import annotations

import builtins
import json
import math
import pickle
import sys
import traceback
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from signaldesk.execution import ExecutionConfig, PortfolioLedger

ALLOWED_ROOT_MODULES: frozenset[str] = frozenset(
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

ALLOWED_EXACT_PREFIXES: tuple[str, ...] = ("signaldesk.operators",)

SAFE_BUILTIN_NAMES: tuple[str, ...] = (
    "abs",
    "all",
    "any",
    "bool",
    "dict",
    "enumerate",
    "filter",
    "float",
    "frozenset",
    "int",
    "isinstance",
    "issubclass",
    "len",
    "list",
    "map",
    "max",
    "min",
    "pow",
    "range",
    "reversed",
    "round",
    "set",
    "slice",
    "sorted",
    "str",
    "sum",
    "tuple",
    "zip",
    "Exception",
    "ValueError",
    "TypeError",
    "KeyError",
    "IndexError",
    "ZeroDivisionError",
)

_BLOCKED_AUDIT_PREFIXES: tuple[str, ...] = (
    "subprocess.",
    "socket.",
    "ctypes.",
    "webbrowser.",
    "urllib.",
    "http.client.",
    "ftplib.",
    "smtplib.",
    "telnetlib.",
    "winreg.",
    "shutil.",
)

_BLOCKED_AUDIT_EVENTS: frozenset[str] = frozenset(
    {
        "os.system",
        "os.posix_spawn",
        "os.spawn",
        "os.fork",
        "os.exec",
        "os.startfile",
        "os.remove",
        "os.unlink",
        "os.rmdir",
        "os.mkdir",
        "os.rename",
        "os.replace",
        "os.chmod",
        "os.chown",
        "os.putenv",
        "os.unsetenv",
        "os.listdir",
        "os.scandir",
        "os.walk",
    }
)


def _install_audit_hook() -> None:
    """安装不可撤销的 CPython 审计钩子：硬拦截网络、子进程、ctypes 与非运行库文件读写。"""
    allowed_roots = []
    for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, str(Path(__file__).resolve().parent.parent)):
        if p:
            try:
                allowed_roots.append(str(Path(p).resolve()).lower())
            except OSError:
                pass

    def _hook(event: str, args: tuple[Any, ...]) -> None:
        if event in _BLOCKED_AUDIT_EVENTS or any(event.startswith(px) for px in _BLOCKED_AUDIT_PREFIXES):
            raise PermissionError(f"安全沙箱拒绝底层系统操作：{event}")
        if event == "open":
            path_arg = args[0] if len(args) > 0 else None
            mode_arg = str(args[1]) if len(args) > 1 and args[1] is not None else "r"
            flags_arg = args[2] if len(args) > 2 else 0
            if any(ch in mode_arg for ch in ("w", "a", "x", "+")):
                raise PermissionError("安全沙箱禁止写入本地文件")
            if isinstance(flags_arg, int) and (flags_arg & 0x0003) != 0:
                raise PermissionError("安全沙箱禁止非只读文件打开")
            if isinstance(path_arg, (str, bytes, Path)):
                try:
                    raw = path_arg.decode("utf-8", errors="ignore") if isinstance(path_arg, bytes) else str(path_arg)
                    resolved = str(Path(raw).resolve()).lower()
                except OSError:
                    raise PermissionError("安全沙箱拒绝非法文件路径") from None
                if not any(resolved.startswith(r) for r in allowed_roots):
                    raise PermissionError(f"安全沙箱禁止读取工作区外文件：{raw}")

    sys.addaudithook(_hook)


def _restricted_import(name: str, globals_dict=None, locals_dict=None, fromlist=(), level: int = 0):
    if level != 0:
        raise ImportError("沙箱策略禁止相对导入")
    root = name.split(".")[0]
    if root in ALLOWED_ROOT_MODULES:
        return builtins.__import__(name, globals_dict, locals_dict, fromlist, 0)
    if any(name == p or name.startswith(p + ".") for p in ALLOWED_EXACT_PREFIXES):
        return builtins.__import__(name, globals_dict, locals_dict, fromlist, 0)
    raise ImportError(f"沙箱禁止导入模块：{name}")


def _safe_builtins() -> dict[str, Any]:
    out = {k: getattr(builtins, k) for k in SAFE_BUILTIN_NAMES if hasattr(builtins, k)}
    out["__import__"] = _restricted_import
    out["None"] = None
    out["True"] = True
    out["False"] = False
    return out


def _make_bar_context(
    *,
    index: int,
    date_str: str,
    symbols: list[str],
    frames: dict[str, pd.DataFrame],
    valid_pos: dict[str, list[int]],
    custom_indicators: dict[str, dict[str, np.ndarray]],
    macro_row: dict[str, Any],
    prev_weights: dict[str, float],
    state: dict[str, Any],
    portfolio: dict[str, Any],
):
    """通过闭包彻底隔离底层全历史 frames 与 custom_indicators，实例属性绝不暴露未截断对象。"""

    def _last_valid_idx(symbol: str) -> int:
        pos_list = valid_pos.get(symbol)
        if not pos_list:
            return -1
        for k in range(index, -1, -1):
            if pos_list[k] >= 0:
                return pos_list[k]
        return -1

    def _val(symbol: str, col: str) -> float | None:
        r_idx = _last_valid_idx(symbol)
        if r_idx < 0:
            return None
        df = frames.get(symbol)
        if df is None or col not in df.columns:
            return None
        v = df[col].iloc[r_idx]
        if v is None or (isinstance(v, float) and not math.isfinite(v)):
            return None
        try:
            fv = float(v)
            return fv if math.isfinite(fv) else None
        except (TypeError, ValueError):
            return None

    positions_copy = {k: dict(v) for k, v in (portfolio.get("positions") or {}).items()}
    fills_copy = [dict(x) for x in (portfolio.get("last_fills") or [])]
    unfilled_copy = [dict(x) for x in (portfolio.get("unfilled_orders") or [])]
    tranches_all = [dict(x) for x in (portfolio.get("tranches") or [])]

    class BarContext:
        __slots__ = (
            "index",
            "date",
            "symbols",
            "macro",
            "prev_weights",
            "state",
            "cash",
            "equity",
            "positions",
            "last_fills",
            "unfilled_orders",
        )

        def __init__(self) -> None:
            self.index = index
            self.date = date_str
            self.symbols = list(symbols)
            self.macro = dict(macro_row)
            self.prev_weights = dict(prev_weights)
            self.state = state
            self.cash = float(portfolio.get("cash", 0.0))
            self.equity = float(portfolio.get("equity", 0.0))
            self.positions = positions_copy
            self.last_fills = fills_copy
            self.unfilled_orders = unfilled_copy

        @property
        def available_symbols(self) -> list[str]:
            return [s for s in self.symbols if valid_pos[s][index] >= 0]

        def position(self, symbol: str) -> dict[str, Any]:
            rec = positions_copy.get(symbol)
            if rec is not None:
                return dict(rec)
            return {
                "symbol": symbol,
                "shares": 0.0,
                "avg_cost": 0.0,
                "last_price": 0.0,
                "market_value": 0.0,
                "weight": 0.0,
                "unrealized_pnl": 0.0,
                "unrealized_pnl_pct": 0.0,
                "filled_buy_tranches": 0,
                "filled_sell_tranches": 0,
            }

        def shares(self, symbol: str) -> float:
            rec = positions_copy.get(symbol)
            return float(rec["shares"]) if rec else 0.0

        def avg_cost(self, symbol: str) -> float:
            rec = positions_copy.get(symbol)
            return float(rec["avg_cost"]) if rec else 0.0

        def actual_weight(self, symbol: str) -> float:
            rec = positions_copy.get(symbol)
            return float(rec["weight"]) if rec else 0.0

        def tranches(self, symbol: str | None = None) -> list[dict[str, Any]]:
            if symbol is None:
                return [dict(x) for x in tranches_all]
            return [dict(x) for x in tranches_all if x.get("symbol") == symbol]

        def close(self, symbol: str) -> float | None:
            return _val(symbol, "close")

        def open(self, symbol: str) -> float | None:
            return _val(symbol, "open")

        def high(self, symbol: str) -> float | None:
            return _val(symbol, "high")

        def low(self, symbol: str) -> float | None:
            return _val(symbol, "low")

        def volume(self, symbol: str) -> float | None:
            return _val(symbol, "volume")

        def history(
            self,
            symbol: str,
            window: int = 60,
            cols: list[str] | None = None,
        ) -> pd.DataFrame:
            r_idx = _last_valid_idx(symbol)
            df = frames.get(symbol)
            if r_idx < 0 or df is None or df.empty:
                return pd.DataFrame()
            start = max(0, r_idx - max(1, int(window)) + 1)
            sub = df.iloc[start : r_idx + 1]
            if cols:
                keep = [c for c in cols if c in sub.columns]
                sub = sub[keep]
            return sub.copy()

        def indicator(self, symbol: str, name: str) -> Any:
            r_idx = _last_valid_idx(symbol)
            if r_idx < 0:
                return None
            cust = custom_indicators.get(symbol)
            if cust and name in cust:
                arr = cust[name]
                if r_idx < len(arr):
                    v = arr[r_idx]
                    if isinstance(v, (float, np.floating)):
                        return float(v) if math.isfinite(float(v)) else None
                    return v
            df = frames.get(symbol)
            if df is not None and name in df.columns:
                v = df[name].iloc[r_idx]
                if isinstance(v, (float, np.floating)):
                    return float(v) if math.isfinite(float(v)) else None
                if isinstance(v, (np.bool_, bool)):
                    return bool(v)
                if pd.isna(v):
                    return None
                return v
            return None

        def indicator_series(self, symbol: str, name: str, window: int = 60) -> np.ndarray:
            r_idx = _last_valid_idx(symbol)
            if r_idx < 0:
                return np.array([], dtype=float)
            start = max(0, r_idx - max(1, int(window)) + 1)
            cust = custom_indicators.get(symbol)
            if cust and name in cust:
                return np.asarray(cust[name][start : r_idx + 1], dtype=float).copy()
            df = frames.get(symbol)
            if df is not None and name in df.columns:
                return pd.to_numeric(df[name].iloc[start : r_idx + 1], errors="coerce").to_numpy(dtype=float)
            return np.array([], dtype=float)

    return BarContext()


def _sanitize_order_item(raw: Any, symbols: list[str], d_str: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"on_bar(ctx) 在 {d_str} 返回的 orders 项必须为字典")
    sym = str(raw.get("symbol") or "").strip().upper()
    if sym not in symbols and f"{sym}.US" in symbols:
        sym = f"{sym}.US"
    side = str(raw.get("side") or "").strip().upper()
    if side not in {"BUY", "SELL"}:
        raise ValueError(f"on_bar(ctx) 在 {d_str} 返回了不支持的买卖方向：{raw.get('side')}")
    out: dict[str, Any] = {
        "symbol": sym,
        "side": side,
    }
    for num_key in ("amount", "shares", "equity_pct", "cash_pct", "position_pct", "max_fill_ratio"):
        if num_key in raw and raw[num_key] is not None:
            fv = float(raw[num_key])
            if not math.isfinite(fv) or fv < 0.0:
                raise ValueError(f"on_bar(ctx) 在 {d_str} 订单字段 {num_key} 必须为非负有限数")
            out[num_key] = fv
    if raw.get("tranche_id") is not None:
        out["tranche_id"] = str(raw["tranche_id"]).strip()[:48]
    if raw.get("reason") is not None:
        out["reason"] = str(raw["reason"]).strip()[:120]
    elif raw.get("trigger") is not None:
        out["reason"] = str(raw["trigger"]).strip()[:120]
    return out


def _serialize_sim_result(sim: dict[str, Any]) -> dict[str, Any]:
    out = dict(sim)
    for arr_key in ("nav", "capital_curve", "exposure"):
        if arr_key in out and isinstance(out[arr_key], np.ndarray):
            out[arr_key] = [round(float(x), 8) for x in out[arr_key].tolist()]
    return out


def _run_bar_loop(
    *,
    on_bar,
    dates: list[str],
    symbols: list[str],
    frames: dict[str, pd.DataFrame],
    valid_pos: dict[str, list[int]],
    custom_indicators: dict[str, dict[str, np.ndarray]],
    macro_by_date: dict[str, dict[str, Any]],
    warmup_bars: int,
    start_idx: int,
    end_idx: int,
    eval_start_idx: int,
    exec_cfg: ExecutionConfig,
    amihud_by_sym: dict[str, list[float | None]] | None = None,
    adv20_by_sym: dict[str, list[float | None]] | None = None,
    rf_daily_list: list[float] | None = None,
    lot_sizes: dict[str, int] | None = None,
) -> dict[str, Any]:
    win_dates = dates[start_idx : end_idx + 1]
    ledger = PortfolioLedger(win_dates, symbols, exec_cfg, lot_sizes=lot_sizes)

    ledger_days = []
    actions_by_day: list[dict[str, Any] | None] = []
    weights_by_day: list[dict[str, float] | None] = []
    reasons_by_day: list[dict[str, str]] = []
    plot_series: dict[str, list[list[Any]]] = {}
    prev_weights: dict[str, float] = {s: 0.0 for s in symbols}
    state: dict[str, Any] = {}
    default_macro = {
        "macro_available": False,
        "quadrant_code": "unavailable",
        "red_count": 0,
        "macro_headwind_flag": False,
        "macro_exposure_multiplier": 1.0,
    }

    open_cols: dict[str, np.ndarray] = {}
    close_cols: dict[str, np.ndarray] = {}
    for s in symbols:
        df = frames[s]
        open_cols[s] = pd.to_numeric(df["open"], errors="coerce").to_numpy(dtype=float) if "open" in df.columns else np.array([], dtype=float)
        close_cols[s] = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float) if "close" in df.columns else np.array([], dtype=float)

    for local_t, global_t in enumerate(range(start_idx, end_idx + 1)):
        d_str = dates[global_t]
        open_row: dict[str, float] = {}
        close_row: dict[str, float] = {}
        valid_row: dict[str, bool] = {}
        for s in symbols:
            r_idx = valid_pos[s][global_t]
            if r_idx >= 0 and r_idx < len(open_cols[s]) and r_idx < len(close_cols[s]):
                op_v = float(open_cols[s][r_idx])
                cp_v = float(close_cols[s][r_idx])
                if math.isfinite(op_v) and op_v > 0.0 and math.isfinite(cp_v) and cp_v > 0.0:
                    valid_row[s] = True
                    open_row[s] = op_v
                    close_row[s] = cp_v
                    continue
            valid_row[s] = False
            open_row[s] = 0.0
            close_row[s] = 0.0

        ami_prev = None
        adv_prev = None
        rf_prev = None
        if local_t > 0:
            prev_gt = global_t - 1
            if amihud_by_sym:
                ami_prev = {
                    s: amihud_by_sym[s][prev_gt]
                    for s in symbols
                    if s in amihud_by_sym and prev_gt < len(amihud_by_sym[s])
                }
            if adv20_by_sym:
                adv_prev = {
                    s: adv20_by_sym[s][prev_gt]
                    for s in symbols
                    if s in adv20_by_sym and prev_gt < len(adv20_by_sym[s])
                }
            if rf_daily_list and prev_gt < len(rf_daily_list):
                rf_prev = float(rf_daily_list[prev_gt])

        ledger.step_open(
            local_t,
            open_row,
            valid_row,
            amihud_prev_row=ami_prev,
            adv20_prev_row=adv_prev,
            rf_prev=rf_prev,
        )
        portfolio_snap = ledger.step_close(local_t, close_row, valid_row)
        ledger_days.append({k: portfolio_snap[k] for k in ("cash", "positions", "last_fills")})

        if global_t < warmup_bars:
            actions_by_day.append(None)
            weights_by_day.append(None)
            reasons_by_day.append({})
            continue

        ctx = _make_bar_context(
            index=global_t,
            date_str=d_str,
            symbols=symbols,
            frames=frames,
            valid_pos=valid_pos,
            custom_indicators=custom_indicators,
            macro_row=macro_by_date.get(d_str) or default_macro,
            prev_weights=prev_weights,
            state=state,
            portfolio=portfolio_snap,
        )
        raw_res = on_bar(ctx)
        if raw_res is None:
            actions_by_day.append(None)
            weights_by_day.append(None)
            reasons_by_day.append({})
            continue

        raw_plot: dict[str, Any] = {}
        if isinstance(raw_res, dict):
            if isinstance(raw_res.get("plot"), dict):
                raw_plot = raw_res["plot"]
            elif isinstance(raw_res.get("plot_series"), dict):
                raw_plot = raw_res["plot_series"]

        if global_t >= eval_start_idx and raw_plot:
            for p_name, p_val in list(raw_plot.items())[:6]:
                try:
                    fv = float(p_val)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv):
                    plot_series.setdefault(str(p_name)[:40], []).append([d_str, round(fv, 4)])

        # 模式 A：显式单标的分批建仓/退出指令（orders）
        if isinstance(raw_res, list) or (isinstance(raw_res, dict) and "orders" in raw_res):
            raw_orders = raw_res if isinstance(raw_res, list) else raw_res.get("orders")
            if not raw_orders:
                actions_by_day.append(None)
                weights_by_day.append(None)
                reasons_by_day.append({})
                continue
            if not isinstance(raw_orders, list):
                raise ValueError(f"on_bar(ctx) 在 {d_str} 返回的 orders 必须为列表")
            clean_orders = [_sanitize_order_item(item, symbols, d_str) for item in raw_orders]
            ledger.submit_orders(d_str, clean_orders)
            actions_by_day.append({"kind": "orders", "orders": clean_orders})
            weights_by_day.append(None)
            reasons_by_day.append({})
            continue

        # 模式 B：全组合目标权重（兼容既有全部脚本）
        raw_w: dict[str, Any] = {}
        raw_reasons: dict[str, str] = {}
        if isinstance(raw_res, dict) and (
            "weights" in raw_res and (raw_res["weights"] is None or isinstance(raw_res["weights"], dict))
        ):
            raw_reasons = (
                {str(k): str(v)[:120] for k, v in (raw_res.get("reasons") or {}).items()}
                if isinstance(raw_res.get("reasons"), dict)
                else {}
            )
            if raw_res["weights"] is None:
                actions_by_day.append(None)
                weights_by_day.append(None)
                reasons_by_day.append(raw_reasons)
                continue
            raw_w = raw_res["weights"]
        elif isinstance(raw_res, dict):
            raw_w = raw_res
        else:
            raise ValueError(f"on_bar(ctx) 在 {d_str} 返回了不支持的类型：{type(raw_res).__name__}")

        clean_w: dict[str, float] = {}
        for s in symbols:
            v = raw_w.get(s, 0.0)
            if v is None:
                fv = 0.0
            else:
                fv = float(v)
                if not math.isfinite(fv):
                    fv = 0.0
            clean_w[s] = max(0.0, min(1.0, fv))

        ledger.submit_weights(d_str, clean_w, raw_reasons)
        actions_by_day.append({"kind": "weights", "weights": clean_w})
        weights_by_day.append(clean_w)
        reasons_by_day.append(raw_reasons)
        prev_weights = clean_w

    sim_result = _serialize_sim_result(ledger.finalize())
    return {
        "sim": sim_result,
        "ledger_days": ledger_days,
        "actions_by_day": actions_by_day,
        "weights_by_day": weights_by_day,
        "reasons_by_day": reasons_by_day,
        "plot_series": plot_series,
    }


def _build_exec_cfg(raw: dict[str, Any] | None) -> ExecutionConfig:
    if not isinstance(raw, dict):
        return ExecutionConfig()
    return ExecutionConfig(
        initial_capital=float(raw.get("initial_capital", 5_000.0)),
        fee_model=str(raw.get("fee_model", "longbridge")),
        cost_bps=float(raw.get("cost_bps", 10.0)),
        share_rounding=str(raw.get("share_rounding", "lot")),
        slippage_mode=str(raw.get("slippage_mode", "none")),
        slippage_bps=float(raw.get("slippage_bps", 0.0)),
        use_dtb3_rf=bool(raw.get("use_dtb3_rf", False)),
        cash_interest=bool(raw.get("cash_interest", False)),
        qty_step=float(raw.get("qty_step", 0.0)),
        custom_commission_bps=float(raw.get("custom_commission_bps", 5.0)),
        custom_min_fee=float(raw.get("custom_min_fee", 0.0)),
        custom_sell_stamp_bps=float(raw.get("custom_sell_stamp_bps", 0.0)),
        custom_per_share_fee=float(raw.get("custom_per_share_fee", 0.0)),
        custom_fee=dict(raw["custom_fee"]) if isinstance(raw.get("custom_fee"), dict) else None,
    )


def _execute_payload(payload: dict[str, Any]) -> dict[str, Any]:
    code: str = str(payload["code"])
    dates: list[str] = list(payload["dates"])
    symbols: list[str] = list(payload["symbols"])
    raw_frames: dict[str, dict[str, list[Any]]] = payload["frames"]
    macro_by_date: dict[str, dict[str, Any]] = payload.get("macro_by_date") or {}
    eval_start_idx: int = int(payload.get("eval_start_idx", 0))
    eval_end_idx: int = int(payload.get("eval_end_idx", len(dates) - 1))
    windows: list[list[int]] | None = payload.get("windows")
    return_indicator_digest: bool = bool(payload.get("return_indicator_digest", False))
    exec_cfg = _build_exec_cfg(payload.get("exec_cfg"))
    amihud_by_sym = payload.get("amihud_by_sym")
    adv20_by_sym = payload.get("adv20_by_sym")
    rf_daily_list = payload.get("rf_daily_list")
    lot_sizes = payload.get("lot_sizes")

    frames: dict[str, pd.DataFrame] = {}
    valid_pos: dict[str, list[int]] = {}
    for sym in symbols:
        df = pd.DataFrame(raw_frames[sym])
        frames[sym] = df
        date_to_idx = {str(d): i for i, d in enumerate(df["date"].tolist())} if "date" in df.columns else {}
        valid_pos[sym] = [date_to_idx.get(d, -1) for d in dates]

    ns: dict[str, Any] = {
        "__builtins__": _safe_builtins(),
        "__name__": "__signaldesk_strategy__",
        "np": np,
        "pd": pd,
        "math": math,
    }
    exec(compile(code, "<strategy.py>", "exec"), ns, ns)

    on_bar = ns.get("on_bar")
    if not callable(on_bar):
        raise ValueError("策略脚本必须定义可调用函数 on_bar(ctx)")

    warmup_bars = max(0, int(ns.get("WARMUP_BARS", 0) or 0))
    custom_indicators: dict[str, dict[str, np.ndarray]] = {s: {} for s in symbols}

    compute_fn = ns.get("compute_indicators")
    if callable(compute_fn):
        data_copy = {s: df.copy() for s, df in frames.items()}
        out_ind = compute_fn(data_copy)
        if isinstance(out_ind, dict):
            for sym, val in out_ind.items():
                if sym not in frames:
                    continue
                n_rows = len(frames[sym])
                if isinstance(val, pd.DataFrame):
                    for col in val.columns:
                        arr = val[col].to_numpy()
                        if len(arr) == n_rows:
                            custom_indicators[sym][str(col)] = arr
                elif isinstance(val, dict):
                    for col, seq in val.items():
                        arr = np.asarray(seq)
                        if len(arr) == n_rows:
                            custom_indicators[sym][str(col)] = arr

    ind_digest: dict[str, dict[str, list[float | None]]] | None = None
    if return_indicator_digest:
        ind_digest = {}
        for sym, cmap in custom_indicators.items():
            if not cmap:
                continue
            ind_digest[sym] = {}
            for cname, arr in cmap.items():
                vals: list[float | None] = []
                for x in arr:
                    try:
                        fx = float(x)
                        vals.append(fx if math.isfinite(fx) else None)
                    except (TypeError, ValueError):
                        vals.append(None)
                ind_digest[sym][cname] = vals

    if windows is not None:
        # 多起点矩阵独立窗口批量运行：每窗起点彻底重置 state={} 与独立模拟账本
        window_sims: list[dict[str, Any]] = []
        for win_s, win_e in windows:
            run_out = _run_bar_loop(
                on_bar=on_bar,
                dates=dates,
                symbols=symbols,
                frames=frames,
                valid_pos=valid_pos,
                custom_indicators=custom_indicators,
                macro_by_date=macro_by_date,
                warmup_bars=warmup_bars,
                start_idx=int(win_s),
                end_idx=int(win_e),
                eval_start_idx=int(win_s),
                exec_cfg=exec_cfg,
                amihud_by_sym=amihud_by_sym,
                adv20_by_sym=adv20_by_sym,
                rf_daily_list=rf_daily_list,
                lot_sizes=lot_sizes,
            )
            window_sims.append(run_out["sim"])
        return {
            "ok": True,
            "window_sims": window_sims,
            "warmup_bars": warmup_bars,
            "indicator_digest": ind_digest,
        }

    run_out = _run_bar_loop(
        on_bar=on_bar,
        dates=dates,
        symbols=symbols,
        frames=frames,
        valid_pos=valid_pos,
        custom_indicators=custom_indicators,
        macro_by_date=macro_by_date,
        warmup_bars=warmup_bars,
        start_idx=eval_start_idx,
        end_idx=eval_end_idx,
        eval_start_idx=eval_start_idx,
        exec_cfg=exec_cfg,
        amihud_by_sym=amihud_by_sym,
        adv20_by_sym=adv20_by_sym,
        rf_daily_list=rf_daily_list,
        lot_sizes=lot_sizes,
    )

    return {
        "ok": True,
        "sim": run_out["sim"],
        "ledger_days": run_out["ledger_days"] if return_indicator_digest else [],
        "actions_by_day": run_out["actions_by_day"],
        "weights_by_day": run_out["weights_by_day"],
        "reasons_by_day": run_out["reasons_by_day"],
        "plot_series": run_out["plot_series"],
        "warmup_bars": warmup_bars,
        "indicator_digest": ind_digest,
    }


def main() -> int:
    if len(sys.argv) < 3:
        sys.stderr.write("usage: python -m signaldesk._script_worker <input.pkl> <output.json>\n")
        return 2
    in_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2])
    with in_path.open("rb") as fh:
        payload = pickle.load(fh)
    # 提前打开输出文件句柄，随后安装不可撤销的审计钩子，确保策略代码期间连任何写文件 open() 都被硬拒绝
    out_fh = out_path.open("w", encoding="utf-8")
    _install_audit_hook()
    try:
        if "checks" in payload:
            checks = []
            for case in payload["checks"]:
                run = _execute_payload(case)
                checks.append({k: run[k] for k in (
                    "indicator_digest", "actions_by_day", "ledger_days", "warmup_bars"
                )})
            result = {"ok": True, "checks": checks}
        else:
            result = _execute_payload(payload)
    except Exception as exc:
        tb_lines = traceback.format_exc().splitlines()
        result = {
            "ok": False,
            "error": str(exc) or exc.__class__.__name__,
            "traceback": "\n".join(tb_lines[-6:]),
        }
    try:
        out_fh.write(json.dumps(result, ensure_ascii=False, allow_nan=False))
    finally:
        out_fh.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
