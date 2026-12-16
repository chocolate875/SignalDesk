import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  BarChart3,
  BookmarkPlus,
  Bot,
  Calendar,
  CandlestickChart as CandleIcon,
  Check,
  ChevronDown,
  ChevronUp,
  Code2,
  Copy,
  GitCompareArrows,
  Grid2x2,
  History,
  Layers,
  ListFilter,
  Loader2,
  Play,
  Plus,
  Search,
  ShieldCheck,
  SlidersHorizontal,
  Terminal,
  Trash2,
  TrendingUp,
  X,
} from "lucide-react";
import { BacktestChart } from "./BacktestChart";
import ExperimentLedgerView from "./ExperimentLedgerView";
import FactorAuditView from "./FactorAuditView";
import { HorizonMatrixView } from "./HorizonMatrixView";
import PythonScriptPanel from "./PythonScriptPanel";
import { SignalReplayChart } from "./SignalReplayChart";
import WeightStackChart from "./WeightStackChart";
import type {
  BacktestCatalog,
  BacktestCompareResult,
  BacktestOverlayOptions,
  BacktestRequestPayload,
  BacktestResult,
  BacktestWorkbenchState,
  BenchmarkId,
  CausalityCheckResult,
  ExperimentRecord,
  FactorAuditResult,
  FeeModelId,
  HorizonMatrixResult,
  HorizonWindowMode,
  RebalanceFreq,
  ShareRoundingMode,
  SlippageMode,
  Stock,
  StrategyId,
  StrategyMeta,
  StrategyPortfolio,
  StrategyPortfolioItem,
  WatchlistGroup,
  WeightMode,
  WorkbenchActionRecord,
  WorkbenchMeta,
  WorkbenchTabId,
} from "./types";

type ApiFn = <T = Record<string, unknown>>(
  path: string,
  init?: RequestInit & { timeoutMs?: number },
) => Promise<T>;

type Props = {
  api: ApiFn;
  stocks: Stock[];
  watchlistGroups: WatchlistGroup[];
  selectedSymbol: string;
  workbenchMeta?: WorkbenchMeta | null;
  theme: string;
  reverse: boolean;
  isMobile: boolean;
  onJumpMonitor?: (symbol: string) => void;
};

const WORKBENCH_ACTION_LABELS: Record<string, string> = {
  configure: "参数配置",
  run_backtest: "单次回测",
  run_horizons: "多起点回测",
  add_to_compare: "多方案 PK",
  clear_compare: "清空 PK",
  switch_tab: "切换视图",
  save_portfolio: "保存组合",
  load_portfolio: "加载组合",
  list_scripts: "脚本列表",
  run_python_script: "Python 策略",
  check_causality: "未来函数体检",
  run_factor_audit: "因子体检",
  compare_experiments: "实验 PK",
};

const SPLIT_STATUS_LABELS: Record<string, string> = {
  consistent: "近期延续稳健",
  improving: "近期表现增强",
  softening: "近期有所转弱",
  degraded: "近期明显转弱",
  neutral: "近期平稳观察",
  insufficient: "区间偏短 · 暂不拆段",
};

const COMPARE_PALETTE = ["#2563eb", "#059669", "#d97706", "#7c3aed"];

const WEIGHT_MODE_LABELS: Record<WeightMode, string> = {
  equal: "等权分配",
  custom: "自定义配权",
  inv_vol: "波动率倒数",
};

const REBALANCE_LABELS: Record<RebalanceFreq, string> = {
  none: "不再平衡",
  monthly: "月度再平衡",
  quarterly: "季度再平衡",
};

const STRATEGY_SHORT_NAMES: Record<string, string> = {
  wave_pullback: "波浪回踩",
  level_band: "点位区间",
  wave_breakout: "波浪突破",
  fusion_score: "融合评分",
  ma200_trend: "年线防守",
  rsi_bb_pullback: "RSI低吸",
  cross_section_rotation: "多股轮动",
  buy_and_hold: "买入持有",
  macd_cross: "MACD交叉",
  donchian_20_10: "唐奇安突破",
  python_script: "Python脚本",
};

function shortTicker(sym: string): string {
  return sym.replace(/\.US$/i, "");
}

function shortStrategyIdName(id: string | null | undefined, fallback?: string): string {
  if (!id) return fallback || "";
  return STRATEGY_SHORT_NAMES[id] ?? fallback ?? id;
}

function shortBenchmarkName(label: string): string {
  return label.replace(/（[^）]*）|\([^)]*\)/g, "").trim() || label;
}

function fmtClockTime(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString("zh-CN", { hour12: false });
  } catch {
    return "";
  }
}

type DatePresetId = "6m" | "1y" | "2y" | "3y" | "ytd" | "all" | "custom";
type StrategyFilterId = "all" | "trend" | "levels" | "classic";
type StageTabId = WorkbenchTabId;

type UniverseCandidate = {
  symbol: string;
  name: string;
  marketLabel: string;
  tag: string;
  isHeld: boolean;
  isFav: boolean;
  isEtf: boolean;
  groups: string[];
};

const DEFAULT_OVERLAYS: BacktestOverlayOptions = {
  residual_mom_positive: false,
  avoid_fip_jump: false,
  avoid_max5_lottery: false,
  avoid_tug_of_war: false,
  vol_target_sizing: false,
  atr_trailing_stop: false,
  macro_headwind_defense: false,
};

const PARAM_LABELS: Record<
  string,
  { label: string; min: number; max: number; step: number; suffix?: string }
> = {
  channel_buy_pct: { label: "通道低吸分位上限", min: 10, max: 70, step: 5, suffix: "%" },
  channel_sell_pct: { label: "通道止盈分位阈值", min: 70, max: 120, step: 5, suffix: "%" },
  atr_stop_mult: { label: "移动止损 ATR 倍数", min: 1.5, max: 6.0, step: 0.25, suffix: "×" },
  min_entry_rr: { label: "买点最低盈亏比", min: 0.5, max: 3.5, step: 0.1, suffix: ":1" },
  buy_score: { label: "买入融合分阈值", min: 45, max: 85, step: 1, suffix: "分" },
  sell_score: { label: "卖出融合分阈值", min: 15, max: 45, step: 1, suffix: "分" },
  rsi_buy: { label: "超跌买入 RSI 上限", min: 18, max: 55, step: 1 },
  rsi_sell: { label: "反弹止盈 RSI 下限", min: 55, max: 85, step: 1 },
  max_hold_days: { label: "最长持仓交易日", min: 5, max: 60, step: 5, suffix: "天" },
  entry_window: { label: "突破回看窗口", min: 10, max: 60, step: 5, suffix: "日" },
  exit_window: { label: "离场回看窗口", min: 5, max: 30, step: 5, suffix: "日" },
  top_n: { label: "每期精选持有数量", min: 1, max: 8, step: 1, suffix: "只" },
  rebalance_days: { label: "轮动调仓周期", min: 5, max: 63, step: 1, suffix: "交易日" },
};

const POPULAR_ETFS: { symbol: string; name: string; tag: string }[] = [
  { symbol: "SPY.US", name: "标普500 ETF", tag: "宽基ETF" },
  { symbol: "QQQ.US", name: "纳指100 ETF", tag: "宽基ETF" },
  { symbol: "IWM.US", name: "罗素2000 ETF", tag: "宽基ETF" },
  { symbol: "RSP.US", name: "标普等权 ETF", tag: "宽基ETF" },
  { symbol: "SOXX.US", name: "半导体行业 ETF", tag: "行业ETF" },
  { symbol: "XLK.US", name: "科技板块 ETF", tag: "行业ETF" },
  { symbol: "XLF.US", name: "金融板块 ETF", tag: "行业ETF" },
  { symbol: "XLV.US", name: "医疗板块 ETF", tag: "行业ETF" },
  { symbol: "XLE.US", name: "能源板块 ETF", tag: "行业ETF" },
  { symbol: "XLY.US", name: "可选消费 ETF", tag: "行业ETF" },
  { symbol: "XLU.US", name: "公用事业 ETF", tag: "行业ETF" },
  { symbol: "GLD.US", name: "黄金 ETF", tag: "商品ETF" },
  { symbol: "TLT.US", name: "20年+美债 ETF", tag: "债券ETF" },
  { symbol: "IEF.US", name: "7-10年美债 ETF", tag: "债券ETF" },
  { symbol: "HYG.US", name: "高收益债 ETF", tag: "债券ETF" },
  { symbol: "IBIT.US", name: "比特币现货 ETF", tag: "加密ETF" },
];

const DATE_PRESETS: { id: Exclude<DatePresetId, "custom">; label: string }[] = [
  { id: "6m", label: "近6月" },
  { id: "1y", label: "近1年" },
  { id: "2y", label: "近2年" },
  { id: "3y", label: "近3年" },
  { id: "ytd", label: "今年" },
  { id: "all", label: "全部" },
];

const TREND_STRATEGY_IDS = new Set<StrategyId>([
  "wave_pullback",
  "wave_breakout",
  "ma200_trend",
  "cross_section_rotation",
]);
const LEVEL_STRATEGY_IDS = new Set<StrategyId>([
  "level_band",
  "fusion_score",
  "rsi_bb_pullback",
]);

function fmtPct(v: number | null | undefined, digits = 1, signed = true): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const prefix = signed && v > 0 ? "+" : "";
  return `${prefix}${v.toFixed(digits)}%`;
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return v.toFixed(digits);
}

function toneClass(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v) || Math.abs(v) < 1e-6) return "";
  return v > 0 ? "quote-up" : "quote-down";
}

function marketLabelFor(sym: string): string {
  if (sym.endsWith(".HK")) return "港股";
  if (sym.endsWith(".SH") || sym.endsWith(".SZ")) return "A股";
  return "美股";
}

function normalizeTickerInput(raw: string): string {
  const s = raw.trim().toUpperCase();
  if (!s) return "";
  if (/\.(US|SH|SZ)$/.test(s)) return s;
  const hkMatch = s.match(/^(\d{1,5})\.HK$/);
  if (hkMatch) return `${hkMatch[1].padStart(5, "0")}.HK`;
  if (/^\d{1,5}$/.test(s)) return `${s.padStart(5, "0")}.HK`;
  if (/^\d{6}$/.test(s)) {
    return s.startsWith("6") || s.startsWith("9") ? `${s}.SH` : `${s}.SZ`;
  }
  return `${s}.US`;
}

function parseIsoDate(iso: string): Date | null {
  const m = iso.match(/^(\d{4})-(\d{2})-(\d{2})$/);
  if (!m) return null;
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  return Number.isNaN(d.getTime()) ? null : d;
}

function formatUtcIso(d: Date): string {
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, "0");
  const day = String(d.getUTCDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function computePresetDates(
  preset: Exclude<DatePresetId, "custom">,
  anchorEndIso: string,
  minAvailIso?: string | null,
): { start: string; end: string } {
  if (preset === "all") return { start: "", end: "" };
  const anchor = parseIsoDate(anchorEndIso) ?? new Date();
  const end = formatUtcIso(anchor);
  const startDt = new Date(anchor.getTime());
  if (preset === "6m") {
    startDt.setUTCMonth(startDt.getUTCMonth() - 6);
  } else if (preset === "1y") {
    startDt.setUTCFullYear(startDt.getUTCFullYear() - 1);
  } else if (preset === "2y") {
    startDt.setUTCFullYear(startDt.getUTCFullYear() - 2);
  } else if (preset === "3y") {
    startDt.setUTCFullYear(startDt.getUTCFullYear() - 3);
  } else if (preset === "ytd") {
    startDt.setUTCMonth(0, 1);
  }
  let start = formatUtcIso(startDt);
  if (minAvailIso && start < minAvailIso) {
    start = minAvailIso;
  }
  return { start, end };
}

function shortStrategyTitle(meta: StrategyMeta): string {
  return meta.name
    .replace("经典对照 · ", "")
    .replace("一直拿着不动 · ", "买入持有 · ");
}

function strategyCardBadges(meta: StrategyMeta): string[] {
  return meta.badges.slice(0, 3);
}

function strategyCardStyle(meta: StrategyMeta): string {
  return meta.style;
}

export function StrategyLab({
  api,
  stocks,
  watchlistGroups,
  selectedSymbol,
  workbenchMeta,
  theme,
  reverse,
  isMobile,
  onJumpMonitor,
}: Props) {
  const [catalog, setCatalog] = useState<BacktestCatalog | null>(null);
  const [portfolios, setPortfolios] = useState<StrategyPortfolio[]>([]);
  const [activePortfolioId, setActivePortfolioId] = useState<string | null>(null);

  const [strategyMode, setStrategyMode] = useState<"builtin" | "python">("builtin");
  const [strategyId, setStrategyId] = useState<StrategyId>("wave_pullback");
  const [strategyFilter, setStrategyFilter] = useState<StrategyFilterId>("all");
  const [strategyParams, setStrategyParams] = useState<Record<string, number | boolean | string>>({});
  const [items, setItems] = useState<StrategyPortfolioItem[]>(() => {
    const initialSym = selectedSymbol || stocks[0]?.symbol || "NVDA.US";
    return [{ symbol: initialSym, weight: 1.0, strategy_id: null }];
  });
  const [weightMode, setWeightMode] = useState<WeightMode>("equal");
  const [rebalance, setRebalance] = useState<RebalanceFreq>("none");
  const [benchmark, setBenchmark] = useState<BenchmarkId>("SPY.US");
  const [costBps, setCostBps] = useState<number>(10);
  const [initialCapital, setInitialCapital] = useState<number>(100000);
  const [feeModel, setFeeModel] = useState<FeeModelId>("fixed_bps");
  const [shareRounding, setShareRounding] = useState<ShareRoundingMode>("fractional");
  const [slippageMode, setSlippageMode] = useState<SlippageMode>("none");
  const [slippageBps, setSlippageBps] = useState<number>(0);
  const [useDtb3Rf, setUseDtb3Rf] = useState<boolean>(false);
  const [cashInterest, setCashInterest] = useState<boolean>(false);
  const [overlays, setOverlays] = useState<BacktestOverlayOptions>(DEFAULT_OVERLAYS);
  const [computeRobustness, setComputeRobustness] = useState<boolean>(false);
  const [perStockStrategy, setPerStockStrategy] = useState<boolean>(false);

  // bt-2.0.0 自由 Python 策略与实验账本状态
  const [pyFilename, setPyFilename] = useState<string>("dual_momentum_rotation.py");
  const [pyCode, setPyCode] = useState<string>("");
  const [pyHypothesis, setPyHypothesis] = useState<string>("");
  const [pyCausality, setPyCausality] = useState<CausalityCheckResult | null>(null);
  const [checkingCausality, setCheckingCausality] = useState<boolean>(false);
  const [expRefreshToken, setExpRefreshToken] = useState<number>(0);
  const [factorAuditCache, setFactorAuditCache] = useState<FactorAuditResult | null>(null);
  const [externalFactorSync, setExternalFactorSync] = useState<{
    revision: number;
    result: FactorAuditResult | null;
  }>({ revision: 0, result: null });

  // 时间区间选择（快速档位 + 自定义起止日期）
  const [datePreset, setDatePreset] = useState<DatePresetId>("all");
  const [startDate, setStartDate] = useState<string>("");
  const [endDate, setEndDate] = useState<string>("");

  // 标的智能搜索与自选浏览器
  const [symbolQuery, setSymbolQuery] = useState("");
  const [searchFocused, setSearchFocused] = useState(false);
  const [activeSuggestIdx, setActiveSuggestIdx] = useState(0);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [pickerFilter, setPickerFilter] = useState<string>("all");

  // 已保存组合抽屉/弹层
  const [saveModalOpen, setSaveModalOpen] = useState(false);
  const [saveName, setSaveName] = useState("");
  const [saveDesc, setSaveDesc] = useState("");
  const [savingPortfolio, setSavingPortfolio] = useState(false);

  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [result, setResult] = useState<BacktestResult | null>(null);
  const [replaySymbol, setReplaySymbol] = useState<string>("");

  // 右侧分析主视图分页（TradingView Strategy Tester 风格）
  const [stageTab, setStageTab] = useState<StageTabId>("curve");
  const [curveSubMode, setCurveSubMode] = useState<"equity" | "drawdown">("equity");
  const [showMa, setShowMa] = useState(true);
  const [showChannel, setShowChannel] = useState(true);
  const [showLevels, setShowLevels] = useState(false);
  const [proTab, setProTab] = useState<"metrics" | "monthly" | "overlays" | "trades">("metrics");

  const [pkRuns, setPkRuns] = useState<{ label: string; payload: BacktestRequestPayload }[]>([]);
  const [compareResult, setCompareResult] = useState<BacktestCompareResult | null>(null);
  const [comparing, setComparing] = useState(false);
  const [lastRunSig, setLastRunSig] = useState<string>("");
  const [recipeExpanded, setRecipeExpanded] = useState(false);

  // 本机 Agent 操控工作台联动状态与操作时间线
  const [agentActions, setAgentActions] = useState<WorkbenchActionRecord[]>([]);
  const [agentBarExpanded, setAgentBarExpanded] = useState(false);
  const [agentApiOpen, setAgentApiOpen] = useState(false);
  const [agentCopied, setAgentCopied] = useState<"" | "url" | "python" | "curl">("");
  const [externalHorizonSync, setExternalHorizonSync] = useState<{
    revision: number;
    matrix: HorizonMatrixResult | null;
    months: number;
    mode: HorizonWindowMode;
  }>({ revision: 0, matrix: null, months: 12, mode: "rolling" });

  const initialAutoRan = useRef(false);
  const lastAppliedWorkbenchRevRef = useRef(0);
  const reqIdRef = useRef(0);
  const searchBoxRef = useRef<HTMLDivElement | null>(null);

  // 点击外部关闭搜索联想下拉
  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target as Node)) {
        setSearchFocused(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  // 合并用户持仓/自选与热门大类/行业 ETF 为统一可检索标的库
  const universe = useMemo<UniverseCandidate[]>(() => {
    const map = new Map<string, UniverseCandidate>();
    for (const s of stocks) {
      const isHeld = !s.watch_only;
      const isFav = Boolean(s.favorite);
      const isEtf = Boolean(s.instrument?.is_fund);
      map.set(s.symbol, {
        symbol: s.symbol,
        name: s.name || s.symbol,
        marketLabel: marketLabelFor(s.symbol),
        tag: isHeld ? "持仓" : isFav ? "★收藏" : isEtf ? "ETF" : "自选",
        isHeld,
        isFav,
        isEtf,
        groups: s.watchlist_groups ?? [],
      });
    }
    for (const etf of POPULAR_ETFS) {
      if (!map.has(etf.symbol)) {
        map.set(etf.symbol, {
          symbol: etf.symbol,
          name: etf.name,
          marketLabel: "美股",
          tag: etf.tag,
          isHeld: false,
          isFav: false,
          isEtf: true,
          groups: [],
        });
      }
    }
    return Array.from(map.values());
  }, [stocks]);

  const stockNameMap = useMemo(() => {
    const m = new Map<string, string>();
    for (const c of universe) {
      m.set(c.symbol, c.name);
    }
    return m;
  }, [universe]);

  const selectedSet = useMemo(() => new Set(items.map((it) => it.symbol)), [items]);

  const filteredSuggestions = useMemo(() => {
    const q = symbolQuery.trim().toLowerCase();
    const list = q
      ? universe.filter((c) => {
          const bare = c.symbol.replace(/\.(US|HK|SH|SZ)$/i, "").toLowerCase();
          return (
            c.symbol.toLowerCase().includes(q) ||
            bare.includes(q) ||
            c.name.toLowerCase().includes(q) ||
            c.tag.toLowerCase().includes(q)
          );
        })
      : universe;
    return list.slice(0, 10);
  }, [symbolQuery, universe]);

  const pickerCandidates = useMemo(() => {
    if (pickerFilter === "all") return universe;
    if (pickerFilter === "held") return universe.filter((c) => c.isHeld);
    if (pickerFilter === "fav") return universe.filter((c) => c.isFav);
    if (pickerFilter === "etf") return universe.filter((c) => c.isEtf);
    const groupObj = watchlistGroups.find(
      (g) => String(g.id) === pickerFilter || g.name === pickerFilter,
    );
    if (groupObj) {
      const gSet = new Set(groupObj.symbols);
      return universe.filter((c) => gSet.has(c.symbol) || c.groups.includes(groupObj.name));
    }
    return universe;
  }, [pickerFilter, universe, watchlistGroups]);

  const visibleStrategies = useMemo(() => {
    const all = catalog?.strategies ?? [];
    if (strategyFilter === "all") return all;
    if (strategyFilter === "trend") return all.filter((s) => TREND_STRATEGY_IDS.has(s.id));
    if (strategyFilter === "levels") return all.filter((s) => LEVEL_STRATEGY_IDS.has(s.id));
    return all.filter((s) => s.category !== "featured");
  }, [catalog, strategyFilter]);

  const activeStrategy: StrategyMeta | undefined = useMemo(
    () => (catalog?.strategies ?? []).find((s) => s.id === strategyId),
    [catalog, strategyId],
  );

  const activePortfolio: StrategyPortfolio | null = useMemo(
    () => portfolios.find((p) => p.id === activePortfolioId) ?? null,
    [activePortfolioId, portfolios],
  );

  // 加载策略目录与已保存组合
  useEffect(() => {
    let active = true;
    Promise.all([
      api<BacktestCatalog>("/backtest/strategies"),
      api<{ portfolios: StrategyPortfolio[] }>("/strategy-portfolios"),
    ])
      .then(([cat, pf]) => {
        if (!active) return;
        setCatalog(cat);
        setPortfolios(pf.portfolios ?? []);
        const firstMeta = cat.strategies.find((s) => s.id === "wave_pullback");
        if (firstMeta) {
          setStrategyParams((prev) =>
            Object.keys(prev).length > 0 ? prev : { ...firstMeta.default_params },
          );
        }
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "加载策略目录失败");
      });
    return () => {
      active = false;
    };
  }, [api]);

  const dateInvalid = Boolean(startDate && endDate && startDate >= endDate);

  const buildPayload = useCallback(
    (overrides?: {
      replay?: string;
      start_date?: string | null;
      end_date?: string | null;
      items?: StrategyPortfolioItem[];
    }): BacktestRequestPayload => {
      const targetItems = overrides?.items ?? items;
      const targetReplay = overrides?.replay || replaySymbol || targetItems[0]?.symbol || null;
      const effStart =
        overrides && "start_date" in overrides ? overrides.start_date : startDate || null;
      const effEnd = overrides && "end_date" in overrides ? overrides.end_date : endDate || null;
      const effSids = new Set(
        targetItems.map((it) => (perStockStrategy && it.strategy_id ? it.strategy_id : strategyId)),
      );
      const isMixed = effSids.size > 1;
      const singleEffSid = effSids.size === 1 ? Array.from(effSids)[0] : strategyId;
      const singleEffMeta = (catalog?.strategies ?? []).find((s) => s.id === singleEffSid);
      const resolvedName =
        activePortfolio?.name ||
        (isMixed
          ? `分股策略组合（${targetItems.length}只）`
          : singleEffMeta?.name ??
            activeStrategy?.name ??
            (targetItems.length === 1 ? `${targetItems[0].symbol} 回测` : `模拟组合（${targetItems.length}只）`));
      return {
        name: resolvedName,
        strategy_id: strategyId,
        items: targetItems.map((it) => ({
          symbol: it.symbol,
          weight: it.weight,
          strategy_id: perStockStrategy ? it.strategy_id : null,
          effective_start_date: it.effective_start_date ?? null,
          effective_end_date: it.effective_end_date ?? null,
        })),
        weight_mode: weightMode,
        rebalance,
        cost_bps: costBps,
        benchmark,
        start_date: effStart || null,
        end_date: effEnd || null,
        strategy_params: strategyParams,
        overlays,
        include_replay_symbol: targetReplay,
        compute_marginal_overlays: true,
        compute_robustness: computeRobustness,
        initial_capital: initialCapital,
        fee_model: feeModel,
        share_rounding: shareRounding,
        slippage_mode: slippageMode,
        slippage_bps: slippageBps,
        use_dtb3_rf: useDtb3Rf,
        cash_interest: cashInterest,
      };
    },
    [
      activePortfolio,
      activeStrategy,
      benchmark,
      cashInterest,
      catalog,
      computeRobustness,
      costBps,
      endDate,
      feeModel,
      initialCapital,
      items,
      overlays,
      perStockStrategy,
      rebalance,
      replaySymbol,
      shareRounding,
      slippageBps,
      slippageMode,
      startDate,
      strategyId,
      strategyParams,
      useDtb3Rf,
      weightMode,
    ],
  );

  const serializeConfigSig = useCallback(
    (overrideDates?: { start: string; end: string }) =>
      JSON.stringify({
        strategyId,
        items: items.map((it) => ({
          symbol: it.symbol,
          weight: it.weight,
          strategy_id: perStockStrategy ? it.strategy_id : null,
        })),
        weightMode,
        rebalance,
        benchmark,
        costBps,
        startDate: overrideDates ? overrideDates.start : startDate,
        endDate: overrideDates ? overrideDates.end : endDate,
        strategyParams,
        overlays,
        computeRobustness,
      }),
    [
      benchmark,
      computeRobustness,
      costBps,
      endDate,
      items,
      overlays,
      perStockStrategy,
      rebalance,
      startDate,
      strategyId,
      strategyParams,
      weightMode,
    ],
  );

  const currentConfigSig = useMemo(() => serializeConfigSig(), [serializeConfigSig]);
  const configDirty = Boolean(result && lastRunSig && lastRunSig !== currentConfigSig);

  const executeBacktest = useCallback(
    async (customPayload?: BacktestRequestPayload, sigOverride?: string) => {
      const payload = customPayload ?? buildPayload();
      if (!payload.items.length) {
        setError("请至少选择 1 只标的后再运行回测");
        return;
      }
      if (payload.start_date && payload.end_date && payload.start_date >= payload.end_date) {
        setError("回测开始日期必须早于结束日期");
        return;
      }
      const myReqId = ++reqIdRef.current;
      const runSig = sigOverride ?? currentConfigSig;
      setRunning(true);
      setError("");
      setNotice("");
      try {
        const res = await api<BacktestResult>("/backtest", {
          method: "POST",
          body: JSON.stringify(payload),
          timeoutMs: 45000,
        });
        if (myReqId !== reqIdRef.current) return;
        if (!res.available) {
          setError(res.reason || "历史日线数据不足，暂无法完成回测");
          return;
        }
        setResult(res);
        setLastRunSig(runSig);
        if (res.replay?.symbol) {
          setReplaySymbol(res.replay.symbol);
        }
        if (stageTab === "compare") {
          setStageTab("curve");
        }
      } catch (err) {
        if (myReqId !== reqIdRef.current) return;
        setError(err instanceof Error ? err.message : "回测请求失败，请重试");
      } finally {
        if (myReqId === reqIdRef.current) {
          setRunning(false);
        }
      }
    },
    [api, buildPayload, currentConfigSig, stageTab],
  );

  // 监听本机 Agent 通过 /api/backtest/workbench/action 推送的状态变更，实时同步到页面
  const syncFromWorkbench = useCallback(async () => {
    try {
      const state = await api<BacktestWorkbenchState>("/backtest/workbench", {
        timeoutMs: 15000,
      });
      if (!state || state.revision < lastAppliedWorkbenchRevRef.current) return;
      lastAppliedWorkbenchRevRef.current = state.revision;
      const cfg = state.config;
      const hydratedItems =
        Array.isArray(cfg.items) && cfg.items.length > 0 ? cfg.items : items;
      const hasPerStock = hydratedItems.some((it) => Boolean(it.strategy_id));
      const nextStart = cfg.start_date ?? "";
      const nextEnd = cfg.end_date ?? "";
      const nextOverlays: BacktestOverlayOptions = {
        ...DEFAULT_OVERLAYS,
        ...(cfg.overlays ?? {}),
      };
      const nextParams = { ...(cfg.strategy_params ?? {}) };

      setItems(hydratedItems);
      setPerStockStrategy(hasPerStock);
      setStrategyId(cfg.strategy_id);
      setStrategyParams(nextParams);
      setOverlays(nextOverlays);
      setWeightMode(cfg.weight_mode);
      setRebalance(cfg.rebalance);
      setCostBps(cfg.cost_bps);
      if (cfg.initial_capital != null) setInitialCapital(cfg.initial_capital);
      if (cfg.fee_model) setFeeModel(cfg.fee_model);
      if (cfg.share_rounding) setShareRounding(cfg.share_rounding);
      if (cfg.slippage_mode) setSlippageMode(cfg.slippage_mode);
      if (cfg.slippage_bps != null) setSlippageBps(cfg.slippage_bps);
      if (cfg.use_dtb3_rf != null) setUseDtb3Rf(Boolean(cfg.use_dtb3_rf));
      if (cfg.cash_interest != null) setCashInterest(Boolean(cfg.cash_interest));
      if (cfg.script_file) setPyFilename(cfg.script_file);
      if (cfg.script_code) setPyCode(cfg.script_code);
      if (state.last_backtest?.mode === "python_script") setStrategyMode("python");
      if (state.last_causality) setPyCausality(state.last_causality);
      if (state.last_factor_audit) {
        setExternalFactorSync({ revision: state.revision, result: state.last_factor_audit });
      }
      setExpRefreshToken((v) => v + 1);
      setBenchmark(cfg.benchmark);
      setStartDate(nextStart);
      setEndDate(nextEnd);
      setDatePreset(nextStart || nextEnd ? "custom" : "all");
      setComputeRobustness(Boolean(cfg.compute_robustness));
      setActivePortfolioId(cfg.portfolio_id ?? null);
      setReplaySymbol(cfg.include_replay_symbol ?? hydratedItems[0]?.symbol ?? "");
      if (Array.isArray(state.portfolios)) {
        setPortfolios(state.portfolios);
      }
      setAgentActions(Array.isArray(state.actions) ? state.actions : []);
      setPkRuns(Array.isArray(state.compare_runs) ? state.compare_runs : []);
      setCompareResult(state.last_compare ?? null);
      if (state.last_backtest) {
        setResult(state.last_backtest);
        setLastRunSig(
          JSON.stringify({
            strategyId: cfg.strategy_id,
            items: hydratedItems.map((it) => ({
              symbol: it.symbol,
              weight: it.weight,
              strategy_id: hasPerStock ? it.strategy_id : null,
            })),
            weightMode: cfg.weight_mode,
            rebalance: cfg.rebalance,
            benchmark: cfg.benchmark,
            costBps: cfg.cost_bps,
            startDate: nextStart,
            endDate: nextEnd,
            strategyParams: nextParams,
            overlays: nextOverlays,
            computeRobustness: Boolean(cfg.compute_robustness),
          }),
        );
      }
      if (state.last_horizons) {
        setExternalHorizonSync({
          revision: state.revision,
          matrix: state.last_horizons,
          months: cfg.horizon_months ?? state.last_horizons.horizon_months ?? 12,
          mode: cfg.horizon_window_mode ?? state.last_horizons.window_mode ?? "rolling",
        });
      }
      if (cfg.active_tab) {
        setStageTab(cfg.active_tab);
      }
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "同步 Agent 工作台状态失败");
    }
  }, [api, items]);

  useEffect(() => {
    const rev = Number(workbenchMeta?.revision ?? 0);
    if (rev <= 0 || rev <= lastAppliedWorkbenchRevRef.current) return;
    initialAutoRan.current = true;
    void syncFromWorkbench();
  }, [syncFromWorkbench, workbenchMeta?.revision]);

  const handleClearAgentLog = useCallback(async () => {
    try {
      await api("/backtest/workbench/clear-log", { method: "POST" });
      setAgentActions([]);
      setAgentBarExpanded(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "清空操作记录失败");
    }
  }, [api]);

  const copyAgentSnippet = useCallback(async (kind: "url" | "python" | "curl") => {
    const base = typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:8765";
    const text =
      kind === "url"
        ? `${base}/api/backtest/workbench/action`
        : kind === "python"
          ? [
              "import httpx",
              `c = httpx.Client(base_url="${base}", timeout=60, trust_env=False)`,
              'c.get("/api/bootstrap").raise_for_status()',
              'r = c.post("/api/backtest/workbench/action", json={',
              '    "action": "run_backtest",',
              '    "actor": "Agent",',
              '    "note": "回测 NVDA 波浪回踩并展示 K 线复盘",',
              '    "symbols": ["NVDA.US"],',
              '    "strategy_id": "wave_pullback",',
              '    "active_tab": "replay",',
              "})",
              "print(r.json()['action_record'])",
            ].join("\n")
          : [
              `curl -s --noproxy 127.0.0.1 -c sd.cookie "${base}/api/bootstrap" > /dev/null`,
              `curl -s --noproxy 127.0.0.1 -b sd.cookie -X POST "${base}/api/backtest/workbench/action" \\`,
              '  -H "Content-Type: application/json" \\',
              `  -d '{"action":"run_horizons","actor":"Agent","symbols":["NVDA.US","MSFT.US"],"strategy_id":"wave_pullback","horizon_months":12,"horizon_window_mode":"rolling"}'`,
            ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setAgentCopied(kind);
      window.setTimeout(() => setAgentCopied((cur) => (cur === kind ? "" : cur)), 2000);
    } catch {
      setNotice("复制失败，请手动选中文本复制");
    }
  }, []);

  // 首次进入策略页自动以默认策略 + 当前标的跑一次，避免空白屏
  useEffect(() => {
    if (!catalog || initialAutoRan.current || !items.length) return;
    if ((workbenchMeta?.revision ?? 0) > 0) {
      initialAutoRan.current = true;
      return;
    }
    initialAutoRan.current = true;
    void executeBacktest();
  }, [catalog, executeBacktest, items.length, workbenchMeta?.revision]);

  // Ctrl+Enter / Cmd+Enter 快捷运行回测
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !running && !dateInvalid && items.length) {
        e.preventDefault();
        void executeBacktest();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [dateInvalid, executeBacktest, items.length, running]);

  const handleRunPythonScript = useCallback(async () => {
    if (!pyCode.trim()) return;
    setRunning(true);
    setError("");
    setNotice("");
    try {
      const res = await api<BacktestResult>("/backtest/run-python", {
        method: "POST",
        body: JSON.stringify({
          script_file: pyFilename.trim() || null,
          script_code: pyCode,
          name: "",
          hypothesis: pyHypothesis.trim(),
          actor: "用户",
          symbols: items.map((it) => it.symbol),
          benchmark,
          start_date: startDate || null,
          end_date: endDate || null,
          initial_capital: initialCapital,
          fee_model: feeModel,
          cost_bps: costBps,
          share_rounding: shareRounding,
          slippage_mode: slippageMode,
          slippage_bps: slippageBps,
          use_dtb3_rf: useDtb3Rf,
          cash_interest: cashInterest,
          check_causality: true,
          save_experiment: true,
        }),
        timeoutMs: 60000,
      });
      if (!res.available) {
        setError(res.reason || "Python 策略运行未完成");
        return;
      }
      setResult(res);
      setPyCausality(res.causality_check ?? null);
      setExpRefreshToken((v) => v + 1);
      setStageTab("curve");
      setNotice(
        res.causality_check?.passed === false
          ? "Python 策略已完成，但检测到未来函数警告，请查看红框详情！"
          : `已完成 Python 策略回测并自动记入实验账本（零未来函数体检通过）`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "运行 Python 策略失败");
    } finally {
      setRunning(false);
    }
  }, [
    api,
    benchmark,
    cashInterest,
    costBps,
    endDate,
    feeModel,
    initialCapital,
    items,
    pyCode,
    pyFilename,
    pyHypothesis,
    shareRounding,
    slippageBps,
    slippageMode,
    startDate,
    useDtb3Rf,
  ]);

  const handleCheckCausality = useCallback(async () => {
    if (!pyCode.trim()) return;
    setCheckingCausality(true);
    setError("");
    try {
      const res = await api<CausalityCheckResult>("/backtest/check-causality", {
        method: "POST",
        body: JSON.stringify({
          script_file: pyFilename.trim() || null,
          script_code: pyCode,
          symbols: items.map((it) => it.symbol),
          start_date: startDate || null,
          end_date: endDate || null,
        }),
        timeoutMs: 45000,
      });
      setPyCausality(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "未来函数体检失败");
    } finally {
      setCheckingCausality(false);
    }
  }, [api, endDate, items, pyCode, pyFilename, startDate]);

  const handleRollbackExperiment = useCallback((exp: ExperimentRecord) => {
    if (!exp.script_code) return;
    setStrategyMode("python");
    setPyFilename(exp.script_file || "restored_strategy.py");
    setPyCode(exp.script_code);
    setPyHypothesis(exp.hypothesis || "");
    setPyCausality(exp.causality_check ?? null);
    setNotice(`已从实验「${exp.name}」回滚代码至编辑器`);
  }, []);

  const handleSelectStrategy = (meta: StrategyMeta) => {
    setStrategyId(meta.id);
    setStrategyParams({ ...meta.default_params });
  };

  const handleJumpFromHorizon = (sym: string, winStart: string, winEnd: string) => {
    const soloItems: StrategyPortfolioItem[] = [{ symbol: sym, weight: 1.0, strategy_id: null }];
    setItems(soloItems);
    setWeightMode("equal");
    setActivePortfolioId(null);
    setStartDate(winStart);
    setEndDate(winEnd);
    setDatePreset("custom");
    setReplaySymbol(sym);
    setStageTab("replay");
    const payload = buildPayload({
      items: soloItems,
      replay: sym,
      start_date: winStart,
      end_date: winEnd,
    });
    void executeBacktest(payload);
    setNotice(`已跳转至 ${sym} ${winStart} ~ ${winEnd} 同窗 K 线买卖复盘`);
  };

  const handlePrefillDraftFromHorizon = (sym: string, effectiveDate: string) => {
    setItems((prev) => {
      const exists = prev.some((it) => it.symbol === sym);
      const base = exists ? prev : [...prev, { symbol: sym, weight: 0.2, strategy_id: null }];
      const eqW = Number((1 / base.length).toFixed(4));
      return base.map((it) => ({
        ...it,
        weight: weightMode === "equal" ? eqW : it.weight,
        effective_start_date: it.symbol === sym ? effectiveDate : it.effective_start_date ?? null,
      }));
    });
    setSaveName(`${sym.replace(/\.US$/, "")} · ${activeStrategy?.style ?? "策略"}草稿`);
    setSaveDesc(`自 ${effectiveDate} 起生效（前瞻草稿，不追认历史生效）`);
    setSaveModalOpen(true);
    setNotice(`已预填 ${sym} 组合草稿（生效日 ${effectiveDate}，需手动确认保存）`);
  };

  const handleApplyDatePreset = (preset: Exclude<DatePresetId, "custom">) => {
    const anchor = result?.available_end_date || result?.end_date || formatUtcIso(new Date());
    const { start, end } = computePresetDates(preset, anchor, result?.available_start_date);
    setDatePreset(preset);
    setStartDate(start);
    setEndDate(end);
    // 已有结果时，点击快捷时间档位即刻平滑重算（TradingView / Portfolio Visualizer 同款体验）
    if (result && items.length && !running) {
      const payload = buildPayload({ start_date: start || null, end_date: end || null });
      const sig = serializeConfigSig({ start, end });
      void executeBacktest(payload, sig);
    }
  };

  const addSymbolsBulk = (raw: string) => {
    const tokens = raw
      .split(/[\s,，;；]+/)
      .map(normalizeTickerInput)
      .filter(Boolean);
    if (!tokens.length) return;
    setItems((prev) => {
      let next = [...prev];
      let addedCount = 0;
      for (const sym of tokens) {
        if (next.some((x) => x.symbol === sym)) continue;
        if (next.length >= 20) {
          setNotice("单次组合最多支持 20 只标的");
          break;
        }
        next.push({ symbol: sym, weight: 0.1, strategy_id: null });
        addedCount += 1;
      }
      if (!addedCount) return prev;
      if (weightMode === "equal") {
        const eqW = Number((1 / next.length).toFixed(4));
        next = next.map((x) => ({ ...x, weight: eqW }));
      } else {
        const prevSum = prev.reduce((s, r) => s + r.weight, 0);
        const rem = Math.max(0.05, Number(((1 - prevSum) / addedCount).toFixed(2)));
        next = next.map((x, i) => (i >= prev.length ? { ...x, weight: rem } : x));
      }
      return next;
    });
    setSymbolQuery("");
    setActiveSuggestIdx(0);
    setSearchFocused(false);
  };

  const toggleSymbolInBasket = (sym: string) => {
    setItems((prev) => {
      const exists = prev.some((x) => x.symbol === sym);
      if (exists) {
        if (prev.length <= 1) {
          setNotice("至少需保留 1 只标的，可直接点击其他标的的「单测」一键替换");
          return prev;
        }
        const next = prev.filter((x) => x.symbol !== sym);
        if (next.length <= 1 && weightMode !== "equal") {
          setWeightMode("equal");
        }
        if (weightMode === "equal") {
          const eqW = Number((1 / next.length).toFixed(4));
          return next.map((x) => ({ ...x, weight: eqW }));
        }
        return next;
      }
      if (prev.length >= 20) {
        setNotice("单次组合最多支持 20 只标的");
        return prev;
      }
      const next = [...prev, { symbol: sym, weight: 0.1, strategy_id: null }];
      if (weightMode === "equal") {
        const eqW = Number((1 / next.length).toFixed(4));
        return next.map((x) => ({ ...x, weight: eqW }));
      }
      const prevSum = prev.reduce((s, r) => s + r.weight, 0);
      const rem = Math.max(0.05, Number((1 - prevSum).toFixed(2)));
      next[next.length - 1] = { ...next[next.length - 1], weight: rem };
      return next;
    });
  };

  const focusSingleSymbol = (sym: string) => {
    setItems([{ symbol: sym, weight: 1.0, strategy_id: null }]);
    setWeightMode("equal");
    setActivePortfolioId(null);
    setSymbolQuery("");
    setSearchFocused(false);
    setNotice(`已切换为单股回测：${sym}`);
  };

  const applySymbolPreset = (
    syms: string[],
    label: string,
    opts?: {
      weights?: number[];
      weightMode?: WeightMode;
      rebalance?: RebalanceFreq;
    },
  ) => {
    const unique = Array.from(new Set(syms)).slice(0, 12);
    if (!unique.length) {
      setNotice(`「${label}」中暂无可用标的`);
      return;
    }
    const eqW = Number((1 / unique.length).toFixed(4));
    setItems(
      unique.map((s, idx) => ({
        symbol: s,
        weight: opts?.weights?.[idx] ?? eqW,
        strategy_id: null,
      })),
    );
    if (opts?.weightMode) setWeightMode(opts.weightMode);
    else setWeightMode("equal");
    if (opts?.rebalance) setRebalance(opts.rebalance);
    setActivePortfolioId(null);
    setNotice(`已载入「${label}」（${unique.length} 只标的）`);
  };

  const normalizeWeightsTo100 = () => {
    setItems((prev) => {
      const sum = prev.reduce((s, r) => s + (Number.isFinite(r.weight) && r.weight > 0 ? r.weight : 0), 0);
      if (sum <= 0) {
        const eq = Number((1 / Math.max(1, prev.length)).toFixed(4));
        return prev.map((r) => ({ ...r, weight: eq }));
      }
      return prev.map((r) => ({ ...r, weight: Number((r.weight / sum).toFixed(4)) }));
    });
  };

  const handleSavePortfolio = async () => {
    if (!saveName.trim() || !items.length) return;
    setSavingPortfolio(true);
    setError("");
    try {
      const body = {
        id: activePortfolioId ?? "",
        name: saveName.trim(),
        description: saveDesc.trim(),
        default_strategy_id: strategyId,
        weight_mode: weightMode,
        rebalance,
        start_date: startDate || null,
        end_date: endDate || null,
        items: items.map((it) => ({
          symbol: it.symbol,
          weight: it.weight,
          strategy_id: perStockStrategy ? it.strategy_id : null,
          effective_start_date: it.effective_start_date ?? null,
          effective_end_date: it.effective_end_date ?? null,
        })),
      };
      const res = await api<{ portfolio: StrategyPortfolio; portfolios: StrategyPortfolio[] }>(
        activePortfolioId
          ? `/strategy-portfolios/${encodeURIComponent(activePortfolioId)}`
          : "/strategy-portfolios",
        {
          method: activePortfolioId ? "PUT" : "POST",
          body: JSON.stringify(body),
        },
      );
      setPortfolios(res.portfolios ?? []);
      setActivePortfolioId(res.portfolio.id);
      setResult((prev) => (prev ? { ...prev, name: res.portfolio.name } : prev));
      setSaveModalOpen(false);
      setNotice(`已保存模拟组合「${res.portfolio.name}」（与实盘完全隔离）`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存组合失败");
    } finally {
      setSavingPortfolio(false);
    }
  };

  const handleLoadPortfolio = (pf: StrategyPortfolio) => {
    setActivePortfolioId(pf.id);
    setStrategyId(pf.default_strategy_id);
    setWeightMode(pf.weight_mode);
    setRebalance(pf.rebalance);
    setItems(pf.items.map((it) => ({ ...it })));
    setPerStockStrategy(pf.items.some((it) => Boolean(it.strategy_id)));
    if (pf.start_date || pf.end_date) {
      setStartDate(pf.start_date ?? "");
      setEndDate(pf.end_date ?? "");
      setDatePreset("custom");
    }
    const meta = catalog?.strategies.find((s) => s.id === pf.default_strategy_id);
    if (meta) setStrategyParams({ ...meta.default_params });
    setSaveName(pf.name);
    setSaveDesc(pf.description);
    setNotice(`已加载组合「${pf.name}」`);
  };

  const handleDeletePortfolio = async (id: string, name: string) => {
    try {
      const res = await api<{ portfolios: StrategyPortfolio[] }>(
        `/strategy-portfolios/${encodeURIComponent(id)}`,
        { method: "DELETE" },
      );
      setPortfolios(res.portfolios ?? []);
      if (activePortfolioId === id) setActivePortfolioId(null);
      setNotice(`已删除模拟组合「${name}」`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };

  const handleAddToCompare = async () => {
    const payload = buildPayload();
    if (!payload.items.length) return;
    const symTag =
      payload.items.length === 1
        ? payload.items[0].symbol.replace(".US", "")
        : `${payload.items.length}股组合`;
    const ovTag = Object.values(payload.overlays).some(Boolean) ? "+增强" : "";
    const effSids = new Set(payload.items.map((it) => it.strategy_id || payload.strategy_id));
    const isMixed = effSids.size > 1;
    const label = activePortfolio?.name
      ? `${activePortfolio.name}${ovTag}`
      : isMixed
        ? `分股组合 · ${symTag}${ovTag}`
        : `${activeStrategy?.style ?? payload.strategy_id} · ${symTag}${ovTag}`;
    const nextList = [...pkRuns.slice(-3), { label, payload: { ...payload, name: label } }];
    setPkRuns(nextList);
    setNotice(`已加入同屏 PK 队列（共 ${nextList.length} 套方案）`);
    if (nextList.length >= 2) {
      setComparing(true);
      try {
        const cmp = await api<BacktestCompareResult>("/backtest/compare", {
          method: "POST",
          body: JSON.stringify({ runs: nextList.map((r) => r.payload) }),
          timeoutMs: 45000,
        });
        setCompareResult(cmp);
        if (cmp.available) setStageTab("compare");
      } catch (err) {
        setError(err instanceof Error ? err.message : "多方案对比失败");
      } finally {
        setComparing(false);
      }
    }
  };

  const handleRemovePk = async (origIdx: number) => {
    const nextList = pkRuns.filter((_, i) => i !== origIdx);
    setPkRuns(nextList);
    if (nextList.length < 2) {
      setCompareResult(null);
      if (stageTab === "compare") setStageTab("curve");
      return;
    }
    setComparing(true);
    try {
      const cmp = await api<BacktestCompareResult>("/backtest/compare", {
        method: "POST",
        body: JSON.stringify({ runs: nextList.map((r) => r.payload) }),
        timeoutMs: 45000,
      });
      setCompareResult(cmp);
    } catch (err) {
      setError(err instanceof Error ? err.message : "刷新多方案对比失败");
    } finally {
      setComparing(false);
    }
  };

  const handleClearPk = () => {
    setPkRuns([]);
    setCompareResult(null);
    if (stageTab === "compare" && result) {
      setStageTab("curve");
    }
  };

  const handleLoadPkRun = (run: { label: string; payload: BacktestRequestPayload }) => {
    const pl = run.payload;
    const nextItems = (pl.items ?? []).map((it) => ({ ...it }));
    const hasPerStock = nextItems.some((it) => Boolean(it.strategy_id));
    const nextStart = pl.start_date ?? "";
    const nextEnd = pl.end_date ?? "";
    const nextOverlays: BacktestOverlayOptions = {
      ...DEFAULT_OVERLAYS,
      ...(pl.overlays ?? {}),
    };
    const nextParams = { ...(pl.strategy_params ?? {}) };

    setItems(nextItems);
    setPerStockStrategy(hasPerStock);
    setStrategyId(pl.strategy_id);
    setStrategyParams(nextParams);
    setOverlays(nextOverlays);
    setWeightMode(pl.weight_mode);
    setRebalance(pl.rebalance);
    setCostBps(pl.cost_bps);
    setBenchmark(pl.benchmark);
    setStartDate(nextStart);
    setEndDate(nextEnd);
    setDatePreset(nextStart || nextEnd ? "custom" : "all");
    setComputeRobustness(Boolean(pl.compute_robustness));
    setActivePortfolioId(null);
    setReplaySymbol(pl.include_replay_symbol || nextItems[0]?.symbol || "");
    setRecipeExpanded(false);
    setStageTab("curve");
    setNotice(`已载入 PK 方案「${run.label}」`);

    const sig = JSON.stringify({
      strategyId: pl.strategy_id,
      items: nextItems.map((it) => ({
        symbol: it.symbol,
        weight: it.weight,
        strategy_id: hasPerStock ? it.strategy_id : null,
      })),
      weightMode: pl.weight_mode,
      rebalance: pl.rebalance,
      benchmark: pl.benchmark,
      costBps: pl.cost_bps,
      startDate: nextStart,
      endDate: nextEnd,
      strategyParams: nextParams,
      overlays: nextOverlays,
      computeRobustness: Boolean(pl.compute_robustness),
    });
    void executeBacktest(pl, sig);
  };

  const handleSwitchReplaySymbol = (sym: string) => {
    setReplaySymbol(sym);
    void executeBacktest(buildPayload({ replay: sym }));
  };

  const totalCustomWeight = useMemo(
    () => items.reduce((acc, it) => acc + (Number.isFinite(it.weight) ? it.weight : 0), 0),
    [items],
  );
  const activeOverlayCount = useMemo(
    () => Object.values(overlays).filter(Boolean).length,
    [overlays],
  );
  const heldSymbols = useMemo(
    () => stocks.filter((s) => !s.watch_only).map((s) => s.symbol),
    [stocks],
  );
  const favSymbols = useMemo(
    () => stocks.filter((s) => s.favorite).map((s) => s.symbol),
    [stocks],
  );

  const availMin = result?.available_start_date ?? undefined;
  const availMax = result?.available_end_date ?? undefined;

  return (
    <div className="bt-shell" data-mobile={isMobile ? "true" : "false"}>
      {/* 顶部全局回测控制条（TradingView / Portfolio Visualizer 风格：时间区间 + 组合切换 + 常驻运行按钮） */}
      <header className="bt-command-bar" aria-label="回测区间与操作控制栏">
        <div className="bt-cmd-left">
          <div className="bt-cmd-brand">
            <h1>策略与回测</h1>
            <span className="bt-version-pill">{catalog?.version ?? "bt-1.1.0"}</span>
          </div>
          {portfolios.length > 0 && (
            <select
              className="bt-cmd-portfolio-select"
              aria-label="加载已保存模拟组合"
              value={activePortfolioId ?? ""}
              onChange={(e) => {
                const id = e.target.value;
                if (!id) {
                  setActivePortfolioId(null);
                  return;
                }
                const pf = portfolios.find((p) => p.id === id);
                if (pf) handleLoadPortfolio(pf);
              }}
            >
              <option value="">当前临时配置</option>
              {portfolios.map((pf) => (
                <option key={pf.id} value={pf.id}>
                  组合：{pf.name}（{pf.items.length}只）
                </option>
              ))}
            </select>
          )}
          <button
            type="button"
            className="bt-link-btn"
            onClick={() => {
              const effSids = new Set(
                items.map((it) => (perStockStrategy && it.strategy_id ? it.strategy_id : strategyId)),
              );
              setSaveName(
                activePortfolioId
                  ? portfolios.find((p) => p.id === activePortfolioId)?.name ?? ""
                  : effSids.size > 1
                    ? `分股策略组合（${items.length}只）`
                    : `${activeStrategy?.style ?? "自建"}组合`,
              );
              setSaveModalOpen((v) => !v);
            }}
          >
            <BookmarkPlus size={14} aria-hidden="true" />
            <span>保存组合</span>
          </button>
          <button
            type="button"
            className={`bt-link-btn ${agentApiOpen ? "active" : ""}`}
            onClick={() => setAgentApiOpen((v) => !v)}
            title="查看本机 Agent 操控策略工作台的本地 HTTP 接口"
          >
            <Terminal size={14} aria-hidden="true" />
            <span>Agent 接口</span>
          </button>
        </div>

        {/* 回测时间区间选择（快捷档位 + 自定义起止日期） */}
        <div className="bt-cmd-dates" aria-label="回测时间区间">
          <div className="bt-date-presets" role="group" aria-label="快捷时间区间">
            {DATE_PRESETS.map((p) => (
              <button
                key={p.id}
                type="button"
                className={`bt-date-pill ${datePreset === p.id ? "active" : ""}`}
                disabled={running}
                onClick={() => handleApplyDatePreset(p.id)}
              >
                {p.label}
              </button>
            ))}
          </div>
          <div className="bt-date-inputs">
            <Calendar size={14} aria-hidden="true" className="bt-date-icon" />
            <input
              type="date"
              aria-label="回测开始日期"
              value={startDate}
              min={availMin}
              max={endDate || availMax}
              onChange={(e) => {
                setStartDate(e.target.value);
                setDatePreset(e.target.value || endDate ? "custom" : "all");
              }}
            />
            <span className="bt-date-sep">至</span>
            <input
              type="date"
              aria-label="回测结束日期"
              value={endDate}
              min={startDate || availMin}
              max={availMax}
              onChange={(e) => {
                setEndDate(e.target.value);
                setDatePreset(startDate || e.target.value ? "custom" : "all");
              }}
            />
          </div>
        </div>

        {/* 常驻运行与 PK 操作区 */}
        <div className="bt-cmd-actions">
          <button
            type="button"
            className={`button primary bt-cmd-run ${configDirty ? "is-dirty" : ""}`}
            disabled={running || !items.length || dateInvalid}
            title="运行回测（快捷键 Ctrl+Enter）"
            onClick={() => void executeBacktest()}
          >
            {running ? (
              <Loader2 size={15} className="spin" aria-hidden="true" />
            ) : (
              <Play size={15} aria-hidden="true" />
            )}
            <span>
              {running ? "计算中…" : configDirty ? "更新回测" : "运行回测"}
            </span>
          </button>
          <button
            type="button"
            className="button secondary bt-cmd-pk"
            disabled={running || comparing || !items.length || dateInvalid}
            title="将当前配置加入多方案同屏 PK"
            onClick={() => void handleAddToCompare()}
          >
            <GitCompareArrows size={15} aria-hidden="true" />
            <span>PK{pkRuns.length > 0 ? ` (${pkRuns.length})` : ""}</span>
          </button>
        </div>
      </header>

      {agentApiOpen && (
        <section className="bt-agent-api-drawer" aria-label="本机 Agent 工作台操控接口说明">
          <div className="bt-agent-api-head">
            <div className="bt-agent-api-title">
              <Bot size={15} aria-hidden="true" />
              <strong>本机 Agent 策略工作台接口（实时联动界面）</strong>
              <span className="bt-meta-pill">仅限 127.0.0.1 本机 · 局域网 403 · 与实盘隔离</span>
            </div>
            <button
              type="button"
              className="bt-icon-del"
              aria-label="关闭 Agent 接口说明"
              onClick={() => setAgentApiOpen(false)}
            >
              <X size={14} aria-hidden="true" />
            </button>
          </div>
          <div className="bt-agent-api-body">
            <div className="bt-agent-api-endpoints">
              <div>
                <span className="bt-http-tag get">GET</span>
                <code>/api/backtest/workbench/schema</code>
                <span>读取完整动作清单、因子目录与 JSON 示例</span>
              </div>
              <div>
                <span className="bt-http-tag get">GET</span>
                <code>/api/backtest/workbench</code>
                <span>读取当前配置、最新回测 / 多起点结果与操作日志</span>
              </div>
              <div>
                <span className="bt-http-tag post">POST</span>
                <code>/api/backtest/workbench/action</code>
                <span>
                  执行 <code>configure</code> / <code>run_backtest</code> / <code>run_horizons</code> /{" "}
                  <code>add_to_compare</code> / <code>switch_tab</code> 等并即时推送页面
                </span>
              </div>
            </div>
            <div className="bt-agent-api-actions">
              <button
                type="button"
                className="bt-link-btn"
                onClick={() => void copyAgentSnippet("url")}
              >
                <Copy size={13} aria-hidden="true" />
                <span>{agentCopied === "url" ? "已复制地址" : "复制动作 URL"}</span>
              </button>
              <button
                type="button"
                className="bt-link-btn"
                onClick={() => void copyAgentSnippet("python")}
              >
                <Code2 size={13} aria-hidden="true" />
                <span>{agentCopied === "python" ? "已复制 Python" : "复制 Python 示例"}</span>
              </button>
              <button
                type="button"
                className="bt-link-btn"
                onClick={() => void copyAgentSnippet("curl")}
              >
                <Terminal size={13} aria-hidden="true" />
                <span>{agentCopied === "curl" ? "已复制 curl" : "复制 curl 示例"}</span>
              </button>
              <span className="bt-agent-api-hint">
                调用前先 <code>GET /api/bootstrap</code> 获取本机 <code>signaldesk_session</code> Cookie。
              </span>
            </div>
          </div>
        </section>
      )}

      {/* 双栏主体：左侧紧凑配置轨道 + 右侧分析画布 */}
      <div className="bt-workbench">
        <aside className="bt-config-rail" aria-label="标的与策略配置">
          {/* 保存/管理组合内联面板 */}
          {saveModalOpen && (
            <section className="bt-save-box" aria-label="保存模拟组合">
              <div className="bt-save-head">
                <strong>保存当前配置为本地模拟组合</strong>
                <button
                  type="button"
                  className="bt-icon-del"
                  aria-label="关闭保存面板"
                  onClick={() => setSaveModalOpen(false)}
                >
                  <X size={14} aria-hidden="true" />
                </button>
              </div>
              <label className="bt-field">
                <span>组合名称（绝不改动实盘持仓与自选）</span>
                <input
                  type="text"
                  name="portfolio_name"
                  autoComplete="off"
                  value={saveName}
                  onChange={(e) => setSaveName(e.target.value)}
                  placeholder="例如：AI 算力 + 标普防守…"
                />
              </label>
              <label className="bt-field">
                <span>备注（可选）</span>
                <input
                  type="text"
                  name="portfolio_desc"
                  autoComplete="off"
                  value={saveDesc}
                  onChange={(e) => setSaveDesc(e.target.value)}
                  placeholder="记录回测区间与配权思路…"
                />
              </label>
              <div className="bt-save-actions">
                <button
                  type="button"
                  className="button primary"
                  disabled={savingPortfolio || !saveName.trim()}
                  onClick={() => void handleSavePortfolio()}
                >
                  {savingPortfolio ? "保存中…" : "确认保存"}
                </button>
                <button
                  type="button"
                  className="button secondary"
                  onClick={() => setSaveModalOpen(false)}
                >
                  取消
                </button>
              </div>
              {portfolios.length > 0 && (
                <div className="bt-saved-list" aria-label="已保存模拟组合管理">
                  {portfolios.map((pf) => (
                    <div
                      key={pf.id}
                      className={`bt-saved-chip ${activePortfolioId === pf.id ? "active" : ""}`}
                    >
                      <button
                        type="button"
                        className="bt-saved-load"
                        onClick={() => handleLoadPortfolio(pf)}
                      >
                        <span>{pf.name}</span>
                        <small>{pf.items.length}只</small>
                      </button>
                      <button
                        type="button"
                        className="bt-saved-del"
                        aria-label={`删除组合 ${pf.name}`}
                        onClick={() => void handleDeletePortfolio(pf.id, pf.name)}
                      >
                        <Trash2 size={13} aria-hidden="true" />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {/* 模块 1：标的与组合（智能搜索联想 + 自选勾选器 + 组合模板） */}
          <section className="bt-step-card">
            <div className="bt-step-head">
              <span className="bt-step-num">1</span>
              <h2>标的与组合（{items.length}）</h2>
              <button
                type="button"
                className={`bt-link-btn ${pickerOpen ? "active" : ""}`}
                onClick={() => setPickerOpen((v) => !v)}
              >
                <ListFilter size={13} aria-hidden="true" />
                <span>{pickerOpen ? "收起清单" : "从自选勾选"}</span>
              </button>
            </div>

            {/* Koyfin 风格智能搜索联想框（支持搜中文名、代码与逗号批量粘贴） */}
            <div className="bt-search-wrap" ref={searchBoxRef}>
              <div className="bt-search-box">
                <Search size={14} aria-hidden="true" className="bt-search-icon" />
                <input
                  type="text"
                  name="bt_symbol_search"
                  autoComplete="off"
                  spellCheck={false}
                  aria-label="搜索或添加回测标的"
                  value={symbolQuery}
                  onFocus={() => {
                    setSearchFocused(true);
                    setActiveSuggestIdx(0);
                  }}
                  onChange={(e) => {
                    setSymbolQuery(e.target.value);
                    setSearchFocused(true);
                    setActiveSuggestIdx(0);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "ArrowDown") {
                      e.preventDefault();
                      setActiveSuggestIdx((i) =>
                        Math.min(Math.max(0, filteredSuggestions.length - 1), i + 1),
                      );
                    } else if (e.key === "ArrowUp") {
                      e.preventDefault();
                      setActiveSuggestIdx((i) => Math.max(0, i - 1));
                    } else if (e.key === "Escape") {
                      setSearchFocused(false);
                    } else if (e.key === "Enter") {
                      e.preventDefault();
                      const raw = symbolQuery.trim();
                      if (!raw) return;
                      if (/[\s,，;；]/.test(raw)) {
                        addSymbolsBulk(raw);
                      } else if (filteredSuggestions[activeSuggestIdx]) {
                        toggleSymbolInBasket(filteredSuggestions[activeSuggestIdx].symbol);
                        setSymbolQuery("");
                        setSearchFocused(false);
                      } else {
                        addSymbolsBulk(raw);
                      }
                    }
                  }}
                  placeholder="搜代码/中文名，或粘贴多个代码回车…"
                />
                {symbolQuery.trim() && (
                  <button
                    type="button"
                    className="bt-search-add-btn"
                    onClick={() => addSymbolsBulk(symbolQuery)}
                  >
                    <Plus size={13} aria-hidden="true" />
                    <span>添加</span>
                  </button>
                )}
              </div>

              {searchFocused && (
                <div className="bt-suggest-dropdown" role="listbox" aria-label="标的搜索建议">
                  {filteredSuggestions.length === 0 ? (
                    <button
                      type="button"
                      className="bt-suggest-row"
                      onClick={() => addSymbolsBulk(symbolQuery)}
                    >
                      <div className="bt-suggest-main">
                        <strong translate="no">{normalizeTickerInput(symbolQuery)}</strong>
                        <span>按任意自定义代码加入回测（自动拉取历史日线）</span>
                      </div>
                      <span className="bt-suggest-action">+ 添加</span>
                    </button>
                  ) : (
                    filteredSuggestions.map((c, idx) => {
                      const picked = selectedSet.has(c.symbol);
                      return (
                        <div
                          key={c.symbol}
                          role="option"
                          aria-selected={picked}
                          className={`bt-suggest-row ${idx === activeSuggestIdx ? "highlighted" : ""} ${picked ? "picked" : ""}`}
                        >
                          <button
                            type="button"
                            className="bt-suggest-pick"
                            onClick={() => {
                              toggleSymbolInBasket(c.symbol);
                              setSymbolQuery("");
                              setSearchFocused(false);
                            }}
                          >
                            <div className="bt-suggest-main">
                              <strong translate="no">{c.symbol}</strong>
                              <span>{c.name}</span>
                            </div>
                            <div className="bt-suggest-tags">
                              <span className="bt-mini-badge">{c.marketLabel}</span>
                              <span className="bt-mini-badge">{c.tag}</span>
                              {picked && <Check size={14} className="bt-check-icon" aria-hidden="true" />}
                            </div>
                          </button>
                          <button
                            type="button"
                            className="bt-suggest-solo"
                            title={`仅回测 ${c.symbol}`}
                            onClick={() => focusSingleSymbol(c.symbol)}
                          >
                            单测
                          </button>
                        </div>
                      );
                    })
                  )}
                </div>
              )}
            </div>

            {/* 内联可视化自选勾选器（零输入，点选即加入/单测） */}
            {pickerOpen && (
              <div className="bt-picker-drawer" aria-label="自选与热门标的勾选器">
                <div className="bt-picker-tabs">
                  <button
                    type="button"
                    className={`bt-chip-btn ${pickerFilter === "all" ? "active" : ""}`}
                    onClick={() => setPickerFilter("all")}
                  >
                    全部 ({universe.length})
                  </button>
                  {heldSymbols.length > 0 && (
                    <button
                      type="button"
                      className={`bt-chip-btn ${pickerFilter === "held" ? "active" : ""}`}
                      onClick={() => setPickerFilter("held")}
                    >
                      持仓 ({heldSymbols.length})
                    </button>
                  )}
                  {favSymbols.length > 0 && (
                    <button
                      type="button"
                      className={`bt-chip-btn ${pickerFilter === "fav" ? "active" : ""}`}
                      onClick={() => setPickerFilter("fav")}
                    >
                      ★收藏 ({favSymbols.length})
                    </button>
                  )}
                  <button
                    type="button"
                    className={`bt-chip-btn ${pickerFilter === "etf" ? "active" : ""}`}
                    onClick={() => setPickerFilter("etf")}
                  >
                    热门ETF
                  </button>
                  {watchlistGroups.slice(0, 4).map((g) => (
                    <button
                      key={g.id}
                      type="button"
                      className={`bt-chip-btn ${pickerFilter === String(g.id) ? "active" : ""}`}
                      onClick={() => setPickerFilter(String(g.id))}
                    >
                      {g.name}
                    </button>
                  ))}
                </div>
                <div className="bt-picker-list">
                  {pickerCandidates.map((c) => {
                    const checked = selectedSet.has(c.symbol);
                    return (
                      <div className={`bt-picker-row ${checked ? "checked" : ""}`} key={c.symbol}>
                        <label className="bt-picker-check">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleSymbolInBasket(c.symbol)}
                          />
                          <strong translate="no">{c.symbol}</strong>
                          <span>{c.name}</span>
                        </label>
                        <button
                          type="button"
                          className="bt-picker-solo"
                          onClick={() => focusSingleSymbol(c.symbol)}
                        >
                          单测
                        </button>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* 一键载入本人持仓或收藏 */}
            {(heldSymbols.length > 0 || favSymbols.length > 0) && (
              <div className="bt-preset-strip" aria-label="快捷导入持仓与收藏">
                {heldSymbols.length > 0 && (
                  <button
                    type="button"
                    className="bt-chip-btn"
                    onClick={() => applySymbolPreset(heldSymbols, "当前持仓")}
                  >
                    当前持仓 ({heldSymbols.length})
                  </button>
                )}
                {favSymbols.length > 0 && (
                  <button
                    type="button"
                    className="bt-chip-btn"
                    onClick={() => applySymbolPreset(favSymbols, "★ 收藏")}
                  >
                    ★ 收藏 ({favSymbols.length})
                  </button>
                )}
              </div>
            )}

            {/* 已选标的清单 */}
            <div className="bt-items-list">
              {items.map((it, idx) => (
                <div className="bt-item-row" key={it.symbol}>
                  <div className="bt-item-id">
                    <strong translate="no">{it.symbol}</strong>
                    <span>{stockNameMap.get(it.symbol) ?? "自定义代码"}</span>
                  </div>
                  <div className="bt-item-controls">
                    {weightMode === "custom" && items.length > 1 && (
                      <label className="bt-weight-input" aria-label={`${it.symbol} 权重百分比`}>
                        <input
                          type="number"
                          min={5}
                          max={100}
                          step={5}
                          value={Math.round(it.weight * 100)}
                          onChange={(e) => {
                            const v = Math.max(0.01, Math.min(1, Number(e.target.value) / 100));
                            setItems((prev) =>
                              prev.map((row, i) => (i === idx ? { ...row, weight: v } : row)),
                            );
                          }}
                        />
                        <span>%</span>
                      </label>
                    )}
                    {perStockStrategy && (
                      <select
                        aria-label={`${it.symbol} 独立策略`}
                        value={it.strategy_id ?? ""}
                        onChange={(e) => {
                          const v = (e.target.value || null) as StrategyId | null;
                          setItems((prev) =>
                            prev.map((row, i) => (i === idx ? { ...row, strategy_id: v } : row)),
                          );
                        }}
                      >
                        <option value="">跟随主策略</option>
                        {(catalog?.strategies ?? []).map((s) => (
                          <option key={s.id} value={s.id}>
                            {shortStrategyTitle(s).split(" · ")[0]}
                          </option>
                        ))}
                      </select>
                    )}
                    {items.length > 1 && (
                      <button
                        type="button"
                        className="bt-icon-del"
                        aria-label={`移除 ${it.symbol}`}
                        onClick={() => toggleSymbolInBasket(it.symbol)}
                      >
                        <X size={14} aria-hidden="true" />
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {/* 多股配权 / 再平衡 / 分股策略精简行 */}
            {items.length > 1 && (
              <>
                <div className="bt-port-controls">
                  <label className="bt-inline-select">
                    <span>配权</span>
                    <select
                      value={weightMode}
                      onChange={(e) => setWeightMode(e.target.value as WeightMode)}
                    >
                      <option value="equal">等权</option>
                      <option value="custom">自定义</option>
                      <option value="inv_vol">波动倒数</option>
                    </select>
                  </label>
                  <label className="bt-inline-select">
                    <span>再平衡</span>
                    <select
                      value={rebalance}
                      onChange={(e) => setRebalance(e.target.value as RebalanceFreq)}
                    >
                      <option value="none">不主动</option>
                      <option value="monthly">月末</option>
                      <option value="quarterly">季末</option>
                    </select>
                  </label>
                </div>
                <div className="bt-basket-foot">
                  <label className="bt-inline-check">
                    <input
                      type="checkbox"
                      checked={perStockStrategy}
                      onChange={(e) => setPerStockStrategy(e.target.checked)}
                    />
                    <span>分股独立策略</span>
                  </label>
                  <button
                    type="button"
                    className="bt-link-btn"
                    onClick={() => focusSingleSymbol(items[0].symbol)}
                  >
                    只留首只
                  </button>
                </div>
              </>
            )}

            {weightMode === "custom" && items.length > 1 && (
              <div className="bt-weight-summary">
                <span>合计 {(totalCustomWeight * 100).toFixed(0)}%</span>
                {totalCustomWeight < 0.999 ? (
                  <span>现金 {((1 - totalCustomWeight) * 100).toFixed(0)}%</span>
                ) : totalCustomWeight > 1.001 ? (
                  <span className="tone-text-danger">超出 100%</span>
                ) : (
                  <span>满仓</span>
                )}
                <div className="bt-weight-btns">
                  <button
                    type="button"
                    className="bt-link-btn"
                    onClick={() => {
                      const eqW = Number((1 / Math.max(1, items.length)).toFixed(4));
                      setItems((prev) => prev.map((r) => ({ ...r, weight: eqW })));
                    }}
                  >
                    均分
                  </button>
                  {Math.abs(totalCustomWeight - 1) > 0.005 && (
                    <button
                      type="button"
                      className="bt-link-btn"
                      onClick={normalizeWeightsTo100}
                    >
                      归一 100%
                    </button>
                  )}
                </div>
              </div>
            )}
          </section>

          {/* 模块 2：策略选择（内置策略 / 自由 Python 脚本双模式切换） */}
          <section className="bt-step-card">
            <div className="bt-step-head">
              <span className="bt-step-num">2</span>
              <h2>选择策略</h2>
              <div className="bt-mode-switch" role="tablist" aria-label="策略模式切换">
                <button
                  type="button"
                  role="tab"
                  aria-selected={strategyMode === "builtin"}
                  className={strategyMode === "builtin" ? "active" : ""}
                  onClick={() => setStrategyMode("builtin")}
                >
                  内置 ({catalog?.strategies.length ?? 10})
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={strategyMode === "python"}
                  className={strategyMode === "python" ? "active" : ""}
                  onClick={() => setStrategyMode("python")}
                >
                  <Code2 size={12} aria-hidden="true" />
                  <span>Python 脚本</span>
                </button>
              </div>
            </div>

            {strategyMode === "python" ? (
              <PythonScriptPanel
                api={api as <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>}
                filename={pyFilename}
                code={pyCode}
                hypothesis={pyHypothesis}
                running={running}
                causalityResult={pyCausality}
                onChangeFilename={setPyFilename}
                onChangeCode={setPyCode}
                onChangeHypothesis={setPyHypothesis}
                onRunScript={() => void handleRunPythonScript()}
                onCheckCausality={() => void handleCheckCausality()}
                checkingCausality={checkingCausality}
                onNotice={setNotice}
                onError={setError}
              />
            ) : (
              <>
                <div className="bt-strat-filters" role="tablist" aria-label="策略分类筛选">
                  {[
                    { id: "all", label: "全部" },
                    { id: "trend", label: "趋势波浪" },
                    { id: "levels", label: "点位/评分" },
                    { id: "classic", label: "经典对照" },
                  ].map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      role="tab"
                      aria-selected={strategyFilter === f.id}
                      className={`bt-chip-btn ${strategyFilter === f.id ? "active" : ""}`}
                      onClick={() => setStrategyFilter(f.id as StrategyFilterId)}
                    >
                      {f.label}
                    </button>
                  ))}
                </div>

                <div className="bt-strategy-list" role="radiogroup" aria-label="可选实战与对照策略">
                  {visibleStrategies.map((s) => {
                    const active = s.id === strategyId;
                    return (
                      <button
                        key={s.id}
                        type="button"
                        role="radio"
                        aria-checked={active}
                        className={`bt-strategy-row ${active ? "active" : ""}`}
                        onClick={() => handleSelectStrategy(s)}
                      >
                        <div className="bt-strategy-row-main">
                          <strong>{shortStrategyTitle(s)}</strong>
                          <div className="bt-badge-row">
                            {strategyCardBadges(s).map((b) => (
                              <span className="bt-mini-badge" key={b}>
                                {b}
                              </span>
                            ))}
                          </div>
                        </div>
                        <div className="bt-strategy-row-right">
                          <span className="bt-style-tag">{strategyCardStyle(s)}</span>
                          {active && <Check size={14} className="bt-check-icon" aria-hidden="true" />}
                        </div>
                      </button>
                    );
                  })}
                </div>

                {activeStrategy && (
                  <details className="bt-rule-details" open>
                    <summary>
                      <span>当前规则速览：{activeStrategy.style}</span>
                      <ChevronDown size={14} aria-hidden="true" />
                    </summary>
                    <div className="bt-rule-brief">
                      <div>
                        <span>何时买</span>
                        <p>{activeStrategy.buy_rule}</p>
                      </div>
                      <div>
                        <span>何时卖</span>
                        <p>{activeStrategy.sell_rule}</p>
                      </div>
                      <div>
                        <span>怎么防</span>
                        <p>{activeStrategy.stop_rule}</p>
                      </div>
                      <div className="bt-best-for">适用场景：{activeStrategy.best_for}</div>
                    </div>
                  </details>
                )}
              </>
            )}
          </section>

          {/* 模块 3：高级参数、基准与 7 项学术/宏观增强 */}
          <details className="bt-advanced-details">
            <summary>
              <span className="bt-adv-title">
                <SlidersHorizontal size={14} aria-hidden="true" />
                <span>
                  参数、基准与增强开关
                  {activeOverlayCount > 0 ? `（已开 ${activeOverlayCount} 项）` : ""}
                </span>
              </span>
              <ChevronDown size={14} aria-hidden="true" />
            </summary>

            <div className="bt-adv-body">
              <div className="bt-adv-grid">
                <label className="bt-field">
                  <span>对比大盘基准</span>
                  <select
                    value={benchmark}
                    onChange={(e) => setBenchmark(e.target.value as BenchmarkId)}
                  >
                    <option value="SPY.US">标普500（SPY）</option>
                    <option value="QQQ.US">纳指100（QQQ）</option>
                    <option value="60_40">60/40 股债（SPY+IEF）</option>
                  </select>
                </label>
                <label className="bt-field">
                  <span>初始资金量</span>
                  <input
                    type="number"
                    min={1000}
                    max={100000000}
                    step={10000}
                    value={initialCapital}
                    onChange={(e) =>
                      setInitialCapital(Math.max(100, Math.min(100000000, Number(e.target.value) || 100000)))
                    }
                  />
                </label>
                <label className="bt-field">
                  <span>手续费模型</span>
                  <select
                    value={feeModel}
                    onChange={(e) => setFeeModel(e.target.value as FeeModelId)}
                  >
                    <option value="fixed_bps">固定单边 bps</option>
                    <option value="us_tiered">美股阶梯费率（最低$1.99）</option>
                    <option value="hk_tiered">港股阶梯（含0.1%印花税）</option>
                    <option value="cn_a_share">A股真实费率（最低¥5）</option>
                    <option value="auto">按标的市场自动匹配</option>
                  </select>
                </label>
                <label className="bt-field">
                  <span>单边费率（bps）</span>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={2}
                    disabled={feeModel !== "fixed_bps"}
                    value={costBps}
                    onChange={(e) => setCostBps(Math.max(0, Math.min(100, Number(e.target.value))))}
                  />
                </label>
                <label className="bt-field">
                  <span>股数取整模式</span>
                  <select
                    value={shareRounding}
                    onChange={(e) => setShareRounding(e.target.value as ShareRoundingMode)}
                  >
                    <option value="fractional">碎股连续（比例净值）</option>
                    <option value="whole">整股向下取整</option>
                    <option value="lot">市场整手（美1/港整手/A100）</option>
                  </select>
                </label>
                <label className="bt-field">
                  <span>滑点冲击模型</span>
                  <select
                    value={slippageMode}
                    onChange={(e) => setSlippageMode(e.target.value as SlippageMode)}
                  >
                    <option value="none">无额外滑点</option>
                    <option value="fixed_bps">固定基点滑点</option>
                    <option value="amihud">Amihud 动态流动性冲击</option>
                  </select>
                </label>
              </div>
              {slippageMode === "fixed_bps" && (
                <label className="bt-field">
                  <span>固定滑点（bps）</span>
                  <input
                    type="number"
                    min={0}
                    max={50}
                    step={1}
                    value={slippageBps}
                    onChange={(e) => setSlippageBps(Math.max(0, Math.min(50, Number(e.target.value))))}
                  />
                </label>
              )}
              <div className="bt-rf-toggles">
                <label className="bt-toggle-row">
                  <input
                    type="checkbox"
                    checked={useDtb3Rf}
                    onChange={(e) => setUseDtb3Rf(e.target.checked)}
                  />
                  <span>夏普/Alpha 使用 FRED DTB3 真实 3M 无风险利率</span>
                </label>
                <label className="bt-toggle-row">
                  <input
                    type="checkbox"
                    checked={cashInterest}
                    onChange={(e) => setCashInterest(e.target.checked)}
                  />
                  <span>闲置现金按 DTB3 计无风险利息</span>
                </label>
              </div>

              {activeStrategy && Object.keys(activeStrategy.default_params).length > 0 && (
                <div className="bt-param-block">
                  <div className="bt-param-head">
                    <h4>当前策略参数（保留稳健默认，可手动调实验档）</h4>
                    {Object.entries(activeStrategy.default_params).some(
                      ([k, defVal]) => strategyParams[k] !== undefined && strategyParams[k] !== defVal,
                    ) && (
                      <button
                        type="button"
                        className="bt-link-btn"
                        onClick={() => setStrategyParams({ ...activeStrategy.default_params })}
                      >
                        恢复默认
                      </button>
                    )}
                  </div>
                  {Object.entries(activeStrategy.default_params).map(([key, defVal]) => {
                    if (typeof defVal === "boolean") {
                      const boolLabel =
                        key === "dual_momentum"
                          ? "开启双动量绝对正收益过滤（弱市转现金）"
                          : "使用 MA50 / MA200 金叉死叉替代单年线";
                      return (
                        <label className="bt-toggle-row" key={key}>
                          <input
                            type="checkbox"
                            checked={Boolean(strategyParams[key] ?? defVal)}
                            onChange={(e) =>
                              setStrategyParams((prev) => ({ ...prev, [key]: e.target.checked }))
                            }
                          />
                          <span>{boolLabel}</span>
                        </label>
                      );
                    }
                    if (typeof defVal === "string" && key === "rank_factor") {
                      return (
                        <label className="bt-field" key={key}>
                          <span>横截面排序因子</span>
                          <select
                            value={String(strategyParams[key] ?? defVal)}
                            onChange={(e) =>
                              setStrategyParams((prev) => ({ ...prev, [key]: e.target.value }))
                            }
                          >
                            <option value="mom_12_1">12-1 月动量（Jegadeesh & Titman）</option>
                            <option value="low_vol">60 日低波动（Ang et al.）</option>
                            <option value="residual_mom">残差动量（扣 SPY Beta）</option>
                          </select>
                        </label>
                      );
                    }
                    const spec = PARAM_LABELS[key] ?? {
                      label: key,
                      min: 0,
                      max: 200,
                      step: 1,
                    };
                    const cur = Number(strategyParams[key] ?? defVal);
                    return (
                      <label className="bt-field" key={key}>
                        <span>
                          {spec.label}：<strong>{cur}{spec.suffix ?? ""}</strong>
                        </span>
                        <input
                          type="range"
                          min={spec.min}
                          max={spec.max}
                          step={spec.step}
                          value={cur}
                          onChange={(e) =>
                            setStrategyParams((prev) => ({
                              ...prev,
                              [key]: Number(e.target.value),
                            }))
                          }
                        />
                      </label>
                    );
                  })}
                </div>
              )}

              <div className="bt-overlay-block">
                <h4>
                  <ShieldCheck size={14} aria-hidden="true" />
                  <span>学术与宏观增强层（默认关闭 · 开启即测边际贡献）</span>
                </h4>
                <div className="bt-overlay-list">
                  {(catalog?.overlays ?? []).map((spec) => (
                    <label className="bt-toggle-row" key={spec.key} title={spec.desc}>
                      <input
                        type="checkbox"
                        checked={Boolean(overlays[spec.key])}
                        onChange={(e) =>
                          setOverlays((prev) => ({ ...prev, [spec.key]: e.target.checked }))
                        }
                      />
                      <div>
                        <strong>{spec.label}</strong>
                        <small>{spec.desc}</small>
                      </div>
                    </label>
                  ))}
                </div>
              </div>

              <label className="bt-toggle-row">
                <input
                  type="checkbox"
                  checked={computeRobustness}
                  onChange={(e) => setComputeRobustness(e.target.checked)}
                />
                <span>同时输出关键参数 ±20% 稳健性对比</span>
              </label>
            </div>
          </details>

          {(error || notice || dateInvalid) && (
            <div
              className={`bt-feedback ${error || dateInvalid ? "error" : "info"}`}
              role="status"
              aria-live="polite"
            >
              {dateInvalid ? "回测开始日期必须早于结束日期，请重新选择。" : error || notice}
            </div>
          )}
        </aside>

        {/* 右侧主成绩单与多页签分析画布（TradingView Strategy Tester 风格） */}
        <section className="bt-main-stage" aria-label="回测成绩单与复盘图表">
          {agentActions.length > 0 && (() => {
            const latest = agentActions[agentActions.length - 1];
            const actionLabel = WORKBENCH_ACTION_LABELS[latest.action] ?? latest.action;
            return (
              <section
                className={`bt-agent-live-bar ${latest.status === "error" ? "is-error" : ""}`}
                aria-label="本机 Agent 实时操控记录"
                aria-live="polite"
              >
                <div className="bt-agent-live-main">
                  <div className="bt-agent-live-left">
                    <span className="bt-agent-pulse" aria-hidden="true" />
                    <span className="bt-agent-actor-pill">
                      <Bot size={13} aria-hidden="true" />
                      <span>{latest.actor}</span>
                    </span>
                    <span className="bt-agent-action-tag">{actionLabel}</span>
                    <span className="bt-agent-summary">{latest.summary}</span>
                  </div>
                  <div className="bt-agent-live-right">
                    <span className="bt-agent-meta tabular">
                      #{latest.revision} · {latest.duration_ms} ms · {fmtClockTime(latest.timestamp)}
                    </span>
                    <button
                      type="button"
                      className="bt-agent-toggle-btn"
                      onClick={() => setAgentBarExpanded((v) => !v)}
                    >
                      <span>记录 ({agentActions.length})</span>
                      {agentBarExpanded ? (
                        <ChevronUp size={13} aria-hidden="true" />
                      ) : (
                        <ChevronDown size={13} aria-hidden="true" />
                      )}
                    </button>
                    <button
                      type="button"
                      className="bt-icon-del"
                      title="清空 Agent 操作记录"
                      aria-label="清空 Agent 操作记录"
                      onClick={() => void handleClearAgentLog()}
                    >
                      <X size={14} aria-hidden="true" />
                    </button>
                  </div>
                </div>
                {latest.note && <div className="bt-agent-note">说明：{latest.note}</div>}
                {agentBarExpanded && (
                  <ol className="bt-agent-timeline">
                    {[...agentActions].reverse().map((act) => (
                      <li key={act.id} className={act.status === "error" ? "is-error" : ""}>
                        <span className="bt-tl-rev tabular">#{act.revision}</span>
                        <span className="bt-tl-actor">{act.actor}</span>
                        <span className="bt-tl-kind">
                          {WORKBENCH_ACTION_LABELS[act.action] ?? act.action}
                        </span>
                        <span className="bt-tl-summary">
                          {act.summary}
                          {act.note ? `（${act.note}）` : ""}
                        </span>
                        <span className="bt-tl-time tabular">
                          {act.duration_ms} ms · {fmtClockTime(act.timestamp)}
                        </span>
                      </li>
                    ))}
                  </ol>
                )}
              </section>
            );
          })()}

          {!(
            result ||
            externalHorizonSync.matrix ||
            compareResult ||
            stageTab === "horizons" ||
            stageTab === "compare"
          ) ? (
            <div className="bt-empty-stage">
              <TrendingUp size={32} aria-hidden="true" />
              <h2>{running ? "正在按 T+1 开盘价执行零未来函数回测…" : "选择标的、策略与时间区间，一键检验历史收益"}</h2>
              <p>所有指标、波浪拐点与点位锚点均严格单向滚动计算，绝不篡改实盘自选。</p>
            </div>
          ) : (
            <>
              {/* 顶部主视角分页：统一归属下方内容，消除「单次成绩单」与「多方案 PK / 多起点」口径错位 */}
              <div className="bt-stage-tabs" role="tablist" aria-label="回测结果分析分页">
                <button
                  type="button"
                  role="tab"
                  aria-selected={stageTab === "curve"}
                  className={stageTab === "curve" ? "active" : ""}
                  disabled={!result}
                  onClick={() => setStageTab("curve")}
                >
                  <Activity size={14} aria-hidden="true" />
                  <span>收益与回撤曲线</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={stageTab === "replay"}
                  className={stageTab === "replay" ? "active" : ""}
                  disabled={!result?.replay}
                  onClick={() => setStageTab("replay")}
                >
                  <CandleIcon size={14} aria-hidden="true" />
                  <span>K 线买卖复盘</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={stageTab === "horizons"}
                  className={stageTab === "horizons" ? "active" : ""}
                  onClick={() => setStageTab("horizons")}
                >
                  <Grid2x2 size={14} aria-hidden="true" />
                  <span>多起点回测</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={stageTab === "compare"}
                  className={stageTab === "compare" ? "active" : ""}
                  onClick={() => setStageTab("compare")}
                >
                  <GitCompareArrows size={14} aria-hidden="true" />
                  <span>多方案 PK ({pkRuns.length})</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={stageTab === "factors"}
                  className={stageTab === "factors" ? "active" : ""}
                  onClick={() => setStageTab("factors")}
                >
                  <BarChart3 size={14} aria-hidden="true" />
                  <span>因子体检</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={stageTab === "experiments"}
                  className={stageTab === "experiments" ? "active" : ""}
                  onClick={() => setStageTab("experiments")}
                >
                  <History size={14} aria-hidden="true" />
                  <span>实验账本</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={stageTab === "report"}
                  className={stageTab === "report" ? "active" : ""}
                  disabled={!result}
                  onClick={() => setStageTab("report")}
                >
                  <Layers size={14} aria-hidden="true" />
                  <span>专业量化报告</span>
                </button>
              </div>

              {/* 单次方案专属抬头、配方速览条与 4 张核心成绩单（仅在单次视角显示） */}
              {result && (stageTab === "curve" || stageTab === "replay" || stageTab === "report") && (() => {
                const availItems = result.items.filter((it) => it.available);
                const uniqueStrats = new Set(availItems.map((it) => it.strategy_id));
                const isMixedStrat = uniqueStrats.size > 1;
                const displayTitle =
                  isMixedStrat && (!result.name || result.name === result.strategy_name)
                    ? activePortfolio?.name || `分股策略组合（${availItems.length}只）`
                    : result.name;
                const visibleItems = recipeExpanded ? availItems : availItems.slice(0, 5);
                const hiddenCount = Math.max(0, availItems.length - visibleItems.length);
                return (
                  <>
                    <header className="bt-result-header">
                      <div className="bt-result-title">
                        <h2>{displayTitle}</h2>
                        <span className="bt-meta-pill tabular">
                          {result.start_date} ~ {result.end_date}（{result.trading_days} 个交易日）
                        </span>
                        <span className="bt-meta-pill">单边费率 {result.cost_bps} bps</span>
                        <span className="bt-meta-pill">
                          {WEIGHT_MODE_LABELS[result.weight_mode] ?? result.weight_mode} ·{" "}
                          {REBALANCE_LABELS[result.rebalance] ?? result.rebalance}
                        </span>
                        {result.cash_reserve_pct > 0 && (
                          <span className="bt-meta-pill">现金留存 {result.cash_reserve_pct}%</span>
                        )}
                        {result.overlays_enabled.map((ovName) => (
                          <span className="bt-meta-pill accent" key={ovName}>
                            <Check size={12} aria-hidden="true" />
                            {ovName}
                          </span>
                        ))}
                      </div>

                      {/* 方案配方速览条：一眼看清标的、权重与对应策略 */}
                      {availItems.length > 0 && (
                        <div className="bt-recipe-strip" aria-label="当前方案成分配方">
                          <span className="bt-recipe-label">
                            成分配方（{availItems.length} 只{isMixedStrat ? " · 分股策略" : ""}）
                          </span>
                          {!isMixedStrat && (
                            <span className="bt-recipe-strat-pill">
                              策略：{shortStrategyIdName(result.strategy_id, result.strategy_name)}
                            </span>
                          )}
                          <div className="bt-recipe-chips">
                            {visibleItems.map((it) => (
                              <span
                                className="bt-recipe-chip tabular"
                                key={it.symbol}
                                title={`${it.symbol} ${it.name} · 权重 ${it.weight_pct != null ? `${it.weight_pct.toFixed(0)}%` : "—"} · 策略：${it.strategy_name}`}
                              >
                                <strong translate="no">{shortTicker(it.symbol)}</strong>
                                {availItems.length > 1 && it.weight_pct != null && (
                                  <span className="bt-recipe-w">{it.weight_pct.toFixed(0)}%</span>
                                )}
                                {isMixedStrat && (
                                  <span className="bt-recipe-s">
                                    · {shortStrategyIdName(it.strategy_id, it.strategy_name)}
                                  </span>
                                )}
                              </span>
                            ))}
                            {availItems.length > 5 && (
                              <button
                                type="button"
                                className="bt-recipe-more-btn"
                                onClick={() => setRecipeExpanded((v) => !v)}
                              >
                                {recipeExpanded ? "收起" : `+${hiddenCount} 只 · 展开`}
                              </button>
                            )}
                          </div>
                        </div>
                      )}

                      {result.date_adjusted_note && (
                        <div className="bt-warn-inline" role="status">
                          {result.date_adjusted_note}
                        </div>
                      )}
                      {result.data_notes && result.data_notes.length > 0 && (
                        <div className="bt-warn-inline" role="status">
                          {result.data_notes.join("；")}
                        </div>
                      )}
                      {configDirty && (
                        <div className="bt-dirty-banner" role="status">
                          <span>策略、标的或时间区间已调整，当前仍显示上次结果。</span>
                          <button
                            type="button"
                            className="bt-link-btn"
                            disabled={running || dateInvalid}
                            onClick={() => void executeBacktest()}
                          >
                            立即运行更新
                          </button>
                        </div>
                      )}
                      {result.missing_symbols.length > 0 && (
                        <div className="bt-warn-inline">
                          {result.missing_reasons && Object.keys(result.missing_reasons).length > 0
                            ? result.missing_symbols
                                .map((sym) =>
                                  result.missing_reasons?.[sym]
                                    ? `${sym}（${result.missing_reasons[sym]}）`
                                    : sym,
                                )
                                .join("；")
                            : `以下标的暂无足够历史日线已跳过：${result.missing_symbols.join("、")}`}
                        </div>
                      )}
                    </header>

                    {/* 首屏 4 张大白话成绩单卡 */}
                    <div className="bt-kpi-grid">
                      <article
                        className="bt-kpi-card"
                        title={`策略累计 ${fmtPct(result.headline.total_return_pct, 1)}；相对一直持有 ${fmtPct(result.headline.excess_vs_buy_hold_pct, 1)}，相对 ${result.benchmark_label} ${fmtPct(result.headline.excess_vs_benchmark_pct, 1)}`}
                      >
                        <div className="bt-kpi-label">策略累计收益</div>
                        <div className={`bt-kpi-value tabular ${toneClass(result.headline.total_return_pct)}`}>
                          {fmtPct(result.headline.total_return_pct, 1)}
                        </div>
                        <div className="bt-kpi-sub tabular">
                          <span>年化 {fmtPct(result.headline.cagr_pct, 1)}</span>
                          <span>·</span>
                          <span>一直持有 {fmtPct(result.headline.buy_hold_total_return_pct, 1)}</span>
                        </div>
                        <div className="bt-kpi-foot tabular">
                          同期{shortBenchmarkName(result.benchmark_label)}{" "}
                          {fmtPct(result.headline.benchmark_total_return_pct, 1)}
                        </div>
                      </article>

                      <article
                        className="bt-kpi-card"
                        title="最大回撤：净值从高点回落到低点的最大跌幅；最长套牢：跌破前高到重新回本的最长交易日数；夏普越高代表每份波动换来的收益越高（>1 较优）"
                      >
                        <div className="bt-kpi-label">最大回撤</div>
                        <div className="bt-kpi-value tabular tone-text-danger">
                          {fmtPct(result.headline.max_drawdown_pct, 1, false)}
                        </div>
                        <div className="bt-kpi-sub tabular">
                          <span>最长套牢 {result.headline.max_underwater_days} 个交易日</span>
                        </div>
                        <div className="bt-kpi-foot tabular">
                          平均仓位 {result.trade_stats.avg_exposure_pct.toFixed(0)}% · 夏普{" "}
                          {fmtNum(result.metrics.sharpe, 2)}
                        </div>
                      </article>

                      <article
                        className="bt-kpi-card"
                        title={`胜率：盈利笔数占比；盈亏比：平均每笔盈利 ÷ 平均每笔亏损（>1.5 较佳）；手续费按单边 ${result.cost_bps} bps 估算`}
                      >
                        <div className="bt-kpi-label">买卖统计</div>
                        <div className="bt-kpi-value tabular">
                          {result.headline.trade_count}
                          <small> 笔</small>
                        </div>
                        <div className="bt-kpi-sub tabular">
                          <span>胜率 {fmtPct(result.headline.win_rate_pct, 1, false)}</span>
                          <span>·</span>
                          <span>盈亏比 {fmtNum(result.headline.payoff_ratio, 2)}</span>
                        </div>
                        <div className="bt-kpi-foot tabular">
                          平均持股{" "}
                          {result.headline.avg_hold_days != null
                            ? `${result.headline.avg_hold_days.toFixed(0)} 天`
                            : "—"}{" "}
                          · 手续费 {result.trade_stats.cost_drag_pct.toFixed(2)}%
                        </div>
                      </article>

                      <article
                        className="bt-kpi-card"
                        title={`将回测按时间分为前 2/3（早期）和后 1/3（近期）对比，检验策略是否近期失效。${result.split_diagnosis.summary || ""}`}
                      >
                        <div className="bt-kpi-label">近期是否依然有效</div>
                        <div className="bt-kpi-badge-wrap">
                          <span className={`bt-split-badge tone-${result.headline.split_tone}`}>
                            {SPLIT_STATUS_LABELS[result.headline.split_status] ?? result.headline.split_label}
                          </span>
                        </div>
                        <div className="bt-kpi-sub">
                          {result.split_diagnosis.in_sample && result.split_diagnosis.out_sample ? (
                            <span className="tabular">
                              前段年化 {fmtPct(result.split_diagnosis.in_sample.cagr_pct, 1)} → 近段{" "}
                              {fmtPct(result.split_diagnosis.out_sample.cagr_pct, 1)}
                            </span>
                          ) : (
                            <span>需满 90 个交易日才拆段对比</span>
                          )}
                        </div>
                        <div className="bt-kpi-foot">
                          {result.split_diagnosis.split_date
                            ? `近段：${result.split_diagnosis.split_date} 起（后 1/3）`
                            : "当前区间交易日不足"}
                        </div>
                      </article>
                    </div>
                  </>
                );
              })()}

              {/* 分页 1：收益与回撤曲线 + 真实资金/每日仓位堆叠/脚本自定义指标副图 */}
              {stageTab === "curve" && result && (
                <>
                  <section className="bt-chart-card">
                    <div className="bt-card-bar">
                      <div className="bt-card-title">
                        <Activity size={16} aria-hidden="true" />
                        <h3>
                          {curveSubMode === "equity" ? "累计收益对比曲线" : "历史回撤水下图"}
                        </h3>
                      </div>
                      <div className="bt-seg-tabs" role="tablist" aria-label="收益图表子视图">
                        <button
                          type="button"
                          role="tab"
                          aria-selected={curveSubMode === "equity"}
                          className={curveSubMode === "equity" ? "active" : ""}
                          onClick={() => setCurveSubMode("equity")}
                        >
                          收益对比
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={curveSubMode === "drawdown"}
                          className={curveSubMode === "drawdown" ? "active" : ""}
                          onClick={() => setCurveSubMode("drawdown")}
                        >
                          回撤水下
                        </button>
                      </div>
                    </div>
                    <BacktestChart
                      result={result}
                      compareResult={compareResult}
                      mode={curveSubMode}
                      theme={theme}
                      isMobile={isMobile}
                    />
                  </section>
                  <WeightStackChart
                    weightsHistory={result.weights_history}
                    plotSeries={result.plot_series}
                    capitalSummary={result.capital_summary}
                    theme={theme === "dark" ? "dark" : "light"}
                    reverse={reverse}
                    isMobile={isMobile}
                  />
                </>
              )}

              {/* 分页 2：单股 K 线买卖复盘 */}
              {stageTab === "replay" && result?.replay && (
                <section className="bt-chart-card">
                  <div className="bt-card-bar">
                    <div className="bt-card-title">
                      <CandleIcon size={16} aria-hidden="true" />
                      <h3>单股 K 线买卖复盘</h3>
                      <div className="bt-replay-symbols">
                        {result.items
                          .filter((it) => it.available)
                          .map((it) => (
                            <button
                              key={it.symbol}
                              type="button"
                              disabled={running}
                              className={`bt-chip-btn ${result.replay?.symbol === it.symbol ? "active" : ""}`}
                              onClick={() => handleSwitchReplaySymbol(it.symbol)}
                            >
                              <span translate="no">{it.symbol}</span>
                            </button>
                          ))}
                      </div>
                    </div>
                    <div className="bt-layer-toggles">
                      <button
                        type="button"
                        className={`bt-chip-btn ${showMa ? "active" : ""}`}
                        onClick={() => setShowMa((v) => !v)}
                      >
                        均线
                      </button>
                      <button
                        type="button"
                        className={`bt-chip-btn ${showChannel ? "active" : ""}`}
                        onClick={() => setShowChannel((v) => !v)}
                      >
                        波浪通道
                      </button>
                      <button
                        type="button"
                        className={`bt-chip-btn ${showLevels ? "active" : ""}`}
                        onClick={() => setShowLevels((v) => !v)}
                      >
                        参考点位
                      </button>
                      {onJumpMonitor && (
                        <button
                          type="button"
                          className="bt-link-btn"
                          onClick={() => onJumpMonitor(result.replay!.symbol)}
                        >
                          去看板详查
                        </button>
                      )}
                    </div>
                  </div>

                  <SignalReplayChart
                    symbol={result.replay.symbol}
                    bars={result.replay.bars}
                    events={result.replay.events}
                    showChannel={showChannel}
                    showLevels={showLevels}
                    showMa={showMa}
                    theme={theme}
                    reverse={reverse}
                    isMobile={isMobile}
                  />

                  <div className="bt-replay-legend">
                    <span>
                      <i className="bt-dot b" /> B = 次日开盘买入
                    </span>
                    <span>
                      <i className="bt-dot s" /> S = 次日开盘卖出/止盈
                    </span>
                    <span>
                      <i className="bt-dot x" /> X = 触发止损退出（悬浮 K 线查看每笔依据）
                    </span>
                    {result.replay.open_position && (
                      <span className="bt-open-pos-tag tabular">
                        期末仍在仓：自 {result.replay.open_position.entry_date} @{" "}
                        {result.replay.open_position.entry_price.toFixed(2)}（
                        {result.replay.open_position.unrealized_pnl_pct >= 0 ? "浮盈" : "浮亏"}{" "}
                        {fmtPct(result.replay.open_position.unrealized_pnl_pct, 1)}）
                      </span>
                    )}
                  </div>
                </section>
              )}

              {/* 分页 2.5：多起点多周期回测矩阵 */}
              {stageTab === "horizons" && (
                <HorizonMatrixView
                  api={api}
                  symbols={items.map((it) => it.symbol)}
                  strategyId={strategyId}
                  strategyName={
                    activeStrategy ? shortStrategyTitle(activeStrategy) : strategyId
                  }
                  strategyParams={strategyParams}
                  overlays={overlays}
                  defaultCostBps={costBps}
                  startDate={startDate}
                  endDate={endDate}
                  externalMatrix={externalHorizonSync.matrix}
                  externalRevision={externalHorizonSync.revision}
                  externalHorizonMonths={externalHorizonSync.months}
                  externalWindowMode={externalHorizonSync.mode}
                  onJumpReplay={handleJumpFromHorizon}
                  onPrefillDraft={handlePrefillDraftFromHorizon}
                />
              )}

              {/* 分页 4：20 因子横截面与分板块集中度体检 */}
              {stageTab === "factors" && (
                <FactorAuditView
                  api={api as <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>}
                  symbols={items.map((it) => it.symbol)}
                  theme={theme === "dark" ? "dark" : "light"}
                  cachedResult={factorAuditCache}
                  onResultChange={setFactorAuditCache}
                  externalResult={externalFactorSync.result}
                  externalRevision={externalFactorSync.revision}
                />
              )}

              {/* 分页 5：本地研究实验账本（Agent / 用户迭代历史 + 一键 PK 与回滚） */}
              {stageTab === "experiments" && (
                <ExperimentLedgerView
                  api={api as <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>}
                  refreshToken={expRefreshToken}
                  onCompareResult={(cmp) => {
                    setCompareResult(cmp);
                    setStageTab("compare");
                  }}
                  onRollbackCode={handleRollbackExperiment}
                />
              )}

              {/* 分页 3：多方案同屏 PK（独立抬头 + 方案配方卡 + 一键载入深挖） */}
              {stageTab === "compare" && (
                <section className="bt-chart-card bt-pk-stage">
                  <div className="bt-card-bar">
                    <div className="bt-card-title">
                      <GitCompareArrows size={16} aria-hidden="true" />
                      <h3>多方案同屏 PK</h3>
                      {compareResult?.available && compareResult.start_date && compareResult.end_date && (
                        <span className="bt-meta-pill tabular">
                          共同对比区间：{compareResult.start_date} ~ {compareResult.end_date}（
                          {compareResult.trading_days} 交易日）
                        </span>
                      )}
                    </div>
                    <div className="bt-pk-head-actions">
                      <button
                        type="button"
                        className="bt-link-btn"
                        disabled={running || comparing || !items.length}
                        onClick={() => void handleAddToCompare()}
                      >
                        + 加入当前配置
                      </button>
                      {pkRuns.length > 0 && (
                        <button
                          type="button"
                          className="bt-link-btn"
                          disabled={comparing}
                          onClick={handleClearPk}
                        >
                          清空队列
                        </button>
                      )}
                    </div>
                  </div>
                  {!compareResult?.available || !compareResult.series ? (
                    <div className="bt-pk-empty">
                      <p>
                        点击顶栏「PK」按钮，将至少 <strong>2 套</strong>不同策略、标的或增强开关组合加入队列，即可在同一起止区间下对比净值曲线与核心指标。
                      </p>
                      {pkRuns.length === 1 && (
                        <p className="bt-muted-note">
                          当前队列已有 1 套方案（{pkRuns[0].label}），切换一个策略或标的后再点一次「PK」即可生成对照图。
                        </p>
                      )}
                    </div>
                  ) : (
                    <>
                      {/* 方案配方对比卡（与折线颜色 1:1 对应，支持展开明细与一键载入深挖） */}
                      <div className="bt-pk-cards" aria-label="参与对比的方案配方卡">
                        {compareResult.series.map((row, idx) => {
                          const runIdx = row.orig_index ?? idx;
                          const matchedRun = pkRuns[runIdx];
                          const pl = matchedRun?.payload;
                          const color = COMPARE_PALETTE[idx % COMPARE_PALETTE.length];
                          const plItems = pl?.items ?? [];
                          const hasMixed = plItems.some((it) => Boolean(it.strategy_id));
                          const ovMap = new Map((catalog?.overlays ?? []).map((o) => [o.key, o.label]));
                          const enabledOvs = pl?.overlays
                            ? (Object.entries(pl.overlays) as [keyof BacktestOverlayOptions, boolean][])
                                .filter(([, on]) => Boolean(on))
                                .map(([k]) => ovMap.get(k) ?? String(k))
                            : [];
                          const weightSum = plItems.reduce(
                            (acc, it) => acc + (Number.isFinite(it.weight) && it.weight > 0 ? it.weight : 0),
                            0,
                          );
                          return (
                            <article
                              className="bt-pk-card"
                              key={`${row.label}-${idx}`}
                              style={{ borderTopColor: color }}
                            >
                              <div className="bt-pk-card-head">
                                <div className="bt-pk-card-name">
                                  <i className="bt-pk-swatch" style={{ background: color }} aria-hidden="true" />
                                  <strong title={row.label}>{row.label}</strong>
                                </div>
                                <div className="bt-pk-card-btns">
                                  {matchedRun && (
                                    <button
                                      type="button"
                                      className="bt-link-btn"
                                      onClick={() => handleLoadPkRun(matchedRun)}
                                      title="将这套方案载入左侧配置并打开单次详情与 K 线复盘"
                                    >
                                      载入深挖
                                    </button>
                                  )}
                                  <button
                                    type="button"
                                    className="bt-icon-del"
                                    aria-label={`从 PK 移除 ${row.label}`}
                                    onClick={() => void handleRemovePk(runIdx)}
                                  >
                                    <X size={13} aria-hidden="true" />
                                  </button>
                                </div>
                              </div>

                              <div className="bt-pk-card-kpis tabular">
                                <span>
                                  累计{" "}
                                  <b className={toneClass(row.total_return_pct)}>
                                    {fmtPct(row.total_return_pct, 1)}
                                  </b>
                                </span>
                                <span>
                                  年化 <b>{fmtPct(row.cagr_pct, 1)}</b>
                                </span>
                                <span>
                                  回撤 <b className="tone-text-danger">{fmtPct(row.max_drawdown_pct, 1, false)}</b>
                                </span>
                                <span>
                                  夏普 <b>{fmtNum(row.sharpe, 2)}</b>
                                </span>
                              </div>

                              {pl && (
                                <div className="bt-pk-card-meta">
                                  <span>
                                    {plItems.length} 只 · {WEIGHT_MODE_LABELS[pl.weight_mode] ?? pl.weight_mode} ·{" "}
                                    {REBALANCE_LABELS[pl.rebalance] ?? pl.rebalance}
                                  </span>
                                  {enabledOvs.length > 0 && (
                                    <span className="bt-pk-ov-tag">+{enabledOvs.join(" / ")}</span>
                                  )}
                                </div>
                              )}

                              {pl && plItems.length > 0 && (
                                <details className="bt-pk-recipe-details">
                                  <summary>
                                    查看成分配方（
                                    {plItems
                                      .slice(0, 3)
                                      .map((it) => shortTicker(it.symbol))
                                      .join("、")}
                                    {plItems.length > 3 ? ` 等 ${plItems.length} 只` : ""}）
                                  </summary>
                                  <div className="bt-pk-recipe-body">
                                    <ul className="bt-pk-item-list">
                                      {plItems.map((it) => {
                                        const pct =
                                          pl.weight_mode === "equal"
                                            ? Math.round(100 / plItems.length)
                                            : pl.weight_mode === "custom"
                                              ? Math.round(
                                                  (weightSum > 1.005 ? it.weight / weightSum : it.weight) * 100,
                                                )
                                              : null;
                                        const strat = shortStrategyIdName(
                                          hasMixed && it.strategy_id ? it.strategy_id : pl.strategy_id,
                                          row.strategy_name,
                                        );
                                        return (
                                          <li key={it.symbol} className="tabular">
                                            <strong translate="no">{shortTicker(it.symbol)}</strong>
                                            <span>{pct != null ? `${pct}%` : "按波动倒数"}</span>
                                            <em>{strat}</em>
                                          </li>
                                        );
                                      })}
                                    </ul>
                                  </div>
                                </details>
                              )}
                            </article>
                          );
                        })}
                      </div>

                      <BacktestChart
                        result={result}
                        compareResult={compareResult}
                        mode="compare"
                        theme={theme}
                        isMobile={isMobile}
                      />

                      <div className="bt-table-wrap">
                        <table className="bt-table">
                          <thead>
                            <tr>
                              <th>方案与配方</th>
                              <th>累计收益</th>
                              <th>年化</th>
                              <th>最大回撤</th>
                              <th>夏普</th>
                              <th>交易 / 胜率</th>
                              <th>近期表现</th>
                              <th>操作</th>
                            </tr>
                          </thead>
                          <tbody>
                            {compareResult.series.map((row, idx) => {
                              const runIdx = row.orig_index ?? idx;
                              const matchedRun = pkRuns[runIdx];
                              const pl = matchedRun?.payload;
                              const color = COMPARE_PALETTE[idx % COMPARE_PALETTE.length];
                              const recipeLine = pl
                                ? `${pl.items.length}只（${pl.items
                                    .slice(0, 4)
                                    .map((it) => shortTicker(it.symbol))
                                    .join("/")}）· ${REBALANCE_LABELS[pl.rebalance] ?? pl.rebalance}`
                                : row.strategy_name;
                              return (
                                <tr key={`${row.label}-${idx}`}>
                                  <td>
                                    <div className="bt-pk-tbl-name">
                                      <i className="bt-pk-swatch" style={{ background: color }} aria-hidden="true" />
                                      <div>
                                        <strong>{row.label}</strong>
                                        <div className="bt-pk-tbl-sub">{recipeLine}</div>
                                      </div>
                                    </div>
                                  </td>
                                  <td className={`tabular ${toneClass(row.total_return_pct)}`}>
                                    {fmtPct(row.total_return_pct, 1)}
                                  </td>
                                  <td className={`tabular ${toneClass(row.cagr_pct)}`}>
                                    {fmtPct(row.cagr_pct, 1)}
                                  </td>
                                  <td className="tabular tone-text-danger">
                                    {fmtPct(row.max_drawdown_pct, 1, false)}
                                  </td>
                                  <td className="tabular">{fmtNum(row.sharpe, 2)}</td>
                                  <td className="tabular">
                                    {row.trade_count} 笔 / {fmtPct(row.win_rate_pct, 0, false)}
                                  </td>
                                  <td>
                                    <span className={`bt-split-badge tone-${row.split_tone}`}>
                                      {row.split_label.replace("样本外", "近期")}
                                    </span>
                                  </td>
                                  <td>
                                    <div className="bt-pk-row-actions">
                                      {matchedRun && (
                                        <button
                                          type="button"
                                          className="bt-link-btn"
                                          onClick={() => handleLoadPkRun(matchedRun)}
                                        >
                                          载入
                                        </button>
                                      )}
                                      <button
                                        type="button"
                                        className="bt-link-btn"
                                        onClick={() => void handleRemovePk(runIdx)}
                                      >
                                        移除
                                      </button>
                                    </div>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </>
                  )}
                </section>
              )}

              {/* 分页 4：专业量化体检报告 */}
              {stageTab === "report" && result && (
                <section className="bt-chart-card">
                  <div className="bt-card-bar">
                    <div className="bt-card-title">
                      <Layers size={16} aria-hidden="true" />
                      <h3>专业量化体检报告</h3>
                    </div>
                    <div className="bt-seg-tabs" role="tablist" aria-label="专业体检子标签">
                      <button
                        type="button"
                        role="tab"
                        aria-selected={proTab === "metrics"}
                        className={proTab === "metrics" ? "active" : ""}
                        onClick={() => setProTab("metrics")}
                      >
                        风险与 CAPM
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={proTab === "monthly"}
                        className={proTab === "monthly" ? "active" : ""}
                        onClick={() => setProTab("monthly")}
                      >
                        月度热力
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={proTab === "overlays"}
                        className={proTab === "overlays" ? "active" : ""}
                        onClick={() => setProTab("overlays")}
                      >
                        增强归因 ({result.marginal_overlays.length})
                      </button>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={proTab === "trades"}
                        className={proTab === "trades" ? "active" : ""}
                        onClick={() => setProTab("trades")}
                      >
                        成交明细 ({result.trades.length})
                      </button>
                    </div>
                  </div>

                  {proTab === "metrics" && (
                    <div className="bt-pro-grid">
                      <div className="bt-stat-group">
                        <h4>风险与收益效率</h4>
                        <dl className="bt-dl tabular">
                          <div>
                            <dt>年化波动 / 下行波动</dt>
                            <dd>
                              {fmtPct(result.metrics.ann_vol_pct, 1, false)} /{" "}
                              {fmtPct(result.metrics.downside_vol_pct, 1, false)}
                            </dd>
                          </div>
                          <div>
                            <dt>Sharpe / Sortino / Calmar</dt>
                            <dd>
                              {fmtNum(result.metrics.sharpe)} / {fmtNum(result.metrics.sortino)} /{" "}
                              {fmtNum(result.metrics.calmar)}
                            </dd>
                          </div>
                          <div>
                            <dt>日度 95% VaR / CVaR</dt>
                            <dd>
                              {fmtPct(result.metrics.var95_pct, 2, false)} /{" "}
                              {fmtPct(result.metrics.cvar95_pct, 2, false)}
                            </dd>
                          </div>
                          <div>
                            <dt>Sharpe t 统计量 / PSR 置信度</dt>
                            <dd>
                              {fmtNum(result.metrics.sharpe_t_stat)} /{" "}
                              {fmtPct(result.metrics.psr_pct, 1, false)}
                            </dd>
                          </div>
                          <div>
                            <dt>收益偏度 / Profit Factor</dt>
                            <dd>
                              {fmtNum(result.metrics.skew)} /{" "}
                              {fmtNum(result.trade_stats.profit_factor)}
                            </dd>
                          </div>
                        </dl>
                      </div>

                      <div className="bt-stat-group">
                        <h4>相对基准 CAPM 与换手</h4>
                        <dl className="bt-dl tabular">
                          <div>
                            <dt>年化 Alpha / Beta / R²</dt>
                            <dd>
                              {fmtPct(result.metrics.alpha_pct, 2)} / {fmtNum(result.metrics.beta)} /{" "}
                              {fmtNum(result.metrics.r_squared, 3)}
                            </dd>
                          </div>
                          <div>
                            <dt>下行 Beta / 跟踪误差 / IR</dt>
                            <dd>
                              {fmtNum(result.metrics.downside_beta)} /{" "}
                              {fmtPct(result.metrics.tracking_error_pct, 1, false)} /{" "}
                              {fmtNum(result.metrics.info_ratio)}
                            </dd>
                          </div>
                          <div>
                            <dt>上行捕获 / 下行捕获</dt>
                            <dd>
                              {fmtPct(result.metrics.up_capture_pct, 1, false)} /{" "}
                              {fmtPct(result.metrics.down_capture_pct, 1, false)}
                            </dd>
                          </div>
                          <div>
                            <dt>年化换手率 / 单笔期望</dt>
                            <dd>
                              {result.trade_stats.ann_turnover_pct.toFixed(1)}% /{" "}
                              {fmtPct(result.trade_stats.expectancy_pct, 2)}
                            </dd>
                          </div>
                          <div>
                            <dt>样本内 vs 样本外 Sharpe</dt>
                            <dd>
                              {fmtNum(result.split_diagnosis.in_sample?.sharpe)} vs{" "}
                              {fmtNum(result.split_diagnosis.out_sample?.sharpe)}
                            </dd>
                          </div>
                        </dl>
                      </div>

                      {result.robustness.length > 0 && (
                        <div className="bt-stat-group bt-stat-span">
                          <h4>关键参数 ±20% 稳健性体检（检验是否对参数过度敏感）</h4>
                          <div className="bt-table-wrap">
                            <table className="bt-table">
                              <thead>
                                <tr>
                                  <th>偏移</th>
                                  <th>参数值</th>
                                  <th>年化 CAGR</th>
                                  <th>最大回撤</th>
                                  <th>Sharpe</th>
                                </tr>
                              </thead>
                              <tbody>
                                {result.robustness.map((r) => (
                                  <tr key={r.shift}>
                                    <td>
                                      <strong>{r.shift}</strong>
                                    </td>
                                    <td className="tabular">{r.value}</td>
                                    <td className={`tabular ${toneClass(r.cagr_pct)}`}>
                                      {fmtPct(r.cagr_pct, 1)}
                                    </td>
                                    <td className="tabular tone-text-danger">
                                      {fmtPct(r.max_drawdown_pct, 1, false)}
                                    </td>
                                    <td className="tabular">{fmtNum(r.sharpe)}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}
                    </div>
                  )}

                  {proTab === "monthly" && (
                    <div className="bt-table-wrap">
                      <table className="bt-table bt-monthly-table">
                        <thead>
                          <tr>
                            <th>年份</th>
                            {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map((m) => (
                              <th key={m}>{m}月</th>
                            ))}
                            <th>全年</th>
                          </tr>
                        </thead>
                        <tbody>
                          {result.monthly_matrix.map((row) => (
                            <tr key={row.year}>
                              <td>
                                <strong>{row.year}</strong>
                              </td>
                              {row.months.map((val, idx) => (
                                <td
                                  key={idx}
                                  className={`tabular bt-heat-cell ${val == null ? "" : val > 0 ? "pos" : val < 0 ? "neg" : ""}`}
                                >
                                  {val == null ? "—" : `${val > 0 ? "+" : ""}${val.toFixed(1)}%`}
                                </td>
                              ))}
                              <td className={`tabular ${toneClass(row.ytd_pct)}`}>
                                <strong>{fmtPct(row.ytd_pct, 1)}</strong>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}

                  {proTab === "overlays" && (
                    <div>
                      {result.marginal_overlays.length === 0 ? (
                        <p className="bt-muted-note">
                          当前未开启任何学术或宏观增强开关。在左侧「参数、基准与增强开关」中勾选任意项并重新运行，即可对照查看每项增强在样本内外的真实边际贡献。
                        </p>
                      ) : (
                        <div className="bt-table-wrap">
                          <table className="bt-table">
                            <thead>
                              <tr>
                                <th>增强项</th>
                                <th>分类</th>
                                <th>Δ年化 CAGR</th>
                                <th>Δ最大回撤</th>
                                <th>ΔSharpe</th>
                                <th>样本内 ΔSR</th>
                                <th>样本外 ΔSR</th>
                                <th>Δ年化换手</th>
                              </tr>
                            </thead>
                            <tbody>
                              {result.marginal_overlays.map((row) => (
                                <tr key={row.key}>
                                  <td>
                                    <strong>{row.label}</strong>
                                  </td>
                                  <td>{row.group}</td>
                                  <td className={`tabular ${toneClass(row.delta_cagr_pct)}`}>
                                    {fmtPct(row.delta_cagr_pct, 2)}
                                  </td>
                                  <td className={`tabular ${toneClass(row.delta_max_dd_pct)}`}>
                                    {fmtPct(row.delta_max_dd_pct, 2)}
                                  </td>
                                  <td className={`tabular ${toneClass(row.delta_sharpe)}`}>
                                    {row.delta_sharpe != null
                                      ? `${row.delta_sharpe > 0 ? "+" : ""}${row.delta_sharpe.toFixed(2)}`
                                      : "—"}
                                  </td>
                                  <td className={`tabular ${toneClass(row.in_sample_delta_sharpe)}`}>
                                    {row.in_sample_delta_sharpe != null
                                      ? `${row.in_sample_delta_sharpe > 0 ? "+" : ""}${row.in_sample_delta_sharpe.toFixed(2)}`
                                      : "—"}
                                  </td>
                                  <td className={`tabular ${toneClass(row.out_sample_delta_sharpe)}`}>
                                    {row.out_sample_delta_sharpe != null
                                      ? `${row.out_sample_delta_sharpe > 0 ? "+" : ""}${row.out_sample_delta_sharpe.toFixed(2)}`
                                      : "—"}
                                  </td>
                                  <td className="tabular">
                                    {row.delta_turnover_pct != null
                                      ? `${row.delta_turnover_pct > 0 ? "+" : ""}${row.delta_turnover_pct.toFixed(1)}%`
                                      : "—"}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}
                      {result.macro_vintage_note && (
                        <p className="bt-muted-note">{result.macro_vintage_note}</p>
                      )}
                    </div>
                  )}

                  {proTab === "trades" && (
                    <div className="bt-table-wrap">
                      {result.trades.length === 0 ? (
                        <p className="bt-muted-note">
                          当前区间内暂无已平仓交易记录（可能全程持仓未触发退出，或策略未触发入场条件）。
                        </p>
                      ) : (
                        <table className="bt-table">
                          <thead>
                            <tr>
                              <th>标的</th>
                              <th>买入日 / 开盘价</th>
                              <th>退出日 / 开盘价</th>
                              <th>持有</th>
                              <th>净盈亏</th>
                              <th>触发原因</th>
                            </tr>
                          </thead>
                          <tbody>
                            {result.trades
                              .slice()
                              .reverse()
                              .map((tr, idx) => (
                                <tr key={`${tr.symbol}-${tr.entry_date}-${idx}`}>
                                  <td translate="no">
                                    <strong>{tr.symbol}</strong>
                                  </td>
                                  <td className="tabular">
                                    {tr.entry_date} · {tr.entry_price.toFixed(2)}
                                  </td>
                                  <td className="tabular">
                                    {tr.exit_date} · {tr.exit_price.toFixed(2)}{" "}
                                    <span className={`bt-kind-tag ${tr.exit_kind === "X" ? "x" : "s"}`}>
                                      {tr.exit_kind === "X" ? "止损" : "卖出"}
                                    </span>
                                  </td>
                                  <td className="tabular">{tr.hold_days} 天</td>
                                  <td className={`tabular ${toneClass(tr.pnl_pct)}`}>
                                    <strong>{fmtPct(tr.pnl_pct, 2)}</strong>
                                  </td>
                                  <td className="bt-reason-cell">
                                    <div>买：{tr.entry_reason}</div>
                                    <div>出：{tr.exit_reason}</div>
                                  </td>
                                </tr>
                              ))}
                          </tbody>
                        </table>
                      )}
                    </div>
                  )}
                </section>
              )}

              {/* 底部常驻透明边界声明 */}
              {result?.disclaimer && <footer className="bt-disclaimer">{result.disclaimer}</footer>}
            </>
          )}
        </section>
      </div>
    </div>
  );
}
