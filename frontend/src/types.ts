export type Summary = {
  valid: boolean;
  score: number | null;
  state: string;
  timeframe: string;
  session: string;
  weights?: Record<string, number>;
  contributions?: Record<string, number>;
  contribution_changes?: Record<string, number>;
  close?: number | null;
  dimensions: Record<string, number | null>;
  indicators: Record<string, number | null>;
  risks: string[];
  as_of: string | null;
  evidence: string[];
  rule_version: string;
  opportunity_allowed: boolean;
};
export type VerdictPillar = {
  key: "plan" | "valuation" | "technical" | string;
  label: string;
  status: string;
  tone: "danger" | "warning" | "positive" | "neutral" | "muted" | string;
  detail: string;
};
export type Verdict = {
  action: string;
  action_meaning?: string;
  tone: "danger" | "warning" | "positive" | "neutral" | "muted" | string;
  priority: number;
  headline: string;
  next_step: string;
  pillars: VerdictPillar[];
  dimension_notes: Record<string, string>;
};
export type WatchlistGroup = {
  id: number;
  name: string;
  symbols: string[];
};
export type WatchlistSync = {
  enabled: boolean;
  last_sync: string | null;
  error: string;
  unsupported_count: number;
  unsupported: string[];
  backtest_cache_warning?: {
    total_mb: number;
    threshold_mb: number;
    over_limit: boolean;
  };
};
export type InstrumentInfo = {
  asset_type:
    | "stock"
    | "broad_etf"
    | "sector_etf"
    | "commodity_etf"
    | "leveraged_etf"
    | "fund"
    | string;
  type_label: string;
  benchmark: string;
  is_fund: boolean;
  is_leveraged: boolean;
  is_inverse: boolean;
  leverage: number | null;
  company_valuation_applicable: boolean;
  risk_notice: string;
};
export type FundMetrics = {
  available: boolean;
  window_days: number;
  high_52w: number | null;
  low_52w: number | null;
  drawdown_from_high_pct: number | null;
  range_position_pct: number | null;
  max_drawdown_pct: number | null;
  hv20_pct: number | null;
  hv60_pct: number | null;
  yang_zhang_hv20_pct?: number | null;
  yang_zhang_hv60_pct?: number | null;
  ma200_gap_pct: number | null;
  return_20d_pct: number | null;
  return_60d_pct: number | null;
  return_252d_pct: number | null;
};
export type TugOfWarSummary = {
  available: boolean;
  overnight_20d_pct: number | null;
  intraday_20d_pct: number | null;
  overnight_60d_pct?: number | null;
  intraday_60d_pct?: number | null;
  state: string | null;
  label: string | null;
  warning: string;
};
export type AcademicFactors = {
  available: boolean;
  window_days: number;
  yang_zhang_hv10_pct?: number | null;
  yang_zhang_hv20_pct: number | null;
  yang_zhang_hv60_pct: number | null;
  vol_accel_ratio?: number | null;
  vol_regime_shift?: boolean;
  ret_5d_pct?: number | null;
  high_52w: number | null;
  low_52w?: number | null;
  high_52w_ratio: number | null;
  drawdown_52w_pct: number | null;
  residual_mom_z: number | null;
  residual_mom_window: string | null;
  alpha_vs_spy_60d_pct: number | null;
  beta_spy: number | null;
  info_discreteness: number | null;
  id_label: string | null;
  overnight_20d_pct: number | null;
  intraday_20d_pct: number | null;
  overnight_60d_pct?: number | null;
  intraday_60d_pct?: number | null;
  tug_of_war_state: string | null;
  tug_of_war_label: string | null;
  tug_of_war_warning: string;
  max5_21d_pct: number | null;
  lottery_overheated: boolean;
  downside_beta: number | null;
  realized_skew_60d: number | null;
  amihud_20d: number | null;
  avg_dollar_vol_20d?: number | null;
  illiquid_flag: boolean;
  turnover_rate_pct: number | null;
  market_cap: number | null;
  high_turnover_flag: boolean;
};
export type ExtendedSessionQuote = {
  session: "overnight" | "pre" | "post" | string;
  label: string;
  price: number;
  ref_close: number | null;
  gap_pct: number | null;
  high: number | null;
  low: number | null;
  volume: number | null;
  turnover: number | null;
  turnover_text: string;
  timestamp: string | null;
  liquid: boolean;
  liquidity_label: string;
  is_fresh?: boolean;
};
export type ExtendedHoursSummary = {
  available: boolean;
  is_live_session: boolean;
  rule_version: string;
  source: string;
  active_session: "overnight" | "pre" | "post" | null;
  active_label: string | null;
  price: number | null;
  ref_close: number | null;
  gap_pct: number | null;
  high: number | null;
  low: number | null;
  volume: number | null;
  turnover: number | null;
  turnover_text: string;
  timestamp: string | null;
  liquid: boolean;
  liquidity_label: string;
  alert_level: "danger" | "warning" | "positive" | "info" | "none" | string;
  badge: string;
  headline: string;
  triggers: string[];
  sessions: Record<string, ExtendedSessionQuote>;
  tug_of_war?: TugOfWarSummary;
  disclaimer: string;
};
export type Stock = {
  symbol: string;
  currency: string | null;
  market: {
    code: "US" | "HK" | "CN";
    name: string;
    timezone: string;
    session: string;
    label: string;
    early_close: boolean;
  };
  name: string;
  sleeves: string[];
  instrument?: InstrumentInfo;
  fund_metrics?: FundMetrics;
  academic_factors?: AcademicFactors;
  extended_hours?: ExtendedHoursSummary;
  long_quantity: number;
  short_quantity: number;
  broker_quantity: number;
  available_quantity: number;
  cost_price?: number | null;
  watch_only: boolean;
  watch_sleeve: string;
  stop_price: number | null;
  target_price: number | null;
  long_stop_price?: number | null;
  long_target_price?: number | null;
  favorite: boolean;
  in_watchlist: boolean;
  watchlist_groups: string[];
  manual_watch: boolean;
  reconciled: boolean;
  weight_percent: number | null;
  pnl_percent: number | null;
  change_percent: number | null;
  history_meta?: {
    tier: "T0" | "T1" | "T2" | "T3" | string;
    provider: string;
    last_bar_date: string | null;
    stale_frozen: boolean;
    lazy_pending: boolean;
  };
  quote: {
    last?: number;
    prev_close?: number;
    open?: number | null;
    high?: number | null;
    low?: number | null;
    volume?: number | null;
    turnover?: number | null;
    timestamp?: string;
    spread_ratio?: number;
    stale?: boolean;
    seeded?: boolean;
  };
  primary_key: string;
  primary: Summary;
  research: {
    valuation: {
      pe_ttm?: number | null;
      pb?: number | null;
      dividend_yield_pct?: number | null;
      turnover_rate_pct?: number | null;
      market_cap?: number | null;
      fetched_at?: string;
      source: string;
      fresh: boolean;
      refresh_failed?: boolean;
    };
    curve: {
      three_month?: number | null;
      two_year?: number;
      ten_year?: number;
      spread_bp?: number;
      spread_10y_3m_bp?: number | null;
      recession_prob_12m_pct?: number | null;
      ten_change_bp?: number | null;
      prior_date?: string;
      real_ten_year?: number | null;
      as_of?: string;
      source: string;
      fresh: boolean;
      refresh_failed?: boolean;
    };
    earnings_yield_pct: number | null;
    yield_gap_pp: number | null;
    real_ten_year?: number | null;
    real_yield_gap_pp?: number | null;
  };
  long_plan: {
    status: string;
    stop: number | null;
    target: number | null;
    close: number | null;
    as_of: string | null;
    basis?: string;
    watch_only?: boolean;
    stop_distance_percent?: number | null;
    target_distance_percent?: number | null;
  };
  verdict?: Verdict;
  forecast?: StockForecast;
  wave_trend?: WaveTrend;
  summaries: Record<string, Summary>;
};
export type WavePivot = {
  date: string;
  price: number;
  kind: "H" | "L" | string;
  structure: "HH" | "HL" | "LH" | "LL" | "H" | "L" | string;
  wave_label: string;
  confirmed: boolean;
};
export type WaveFibTarget = {
  label: string;
  price: number;
  ratio: number;
};
export type TrendChannel = {
  available: boolean;
  window?: number;
  start_date?: string;
  end_date?: string;
  start_upper?: number;
  end_upper?: number;
  start_mid?: number;
  end_mid?: number;
  start_lower?: number;
  end_lower?: number;
  slope_pct_per_20d?: number;
  position_pct?: number;
};
export type WaveTrend = {
  available: boolean;
  reason: string;
  summary: string;
  action_guide: string;
  trend: {
    direction: "uptrend" | "downtrend" | "sideways" | "unavailable" | string;
    label: string;
    tone: "danger" | "warning" | "positive" | "neutral" | "muted" | string;
    structure: string;
    structure_code: string;
    ma_alignment: string;
    slope_pct_per_20d: number | null;
    channel_position_pct: number | null;
    channel_position_label: string;
    breakout_level: number | null;
    invalidation_level: number | null;
    channel: TrendChannel;
  };
  wave: {
    pattern: "impulse_up" | "impulse_down" | "correction_abc" | "consolidating" | "unavailable" | string;
    pattern_label: string;
    current_wave: string;
    phase_label: string;
    tone: "danger" | "warning" | "positive" | "neutral" | "muted" | string;
    confidence: string;
    span_days?: number | null;
    degree_label?: string;
    rules_passed: string[];
    fib_targets: WaveFibTarget[];
    pivots: WavePivot[];
  };
  disclaimer: string;
};
export type RatingFactor = {
  key: string;
  label: string;
  weight: number;
  score: number | null;
  detail: string;
};
export type LossProfile = {
  is_unprofitable: boolean;
  tier: "growth_observing" | "distressed" | string;
  label: string;
  short_label?: string;
  tone: "warning" | "danger" | string;
  severe?: boolean;
  pe_ttm: number | null;
  pb: number | null;
  market_cap: number | null;
  high_52w_ratio: number | null;
  alt_score: number;
  alt_weight: number;
  detail: string;
  caution: string;
};
export type CoolingOffInfo = {
  active: boolean;
  stock_shock?: boolean;
  macro_only?: boolean;
  reasons: string[];
  vol_accel_ratio: number | null;
  vol_regime_shift: boolean;
  max_drop_atr_3d: number | null;
  macro_shock_code: string | null;
};
export type StockRating = {
  available: boolean;
  code: "strong_buy" | "buy" | "hold" | "reduce" | "sell" | "unavailable" | string;
  label: string;
  tone: "danger" | "warning" | "positive" | "neutral" | "muted" | string;
  score: number | null;
  stars: number;
  confidence: string;
  summary: string;
  factors: RatingFactor[];
  guardrails: string[];
  loss_profile?: LossProfile | null;
  cooling_off?: CoolingOffInfo | null;
  disclaimer: string;
};
export type PriceLevels = {
  available: boolean;
  reason: string;
  buy_low: number | null;
  buy_high: number | null;
  ideal_buy: number | null;
  sell_low: number | null;
  sell_high: number | null;
  stop_loss: number | null;
  defense_level?: number | null;
  defense_anchor?: string;
  defense_confluence?: boolean;
  breakout_level?: number | null;
  breakout_anchor?: string;
  breakout_confluence?: boolean;
  buy_discount_pct: number | null;
  upside_pct: number | null;
  target_upside_pct: number | null;
  downside_pct: number | null;
  risk_reward_ratio: number | null;
  entry_risk_reward_ratio: number | null;
  position_label: string;
  buy_anchors: string[];
  sell_anchors: string[];
  stop_anchor: string;
};
export type VolumeProfileBin = {
  price_low: number;
  price_high: number;
  price: number;
  ratio: number;
  is_poc: boolean;
  in_value_area: boolean;
};
export type VolumeProfile = {
  available: boolean;
  reason?: string;
  window_days: number;
  poc: number | null;
  vah: number | null;
  val: number | null;
  support_hvn: number | null;
  support_zone_low: number | null;
  resistance_hvn: number | null;
  resistance_zone_high: number | null;
  lvn_price: number | null;
  profit_ratio_pct: number | null;
  overhead_supply_pct: number | null;
  concentration_pct: number | null;
  position_label: string;
  bins: VolumeProfileBin[];
};
export type RiskBudget = {
  available: boolean;
  yz_hv_pct: number | null;
  vol_scale: number | null;
  macro_red_count: number | null;
  macro_multiplier: number | null;
  macro_label: string;
  suggested_exposure_ratio: number | null;
  trailing_stop: number | null;
  peak_60d: number | null;
  trailing_drawdown_pct: number | null;
  trailing_breached: boolean;
  note: string;
};
export type StockForecast = {
  levels: PriceLevels;
  volume_profile?: VolumeProfile;
  rating: StockRating;
  risk_budget?: RiskBudget;
};
export type Signal = {
  id: string;
  symbol: string;
  timeframe: string;
  session: string;
  sleeve: string;
  severity: string;
  title: string;
  message: string;
  data_as_of: string;
  score: number | null;
  evidence: string[];
  historical: boolean;
  source: string;
  kind: string;
};
export type MacroPillar = {
  key: string;
  index: number;
  label: string;
  light: "green" | "yellow" | "red" | "unavailable" | string;
  light_label: string;
  primary_metric: string;
  percentile_10y: number | null;
  direction_13w: string | null;
  change_13w_text: string;
  as_of: string | null;
  released_at: string | null;
  source: string;
  fresh: boolean;
  caveat: string;
  summary: string;
  details: { label: string; value: string }[];
};
export type MacroSectorItem = {
  symbol: string;
  ticker: string;
  name: string;
  group: "offensive" | "cyclical" | "defensive" | string;
  group_label: string;
  core: boolean;
  available: boolean;
  as_of: string | null;
  close: number | null;
  ret_1d_pct: number | null;
  ret_5d_pct: number | null;
  ret_20d_pct: number | null;
  ret_60d_pct: number | null;
  rs_20d_pct: number | null;
  rs_60d_pct: number | null;
  above_ma50: boolean | null;
  above_ma200: boolean | null;
  ma50_gap_pct: number | null;
  rvol: number | null;
  trend_state: string;
  tone: "positive" | "warning" | "danger" | "neutral" | "muted" | string;
};
export type MacroSectors = {
  available: boolean;
  as_of: string | null;
  source: string;
  summary: string;
  breadth: {
    available_core_count: number;
    total_core_count: number;
    ma50_ready_count: number;
    above_ma50_count: number;
    above_ma50_pct: number | null;
    ma200_ready_count: number;
    above_ma200_count: number;
    beat_spy_20d_count: number;
    narrow_leadership: boolean;
  };
  style: {
    code: "risk_on" | "mixed" | "risk_off" | "unavailable" | string;
    label: string;
    tone: "positive" | "warning" | "danger" | "neutral" | "muted" | string;
    xly_xlp_20d_pct: number | null;
    xly_xlp_60d_pct: number | null;
    xlk_xlu_20d_pct: number | null;
    xlk_xlu_60d_pct: number | null;
    hyg_ief_63d_pct: number | null;
  };
  leaders: MacroSectorItem[];
  laggards: MacroSectorItem[];
  items: MacroSectorItem[];
};
export type LanDevice = {
  id: string;
  name: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  last_ip: string;
};
export type LanPairCode = {
  code: string;
  formatted: string;
  expires_at: string;
  remaining_seconds: number;
  urls: string[];
};
export type LanStatus = {
  enabled: boolean;
  cli_forced: boolean;
  code: string;
  pair: LanPairCode | null;
  devices: LanDevice[];
  device_count: number;
  listener: {
    listening: boolean;
    main_binds_all: boolean;
    port: number;
    ips: string[];
    urls: string[];
    error: string;
  };
  preferred_port: number | null;
};
export type VixTermStructure = {
  vix: number | null;
  vix3m: number | null;
  ratio: number | null;
  spread: number | null;
  state: "inverted" | "flat" | "contango" | "unavailable" | string;
  label: string;
  inverted: boolean;
};
export type CrossAssetItem = {
  symbol: string;
  ticker: string;
  name: string;
  role: string;
  role_label: string;
  available: boolean;
  as_of: string | null;
  close: number | null;
  ret_1d_pct: number | null;
  ret_5d_pct: number | null;
  ret_20d_pct: number | null;
  ret_60d_pct: number | null;
  hv10_pct: number | null;
  hv60_pct: number | null;
  vol_accel_ratio: number | null;
  vol_regime_shift: boolean;
};
export type CrossAssetCorrPair = {
  key: string;
  label: string;
  corr_20d: number | null;
  corr_60d: number | null;
  delta: number | null;
  spike: boolean;
  hint: string;
};
export type CrossAssetAnchors = {
  btc?: {
    label: string;
    ret_5d_pct: number | null;
    ret_20d_pct: number | null;
    vol_accel_ratio: number | null;
    corr_spy_60d: number | null;
    net_liquidity_dir: string;
    note: string;
  };
  ai?: {
    label: string;
    ret_5d_pct: number | null;
    ret_20d_pct: number | null;
    rs_vs_spy_20d_pct: number | null;
    vol_accel_ratio: number | null;
    real_rate_21d_bp: number | null;
    note: string;
  };
  gold?: {
    label: string;
    ret_5d_pct: number | null;
    ret_20d_pct: number | null;
    gld_spy_20d_pct: number | null;
    gld_copx_20d_pct: number | null;
    real_ten_year: number | null;
    real_rate_linkage: string;
    note: string;
  };
};
export type CrossAssetShock = {
  available: boolean;
  as_of: string | null;
  source: string;
  shock: {
    code:
      | "liquidity_crunch"
      | "risk_off_flight"
      | "reflation_rate_shock"
      | "crowded_unwind"
      | "calm"
      | "unavailable"
      | string;
    label: string;
    tone: "positive" | "warning" | "danger" | "neutral" | "muted" | string;
    summary: string;
    action_hint: string;
    triggers: string[];
  };
  absorption: {
    ratio_20d: number | null;
    ratio_60d: number | null;
    delta: number | null;
    fragile: boolean;
    label: string;
  };
  correlations: CrossAssetCorrPair[];
  anchors: CrossAssetAnchors;
  items: CrossAssetItem[];
};
export type PortfolioRiskCluster = {
  symbol_a: string;
  symbol_b: string;
  name_a: string;
  name_b: string;
  corr: number;
};
export type PortfolioRisk = {
  available: boolean;
  window_days: number;
  symbol_count: number;
  effective_factors: number | null;
  concentration_ratio: number | null;
  avg_pair_corr: number | null;
  max_pair_corr: number | null;
  level: "high" | "elevated" | "diversified" | "unavailable" | string;
  label: string;
  tone: "positive" | "warning" | "danger" | "neutral" | "muted" | string;
  summary: string;
  clusters: PortfolioRiskCluster[];
};
export type MacroRegime = {
  available: boolean;
  rule_version: string;
  source: string;
  fetched_at: string | null;
  refresh_failed: boolean;
  partial_errors: Record<string, string>;
  as_of: string | null;
  quadrant: {
    code: "tailwind" | "divergence" | "repair" | "headwind" | "unavailable" | string;
    label: string;
    tone: "positive" | "warning" | "danger" | "neutral" | "muted" | string;
    liquidity_axis: string;
    liquidity_label: string;
    trend_axis: string;
    trend_label: string;
    description: string;
  };
  risk_gauge: {
    red_count: number;
    yellow_count: number;
    green_count: number;
    available_count: number;
    total_count: number;
    label: string;
    tone: "positive" | "warning" | "danger" | "neutral" | "muted" | string;
  };
  alerts: string[];
  real_rate: {
    ten_year_real: number | null;
    as_of: string | null;
    fresh: boolean;
    change_21d_bp: number | null;
  };
  vix_term?: VixTermStructure;
  pillars: MacroPillar[];
  sectors?: MacroSectors;
  cross_asset?: CrossAssetShock;
  disclaimer: string;
};
export type ThemeMode = "light" | "dark" | "system";
export type ResolvedTheme = "light" | "dark";
export type ComexGold = {
  available: boolean;
  symbol: string;
  name: string;
  exchange: string;
  currency: string;
  unit: string;
  price: number | null;
  prev_close: number | null;
  change_pct: number | null;
  day_high: number | null;
  day_low: number | null;
  prior_date?: string | null;
  change_21d_pct: number | null;
  as_of: string | null;
  quote_time?: string | null;
  fetched_at?: string | null;
  source: string;
  fresh: boolean;
  refresh_failed?: boolean;
  real_ten_year?: number | null;
  real_rate_linkage?: string;
  real_rate_note?: string;
};
export type Dashboard = {
  curve: Stock["research"]["curve"];
  gold?: ComexGold;
  macro?: MacroRegime;
  portfolio_risk?: PortfolioRisk;
  rules?: Record<string, number>;
  mode: string;
  status: string;
  detail: string;
  now: string;
  last_sync: string | null;
  workbench_meta?: WorkbenchMeta;
  market: {
    session: string;
    label: string;
    new_york: string;
    beijing: string;
    early_close: boolean;
  };
  stocks: Stock[];
  watchlist_groups?: WatchlistGroup[];
  watchlist_sync?: WatchlistSync;
  events: Signal[];
  channels: Record<string, any>;
  summary: {
    count: number;
    strong: number;
    weak: number;
    average: number | null;
    risk_count: number;
    sleeve_weights: Record<string, number | null>;
    buy_rated?: number;
    hold_rated?: number;
    sell_rated?: number;
  };
  unsupported: string[];
  backtest_cache_warning?: {
    total_mb: number;
    threshold_mb: number;
    over_limit: boolean;
  };
};
export type ChartRow = Record<string, number | string | boolean | null> & {
  timestamp: string;
};
export type EvalMode = "confirmed" | "live";
export type LiveEvaluation = {
  available: boolean;
  reason?: string;
  basis_kind?: string;
  basis_label?: string;
  liquid?: boolean;
  price?: number | null;
  ref_close?: number | null;
  change_pct?: number | null;
  timestamp?: string | null;
  summary?: Summary | null;
  score_delta?: number | null;
  forecast?: Stock["forecast"] | null;
  rating_delta?: number | null;
  rating_changed?: boolean;
  prev_rating_label?: string;
  wave_trend?: WaveTrend | null;
  fund_metrics?: FundMetrics | null;
  academic_factors?: AcademicFactors | null;
  verdict?: Verdict | null;
  long_plan?: Stock["long_plan"] | null;
  live_row?: ChartRow | null;
  disclaimer?: string;
};
export type Detail = {
  mode: string;
  stock: Stock;
  rows: ChartRow[];
  summary: Summary | null;
  live_eval?: LiveEvaluation | null;
  timeframe: string;
  session: string;
};
export function isValidDashboard(value: unknown): value is Dashboard {
  if (!value || typeof value !== "object") return false;
  const obj = value as Record<string, unknown>;
  return (
    Array.isArray(obj.stocks) &&
    typeof obj.mode === "string" &&
    Boolean(obj.market && typeof obj.market === "object")
  );
}
export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export async function api<T = any>(
  path: string,
  options: RequestInit & { timeoutMs?: number } = {},
): Promise<T> {
  const { timeoutMs = 20000, signal, ...rest } = options;
  const controller = !signal && timeoutMs > 0 ? new AbortController() : null;
  const timer = controller
    ? window.setTimeout(() => controller.abort(), timeoutMs)
    : null;
  let response: Response;
  try {
    response = await fetch("/api" + path, {
      credentials: "same-origin",
      ...rest,
      signal: signal ?? controller?.signal,
      headers: { "Content-Type": "application/json", ...rest.headers },
    });
  } catch (err: any) {
    if (err?.name === "AbortError") {
      throw new Error("本地服务响应超时，请稍后重试或刷新看板");
    }
    throw err;
  } finally {
    if (timer != null) window.clearTimeout(timer);
  }
  const text = await response.text();
  let data: any = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      if (!response.ok) {
        throw new Error(`本地服务暂时不可用（HTTP ${response.status}）`);
      }
      throw new Error("本地服务返回了无法解析的响应格式");
    }
  }
  if (!response.ok)
    throw new ApiError(
      typeof data?.detail === "string"
        ? data.detail
        : JSON.stringify(data?.detail || `请求失败（HTTP ${response.status}）`),
      response.status,
    );
  return data;
}
export const fmt = (n: number | null | undefined, digits = 1) =>
  n == null || !Number.isFinite(n)
    ? "—"
    : n.toLocaleString("en-US", {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });
export function ticker(symbol: string) {
  if (/^\d{1,5}\.HK$/.test(symbol)) return symbol.padStart(8, "0");
  return symbol.replace(/\.US$/, "");
}
export function pricePrefix(currency?: string | null) {
  switch (currency) {
    case "USD": return "$";
    case "HKD": return "HK$";
    case "CNY":
    case "CNH": return "¥";
    default: return currency ? currency + " " : "";
  }
}
export const time = (s: string | null | undefined, zone = "Asia/Shanghai") =>
  s && Number.isFinite(Date.parse(s))
    ? new Date(s).toLocaleString("zh-CN", {
        timeZone: zone,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      })
    : "等待数据";
export const labels: Record<string, string> = {
  long: "长期",
  short: "短线",
  unassigned: "未分类",
  regular: "盘中",
  pre: "盘前",
  post: "盘后",
  overnight: "夜盘",
  day: "日线",
  "15m": "15分钟",
  strong: "结构偏强",
  neutral: "中性",
  weak: "结构偏弱",
  unavailable: "待确认",
  observe: "继续观察",
  wait: "等待确认",
  review_entry: "复核入场计划",
  review_exit: "复核退出计划",
  hold: "继续持有",
  review_profit: "复核分批止盈",
  review_stop: "复核止损",
};

export type StrategyId =
  | "wave_pullback"
  | "level_band"
  | "wave_breakout"
  | "fusion_score"
  | "ma200_trend"
  | "rsi_bb_pullback"
  | "cross_section_rotation"
  | "buy_and_hold"
  | "macd_cross"
  | "donchian_20_10";

export type FeeModelId =
  | "longbridge"
  | "longbridge_promo"
  | "fixed_bps"
  | "us_tiered"
  | "hk_tiered"
  | "cn_a_share"
  | "auto"
  | "custom";
export const SHORT_FEE_LABELS: Record<string, string> = {
  longbridge: "长桥标准",
  longbridge_promo: "长桥免佣",
  fixed_bps: "固定bps",
  auto: "通用阶梯",
  us_tiered: "美股阶梯",
  hk_tiered: "港股阶梯",
  cn_a_share: "A股费率",
  custom: "自定义费率",
};

export type ShareRoundingMode = "fractional" | "whole" | "lot";
export type SlippageMode = "none" | "fixed_bps" | "amihud";
export type SessionMode = "regular_daily" | "extended_24h";
export type ConfigFieldSource = "override" | "script" | "default";

export type HorizonWindowMode = "rolling" | "disjoint";
export type HorizonCellStatus =
  | "dual_pass"
  | "beat_return_only"
  | "lower_dd_only"
  | "flat"
  | "worse"
  | "no_entry"
  | "missing";

export type HorizonCell = {
  symbol: string;
  start_month: string;
  start_date: string | null;
  end_date: string | null;
  trading_days: number;
  status: HorizonCellStatus;
  missing_reason: string | null;
  active: boolean;
  dual_pass: boolean;
  strategy_return_pct: number | null;
  hold_return_pct: number | null;
  excess_return_pp: number | null;
  strategy_max_dd_pct: number | null;
  hold_max_dd_pct: number | null;
  dd_improvement_pp: number | null;
  avg_exposure_pct: number | null;
  closed_trades: number;
};

export type HorizonMatrixRow = {
  symbol: string;
  name: string;
  is_portfolio?: boolean;
  comparable_count: number;
  dual_pass_count: number;
  dual_pass_rate_pct: number | null;
  error: string | null;
  cells: HorizonCell[];
};

export type HorizonPortfolioSummary = {
  comparable_count: number;
  dual_pass_count: number;
  dual_pass_rate_pct: number | null;
  beat_return_count: number;
  beat_return_rate_pct: number | null;
  entry_rate_pct: number | null;
  median_excess_pp: number | null;
  median_dd_improvement_pp: number | null;
  median_exposure_pct: number | null;
};

export type HorizonMatrixSummary = {
  symbol_count: number;
  month_count: number;
  total_cells: number;
  comparable_count: number;
  missing_count: number;
  active_count: number;
  no_entry_count: number;
  dual_pass_count: number;
  dual_pass_rate_pct: number | null;
  beat_return_count: number;
  beat_return_rate_pct: number | null;
  entry_rate_pct: number | null;
  median_excess_pp: number | null;
  median_dd_improvement_pp: number | null;
  median_exposure_pct: number | null;
};

export type HorizonMatrixRequestPayload = {
  portfolio_id?: string | null;
  symbols: string[];
  items?: StrategyPortfolioItem[];
  weight_mode?: WeightMode;
  rebalance?: RebalanceFreq;
  include_portfolio_row?: boolean;
  strategy_id: StrategyId;
  strategy_params: Record<string, number | boolean | string>;
  overlays: BacktestOverlayOptions;
  horizon_months: number;
  window_mode: HorizonWindowMode;
  cost_bps?: number;
  start_date?: string | null;
  end_date?: string | null;
  min_warmup_bars?: number;
  script_file?: string | null;
  script_code?: string | null;
  capital_currency?: "USD" | "HKD" | "CNY";
  initial_capital?: number;
  fee_model?: FeeModelId;
  share_rounding?: ShareRoundingMode;
  slippage_mode?: SlippageMode;
  slippage_bps?: number;
  use_dtb3_rf?: boolean;
  cash_interest?: boolean;
  custom_fee?: Record<string, number> | null;
};

export type HorizonMatrixResult = {
  available: boolean;
  reason?: string;
  cached?: boolean;
  version?: string;
  strategy_id?: StrategyId;
  strategy_name?: string;
  horizon_months?: number;
  window_mode?: HorizonWindowMode;
  cost_bps?: number;
  min_warmup_bars?: number;
  start_months?: string[];
  rows?: HorizonMatrixRow[];
  portfolio_summary?: HorizonPortfolioSummary | null;
  summary?: HorizonMatrixSummary;
  data_notes?: string[];
  missing_reasons?: Record<string, string>;
  overlapping_warning?: string;
  disclaimer?: string;
};

export type RebalanceFreq = "none" | "monthly" | "quarterly";
export type WeightMode = "equal" | "custom" | "inv_vol";
export type BenchmarkId = "SPY.US" | "QQQ.US" | "60_40";

export type StrategyMeta = {
  id: StrategyId;
  name: string;
  style: string;
  category: "featured" | "baseline" | "classic" | string;
  badges: string[];
  buy_rule: string;
  sell_rule: string;
  stop_rule: string;
  best_for: string;
  default_params: Record<string, number | boolean | string>;
  robustness_param: string | null;
};

export type OverlaySpec = {
  key: keyof BacktestOverlayOptions;
  label: string;
  group: string;
  desc: string;
};

export type BacktestOverlayOptions = {
  residual_mom_positive: boolean;
  avoid_fip_jump: boolean;
  avoid_max5_lottery: boolean;
  avoid_tug_of_war: boolean;
  vol_target_sizing: boolean;
  atr_trailing_stop: boolean;
  macro_headwind_defense: boolean;
};

export type BacktestCatalog = {
  version: string;
  strategies: StrategyMeta[];
  overlays: OverlaySpec[];
  fee_models?: { id: FeeModelId; label: string }[];
  share_roundings?: { id: ShareRoundingMode; label: string }[];
  slippage_modes?: { id: SlippageMode; label: string }[];
  disclaimer: string;
};

export type StrategyPortfolioItem = {
  symbol: string;
  weight: number;
  strategy_id: StrategyId | null;
  strategy_version?: string;
  effective_start_date?: string | null;
  effective_end_date?: string | null;
};

export type StrategyPortfolio = {
  id: string;
  name: string;
  description: string;
  default_strategy_id: StrategyId;
  weight_mode: WeightMode;
  rebalance: RebalanceFreq;
  start_date?: string | null;
  end_date?: string | null;
  items: StrategyPortfolioItem[];
  created_at: number;
  updated_at: number;
};

export type BacktestRequestPayload = {
  portfolio_id?: string | null;
  name?: string;
  strategy_id: StrategyId;
  items: StrategyPortfolioItem[];
  weight_mode: WeightMode;
  rebalance: RebalanceFreq;
  cost_bps: number;
  benchmark: BenchmarkId;
  start_date?: string | null;
  end_date?: string | null;
  strategy_params: Record<string, number | boolean | string>;
  overlays: BacktestOverlayOptions;
  include_replay_symbol?: string | null;
  compute_marginal_overlays?: boolean;
  compute_robustness?: boolean;
  capital_currency?: "USD" | "HKD" | "CNY";
  initial_capital?: number;
  fee_model?: FeeModelId;
  share_rounding?: ShareRoundingMode;
  slippage_mode?: SlippageMode;
  slippage_bps?: number;
  use_dtb3_rf?: boolean;
  cash_interest?: boolean;
};

export type CapitalSummary = {
  initial_capital: number;
  final_capital: number;
  net_profit: number;
  ending_cash: number;
  ending_cash_pct: number;
  commission_total: number;
  slippage_total: number;
  total_cost: number;
  cost_pct_of_initial: number;
  cash_interest_total: number;
  base_currency?: string;
  symbol_currencies?: Record<string, string>;
  currency_note?: string;
  fee_model: FeeModelId | string;
  fee_model_label: string;
  fee_schedule?: Record<string, unknown>;
  share_rounding: ShareRoundingMode | string;
  share_rounding_label: string;
  slippage_mode: SlippageMode | string;
  slippage_mode_label: string;
  use_dtb3_rf: boolean;
  cash_interest: boolean;
  leverage_clamped_days: number;
  unfilled_lot_events: number;
};

export type WeightHistoryPoint = {
  date: string;
  cash_pct: number;
  cash?: number;
  weights: Record<string, number>;
  shares?: Record<string, number>;
};

export type CausalityCheckResult = {
  checked: boolean;
  passed: boolean;
  cut_date?: string | null;
  cut_dates?: string[];
  perturbed_after?: string;
  limitations?: string;
  objects?: string[];
  checked_days?: number;
  max_diff?: number;
  first_diff?: {
    date: string;
    symbol: string;
    object?: string;
    full_weight: number | null;
    cut_weight: number | null;
    diff: number;
  } | null;
  reason?: string;
  script_file?: string;
  script_hash?: string;
};

export type BacktestPeriodMetrics = {
  days: number;
  total_return_pct: number | null;
  cagr_pct: number | null;
  max_drawdown_pct: number | null;
  max_underwater_days: number;
  current_drawdown_pct: number | null;
  ann_vol_pct: number | null;
  downside_vol_pct: number | null;
  sharpe: number | null;
  sortino: number | null;
  calmar: number | null;
  var95_pct: number | null;
  cvar95_pct: number | null;
  skew: number | null;
  sharpe_t_stat: number | null;
  psr_pct: number | null;
  alpha_pct: number | null;
  beta: number | null;
  downside_beta: number | null;
  r_squared: number | null;
  tracking_error_pct: number | null;
  info_ratio: number | null;
  up_capture_pct: number | null;
  down_capture_pct: number | null;
};

export type BacktestEquityPoint = {
  date: string;
  strategy: number;
  strategy_dd_pct: number;
  buy_hold: number | null;
  buy_hold_dd_pct: number | null;
  benchmark: number | null;
  benchmark_dd_pct: number | null;
  exposure_pct: number;
};

export type BacktestTrade = {
  symbol: string;
  entry_date: string;
  exit_date: string;
  entry_price: number;
  exit_price: number;
  shares?: number | null;
  hold_days: number;
  pnl_pct: number;
  exit_kind: "S" | "X" | string;
  entry_reason: string;
  exit_reason: string;
};

export type BacktestReplayBar = {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  ma20: number | null;
  ma50: number | null;
  ma200: number | null;
  channel_upper: number | null;
  channel_mid: number | null;
  channel_lower: number | null;
  buy_high: number | null;
  buy_low: number | null;
  sell_low: number | null;
  stop_loss: number | null;
  position: number;
  shares?: number;
  weight_pct?: number;
};

export type BacktestReplayEvent = {
  date: string;
  price: number;
  kind: "B" | "S" | "X";
  reason: string;
  pnl_pct: number | null;
  shares?: number | null;
  fee?: number | null;
};

export type BacktestResult = {
  available: boolean;
  reason?: string;
  version: string;
  mode?: string;
  name: string;
  strategy_id: StrategyId | "python_script";
  strategy_name: string;
  script_file?: string | null;
  script_hash?: string | null;
  hypothesis?: string | null;
  causality_check?: CausalityCheckResult | null;
  benchmark: BenchmarkId;
  benchmark_label: string;
  weight_mode: WeightMode;
  rebalance: RebalanceFreq;
  cost_bps: number;
  start_date: string;
  end_date: string;
  available_start_date?: string | null;
  available_end_date?: string | null;
  requested_start_date?: string | null;
  requested_end_date?: string | null;
  date_adjusted_note?: string | null;
  data_notes?: string[];
  sparse_signal?: boolean;
  avg_exposure_pct?: number;
  trading_days: number;
  missing_symbols: string[];
  missing_reasons?: Record<string, string>;
  items: {
    symbol: string;
    name: string;
    strategy_id: StrategyId | "python_script";
    strategy_name: string;
    weight_pct: number | null;
    available: boolean;
  }[];
  cash_reserve_pct: number;
  overlays_enabled: string[];
  headline: {
    total_return_pct: number | null;
    cagr_pct: number | null;
    excess_vs_buy_hold_pct: number | null;
    excess_vs_benchmark_pct: number | null;
    buy_hold_total_return_pct: number | null;
    benchmark_total_return_pct: number | null;
    max_drawdown_pct: number | null;
    max_underwater_days: number;
    trade_count: number;
    win_rate_pct: number | null;
    payoff_ratio: number | null;
    avg_hold_days: number | null;
    split_status: string;
    split_label: string;
    split_tone: string;
  };
  metrics: BacktestPeriodMetrics;
  buy_hold_metrics: BacktestPeriodMetrics | null;
  benchmark_metrics: BacktestPeriodMetrics | null;
  trade_stats: {
    trade_count: number;
    win_rate_pct: number | null;
    payoff_ratio: number | null;
    profit_factor: number | null;
    expectancy_pct: number | null;
    avg_hold_days: number | null;
    ann_turnover_pct: number;
    avg_exposure_pct: number;
    cost_drag_pct: number;
  };
  split_diagnosis: {
    available: boolean;
    status: string;
    label: string;
    tone: string;
    summary: string;
    split_date: string | null;
    in_sample: {
      start_date: string;
      end_date: string;
      cagr_pct: number | null;
      max_drawdown_pct: number | null;
      sharpe: number | null;
    } | null;
    out_sample: {
      start_date: string;
      end_date: string;
      cagr_pct: number | null;
      max_drawdown_pct: number | null;
      sharpe: number | null;
    } | null;
  };
  equity_curve: BacktestEquityPoint[];
  monthly_matrix: { year: number; months: (number | null)[]; ytd_pct: number }[];
  yearly_returns: { year: number; return_pct: number }[];
  rolling_12m: { date: string; return_12m_pct: number; sharpe_12m: number | null }[];
  marginal_overlays: {
    key: string;
    label: string;
    group: string;
    delta_cagr_pct: number | null;
    delta_max_dd_pct: number | null;
    delta_sharpe: number | null;
    delta_turnover_pct: number | null;
    in_sample_delta_sharpe: number | null;
    out_sample_delta_sharpe: number | null;
  }[];
  robustness: {
    param: string;
    shift: string;
    value: number;
    cagr_pct: number | null;
    max_drawdown_pct: number | null;
    sharpe: number | null;
  }[];
  trades: BacktestTrade[];
  fill_trades?: {
    date: string;
    symbol: string;
    side: "BUY" | "SELL";
    shares: number;
    price: number;
    fee: number;
    reason: string;
  }[];
  open_positions: {
    symbol: string;
    entry_date: string;
    shares?: number;
    entry_price: number;
    current_price?: number;
    last_price?: number;
    hold_days?: number;
    unrealized_pnl_pct: number;
    entry_reason?: string;
  }[];
  replay: {
    symbol: string;
    strategy_id: StrategyId;
    strategy_name: string;
    bars: BacktestReplayBar[];
    events: BacktestReplayEvent[];
    open_position: {
      symbol: string;
      entry_date: string;
      entry_price: number;
      current_price: number;
      hold_days: number;
      unrealized_pnl_pct: number;
      entry_reason: string;
    } | null;
  } | null;
  weights_history?: WeightHistoryPoint[];
  plot_series?: Record<string, [string, number][]>;
  capital_summary?: CapitalSummary | null;
  effective_config?: ScriptDeclaredConfig;
  config_sources?: Record<string, ConfigFieldSource>;
  tranches?: {
    tranche_id?: string | null;
    symbol: string;
    side: string;
    signal_date: string;
    exec_date: string;
    trigger: string;
    requested_qty: number | null;
    requested_amount: number | null;
    filled_qty: number;
    remaining_qty: number | null;
    fill_price: number | null;
    notional: number;
    fee: number;
    slippage: number;
    status: string;
    unfilled_reason: string;
  }[];
  unfilled_orders?: {
    tranche_id?: string | null;
    symbol: string;
    side: string;
    exec_date: string;
    unfilled_reason: string;
  }[];
  cached_hit?: boolean;
  macro_vintage_note: string;
  disclaimer: string;
};

export type BacktestCompareResult = {
  available: boolean;
  reason?: string;
  start_date?: string;
  end_date?: string;
  trading_days?: number;
  series?: {
    orig_index?: number;
    label: string;
    strategy_id: StrategyId;
    strategy_name: string;
    total_return_pct: number | null;
    cagr_pct: number | null;
    max_drawdown_pct: number | null;
    sharpe: number | null;
    trade_count: number;
    win_rate_pct: number | null;
    split_label: string;
    split_tone: string;
    points: { date: string; nav: number; dd_pct: number }[];
  }[];
};

export type BacktestCacheStats = {
  live: { source: string; rows: number; symbols: number; bytes_estimate: number };
  demo: { source: string; rows: number; symbols: number; bytes_estimate: number };
  sim_cache?: {
    snapshots: number;
    kv_rows: number;
    bytes_estimate: number;
    mb_estimate: number;
    memory?: { builtin: number; python: number; horizons: number; prepared: number };
  };
  total_rows: number;
  total_symbols: number;
  total_bytes_estimate: number;
  total_mb_estimate: number;
  warn_threshold_mb?: number;
  over_limit?: boolean;
};

export type HistoryGovernanceStatus = {
  version: string;
  mode: string;
  month: string;
  longport_used_count: number;
  monthly_new_soft_limit: number;
  quota_blocked_count: number;
  soft_limit_reached: boolean;
  tier_counts: { T0: number; T1: number; T2: number; T3: number };
  provider_counts: { longport: number; eastmoney: number; tencent: number };
  tiered_budget_enabled: boolean;
  public_fallback_enabled: boolean;
  available_groups: string[];
};

export type FactorAuditStat = {
  mean_ic: number | null;
  icir: number | null;
  t_stat?: number | null;
  pos_rate_pct?: number | null;
  n_dates: number;
};

export type FactorAuditItem = {
  label: string;
  fwd_5: FactorAuditStat;
  fwd_20: FactorAuditStat;
  fwd_60: FactorAuditStat;
  ic_decay?: { horizon_days: number; mean_ic: number | null; icir: number | null }[];
  quintiles_20d_pct?: (number | null)[];
  long_short_20d_pct?: number | null;
  rank_autocorr_20d?: number | null;
  rank_turnover_20d_pct?: number | null;
  sector_ic?: {
    sector_code: string;
    sector_label: string;
    symbol_count: number;
    mean_ic: number;
    icir: number;
    n_dates: number;
  }[];
  sector_concentration?: {
    hhi: number | null;
    dominant_sector: string | null;
    dominant_share_pct: number | null;
    dominant_overweight: number | null;
    concentrated: boolean;
    top_sectors: {
      sector_code: string;
      sector_label: string;
      share_pct: number;
      universe_share_pct: number;
      overweight_ratio: number | null;
    }[];
  };
};

export type FactorAuditResult = {
  available: boolean;
  reason?: string;
  rule_version?: string;
  market?: string;
  included_symbols?: string[];
  included_symbols_count?: number;
  skipped_leveraged_count?: number;
  panel_observations?: number;
  min_cross_section?: number;
  elapsed_ms?: number;
  universe_sectors?: { code: string; label: string; count: number; share_pct: number }[];
  factor_ic?: Record<string, FactorAuditItem>;
  top_collinear_pairs?: { pair: string; labels: string; avg_spearman: number; n_dates: number }[];
  trailing_stop_comparison?: Record<string, Record<string, number | null>>;
};

export type ScriptConfigError = {
  field: string;
  message: string;
};

export type ScriptDeclaredConfig = {
  capital_currency?: "USD" | "HKD" | "CNY";
  initial_capital?: number;
  fee_model?: FeeModelId;
  cost_bps?: number;
  share_rounding?: ShareRoundingMode;
  qty_step?: number;
  slippage_mode?: SlippageMode;
  slippage_bps?: number;
  benchmark?: BenchmarkId;
  use_dtb3_rf?: boolean;
  cash_interest?: boolean;
  custom_fee?: Record<string, number> | null;
  custom_commission_bps?: number;
  custom_min_fee?: number;
  custom_sell_stamp_bps?: number;
  custom_per_share_fee?: number;
  session_mode?: SessionMode;
};

export type LocalScriptFile = {
  filename: string;
  size_bytes: number;
  updated_at: number;
  code_hash: string;
  summary: string;
  declared_universe?: string[];
  declared_config?: ScriptDeclaredConfig;
  declared_config_errors?: ScriptConfigError[];
};

export type StarterScript = {
  id: string;
  title: string;
  description: string;
  code: string;
  declared_universe?: string[];
  declared_config?: ScriptDeclaredConfig;
  declared_config_errors?: ScriptConfigError[];
};

export type LocalScriptsList = {
  directory: string;
  default_directory?: string;
  is_custom?: boolean;
  files: LocalScriptFile[];
  starters: StarterScript[];
};

export type ExperimentRecord = {
  id: string;
  created_ts: number;
  created_at: string;
  name: string;
  actor: string;
  hypothesis: string;
  mode: string;
  strategy_id: string;
  script_file: string | null;
  script_hash: string;
  script_code: string | null;
  symbols: string[];
  universe_key: string;
  trial_count: number;
  overfit_warning: string;
  start_date: string | null;
  end_date: string | null;
  trading_days: number;
  capital_config: {
    capital_currency?: "USD" | "HKD" | "CNY";
    initial_capital?: number;
    fee_model?: string;
    cost_bps?: number;
    share_rounding?: string;
    slippage_mode?: string;
    use_dtb3_rf?: boolean;
    cash_interest?: boolean;
  };
  causality_check: CausalityCheckResult;
  has_snapshot?: boolean;
  metrics: {
    total_return_pct: number | null;
    cagr_pct: number | null;
    max_drawdown_pct: number | null;
    sharpe: number | null;
    oos_cagr_pct: number | null;
    split_label: string | null;
    split_tone: string | null;
    trade_count: number | null;
    win_rate_pct: number | null;
    avg_exposure_pct: number | null;
    total_cost: number | null;
    final_capital: number | null;
  };
};

export type WorkbenchTabId =
  | "curve"
  | "replay"
  | "horizons"
  | "compare"
  | "factors"
  | "experiments"
  | "report";

export type WorkbenchActionKind =
  | "configure"
  | "run_backtest"
  | "run_horizons"
  | "add_to_compare"
  | "clear_compare"
  | "switch_tab"
  | "save_portfolio"
  | "load_portfolio"
  | "list_scripts"
  | "run_python_script"
  | "check_causality"
  | "run_factor_audit"
  | "compare_experiments";

export type WorkbenchActionRecord = {
  updated?: string[];
  target_view?: "builtin" | "scripts";
  id: string;
  revision: number;
  timestamp: string;
  actor: string;
  action: WorkbenchActionKind | string;
  status: "ok" | "error" | string;
  summary: string;
  tab: WorkbenchTabId | string;
  duration_ms: number;
  note: string;
};

export type WorkbenchMeta = {
  instance?: string;
  snapshot?: BacktestWorkbenchState;
  syncId?: number;
  pending?: { request_id: string; actor: string; action: string; target_view: "builtin" | "scripts" } | null;
  failure?: { request_id: string; actor: string; summary: string } | null;
  revision: number;
  updated_at: string | null;
  last_actor: string;
  last_action: string;
  last_summary: string;
  active_tab: WorkbenchTabId | string;
  target_view?: "builtin" | "scripts";
  navigate_requested: boolean;
  action_count: number;
  recent_actions: WorkbenchActionRecord[];
};

export type WorkbenchConfig = {
  resolved_code?: string | null;
  declared_config?: ScriptDeclaredConfig;
  script_symbols?: string[];
  overrides?: string[];
  custom_fee?: Record<string, number>;
  qty_step?: number;
  include_portfolio_row?: boolean;
  compute_marginal_overlays?: boolean;
  portfolio_id: string | null;
  name: string;
  strategy_id: StrategyId;
  strategy_params: Record<string, number | boolean | string>;
  overlays: BacktestOverlayOptions;
  items: StrategyPortfolioItem[];
  weight_mode: WeightMode;
  rebalance: RebalanceFreq;
  cost_bps: number;
  capital_currency?: "USD" | "HKD" | "CNY";
  initial_capital?: number;
  fee_model?: FeeModelId;
  share_rounding?: ShareRoundingMode;
  slippage_mode?: SlippageMode;
  slippage_bps?: number;
  use_dtb3_rf?: boolean;
  cash_interest?: boolean;
  script_file?: string | null;
  script_code?: string | null;
  benchmark: BenchmarkId;
  start_date: string | null;
  end_date: string | null;
  include_replay_symbol: string | null;
  compute_robustness: boolean;
  active_tab: WorkbenchTabId;
  horizon_months: number;
  horizon_window_mode: HorizonWindowMode;
  min_warmup_bars: number;
};

export type BacktestWorkbenchState = {
  result_revisions?: Record<string, number>;
  revision: number;
  updated_at: string | null;
  last_actor: string;
  last_action: string;
  last_summary: string;
  target_view?: "builtin" | "scripts";
  navigate_requested: boolean;
  config: WorkbenchConfig;
  last_backtest: BacktestResult | null;
  last_builtin_backtest?: BacktestResult | null;
  last_script_backtest?: BacktestResult | null;
  last_horizons: HorizonMatrixResult | null;
  last_script_horizons?: HorizonMatrixResult | null;
  last_factor_audit?: FactorAuditResult | null;
  last_causality?: CausalityCheckResult | null;
  compare_runs: { label: string; payload: BacktestRequestPayload }[];
  last_compare: BacktestCompareResult | null;
  last_script_compare?: BacktestCompareResult | null;
  actions: WorkbenchActionRecord[];
  portfolios: StrategyPortfolio[];
};
