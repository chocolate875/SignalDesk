"""独立短生命周期子进程沙箱执行器（由 signaldesk.script_runner 调用，严禁在主进程 exec）。

纵深防御说明：
1. 环境变量经 `strategy_worker_environment()` 彻底剥离所有 API Key、AppData 与用户目录；
2. 提前打开输出文件句柄后，在 `exec()` 前安装不可撤销的 CPython `sys.addaudithook`，
   硬拦截 `subprocess.*`、`socket.*`、`ctypes.*`、`os.system`/`os.posix_spawn` 与一切写文件/非运行库读文件操作；
3. `BarContext` 通过闭包私有化行情与指标表，实例属性不暴露未截断全历史 DataFrame；
4. 支持 `on_bar(ctx)` 返回 `None` 表示「维持当前股数自然漂移不触发再平衡」，以及多起点独立窗口批量运行。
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
            # 严禁任何写模式 open，仅放行只读加载 Python 运行库/包文件（如 import ta / pandas）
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

    class BarContext:
        __slots__ = ("index", "date", "symbols", "macro", "prev_weights", "state")

        def __init__(self) -> None:
            self.index = index
            self.date = date_str
            self.symbols = list(symbols)
            self.macro = dict(macro_row)
            self.prev_weights = dict(prev_weights)
            self.state = state

        @property
        def available_symbols(self) -> list[str]:
            return [s for s in self.symbols if valid_pos[s][index] >= 0]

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
) -> tuple[list[dict[str, float] | None], list[dict[str, str]], dict[str, list[list[Any]]]]:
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

    for t in range(start_idx, end_idx + 1):
        d_str = dates[t]
        if t < warmup_bars:
            weights_by_day.append(None)
            reasons_by_day.append({})
            continue

        ctx = _make_bar_context(
            index=t,
            date_str=d_str,
            symbols=symbols,
            frames=frames,
            valid_pos=valid_pos,
            custom_indicators=custom_indicators,
            macro_row=macro_by_date.get(d_str) or default_macro,
            prev_weights=prev_weights,
            state=state,
        )
        raw_res = on_bar(ctx)
        if raw_res is None:
            # 返回 None 表示「维持当前股数自然漂移，不触发再平衡」
            weights_by_day.append(None)
            reasons_by_day.append({})
            continue

        raw_w: dict[str, Any] = {}
        raw_reasons: dict[str, str] = {}
        raw_plot: dict[str, Any] = {}

        if isinstance(raw_res, dict) and ("weights" in raw_res and (raw_res["weights"] is None or isinstance(raw_res["weights"], dict))):
            raw_reasons = {str(k): str(v)[:120] for k, v in (raw_res.get("reasons") or {}).items()} if isinstance(raw_res.get("reasons"), dict) else {}
            raw_plot = raw_res.get("plot") if isinstance(raw_res.get("plot"), dict) else {}
            if raw_res["weights"] is None:
                weights_by_day.append(None)
                reasons_by_day.append(raw_reasons)
                if t >= eval_start_idx and raw_plot:
                    for p_name, p_val in list(raw_plot.items())[:6]:
                        try:
                            fv = float(p_val)
                        except (TypeError, ValueError):
                            continue
                        if math.isfinite(fv):
                            plot_series.setdefault(str(p_name)[:40], []).append([d_str, round(fv, 4)])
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

        weights_by_day.append(clean_w)
        reasons_by_day.append(raw_reasons)
        prev_weights = clean_w

        if t >= eval_start_idx and raw_plot:
            for p_name, p_val in list(raw_plot.items())[:6]:
                try:
                    fv = float(p_val)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv):
                    plot_series.setdefault(str(p_name)[:40], []).append([d_str, round(fv, 4)])

    return weights_by_day, reasons_by_day, plot_series


def _execute_payload(payload: dict[str, Any]) -> dict[str, Any]:
    code: str = str(payload["code"])
    dates: list[str] = list(payload["dates"])
    symbols: list[str] = list(payload["symbols"])
    raw_frames: dict[str, dict[str, list[Any]]] = payload["frames"]
    macro_by_date: dict[str, dict[str, Any]] = payload.get("macro_by_date") or {}
    eval_start_idx: int = int(payload.get("eval_start_idx", 0))
    windows: list[list[int]] | None = payload.get("windows")
    return_indicator_digest: bool = bool(payload.get("return_indicator_digest", False))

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
        # 多起点矩阵独立窗口批量运行：每窗起点彻底重置 state={} 与 prev_weights={}
        window_weights: list[list[dict[str, float] | None]] = []
        for win_s, win_e in windows:
            w_list, _, _ = _run_bar_loop(
                on_bar=on_bar,
                dates=dates,
                symbols=symbols,
                frames=frames,
                valid_pos=valid_pos,
                custom_indicators=custom_indicators,
                macro_by_date=macro_by_date,
                warmup_bars=0,  # 窗口前置预热由外层 min_warmup_bars 保证
                start_idx=int(win_s),
                end_idx=int(win_e),
                eval_start_idx=int(win_s),
            )
            window_weights.append(w_list)
        return {
            "ok": True,
            "window_weights": window_weights,
            "warmup_bars": warmup_bars,
            "indicator_digest": ind_digest,
        }

    weights_by_day, reasons_by_day, plot_series = _run_bar_loop(
        on_bar=on_bar,
        dates=dates,
        symbols=symbols,
        frames=frames,
        valid_pos=valid_pos,
        custom_indicators=custom_indicators,
        macro_by_date=macro_by_date,
        warmup_bars=warmup_bars,
        start_idx=0,
        end_idx=len(dates) - 1,
        eval_start_idx=eval_start_idx,
    )

    return {
        "ok": True,
        "weights_by_day": weights_by_day,
        "reasons_by_day": reasons_by_day,
        "plot_series": plot_series,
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
