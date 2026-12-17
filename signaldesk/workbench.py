"""Shared field contract for the local simulation workbench."""

from __future__ import annotations

from functools import wraps

from .execution import CUSTOM_FEE_FIELD_SPECS
from .models import BacktestRequest, BacktestWorkbenchActionRequest, HorizonMatrixRequest

COMMON = set(
    "action actor note request_id expected_revision navigate_to_backtest active_tab target_view".split()
)
EXECUTION = set(
    "initial_capital fee_model cost_bps share_rounding slippage_mode slippage_bps use_dtb3_rf cash_interest "
    "qty_step custom_fee custom_commission_bps custom_min_fee custom_sell_stamp_bps custom_per_share_fee "
    "capital_currency session_mode".split()
)
DATES = {"start_date", "end_date", "symbols"}
SCRIPT = DATES | {"script_file", "script_code"}
PORTFOLIO = DATES | {"items", "strategy_id", "weight_mode", "rebalance"}
BUILTIN = PORTFOLIO | EXECUTION | {"strategy_params", "overlays"}
SINGLE = BUILTIN | {
    "benchmark",
    "name",
    "include_replay_symbol",
    "compute_robustness",
    "compute_marginal_overlays",
}
MATRIX = {"horizon_months", "horizon_window_mode", "min_warmup_bars"}
ACTIONS = {
    "configure": SINGLE | MATRIX | {"include_portfolio_row"},
    "run_backtest": SINGLE,
    "run_horizons": BUILTIN | MATRIX | {"include_portfolio_row"},
    "add_to_compare": SINGLE,
    "clear_compare": set(),
    "switch_tab": {"include_replay_symbol"},
    "save_portfolio": PORTFOLIO | {"name", "description"},
    "load_portfolio": {"portfolio_id"},
    "list_scripts": set(),
    "run_python_script": SCRIPT
    | EXECUTION
    | {"name", "benchmark", "hypothesis", "check_causality", "save_experiment"},
    "check_causality": SCRIPT,
    "run_factor_audit": {"symbols"},
    "compare_experiments": {"experiment_ids"},
}
SCRIPT_FIELDS = {
    "configure": SCRIPT | EXECUTION | MATRIX | {"name", "benchmark"},
    "run_horizons": SCRIPT | EXECUTION | MATRIX,
    "switch_tab": set(),
}
SCRIPT_ONLY = {"list_scripts", "run_python_script", "check_causality", "compare_experiments"}


class WorkbenchConflict(ValueError):
    pass


def contract(action: str) -> dict:
    fields = ACTIONS[action]
    required = {
        "switch_tab": ["active_tab"],
        "compare_experiments": ["experiment_ids"],
        "load_portfolio": ["portfolio_id"],
    }
    result = {
        "required": ["action", *required.get(action, [])],
        "fields": sorted(COMMON | fields),
        "target": "scripts" if action in SCRIPT_ONLY else "builtin",
    }
    if action in SCRIPT_FIELDS:
        result.update(target="both", script_fields=sorted(COMMON | SCRIPT_FIELDS[action]))
    return result


def target_for(req: BacktestWorkbenchActionRequest, previous: str) -> str:
    target = "scripts" if req.action in SCRIPT_ONLY else "builtin"
    if req.action in SCRIPT_FIELDS:
        if req.script_file or req.script_code or req.active_tab == "experiments":
            target = "scripts"
        elif req.action == "switch_tab" and req.active_tab not in {"replay", "factors"}:
            target = req.target_view or previous
        elif req.action != "switch_tab" and req.target_view:
            target = req.target_view
    if req.target_view and req.target_view != target:
        raise ValueError("target_view 与动作不匹配")
    fields = ACTIONS[req.action]
    if target == "scripts":
        fields = SCRIPT_FIELDS.get(req.action, fields)
    invalid = req.model_fields_set - COMMON - fields
    if invalid:
        raise ValueError(f"{req.action} 不支持字段 {', '.join(sorted(invalid))}")
    if req.script_file and req.script_code:
        raise ValueError("工作台请在 script_file 和 script_code 中选择一种脚本来源")
    if req.items is not None and req.symbols is not None:
        raise ValueError("items 和 symbols 不能同时指定")
    if req.action == "switch_tab":
        if not req.active_tab or (req.include_replay_symbol and req.active_tab != "replay"):
            raise ValueError("请指定 active_tab，复盘标的仅适用于 replay")
    if (target == "scripts" and req.active_tab in {"replay", "factors"}) or (
        target == "builtin" and req.active_tab == "experiments"
    ):
        raise ValueError("active_tab 与目标页不匹配")
    return target


def with_execution_config(fn):
    """Attach per-caller provenance outside the shared scheduler and caches."""

    @wraps(fn)
    async def execute(self, req, **kwargs):
        result = await fn(self, req, **kwargs)
        if getattr(req, "script_file", None) or getattr(req, "script_code", None):
            return result
        fields = EXECUTION | ({"benchmark"} if isinstance(req, BacktestRequest) else set())
        return {
            **result,
            "effective_config": req.model_dump(include=fields),
            "config_sources": {k: "override" if k in req.model_fields_set else "default" for k in fields},
        }

    return execute


def schema_details():
    return {
        "contract_version": "agent-api-1.1.0",
        "request": BacktestWorkbenchActionRequest.model_json_schema(),
        "custom_fee_fields": {
            k: {"min": v[0], "max": v[1], "unit": v[2], "label": v[3]}
            for k, v in CUSTOM_FEE_FIELD_SPECS.items()
        },
        "execution_defaults": BacktestRequest().model_dump(include=EXECUTION),
        "matrix_defaults": HorizonMatrixRequest().model_dump(
            include={"horizon_months", "window_mode", "min_warmup_bars"}
        ),
        "units": {
            "*_bps": "1/10000",
            "initial_capital": "capital_currency",
            "qty_step": "shares",
            "min_warmup_bars": "trading days",
            "horizon_months": "months, 0 = full",
        },
        "errors": {
            "400": "detail",
            "409": "detail (request_id / expected_revision)",
            "422": "detail[]",
            "200": "ok=false, result.reason or action_record.summary",
        },
    }
