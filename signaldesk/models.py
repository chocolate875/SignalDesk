from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .markets import normalize_symbol


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


Session = Literal["regular", "pre", "post", "overnight"]
Sleeve = Literal["long", "short", "unassigned"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Allocation(StrictModel):
    symbol: str
    name: str = ""
    currency: str | None = None
    long_quantity: float = Field(default=0, ge=0)
    short_quantity: float = Field(default=0, ge=0)
    # Unallocated broker quantity is reconciled by the service, never guessed.
    broker_quantity: float = Field(default=0, ge=0)
    available_quantity: float = Field(default=0, ge=0)
    cost_price: float | None = Field(default=None, gt=0)
    stop_price: float | None = Field(default=None, gt=0)
    target_price: float | None = Field(default=None, gt=0)
    watch_only: bool = False
    watch_sleeve: Sleeve = "long"
    long_stop_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    long_target_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    favorite: bool = False
    in_watchlist: bool = False
    watchlist_groups: list[str] = Field(default_factory=list)
    manual_watch: bool = False

    @model_validator(mode="after")
    def migrate_levels(self):
        # Old mixed/short plans belonged to the tactical sleeve; never copy those into a long plan.
        if self.sleeves() == ["long"]:
            if "long_stop_price" not in self.model_fields_set:
                self.long_stop_price = self.stop_price
            if "long_target_price" not in self.model_fields_set:
                self.long_target_price = self.target_price
        return self

    def long_levels(self):
        return self.long_stop_price, self.long_target_price

    @field_validator("symbol")
    @classmethod
    def validate_symbol(cls, value: str) -> str:
        return normalize_symbol(value)

    @property
    def reconciled(self) -> bool:
        return abs(self.long_quantity + self.short_quantity - self.broker_quantity) < 1e-6

    def sleeves(self) -> list[Sleeve]:
        if self.watch_only and self.broker_quantity == 0:
            return [self.watch_sleeve]
        result: list[Sleeve] = []
        if self.long_quantity > 0:
            result.append("long")
        if self.short_quantity > 0:
            result.append("short")
        return result or ["unassigned"]


class RuleSettings(StrictModel):
    trend_weight: float = Field(default=0.45, ge=0, le=1)
    momentum_weight: float = Field(default=0.40, ge=0, le=1)
    volume_weight: float = Field(default=0.15, ge=0, le=1)
    strong_threshold: float = Field(default=70, gt=50, le=100)
    weak_threshold: float = Field(default=30, ge=0, lt=50)
    cooldown_minutes: int = Field(default=30, ge=1, le=1440)
    max_extended_spread: float = Field(default=0.005, gt=0, le=0.1)
    min_extended_turnover: float = Field(default=1_000_000, ge=0)
    allow_unprofitable_growth_buy: bool = False

    @model_validator(mode="after")
    def weights_sum(self):
        if abs(self.trend_weight + self.momentum_weight + self.volume_weight - 1) > 1e-6:
            raise ValueError("三个维度权重之和必须为1")
        return self


class LanSettings(StrictModel):
    enabled: bool = False
    port: int | None = Field(default=None, ge=1024, le=65535)


class QQSettings(StrictModel):
    enabled: bool = False
    app_id: str = ""
    target_kind: Literal["user", "group"] = "user"
    target_openid: str = ""


AlertType = Literal["price_target", "price_stop", "technical", "closing_digest"]


class ChannelOptions(StrictModel):
    detail: Literal["full", "brief", "private"] = "brief"
    merge: bool = True
    events: list[AlertType] = Field(
        default_factory=lambda: ["price_target", "price_stop", "technical", "closing_digest"],
        max_length=4,
    )


class PushSettings(StrictModel):
    serverchan_enabled: bool = False
    bark_enabled: bool = False
    desktop: ChannelOptions = Field(default_factory=lambda: ChannelOptions(detail="full"))
    qq: ChannelOptions = Field(default_factory=ChannelOptions)
    serverchan: ChannelOptions = Field(default_factory=ChannelOptions)
    bark: ChannelOptions = Field(default_factory=lambda: ChannelOptions(detail="full", merge=False))


class AgentApiSettings(StrictModel):
    """阶段 6（agent-api-1.0.0）本机 Agent 专用脱敏接口开关。"""

    enabled: bool = True


HistoryProviderId = Literal["longport", "eastmoney", "tencent"]


class HistorySettings(StrictModel):
    """阶段 4（hist-1.0.0）长桥月度历史 K 线额度治理与免代理多源分流设置（向后兼容旧库）。"""

    tiered_budget_enabled: bool = True
    hot_top_n: int = Field(default=25, ge=5, le=100)
    monthly_new_soft_limit: int = Field(default=80, ge=10, le=500)
    freeze_cross_month_cold: bool = True
    auto_watchlist_groups: list[str] = Field(default_factory=list, max_length=50)
    public_fallback_enabled: bool = True
    public_macro_benchmarks: bool = True
    public_asian_history: bool = True
    public_backtest_history: bool = True
    us_core_provider: HistoryProviderId = "longport"


class Settings(StrictModel):
    mode: Literal["demo", "live"] = "demo"
    desktop_notifications: bool = True
    pause_ordinary: bool = False
    sync_watchlist: bool = True
    rules: RuleSettings = Field(default_factory=RuleSettings)
    lan: LanSettings = Field(default_factory=LanSettings)
    qq: QQSettings = Field(default_factory=QQSettings)
    push: PushSettings = Field(default_factory=PushSettings)
    agent_api: AgentApiSettings = Field(default_factory=AgentApiSettings)
    history: HistorySettings = Field(default_factory=HistorySettings)
    strategies_dir: str = Field(default="", max_length=260)

    @model_validator(mode="before")
    @classmethod
    def _strip_legacy_ai_review_fields(cls, data: Any) -> Any:
        """向下兼容旧版 SQLite settings JSON：自动忽略已移除的 codex/antigravity/default_agent 字段。"""
        if isinstance(data, dict):
            legacy = {"codex", "antigravity", "default_agent"}
            if legacy.intersection(data.keys()):
                return {k: v for k, v in data.items() if k not in legacy}
        return data

    @field_validator("strategies_dir")
    @classmethod
    def _clean_strategies_dir(cls, value: str) -> str:
        text = str(value or "").strip()
        if "\x00" in text or "\n" in text or "\r" in text:
            raise ValueError("策略目录路径包含非法字符")
        return text


class Credentials(StrictModel):
    service: Literal["longport", "qq", "serverchan", "bark"]
    platform: Literal["longport", "longbridge"] | None = None
    app_key: str = ""
    app_secret: str = ""
    access_token: str = ""


class NotificationEnvelope(StrictModel):
    kind: str = ""
    detail: Literal["full", "brief", "private"] = "full"
    event_id: str
    symbol: str
    timeframe: str
    session: str
    severity: Literal["info", "warning", "critical"]
    title: str
    message: str
    evidence: list[str] = Field(default_factory=list, max_length=12)
    rule_version: str = ""
    score: float | None = None
    data_as_of: str
    source: Literal["demo", "live", "test"] = "live"


StrategyId = Literal[
    "wave_pullback",
    "level_band",
    "wave_breakout",
    "fusion_score",
    "ma200_trend",
    "rsi_bb_pullback",
    "cross_section_rotation",
    "buy_and_hold",
    "macd_cross",
    "donchian_20_10",
]
RebalanceFreq = Literal["none", "monthly", "quarterly"]
WeightMode = Literal["equal", "custom", "inv_vol"]
BenchmarkId = Literal["SPY.US", "QQQ.US", "60_40"]
FeeModelId = Literal[
    "longbridge",
    "longbridge_promo",
    "fixed_bps",
    "us_tiered",
    "hk_tiered",
    "cn_a_share",
    "auto",
    "custom",
]
ShareRoundingMode = Literal["fractional", "whole", "lot"]
SlippageMode = Literal["none", "fixed_bps", "amihud"]
SessionMode = Literal["regular_daily", "extended_24h"]


HorizonWindowMode = Literal["rolling", "disjoint"]


class StrategyPortfolioItem(StrictModel):
    symbol: str = Field(min_length=1, max_length=24)
    weight: float = Field(default=1.0, gt=0.0, le=1.0)
    strategy_id: StrategyId | None = None
    strategy_version: str = Field(default="", max_length=32)
    effective_start_date: str | None = None
    effective_end_date: str | None = None

    @model_validator(mode="after")
    def _validate_effective_dates(self):
        self.effective_start_date = _normalize_iso_date(self.effective_start_date)
        self.effective_end_date = _normalize_iso_date(self.effective_end_date)
        if (
            self.effective_start_date
            and self.effective_end_date
            and self.effective_start_date >= self.effective_end_date
        ):
            raise ValueError("组合生效开始日期必须早于结束日期")
        return self


def _normalize_iso_date(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = date.fromisoformat(text[:10])
    except ValueError as err:
        raise ValueError("日期格式需为 YYYY-MM-DD") from err
    return parsed.isoformat()


class StrategyPortfolio(StrictModel):
    id: str = Field(default="", max_length=64)
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=200)
    default_strategy_id: StrategyId = "wave_pullback"
    weight_mode: WeightMode = "equal"
    rebalance: RebalanceFreq = "none"
    start_date: str | None = None
    end_date: str | None = None
    items: list[StrategyPortfolioItem] = Field(min_length=1, max_length=20)
    created_at: float = 0.0
    updated_at: float = 0.0

    @model_validator(mode="after")
    def _validate_date_range(self):
        self.start_date = _normalize_iso_date(self.start_date)
        self.end_date = _normalize_iso_date(self.end_date)
        if self.start_date and self.end_date and self.start_date >= self.end_date:
            raise ValueError("回测开始日期必须早于结束日期")
        return self


class BacktestOverlayOptions(StrictModel):
    residual_mom_positive: bool = False
    avoid_fip_jump: bool = False
    avoid_max5_lottery: bool = False
    avoid_tug_of_war: bool = False
    vol_target_sizing: bool = False
    atr_trailing_stop: bool = False
    macro_headwind_defense: bool = False

    def any_enabled(self) -> bool:
        return any(
            (
                self.residual_mom_positive,
                self.avoid_fip_jump,
                self.avoid_max5_lottery,
                self.avoid_tug_of_war,
                self.vol_target_sizing,
                self.atr_trailing_stop,
                self.macro_headwind_defense,
            )
        )


class ExecutionRequest(StrictModel):
    @field_validator("custom_fee", mode="before", check_fields=False)
    @classmethod
    def _validate_fee(cls, value):
        if value is None:
            return None
        from .execution import validate_custom_fee

        cleaned, errors = validate_custom_fee(value)
        if errors:
            raise ValueError(errors[0]["message"])
        return cleaned


class BacktestRequest(ExecutionRequest):
    portfolio_id: str | None = None
    name: str = Field(default="", max_length=60)
    strategy_id: StrategyId = "wave_pullback"
    items: list[StrategyPortfolioItem] = Field(default_factory=list, max_length=20)
    weight_mode: WeightMode = "equal"
    rebalance: RebalanceFreq = "none"
    cost_bps: float = Field(default=10.0, ge=0.0, le=100.0)
    benchmark: BenchmarkId = "SPY.US"
    start_date: str | None = None
    end_date: str | None = None
    strategy_params: dict[str, float | int | bool | str] = Field(default_factory=dict)
    overlays: BacktestOverlayOptions = Field(default_factory=BacktestOverlayOptions)
    include_replay_symbol: str | None = None
    compute_marginal_overlays: bool = True
    compute_robustness: bool = False
    initial_capital: float = Field(default=5_000.0, ge=100.0, le=100_000_000.0)
    fee_model: FeeModelId = "longbridge"
    share_rounding: ShareRoundingMode = "lot"
    slippage_mode: SlippageMode = "none"
    slippage_bps: float = Field(default=0.0, ge=0.0, le=50.0)
    use_dtb3_rf: bool = False
    cash_interest: bool = False
    qty_step: float = Field(default=0.0, ge=0.0, le=1.0)
    custom_commission_bps: float = Field(default=5.0, ge=0.0, le=200.0)
    custom_min_fee: float = Field(default=0.0, ge=0.0, le=200.0)
    custom_sell_stamp_bps: float = Field(default=0.0, ge=0.0, le=200.0)
    custom_per_share_fee: float = Field(default=0.0, ge=0.0, le=5.0)
    custom_fee: dict[str, float] | None = None
    capital_currency: Literal["USD", "HKD", "CNY"] = "USD"
    session_mode: SessionMode = "regular_daily"

    @model_validator(mode="after")
    def _validate_date_range(self):
        self.start_date = _normalize_iso_date(self.start_date)
        self.end_date = _normalize_iso_date(self.end_date)
        if self.start_date and self.end_date and self.start_date >= self.end_date:
            raise ValueError("回测开始日期必须早于结束日期")
        return self


class BacktestCompareRequest(StrictModel):
    runs: list[BacktestRequest] = Field(min_length=2, max_length=4)


class HorizonMatrixRequest(ExecutionRequest):
    """多起点、多时间尺度回测矩阵请求（一次固定一套策略和一组参数，切换期限绝不重选参）。"""

    portfolio_id: str | None = None
    symbols: list[str] = Field(default_factory=list, max_length=24)
    items: list[StrategyPortfolioItem] = Field(default_factory=list, max_length=24)
    weight_mode: WeightMode = "equal"
    rebalance: RebalanceFreq = "none"
    include_portfolio_row: bool = False
    strategy_id: StrategyId = "wave_pullback"
    strategy_params: dict[str, float | int | bool | str] = Field(default_factory=dict)
    overlays: BacktestOverlayOptions = Field(default_factory=BacktestOverlayOptions)
    horizon_months: int = Field(default=12, ge=0, le=120)
    window_mode: HorizonWindowMode = "rolling"
    cost_bps: float = Field(default=10.0, ge=0.0, le=100.0)
    start_date: str | None = None
    end_date: str | None = None
    min_warmup_bars: int = Field(default=252, ge=60, le=504)
    script_file: str | None = Field(default=None, max_length=80)
    script_code: str | None = Field(default=None, max_length=60_000)
    initial_capital: float = Field(default=5_000.0, ge=100.0, le=100_000_000.0)
    fee_model: FeeModelId = "longbridge"
    share_rounding: ShareRoundingMode = "lot"
    slippage_mode: SlippageMode = "none"
    slippage_bps: float = Field(default=0.0, ge=0.0, le=50.0)
    use_dtb3_rf: bool = False
    cash_interest: bool = False
    qty_step: float = Field(default=0.0, ge=0.0, le=1.0)
    custom_commission_bps: float = Field(default=5.0, ge=0.0, le=200.0)
    custom_min_fee: float = Field(default=0.0, ge=0.0, le=200.0)
    custom_sell_stamp_bps: float = Field(default=0.0, ge=0.0, le=200.0)
    custom_per_share_fee: float = Field(default=0.0, ge=0.0, le=5.0)
    custom_fee: dict[str, float] | None = None
    capital_currency: Literal["USD", "HKD", "CNY"] = "USD"
    session_mode: SessionMode = "regular_daily"

    @model_validator(mode="after")
    def _validate_horizon_request(self):
        self.start_date = _normalize_iso_date(self.start_date)
        self.end_date = _normalize_iso_date(self.end_date)
        if self.start_date and self.end_date and self.start_date >= self.end_date:
            raise ValueError("研究开始日期必须早于结束日期")
        if self.horizon_months not in {0, 3, 6, 12, 24, 36, 60, 120}:
            raise ValueError("评价期限仅支持 0（完整样本）或 3 / 6 / 12 / 24 / 36 / 60 / 120 个月")
        return self


class FactorAuditRequest(StrictModel):
    """回测页「因子体检」子视图请求（支持自定义标的池或默认全部本地已缓存美股）。"""

    symbols: list[str] = Field(default_factory=list, max_length=200)
    step: int = Field(default=5, ge=1, le=20)
    min_bars: int = Field(default=280, ge=160, le=600)


class PythonScriptSaveRequest(StrictModel):
    """保存本地 Python 策略脚本至项目默认 strategies/*.py 或用户自定义策略目录。"""

    filename: str = Field(min_length=1, max_length=68)
    code: str = Field(min_length=1, max_length=60_000)
    overwrite: bool = True


class PythonStrategyRunRequest(ExecutionRequest):
    """bt-2.0.0 自由 Python 策略脚本运行请求（支持本地 .py 文件或内联代码，严格子进程沙箱 + 自动因果体检）。"""

    script_file: str | None = Field(default=None, max_length=80)
    script_code: str | None = Field(default=None, max_length=60_000)
    name: str = Field(default="", max_length=60)
    hypothesis: str = Field(default="", max_length=400)
    actor: str = Field(default="User", min_length=1, max_length=40)
    symbols: list[str] = Field(default_factory=list, max_length=30)
    benchmark: BenchmarkId = "SPY.US"
    start_date: str | None = None
    end_date: str | None = None
    initial_capital: float = Field(default=5_000.0, ge=100.0, le=100_000_000.0)
    fee_model: FeeModelId = "longbridge"
    cost_bps: float = Field(default=10.0, ge=0.0, le=100.0)
    share_rounding: ShareRoundingMode = "lot"
    slippage_mode: SlippageMode = "none"
    slippage_bps: float = Field(default=0.0, ge=0.0, le=50.0)
    use_dtb3_rf: bool = False
    cash_interest: bool = False
    qty_step: float = Field(default=0.0, ge=0.0, le=1.0)
    custom_commission_bps: float = Field(default=5.0, ge=0.0, le=200.0)
    custom_min_fee: float = Field(default=0.0, ge=0.0, le=200.0)
    custom_sell_stamp_bps: float = Field(default=0.0, ge=0.0, le=200.0)
    custom_per_share_fee: float = Field(default=0.0, ge=0.0, le=5.0)
    custom_fee: dict[str, float] | None = None
    capital_currency: Literal["USD", "HKD", "CNY"] = "USD"
    session_mode: SessionMode = "regular_daily"
    check_causality: bool = True
    experiment_key: str = Field(default="", max_length=100)
    save_experiment: bool = True
    include_replay_symbol: str | None = None

    @model_validator(mode="after")
    def _validate_python_run(self):
        self.start_date = _normalize_iso_date(self.start_date)
        self.end_date = _normalize_iso_date(self.end_date)
        if self.start_date and self.end_date and self.start_date >= self.end_date:
            raise ValueError("回测开始日期必须早于结束日期")
        if not (self.script_file or (self.script_code and self.script_code.strip())):
            raise ValueError("必须提供 script_file 或 script_code 之一")
        return self


class PythonCausalityCheckRequest(StrictModel):
    script_file: str | None = Field(default=None, max_length=80)
    script_code: str | None = Field(default=None, max_length=60_000)
    symbols: list[str] = Field(default_factory=list, max_length=30)
    start_date: str | None = None
    end_date: str | None = None

    @model_validator(mode="after")
    def _validate_check(self):
        self.start_date = _normalize_iso_date(self.start_date)
        self.end_date = _normalize_iso_date(self.end_date)
        if self.start_date and self.end_date and self.start_date >= self.end_date:
            raise ValueError("开始日期必须早于结束日期")
        if not (self.script_file or (self.script_code and self.script_code.strip())):
            raise ValueError("必须提供 script_file 或 script_code 之一")
        return self


class ExperimentCompareRequest(StrictModel):
    experiment_ids: list[str] = Field(min_length=2, max_length=4)


WorkbenchTabId = Literal["curve", "replay", "horizons", "compare", "factors", "experiments", "report"]
WorkbenchActionKind = Literal[
    "configure",
    "run_backtest",
    "run_horizons",
    "add_to_compare",
    "clear_compare",
    "switch_tab",
    "save_portfolio",
    "load_portfolio",
    "list_scripts",
    "run_python_script",
    "check_causality",
    "run_factor_audit",
    "compare_experiments",
]


class BacktestWorkbenchActionRequest(ExecutionRequest):
    """本机 Agent 操控「策略与回测」工作台的统一动作请求（严格本机可用，LAN 403，实时同步至前端界面）。"""

    action: WorkbenchActionKind
    request_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,80}$")
    expected_revision: int | None = Field(default=None, ge=0)
    target_view: Literal["builtin", "scripts"] | None = None
    include_portfolio_row: bool | None = None
    compute_marginal_overlays: bool | None = None
    actor: str = Field(default="Agent", min_length=1, max_length=40)
    note: str = Field(default="", max_length=240)
    navigate_to_backtest: bool = True

    portfolio_id: str | None = None
    name: str | None = Field(default=None, max_length=60)
    description: str | None = Field(default=None, max_length=200)
    hypothesis: str | None = Field(default=None, max_length=400)
    strategy_id: StrategyId | None = None
    symbols: list[str] | None = Field(default=None, max_length=30)
    items: list[StrategyPortfolioItem] | None = Field(default=None, max_length=20)
    weight_mode: WeightMode | None = None
    rebalance: RebalanceFreq | None = None
    cost_bps: float | None = Field(default=None, ge=0.0, le=100.0)
    benchmark: BenchmarkId | None = None
    start_date: str | None = None
    end_date: str | None = None
    strategy_params: dict[str, float | int | bool | str] | None = None
    overlays: BacktestOverlayOptions | None = None
    include_replay_symbol: str | None = None
    compute_robustness: bool | None = None
    active_tab: WorkbenchTabId | None = None
    horizon_months: int | None = Field(default=None, ge=0, le=120)
    horizon_window_mode: HorizonWindowMode | None = None
    min_warmup_bars: int | None = Field(default=None, ge=60, le=504)
    # bt-1.2 / bt-2.0 / v1.7 资金、费率、Python 脚本与实验账本扩展字段
    initial_capital: float | None = Field(default=None, ge=100.0, le=100_000_000.0)
    fee_model: FeeModelId | None = None
    share_rounding: ShareRoundingMode | None = None
    slippage_mode: SlippageMode | None = None
    slippage_bps: float | None = Field(default=None, ge=0.0, le=50.0)
    use_dtb3_rf: bool | None = None
    cash_interest: bool | None = None
    qty_step: float | None = Field(default=None, ge=0.0, le=1.0)
    custom_commission_bps: float | None = Field(default=None, ge=0.0, le=200.0)
    custom_min_fee: float | None = Field(default=None, ge=0.0, le=200.0)
    custom_sell_stamp_bps: float | None = Field(default=None, ge=0.0, le=200.0)
    custom_per_share_fee: float | None = Field(default=None, ge=0.0, le=5.0)
    custom_fee: dict[str, float] | None = None
    capital_currency: Literal["USD", "HKD", "CNY"] | None = None
    session_mode: SessionMode | None = None
    script_file: str | None = Field(default=None, max_length=80)
    script_code: str | None = Field(default=None, max_length=60_000)
    check_causality: bool | None = None
    save_experiment: bool | None = None
    experiment_ids: list[str] | None = Field(default=None, max_length=4)

    @model_validator(mode="after")
    def _validate_workbench_action(self):
        if self.start_date is not None:
            self.start_date = _normalize_iso_date(self.start_date)
        if self.end_date is not None:
            self.end_date = _normalize_iso_date(self.end_date)
        if self.start_date and self.end_date and self.start_date >= self.end_date:
            raise ValueError("回测开始日期必须早于结束日期")
        if self.horizon_months is not None and self.horizon_months not in {0, 3, 6, 12, 24, 36, 60, 120}:
            raise ValueError("评价期限仅支持 0（完整样本）或 3 / 6 / 12 / 24 / 36 / 60 / 120 个月")
        return self


ComputeJobKind = Literal[
    "strategy_backtest",
    "strategy_compare",
    "python_script",
    "causality_check",
    "horizon_matrix",
    "factor_audit",
]


class ComputeJobStartRequest(StrictModel):
    """统一后台异步计算任务启动请求（覆盖策略回测、多方案 PK、脚本回测、因果体检、多起点与因子体检）。"""

    kind: ComputeJobKind
    title: str = Field(default="", max_length=120)
    payload: dict[str, Any] = Field(default_factory=dict)
