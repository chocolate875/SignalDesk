import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Bot,
  Calendar,
  Code2,
  GitCompareArrows,
  Grid2x2,
  History,
  Loader2,
  Play,
  RotateCcw,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  X,
} from "lucide-react";
import { BacktestChart } from "./BacktestChart";
import { BufferedNumberInput, NumericFieldRegistry } from "./BufferedNumberInput";
import ExperimentLedgerView from "./ExperimentLedgerView";
import { ExecutionDetails, ExecutionFills } from "./ExecutionFills";
import { HorizonMatrixView } from "./HorizonMatrixView";
import PythonScriptPanel, { type ScriptLoadedEvent } from "./PythonScriptPanel";
import WeightStackChart from "./WeightStackChart";
import type {
  BacktestCompareResult,
  BacktestOverlayOptions,
  BacktestResult,
  BenchmarkId,
  CausalityCheckResult,
  ConfigFieldSource,
  ExperimentRecord,
  FeeModelId,
  HorizonMatrixResult,
  HorizonWindowMode,
  ScriptConfigError,
  ScriptDeclaredConfig,
  ShareRoundingMode,
  SlippageMode,
  WorkbenchMeta,
} from "./types";
import type { ComputeJobsController } from "./useComputeJobs";

type ApiFn = <T = Record<string, unknown>>(
  path: string,
  init?: RequestInit & { timeoutMs?: number },
) => Promise<T>;

type DatePreset = "6m" | "1y" | "2y" | "3y" | "ytd" | "all" | "custom";
type ScriptStageTab = "curve" | "horizons" | "experiments" | "compare" | "report";
type PanelFieldKey =
  | "initial_capital"
  | "fee_model"
  | "cost_bps"
  | "share_rounding"
  | "slippage_mode"
  | "slippage_bps"
  | "benchmark"
  | "use_dtb3_rf"
  | "cash_interest";
type FieldSourceMode = "script" | "override";

type Props = {
  dataMode?: string;
  active: boolean;
  api: ApiFn;
  theme: "light" | "dark";
  reverse: boolean;
  isMobile?: boolean;
  workbenchMeta?: WorkbenchMeta | null;
  computeJobs?: ComputeJobsController;
  notify?: (msg: string) => void;
  jumpSignal?: { seq: number; stageTab?: string } | null;
  agentApiEnabled?: boolean;
  onOpenAgentSettings?: () => void;
};



const SYSTEM_DEFAULT_CONFIG = {
  initial_capital: 5000,
  fee_model: "longbridge" as FeeModelId,
  cost_bps: 10,
  share_rounding: "lot" as ShareRoundingMode,
  slippage_mode: "none" as SlippageMode,
  slippage_bps: 0,
  benchmark: "SPY.US" as BenchmarkId,
  use_dtb3_rf: false,
  cash_interest: false,
};

const INITIAL_FIELD_MODES: Record<PanelFieldKey, FieldSourceMode> = {
  initial_capital: "script",
  fee_model: "script",
  cost_bps: "script",
  share_rounding: "script",
  slippage_mode: "script",
  slippage_bps: "script",
  benchmark: "script",
  use_dtb3_rf: "script",
  cash_interest: "script",
};

const FEE_LABELS: Record<string, string> = {
  longbridge: "长桥香港标准费率",
  longbridge_promo: "长桥香港免佣档",
  fixed_bps: "固定基点",
  auto: "通用按市场匹配",
  us_tiered: "美股通用阶梯",
  hk_tiered: "港股通用阶梯",
  cn_a_share: "A股通用费率",
  custom: "自定义费率",
};

const ROUNDING_LABELS: Record<string, string> = {
  lot: "整股/整手（禁碎股）",
  whole: "全市场整股",
  fractional: "碎股连续",
};

const SLIPPAGE_LABELS: Record<string, string> = {
  none: "无额外滑点",
  fixed_bps: "固定基点滑点",
  amihud: "Amihud 流动性冲击",
};

const BENCHMARK_LABELS: Record<string, string> = {
  "SPY.US": "标普 500 (SPY)",
  "QQQ.US": "纳指 100 (QQQ)",
  "60_40": "股债 60/40",
};

function normalizeDisplayTicker(raw: string): string {
  const s = raw.trim().toUpperCase();
  if (!s) return "";
  if (s.includes(".")) return s;
  if (/^\d{1,5}$/.test(s)) return `${s.padStart(5, "0")}.HK`;
  if (/^\d{6}$/.test(s)) return s.startsWith("6") ? `${s}.SH` : `${s}.SZ`;
  return `${s}.US`;
}

function parseSimpleDict(body: string): Record<string, number> {
  const out: Record<string, number> = {};
  const re = /["']([a-zA-Z0-9_]+)["']\s*:\s*(-?\d+(?:\.\d+)?)/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(body)) !== null) {
    const n = Number(m[2]);
    if (Number.isFinite(n)) out[m[1].toLowerCase()] = n;
  }
  return out;
}

function parseScriptMetaFromCode(code: string): {
  universe: string[];
  config: ScriptDeclaredConfig;
} {
  const universe: string[] = [];
  const uMatch = code.match(/(?:^|\n)\s*UNIVERSE\s*=\s*[\[(]([\s\S]*?)[\])]/);
  if (uMatch) {
    const strRe = /["']([^"'\n]+)["']/g;
    let m: RegExpExecArray | null;
    while ((m = strRe.exec(uMatch[1])) !== null) {
      const sym = normalizeDisplayTicker(m[1]);
      if (sym && !universe.includes(sym)) universe.push(sym);
    }
  }

  const rawCfg: Record<string, unknown> = {};
  const assignKeyVal = (key: string, valRaw: string) => {
    const v = valRaw.trim().replace(/,$/, "");
    if (/^(True|False)$/i.test(v)) {
      rawCfg[key] = /^True$/i.test(v);
    } else if (/^["']([^"']+)["']$/.test(v)) {
      rawCfg[key] = v.slice(1, -1).trim();
    } else if (/^-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(v.replace(/_/g, ""))) {
      const n = Number(v.replace(/_/g, ""));
      if (Number.isFinite(n)) rawCfg[key] = n;
    }
  };

  const topMap: Record<string, string> = {
    INITIAL_CAPITAL: "initial_capital",
    CAPITAL_CURRENCY: "capital_currency",
    FEE_MODEL: "fee_model",
    COST_BPS: "cost_bps",
    SHARE_ROUNDING: "share_rounding",
    QTY_STEP: "qty_step",
    SLIPPAGE_MODE: "slippage_mode",
    SLIPPAGE_BPS: "slippage_bps",
    BENCHMARK: "benchmark",
    USE_DTB3_RF: "use_dtb3_rf",
    CASH_INTEREST: "cash_interest",
    SESSION_MODE: "session_mode",
    CUSTOM_COMMISSION_BPS: "custom_commission_bps",
    CUSTOM_MIN_FEE: "custom_min_fee",
    CUSTOM_SELL_STAMP_BPS: "custom_sell_stamp_bps",
    CUSTOM_PER_SHARE_FEE: "custom_per_share_fee",
  };
  for (const [constName, fieldKey] of Object.entries(topMap)) {
    const re = new RegExp(`(?:^|\\n)\\s*${constName}\\s*=\\s*([^\\n#]+)`);
    const m = code.match(re);
    if (m) assignKeyVal(fieldKey, m[1]);
  }

  const topCfMatch = code.match(/(?:^|\n)\s*CUSTOM_FEE\s*=\s*\{([\s\S]*?)\}/);
  if (topCfMatch) {
    const cf = parseSimpleDict(topCfMatch[1]);
    if (Object.keys(cf).length) rawCfg.custom_fee = cf;
  }

  // 解析顶层 CONFIG = { ... }（支持一层嵌套 custom_fee / fee 字典）
  const cfgStart = code.search(/(?:^|\n)\s*CONFIG\s*=\s*\{/);
  if (cfgStart >= 0) {
    const openIdx = code.indexOf("{", cfgStart);
    let depth = 0;
    let endIdx = -1;
    for (let i = openIdx; i < code.length; i++) {
      if (code[i] === "{") depth += 1;
      else if (code[i] === "}") {
        depth -= 1;
        if (depth === 0) {
          endIdx = i;
          break;
        }
      }
    }
    if (endIdx > openIdx) {
      let body = code.slice(openIdx + 1, endIdx);
      const nestedMatch = body.match(/["'](?:custom_fee|fee)["']\s*:\s*\{([\s\S]*?)\}/);
      if (nestedMatch) {
        const cf = parseSimpleDict(nestedMatch[1]);
        if (Object.keys(cf).length) rawCfg.custom_fee = cf;
        body = body.replace(nestedMatch[0], "");
      }
      const entryRe = /["']([a-zA-Z0-9_]+)["']\s*:\s*([^,\n}#]+)/g;
      let m: RegExpExecArray | null;
      while ((m = entryRe.exec(body)) !== null) {
        assignKeyVal(m[1].toLowerCase(), m[2]);
      }
    }
  }

  const config: ScriptDeclaredConfig = {};
  const currency = rawCfg.capital_currency;
  if (currency === "USD" || currency === "HKD" || currency === "CNY") config.capital_currency = currency;
  if (typeof rawCfg.initial_capital === "number") config.initial_capital = rawCfg.initial_capital;
  if (
    typeof rawCfg.fee_model === "string" &&
    ["longbridge", "longbridge_promo", "fixed_bps", "auto", "us_tiered", "hk_tiered", "cn_a_share", "custom"].includes(
      rawCfg.fee_model.toLowerCase(),
    )
  ) {
    config.fee_model = rawCfg.fee_model.toLowerCase() as FeeModelId;
  }
  if (typeof rawCfg.cost_bps === "number") config.cost_bps = rawCfg.cost_bps;
  if (
    typeof rawCfg.share_rounding === "string" &&
    ["fractional", "whole", "lot"].includes(rawCfg.share_rounding.toLowerCase())
  ) {
    config.share_rounding = rawCfg.share_rounding.toLowerCase() as ShareRoundingMode;
  }
  if (typeof rawCfg.qty_step === "number") config.qty_step = rawCfg.qty_step;
  if (
    typeof rawCfg.slippage_mode === "string" &&
    ["none", "fixed_bps", "amihud"].includes(rawCfg.slippage_mode.toLowerCase())
  ) {
    config.slippage_mode = rawCfg.slippage_mode.toLowerCase() as SlippageMode;
  }
  if (typeof rawCfg.slippage_bps === "number") config.slippage_bps = rawCfg.slippage_bps;
  if (typeof rawCfg.benchmark === "string") {
    const u = rawCfg.benchmark.toUpperCase();
    const bm = u === "SPY" ? "SPY.US" : u === "QQQ" ? "QQQ.US" : u === "60/40" ? "60_40" : u;
    if (bm === "SPY.US" || bm === "QQQ.US" || bm === "60_40") config.benchmark = bm;
  }
  if (typeof rawCfg.use_dtb3_rf === "boolean") config.use_dtb3_rf = rawCfg.use_dtb3_rf;
  if (typeof rawCfg.cash_interest === "boolean") config.cash_interest = rawCfg.cash_interest;
  if (rawCfg.custom_fee && typeof rawCfg.custom_fee === "object") {
    config.custom_fee = rawCfg.custom_fee as Record<string, number>;
    if (!config.fee_model) config.fee_model = "custom";
  }
  for (const fk of [
    "custom_commission_bps",
    "custom_min_fee",
    "custom_sell_stamp_bps",
    "custom_per_share_fee",
  ] as const) {
    if (typeof rawCfg[fk] === "number") config[fk] = rawCfg[fk] as number;
  }

  return { universe: universe.slice(0, 30), config };
}

const EMPTY_OVERLAYS: BacktestOverlayOptions = {
  residual_mom_positive: false,
  avoid_fip_jump: false,
  avoid_max5_lottery: false,
  avoid_tug_of_war: false,
  vol_target_sizing: false,
  atr_trailing_stop: false,
  macro_headwind_defense: false,
};

const DATE_PRESETS: { id: Exclude<DatePreset, "custom">; label: string }[] = [
  { id: "6m", label: "近6月" },
  { id: "1y", label: "近1年" },
  { id: "2y", label: "近2年" },
  { id: "3y", label: "近3年" },
  { id: "ytd", label: "今年" },
  { id: "all", label: "全部" },
];

function computePresetDates(preset: Exclude<DatePreset, "custom">): { start: string; end: string } {
  if (preset === "all") return { start: "", end: "" };
  const now = new Date();
  const y = now.getFullYear();
  const m = now.getMonth();
  const d = now.getDate();
  const pad = (n: number) => String(n).padStart(2, "0");
  const end = `${y}-${pad(m + 1)}-${pad(d)}`;
  if (preset === "ytd") return { start: `${y}-01-01`, end };
  const startDt = new Date(now);
  if (preset === "6m") startDt.setMonth(startDt.getMonth() - 6);
  else if (preset === "1y") startDt.setFullYear(startDt.getFullYear() - 1);
  else if (preset === "2y") startDt.setFullYear(startDt.getFullYear() - 2);
  else if (preset === "3y") startDt.setFullYear(startDt.getFullYear() - 3);
  const start = `${startDt.getFullYear()}-${pad(startDt.getMonth() + 1)}-${pad(startDt.getDate())}`;
  return { start, end };
}

function fmtPct(v: number | null | undefined, digits = 1, signed = true): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const prefix = signed && v > 0 ? "+" : "";
  return `${prefix}${v.toFixed(digits)}%`;
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return v.toFixed(digits);
}

function pctToneClass(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v) || Math.abs(v) < 1e-6) return "";
  return v > 0 ? "quote-up" : "quote-down";
}

function sourceBadgeLabel(src: ConfigFieldSource): string {
  if (src === "override") return "手动覆盖";
  if (src === "script") return "根据脚本";
  return "系统默认";
}

export function ScriptLab({
  dataMode,
  active,
  api,
  theme,
  reverse,
  isMobile = false,
  workbenchMeta = null,
  computeJobs,
  notify,
  jumpSignal = null,
  agentApiEnabled = true,
  onOpenAgentSettings,
}: Props) {
  const [pyFilename, setPyFilename] = useState("dual_momentum_rotation.py");
  const [pyCode, setPyCode] = useState("");
  const [pyHypothesis, setPyHypothesis] = useState("");
  const [backendDeclaredCfg, setBackendDeclaredCfg] = useState<ScriptDeclaredConfig>({});
  const [declaredConfigErrors, setDeclaredConfigErrors] = useState<ScriptConfigError[]>([]);

  const lookupRevision = useRef(0);
  const dataModeRef = useRef(dataMode);
  dataModeRef.current = dataMode;
  const [resultsByScript, setResultsByScript] = useState<Record<string, BacktestResult>>({});
  useEffect(() => {
    const invalidate = () => {
      lookupRevision.current++;
      setResultsByScript((prev) => Object.fromEntries(Object.entries(prev).map(([k, v]) => [k, { ...v, cached_hit: false }])));
      setHorizonsByScript((prev) => Object.fromEntries(Object.entries(prev).map(([k, v]) => [
        k, { ...v, matrix: { ...v.matrix, cached: false } },
      ])));
    };
    window.addEventListener("signaldesk-cache-cleared", invalidate);
    return () => window.removeEventListener("signaldesk-cache-cleared", invalidate);
  }, []);
  const [causalityByScript, setCausalityByScript] = useState<Record<string, CausalityCheckResult>>({});
  const [cacheAutoLoadByScript, setCacheAutoLoadByScript] = useState<
    Record<
      string,
      {
        matchKind: "exact" | "date_diff" | "stale_bars";
        matchedStart?: string | null;
        matchedEnd?: string | null;
      }
    >
  >({});
  const [lastRunSnapshotByScript, setLastRunSnapshotByScript] = useState<
    Record<string, { code: string; startDate: string; endDate: string; paramsSig: string }>
  >({});

  // 时间区间（默认近 2 年）
  const initialRange = useMemo(() => computePresetDates("2y"), []);
  const [datePreset, setDatePreset] = useState<DatePreset>("2y");
  const [startDate, setStartDate] = useState(initialRange.start);
  const [endDate, setEndDate] = useState(initialRange.end);

  // 阶段 7.1：逐字段独立记录「根据脚本 / 手动覆盖」与手动值，绝不用数值是否相等推断
  const [fieldModes, setFieldModes] = useState<Record<PanelFieldKey, FieldSourceMode>>({
    ...INITIAL_FIELD_MODES,
  });
  const [manualValues, setManualValues] = useState({ ...SYSTEM_DEFAULT_CONFIG });
  const [draftNumeric, setDraftNumeric] = useState<
    Partial<Record<"initial_capital" | "cost_bps" | "slippage_bps", number>>
  >({});
  const stageRef = useRef<HTMLElement>(null);
  const numRegistryRef = useRef<NumericFieldRegistry>(new NumericFieldRegistry());

  const parsedScriptMeta = useMemo(() => parseScriptMetaFromCode(pyCode), [pyCode]);
  const scriptUniverse = parsedScriptMeta.universe;
  // 合并前端即时解析与后端 AST 解析（后端 AST 可无损保留复杂 nested custom_fee）
  const scriptConfig = useMemo<ScriptDeclaredConfig>(
    () => ({
      ...backendDeclaredCfg, ...parsedScriptMeta.config,
      custom_fee: backendDeclaredCfg.custom_fee ?? parsedScriptMeta.config.custom_fee,
    }),
    [backendDeclaredCfg, parsedScriptMeta.config],
  );

  // 计算每个字段的当前生效值与来源（override > script > default）
  const resolveField = useCallback(
    <K extends PanelFieldKey>(key: K): { value: (typeof SYSTEM_DEFAULT_CONFIG)[K]; source: ConfigFieldSource } => {
      if (fieldModes[key] === "override") {
        return { value: manualValues[key], source: "override" };
      }
      const fromScript = scriptConfig[key];
      if (fromScript !== undefined && fromScript !== null) {
        return { value: fromScript as (typeof SYSTEM_DEFAULT_CONFIG)[K], source: "script" };
      }
      return { value: SYSTEM_DEFAULT_CONFIG[key], source: "default" };
    },
    [fieldModes, manualValues, scriptConfig],
  );

  const effCapital = resolveField("initial_capital");
  const effFeeModel = resolveField("fee_model");
  const effCostBps = resolveField("cost_bps");
  const effRounding = resolveField("share_rounding");
  const effSlippageMode = resolveField("slippage_mode");
  const effSlippageBps = resolveField("slippage_bps");
  const effBenchmark = resolveField("benchmark");
  const effDtb3 = resolveField("use_dtb3_rf");
  const effCashInterest = resolveField("cash_interest");

  const overrideCount = useMemo(
    () => Object.values(fieldModes).filter((m) => m === "override").length,
    [fieldModes],
  );

  const setFieldOverride = useCallback(
    <K extends PanelFieldKey>(key: K, val: (typeof SYSTEM_DEFAULT_CONFIG)[K]) => {
      setFieldModes((prev) => ({ ...prev, [key]: "override" }));
      setManualValues((prev) => ({ ...prev, [key]: val }));
    },
    [],
  );

  const resetFieldToScript = useCallback((key: PanelFieldKey) => {
    setFieldModes((prev) => ({ ...prev, [key]: "script" }));
    if (key === "initial_capital" || key === "cost_bps" || key === "slippage_bps") {
      setDraftNumeric((prev) => {
        if (!(key in prev)) return prev;
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }
  }, []);

  const resetAllToScript = useCallback(() => {
    setFieldModes({ ...INITIAL_FIELD_MODES });
    setDraftNumeric({});
    setExtraOverrides({});
    notify?.("已全部恢复为「根据脚本」（未声明项自动采用系统默认）");
  }, [notify]);

  const handleNumericDraft = useCallback(
    (field: "initial_capital" | "cost_bps" | "slippage_bps", raw: string) => {
      const cleaned = raw.trim().replace(/,/g, "");
      const parsed = cleaned === "" ? NaN : Number(cleaned);
      setDraftNumeric((prev) => {
        if (!Number.isFinite(parsed)) {
          if (!(field in prev)) return prev;
          const next = { ...prev };
          delete next[field];
          return next;
        }
        if (prev[field] === parsed) return prev;
        return { ...prev, [field]: parsed };
      });
    },
    [],
  );

  const [extraOverrides, setExtraOverrides] = useState<Record<string, unknown>>({});
  const [matrixWarmup, setMatrixWarmup] = useState(252);
  const [agentSymbols, setAgentSymbols] = useState<string[]>([]);
  const scriptOverrides = useCallback((values: Record<string, number | undefined> = {}) => {
    const out: Record<string, unknown> = { ...extraOverrides };
    for (const field of Object.keys(fieldModes) as PanelFieldKey[]) {
      if (fieldModes[field] === "override") out[field] = values[field] ?? manualValues[field];
    }
    return out;
  }, [fieldModes, manualValues, extraOverrides]);
  const serializeParamsSig = useCallback((values: Record<string, number | undefined>) =>
    JSON.stringify(scriptOverrides(values)), [scriptOverrides]);
  const commitScript = useCallback(() => {
    const committed = numRegistryRef.current.commitAll();
    if (!committed.ok) {
      setError(committed.firstError || "请先修正无效的数值输入");
      return null;
    }
    return scriptOverrides(committed.values);
  }, [scriptOverrides]);

  // 右侧分析画布状态
  const [stageTab, setStageTab] = useState<ScriptStageTab>("curve");
  const [chartMode, setChartMode] = useState<"equity" | "drawdown">("equity");
  const [submittingRun, setSubmittingRun] = useState(false);
  const [checkingCausality, setCheckingCausality] = useState(false);
  const [error, setError] = useState("");
  const [expRefreshToken, setExpRefreshToken] = useState(0);
  const [compareResult, setCompareResult] = useState<BacktestCompareResult | null>(null);
  const [horizonsByScript, setHorizonsByScript] = useState<
    Record<
      string,
      {
        matrix: HorizonMatrixResult;
        sig: string;
        horizonMonths: number;
        windowMode: HorizonWindowMode;
      }
    >
  >({});
  const [externalHorizonSync, setExternalHorizonSync] = useState<{
    revision: number;
    matrix: HorizonMatrixResult | null;
    horizonMonths?: number;
    windowMode?: HorizonWindowMode;
  }>({ revision: 0, matrix: null });

  const currentParamsSig = useMemo(
    () => serializeParamsSig(draftNumeric),
    [draftNumeric, serializeParamsSig],
  );

  const lastSyncedRevRef = useRef<number>(0);
  const activePropRef = useRef<boolean>(active);
  activePropRef.current = active;
  const stageTabRef = useRef<ScriptStageTab>(stageTab);
  stageTabRef.current = stageTab;
  const startDateRef = useRef<string>(startDate);
  startDateRef.current = startDate;
  const endDateRef = useRef<string>(endDate);
  endDateRef.current = endDate;
  const currentParamsSigRef = useRef<string>(currentParamsSig);
  currentParamsSigRef.current = currentParamsSig;
  const resultsByScriptRef = useRef(resultsByScript);
  resultsByScriptRef.current = resultsByScript;
  const autoLookupSeqRef = useRef<Record<string, number>>({});

  const lookupCachedForScript = useCallback(
    async (
      fname: string,
      code: string,
      opts?: { forceIfPresent?: boolean; useScriptDefaults?: boolean },
    ) => {
      const key = (fname || "").trim() || "__inline__";
      if (!code.trim()) return;
      if (!opts?.forceIfPresent && resultsByScriptRef.current[key]) return;
      const revision = lookupRevision.current;
      const mode = dataModeRef.current;
      const seq = (autoLookupSeqRef.current[key] ?? 0) + 1;
      autoLookupSeqRef.current[key] = seq;
      const effStart = startDateRef.current || null;
      const effEnd = endDateRef.current || null;
      const useScriptDefaults = Boolean(opts?.useScriptDefaults);
      const reqBody: Record<string, unknown> = {
        script_file: (fname || "").trim() || null,
        script_code: code,
        symbols: [],
        start_date: effStart,
        end_date: effEnd,
        check_causality: true,
        save_experiment: false,
      };
      if (!useScriptDefaults) Object.assign(reqBody, scriptOverrides(), { symbols: agentSymbols });
      try {
        const res = await api<{
          found: boolean;
          match_kind?: "exact" | "date_diff" | "stale_bars";
          matched_start_date?: string | null;
          matched_end_date?: string | null;
          matched_requested_start_date?: string | null;
          matched_requested_end_date?: string | null;
          result?: BacktestResult;
        }>("/backtest/scripts/cached-lookup", {
          method: "POST",
          body: JSON.stringify(reqBody),
          timeoutMs: 12000,
        });
        if (dataModeRef.current !== mode || lookupRevision.current !== revision || autoLookupSeqRef.current[key] !== seq) return;
        if (!res.found || !res.result?.available) return;
        const kind = res.match_kind || "exact";
        setResultsByScript((prev) => {
          if (!opts?.forceIfPresent && prev[key]) return prev;
          return { ...prev, [key]: res.result! };
        });
        if (res.result.causality_check) {
          setCausalityByScript((prev) => ({ ...prev, [key]: res.result!.causality_check! }));
        }
        setCacheAutoLoadByScript((prev) => ({
          ...prev,
          [key]: {
            matchKind: kind,
            matchedStart: res.matched_start_date ?? res.result?.start_date,
            matchedEnd: res.matched_end_date ?? res.result?.end_date,
          },
        }));
        setLastRunSnapshotByScript((prev) => ({
          ...prev,
          [key]: {
            code,
            startDate:
              kind === "date_diff"
                ? res.matched_requested_start_date ?? res.matched_start_date ?? ""
                : effStart || "",
            endDate:
              kind === "date_diff"
                ? res.matched_requested_end_date ?? res.matched_end_date ?? ""
                : effEnd || "",
            paramsSig: currentParamsSigRef.current,
          },
        }));
      } catch {
        // 自动缓存探测失败静默降级至未运行占位，不干扰编辑
      }
    },
    [api, scriptOverrides, agentSymbols],
  );

  const handleScriptLoaded = useCallback(
    (evt: ScriptLoadedEvent) => {
      lookupRevision.current++;
      setBackendDeclaredCfg(evt.declared_config ?? {});
      setDeclaredConfigErrors(evt.declared_config_errors ?? []);
      // 切换文件或模板时清空上一份脚本的临时手动覆盖；外部更新或保存时保留已有手动覆盖、跟随项自动刷新
      const resetOverrides =
        evt.source === "select" || evt.source === "template" || evt.source === "init";
      if (resetOverrides) {
        setAgentSymbols([]);
        setMatrixWarmup(252);
        setExtraOverrides({});
        setExternalHorizonSync({ revision: 0, matrix: null });
        setFieldModes({ ...INITIAL_FIELD_MODES });
        setDraftNumeric({});
      }
      if (evt.source === "init" || evt.source === "select" || evt.source === "template" || evt.source === "external") {
        void lookupCachedForScript(evt.filename, evt.code, {
          forceIfPresent: evt.source === "external",
          useScriptDefaults: resetOverrides,
        });
      }
    },
    [lookupCachedForScript],
  );

  const activeScriptJob = computeJobs?.getRunningByKind("python_script", "scripts") ?? null;
  const activeHorizonJob = computeJobs?.getRunningByKind("horizon_matrix", "scripts") ?? null;
  const activeCausalityJob = computeJobs?.getRunningByKind("causality_check", "scripts") ?? null;
  const running = submittingRun || Boolean(activeScriptJob);
  const causalityBusy = checkingCausality || Boolean(activeCausalityJob);

  const pushNotice = useCallback(
    (msg: string) => {
      if (msg.trim()) notify?.(msg);
    },
    [notify],
  );

  useEffect(() => {
    const tab = jumpSignal?.stageTab;
    if (
      tab === "curve" ||
      tab === "horizons" ||
      tab === "experiments" ||
      tab === "compare" ||
      tab === "report"
    ) {
      setStageTab(tab);
    }
  }, [jumpSignal?.seq, jumpSignal?.stageTab]);

  const scriptKey = pyFilename.trim() || "__inline__";
  const result = resultsByScript[scriptKey] ?? null;
  const persistedHorizon = horizonsByScript[scriptKey] ?? null;
  const pyCausality = causalityByScript[scriptKey] ?? null;

  const handlePersistHorizon = useCallback(
    (
      mat: HorizonMatrixResult,
      sig: string,
      hm: number,
      wm: HorizonWindowMode,
      scopeKey: string,
    ) => {
      const k = scopeKey || "__inline__";
      setExternalHorizonSync(prev => prev.matrix === mat ? { revision: 0, matrix: null } : prev);
      setHorizonsByScript((prev) => ({
        ...prev,
        [k]: { matrix: mat, sig, horizonMonths: hm, windowMode: wm },
      }));
      if (stageTabRef.current !== "horizons") {
        pushNotice(`「${k === "__inline__" ? "当前脚本" : k}」多起点回测已完成，切至「多起点回测」可立即查看`);
      }
    },
    [pushNotice],
  );
  const lastRunSnap = lastRunSnapshotByScript[scriptKey] ?? null;
  const autoLoadInfo = cacheAutoLoadByScript[scriptKey] ?? null;
  const codeDirty = Boolean(result && lastRunSnap && lastRunSnap.code !== pyCode);
  const dateDirty = Boolean(
    result &&
      lastRunSnap &&
      (lastRunSnap.startDate !== (startDate || "") || lastRunSnap.endDate !== (endDate || "")),
  );
  const paramsDirty = Boolean(result && lastRunSnap && lastRunSnap.paramsSig !== currentParamsSig);
  const staleBarsDirty = Boolean(result && autoLoadInfo?.matchKind === "stale_bars");
  const configDirty = codeDirty || dateDirty || paramsDirty || staleBarsDirty;
  const dirtyReasonText = useMemo(() => {
    const parts: string[] = [];
    if (codeDirty) parts.push("脚本代码");
    if (dateDirty) parts.push("时间区间");
    if (paramsDirty) parts.push("资金或执行参数");
    if (staleBarsDirty && !parts.length) return "已载入历史缓存（底层行情或宏观数据已更新）";
    if (!parts.length) return "配置已修改";
    return `${parts.join("、")}已修改`;
  }, [codeDirty, dateDirty, paramsDirty, staleBarsDirty]);
  const dateInvalid = Boolean(startDate && endDate && startDate >= endDate);

  const handleSelectFilename = useCallback((nextName: string) => {
    lookupRevision.current++;
    setPyFilename(nextName);
    setError("");
  }, []);

  const handleRunScript = useCallback(
    async (overrides?: { start_date?: string | null; end_date?: string | null; code?: string; filename?: string }) => {
      // 直接点击运行时先同步校验并提交所有处于编辑中的数值框，非法或空值阻止提交
      const commitRes = numRegistryRef.current.commitAll();
      if (!commitRes.ok) {
        setError(commitRes.firstError || "请先修正无效的数值输入");
        return;
      }
      const effCode = overrides?.code ?? pyCode;
      const effFile = overrides?.filename ?? pyFilename;
      if (!effCode.trim()) {
        setError("请先在左侧选择或编写 Python 策略脚本");
        return;
      }
      const effStart = overrides && "start_date" in overrides ? overrides.start_date : startDate || null;
      const effEnd = overrides && "end_date" in overrides ? overrides.end_date : endDate || null;
      if (effStart && effEnd && effStart >= effEnd) {
        setError("开始日期必须早于结束日期");
        return;
      }
      const key = effFile.trim() || "__inline__";
      const displayFile = effFile.trim() || "当前脚本";

      // 阶段 7.1 核心契约：仅提交显式手动覆盖的字段，跟随脚本的字段由后端按最新脚本 CONFIG > 系统默认解析
      const payload: Record<string, unknown> = {
        script_file: effFile.trim() || null,
        script_code: effCode,
        name: "",
        hypothesis: pyHypothesis.trim(),
        actor: "用户",
        symbols: [],
        start_date: effStart || null,
        end_date: effEnd || null,
        check_causality: true,
        save_experiment: true,
      };
      Object.assign(payload, scriptOverrides(commitRes.values), { symbols: agentSymbols });

      const runSnap = {
        code: effCode,
        startDate: effStart || "",
        endDate: effEnd || "",
        paramsSig: serializeParamsSig({
          initial_capital: commitRes.values.initial_capital,
          cost_bps: commitRes.values.cost_bps,
          slippage_bps: commitRes.values.slippage_bps,
        }),
      };
      setDraftNumeric({});

      setError("");
      if (computeJobs) {
        setSubmittingRun(true);
        const startedId = await computeJobs.startJob<BacktestResult>({
          kind: "python_script",
          title: displayFile,
          payload,
          target: { subView: "scripts", stageTab: "curve" },
          onDone: (res) => {
            autoLookupSeqRef.current[key] = (autoLookupSeqRef.current[key] ?? 0) + 1;
            setResultsByScript((prev) => ({ ...prev, [key]: res }));
            setLastRunSnapshotByScript((prev) => ({ ...prev, [key]: runSnap }));
            setCacheAutoLoadByScript((prev) => {
              if (!(key in prev)) return prev;
              const next = { ...prev };
              delete next[key];
              return next;
            });
            if (res.causality_check) {
              setCausalityByScript((prev) => ({ ...prev, [key]: res.causality_check! }));
            }
            setExpRefreshToken((v) => v + 1);
            // 若用户当前正在查看多起点或实验账本（特别是多起点仍在并行计算时），不强行抢切页签
            if (activePropRef.current && stageTabRef.current === "curve") {
              setStageTab("curve");
            } else {
              pushNotice(
                `「${displayFile}」单次回测已完成${res.cached_hit ? "（命中缓存直读）" : ""}，切至「收益与仓位」查看`,
              );
            }
          },
          onError: (reason) => {
            setError(reason || "Python 策略运行未完成");
          },
        });
        setSubmittingRun(false);
        if (!startedId) return;
        return;
      }

      setSubmittingRun(true);
      try {
        const res = await api<BacktestResult>("/backtest/run-python", {
          method: "POST",
          body: JSON.stringify(payload),
          timeoutMs: 60000,
        });
        if (!res.available) {
          setError(res.reason || "Python 策略运行未完成");
          return;
        }
        autoLookupSeqRef.current[key] = (autoLookupSeqRef.current[key] ?? 0) + 1;
        setResultsByScript((prev) => ({ ...prev, [key]: res }));
        setLastRunSnapshotByScript((prev) => ({ ...prev, [key]: runSnap }));
        setCacheAutoLoadByScript((prev) => {
          if (!(key in prev)) return prev;
          const next = { ...prev };
          delete next[key];
          return next;
        });
        if (res.causality_check) {
          setCausalityByScript((prev) => ({ ...prev, [key]: res.causality_check! }));
        }
        setExpRefreshToken((v) => v + 1);
        setStageTab("curve");
        pushNotice(`已完成「${displayFile}」回测`);
      } catch (err) {
        setError(err instanceof Error ? err.message : "启动 Python 策略失败");
      } finally {
        setSubmittingRun(false);
      }
    },
    [
      api,
      computeJobs,
      endDate,
      scriptOverrides,
      agentSymbols,
      pushNotice,
      pyCode,
      pyFilename,
      pyHypothesis,
      serializeParamsSig,
      startDate,
    ],
  );

  const handleCheckCausality = useCallback(async () => {
    if (!commitScript()) return;
    if (!pyCode.trim()) {
      setError("请先编写或载入 Python 策略代码");
      return;
    }
    const key = pyFilename.trim() || "__inline__";
    const displayFile = pyFilename.trim() || "当前脚本";
    const payload = {
      script_file: pyFilename.trim() || null,
      script_code: pyCode,
      symbols: agentSymbols,
      start_date: startDate || null,
      end_date: endDate || null,
    };
    setError("");
    if (computeJobs) {
      setCheckingCausality(true);
      await computeJobs.startJob<CausalityCheckResult>({
        kind: "causality_check",
        title: `因果体检 · ${displayFile}`,
        payload,
        target: { subView: "scripts", stageTab: "curve" },
        onDone: (res) => {
          setCausalityByScript((prev) => ({ ...prev, [key]: res }));
          if (!res.passed) {
            setError(`检测到未来函数风险：${res.reason}`);
          }
        },
        onError: (reason) => {
          setError(reason || "未来函数体检失败");
        },
      });
      setCheckingCausality(false);
      return;
    }

    setCheckingCausality(true);
    try {
      const res = await api<CausalityCheckResult>("/backtest/check-causality", {
        method: "POST",
        body: JSON.stringify(payload),
        timeoutMs: 45000,
      });
      setCausalityByScript((prev) => ({ ...prev, [key]: res }));
      pushNotice(!res.checked ? res.reason || "无法验证" : res.passed ? "因果抽查通过" : `检测到未来函数风险：${res.reason}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "未来函数体检失败");
    } finally {
      setCheckingCausality(false);
    }
  }, [agentSymbols, api, commitScript, computeJobs, endDate, pushNotice, pyCode, pyFilename, startDate]);

  useEffect(() => {
    if (!active) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !running && !dateInvalid && pyCode.trim()) {
        e.preventDefault();
        void handleRunScript();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [active, dateInvalid, handleRunScript, pyCode, running]);

  useEffect(() => {
    const state = workbenchMeta?.snapshot;
    const syncId = workbenchMeta?.syncId ?? 0;
    if (!state || syncId <= lastSyncedRevRef.current) return;
    lastSyncedRevRef.current = syncId;
    const cfg = state.config;
    if (state.navigate_requested && stageRef.current) stageRef.current.scrollTop = 0;
    const changed = state.actions.at(-1)?.updated;
    const code = cfg.resolved_code ?? cfg.script_code;
    const nextFile = cfg.script_file ?? "";
    if (code && !["list_scripts", "compare_experiments"].includes(state.last_action)) {
      setPyFilename(nextFile);
      setPyCode(code);
      setBackendDeclaredCfg(cfg.declared_config ?? {});
      setDeclaredConfigErrors([]);
      setDraftNumeric({});
      setAgentSymbols(cfg.script_symbols ?? []);
      setMatrixWarmup(cfg.min_warmup_bars ?? 252);
      const modes = { ...INITIAL_FIELD_MODES };
      const values = { ...SYSTEM_DEFAULT_CONFIG };
      const fields = new Set(cfg.overrides ?? []);
      const extras: Record<string, unknown> = {};
      for (const k of fields) {
        if (!(k in modes)) extras[k] = cfg[k as keyof typeof cfg];
      }
      const submitted = { ...extras };
      for (const key of Object.keys(modes) as PanelFieldKey[]) {
        if (!fields.has(key)) continue;
        modes[key] = "override";
        Object.assign(values, { [key]: cfg[key] });
        submitted[key] = cfg[key];
      }
      setManualValues(values);
      setFieldModes(modes);
      setExtraOverrides(extras);
      setStartDate(cfg.start_date ?? "");
      setEndDate(cfg.end_date ?? "");
      setDatePreset(cfg.start_date || cfg.end_date ? "custom" : "all");

      const key = nextFile.trim() || "__inline__";
      const codeChanged = lastRunSnapshotByScript[key]?.code !== code;
      if (codeChanged || (state.result_revisions && !state.result_revisions.backtest)) {
        setResultsByScript(prev => { const next = { ...prev }; delete next[key]; return next; });
        setCausalityByScript(prev => { const next = { ...prev }; delete next[key]; return next; });
      }
      if (state.result_revisions && !state.result_revisions.horizons) {
        setHorizonsByScript(prev => { const next = { ...prev }; delete next[key]; return next; });
      }
      autoLookupSeqRef.current[key] = (autoLookupSeqRef.current[key] ?? 0) + 1;
      if (state.last_script_backtest && (!changed || changed.includes("backtest"))) {
        setResultsByScript((prev) => ({ ...prev, [key]: state.last_script_backtest! }));
        setLastRunSnapshotByScript((prev) => ({
          ...prev,
          [key]: {
            code,
            startDate: cfg.start_date ?? "",
            endDate: cfg.end_date ?? "",
            paramsSig: JSON.stringify(submitted),
          },
        }));
        setExpRefreshToken((v) => v + 1);
      }
      if (state.last_causality && (!changed || changed.includes("causality"))) {
        setCausalityByScript((prev) => ({ ...prev, [key]: state.last_causality! }));
      }
      if (state.last_script_horizons && (!changed || changed.includes("horizons"))) {
        setExternalHorizonSync({
          revision: syncId,
          matrix: state.last_script_horizons,
          horizonMonths: cfg.horizon_months,
          windowMode: cfg.horizon_window_mode,
        });
      } else {
        setExternalHorizonSync({ revision: 0, matrix: null });
      }
    }
    if (state.last_script_compare && (!changed || changed.includes("compare"))) {
      setCompareResult(state.last_script_compare);
    }
    const tab = cfg.active_tab;
    if ((state.navigate_requested || !state.revision) && tab !== "replay" && tab !== "factors") {
      setStageTab(tab);
    }
    setError("");
  }, [workbenchMeta]);

  const applyDatePreset = (preset: Exclude<DatePreset, "custom">) => {
    const { start, end } = computePresetDates(preset);
    setDatePreset(preset);
    setStartDate(start);
    setEndDate(end);
    if (result && pyCode.trim() && !running) {
      void handleRunScript({ start_date: start || null, end_date: end || null });
    }
  };

  const handleRollbackExperiment = useCallback(
    (exp: ExperimentRecord) => {
      if (!exp.script_code) {
        setError("该条实验记录未保存源码，无法回滚");
        return;
      }
      const fname = exp.script_file || `rollback_${exp.id.slice(-6)}.py`;
      setPyFilename(fname);
      setPyCode(exp.script_code);
      setPyHypothesis(exp.hypothesis || "");
      setFieldModes({ ...INITIAL_FIELD_MODES });
      setDraftNumeric({});
      setStageTab("curve");
      pushNotice(`已从实验账本载入「${exp.name}」代码至编辑器，点击「运行脚本」即可复现`);
    },
    [pushNotice],
  );

  const handleCompareExperimentsResult = useCallback(
    (cmp: BacktestCompareResult) => {
      setCompareResult(cmp);
      setStageTab("compare");
      pushNotice(`已完成 ${cmp.series?.length ?? 0} 轮实验同屏对比`);
    },
    [pushNotice],
  );

  const handleViewExperiment = useCallback(
    (exp: ExperimentRecord, res: BacktestResult) => {
      const targetFile = exp.script_file || pyFilename || "inline_strategy.py";
      const key = targetFile.trim() || "__inline__";
      if (exp.script_file) setPyFilename(exp.script_file);
      if (exp.script_code) {
        setPyCode(exp.script_code);
      }
      if (exp.hypothesis) setPyHypothesis(exp.hypothesis);
      if (exp.start_date) setStartDate(exp.start_date);
      if (exp.end_date) setEndDate(exp.end_date);
      if (exp.start_date || exp.end_date) setDatePreset("custom");
      setResultsByScript((prev) => ({ ...prev, [key]: res }));
      setLastRunSnapshotByScript((prev) => ({
        ...prev,
        [key]: {
          code: exp.script_code ?? pyCode,
          startDate: exp.start_date ?? startDate,
          endDate: exp.end_date ?? endDate,
          paramsSig: currentParamsSig,
        },
      }));
      if (res.causality_check) {
        setCausalityByScript((prev) => ({ ...prev, [key]: res.causality_check! }));
      }
      setStageTab("curve");
      const rangeTxt =
        exp.start_date && exp.end_date ? `（${exp.start_date} ~ ${exp.end_date}）` : "";
      pushNotice(`已直接回看第 ${exp.trial_count} 轮实验结果${rangeTxt}`);
    },
    [currentParamsSig, endDate, pushNotice, pyCode, pyFilename, startDate],
  );

  const headline = result?.headline;
  const metrics = result?.metrics;
  const tradeStats = result?.trade_stats;
  const splitDiag = result?.split_diagnosis;
  const yearlyRows = useMemo(() => result?.yearly_returns ?? [], [result?.yearly_returns]);
  const tranchesList = result?.tranches ?? [];

  const scriptCustomFee =
    effFeeModel.value === "custom" && scriptConfig.custom_fee && Object.keys(scriptConfig.custom_fee).length > 0
      ? scriptConfig.custom_fee
      : null;

  return (
    <div className="bt-shell sl-page">
      {/* 顶部脚本专属控制栏 */}
      <div className="bt-command-bar sl-command-bar">
        <div className="bt-cmd-left">
          <span className="sl-mode-pill">
            <Code2 size={14} aria-hidden="true" />
            <span>Python 自由脚本</span>
          </span>
          {onOpenAgentSettings && (
            <button
              type="button"
              className={`bt-agent-pill ${agentApiEnabled ? "enabled" : "disabled"}`}
              onClick={onOpenAgentSettings}
              title="本机外部 Agent 可通过脱敏接口编写并运行脚本、驱动本画布（点击前往「设置 → Agent 接口」）"
            >
              <Bot size={13} aria-hidden="true" />
              <span>{agentApiEnabled ? "支持 Agent 操控" : "Agent 接口已关闭"}</span>
            </button>
          )}
        </div>
        <div className="bt-cmd-dates" aria-label="脚本回测时间区间">
          <div className="bt-date-presets" role="group" aria-label="快捷回测时间区间">
            {DATE_PRESETS.map((p) => (
              <button
                key={p.id}
                type="button"
                className={`bt-date-pill ${datePreset === p.id ? "active" : ""}`}
                disabled={running}
                onClick={() => applyDatePreset(p.id)}
              >
                {p.label}
              </button>
            ))}
          </div>
          <div className={`bt-date-inputs ${dateInvalid ? "invalid" : ""}`}>
            <Calendar size={14} className="bt-date-icon" aria-hidden="true" />
            <input
              type="date"
              aria-label="脚本回测开始日期"
              value={startDate}
              onChange={(e) => {
                setStartDate(e.target.value);
                setDatePreset("custom");
              }}
            />
            <span className="bt-date-sep">至</span>
            <input
              type="date"
              aria-label="脚本回测结束日期"
              value={endDate}
              onChange={(e) => {
                setEndDate(e.target.value);
                setDatePreset("custom");
              }}
            />
          </div>
        </div>
        <div className="bt-cmd-actions">
          <button
            type="button"
            className="button secondary bt-cmd-pk"
            disabled={causalityBusy || running || !pyCode.trim()}
            onClick={() => void handleCheckCausality()}
            title="截断并扰动未来 K 线，验证脚本是否存在未来函数泄露"
          >
            {causalityBusy ? (
              <Loader2 size={14} className="spin" aria-hidden="true" />
            ) : (
              <ShieldCheck size={14} aria-hidden="true" />
            )}
            <span className="tabular">
              {causalityBusy
                ? `体检中${activeCausalityJob ? ` ${activeCausalityJob.progress}%` : "…"}`
                : "未来函数体检"}
            </span>
          </button>
          <button
            type="button"
            className={`button primary bt-cmd-run ${configDirty ? "is-dirty" : ""}`}
            disabled={running || dateInvalid || !pyCode.trim()}
            title="运行当前 Python 脚本策略（快捷键 Ctrl+Enter）"
            onClick={() => void handleRunScript()}
          >
            {running ? <Loader2 size={15} className="spin" aria-hidden="true" /> : <Play size={15} aria-hidden="true" />}
            <span className="tabular">
              {running
                ? `运行中${activeScriptJob ? ` ${activeScriptJob.progress}%` : "…"}`
                : configDirty
                  ? "更新回测"
                  : "运行脚本"}
            </span>
          </button>
        </div>
      </div>

      {workbenchMeta && workbenchMeta.revision > 0 && workbenchMeta.target_view === "scripts" && workbenchMeta.last_summary && (
        <div className="bt-agent-live-bar">
          <div className="bt-agent-live-main">
            <span className="bt-agent-badge">
              <Terminal size={13} aria-hidden="true" />
              <span>{workbenchMeta.last_actor || "Agent"}</span>
            </span>
            <span className="bt-agent-summary">{workbenchMeta.last_summary}</span>
          </div>
        </div>
      )}

      {error && (
        <div className="bt-inline-alert danger" role="alert">
          <AlertTriangle size={15} aria-hidden="true" />
          <span>{error}</span>
          <button
            type="button"
            className="bt-inline-alert-close"
            onClick={() => setError("")}
            aria-label="关闭错误提示"
          >
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      )}

      <div className="bt-workbench sl-workbench">
        <aside className="bt-config-rail sl-config-panel" aria-label="Python 脚本与资金费率配置">
          <section className="bt-step-card">
            <div className="bt-step-head">
              <span className="bt-step-num">1</span>
              <h2>本地策略脚本</h2>
              <span className="bt-step-hint">三层沙箱</span>
            </div>
            <PythonScriptPanel
              api={api as <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>}
              active={active}
              filename={pyFilename}
              code={pyCode}
              hypothesis={pyHypothesis}
              running={running}
              dirty={configDirty}
              causalityResult={pyCausality}
              onChangeFilename={handleSelectFilename}
              onChangeCode={(nextCode) => {
                lookupRevision.current++;
                setPyCode(nextCode);
                setBackendDeclaredCfg({});
                if (declaredConfigErrors.length) setDeclaredConfigErrors([]);
              }}
              beforeSave={() => !!commitScript()}
              onScriptLoaded={handleScriptLoaded}
              onChangeHypothesis={setPyHypothesis}
              onRunScript={() => void handleRunScript()}
              onCheckCausality={() => void handleCheckCausality()}
              checkingCausality={causalityBusy}
              onNotice={(m) => {
                setError("");
                pushNotice(m);
              }}
              onError={setError}
            />
          </section>

          <section className="bt-step-card">
            <div className="bt-step-head">
              <span className="bt-step-num">2</span>
              <h2>标的、资金与费率</h2>
              {overrideCount > 0 ? (
                <button
                  type="button"
                  className="bt-link-btn sl-restore-btn"
                  onClick={resetAllToScript}
                  title="全部恢复为「根据脚本」（不修改脚本文件）"
                >
                  <RotateCcw size={12} aria-hidden="true" />
                  <span>全部根据脚本 ({overrideCount})</span>
                </button>
              ) : (
                <span className="bt-step-hint">全部根据脚本</span>
              )}
            </div>

            <div className="sl-universe-echo">
              <div className="sl-universe-head">
                <span>脚本标的（UNIVERSE）</span>
                <span className="tabular">{scriptUniverse.length} 只</span>
              </div>
              {scriptUniverse.length > 0 ? (
                <div className="sl-universe-chips">
                  {scriptUniverse.map((sym) => (
                    <span key={sym} className="sl-universe-chip tabular" title={sym}>
                      {sym.replace(/\.US$/, "")}
                    </span>
                  ))}
                </div>
              ) : (
                <span className="sl-universe-warn">未检测到 UNIVERSE = [...]，运行前请在脚本顶部声明</span>
              )}
            </div>

            {declaredConfigErrors.length > 0 && (
              <div className="sl-cfg-error-box" role="alert">
                <b>脚本 CONFIG 存在无效声明：</b>
                <ul>
                  {declaredConfigErrors.map((e, idx) => (
                    <li key={idx}>
                      <code>{e.field}</code>：{e.message}
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="sl-follow-grid">
              {/* 初始资金（数值 + 根据脚本/手动切换） */}
              <div className="sl-field-card">
                <div className="sl-field-head">
                  <span>初始资金 ({scriptConfig.capital_currency ?? "USD"})</span>
                  <div className="sl-src-toggle" role="group" aria-label="初始资金来源">
                    <button
                      type="button"
                      className={fieldModes.initial_capital === "script" ? "active" : ""}
                      onClick={() => resetFieldToScript("initial_capital")}
                    >
                      根据脚本
                    </button>
                    <button
                      type="button"
                      className={fieldModes.initial_capital === "override" ? "active" : ""}
                      onClick={() => setFieldOverride("initial_capital", effCapital.value)}
                    >
                      手动
                    </button>
                  </div>
                </div>
                {fieldModes.initial_capital === "override" ? (
                  <BufferedNumberInput
                    fieldId="initial_capital"
                    registry={numRegistryRef.current}
                    value={manualValues.initial_capital}
                    min={100}
                    max={100000000}
                    precision={2}
                    ariaLabel="手动覆盖初始资金"
                    onDraftChange={(raw) => handleNumericDraft("initial_capital", raw)}
                    onCommit={(v) => {
                      setManualValues((p) => ({ ...p, initial_capital: v }));
                      setDraftNumeric((prev) => {
                        const next = { ...prev };
                        delete next.initial_capital;
                        return next;
                      });
                    }}
                  />
                ) : (
                  <div className="sl-effective-readout tabular">
                    <b>{effCapital.value.toLocaleString()}</b>
                    <em className={`sl-src-pill src-${effCapital.source}`}>
                      {effCapital.source === "script" ? "根据脚本" : "脚本未指定 · 默认 $5,000"}
                    </em>
                  </div>
                )}
              </div>

              {/* 费率模板（下拉框首项：根据脚本） */}
              <div className="sl-field-card">
                <div className="sl-field-head">
                  <span>费率模型</span>
                  {fieldModes.fee_model === "override" && (
                    <button
                      type="button"
                      className="bt-link-btn"
                      onClick={() => resetFieldToScript("fee_model")}
                    >
                      恢复
                    </button>
                  )}
                </div>
                <select
                  aria-label="费率模型"
                  value={fieldModes.fee_model === "script" ? "__script__" : manualValues.fee_model}
                  onChange={(e) => {
                    if (e.target.value === "__script__") resetFieldToScript("fee_model");
                    else setFieldOverride("fee_model", e.target.value as FeeModelId);
                  }}
                >
                  <option value="__script__">根据脚本</option>
                  <option value="longbridge">长桥香港官方标准费率（默认）</option>
                  <option value="longbridge_promo">长桥香港免佣档（0佣金+平台费+规费）</option>
                  <option value="fixed_bps">固定单边基点 (bps)</option>
                  <option value="auto">通用阶梯（按市场自动）</option>
                  <option value="us_tiered">美股通用阶梯（旧版）</option>
                  <option value="hk_tiered">港股通用阶梯（旧版）</option>
                  <option value="cn_a_share">A 股通用费率</option>
                  <option value="custom">自定义多市场费率</option>
                </select>
                <div className="sl-effective-sub">
                  <span>
                    生效：{FEE_LABELS[effFeeModel.value] || effFeeModel.value}
                  </span>
                  <em className={`sl-src-pill src-${effFeeModel.source}`}>{sourceBadgeLabel(effFeeModel.source)}</em>
                </div>
              </div>

              {/* 固定基点（仅当生效费率为 fixed_bps 时展示） */}
              {effFeeModel.value === "fixed_bps" && (
                <div className="sl-field-card">
                  <div className="sl-field-head">
                    <span>单边费率 (bps)</span>
                    <div className="sl-src-toggle" role="group" aria-label="单边费率来源">
                      <button
                        type="button"
                        className={fieldModes.cost_bps === "script" ? "active" : ""}
                        onClick={() => resetFieldToScript("cost_bps")}
                      >
                        根据脚本
                      </button>
                      <button
                        type="button"
                        className={fieldModes.cost_bps === "override" ? "active" : ""}
                        onClick={() => setFieldOverride("cost_bps", effCostBps.value)}
                      >
                        手动
                      </button>
                    </div>
                  </div>
                  {fieldModes.cost_bps === "override" ? (
                    <BufferedNumberInput
                      fieldId="cost_bps"
                      registry={numRegistryRef.current}
                      value={manualValues.cost_bps}
                      min={0}
                      max={100}
                      precision={2}
                      ariaLabel="手动覆盖单边费率 bps"
                      onDraftChange={(raw) => handleNumericDraft("cost_bps", raw)}
                      onCommit={(v) => {
                        setManualValues((p) => ({ ...p, cost_bps: v }));
                        setDraftNumeric((prev) => {
                          const next = { ...prev };
                          delete next.cost_bps;
                          return next;
                        });
                      }}
                    />
                  ) : (
                    <div className="sl-effective-readout tabular">
                      <b>{effCostBps.value} bps</b>
                      <em className={`sl-src-pill src-${effCostBps.source}`}>{sourceBadgeLabel(effCostBps.source)}</em>
                    </div>
                  )}
                </div>
              )}

              {/* 股数取整（下拉框首项：根据脚本） */}
              <div className="sl-field-card">
                <div className="sl-field-head">
                  <span>股数取整</span>
                  {fieldModes.share_rounding === "override" && (
                    <button
                      type="button"
                      className="bt-link-btn"
                      onClick={() => resetFieldToScript("share_rounding")}
                    >
                      恢复
                    </button>
                  )}
                </div>
                <select
                  aria-label="股数取整"
                  value={fieldModes.share_rounding === "script" ? "__script__" : manualValues.share_rounding}
                  onChange={(e) => {
                    if (e.target.value === "__script__") resetFieldToScript("share_rounding");
                    else setFieldOverride("share_rounding", e.target.value as ShareRoundingMode);
                  }}
                >
                  <option value="__script__">根据脚本</option>
                  <option value="lot">整股 / 市场整手（默认 · 不买碎股）</option>
                  <option value="whole">全市场按整股（1股）</option>
                  <option value="fractional">碎股连续（仅显式启用）</option>
                </select>
                <div className="sl-effective-sub">
                  <span>生效：{ROUNDING_LABELS[effRounding.value] || effRounding.value}</span>
                  <em className={`sl-src-pill src-${effRounding.source}`}>{sourceBadgeLabel(effRounding.source)}</em>
                </div>
              </div>

              {/* 滑点模型 */}
              <div className="sl-field-card">
                <div className="sl-field-head">
                  <span>滑点模型</span>
                  {fieldModes.slippage_mode === "override" && (
                    <button
                      type="button"
                      className="bt-link-btn"
                      onClick={() => resetFieldToScript("slippage_mode")}
                    >
                      恢复
                    </button>
                  )}
                </div>
                <select
                  aria-label="滑点模型"
                  value={fieldModes.slippage_mode === "script" ? "__script__" : manualValues.slippage_mode}
                  onChange={(e) => {
                    if (e.target.value === "__script__") resetFieldToScript("slippage_mode");
                    else setFieldOverride("slippage_mode", e.target.value as SlippageMode);
                  }}
                >
                  <option value="__script__">根据脚本</option>
                  <option value="none">无额外滑点</option>
                  <option value="fixed_bps">固定基点滑点</option>
                  <option value="amihud">Amihud 动态流动性冲击</option>
                </select>
                <div className="sl-effective-sub">
                  <span>生效：{SLIPPAGE_LABELS[effSlippageMode.value] || effSlippageMode.value}</span>
                  <em className={`sl-src-pill src-${effSlippageMode.source}`}>
                    {sourceBadgeLabel(effSlippageMode.source)}
                  </em>
                </div>
              </div>

              {effSlippageMode.value === "fixed_bps" && (
                <div className="sl-field-card">
                  <div className="sl-field-head">
                    <span>单边滑点 (bps)</span>
                    <div className="sl-src-toggle" role="group" aria-label="单边滑点来源">
                      <button
                        type="button"
                        className={fieldModes.slippage_bps === "script" ? "active" : ""}
                        onClick={() => resetFieldToScript("slippage_bps")}
                      >
                        根据脚本
                      </button>
                      <button
                        type="button"
                        className={fieldModes.slippage_bps === "override" ? "active" : ""}
                        onClick={() => setFieldOverride("slippage_bps", effSlippageBps.value)}
                      >
                        手动
                      </button>
                    </div>
                  </div>
                  {fieldModes.slippage_bps === "override" ? (
                    <BufferedNumberInput
                      fieldId="slippage_bps"
                      registry={numRegistryRef.current}
                      value={manualValues.slippage_bps}
                      min={0}
                      max={50}
                      precision={2}
                      ariaLabel="手动覆盖单边滑点 bps"
                      onDraftChange={(raw) => handleNumericDraft("slippage_bps", raw)}
                      onCommit={(v) => {
                        setManualValues((p) => ({ ...p, slippage_bps: v }));
                        setDraftNumeric((prev) => {
                          const next = { ...prev };
                          delete next.slippage_bps;
                          return next;
                        });
                      }}
                    />
                  ) : (
                    <div className="sl-effective-readout tabular">
                      <b>{effSlippageBps.value} bps</b>
                      <em className={`sl-src-pill src-${effSlippageBps.source}`}>
                        {sourceBadgeLabel(effSlippageBps.source)}
                      </em>
                    </div>
                  )}
                </div>
              )}

              {/* 对照基准 */}
              <div className="sl-field-card">
                <div className="sl-field-head">
                  <span>对照基准</span>
                  {fieldModes.benchmark === "override" && (
                    <button
                      type="button"
                      className="bt-link-btn"
                      onClick={() => resetFieldToScript("benchmark")}
                    >
                      恢复
                    </button>
                  )}
                </div>
                <select
                  aria-label="对照基准"
                  value={fieldModes.benchmark === "script" ? "__script__" : manualValues.benchmark}
                  onChange={(e) => {
                    if (e.target.value === "__script__") resetFieldToScript("benchmark");
                    else setFieldOverride("benchmark", e.target.value as BenchmarkId);
                  }}
                >
                  <option value="__script__">根据脚本</option>
                  <option value="SPY.US">标普 500 (SPY)</option>
                  <option value="QQQ.US">纳指 100 (QQQ)</option>
                  <option value="60_40">股债 60/40 (SPY+IEF)</option>
                </select>
                <div className="sl-effective-sub">
                  <span>生效：{BENCHMARK_LABELS[effBenchmark.value] || effBenchmark.value}</span>
                  <em className={`sl-src-pill src-${effBenchmark.source}`}>{sourceBadgeLabel(effBenchmark.source)}</em>
                </div>
              </div>
            </div>

            {/* 只读透传脚本自定义嵌套费率明细（面板未列出时完整保留，绝不覆写丢弃） */}
            {scriptCustomFee && (
              <details className="sl-custom-fee-box" open>
                <summary>
                  <span>根据脚本 · 自定义费率明细（只读透传）</span>
                  <em className="sl-src-pill src-script">{Object.keys(scriptCustomFee).length} 项</em>
                </summary>
                <div className="sl-custom-fee-kv tabular">
                  {Object.entries(scriptCustomFee).map(([k, v]) => (
                    <span key={k}>
                      <code>{k}</code>: <b>{v}</b>
                    </span>
                  ))}
                </div>
              </details>
            )}

            <div className="sl-bool-rows">
              <div className="sl-bool-row">
                <div className="sl-bool-label">
                  <span>FRED DTB3 无风险利率</span>
                  <em className={`sl-src-pill src-${effDtb3.source}`}>
                    {effDtb3.value ? "开启" : "关闭"} · {sourceBadgeLabel(effDtb3.source)}
                  </em>
                </div>
                <select
                  aria-label="FRED DTB3 无风险利率开关"
                  value={
                    fieldModes.use_dtb3_rf === "script"
                      ? "__script__"
                      : manualValues.use_dtb3_rf
                        ? "true"
                        : "false"
                  }
                  onChange={(e) => {
                    if (e.target.value === "__script__") resetFieldToScript("use_dtb3_rf");
                    else setFieldOverride("use_dtb3_rf", e.target.value === "true");
                  }}
                >
                  <option value="__script__">根据脚本</option>
                  <option value="true">手动：开启</option>
                  <option value="false">手动：关闭</option>
                </select>
              </div>
              <div className="sl-bool-row">
                <div className="sl-bool-label">
                  <span>闲置现金按 DTB3 计息</span>
                  <em className={`sl-src-pill src-${effCashInterest.source}`}>
                    {effCashInterest.value ? "开启" : "关闭"} · {sourceBadgeLabel(effCashInterest.source)}
                  </em>
                </div>
                <select
                  aria-label="闲置现金计息开关"
                  value={
                    fieldModes.cash_interest === "script"
                      ? "__script__"
                      : manualValues.cash_interest
                        ? "true"
                        : "false"
                  }
                  onChange={(e) => {
                    if (e.target.value === "__script__") resetFieldToScript("cash_interest");
                    else setFieldOverride("cash_interest", e.target.value === "true");
                  }}
                >
                  <option value="__script__">根据脚本</option>
                  <option value="true">手动：开启</option>
                  <option value="false">手动：关闭</option>
                </select>
              </div>
            </div>
          </section>
        </aside>

        {/* 右侧：脚本专属 5 大分析视图 */}
        <section ref={stageRef} className="bt-main-stage" aria-label="脚本回测成绩单与分析画布">
          <div className="bt-stage-tabs" role="tablist" aria-label="脚本回测分析视角">
            <button
              type="button"
              role="tab"
              aria-selected={stageTab === "curve"}
              className={stageTab === "curve" ? "active" : ""}
              onClick={() => setStageTab("curve")}
            >
              {activeScriptJob ? (
                <Loader2 size={14} className="spin" aria-hidden="true" />
              ) : (
                <Activity size={14} aria-hidden="true" />
              )}
              <span>
                收益与仓位{activeScriptJob ? ` ${activeScriptJob.progress}%` : ""}
              </span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={stageTab === "horizons"}
              className={stageTab === "horizons" ? "active" : ""}
              onClick={() => setStageTab("horizons")}
            >
              {activeHorizonJob ? (
                <Loader2 size={14} className="spin" aria-hidden="true" />
              ) : (
                <Grid2x2 size={14} aria-hidden="true" />
              )}
              <span>
                多起点回测{activeHorizonJob ? ` ${activeHorizonJob.progress}%` : ""}
              </span>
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
              aria-selected={stageTab === "compare"}
              className={stageTab === "compare" ? "active" : ""}
              onClick={() => setStageTab("compare")}
            >
              <GitCompareArrows size={14} aria-hidden="true" />
              <span>实验 PK{compareResult?.series?.length ? ` (${compareResult.series.length})` : ""}</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={stageTab === "report"}
              className={stageTab === "report" ? "active" : ""}
              onClick={() => setStageTab("report")}
            >
              <BarChart3 size={14} aria-hidden="true" />
              <span>专业量化报告</span>
            </button>
          </div>

          {stageTab === "curve" && (
            <>
              {!result ? (
                <div className="bt-chart-card sl-empty-stage">
                  <Code2 size={28} aria-hidden="true" />
                  <h3>尚未运行「{pyFilename || "未命名脚本"}」</h3>
                  <p>
                    按 <code>Ctrl+Enter</code> 或点击下方按钮开始回测。
                  </p>
                  <div className="sl-empty-actions">
                    <button
                      type="button"
                      className="button primary"
                      disabled={running || !pyCode.trim()}
                      onClick={() => void handleRunScript()}
                    >
                      {running ? (
                        <Loader2 size={14} className="spin" aria-hidden="true" />
                      ) : (
                        <Play size={14} aria-hidden="true" />
                      )}
                      <span className="tabular">
                        {running
                          ? `运行中${activeScriptJob ? ` ${activeScriptJob.progress}%` : "…"}`
                          : "立即运行"}
                      </span>
                    </button>
                    <button
                      type="button"
                      className="button secondary"
                      onClick={() => setStageTab("experiments")}
                    >
                      <History size={14} aria-hidden="true" />
                      <span>实验账本</span>
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <div className="bt-result-banner">
                    <div className="bt-result-title-row">
                      <h2>{result.name || pyFilename}</h2>
                      <span className="bt-meta-pill tabular">
                        {result.start_date} ~ {result.end_date} ({result.trading_days} 个交易日)
                      </span>
                      {result.effective_config && result.config_sources && (
                        <span className="bt-meta-pill tabular">
                          {result.effective_config.capital_currency ?? "旧口径"} {Number(result.effective_config.initial_capital ?? 5000).toLocaleString()} (
                          {sourceBadgeLabel(result.config_sources.initial_capital || "default")}) ·{" "}
                          {FEE_LABELS[String(result.effective_config.fee_model || "longbridge")] ||
                            result.effective_config.fee_model}{" "}
                          ({sourceBadgeLabel(result.config_sources.fee_model || "default")})
                        </span>
                      )}
                      {result.effective_config?.fee_model === "fixed_bps" && result.effective_config.cost_bps != null && (
                        <span className="bt-meta-pill tabular">
                          {result.effective_config.cost_bps} bps（{sourceBadgeLabel(result.config_sources?.cost_bps ?? "default")}）
                        </span>
                      )}
                      {result.causality_check?.checked && (
                        <span
                          className={`bt-meta-pill ${result.causality_check.passed ? "tone-good" : "tone-danger"}`}
                          title={result.causality_check.reason}
                        >
                          {result.causality_check.passed ? (
                            <>
                              <ShieldCheck size={12} aria-hidden="true" /> 因果抽查通过
                            </>
                          ) : (
                            <>
                              <ShieldAlert size={12} aria-hidden="true" /> 未来函数告警
                            </>
                          )}
                        </span>
                      )}
                      {result.cached_hit && (
                        <span
                          className="bt-meta-pill tone-cache"
                          title={
                            autoLoadInfo
                              ? "切换或载入脚本时已自动读取本地历史相同仿真缓存，免重复计算"
                              : "参数、脚本与行情均未变化，已直接读取本地缓存结果免重复计算"
                          }
                        >
                          {autoLoadInfo ? "已载入历史相同仿真缓存" : "相同仿真直读 · 免重算"}
                        </span>
                      )}
                    </div>
                  </div>

                  {configDirty && !running && (
                    <div className="bt-dirty-banner" role="status">
                      <span>{dirtyReasonText}，当前仍显示上次结果。</span>
                      <button
                        type="button"
                        className="bt-link-btn"
                        disabled={running || dateInvalid || !pyCode.trim()}
                        onClick={() => void handleRunScript()}
                      >
                        立即重新运行
                      </button>
                    </div>
                  )}

                  <div className="bt-kpi-grid">
                    <article className="bt-kpi-card">
                      <div className="bt-kpi-label">脚本累计收益</div>
                      <div className={`bt-kpi-value tabular ${pctToneClass(headline?.total_return_pct)}`}>
                        {fmtPct(headline?.total_return_pct, 1)}
                      </div>
                      <div className="bt-kpi-sub tabular">
                        <span>
                          年化{" "}
                          <b className={pctToneClass(headline?.cagr_pct)}>
                            {fmtPct(headline?.cagr_pct, 1)}
                          </b>
                        </span>
                        <span>·</span>
                        <span>
                          一直持有{" "}
                          <b className={pctToneClass(headline?.buy_hold_total_return_pct)}>
                            {fmtPct(headline?.buy_hold_total_return_pct, 1)}
                          </b>
                        </span>
                      </div>
                      <div className="bt-kpi-foot tabular">
                        同期 {result.benchmark_label}{" "}
                        <b className={pctToneClass(headline?.benchmark_total_return_pct)}>
                          {fmtPct(headline?.benchmark_total_return_pct, 1)}
                        </b>
                      </div>
                    </article>
                    <article className="bt-kpi-card">
                      <div className="bt-kpi-label">最大回撤</div>
                      <div className="bt-kpi-value tabular tone-text-danger">
                        {fmtPct(headline?.max_drawdown_pct, 1, false)}
                      </div>
                      <div className="bt-kpi-sub tabular">
                        最长套牢 {headline?.max_underwater_days ?? "—"} 个交易日
                      </div>
                      <div className="bt-kpi-foot tabular">
                        平均仓位 {tradeStats?.avg_exposure_pct != null ? `${Math.round(tradeStats.avg_exposure_pct)}%` : "—"} · 夏普{" "}
                        {fmtNum(metrics?.sharpe, 2)}
                      </div>
                    </article>
                    <article className="bt-kpi-card">
                      <div className="bt-kpi-label">调仓与换手</div>
                      <div className="bt-kpi-value tabular">{headline?.trade_count ?? 0} 笔</div>
                      <div className="bt-kpi-sub tabular">
                        年化换手 {tradeStats?.ann_turnover_pct != null ? `${tradeStats.ann_turnover_pct.toFixed(0)}%` : "—"}
                      </div>
                      <div className="bt-kpi-foot tabular">
                        手续费/损耗 {tradeStats?.cost_drag_pct != null ? `${tradeStats.cost_drag_pct.toFixed(2)}%` : "—"}
                      </div>
                    </article>
                    <article className="bt-kpi-card">
                      <div className="bt-kpi-label">近期是否依然有效</div>
                      <div className="bt-kpi-value">
                        <span className={`bt-split-badge tone-${splitDiag?.tone || "muted"}`}>
                          {splitDiag?.label || "样本较短"}
                        </span>
                      </div>
                      <div className="bt-kpi-sub tabular">
                        前段年化{" "}
                        <b className={pctToneClass(splitDiag?.in_sample?.cagr_pct)}>
                          {fmtPct(splitDiag?.in_sample?.cagr_pct, 1)}
                        </b>{" "}
                        → 近段{" "}
                        <b className={pctToneClass(splitDiag?.out_sample?.cagr_pct)}>
                          {fmtPct(splitDiag?.out_sample?.cagr_pct, 1)}
                        </b>
                      </div>
                      <div className="bt-kpi-foot tabular">
                        {splitDiag?.split_date ? `近段：${splitDiag.split_date} 起` : "需更长历史评估"}
                      </div>
                    </article>
                  </div>

                  <div className="bt-chart-card">
                    <div className="bt-card-bar">
                      <div className="bt-card-title">
                        <Activity size={16} aria-hidden="true" />
                        <h3>净值收益与回撤曲线</h3>
                      </div>
                      <div className="bt-seg-tabs" role="tablist" aria-label="收益图表子视图">
                        <button
                          type="button"
                          role="tab"
                          aria-selected={chartMode === "equity"}
                          className={chartMode === "equity" ? "active" : ""}
                          onClick={() => setChartMode("equity")}
                        >
                          收益曲线
                        </button>
                        <button
                          type="button"
                          role="tab"
                          aria-selected={chartMode === "drawdown"}
                          className={chartMode === "drawdown" ? "active" : ""}
                          onClick={() => setChartMode("drawdown")}
                        >
                          回撤水下
                        </button>
                      </div>
                    </div>
                    <BacktestChart
                      result={result}
                      compareResult={null}
                      mode={chartMode}
                      theme={theme}
                      isMobile={isMobile}
                    />
                  </div>

                  <WeightStackChart
                    weightsHistory={result.weights_history}
                    plotSeries={result.plot_series}
                    capitalSummary={result.capital_summary}
                    theme={theme}
                    reverse={reverse}
                    isMobile={isMobile}
                  />
                  <ExecutionFills result={result} />

                  {tranchesList.length > 0 && (
                    <ExecutionDetails title={`分批建仓与退出明细（${tranchesList.length} 笔批次）`}>
                      <div className="fa-table-wrap">
                        <table className="bt-table tabular">
                          <thead>
                            <tr>
                              <th>批次 ID</th>
                              <th>成交日</th>
                              <th>标的</th>
                              <th>方向</th>
                              <th>成交股数</th>
                              <th>成交价</th>
                              <th>费用</th>
                              <th>状态 / 触发条件</th>
                            </tr>
                          </thead>
                          <tbody>
                            {tranchesList.slice(-60).map((tr, idx) => (
                              <tr key={`${tr.tranche_id || idx}-${tr.exec_date}`}>
                                <td><code>{tr.tranche_id || "—"}</code></td>
                                <td>{tr.exec_date}</td>
                                <td>{tr.symbol.replace(/\.US$/, "")}</td>
                                <td className={tr.side === "BUY" ? "quote-up" : "quote-down"}>
                                  <b>{tr.side === "BUY" ? "买入" : "卖出"}</b>
                                </td>
                                <td>{tr.filled_qty}</td>
                                <td>{tr.fill_price != null ? tr.fill_price.toFixed(2) : "—"}</td>
                                <td>{tr.fee.toFixed(2)}</td>
                                <td>{tr.status === "filled" ? tr.trigger : `${tr.status} · ${tr.unfilled_reason || tr.trigger}`}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </ExecutionDetails>
                  )}
                </>
              )}
            </>
          )}

          {stageTab === "horizons" && (
            <HorizonMatrixView
              api={api}
              symbols={agentSymbols}
              executionSignature={currentParamsSig}
              minWarmupBars={matrixWarmup}
              prepareExecution={() => {
                const values = commitScript();
                if (values) delete values.benchmark;
                return values;
              }}
              strategyId="buy_and_hold"
              strategyName={pyFilename || "Python 脚本策略"}
              strategyParams={{}}
              overlays={EMPTY_OVERLAYS}
              defaultCostBps={effCostBps.value}
              startDate={startDate}
              endDate={endDate}
              scriptFile={pyFilename}
              scriptCode={pyCode}
              initialCapital={fieldModes.initial_capital === "override" ? manualValues.initial_capital : undefined}
              feeModel={fieldModes.fee_model === "override" ? manualValues.fee_model : undefined}
              shareRounding={fieldModes.share_rounding === "override" ? manualValues.share_rounding : undefined}
              slippageMode={fieldModes.slippage_mode === "override" ? manualValues.slippage_mode : undefined}
              slippageBps={fieldModes.slippage_bps === "override" ? manualValues.slippage_bps : undefined}
              useDtb3Rf={fieldModes.use_dtb3_rf === "override" ? manualValues.use_dtb3_rf : undefined}
              cashInterest={fieldModes.cash_interest === "override" ? manualValues.cash_interest : undefined}
              externalMatrix={externalHorizonSync.matrix}
              externalRevision={externalHorizonSync.revision}
              externalHorizonMonths={externalHorizonSync.horizonMonths}
              externalWindowMode={externalHorizonSync.windowMode}
              persistedMatrix={persistedHorizon?.matrix ?? null}
              persistedSig={persistedHorizon?.sig ?? ""}
              persistedHorizonMonths={persistedHorizon?.horizonMonths}
              persistedWindowMode={persistedHorizon?.windowMode}
              cacheScopeKey={scriptKey}
              onMatrixPersist={handlePersistHorizon}
              computeJobs={computeJobs}
              subView="scripts"
            />
          )}

          {stageTab === "experiments" && (
            <ExperimentLedgerView
              api={api as <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>}
              refreshToken={expRefreshToken}
              onCompareResult={handleCompareExperimentsResult}
              onRollbackCode={handleRollbackExperiment}
              onViewExperiment={handleViewExperiment}
            />
          )}

          {stageTab === "compare" && (
            <div className="bt-chart-card">
              <div className="bt-card-bar">
                <div className="bt-card-title">
                  <GitCompareArrows size={16} aria-hidden="true" />
                  <h3>多轮脚本实验同屏 PK</h3>
                </div>
                <button
                  type="button"
                  className="bt-chip-btn"
                  onClick={() => setStageTab("experiments")}
                >
                  去「实验账本」勾选 2–4 条实验
                </button>
              </div>
              {!compareResult?.available ? (
                <div className="fa-empty">
                  <p>在「实验账本」勾选 2–4 轮实验即可发起同屏 PK。</p>
                </div>
              ) : (
                <>
                  <BacktestChart
                    result={null}
                    compareResult={compareResult}
                    mode="compare"
                    theme={theme}
                    isMobile={isMobile}
                  />
                  <div className="fa-table-wrap">
                    <table className="bt-table tabular">
                      <thead>
                        <tr>
                          <th>实验方案</th>
                          <th>累计收益</th>
                          <th>年化 CAGR</th>
                          <th>最大回撤</th>
                          <th>夏普</th>
                          <th>样本外状态</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(compareResult.series ?? []).map((s) => (
                          <tr key={s.label}>
                            <td>{s.label}</td>
                            <td className={pctToneClass(s.total_return_pct)}>
                              {fmtPct(s.total_return_pct, 1)}
                            </td>
                            <td className={pctToneClass(s.cagr_pct)}>{fmtPct(s.cagr_pct, 1)}</td>
                            <td className="tone-text-danger">{fmtPct(s.max_drawdown_pct, 1, false)}</td>
                            <td>{fmtNum(s.sharpe, 2)}</td>
                            <td>{s.split_label || "—"}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>
          )}

          {stageTab === "report" && (
            <div className="bt-chart-card">
              <div className="bt-card-bar">
                <div className="bt-card-title">
                  <BarChart3 size={16} aria-hidden="true" />
                  <h3>脚本专业量化体检报告</h3>
                </div>
              </div>
              {!result ? (
                <div className="fa-empty">
                  <p>运行当前脚本后查看完整统计报告。</p>
                </div>
              ) : (
                <div className="bt-report-body">
                  {configDirty && !running && (
                    <div className="bt-dirty-banner" role="status">
                      <span>{dirtyReasonText}，当前仍显示上次结果。</span>
                      <button
                        type="button"
                        className="bt-link-btn"
                        disabled={running || dateInvalid || !pyCode.trim()}
                        onClick={() => void handleRunScript()}
                      >
                        立即重新运行
                      </button>
                    </div>
                  )}
                  <div className="bt-metrics-grid tabular">
                    <div>
                      <span>年化收益 (CAGR)</span>
                      <b className={pctToneClass(metrics?.cagr_pct)}>{fmtPct(metrics?.cagr_pct, 2)}</b>
                    </div>
                    <div><span>年化波动率</span><b>{fmtPct(metrics?.ann_vol_pct, 2, false)}</b></div>
                    <div><span>夏普比率 (Sharpe)</span><b>{fmtNum(metrics?.sharpe, 2)}</b></div>
                    <div><span>索提诺比率 (Sortino)</span><b>{fmtNum(metrics?.sortino, 2)}</b></div>
                    <div><span>卡玛比率 (Calmar)</span><b>{fmtNum(metrics?.calmar, 2)}</b></div>
                    <div>
                      <span>最大回撤</span>
                      <b className="tone-text-danger">{fmtPct(metrics?.max_drawdown_pct, 2, false)}</b>
                    </div>
                    <div>
                      <span>CAPM Alpha</span>
                      <b className={pctToneClass(metrics?.alpha_pct)}>{fmtPct(metrics?.alpha_pct, 2)}</b>
                    </div>
                    <div><span>CAPM Beta</span><b>{fmtNum(metrics?.beta, 2)}</b></div>
                    <div><span>95% VaR / CVaR</span><b>{fmtPct(metrics?.var95_pct, 2, false)} / {fmtPct(metrics?.cvar95_pct, 2, false)}</b></div>
                    <div><span>年化换手率</span><b>{tradeStats?.ann_turnover_pct != null ? `${tradeStats.ann_turnover_pct.toFixed(1)}%` : "—"}</b></div>
                    <div><span>成本损耗</span><b>{fmtPct(tradeStats?.cost_drag_pct, 2, false)}</b></div>
                    <div><span>PSR 胜出概率</span><b>{metrics?.psr_pct != null ? `${metrics.psr_pct.toFixed(1)}%` : "—"}</b></div>
                  </div>
                  {yearlyRows.length > 0 && (
                    <div className="fa-table-wrap">
                      <table className="bt-table tabular">
                        <thead>
                          <tr>
                            <th>年份</th>
                            <th>脚本年度收益</th>
                          </tr>
                        </thead>
                        <tbody>
                          {yearlyRows.map((yr) => (
                            <tr key={yr.year}>
                              <td>{yr.year}</td>
                              <td className={pctToneClass(yr.return_pct)}>{fmtPct(yr.return_pct, 1)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                  {result.disclaimer && <p className="bt-disclaimer">{result.disclaimer}</p>}
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
export default ScriptLab;
