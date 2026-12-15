"""安全、严格因果的策略表达式引擎（零 eval / 零 exec / 零未来函数）。

面向回测工作台开放 SignalDesk 全部已验证因子（基础价格均线、fusion-2.0.0 指标、
中级波浪与 126 日趋势通道、严格 shift(1) 因果点位与筹码分布、严格因果学术因子、
按发布时刻对齐的宏观水位以及持仓上下文），允许用户通过简洁布尔表达式编写自定义
买入 / 卖出 / 止损策略。

安全与因果铁律：
1. 仅使用 `ast.parse(..., mode="eval")` 白名单节点求值，严禁 `eval`、`exec`、属性访问、
   下标索引、导入或任意 Python 代码执行，并限制表达式长度、AST 节点数与递归深度；
2. 全部滚动算子仅允许正整数窗口（`1 <= n <= 252`），严禁负数偏移；
3. 第 T 日收盘求值仅可见 `<= T` 历史向量与截至 `T-1` 的持仓/点位状态，所有成交仍在
   `T+1` 日开盘价执行并扣除交易成本。
"""

from __future__ import annotations

import ast
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

MAX_EXPR_LENGTH = 600
MAX_AST_NODES = 160
MAX_AST_DEPTH = 20
MAX_WINDOW = 252


class ScriptValidationError(ValueError):
    """自定义策略脚本语法、安全或因子校验错误（面向前端可读中文提示）。"""


# 开放给用户的全部严格因果因子字典（按业务分组，同步下发前端供一键点击插入）
FACTOR_CATALOG: list[dict[str, Any]] = [
    # ---- 1. 价格与均线 ----
    {"name": "open", "group": "价格均线", "label": "开盘价", "type": "num", "engine": "base"},
    {"name": "high", "group": "价格均线", "label": "最高价", "type": "num", "engine": "base"},
    {"name": "low", "group": "价格均线", "label": "最低价", "type": "num", "engine": "base"},
    {"name": "close", "group": "价格均线", "label": "收盘价", "type": "num", "engine": "base"},
    {"name": "volume", "group": "价格均线", "label": "成交量", "type": "num", "engine": "base"},
    {"name": "ma20", "group": "价格均线", "label": "20日均线", "type": "num", "engine": "base"},
    {"name": "ma50", "group": "价格均线", "label": "50日均线", "type": "num", "engine": "base"},
    {"name": "ma200", "group": "价格均线", "label": "200日年线", "type": "num", "engine": "base"},
    {"name": "ema20", "group": "价格均线", "label": "20日指数均线", "type": "num", "engine": "base"},
    {"name": "ema50", "group": "价格均线", "label": "50日指数均线", "type": "num", "engine": "base"},
    {"name": "atr14", "group": "价格均线", "label": "14日真实波幅", "type": "num", "engine": "base"},
    {"name": "atr_pct", "group": "价格均线", "label": "ATR占收盘价(%)", "type": "num", "engine": "base"},
    # ---- 2. 趋势与动量指标（fusion-2.0.0） ----
    {"name": "score", "group": "趋势动量", "label": "日线融合分(0-100)", "type": "num", "engine": "base"},
    {"name": "trend_score", "group": "趋势动量", "label": "趋势维得分", "type": "num", "engine": "base"},
    {"name": "momentum_score", "group": "趋势动量", "label": "动量维得分", "type": "num", "engine": "base"},
    {"name": "volume_score", "group": "趋势动量", "label": "10日量价顺向分", "type": "num", "engine": "base"},
    {"name": "rsi14", "group": "趋势动量", "label": "RSI14(0-100)", "type": "num", "engine": "base"},
    {"name": "macd", "group": "趋势动量", "label": "MACD快线", "type": "num", "engine": "base"},
    {"name": "macd_signal", "group": "趋势动量", "label": "MACD信号线", "type": "num", "engine": "base"},
    {"name": "macd_hist", "group": "趋势动量", "label": "MACD柱", "type": "num", "engine": "base"},
    {"name": "rvol", "group": "趋势动量", "label": "相对成交量倍数", "type": "num", "engine": "base"},
    {"name": "bb_upper", "group": "趋势动量", "label": "布林上轨", "type": "num", "engine": "base"},
    {"name": "bb_mid", "group": "趋势动量", "label": "布林中轨", "type": "num", "engine": "base"},
    {"name": "bb_lower", "group": "趋势动量", "label": "布林下轨", "type": "num", "engine": "base"},
    {"name": "bb_pos", "group": "趋势动量", "label": "布林位置(0-1)", "type": "num", "engine": "base"},
    # ---- 3. 波浪与 126 日平行通道 ----
    {"name": "wave_uptrend", "group": "波浪通道", "label": "是否上升趋势(布尔)", "type": "bool", "engine": "wave"},
    {"name": "wave_downtrend", "group": "波浪通道", "label": "是否下降趋势(布尔)", "type": "bool", "engine": "wave"},
    {"name": "channel_upper", "group": "波浪通道", "label": "126日通道上轨", "type": "num", "engine": "wave"},
    {"name": "channel_mid", "group": "波浪通道", "label": "126日通道中轨", "type": "num", "engine": "wave"},
    {"name": "channel_lower", "group": "波浪通道", "label": "126日通道下轨", "type": "num", "engine": "wave"},
    {"name": "channel_pos_pct", "group": "波浪通道", "label": "通道内分位(%)", "type": "num", "engine": "wave"},
    {"name": "channel_slope_20d", "group": "波浪通道", "label": "通道20日斜率(%)", "type": "num", "engine": "wave"},
    {"name": "breakout_level", "group": "波浪通道", "label": "已确认波浪前高", "type": "num", "engine": "wave"},
    {"name": "invalidation_level", "group": "波浪通道", "label": "波浪结构反转位", "type": "num", "engine": "wave"},
    {"name": "last_confirmed_low", "group": "波浪通道", "label": "最近已确认波浪前低", "type": "num", "engine": "wave"},
    # ---- 4. 因果点位与 126 日筹码分布（严格 T-1 shift(1)） ----
    {"name": "buy_low", "group": "点位筹码", "label": "参考买区下沿(T-1)", "type": "num", "engine": "levels"},
    {"name": "buy_high", "group": "点位筹码", "label": "参考买区上沿(T-1)", "type": "num", "engine": "levels"},
    {"name": "sell_low", "group": "点位筹码", "label": "参考卖区下沿(T-1)", "type": "num", "engine": "levels"},
    {"name": "sell_high", "group": "点位筹码", "label": "参考卖区上沿(T-1)", "type": "num", "engine": "levels"},
    {"name": "stop_loss", "group": "点位筹码", "label": "参考防守止损位(T-1)", "type": "num", "engine": "levels"},
    {"name": "entry_rr", "group": "点位筹码", "label": "买点盈亏比(T-1)", "type": "num", "engine": "levels"},
    {"name": "ideal_buy", "group": "点位筹码", "label": "理想参考买价(T-1)", "type": "num", "engine": "levels"},
    {"name": "defense_level", "group": "点位筹码", "label": "筹码+波浪核心防守位(T-1)", "type": "num", "engine": "levels"},
    {"name": "trailing_stop", "group": "点位筹码", "label": "60日峰值2.5×ATR移动保护(T-1)", "type": "num", "engine": "levels"},
    {"name": "peak_60d", "group": "点位筹码", "label": "近60日收盘峰值(T-1)", "type": "num", "engine": "levels"},
    {"name": "buy_discount_pct", "group": "点位筹码", "label": "距参考买区空间(%)(T-1)", "type": "num", "engine": "levels"},
    # ---- 5. 严格因果学术因子 ----
    {"name": "residual_mom_z", "group": "学术因子", "label": "残差动量信息比Z", "type": "num", "engine": "academic"},
    {"name": "info_discreteness", "group": "学术因子", "label": "FIP离散度(越负越慢牛)", "type": "num", "engine": "academic"},
    {"name": "high_52w_ratio", "group": "学术因子", "label": "52周高点比(0-1)", "type": "num", "engine": "academic"},
    {"name": "yz_hv10", "group": "学术因子", "label": "10日Yang-Zhang波动(%)", "type": "num", "engine": "academic"},
    {"name": "yz_hv20", "group": "学术因子", "label": "20日Yang-Zhang波动(%)", "type": "num", "engine": "academic"},
    {"name": "yz_hv60", "group": "学术因子", "label": "60日Yang-Zhang波动(%)", "type": "num", "engine": "academic"},
    {"name": "vol_accel_ratio", "group": "学术因子", "label": "短长波动加速比HV10/60", "type": "num", "engine": "academic"},
    {"name": "max5_21d_pct", "group": "学术因子", "label": "近月MAX5单日涨幅(%)", "type": "num", "engine": "academic"},
    {"name": "overnight_20d_pct", "group": "学术因子", "label": "近20日隔夜累计(%)", "type": "num", "engine": "academic"},
    {"name": "intraday_20d_pct", "group": "学术因子", "label": "近20日盘中累计(%)", "type": "num", "engine": "academic"},
    {"name": "skew_60d", "group": "学术因子", "label": "近60日收益偏度", "type": "num", "engine": "academic"},
    {"name": "amihud_20d", "group": "学术因子", "label": "Amihud冲击成本", "type": "num", "engine": "academic"},
    # ---- 6. 宏观与持仓上下文 ----
    {"name": "macro_available", "group": "宏观与持仓", "label": "宏观数据有效(布尔)", "type": "bool", "engine": "macro"},
    {"name": "macro_red_count", "group": "宏观与持仓", "label": "宏观红灯数(0-6)", "type": "num", "engine": "macro"},
    {"name": "macro_headwind", "group": "宏观与持仓", "label": "是否宏观逆风(布尔)", "type": "bool", "engine": "macro"},
    {"name": "macro_exposure_mult", "group": "宏观与持仓", "label": "宏观建议敞口系数", "type": "num", "engine": "macro"},
    {"name": "in_position", "group": "宏观与持仓", "label": "当前是否持仓(布尔)", "type": "bool", "engine": "position"},
    {"name": "hold_days", "group": "宏观与持仓", "label": "已持仓交易日数", "type": "num", "engine": "position"},
    {"name": "entry_price", "group": "宏观与持仓", "label": "本次开仓均价", "type": "num", "engine": "position"},
    {"name": "unrealized_pnl_pct", "group": "宏观与持仓", "label": "当前持仓浮盈(%)", "type": "num", "engine": "position"},
    {"name": "peak_close_prev", "group": "宏观与持仓", "label": "截至昨日持仓峰值价", "type": "num", "engine": "position"},
]

FACTOR_BY_NAME: dict[str, dict[str, Any]] = {item["name"]: item for item in FACTOR_CATALOG}

FUNCTION_CATALOG: list[dict[str, Any]] = [
    {"name": "prev", "syntax": "prev(close, 1)", "desc": "取 n 日前的值（严格 n>=1）"},
    {"name": "sma", "syntax": "sma(close, 20)", "desc": "过去 n 日简单移动均值"},
    {"name": "std", "syntax": "std(close, 20)", "desc": "过去 n 日滚动标准差"},
    {"name": "highest", "syntax": "prev(highest(high, 20), 1)", "desc": "过去 n 日最高值"},
    {"name": "lowest", "syntax": "prev(lowest(low, 10), 1)", "desc": "过去 n 日最低值"},
    {"name": "cross_above", "syntax": "cross_above(ema20, ema50)", "desc": "昨日 <= 且今日上穿（金叉）"},
    {"name": "cross_below", "syntax": "cross_below(close, ma50)", "desc": "昨日 >= 且今日下穿（死叉）"},
    {"name": "pct_change", "syntax": "pct_change(close, 5)", "desc": "n 日涨跌幅百分比(%)"},
    {"name": "delta", "syntax": "delta(score, 5)", "desc": "与 n 日前差值"},
    {"name": "abs", "syntax": "abs(macd_hist)", "desc": "绝对值"},
    {"name": "min", "syntax": "min(ma20, ma50)", "desc": "两值取小"},
    {"name": "max", "syntax": "max(ma20, ma50)", "desc": "两值取大"},
    {"name": "clip", "syntax": "clip(rsi14, 0, 100)", "desc": "数值裁剪至 [lo, hi]"},
]

ALLOWED_FUNCTIONS: set[str] = {item["name"] for item in FUNCTION_CATALOG} | {"delay", "mean"}
POSITION_STATE_NAMES: set[str] = {
    "in_position",
    "hold_days",
    "entry_price",
    "unrealized_pnl_pct",
    "peak_close_prev",
}

SCRIPT_STARTER_EXAMPLES: list[dict[str, Any]] = [
    # ---- 四项低参数独立基础规则（每个 <= 1 组阈值，相互隔离，适合多起点稳健性对照） ----
    {
        "id": "elem_channel",
        "name": "通道回归 · 126日通道低吸高抛",
        "tier": "elementary",
        "primary": True,
        "param_count": 1,
        "desc": "单参数独立基础规则：126 日趋势通道分位 <= 30% 入场、>= 70% 退出（研究对照优先基准）。",
        "buy_expr": "channel_pos_pct <= 30",
        "sell_expr": "channel_pos_pct >= 70",
        "stop_expr": "",
    },
    {
        "id": "elem_peak",
        "name": "年度高点 · 52周高点回撤防守",
        "tier": "elementary",
        "primary": True,
        "param_count": 1,
        "desc": "单参数独立基础规则：满 252 日预热后收盘 >= 52周高点 80% 入场、跌破 75% 退出（研究对照基准）。",
        "buy_expr": "high_52w_ratio >= 0.80",
        "sell_expr": "high_52w_ratio < 0.75",
        "stop_expr": "",
    },
    {
        "id": "elem_swing",
        "name": "波浪前高 · 已确认峰谷突破（实验）",
        "tier": "elementary",
        "primary": False,
        "param_count": 0,
        "desc": "零参数独立实验规则：收盘突破昨日已确认波浪前高入场，跌破昨日已确认波浪前低退出。",
        "buy_expr": "close > breakout_level",
        "sell_expr": "close < last_confirmed_low",
        "stop_expr": "",
    },
    {
        "id": "elem_vol",
        "name": "波动加速 · 短长波动状态切换（实验）",
        "tier": "elementary",
        "primary": False,
        "param_count": 1,
        "desc": "单参数独立实验规则：Yang-Zhang HV10/HV60 <= 1.0 时在场，飙升 > 1.6 时避险离场。",
        "buy_expr": "vol_accel_ratio <= 1",
        "sell_expr": "vol_accel_ratio > 1.6",
        "stop_expr": "",
    },
    # ---- 多因子组合示例（未经跨期限稳健性验收，仅作可选实验模板） ----
    {
        "id": "residual_slow_bull",
        "name": "残差动量 + 慢牛趋势（实验）",
        "tier": "experimental",
        "primary": False,
        "param_count": 4,
        "desc": "可选实验模板：正残差动量且连续慢牛的上升趋势标的，跌破 50 日线或回撤 2.5×ATR 离场（SPY 自身残差缺失不触发）。",
        "buy_expr": "close > ma200 and residual_mom_z > 0.2 and info_discreteness < 0.02 and rsi14 < 68",
        "sell_expr": "cross_below(close, ma50) or (rsi14 > 78 and channel_pos_pct > 90)",
        "stop_expr": "close <= peak_close_prev - 2.5 * prev(atr14, 1)",
    },
    {
        "id": "wave_vp_support",
        "name": "波浪通道 + 筹码共振防守低吸（实验）",
        "tier": "experimental",
        "primary": False,
        "param_count": 2,
        "desc": "可选实验模板（信号偏稀少，须留意成交次数与在场比例）：上升波浪回踩买区且守住防守位时买入。",
        "buy_expr": "wave_uptrend and close <= buy_high and close >= defense_level and entry_rr >= 1.5",
        "sell_expr": "close >= sell_low or channel_pos_pct >= 92",
        "stop_expr": "close < last_confirmed_low or close <= stop_loss",
    },
    {
        "id": "ema_cross_macro",
        "name": "均线金叉 + 宏观逆风过滤（实验）",
        "tier": "experimental",
        "primary": False,
        "param_count": 2,
        "desc": "可选实验模板：EMA20 上穿 EMA50 且宏观有效非逆风时建仓，死叉或宏观红灯 >= 4 退出。",
        "buy_expr": "cross_above(ema20, ema50) and macro_available and not macro_headwind and rvol >= 0.9",
        "sell_expr": "cross_below(ema20, ema50) or macro_red_count >= 4",
        "stop_expr": "unrealized_pnl_pct <= -10",
    },
    {
        "id": "rsi_dip_quality",
        "name": "年线多头 RSI 超跌反抽（实验）",
        "tier": "experimental",
        "primary": False,
        "param_count": 4,
        "desc": "可选实验模板：年线上方且非彩票急涨过热，RSI14 < 32 低吸，反弹至 RSI > 68 或持满 20 日止盈。",
        "buy_expr": "close > ma200 and rsi14 < 32 and max5_21d_pct < 7",
        "sell_expr": "rsi14 > 68 or hold_days >= 20",
        "stop_expr": "close < ma200 or unrealized_pnl_pct <= -8",
    },
]


@dataclass(frozen=True)
class CompiledExpression:
    source: str
    tree: ast.Expression
    referenced_vars: frozenset[str]
    uses_position_state: bool
    engines: frozenset[str]


def _extract_positive_int(node: ast.AST, func_name: str) -> int:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        val = int(node.value)
        if 1 <= val <= MAX_WINDOW:
            return val
        raise ScriptValidationError(f"函数 {func_name}() 的窗口参数必须为 1~{MAX_WINDOW} 的正整数（禁止未来偏移）")
    raise ScriptValidationError(f"函数 {func_name}() 的窗口参数必须是正整数常量（1~{MAX_WINDOW}）")


def _validate_ast(node: ast.AST, *, depth: int, counter: list[int], refs: set[str], allow_position: bool) -> None:
    counter[0] += 1
    if counter[0] > MAX_AST_NODES:
        raise ScriptValidationError(f"表达式过于复杂（节点数超过 {MAX_AST_NODES} 上限）")
    if depth > MAX_AST_DEPTH:
        raise ScriptValidationError(f"表达式嵌套层数过深（超过 {MAX_AST_DEPTH} 层）")

    if isinstance(node, ast.Expression):
        _validate_ast(node.body, depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        return
    if isinstance(node, ast.BoolOp):
        if not isinstance(node.op, (ast.And, ast.Or)):
            raise ScriptValidationError("仅支持 and / or 逻辑运算")
        for val in node.values:
            _validate_ast(val, depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        return
    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, (ast.Not, ast.UAdd, ast.USub)):
            raise ScriptValidationError("仅支持 not / + / - 一元运算")
        _validate_ast(node.operand, depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        return
    if isinstance(node, ast.BinOp):
        if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
            raise ScriptValidationError("仅支持 +、-、*、/ 四则运算")
        _validate_ast(node.left, depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        _validate_ast(node.right, depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        return
    if isinstance(node, ast.Compare):
        allowed_cmp = (ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq)
        for op in node.ops:
            if not isinstance(op, allowed_cmp):
                raise ScriptValidationError("仅支持 <、<=、>、>=、==、!= 比较运算")
        _validate_ast(node.left, depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        for comp in node.comparators:
            _validate_ast(comp, depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        return
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, bool)):
            if isinstance(node.value, float) and not math.isfinite(node.value):
                raise ScriptValidationError("表达式包含非法无穷或 NaN 常量")
            return
        raise ScriptValidationError("常量仅支持数字与布尔值（True / False）")
    if isinstance(node, ast.Name):
        if node.id not in FACTOR_BY_NAME:
            raise ScriptValidationError(f"未识别的因子名称「{node.id}」，请从开放因子字典中选择")
        if (not allow_position) and node.id in POSITION_STATE_NAMES:
            raise ScriptValidationError(f"买入条件中不允许引用持仓态变量「{node.id}」，请在卖出或止损条件中使用")
        refs.add(node.id)
        return
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ScriptValidationError("严禁属性调用或动态函数调用，仅允许白名单内置函数")
        fname = node.func.id
        if fname not in ALLOWED_FUNCTIONS:
            raise ScriptValidationError(f"不允许调用函数「{fname}()」，仅开放白名单因果函数")
        if node.keywords:
            raise ScriptValidationError(f"函数 {fname}() 请使用位置参数（不支持关键字参数）")

        args = node.args
        if fname in {"prev", "delay", "pct_change", "delta"}:
            if len(args) not in (1, 2):
                raise ScriptValidationError(f"{fname}(x, n) 需要 1 或 2 个参数")
            _validate_ast(args[0], depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
            if len(args) == 2:
                _extract_positive_int(args[1], fname)
        elif fname in {"sma", "mean", "std", "highest", "lowest"}:
            if len(args) != 2:
                raise ScriptValidationError(f"{fname}(x, n) 需要 2 个参数：序列与正整数窗口 n")
            _validate_ast(args[0], depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
            _extract_positive_int(args[1], fname)
        elif fname in {"cross_above", "cross_below", "min", "max"}:
            if len(args) != 2:
                raise ScriptValidationError(f"{fname}(a, b) 需要 2 个参数")
            _validate_ast(args[0], depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
            _validate_ast(args[1], depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        elif fname == "abs":
            if len(args) != 1:
                raise ScriptValidationError("abs(x) 需要 1 个参数")
            _validate_ast(args[0], depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        elif fname == "clip":
            if len(args) != 3:
                raise ScriptValidationError("clip(x, lo, hi) 需要 3 个参数")
            for a in args:
                _validate_ast(a, depth=depth + 1, counter=counter, refs=refs, allow_position=allow_position)
        # 禁止把持仓态变量传给多日滚动函数（持仓态仅在逐日循环内动态存在）
        if fname in {"prev", "delay", "sma", "mean", "std", "highest", "lowest", "pct_change", "delta", "cross_above", "cross_below"}:
            sub_refs: set[str] = set()
            for a in args:
                _collect_names(a, sub_refs)
            bad_pos = sub_refs & POSITION_STATE_NAMES
            if bad_pos:
                raise ScriptValidationError(
                    f"持仓动态变量（{', '.join(sorted(bad_pos))}）不可作为滚动函数 {fname}() 的输入，请直接参与比较运算"
                )
        return

    raise ScriptValidationError(f"包含不允许的语法结构：{type(node).__name__}")


def _collect_names(node: ast.AST, out: set[str]) -> None:
    if isinstance(node, ast.Name):
        out.add(node.id)
    for child in ast.iter_child_nodes(node):
        _collect_names(child, out)


def compile_expression(expr: str, *, allow_position: bool = True) -> CompiledExpression:
    """解析并校验单条策略表达式，返回安全白名单 AST 与所需前置引擎集合。"""
    text = (expr or "").strip()
    if not text:
        raise ScriptValidationError("表达式不能为空")
    if len(text) > MAX_EXPR_LENGTH:
        raise ScriptValidationError(f"表达式长度不能超过 {MAX_EXPR_LENGTH} 个字符")
    # 兼容常见符号写法（&& -> and, || -> or）仅做轻量提示避免破坏词法
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as err:
        pos_hint = f"（第 {err.offset} 列附近）" if err.offset else ""
        raise ScriptValidationError(f"表达式语法错误{pos_hint}：请使用 Python 布尔语法（and / or / not）") from err

    refs: set[str] = set()
    _validate_ast(tree, depth=0, counter=[0], refs=refs, allow_position=allow_position)
    engines = frozenset(FACTOR_BY_NAME[r]["engine"] for r in refs)
    uses_pos = bool(refs & POSITION_STATE_NAMES)
    return CompiledExpression(
        source=text,
        tree=tree,
        referenced_vars=frozenset(refs),
        uses_position_state=uses_pos,
        engines=engines,
    )


def validate_script_bundle(
    buy_expr: str,
    sell_expr: str,
    stop_expr: str = "",
) -> dict[str, Any]:
    """校验整套自定义脚本策略（买入 / 卖出 / 可选止损）并汇总所需引擎。"""
    c_buy = compile_expression(buy_expr, allow_position=False)
    c_sell = compile_expression(sell_expr, allow_position=True)
    c_stop = compile_expression(stop_expr, allow_position=True) if (stop_expr or "").strip() else None

    engines = set(c_buy.engines) | set(c_sell.engines) | (set(c_stop.engines) if c_stop else set())
    refs = sorted(set(c_buy.referenced_vars) | set(c_sell.referenced_vars) | (set(c_stop.referenced_vars) if c_stop else set()))
    return {
        "valid": True,
        "referenced_factors": refs,
        "engines": sorted(engines),
        "needs_wave": "wave" in engines or "levels" in engines,
        "needs_levels": "levels" in engines,
        "needs_academic": "academic" in engines,
        "needs_macro": "macro" in engines,
        "compiled": {"buy": c_buy, "sell": c_sell, "stop": c_stop},
    }


def _to_float_array(val: Any, n: int) -> np.ndarray:
    if isinstance(val, np.ndarray):
        return val.astype(float, copy=False)
    if isinstance(val, (bool, np.bool_)):
        return np.full(n, 1.0 if bool(val) else 0.0, dtype=float)
    return np.full(n, float(val), dtype=float)


def _to_bool_array(val: Any, n: int) -> np.ndarray:
    if isinstance(val, np.ndarray):
        if val.dtype == bool:
            return val
        return np.where(np.isnan(val), False, val != 0.0)
    if isinstance(val, (bool, np.bool_)):
        return np.full(n, bool(val), dtype=bool)
    f = float(val)
    return np.full(n, False if math.isnan(f) else (f != 0.0), dtype=bool)


def _shift_arr(arr: np.ndarray, k: int) -> np.ndarray:
    out = np.full(len(arr), np.nan, dtype=float)
    if k < len(arr):
        out[k:] = arr[:-k]
    return out


def _eval_vector_node(node: ast.AST, env: dict[str, np.ndarray], n: int) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_vector_node(node.body, env, n)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return env[node.id]
    if isinstance(node, ast.UnaryOp):
        v = _eval_vector_node(node.operand, env, n)
        if isinstance(node.op, ast.Not):
            # 缺数（NaN）严格不视作 False 的取反真值，避免将缺失宏观/因子误判为「风险解除」
            if isinstance(v, np.ndarray) and v.dtype != bool:
                return np.where(np.isnan(v), False, v == 0.0)
            if isinstance(v, float) and math.isnan(v):
                return np.zeros(n, dtype=bool)
            return ~_to_bool_array(v, n)
        arr = _to_float_array(v, n)
        return arr if isinstance(node.op, ast.UAdd) else -arr
    if isinstance(node, ast.BoolOp):
        acc = _to_bool_array(_eval_vector_node(node.values[0], env, n), n)
        for nxt in node.values[1:]:
            b = _to_bool_array(_eval_vector_node(nxt, env, n), n)
            acc = (acc & b) if isinstance(node.op, ast.And) else (acc | b)
        return acc
    if isinstance(node, ast.BinOp):
        left = _to_float_array(_eval_vector_node(node.left, env, n), n)
        right = _to_float_array(_eval_vector_node(node.right, env, n), n)
        with np.errstate(divide="ignore", invalid="ignore"):
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            return np.where(np.abs(right) > 1e-12, left / right, np.nan)
    if isinstance(node, ast.Compare):
        left_val = _eval_vector_node(node.left, env, n)
        acc = np.ones(n, dtype=bool)
        cur_left = left_val
        for op, comp in zip(node.ops, node.comparators, strict=True):
            right_val = _eval_vector_node(comp, env, n)
            l_arr = _to_float_array(cur_left, n)
            r_arr = _to_float_array(right_val, n)
            finite = np.isfinite(l_arr) & np.isfinite(r_arr)
            with np.errstate(invalid="ignore"):
                if isinstance(op, ast.Lt):
                    step = finite & (l_arr < r_arr)
                elif isinstance(op, ast.LtE):
                    step = finite & (l_arr <= r_arr)
                elif isinstance(op, ast.Gt):
                    step = finite & (l_arr > r_arr)
                elif isinstance(op, ast.GtE):
                    step = finite & (l_arr >= r_arr)
                elif isinstance(op, ast.Eq):
                    step = finite & (np.abs(l_arr - r_arr) <= 1e-12)
                else:
                    step = finite & (np.abs(l_arr - r_arr) > 1e-12)
            acc = acc & step
            cur_left = right_val
        return acc
    if isinstance(node, ast.Call):
        assert isinstance(node.func, ast.Name)
        fname = node.func.id
        args = node.args
        if fname in {"prev", "delay"}:
            arr = _to_float_array(_eval_vector_node(args[0], env, n), n)
            k = int(args[1].value) if len(args) == 2 else 1  # type: ignore[attr-defined]
            return _shift_arr(arr, k)
        if fname in {"sma", "mean"}:
            arr = _to_float_array(_eval_vector_node(args[0], env, n), n)
            w = int(args[1].value)  # type: ignore[attr-defined]
            return pd.Series(arr).rolling(w, min_periods=w).mean().to_numpy(dtype=float)
        if fname == "std":
            arr = _to_float_array(_eval_vector_node(args[0], env, n), n)
            w = int(args[1].value)  # type: ignore[attr-defined]
            return pd.Series(arr).rolling(w, min_periods=w).std(ddof=1).to_numpy(dtype=float)
        if fname == "highest":
            arr = _to_float_array(_eval_vector_node(args[0], env, n), n)
            w = int(args[1].value)  # type: ignore[attr-defined]
            return pd.Series(arr).rolling(w, min_periods=w).max().to_numpy(dtype=float)
        if fname == "lowest":
            arr = _to_float_array(_eval_vector_node(args[0], env, n), n)
            w = int(args[1].value)  # type: ignore[attr-defined]
            return pd.Series(arr).rolling(w, min_periods=w).min().to_numpy(dtype=float)
        if fname == "delta":
            arr = _to_float_array(_eval_vector_node(args[0], env, n), n)
            k = int(args[1].value) if len(args) == 2 else 1  # type: ignore[attr-defined]
            return arr - _shift_arr(arr, k)
        if fname == "pct_change":
            arr = _to_float_array(_eval_vector_node(args[0], env, n), n)
            k = int(args[1].value) if len(args) == 2 else 1  # type: ignore[attr-defined]
            base = _shift_arr(arr, k)
            with np.errstate(divide="ignore", invalid="ignore"):
                return np.where(np.isfinite(base) & (np.abs(base) > 1e-12), (arr / base - 1.0) * 100.0, np.nan)
        if fname in {"cross_above", "cross_below"}:
            a = _to_float_array(_eval_vector_node(args[0], env, n), n)
            b = _to_float_array(_eval_vector_node(args[1], env, n), n)
            a_prev = _shift_arr(a, 1)
            b_prev = _shift_arr(b, 1)
            fin = np.isfinite(a) & np.isfinite(b) & np.isfinite(a_prev) & np.isfinite(b_prev)
            if fname == "cross_above":
                return fin & (a_prev <= b_prev) & (a > b)
            return fin & (a_prev >= b_prev) & (a < b)
        if fname == "abs":
            return np.abs(_to_float_array(_eval_vector_node(args[0], env, n), n))
        if fname == "min":
            a = _to_float_array(_eval_vector_node(args[0], env, n), n)
            b = _to_float_array(_eval_vector_node(args[1], env, n), n)
            return np.minimum(a, b)
        if fname == "max":
            a = _to_float_array(_eval_vector_node(args[0], env, n), n)
            b = _to_float_array(_eval_vector_node(args[1], env, n), n)
            return np.maximum(a, b)
        if fname == "clip":
            x = _to_float_array(_eval_vector_node(args[0], env, n), n)
            lo = _to_float_array(_eval_vector_node(args[1], env, n), n)
            hi = _to_float_array(_eval_vector_node(args[2], env, n), n)
            return np.clip(x, lo, hi)
    raise ScriptValidationError("表达式求值失败")


def eval_vector_boolean(compiled: CompiledExpression, env: dict[str, np.ndarray], n: int) -> np.ndarray:
    """对不含持仓态变量的表达式执行整段严格因果向量化布尔求值（极速）。"""
    raw = _eval_vector_node(compiled.tree, env, n)
    return _to_bool_array(raw, n)


def _eval_scalar_at(
    node: ast.AST,
    env: dict[str, np.ndarray],
    pos_ctx: dict[str, float | bool],
    t: int,
    precomputed: dict[int, np.ndarray],
) -> float | bool:
    if isinstance(node, ast.Expression):
        return _eval_scalar_at(node.body, env, pos_ctx, t, precomputed)
    if isinstance(node, ast.Constant):
        return node.value  # type: ignore[return-value]
    if isinstance(node, ast.Name):
        if node.id in pos_ctx:
            return pos_ctx[node.id]
        arr = env[node.id]
        val = arr[t]
        return bool(val) if arr.dtype == bool else float(val)
    if isinstance(node, ast.Call) and id(node) in precomputed:
        arr = precomputed[id(node)]
        val = arr[t]
        return bool(val) if arr.dtype == bool else float(val)
    if isinstance(node, ast.UnaryOp):
        v = _eval_scalar_at(node.operand, env, pos_ctx, t, precomputed)
        if isinstance(node.op, ast.Not):
            if isinstance(v, float) and math.isnan(v):
                return False
            return not bool(v)
        fv = float(v)
        return fv if isinstance(node.op, ast.UAdd) else -fv
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            for child in node.values:
                v = _eval_scalar_at(child, env, pos_ctx, t, precomputed)
                if isinstance(v, float) and math.isnan(v):
                    return False
                if not bool(v):
                    return False
            return True
        for child in node.values:
            v = _eval_scalar_at(child, env, pos_ctx, t, precomputed)
            if not (isinstance(v, float) and math.isnan(v)) and bool(v):
                return True
        return False
    if isinstance(node, ast.BinOp):
        l_v = float(_eval_scalar_at(node.left, env, pos_ctx, t, precomputed))
        r_v = float(_eval_scalar_at(node.right, env, pos_ctx, t, precomputed))
        if not (math.isfinite(l_v) and math.isfinite(r_v)):
            return float("nan")
        if isinstance(node.op, ast.Add):
            return l_v + r_v
        if isinstance(node.op, ast.Sub):
            return l_v - r_v
        if isinstance(node.op, ast.Mult):
            return l_v * r_v
        return (l_v / r_v) if abs(r_v) > 1e-12 else float("nan")
    if isinstance(node, ast.Compare):
        cur = float(_eval_scalar_at(node.left, env, pos_ctx, t, precomputed))
        for op, comp in zip(node.ops, node.comparators, strict=True):
            nxt = float(_eval_scalar_at(comp, env, pos_ctx, t, precomputed))
            if not (math.isfinite(cur) and math.isfinite(nxt)):
                return False
            if isinstance(op, ast.Lt):
                ok = cur < nxt
            elif isinstance(op, ast.LtE):
                ok = cur <= nxt
            elif isinstance(op, ast.Gt):
                ok = cur > nxt
            elif isinstance(op, ast.GtE):
                ok = cur >= nxt
            elif isinstance(op, ast.Eq):
                ok = abs(cur - nxt) <= 1e-12
            else:
                ok = abs(cur - nxt) > 1e-12
            if not ok:
                return False
            cur = nxt
        return True
    if isinstance(node, ast.Call):
        assert isinstance(node.func, ast.Name)
        fname = node.func.id
        vals = [float(_eval_scalar_at(a, env, pos_ctx, t, precomputed)) for a in node.args]
        if any(not math.isfinite(v) for v in vals):
            return float("nan")
        if fname == "abs":
            return abs(vals[0])
        if fname == "min":
            return min(vals[0], vals[1])
        if fname == "max":
            return max(vals[0], vals[1])
        if fname == "clip":
            return max(vals[1], min(vals[2], vals[0]))
    return False


def precompute_pure_calls(compiled: CompiledExpression, env: dict[str, np.ndarray], n: int) -> dict[int, np.ndarray]:
    """对含持仓态变量的表达式，预先向量化计算其中所有不含持仓态的子函数调用（如 prev/sma/highest）。"""
    out: dict[int, np.ndarray] = {}

    def _walk(node: ast.AST) -> None:
        if isinstance(node, ast.Call):
            names: set[str] = set()
            _collect_names(node, names)
            if not (names & POSITION_STATE_NAMES):
                raw = _eval_vector_node(node, env, n)
                if isinstance(raw, np.ndarray):
                    out[id(node)] = raw
                elif isinstance(raw, (bool, np.bool_)):
                    out[id(node)] = np.full(n, bool(raw), dtype=bool)
                else:
                    out[id(node)] = np.full(n, float(raw), dtype=float)
                return
        for child in ast.iter_child_nodes(node):
            _walk(child)

    _walk(compiled.tree)
    return out


def eval_scalar_boolean(
    compiled: CompiledExpression,
    env: dict[str, np.ndarray],
    pos_ctx: dict[str, float | bool],
    t: int,
    precomputed: dict[int, np.ndarray],
) -> bool:
    """在第 T 日收盘上下文中评估含持仓动态变量的布尔表达式。"""
    v = _eval_scalar_at(compiled.tree, env, pos_ctx, t, precomputed)
    if isinstance(v, float) and math.isnan(v):
        return False
    return bool(v)
