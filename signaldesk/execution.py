"""通用严格因果组合撮合引擎、真实资金量与多市场手续费/滑点模型（bt-1.2.0 / bt-2.0.0）。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .markets import CN, HK, market_for

FEE_MODEL_LABELS: dict[str, str] = {
    "fixed_bps": "固定单边基点（bps）",
    "us_tiered": "美股真实阶梯费率（每股佣金+平台费+规费）",
    "hk_tiered": "港股真实阶梯费率（佣金+平台费+0.1%印花税+征费）",
    "cn_a_share": "A 股真实费率（万2.5佣金最低¥5+卖出印花税+过户费）",
    "custom": "自定义多市场费率",
}

SHARE_ROUNDING_LABELS: dict[str, str] = {
    "fractional": "碎股连续（比例净值）",
    "whole": "整股向下取整",
    "lot": "按市场整手取整（美1/港整手/A100）",
}

SLIPPAGE_MODE_LABELS: dict[str, str] = {
    "none": "无额外滑点",
    "fixed_bps": "固定基点滑点",
    "amihud": "Amihud 流动性动态冲击滑点",
}


@dataclass(frozen=True)
class ExecutionConfig:
    initial_capital: float = 100_000.0
    fee_model: str = "fixed_bps"
    cost_bps: float = 10.0
    share_rounding: str = "fractional"
    slippage_mode: str = "none"
    slippage_bps: float = 0.0
    use_dtb3_rf: bool = False
    cash_interest: bool = False
    # 自定义费率参数（仅 fee_model == "custom" 生效）
    custom_commission_bps: float = 5.0
    custom_min_fee: float = 0.0
    custom_sell_stamp_bps: float = 0.0
    custom_per_share_fee: float = 0.0


def default_lot_size(symbol: str, lot_sizes: dict[str, int] | None = None) -> int:
    if lot_sizes and symbol in lot_sizes and int(lot_sizes[symbol]) > 0:
        return int(lot_sizes[symbol])
    mkt = market_for(symbol)
    if mkt == CN:
        return 100
    if mkt == HK:
        return 100
    return 1


def resolve_fee_model_for_symbol(symbol: str, fee_model: str) -> str:
    if fee_model in {"fixed_bps", "custom"}:
        return fee_model
    # 允许单一模板覆盖，也支持按标的市场自动匹配（若传入 auto）
    if fee_model == "auto":
        mkt = market_for(symbol)
        if mkt == HK:
            return "hk_tiered"
        if mkt == CN:
            return "cn_a_share"
        return "us_tiered"
    return fee_model


def estimate_trade_fee(
    symbol: str,
    side: str,
    shares: float,
    price: float,
    cfg: ExecutionConfig,
) -> float:
    """估算单笔成交显性手续费/税费（返回正金额，单位与标的/组合本位币一致）。"""
    qty = abs(float(shares))
    px = abs(float(price))
    notional = qty * px
    if qty <= 0.0 or px <= 0.0 or notional <= 0.0:
        return 0.0

    model = resolve_fee_model_for_symbol(symbol, cfg.fee_model)
    is_sell = side.upper() == "SELL"

    if model == "fixed_bps":
        return notional * (max(0.0, float(cfg.cost_bps)) / 10_000.0)

    if model == "us_tiered":
        # 参考主流美股零售券商（如长桥/盈透阶梯）：每股佣金 $0.0049（最低 $0.99）+ 平台费 $0.005（最低 $1.00）
        # 上限不超过成交额 0.5% 防止极小单失真；卖出叠加 SEC 规费 (~0.00278%) 与 FINRA TAF ($0.000166/股，上限 $8.30)
        commission = max(0.99, qty * 0.0049)
        platform = max(1.00, qty * 0.0050)
        fee = min(notional * 0.005 + 1.99, commission + platform)
        if is_sell:
            sec_fee = max(0.01, notional * 0.0000278)
            taf_fee = min(8.30, max(0.01, qty * 0.000166))
            fee += sec_fee + taf_fee
        return float(fee)

    if model == "hk_tiered":
        # 港股：佣金 0.03%（最低 3）+ 平台费 15 + 印花税 0.10%（向上取整）+ 交易所/证监会/会财局征费 ~0.0085%
        commission = max(3.0, notional * 0.0003)
        platform = 15.0
        stamp = float(math.ceil(notional * 0.001))
        levies = notional * 0.000085
        return float(commission + platform + stamp + levies)

    if model == "cn_a_share":
        # 沪深 A 股：双边佣金 0.025%（最低 ¥5）+ 过户费 0.001% + 卖出印花税 0.05%
        commission = max(5.0, notional * 0.00025)
        transfer = notional * 0.00001
        stamp = notional * 0.0005 if is_sell else 0.0
        return float(commission + transfer + stamp)

    # custom
    commission = max(
        float(cfg.custom_min_fee),
        notional * (max(0.0, float(cfg.custom_commission_bps)) / 10_000.0)
        + qty * max(0.0, float(cfg.custom_per_share_fee)),
    )
    stamp = notional * (max(0.0, float(cfg.custom_sell_stamp_bps)) / 10_000.0) if is_sell else 0.0
    return float(commission + stamp)


def estimate_slippage_rate(
    notional: float,
    cfg: ExecutionConfig,
    *,
    amihud_prev: float | None = None,
    adv20_prev: float | None = None,
) -> float:
    """严格因果估算单边滑点率（仅使用 T-1 之前流动性，返回小数如 0.0005 = 5 bps）。"""
    mode = cfg.slippage_mode
    if mode == "none":
        return 0.0
    base = max(0.0, float(cfg.slippage_bps)) / 10_000.0
    if mode == "fixed_bps":
        return min(0.01, base)
    # Amihud 动态流动性冲击滑点：结合 T-1 日 Amihud 非流动性与订单占 20 日均额比例，上限 50 bps
    order_abs = abs(float(notional))
    if order_abs <= 0.0:
        return 0.0
    if amihud_prev is not None and math.isfinite(amihud_prev) and amihud_prev >= 0.0:
        order_m = order_abs / 1_000_000.0
        amihud_impact = amihud_prev * order_m * 0.5
        part_impact = 0.0
        if adv20_prev is not None and math.isfinite(adv20_prev) and adv20_prev > 0.0:
            part = min(1.0, order_abs / adv20_prev)
            part_impact = 0.002 * math.sqrt(part)
        rate = base + max(amihud_impact, part_impact)
        return float(min(0.005, max(0.0001, rate)))
    return float(min(0.005, max(base, 0.0005)))


def _round_shares(raw_shares: float, symbol: str, cfg: ExecutionConfig, lot_sizes: dict[str, int] | None) -> float:
    if raw_shares <= 0.0:
        return 0.0
    if cfg.share_rounding == "whole":
        return float(math.floor(raw_shares))
    if cfg.share_rounding == "lot":
        lot = default_lot_size(symbol, lot_sizes)
        return float(math.floor(raw_shares / lot) * lot)
    return float(raw_shares)


def simulate_target_weights(
    dates: list[str],
    symbols: list[str],
    open_map: dict[str, np.ndarray],
    close_map: dict[str, np.ndarray],
    valid_map: dict[str, np.ndarray],
    target_weights_by_day: list[dict[str, float] | None],
    cfg: ExecutionConfig,
    *,
    reasons_by_day: list[dict[str, str]] | None = None,
    amihud_map: dict[str, np.ndarray] | None = None,
    adv20_map: dict[str, np.ndarray] | None = None,
    rf_daily_series: np.ndarray | None = None,
    lot_sizes: dict[str, int] | None = None,
) -> dict[str, Any]:
    """通用严格因果多标的组合撮合引擎：T 日收盘定目标权重 → T+1 日开盘执行。

    默认纯多头零杠杆（0 <= w <= 1, sum(w) <= 1.0，剩余自动留作现金）。
    支持跨市场休市顺延（休市标的保留既有仓位且待调仓目标顺延至其下一个交易日开盘）。
    """
    n = len(dates)
    if n < 2 or not symbols:
        return {"available": False, "reason": "对齐交易日不足，无法执行组合撮合"}

    init_cap = max(100.0, float(cfg.initial_capital))
    cash = init_cap
    shares: dict[str, float] = {s: 0.0 for s in symbols}
    avg_cost: dict[str, float] = {s: 0.0 for s in symbols}
    entry_date_map: dict[str, str] = {}
    last_known_close: dict[str, float] = {s: 0.0 for s in symbols}
    pending_target: dict[str, float] = {}
    pending_reasons: dict[str, str] = {}

    nav = np.ones(n, dtype=float)
    capital_curve = np.full(n, init_cap, dtype=float)
    exposure = np.zeros(n, dtype=float)
    weights_history: list[dict[str, Any]] = []

    trades: list[dict[str, Any]] = []
    closed_round_trips: list[dict[str, Any]] = []
    total_commission = 0.0
    total_slippage = 0.0
    total_cash_interest = 0.0
    total_turnover = 0.0
    leverage_clamped_days = 0
    unfilled_lot_events = 0

    for t in range(n):
        d_str = dates[t]

        # 1) 可选闲置现金按前一日已知无风险利率计息（严格因果）
        if cfg.cash_interest and t > 0 and cash > 0.0 and rf_daily_series is not None:
            rf_prev = float(rf_daily_series[t - 1])
            if math.isfinite(rf_prev) and rf_prev > 0.0:
                interest = cash * rf_prev
                cash += interest
                total_cash_interest += interest

        # 2) 在 T 日开盘执行 T-1 收盘提交的待执行目标权重
        if t > 0 and pending_target:
            # 计算当日开盘估值（当日开盘有效用开盘价，休市标的沿用前收盘价）
            open_px_now: dict[str, float] = {}
            tradable: dict[str, bool] = {}
            open_equity = cash
            for s in symbols:
                v = bool(valid_map[s][t])
                op = float(open_map[s][t]) if v else 0.0
                if v and math.isfinite(op) and op > 0.0:
                    tradable[s] = True
                    open_px_now[s] = op
                    open_equity += shares[s] * op
                else:
                    tradable[s] = False
                    ref_p = last_known_close[s]
                    open_px_now[s] = ref_p
                    open_equity += shares[s] * ref_p

            if open_equity > 0.0:
                # 仅对当日开盘可交易标的执行调仓；休市标的保留待执行权重至下一开盘日
                desired_deltas: list[tuple[str, float, float, str]] = []
                executed_syms: list[str] = []
                for s in symbols:
                    if s not in pending_target or not tradable[s]:
                        continue
                    executed_syms.append(s)
                    tw = pending_target[s]
                    op = open_px_now[s]
                    target_val = open_equity * tw
                    if tw <= 1e-8:
                        target_sh = 0.0
                    else:
                        target_sh = _round_shares(target_val / op, s, cfg, lot_sizes)
                        if target_sh <= 0.0 and target_val > 0.0:
                            unfilled_lot_events += 1
                    delta_sh = target_sh - shares[s]
                    delta_notional = abs(delta_sh) * op
                    # 忽略极微小的浮点噪音调仓（但清仓至 0 始终执行）
                    if tw > 1e-8 and delta_notional < max(1e-6, open_equity * 1e-4):
                        continue
                    if abs(delta_sh) > 1e-9:
                        desired_deltas.append((s, delta_sh, op, pending_reasons.get(s, "")))

                # 先卖后买，确保同日调仓先释放现金再用于买入
                sells = [x for x in desired_deltas if x[1] < 0.0]
                buys = [x for x in desired_deltas if x[1] > 0.0]

                for s, delta_sh, op, reason in sells:
                    sell_qty = min(shares[s], abs(delta_sh))
                    if sell_qty <= 1e-9:
                        continue
                    ami_p = float(amihud_map[s][t - 1]) if amihud_map and s in amihud_map else None
                    adv_p = float(adv20_map[s][t - 1]) if adv20_map and s in adv20_map else None
                    slip_r = estimate_slippage_rate(sell_qty * op, cfg, amihud_prev=ami_p, adv20_prev=adv_p)
                    fill_px = op * (1.0 - slip_r)
                    gross = sell_qty * fill_px
                    fee = estimate_trade_fee(s, "SELL", sell_qty, fill_px, cfg)
                    slip_cost = sell_qty * op * slip_r
                    net_proceeds = max(0.0, gross - fee)
                    cost_basis = avg_cost[s] * sell_qty
                    realized = net_proceeds - cost_basis
                    ret_pct = (realized / cost_basis * 100.0) if cost_basis > 1e-9 else 0.0

                    cash += net_proceeds
                    shares[s] = max(0.0, shares[s] - sell_qty)
                    if shares[s] <= 1e-9:
                        shares[s] = 0.0
                        ent_d = entry_date_map.pop(s, d_str)
                        closed_round_trips.append(
                            {
                                "symbol": s,
                                "entry_date": ent_d,
                                "exit_date": d_str,
                                "entry_price": round(avg_cost[s], 4),
                                "exit_price": round(fill_px, 4),
                                "return_pct": round(ret_pct, 2),
                                "realized_pnl": round(realized, 2),
                                "exit_reason": reason or "权重调降/清仓",
                            }
                        )
                        avg_cost[s] = 0.0

                    total_commission += fee
                    total_slippage += slip_cost
                    total_turnover += gross / open_equity
                    trades.append(
                        {
                            "date": d_str,
                            "symbol": s,
                            "side": "SELL",
                            "shares": round(sell_qty, 4),
                            "price": round(fill_px, 4),
                            "notional": round(gross, 2),
                            "fee": round(fee, 2),
                            "slippage": round(slip_cost, 2),
                            "realized_pnl": round(realized, 2),
                            "return_pct": round(ret_pct, 2),
                            "reason": reason or "目标权重下调",
                        }
                    )

                for s, delta_sh, op, reason in buys:
                    if cash <= 1e-6:
                        break
                    ami_p = float(amihud_map[s][t - 1]) if amihud_map and s in amihud_map else None
                    adv_p = float(adv20_map[s][t - 1]) if adv20_map and s in adv20_map else None
                    slip_r = estimate_slippage_rate(delta_sh * op, cfg, amihud_prev=ami_p, adv20_prev=adv_p)
                    fill_px = op * (1.0 + slip_r)
                    buy_qty = float(delta_sh)
                    gross = buy_qty * fill_px
                    fee = estimate_trade_fee(s, "BUY", buy_qty, fill_px, cfg)

                    # 若现金不足以覆盖成交额+显性费率，向下收缩股数（遵守整股/整手取整）
                    if gross + fee > cash:
                        avail_for_stock = max(0.0, cash - fee)
                        buy_qty = _round_shares(avail_for_stock / fill_px, s, cfg, lot_sizes)
                        gross = buy_qty * fill_px
                        fee = estimate_trade_fee(s, "BUY", buy_qty, fill_px, cfg) if buy_qty > 0.0 else 0.0
                        # 二次微调保证绝不透支现金
                        if buy_qty > 0.0 and gross + fee > cash:
                            if cfg.share_rounding == "fractional":
                                scale = max(0.0, (cash - fee) / max(gross, 1e-9))
                                buy_qty *= scale
                                gross = buy_qty * fill_px
                                fee = estimate_trade_fee(s, "BUY", buy_qty, fill_px, cfg)
                            else:
                                lot = default_lot_size(s, lot_sizes) if cfg.share_rounding == "lot" else 1
                                while buy_qty >= lot and buy_qty * fill_px + estimate_trade_fee(s, "BUY", buy_qty, fill_px, cfg) > cash:
                                    buy_qty -= lot
                                gross = buy_qty * fill_px
                                fee = estimate_trade_fee(s, "BUY", buy_qty, fill_px, cfg) if buy_qty > 0.0 else 0.0

                    if buy_qty <= 1e-9 or gross + fee > cash + 1e-6:
                        unfilled_lot_events += 1
                        continue

                    slip_cost = buy_qty * op * slip_r
                    prev_sh = shares[s]
                    new_sh = prev_sh + buy_qty
                    total_cost = prev_sh * avg_cost[s] + gross + fee
                    avg_cost[s] = total_cost / new_sh if new_sh > 0.0 else fill_px
                    if prev_sh <= 1e-9:
                        entry_date_map[s] = d_str
                    shares[s] = new_sh
                    cash = max(0.0, cash - gross - fee)

                    total_commission += fee
                    total_slippage += slip_cost
                    total_turnover += gross / open_equity
                    trades.append(
                        {
                            "date": d_str,
                            "symbol": s,
                            "side": "BUY",
                            "shares": round(buy_qty, 4),
                            "price": round(fill_px, 4),
                            "notional": round(gross, 2),
                            "fee": round(fee, 2),
                            "slippage": round(slip_cost, 2),
                            "realized_pnl": None,
                            "return_pct": None,
                            "reason": reason or "目标权重上调",
                        }
                    )

                for s in executed_syms:
                    pending_target.pop(s, None)
                    pending_reasons.pop(s, None)

        # 3) 按 T 日收盘价盯市净值与持仓权重堆叠
        pos_val_sum = 0.0
        pos_vals: dict[str, float] = {}
        for s in symbols:
            if bool(valid_map[s][t]):
                cp = float(close_map[s][t])
                if math.isfinite(cp) and cp > 0.0:
                    last_known_close[s] = cp
            mv = shares[s] * last_known_close[s]
            pos_vals[s] = mv
            pos_val_sum += mv

        close_equity = cash + pos_val_sum
        capital_curve[t] = close_equity
        nav[t] = close_equity / init_cap
        exposure[t] = (pos_val_sum / close_equity) if close_equity > 1e-9 else 0.0
        w_snap = {
            s: round(pos_vals[s] / close_equity * 100.0, 2)
            for s in symbols
            if close_equity > 1e-9 and pos_vals[s] > 1e-6
        }
        weights_history.append(
            {
                "date": d_str,
                "cash_pct": round((cash / close_equity * 100.0) if close_equity > 1e-9 else 100.0, 2),
                "weights": w_snap,
            }
        )

        # 4) 记录 T 日收盘产出的目标权重，供 T+1 开盘执行（纯多头零杠杆约束）
        raw_w = target_weights_by_day[t] if t < len(target_weights_by_day) else {}
        if raw_w is not None:
            cleaned: dict[str, float] = {}
            for s in symbols:
                val = raw_w.get(s, 0.0)
                if val is None or not math.isfinite(float(val)):
                    val = 0.0
                cleaned[s] = max(0.0, min(1.0, float(val)))
            w_sum = sum(cleaned.values())
            if w_sum > 1.0 + 1e-6:
                leverage_clamped_days += 1
                cleaned = {s: v / w_sum for s, v in cleaned.items()}
            pending_target = cleaned
            if reasons_by_day and t < len(reasons_by_day) and isinstance(reasons_by_day[t], dict):
                pending_reasons = {str(k): str(v) for k, v in reasons_by_day[t].items()}
            else:
                pending_reasons = {}

    # 期末持仓明细
    final_equity = float(capital_curve[-1])
    open_positions: list[dict[str, Any]] = []
    for s in symbols:
        if shares[s] > 1e-9 and last_known_close[s] > 0.0:
            mv = shares[s] * last_known_close[s]
            unr_pnl = mv - shares[s] * avg_cost[s]
            unr_pct = ((last_known_close[s] / avg_cost[s] - 1.0) * 100.0) if avg_cost[s] > 1e-9 else 0.0
            open_positions.append(
                {
                    "symbol": s,
                    "entry_date": entry_date_map.get(s, dates[0]),
                    "shares": round(shares[s], 4),
                    "entry_price": round(avg_cost[s], 4),
                    "last_price": round(last_known_close[s], 4),
                    "market_value": round(mv, 2),
                    "weight_pct": round(mv / final_equity * 100.0, 2) if final_equity > 1e-9 else 0.0,
                    "unrealized_pnl": round(unr_pnl, 2),
                    "unrealized_pnl_pct": round(unr_pct, 2),
                }
            )

    total_cost_money = total_commission + total_slippage
    avg_equity = float(np.mean(capital_curve)) if len(capital_curve) else init_cap
    cost_drag_pct = (total_cost_money / max(avg_equity, 1.0)) * 100.0

    return {
        "available": True,
        "dates": dates,
        "nav": nav,
        "capital_curve": capital_curve,
        "exposure": exposure,
        "weights_history": weights_history,
        "trades": trades,
        "closed_round_trips": closed_round_trips,
        "open_positions": open_positions,
        "turnover": float(total_turnover),
        "cost_drag": float(cost_drag_pct / 100.0),
        "capital_summary": {
            "initial_capital": round(init_cap, 2),
            "final_capital": round(final_equity, 2),
            "net_profit": round(final_equity - init_cap, 2),
            "ending_cash": round(cash, 2),
            "ending_cash_pct": round((cash / final_equity * 100.0) if final_equity > 1e-9 else 100.0, 2),
            "commission_total": round(total_commission, 2),
            "slippage_total": round(total_slippage, 2),
            "total_cost": round(total_cost_money, 2),
            "cost_pct_of_initial": round(total_cost_money / init_cap * 100.0, 2),
            "cash_interest_total": round(total_cash_interest, 2),
            "fee_model": cfg.fee_model,
            "fee_model_label": FEE_MODEL_LABELS.get(cfg.fee_model, cfg.fee_model),
            "share_rounding": cfg.share_rounding,
            "share_rounding_label": SHARE_ROUNDING_LABELS.get(cfg.share_rounding, cfg.share_rounding),
            "slippage_mode": cfg.slippage_mode,
            "slippage_mode_label": SLIPPAGE_MODE_LABELS.get(cfg.slippage_mode, cfg.slippage_mode),
            "use_dtb3_rf": cfg.use_dtb3_rf,
            "cash_interest": cfg.cash_interest,
            "leverage_clamped_days": leverage_clamped_days,
            "unfilled_lot_events": unfilled_lot_events,
        },
    }
