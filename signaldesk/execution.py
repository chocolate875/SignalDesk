"""通用严格因果组合撮合引擎、长桥官方费率、真实资金量与分批成交反馈账本（bt-2.0.0 / v1.7.0）。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
from typing import Any

import numpy as np

from .markets import CN, HK, US, market_for

DEFAULT_INITIAL_CAPITAL: float = 5_000.0
DEFAULT_FEE_MODEL: str = "longbridge"
DEFAULT_SHARE_ROUNDING: str = "lot"

FEE_MODEL_LABELS: dict[str, str] = {
    "longbridge": "长桥香港官方标准费率（按市场自动计费）",
    "longbridge_promo": "长桥香港免佣档（0佣金+平台费+第三方规费）",
    "fixed_bps": "固定单边基点（bps）",
    "auto": "通用阶梯费率（按市场自动匹配）",
    "us_tiered": "美股通用阶梯费率（旧版兼容）",
    "hk_tiered": "港股通用阶梯费率（旧版兼容）",
    "cn_a_share": "A 股通用费率（万2.5最低¥5+卖出印花税）",
    "custom": "自定义多市场费率",
}

FEE_SCHEDULES: dict[str, dict[str, Any]] = {
    "longbridge": {
        "id": "longbridge",
        "version": "lb-hk-2026.1",
        "name": "长桥证券（香港）官方标准费率",
        "region": "HK",
        "effective_date": "2026-01-01",
        "source": "长桥证券（香港）官方公开收费标准（longbridge.com / longbridge.hk）",
        "billing_basis": "按每笔独立成交单计费（分批建仓与部分成交每笔独立适用最低收费与规费）",
        "currencies": {"US": "USD", "HK": "HKD", "CN": "CNY"},
        "markets": {
            "US": {
                "currency": "USD",
                "commission": "$0.0049/股（最低 $0.99/笔）",
                "platform_fee": "$0.005/股（固定式，最低 $1.00/笔）",
                "settlement_fee": "$0.003/股（最低 $0.01/笔）",
                "sell_regulatory": "SEC 规费 0.00206%（最低 $0.01）+ FINRA TAF $0.000166/股（最低 $0.01，上限 $8.30）",
            },
            "HK": {
                "currency": "HKD",
                "commission": "0.03%（最低 HK$3.00/笔）",
                "platform_fee": "HK$15.00/笔（固定式）",
                "stamp_duty": "买卖双边 0.10%（不足 HK$1 按 HK$1 计）",
                "settlement_fee": "香港结算交收费 0.002%（最低 HK$2，上限 HK$100）",
                "regulatory": "联交所交易费 0.00565% + 证监会征费 0.0027% + 会财局征费 0.00015%",
            },
            "CN": {
                "currency": "CNY",
                "commission": "0.03%（沪深港通口径）",
                "platform_fee": "¥15.00/笔",
                "stamp_duty": "卖出单边 0.05%",
                "settlement_fee": "过户费 0.001%",
                "regulatory": "经手费 0.00341% + 证管费 0.002%",
            },
        },
        "caveats": [
            "SEC Section 31 规费会由美国证监会定期调整，回测按 2026 公开参考档计算。",
            "若账户已激活港美股终生免佣卡，请切换为「长桥香港免佣档（longbridge_promo）」。",
            "长桥新加坡/其他地区子账户或阶梯平台费套餐存在差异，必要时可使用「自定义多市场费率」。",
        ],
    },
    "longbridge_promo": {
        "id": "longbridge_promo",
        "version": "lb-hk-promo-2026.1",
        "name": "长桥证券（香港）终生免佣档",
        "region": "HK",
        "effective_date": "2026-01-01",
        "source": "长桥证券（香港）官方公开收费标准（激活终生免佣后：券商佣金 $0，正常收取平台费与第三方规费）",
        "billing_basis": "按每笔独立成交单计费（分批建仓与部分成交每笔独立适用平台费最低收费与规费）",
        "currencies": {"US": "USD", "HK": "HKD", "CN": "CNY"},
        "markets": {
            "US": {
                "currency": "USD",
                "commission": "$0（终生免佣）",
                "platform_fee": "$0.005/股（固定式，最低 $1.00/笔）",
                "settlement_fee": "$0.003/股（最低 $0.01/笔）",
                "sell_regulatory": "SEC 规费 0.00206%（最低 $0.01）+ FINRA TAF $0.000166/股（最低 $0.01，上限 $8.30）",
            },
            "HK": {
                "currency": "HKD",
                "commission": "HK$0（终生免佣）",
                "platform_fee": "HK$15.00/笔（固定式）",
                "stamp_duty": "买卖双边 0.10%（不足 HK$1 按 HK$1 计）",
                "settlement_fee": "香港结算交收费 0.002%（最低 HK$2，上限 HK$100）",
                "regulatory": "联交所交易费 0.00565% + 证监会征费 0.0027% + 会财局征费 0.00015%",
            },
            "CN": {
                "currency": "CNY",
                "commission": "¥0（免佣）",
                "platform_fee": "¥15.00/笔",
                "stamp_duty": "卖出单边 0.05%",
                "settlement_fee": "过户费 0.001%",
                "regulatory": "经手费 0.00341% + 证管费 0.002%",
            },
        },
        "caveats": [
            "仅免除券商佣金，平台费、交收费、印花税与监管规费均按官方标准照常计收。",
        ],
    },
}

SHARE_ROUNDING_LABELS: dict[str, str] = {
    "lot": "整股 / 市场整手（默认 · 不买碎股）",
    "whole": "全市场按整股（1股）",
    "fractional": "碎股连续（仅显式启用）",
}

SLIPPAGE_MODE_LABELS: dict[str, str] = {
    "none": "无额外滑点",
    "fixed_bps": "固定基点滑点",
    "amihud": "Amihud 流动性动态冲击滑点",
}

CUSTOM_FEE_FIELD_SPECS: dict[str, tuple[float, float, str, str]] = {
    "commission_bps": (0.0, 200.0, "bps", "双边佣金比例（基点，1 bps = 0.01%）"),
    "buy_commission_bps": (0.0, 200.0, "bps", "买入佣金比例（基点）"),
    "sell_commission_bps": (0.0, 200.0, "bps", "卖出佣金比例（基点）"),
    "per_share_fee": (0.0, 5.0, "货币/股", "双边每股佣金"),
    "buy_per_share_fee": (0.0, 5.0, "货币/股", "买入每股佣金"),
    "sell_per_share_fee": (0.0, 5.0, "货币/股", "卖出每股佣金"),
    "min_fee": (0.0, 200.0, "货币/笔", "双边最低佣金/笔"),
    "buy_min_fee": (0.0, 200.0, "货币/笔", "买入最低佣金/笔"),
    "sell_min_fee": (0.0, 200.0, "货币/笔", "卖出最低佣金/笔"),
    "platform_fee_per_order": (0.0, 200.0, "货币/笔", "每笔固定平台费"),
    "platform_fee_per_share": (0.0, 5.0, "货币/股", "每股平台费"),
    "platform_min_fee": (0.0, 200.0, "货币/笔", "单笔最低平台费"),
    "buy_stamp_bps": (0.0, 200.0, "bps", "买入税费/印花税（基点）"),
    "sell_stamp_bps": (0.0, 200.0, "bps", "卖出税费/印花税（基点）"),
    "settlement_per_share": (0.0, 5.0, "货币/股", "每股交收费"),
    "settlement_min_fee": (0.0, 50.0, "货币/笔", "单笔最低交收费"),
}


def validate_custom_fee(raw: Any) -> tuple[dict[str, float], list[dict[str, str]]]:
    """严格校验自定义费率字典（明确字段、单位与取值范围，禁止静默吞错）。"""
    if raw is None:
        return {}, []
    if not isinstance(raw, dict):
        return {}, [{"field": "custom_fee", "message": "custom_fee 必须为字典对象"}]
    cleaned: dict[str, float] = {}
    errors: list[dict[str, str]] = []
    for key, value in raw.items():
        k = str(key).strip().lower()
        if k not in CUSTOM_FEE_FIELD_SPECS:
            errors.append({"field": f"custom_fee.{k}", "message": f"不支持的自定义费率字段：{k}"})
            continue
        lo, hi, unit, label = CUSTOM_FEE_FIELD_SPECS[k]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append({"field": f"custom_fee.{k}", "message": f"{label} 必须为数值（单位：{unit}）"})
            continue
        fv = float(value)
        if not math.isfinite(fv) or fv < lo or fv > hi:
            errors.append(
                {
                    "field": f"custom_fee.{k}",
                    "message": f"{label} 超出允许范围 [{lo}, {hi}]（单位：{unit}）",
                }
            )
            continue
        cleaned[k] = fv
    return cleaned, errors


@dataclass(frozen=True)
class ExecutionConfig:
    initial_capital: float = DEFAULT_INITIAL_CAPITAL
    fee_model: str = DEFAULT_FEE_MODEL
    cost_bps: float = 10.0
    share_rounding: str = DEFAULT_SHARE_ROUNDING
    slippage_mode: str = "none"
    slippage_bps: float = 0.0
    use_dtb3_rf: bool = False
    cash_interest: bool = False
    qty_step: float = 0.0
    # 自定义费率参数（仅 fee_model == "custom" 生效）
    custom_commission_bps: float = 5.0
    custom_min_fee: float = 0.0
    custom_sell_stamp_bps: float = 0.0
    custom_per_share_fee: float = 0.0
    custom_fee: dict[str, float] | None = None


def currency_for_symbol(symbol: str) -> str:
    mkt = market_for(symbol)
    if mkt == HK:
        return "HKD"
    if mkt == CN:
        return "CNY"
    return "USD"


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
    if fee_model in {"longbridge", "longbridge_promo", "fixed_bps", "custom"}:
        return fee_model
    if fee_model == "auto":
        mkt = market_for(symbol)
        if mkt == HK:
            return "hk_tiered"
        if mkt == CN:
            return "cn_a_share"
        return "us_tiered"
    return fee_model


def fee_schedule_metadata(cfg: ExecutionConfig) -> dict[str, Any]:
    """返回本次回测实际采用的费率方案元数据，支持逐笔对账与复算。"""
    model = cfg.fee_model
    if model in FEE_SCHEDULES:
        return dict(FEE_SCHEDULES[model])
    if model == "fixed_bps":
        return {
            "id": "fixed_bps",
            "version": "fixed-bps-1.0",
            "name": f"固定单边基点（{cfg.cost_bps:g} bps）",
            "source": "用户或策略设定的固定单边费率基点",
            "billing_basis": "按单笔成交金额 × cost_bps / 10000 计收",
            "cost_bps": float(cfg.cost_bps),
        }
    if model == "custom":
        detail = _effective_custom_fee_dict(cfg)
        return {
            "id": "custom",
            "version": "custom-fee-1.0",
            "name": "自定义多市场费率",
            "source": "脚本 CONFIG 或面板自定义费率参数",
            "billing_basis": "按每笔独立成交单叠加佣金、平台费、交收费与买卖方向税费",
            "params": detail,
        }
    return {
        "id": model,
        "version": "legacy-tiered-1.0",
        "name": FEE_MODEL_LABELS.get(model, model),
        "source": "内置通用阶梯费率模板（旧版兼容）",
        "billing_basis": "按每笔成交单估算",
    }


def _effective_custom_fee_dict(cfg: ExecutionConfig) -> dict[str, float]:
    if cfg.custom_fee:
        return {k: float(v) for k, v in cfg.custom_fee.items()}
    return {
        "commission_bps": max(0.0, float(cfg.custom_commission_bps)),
        "min_fee": max(0.0, float(cfg.custom_min_fee)),
        "sell_stamp_bps": max(0.0, float(cfg.custom_sell_stamp_bps)),
        "per_share_fee": max(0.0, float(cfg.custom_per_share_fee)),
    }


def estimate_trade_fee_detail(
    symbol: str,
    side: str,
    shares: float,
    price: float,
    cfg: ExecutionConfig,
) -> dict[str, Any]:
    """按具体费率模型计算单笔成交显性费用明细（commission / platform_fee / settlement_fee / stamp_duty / regulatory_fee）。"""
    qty = abs(float(shares))
    px = abs(float(price))
    notional = qty * px
    ccy = currency_for_symbol(symbol)
    zero = {
        "commission": 0.0,
        "platform_fee": 0.0,
        "settlement_fee": 0.0,
        "stamp_duty": 0.0,
        "regulatory_fee": 0.0,
        "total": 0.0,
        "currency": ccy,
        "fee_model": cfg.fee_model,
    }
    if qty <= 0.0 or px <= 0.0 or notional <= 0.0:
        return zero

    model = resolve_fee_model_for_symbol(symbol, cfg.fee_model)
    is_sell = side.upper() == "SELL"
    mkt = market_for(symbol)

    if model in {"longbridge", "longbridge_promo"}:
        promo = model == "longbridge_promo"
        if mkt == US:
            commission = 0.0 if promo else max(0.99, qty * 0.0049)
            platform = max(1.00, qty * 0.0050)
            settlement = max(0.01, qty * 0.0030)
            regulatory = 0.0
            if is_sell:
                sec_fee = max(0.01, notional * 0.0000206)
                taf_fee = min(8.30, max(0.01, qty * 0.000166))
                regulatory = sec_fee + taf_fee
            stamp = 0.0
        elif mkt == HK:
            commission = 0.0 if promo else max(3.0, notional * 0.0003)
            platform = 15.0
            stamp = float(math.ceil(notional * 0.001))
            settlement = min(100.0, max(2.0, notional * 0.00002))
            hkex_fee = max(0.01, notional * 0.0000565)
            sfc_levy = max(0.01, notional * 0.000027)
            frc_levy = max(0.01, notional * 0.0000015)
            regulatory = hkex_fee + sfc_levy + frc_levy
        else:
            # 沪深 A 股（长桥沪深港通口径）
            commission = 0.0 if promo else notional * 0.0003
            platform = 15.0
            stamp = notional * 0.0005 if is_sell else 0.0
            settlement = notional * 0.00001
            regulatory = notional * 0.0000541
        total = commission + platform + settlement + stamp + regulatory
        return {
            "commission": round(commission, 4),
            "platform_fee": round(platform, 4),
            "settlement_fee": round(settlement, 4),
            "stamp_duty": round(stamp, 4),
            "regulatory_fee": round(regulatory, 4),
            "total": float(total),
            "currency": ccy,
            "fee_model": model,
        }

    if model == "fixed_bps":
        commission = notional * (max(0.0, float(cfg.cost_bps)) / 10_000.0)
        return {**zero, "commission": round(commission, 4), "total": float(commission), "fee_model": model}

    if model == "us_tiered":
        commission = max(0.99, qty * 0.0049)
        platform = max(1.00, qty * 0.0050)
        base = min(notional * 0.005 + 1.99, commission + platform)
        regulatory = 0.0
        if is_sell:
            sec_fee = max(0.01, notional * 0.0000278)
            taf_fee = min(8.30, max(0.01, qty * 0.000166))
            regulatory = sec_fee + taf_fee
        total = base + regulatory
        return {
            **zero,
            "commission": round(base, 4),
            "regulatory_fee": round(regulatory, 4),
            "total": float(total),
            "fee_model": model,
        }

    if model == "hk_tiered":
        commission = max(3.0, notional * 0.0003)
        platform = 15.0
        stamp = float(math.ceil(notional * 0.001))
        levies = notional * 0.000085
        total = commission + platform + stamp + levies
        return {
            **zero,
            "commission": round(commission, 4),
            "platform_fee": round(platform, 4),
            "stamp_duty": round(stamp, 4),
            "regulatory_fee": round(levies, 4),
            "total": float(total),
            "fee_model": model,
        }

    if model == "cn_a_share":
        commission = max(5.0, notional * 0.00025)
        transfer = notional * 0.00001
        stamp = notional * 0.0005 if is_sell else 0.0
        total = commission + transfer + stamp
        return {
            **zero,
            "commission": round(commission, 4),
            "settlement_fee": round(transfer, 4),
            "stamp_duty": round(stamp, 4),
            "total": float(total),
            "fee_model": model,
        }

    # custom：严格仅应用自定义费率配置，支持买卖方向差异、每股费用、最低收费、平台费与交收费
    cf = _effective_custom_fee_dict(cfg)
    comm_bps = cf.get("sell_commission_bps" if is_sell else "buy_commission_bps", cf.get("commission_bps", 0.0))
    per_sh = cf.get("sell_per_share_fee" if is_sell else "buy_per_share_fee", cf.get("per_share_fee", 0.0))
    min_comm = cf.get("sell_min_fee" if is_sell else "buy_min_fee", cf.get("min_fee", 0.0))
    raw_comm = notional * (max(0.0, comm_bps) / 10_000.0) + qty * max(0.0, per_sh)
    commission = max(max(0.0, min_comm), raw_comm) if (raw_comm > 0.0 or min_comm > 0.0) else 0.0

    plat_order = max(0.0, cf.get("platform_fee_per_order", 0.0))
    plat_sh = qty * max(0.0, cf.get("platform_fee_per_share", 0.0))
    plat_min = max(0.0, cf.get("platform_min_fee", 0.0))
    platform = max(plat_min, plat_order + plat_sh) if (plat_order > 0.0 or plat_sh > 0.0 or plat_min > 0.0) else 0.0

    settle_sh = qty * max(0.0, cf.get("settlement_per_share", 0.0))
    settle_min = max(0.0, cf.get("settlement_min_fee", 0.0))
    settlement = max(settle_min, settle_sh) if (settle_sh > 0.0 or settle_min > 0.0) else 0.0

    stamp_bps = cf.get("sell_stamp_bps", 0.0) if is_sell else cf.get("buy_stamp_bps", 0.0)
    stamp = notional * (max(0.0, stamp_bps) / 10_000.0)

    total = commission + platform + settlement + stamp
    return {
        "commission": round(commission, 4),
        "platform_fee": round(platform, 4),
        "settlement_fee": round(settlement, 4),
        "stamp_duty": round(stamp, 4),
        "regulatory_fee": 0.0,
        "total": float(total),
        "currency": ccy,
        "fee_model": "custom",
    }


def estimate_trade_fee(
    symbol: str,
    side: str,
    shares: float,
    price: float,
    cfg: ExecutionConfig,
) -> float:
    """估算单笔成交显性手续费/税费总额（返回正金额，单位与标的/组合本位币一致）。"""
    return float(estimate_trade_fee_detail(symbol, side, shares, price, cfg)["total"])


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
    if raw_shares <= 0.0 or not math.isfinite(raw_shares):
        return 0.0
    if cfg.share_rounding == "whole":
        return float(math.floor(raw_shares + 1e-12))
    if cfg.share_rounding == "lot":
        lot = default_lot_size(symbol, lot_sizes)
        return float(math.floor((raw_shares + 1e-12) / lot) * lot)
    # fractional 模式：若配置了明确步长（如 0.001 股），使用 Decimal 精确向下取整防止浮点误差
    if cfg.qty_step > 0.0 and math.isfinite(cfg.qty_step):
        step_d = Decimal(str(cfg.qty_step))
        raw_d = Decimal(str(raw_shares))
        units = (raw_d / step_d).to_integral_value(rounding=ROUND_FLOOR)
        return float(units * step_d)
    return float(raw_shares)


def _min_unit(symbol: str, cfg: ExecutionConfig, lot_sizes: dict[str, int] | None) -> float:
    if cfg.share_rounding == "whole":
        return 1.0
    if cfg.share_rounding == "lot":
        return float(default_lot_size(symbol, lot_sizes))
    return float(cfg.qty_step) if cfg.qty_step > 0.0 else 0.0


def _solve_affordable_buy_qty(
    symbol: str,
    desired_qty: float,
    fill_px: float,
    budget: float,
    cfg: ExecutionConfig,
    lot_sizes: dict[str, int] | None,
) -> tuple[float, float, dict[str, Any]]:
    """在严格不超支 budget 且遵守取整约束前提下求解最大可买股数及对应费用明细。"""
    if budget <= 1e-9 or fill_px <= 1e-12 or desired_qty <= 1e-12:
        return 0.0, 0.0, estimate_trade_fee_detail(symbol, "BUY", 0.0, fill_px, cfg)

    qty = _round_shares(desired_qty, symbol, cfg, lot_sizes)
    if qty <= 1e-12:
        return 0.0, 0.0, estimate_trade_fee_detail(symbol, "BUY", 0.0, fill_px, cfg)

    fee_detail = estimate_trade_fee_detail(symbol, "BUY", qty, fill_px, cfg)
    fee = float(fee_detail["total"])
    gross = qty * fill_px
    if gross + fee <= budget + 1e-9:
        return qty, gross, fee_detail

    # 超出预算时迭代向下收缩，确保绝不透支现金
    avail = max(0.0, budget - fee)
    qty = _round_shares(avail / fill_px, symbol, cfg, lot_sizes)
    if qty <= 1e-12:
        return 0.0, 0.0, estimate_trade_fee_detail(symbol, "BUY", 0.0, fill_px, cfg)

    fee_detail = estimate_trade_fee_detail(symbol, "BUY", qty, fill_px, cfg)
    fee = float(fee_detail["total"])
    gross = qty * fill_px
    if gross + fee <= budget + 1e-9:
        return qty, gross, fee_detail

    step = _min_unit(symbol, cfg, lot_sizes)
    if step > 0.0:
        # 离散步长（整股 / 整手 / 碎股步长）：逐档收缩至严格 <= budget
        excess = (gross + fee) - budget
        drop_steps = max(1, int(math.ceil(excess / max(step * fill_px, 1e-9))))
        qty = max(0.0, _round_shares(qty - drop_steps * step, symbol, cfg, lot_sizes))
        while qty >= step - 1e-12:
            fee_detail = estimate_trade_fee_detail(symbol, "BUY", qty, fill_px, cfg)
            fee = float(fee_detail["total"])
            gross = qty * fill_px
            if gross + fee <= budget + 1e-9:
                return qty, gross, fee_detail
            qty = max(0.0, _round_shares(qty - step, symbol, cfg, lot_sizes))
        return 0.0, 0.0, estimate_trade_fee_detail(symbol, "BUY", 0.0, fill_px, cfg)

    # 连续碎股无步长
    for _ in range(4):
        scale = max(0.0, (budget - fee) / max(gross, 1e-12))
        qty *= scale
        gross = qty * fill_px
        fee_detail = estimate_trade_fee_detail(symbol, "BUY", qty, fill_px, cfg)
        fee = float(fee_detail["total"])
        if gross + fee <= budget + 1e-9:
            return qty, gross, fee_detail
    return 0.0, 0.0, estimate_trade_fee_detail(symbol, "BUY", 0.0, fill_px, cfg)


class PortfolioLedger:
    """严格因果的逐日模拟成交账本：支持目标权重模式与显式单标的分批建仓/退出反馈模式。

    时间序铁律：
    - T 日开盘 (`step_open`) 执行 T-1 日收盘提交的指令，记录实际成交、费用、未成交原因与批次状态；
    - T 日收盘 (`step_close`) 按收盘价盯市净值，并向脚本 `on_bar(ctx)` 暴露截至 T 日收盘的真实模拟持仓与成交反馈；
    - 脚本产出的新指令 (`submit_action`) 最早于 T+1 日开盘执行。
    """

    def __init__(
        self,
        dates: list[str],
        symbols: list[str],
        cfg: ExecutionConfig,
        *,
        lot_sizes: dict[str, int] | None = None,
    ) -> None:
        self.dates = list(dates)
        self.symbols = list(symbols)
        self.cfg = cfg
        self.lot_sizes = lot_sizes
        self.n = len(self.dates)
        self.init_cap = max(100.0, float(cfg.initial_capital))
        self.cash = self.init_cap
        self.shares: dict[str, float] = {s: 0.0 for s in self.symbols}
        self.avg_cost: dict[str, float] = {s: 0.0 for s in self.symbols}
        self.entry_date_map: dict[str, str] = {}
        self.last_known_close: dict[str, float] = {s: 0.0 for s in self.symbols}

        self.pending_weights: dict[str, float] | None = None
        self.pending_reasons: dict[str, str] = {}
        self.pending_orders: list[dict[str, Any]] = []
        self.pending_signal_date: str = ""

        self.nav = np.ones(self.n, dtype=float)
        self.capital_curve = np.full(self.n, self.init_cap, dtype=float)
        self.exposure = np.zeros(self.n, dtype=float)
        self.weights_history: list[dict[str, Any]] = []

        self.trades: list[dict[str, Any]] = []
        self.closed_round_trips: list[dict[str, Any]] = []
        self.tranches: list[dict[str, Any]] = []
        self.unfilled_orders: list[dict[str, Any]] = []
        self.last_fills: list[dict[str, Any]] = []
        self.last_unfilled: list[dict[str, Any]] = []

        self.total_commission = 0.0
        self.total_slippage = 0.0
        self.total_cash_interest = 0.0
        self.total_turnover = 0.0
        self.leverage_clamped_days = 0
        self.unfilled_lot_events = 0
        self._tranche_seq = 0

    def _next_tranche_id(self, symbol: str, side: str) -> str:
        self._tranche_seq += 1
        short = symbol.split(".")[0]
        return f"{short}-{side[0]}-{self._tranche_seq}"

    def _record_sell(
        self,
        *,
        d_str: str,
        symbol: str,
        sell_qty: float,
        op: float,
        open_equity: float,
        amihud_prev: float | None,
        adv20_prev: float | None,
        reason: str,
        tranche_id: str | None = None,
        signal_date: str = "",
        requested_qty: float | None = None,
        status: str = "filled",
        unfilled_reason: str = "",
    ) -> dict[str, Any]:
        slip_r = estimate_slippage_rate(sell_qty * op, self.cfg, amihud_prev=amihud_prev, adv20_prev=adv20_prev)
        fill_px = op * (1.0 - slip_r)
        gross = sell_qty * fill_px
        fee_detail = estimate_trade_fee_detail(symbol, "SELL", sell_qty, fill_px, self.cfg)
        fee = float(fee_detail["total"])
        slip_cost = sell_qty * op * slip_r
        net_proceeds = max(0.0, gross - fee)
        cost_basis = self.avg_cost[symbol] * sell_qty
        realized = net_proceeds - cost_basis
        ret_pct = (realized / cost_basis * 100.0) if cost_basis > 1e-9 else 0.0

        self.cash += net_proceeds
        self.shares[symbol] = max(0.0, self.shares[symbol] - sell_qty)
        if self.shares[symbol] <= 1e-9:
            self.shares[symbol] = 0.0
            ent_d = self.entry_date_map.pop(symbol, d_str)
            self.closed_round_trips.append(
                {
                    "symbol": symbol,
                    "entry_date": ent_d,
                    "exit_date": d_str,
                    "entry_price": round(self.avg_cost[symbol], 4),
                    "exit_price": round(fill_px, 4),
                    "shares": round(sell_qty, 4),
                    "return_pct": round(ret_pct, 2),
                    "realized_pnl": round(realized, 2),
                    "exit_reason": reason or "权重调降/清仓",
                }
            )
            self.avg_cost[symbol] = 0.0

        self.total_commission += fee
        self.total_slippage += slip_cost
        self.total_turnover += gross / max(open_equity, 1e-9)

        req_q = sell_qty if requested_qty is None else max(sell_qty, float(requested_qty))
        rem_q = max(0.0, req_q - sell_qty)
        trade_rec = {
            "date": d_str,
            "symbol": symbol,
            "side": "SELL",
            "shares": round(sell_qty, 6),
            "price": round(fill_px, 4),
            "notional": round(gross, 2),
            "fee": round(fee, 4),
            "fee_detail": fee_detail,
            "slippage": round(slip_cost, 4),
            "realized_pnl": round(realized, 2),
            "return_pct": round(ret_pct, 2),
            "reason": reason or "卖出减仓",
            "tranche_id": tranche_id,
            "status": status,
        }
        self.trades.append(trade_rec)
        self.last_fills.append(trade_rec)
        if tranche_id is not None:
            self.tranches.append(
                {
                    "tranche_id": tranche_id,
                    "symbol": symbol,
                    "side": "SELL",
                    "signal_date": signal_date,
                    "exec_date": d_str,
                    "trigger": reason or "卖出减仓",
                    "requested_qty": round(req_q, 6),
                    "requested_amount": None,
                    "filled_qty": round(sell_qty, 6),
                    "remaining_qty": round(rem_q, 6),
                    "fill_price": round(fill_px, 4),
                    "notional": round(gross, 2),
                    "fee": round(fee, 4),
                    "slippage": round(slip_cost, 4),
                    "status": status,
                    "unfilled_reason": unfilled_reason,
                }
            )
        return trade_rec

    def _record_buy(
        self,
        *,
        d_str: str,
        symbol: str,
        buy_qty: float,
        fill_px: float,
        op: float,
        slip_r: float,
        gross: float,
        fee_detail: dict[str, Any],
        open_equity: float,
        reason: str,
        tranche_id: str | None = None,
        signal_date: str = "",
        requested_qty: float | None = None,
        requested_amount: float | None = None,
        status: str = "filled",
        unfilled_reason: str = "",
    ) -> dict[str, Any]:
        fee = float(fee_detail["total"])
        slip_cost = buy_qty * op * slip_r
        prev_sh = self.shares[symbol]
        new_sh = prev_sh + buy_qty
        total_cost = prev_sh * self.avg_cost[symbol] + gross + fee
        self.avg_cost[symbol] = total_cost / new_sh if new_sh > 0.0 else fill_px
        if prev_sh <= 1e-9:
            self.entry_date_map[symbol] = d_str
        self.shares[symbol] = new_sh
        self.cash = max(0.0, self.cash - gross - fee)

        self.total_commission += fee
        self.total_slippage += slip_cost
        self.total_turnover += gross / max(open_equity, 1e-9)

        req_q = buy_qty if requested_qty is None else max(buy_qty, float(requested_qty))
        rem_q = max(0.0, req_q - buy_qty)
        trade_rec = {
            "date": d_str,
            "symbol": symbol,
            "side": "BUY",
            "shares": round(buy_qty, 6),
            "price": round(fill_px, 4),
            "notional": round(gross, 2),
            "fee": round(fee, 4),
            "fee_detail": fee_detail,
            "slippage": round(slip_cost, 4),
            "realized_pnl": None,
            "return_pct": None,
            "reason": reason or "买入建仓",
            "tranche_id": tranche_id,
            "status": status,
        }
        self.trades.append(trade_rec)
        self.last_fills.append(trade_rec)
        if tranche_id is not None:
            self.tranches.append(
                {
                    "tranche_id": tranche_id,
                    "symbol": symbol,
                    "side": "BUY",
                    "signal_date": signal_date,
                    "exec_date": d_str,
                    "trigger": reason or "买入建仓",
                    "requested_qty": round(req_q, 6),
                    "requested_amount": round(float(requested_amount), 2) if requested_amount is not None else None,
                    "filled_qty": round(buy_qty, 6),
                    "remaining_qty": round(rem_q, 6),
                    "fill_price": round(fill_px, 4),
                    "notional": round(gross, 2),
                    "fee": round(fee, 4),
                    "slippage": round(slip_cost, 4),
                    "status": status,
                    "unfilled_reason": unfilled_reason,
                }
            )
        return trade_rec

    def _record_unfilled(
        self,
        *,
        d_str: str,
        symbol: str,
        side: str,
        reason: str,
        trigger: str = "",
        tranche_id: str | None = None,
        signal_date: str = "",
        requested_qty: float | None = None,
        requested_amount: float | None = None,
    ) -> None:
        ev = {
            "tranche_id": tranche_id,
            "symbol": symbol,
            "side": side,
            "signal_date": signal_date,
            "exec_date": d_str,
            "trigger": trigger,
            "requested_qty": round(float(requested_qty), 6) if requested_qty is not None else None,
            "requested_amount": round(float(requested_amount), 2) if requested_amount is not None else None,
            "filled_qty": 0.0,
            "remaining_qty": round(float(requested_qty), 6) if requested_qty is not None else None,
            "fill_price": None,
            "notional": 0.0,
            "fee": 0.0,
            "slippage": 0.0,
            "status": "unfilled",
            "unfilled_reason": reason,
        }
        self.unfilled_orders.append(ev)
        self.last_unfilled.append(ev)
        if tranche_id is not None:
            self.tranches.append(ev)

    def step_open(
        self,
        t: int,
        open_px_row: dict[str, float],
        valid_row: dict[str, bool],
        *,
        amihud_prev_row: dict[str, float | None] | None = None,
        adv20_prev_row: dict[str, float | None] | None = None,
        rf_prev: float | None = None,
    ) -> None:
        """在 T 日开盘执行计息及 T-1 日收盘提交的权重或显式分批订单。"""
        d_str = self.dates[t]
        self.last_fills = []
        self.last_unfilled = []

        if self.cfg.cash_interest and t > 0 and self.cash > 0.0 and rf_prev is not None:
            if math.isfinite(rf_prev) and rf_prev > 0.0:
                interest = self.cash * rf_prev
                self.cash += interest
                self.total_cash_interest += interest

        if t <= 0 or (not self.pending_weights and not self.pending_orders):
            return

        open_px_now: dict[str, float] = {}
        tradable: dict[str, bool] = {}
        open_equity = self.cash
        for s in self.symbols:
            v = bool(valid_row.get(s, False))
            op = float(open_px_row.get(s, 0.0)) if v else 0.0
            if v and math.isfinite(op) and op > 0.0:
                tradable[s] = True
                open_px_now[s] = op
                open_equity += self.shares[s] * op
            else:
                tradable[s] = False
                ref_p = self.last_known_close[s]
                open_px_now[s] = ref_p
                open_equity += self.shares[s] * ref_p

        if open_equity <= 0.0:
            self.pending_orders = []
            return

        if self.pending_orders:
            self._exec_pending_orders(
                d_str=d_str,
                open_px_now=open_px_now,
                tradable=tradable,
                open_equity=open_equity,
                amihud_prev_row=amihud_prev_row or {},
                adv20_prev_row=adv20_prev_row or {},
            )
            return

        if self.pending_weights:
            self._exec_pending_weights(
                d_str=d_str,
                open_px_now=open_px_now,
                tradable=tradable,
                open_equity=open_equity,
                amihud_prev_row=amihud_prev_row or {},
                adv20_prev_row=adv20_prev_row or {},
            )

    def _exec_pending_weights(
        self,
        *,
        d_str: str,
        open_px_now: dict[str, float],
        tradable: dict[str, bool],
        open_equity: float,
        amihud_prev_row: dict[str, float | None],
        adv20_prev_row: dict[str, float | None],
    ) -> None:
        assert self.pending_weights is not None
        desired_deltas: list[tuple[str, float, float, str]] = []
        executed_syms: list[str] = []
        for s in self.symbols:
            if s not in self.pending_weights or not tradable[s]:
                continue
            executed_syms.append(s)
            tw = self.pending_weights[s]
            op = open_px_now[s]
            target_val = open_equity * tw
            if tw <= 1e-8:
                target_sh = 0.0
            else:
                target_sh = _round_shares(target_val / op, s, self.cfg, self.lot_sizes)
                if target_sh <= 0.0 and target_val > 0.0:
                    self.unfilled_lot_events += 1
                    self._record_unfilled(
                        d_str=d_str,
                        symbol=s,
                        side="BUY",
                        reason="目标金额不足最小买入单位（未启用碎股），保留现金",
                        trigger=self.pending_reasons.get(s, "目标权重上调"),
                        signal_date=self.pending_signal_date,
                        requested_amount=target_val,
                    )
            delta_sh = target_sh - self.shares[s]
            delta_notional = abs(delta_sh) * op
            if tw > 1e-8 and delta_notional < max(1e-6, open_equity * 1e-4):
                continue
            if abs(delta_sh) > 1e-9:
                desired_deltas.append((s, delta_sh, op, self.pending_reasons.get(s, "")))

        sells = [x for x in desired_deltas if x[1] < 0.0]
        buys = [x for x in desired_deltas if x[1] > 0.0]

        for s, delta_sh, op, reason in sells:
            sell_qty = min(self.shares[s], abs(delta_sh))
            if sell_qty <= 1e-9:
                continue
            self._record_sell(
                d_str=d_str,
                symbol=s,
                sell_qty=sell_qty,
                op=op,
                open_equity=open_equity,
                amihud_prev=amihud_prev_row.get(s),
                adv20_prev=adv20_prev_row.get(s),
                reason=reason or "目标权重下调",
                signal_date=self.pending_signal_date,
            )

        for s, delta_sh, op, reason in buys:
            if self.cash <= 1e-6:
                self.unfilled_lot_events += 1
                self._record_unfilled(
                    d_str=d_str,
                    symbol=s,
                    side="BUY",
                    reason="可用现金不足，未能买入",
                    trigger=reason or "目标权重上调",
                    signal_date=self.pending_signal_date,
                    requested_qty=delta_sh,
                )
                continue
            slip_r = estimate_slippage_rate(
                delta_sh * op, self.cfg, amihud_prev=amihud_prev_row.get(s), adv20_prev=adv20_prev_row.get(s)
            )
            fill_px = op * (1.0 + slip_r)
            buy_qty, gross, fee_detail = _solve_affordable_buy_qty(
                s, float(delta_sh), fill_px, self.cash, self.cfg, self.lot_sizes
            )
            if buy_qty <= 1e-9:
                self.unfilled_lot_events += 1
                self._record_unfilled(
                    d_str=d_str,
                    symbol=s,
                    side="BUY",
                    reason="扣费后可用现金不足最小买入单位（未启用碎股），保留现金",
                    trigger=reason or "目标权重上调",
                    signal_date=self.pending_signal_date,
                    requested_qty=delta_sh,
                )
                continue
            self._record_buy(
                d_str=d_str,
                symbol=s,
                buy_qty=buy_qty,
                fill_px=fill_px,
                op=op,
                slip_r=slip_r,
                gross=gross,
                fee_detail=fee_detail,
                open_equity=open_equity,
                reason=reason or "目标权重上调",
                signal_date=self.pending_signal_date,
            )

        for s in executed_syms:
            self.pending_weights.pop(s, None)
            self.pending_reasons.pop(s, None)
        if not self.pending_weights:
            self.pending_weights = None

    def _exec_pending_orders(
        self,
        *,
        d_str: str,
        open_px_now: dict[str, float],
        tradable: dict[str, bool],
        open_equity: float,
        amihud_prev_row: dict[str, float | None],
        adv20_prev_row: dict[str, float | None],
    ) -> None:
        orders = list(self.pending_orders)
        sig_date = self.pending_signal_date
        self.pending_orders = []

        # 1) 同日同标的买卖冲突校验：同时出现 BUY 与 SELL 时拒绝该标的当日全部冲突指令
        sides_by_sym: dict[str, set[str]] = {}
        for o in orders:
            sym = str(o.get("symbol") or "")
            side = str(o.get("side") or "").upper()
            if sym in self.shares and side in {"BUY", "SELL"}:
                sides_by_sym.setdefault(sym, set()).add(side)
        conflict_syms = {sym for sym, sides in sides_by_sym.items() if len(sides) > 1}

        valid_sells: list[dict[str, Any]] = []
        valid_buys: list[dict[str, Any]] = []
        for o in orders:
            sym = str(o.get("symbol") or "")
            side = str(o.get("side") or "").upper()
            tid = str(o.get("tranche_id") or "").strip() or self._next_tranche_id(sym or "UNK", side or "BUY")
            reason = str(o.get("reason") or o.get("trigger") or "").strip()[:120]
            if sym not in self.shares or side not in {"BUY", "SELL"}:
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side=side or "UNKNOWN",
                    reason="无效的标的或买卖方向",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                )
                continue
            if sym in conflict_syms:
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side=side,
                    reason="同日同标的买卖指令冲突，已拒绝",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                )
                continue
            entry = {**o, "_tid": tid, "_reason": reason, "_side": side}
            if side == "SELL":
                valid_sells.append(entry)
            else:
                valid_buys.append(entry)

        # 2) 先卖后买：卖出释放现金后，再按指令顺序处理买入
        for o in valid_sells:
            sym = o["symbol"]
            tid = o["_tid"]
            reason = o["_reason"] or "分批卖出"
            held = self.shares[sym]
            if held <= 1e-9:
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side="SELL",
                    reason="当前无持仓可卖",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                )
                continue
            if not tradable[sym]:
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side="SELL",
                    reason="当日停牌或无有效开盘价，未成交（批次未推进）",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                )
                continue
            op = open_px_now[sym]
            raw_qty = 0.0
            full_exit = False
            if o.get("position_pct") is not None:
                pct = max(0.0, min(1.0, float(o["position_pct"])))
                if pct >= 0.999999:
                    raw_qty = held
                    full_exit = True
                else:
                    raw_qty = held * pct
            elif o.get("shares") is not None:
                raw_qty = min(held, max(0.0, float(o["shares"])))
                if raw_qty >= held - 1e-9:
                    full_exit = True
            elif o.get("amount") is not None:
                raw_qty = min(held, max(0.0, float(o["amount"])) / op)
                if raw_qty >= held - 1e-9:
                    full_exit = True
            else:
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side="SELL",
                    reason="卖出指令缺少 position_pct / shares / amount 数量声明",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                )
                continue

            requested_qty = held if full_exit else _round_shares(raw_qty, sym, self.cfg, self.lot_sizes)
            requested_qty = min(held, requested_qty)
            if requested_qty <= 1e-9:
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side="SELL",
                    reason="卖出股数按取整规则不足最小单位",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                    requested_qty=raw_qty,
                )
                continue

            max_ratio = max(0.0, min(1.0, float(o.get("max_fill_ratio", 1.0))))
            if max_ratio < 0.999999:
                exec_qty = _round_shares(requested_qty * max_ratio, sym, self.cfg, self.lot_sizes)
            else:
                exec_qty = requested_qty
            if exec_qty <= 1e-9:
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side="SELL",
                    reason="受成交量/流动性约束未能成交",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                    requested_qty=requested_qty,
                )
                continue

            st = "partial" if exec_qty < requested_qty - 1e-9 else "filled"
            unfilled_r = "受流动性约束部分成交，余量由策略决定是否续报" if st == "partial" else ""
            self._record_sell(
                d_str=d_str,
                symbol=sym,
                sell_qty=exec_qty,
                op=op,
                open_equity=open_equity,
                amihud_prev=amihud_prev_row.get(sym),
                adv20_prev=adv20_prev_row.get(sym),
                reason=reason,
                tranche_id=tid,
                signal_date=sig_date,
                requested_qty=requested_qty,
                status=st,
                unfilled_reason=unfilled_r,
            )

        for o in valid_buys:
            sym = o["symbol"]
            tid = o["_tid"]
            reason = o["_reason"] or "分批买入"
            if not tradable[sym]:
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side="BUY",
                    reason="当日停牌或无有效开盘价，未成交（批次未推进）",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                    requested_amount=float(o["amount"]) if o.get("amount") is not None else None,
                    requested_qty=float(o["shares"]) if o.get("shares") is not None else None,
                )
                continue

            op = open_px_now[sym]
            req_amount: float | None = None
            req_qty_raw: float = 0.0
            budget_limit = self.cash

            if o.get("amount") is not None:
                req_amount = max(0.0, float(o["amount"]))
                budget_limit = min(self.cash, req_amount)
            elif o.get("equity_pct") is not None:
                pct = max(0.0, min(1.0, float(o["equity_pct"])))
                req_amount = open_equity * pct
                budget_limit = min(self.cash, req_amount)
            elif o.get("cash_pct") is not None:
                pct = max(0.0, min(1.0, float(o["cash_pct"])))
                req_amount = self.cash * pct
                budget_limit = min(self.cash, req_amount)
            elif o.get("shares") is not None:
                req_qty_raw = max(0.0, float(o["shares"]))
                req_amount = req_qty_raw * op
                budget_limit = self.cash
            else:
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side="BUY",
                    reason="买入指令缺少 amount / equity_pct / cash_pct / shares 声明",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                )
                continue

            if budget_limit <= 1e-6:
                self.unfilled_lot_events += 1
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side="BUY",
                    reason="可用现金不足，保留现金未成交",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                    requested_amount=req_amount,
                    requested_qty=req_qty_raw or None,
                )
                continue

            est_notional = req_amount if req_amount is not None else (req_qty_raw * op)
            slip_r = estimate_slippage_rate(
                est_notional, self.cfg, amihud_prev=amihud_prev_row.get(sym), adv20_prev=adv20_prev_row.get(sym)
            )
            fill_px = op * (1.0 + slip_r)

            if o.get("shares") is not None:
                desired_qty = _round_shares(req_qty_raw, sym, self.cfg, self.lot_sizes)
            else:
                desired_qty = _round_shares(budget_limit / fill_px, sym, self.cfg, self.lot_sizes)

            max_ratio = max(0.0, min(1.0, float(o.get("max_fill_ratio", 1.0))))
            capped_qty = (
                _round_shares(desired_qty * max_ratio, sym, self.cfg, self.lot_sizes)
                if max_ratio < 0.999999
                else desired_qty
            )

            buy_qty, gross, fee_detail = _solve_affordable_buy_qty(
                sym, capped_qty, fill_px, budget_limit, self.cfg, self.lot_sizes
            )
            if buy_qty <= 1e-9:
                self.unfilled_lot_events += 1
                self._record_unfilled(
                    d_str=d_str,
                    symbol=sym,
                    side="BUY",
                    reason="扣费后资金不足最小交易单位（未启用碎股），保留现金",
                    trigger=reason,
                    tranche_id=tid,
                    signal_date=sig_date,
                    requested_amount=req_amount,
                    requested_qty=desired_qty or (req_amount / fill_px if req_amount else None),
                )
                continue

            target_ref_qty = (
                _round_shares(req_amount / fill_px, sym, self.cfg, self.lot_sizes)
                if o.get("shares") is None and req_amount is not None
                else desired_qty
            )
            # 当受资金竞争或流动性限制只买到部分目标量时标为 partial
            is_partial = (max_ratio < 0.999999 and buy_qty < desired_qty - 1e-9) or (
                req_amount is not None and self.cash < req_amount - 1e-6 and buy_qty < target_ref_qty - 1e-9
            )
            st = "partial" if is_partial else "filled"
            unfilled_r = (
                "受资金/流动性限制部分成交，余量由策略显式决定是否补足"
                if is_partial
                else ""
            )
            self._record_buy(
                d_str=d_str,
                symbol=sym,
                buy_qty=buy_qty,
                fill_px=fill_px,
                op=op,
                slip_r=slip_r,
                gross=gross,
                fee_detail=fee_detail,
                open_equity=open_equity,
                reason=reason,
                tranche_id=tid,
                signal_date=sig_date,
                requested_qty=max(buy_qty, desired_qty),
                requested_amount=req_amount,
                status=st,
                unfilled_reason=unfilled_r,
            )

    def step_close(self, t: int, close_px_row: dict[str, float], valid_row: dict[str, bool]) -> dict[str, Any]:
        """在 T 日收盘按收盘价盯市，返回仅供脚本读取的只读模拟账本快照。"""
        d_str = self.dates[t]
        pos_val_sum = 0.0
        pos_vals: dict[str, float] = {}
        for s in self.symbols:
            if bool(valid_row.get(s, False)):
                cp = float(close_px_row.get(s, 0.0))
                if math.isfinite(cp) and cp > 0.0:
                    self.last_known_close[s] = cp
            mv = self.shares[s] * self.last_known_close[s]
            pos_vals[s] = mv
            pos_val_sum += mv

        close_equity = self.cash + pos_val_sum
        self.capital_curve[t] = close_equity
        self.nav[t] = close_equity / self.init_cap
        self.exposure[t] = (pos_val_sum / close_equity) if close_equity > 1e-9 else 0.0
        w_snap = {
            s: round(pos_vals[s] / close_equity * 100.0, 2)
            for s in self.symbols
            if close_equity > 1e-9 and pos_vals[s] > 1e-6
        }
        sh_snap = {
            s: round(self.shares[s], 4)
            for s in self.symbols
            if self.shares[s] > 1e-9
        }
        self.weights_history.append(
            {
                "date": d_str,
                "cash_pct": round((self.cash / close_equity * 100.0) if close_equity > 1e-9 else 100.0, 2),
                "cash": round(self.cash, 2),
                "weights": w_snap,
                "shares": sh_snap,
            }
        )

        positions_view: dict[str, dict[str, Any]] = {}
        for s in self.symbols:
            sh = self.shares[s]
            mv = pos_vals[s]
            ac = self.avg_cost[s]
            unr = mv - sh * ac if sh > 1e-9 else 0.0
            unr_pct = ((self.last_known_close[s] / ac - 1.0) * 100.0) if (sh > 1e-9 and ac > 1e-9) else 0.0
            sym_tranches = [tr for tr in self.tranches if tr["symbol"] == s]
            positions_view[s] = {
                "symbol": s,
                "shares": round(sh, 6),
                "avg_cost": round(ac, 4),
                "last_price": round(self.last_known_close[s], 4),
                "market_value": round(mv, 2),
                "weight": round(mv / close_equity, 6) if close_equity > 1e-9 else 0.0,
                "unrealized_pnl": round(unr, 2),
                "unrealized_pnl_pct": round(unr_pct, 2),
                "filled_buy_tranches": sum(1 for tr in sym_tranches if tr["side"] == "BUY" and tr["filled_qty"] > 0),
                "filled_sell_tranches": sum(1 for tr in sym_tranches if tr["side"] == "SELL" and tr["filled_qty"] > 0),
            }

        return {
            "cash": round(self.cash, 4),
            "equity": round(close_equity, 4),
            "positions": positions_view,
            "last_fills": [dict(f) for f in self.last_fills],
            "unfilled_orders": [dict(u) for u in self.last_unfilled],
            "tranches": [dict(tr) for tr in self.tranches],
        }

    def submit_weights(
        self,
        signal_date: str,
        raw_weights: dict[str, float] | None,
        reasons: dict[str, str] | None = None,
    ) -> None:
        if raw_weights is None:
            return
        cleaned: dict[str, float] = {}
        for s in self.symbols:
            val = raw_weights.get(s, 0.0)
            if val is None or not math.isfinite(float(val)):
                val = 0.0
            cleaned[s] = max(0.0, min(1.0, float(val)))
        w_sum = sum(cleaned.values())
        if w_sum > 1.0 + 1e-6:
            self.leverage_clamped_days += 1
            cleaned = {s: v / w_sum for s, v in cleaned.items()}
        self.pending_orders = []
        self.pending_weights = cleaned
        self.pending_reasons = {str(k): str(v) for k, v in (reasons or {}).items()}
        self.pending_signal_date = signal_date

    def submit_orders(self, signal_date: str, orders: list[dict[str, Any]]) -> None:
        if not orders:
            return
        self.pending_weights = None
        self.pending_reasons = {}
        self.pending_orders = [dict(o) for o in orders]
        self.pending_signal_date = signal_date

    def finalize(self) -> dict[str, Any]:
        final_equity = float(self.capital_curve[-1]) if self.n else self.init_cap
        open_positions: list[dict[str, Any]] = []
        for s in self.symbols:
            if self.shares[s] > 1e-9 and self.last_known_close[s] > 0.0:
                mv = self.shares[s] * self.last_known_close[s]
                unr_pnl = mv - self.shares[s] * self.avg_cost[s]
                unr_pct = (
                    ((self.last_known_close[s] / self.avg_cost[s] - 1.0) * 100.0)
                    if self.avg_cost[s] > 1e-9
                    else 0.0
                )
                open_positions.append(
                    {
                        "symbol": s,
                        "entry_date": self.entry_date_map.get(s, self.dates[0] if self.dates else ""),
                        "shares": round(self.shares[s], 6),
                        "entry_price": round(self.avg_cost[s], 4),
                        "last_price": round(self.last_known_close[s], 4),
                        "market_value": round(mv, 2),
                        "weight_pct": round(mv / final_equity * 100.0, 2) if final_equity > 1e-9 else 0.0,
                        "unrealized_pnl": round(unr_pnl, 2),
                        "unrealized_pnl_pct": round(unr_pct, 2),
                    }
                )

        total_cost_money = self.total_commission + self.total_slippage
        avg_equity = float(np.mean(self.capital_curve)) if len(self.capital_curve) else self.init_cap
        cost_drag_pct = (total_cost_money / max(avg_equity, 1.0)) * 100.0

        sym_currencies = {s: currency_for_symbol(s) for s in self.symbols}
        unique_ccys = sorted(set(sym_currencies.values()))
        non_usd = [c for c in unique_ccys if c != "USD"]
        currency_note = ""
        if non_usd:
            if len(unique_ccys) == 1:
                currency_note = (
                    f"标的计价币种为 {unique_ccys[0]}；系统默认初始资金按 5,000 USD 基准设置，回测不做自动汇率折算，"
                    f"请结合 {unique_ccys[0]} 实际本金手动设定 initial_capital。"
                )
            else:
                currency_note = (
                    f"组合包含跨币种标的（{', '.join(unique_ccys)}），当前回测未引入逐日历史汇率折算，"
                    f"初始资金 {self.init_cap:,.0f} 按名义账户单位计价，跨币种汇总结果仅供参考。"
                )

        return {
            "available": True,
            "dates": self.dates,
            "nav": self.nav,
            "capital_curve": self.capital_curve,
            "exposure": self.exposure,
            "weights_history": self.weights_history,
            "trades": self.trades,
            "closed_round_trips": self.closed_round_trips,
            "open_positions": open_positions,
            "tranches": self.tranches,
            "unfilled_orders": self.unfilled_orders,
            "turnover": float(self.total_turnover),
            "cost_drag": float(cost_drag_pct / 100.0),
            "capital_summary": {
                "initial_capital": round(self.init_cap, 2),
                "final_capital": round(final_equity, 2),
                "net_profit": round(final_equity - self.init_cap, 2),
                "ending_cash": round(self.cash, 2),
                "ending_cash_pct": round((self.cash / final_equity * 100.0) if final_equity > 1e-9 else 100.0, 2),
                "commission_total": round(self.total_commission, 4),
                "slippage_total": round(self.total_slippage, 4),
                "total_cost": round(total_cost_money, 4),
                "cost_pct_of_initial": round(total_cost_money / self.init_cap * 100.0, 2),
                "cash_interest_total": round(self.total_cash_interest, 2),
                "base_currency": "USD" if not non_usd else unique_ccys[0],
                "symbol_currencies": sym_currencies,
                "currency_note": currency_note,
                "fee_model": self.cfg.fee_model,
                "fee_model_label": FEE_MODEL_LABELS.get(self.cfg.fee_model, self.cfg.fee_model),
                "fee_schedule": fee_schedule_metadata(self.cfg),
                "share_rounding": self.cfg.share_rounding,
                "share_rounding_label": SHARE_ROUNDING_LABELS.get(self.cfg.share_rounding, self.cfg.share_rounding),
                "slippage_mode": self.cfg.slippage_mode,
                "slippage_mode_label": SLIPPAGE_MODE_LABELS.get(self.cfg.slippage_mode, self.cfg.slippage_mode),
                "use_dtb3_rf": self.cfg.use_dtb3_rf,
                "cash_interest": self.cfg.cash_interest,
                "leverage_clamped_days": self.leverage_clamped_days,
                "unfilled_lot_events": self.unfilled_lot_events,
            },
        }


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
    """通用严格因果多标的组合撮合引擎：T 日收盘定目标权重 → T+1 日开盘执行。"""
    n = len(dates)
    if n < 2 or not symbols:
        return {"available": False, "reason": "对齐交易日不足，无法执行组合撮合"}

    ledger = PortfolioLedger(dates, symbols, cfg, lot_sizes=lot_sizes)
    for t in range(n):
        open_row = {s: float(open_map[s][t]) if bool(valid_map[s][t]) else 0.0 for s in symbols}
        close_row = {s: float(close_map[s][t]) if bool(valid_map[s][t]) else 0.0 for s in symbols}
        valid_row = {s: bool(valid_map[s][t]) for s in symbols}
        ami_prev = (
            {s: float(amihud_map[s][t - 1]) for s in symbols if s in amihud_map}
            if (t > 0 and amihud_map)
            else None
        )
        adv_prev = (
            {s: float(adv20_map[s][t - 1]) for s in symbols if s in adv20_map}
            if (t > 0 and adv20_map)
            else None
        )
        rf_prev = float(rf_daily_series[t - 1]) if (t > 0 and rf_daily_series is not None) else None
        ledger.step_open(
            t,
            open_row,
            valid_row,
            amihud_prev_row=ami_prev,
            adv20_prev_row=adv_prev,
            rf_prev=rf_prev,
        )
        ledger.step_close(t, close_row, valid_row)

        raw_w = target_weights_by_day[t] if t < len(target_weights_by_day) else {}
        if raw_w is not None:
            reasons = reasons_by_day[t] if (reasons_by_day and t < len(reasons_by_day)) else None
            ledger.submit_weights(dates[t], raw_w, reasons)

    return ledger.finalize()
