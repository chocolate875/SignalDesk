import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Calendar,
  Code2,
  GitCompareArrows,
  Grid2x2,
  History,
  Loader2,
  Play,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  X,
} from "lucide-react";
import { BacktestChart } from "./BacktestChart";
import ExperimentLedgerView from "./ExperimentLedgerView";
import { HorizonMatrixView } from "./HorizonMatrixView";
import PythonScriptPanel, { type ScriptLoadedEvent } from "./PythonScriptPanel";
import WeightStackChart from "./WeightStackChart";
import type {
  BacktestCompareResult,
  BacktestOverlayOptions,
  BacktestResult,
  BacktestWorkbenchState,
  BenchmarkId,
  CausalityCheckResult,
  ExperimentRecord,
  FeeModelId,
  HorizonMatrixResult,
  HorizonWindowMode,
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

type Props = {
  active: boolean;
  api: ApiFn;
  theme: "light" | "dark";
  reverse: boolean;
  isMobile?: boolean;
  workbenchMeta?: WorkbenchMeta | null;
  computeJobs?: ComputeJobsController;
  notify?: (msg: string) => void;
  jumpSignal?: { seq: number; stageTab?: string } | null;
};

const EMPTY_SYMBOLS: string[] = [];

const DEFAULT_SCRIPT_PANEL_CONFIG: Required<ScriptDeclaredConfig> = {
  initial_capital: 100000,
  fee_model: "fixed_bps",
  cost_bps: 10,
  share_rounding: "fractional",
  slippage_mode: "none",
  slippage_bps: 0,
  benchmark: "SPY.US",
  use_dtb3_rf: false,
  cash_interest: false,
};

function normalizeDisplayTicker(raw: string): string {
  const s = raw.trim().toUpperCase();
  if (!s) return "";
  if (s.includes(".")) return s;
  if (/^\d{1,5}$/.test(s)) return `${s.padStart(5, "0")}.HK`;
  if (/^\d{6}$/.test(s)) return s.startsWith("6") ? `${s}.SH` : `${s}.SZ`;
  return `${s}.US`;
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
    const v = valRaw.trim();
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
    FEE_MODEL: "fee_model",
    COST_BPS: "cost_bps",
    SHARE_ROUNDING: "share_rounding",
    SLIPPAGE_MODE: "slippage_mode",
    SLIPPAGE_BPS: "slippage_bps",
    BENCHMARK: "benchmark",
    USE_DTB3_RF: "use_dtb3_rf",
    CASH_INTEREST: "cash_interest",
  };
  for (const [constName, fieldKey] of Object.entries(topMap)) {
    const re = new RegExp(`(?:^|\\n)\\s*${constName}\\s*=\\s*([^\\n#]+)`);
    const m = code.match(re);
    if (m) assignKeyVal(fieldKey, m[1]);
  }

  const cfgMatch = code.match(/(?:^|\n)\s*CONFIG\s*=\s*\{([\s\S]*?)\}/);
  if (cfgMatch) {
    const entryRe = /["']([a-zA-Z0-9_]+)["']\s*:\s*([^,\n}#]+)/g;
    let m: RegExpExecArray | null;
    while ((m = entryRe.exec(cfgMatch[1])) !== null) {
      assignKeyVal(m[1].toLowerCase(), m[2]);
    }
  }

  const config: ScriptDeclaredConfig = {};
  if (typeof rawCfg.initial_capital === "number") {
    config.initial_capital = Math.max(100, Math.min(100_000_000, rawCfg.initial_capital));
  }
  if (
    typeof rawCfg.fee_model === "string" &&
    ["fixed_bps", "auto", "us_tiered", "hk_tiered", "cn_a_share"].includes(rawCfg.fee_model.toLowerCase())
  ) {
    config.fee_model = rawCfg.fee_model.toLowerCase() as FeeModelId;
  }
  if (typeof rawCfg.cost_bps === "number") {
    config.cost_bps = Math.max(0, Math.min(100, rawCfg.cost_bps));
  }
  if (
    typeof rawCfg.share_rounding === "string" &&
    ["fractional", "whole", "lot"].includes(rawCfg.share_rounding.toLowerCase())
  ) {
    config.share_rounding = rawCfg.share_rounding.toLowerCase() as ShareRoundingMode;
  }
  if (
    typeof rawCfg.slippage_mode === "string" &&
    ["none", "fixed_bps", "amihud"].includes(rawCfg.slippage_mode.toLowerCase())
  ) {
    config.slippage_mode = rawCfg.slippage_mode.toLowerCase() as SlippageMode;
  }
  if (typeof rawCfg.slippage_bps === "number") {
    config.slippage_bps = Math.max(0, Math.min(50, rawCfg.slippage_bps));
  }
  if (typeof rawCfg.benchmark === "string") {
    const u = rawCfg.benchmark.toUpperCase();
    const bm = u === "SPY" ? "SPY.US" : u === "QQQ" ? "QQQ.US" : u === "60/40" ? "60_40" : u;
    if (bm === "SPY.US" || bm === "QQQ.US" || bm === "60_40") {
      config.benchmark = bm;
    }
  }
  if (typeof rawCfg.use_dtb3_rf === "boolean") config.use_dtb3_rf = rawCfg.use_dtb3_rf;
  if (typeof rawCfg.cash_interest === "boolean") config.cash_interest = rawCfg.cash_interest;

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

function pctToneClass(v: number | null | undefined, reverse: boolean): string {
  if (v == null || !Number.isFinite(v) || Math.abs(v) < 1e-9) return "";
  const up = v > 0;
  return up ? (reverse ? "down" : "up") : reverse ? "up" : "down";
}

export function ScriptLab({
  active,
  api,
  theme,
  reverse,
  isMobile = false,
  workbenchMeta = null,
  computeJobs,
  notify,
  jumpSignal = null,
}: Props) {
  // 独立脚本编辑器状态（绝不与内置策略回测共享任何 result 或 tab 状态）
  const [pyFilename, setPyFilename] = useState("dual_momentum_rotation.py");
  const [pyCode, setPyCode] = useState("");
  const [pyHypothesis, setPyHypothesis] = useState("");

  // 按脚本文件名独立缓存回测结果与未来函数体检结果，切换脚本绝不串态
  const [resultsByScript, setResultsByScript] = useState<Record<string, BacktestResult>>({});
  const [causalityByScript, setCausalityByScript] = useState<Record<string, CausalityCheckResult>>({});
  const [lastRunCodeByScript, setLastRunCodeByScript] = useState<Record<string, string>>({});

  // 真实资金、多市场费率、滑点、DTB3 与时间区间（默认近 2 年）
  const initialRange = useMemo(() => computePresetDates("2y"), []);
  const [datePreset, setDatePreset] = useState<DatePreset>("2y");
  const [startDate, setStartDate] = useState(initialRange.start);
  const [endDate, setEndDate] = useState(initialRange.end);
  const [benchmark, setBenchmark] = useState<BenchmarkId>("SPY.US");
  const [initialCapital, setInitialCapital] = useState<number>(100000);
  const [feeModel, setFeeModel] = useState<FeeModelId>("fixed_bps");
  const [costBps, setCostBps] = useState<number>(10);
  const [shareRounding, setShareRounding] = useState<ShareRoundingMode>("fractional");
  const [slippageMode, setSlippageMode] = useState<SlippageMode>("none");
  const [slippageBps, setSlippageBps] = useState<number>(0);
  const [useDtb3Rf, setUseDtb3Rf] = useState<boolean>(false);
  const [cashInterest, setCashInterest] = useState<boolean>(false);

  // 脚本内声明的 UNIVERSE 与 CONFIG 实时解析（用于标的回显与脚本优先同步）
  const parsedScriptMeta = useMemo(() => parseScriptMetaFromCode(pyCode), [pyCode]);
  const scriptUniverse = parsedScriptMeta.universe;
  const scriptConfig = parsedScriptMeta.config;
  const scriptHasConfig = Object.keys(scriptConfig).length > 0;

  const applyConfigToPanel = useCallback((cfg: ScriptDeclaredConfig, resetUndeclared: boolean) => {
    const base = resetUndeclared ? DEFAULT_SCRIPT_PANEL_CONFIG : null;
    if (cfg.initial_capital != null) setInitialCapital(cfg.initial_capital);
    else if (base) setInitialCapital(base.initial_capital);
    if (cfg.fee_model != null) setFeeModel(cfg.fee_model);
    else if (base) setFeeModel(base.fee_model);
    if (cfg.cost_bps != null) setCostBps(cfg.cost_bps);
    else if (base) setCostBps(base.cost_bps);
    if (cfg.share_rounding != null) setShareRounding(cfg.share_rounding);
    else if (base) setShareRounding(base.share_rounding);
    if (cfg.slippage_mode != null) setSlippageMode(cfg.slippage_mode);
    else if (base) setSlippageMode(base.slippage_mode);
    if (cfg.slippage_bps != null) setSlippageBps(cfg.slippage_bps);
    else if (base) setSlippageBps(base.slippage_bps);
    if (cfg.benchmark != null) setBenchmark(cfg.benchmark);
    else if (base) setBenchmark(base.benchmark);
    if (cfg.use_dtb3_rf != null) setUseDtb3Rf(cfg.use_dtb3_rf);
    else if (base) setUseDtb3Rf(base.use_dtb3_rf);
    if (cfg.cash_interest != null) setCashInterest(cfg.cash_interest);
    else if (base) setCashInterest(base.cash_interest);
  }, []);

  const handleScriptLoaded = useCallback(
    (evt: ScriptLoadedEvent) => {
      const cfg =
        evt.declared_config && Object.keys(evt.declared_config).length > 0
          ? evt.declared_config
          : parseScriptMetaFromCode(evt.code).config;
      // 切换文件、载入模板或检测到磁盘外部更新时，优先按脚本声明回显面板（未声明字段恢复默认）
      applyConfigToPanel(cfg, evt.source !== "save");
    },
    [applyConfigToPanel],
  );

  // 内置编辑器内修改 CONFIG / 顶层常量时，也实时回显到面板（不影响用户后续在面板上的临时修改）
  const prevScriptCfgSigRef = useRef<string>("");
  useEffect(() => {
    const sig = JSON.stringify(scriptConfig);
    if (sig === prevScriptCfgSigRef.current) return;
    const isInitialEmpty = prevScriptCfgSigRef.current === "" && sig === "{}";
    prevScriptCfgSigRef.current = sig;
    if (!isInitialEmpty && Object.keys(scriptConfig).length > 0) {
      applyConfigToPanel(scriptConfig, false);
    }
  }, [applyConfigToPanel, scriptConfig]);

  // 对比面板当前值与脚本声明值，判断是否被用户临时手动修改
  const panelOverriddenFromScript = useMemo(() => {
    if (!scriptHasConfig) return false;
    if (scriptConfig.initial_capital != null && initialCapital !== scriptConfig.initial_capital) return true;
    if (scriptConfig.fee_model != null && feeModel !== scriptConfig.fee_model) return true;
    if (scriptConfig.cost_bps != null && costBps !== scriptConfig.cost_bps) return true;
    if (scriptConfig.share_rounding != null && shareRounding !== scriptConfig.share_rounding) return true;
    if (scriptConfig.slippage_mode != null && slippageMode !== scriptConfig.slippage_mode) return true;
    if (scriptConfig.slippage_bps != null && slippageBps !== scriptConfig.slippage_bps) return true;
    if (scriptConfig.benchmark != null && benchmark !== scriptConfig.benchmark) return true;
    if (scriptConfig.use_dtb3_rf != null && useDtb3Rf !== scriptConfig.use_dtb3_rf) return true;
    if (scriptConfig.cash_interest != null && cashInterest !== scriptConfig.cash_interest) return true;
    return false;
  }, [
    benchmark,
    cashInterest,
    costBps,
    feeModel,
    initialCapital,
    scriptConfig,
    scriptHasConfig,
    shareRounding,
    slippageBps,
    slippageMode,
    useDtb3Rf,
  ]);

  // 右侧分析画布状态（脚本专属 5 个页签）
  const [stageTab, setStageTab] = useState<ScriptStageTab>("curve");
  const [chartMode, setChartMode] = useState<"equity" | "drawdown">("equity");
  const [submittingRun, setSubmittingRun] = useState(false);
  const [checkingCausality, setCheckingCausality] = useState(false);
  const [error, setError] = useState("");
  const [expRefreshToken, setExpRefreshToken] = useState(0);
  const [compareResult, setCompareResult] = useState<BacktestCompareResult | null>(null);
  const [externalHorizonSync, setExternalHorizonSync] = useState<{
    revision: number;
    matrix: HorizonMatrixResult | null;
    horizonMonths?: number;
    windowMode?: HorizonWindowMode;
  }>({ revision: 0, matrix: null });

  const lastSyncedRevRef = useRef<number>(0);
  const activePropRef = useRef<boolean>(active);
  activePropRef.current = active;

  const activeScriptJob = computeJobs?.getRunningByKind("python_script") ?? null;
  const activeCausalityJob = computeJobs?.getRunningByKind("causality_check") ?? null;
  const running = submittingRun || Boolean(activeScriptJob);
  const causalityBusy = checkingCausality || Boolean(activeCausalityJob);

  const pushNotice = useCallback(
    (msg: string) => {
      if (msg.trim()) notify?.(msg);
    },
    [notify],
  );

  // 响应右下角任务浮层「查看」跳转至指定子页签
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
  const pyCausality = causalityByScript[scriptKey] ?? null;
  const codeChangedSinceRun = Boolean(
    result && lastRunCodeByScript[scriptKey] != null && lastRunCodeByScript[scriptKey] !== pyCode,
  );
  const dateInvalid = Boolean(startDate && endDate && startDate >= endDate);

  // 切换脚本文件名时自动重置错误与临时提示，只展示该脚本自己的缓存结果
  const handleSelectFilename = useCallback((nextName: string) => {
    setPyFilename(nextName);
    setError("");
  }, []);

  const handleRunScript = useCallback(
    async (overrides?: { start_date?: string | null; end_date?: string | null; code?: string; filename?: string }) => {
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
      const payload = {
        script_file: effFile.trim() || null,
        script_code: effCode,
        name: "",
        hypothesis: pyHypothesis.trim(),
        actor: "用户",
        symbols: [],
        benchmark,
        start_date: effStart || null,
        end_date: effEnd || null,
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
      };
      setError("");
      if (computeJobs) {
        setSubmittingRun(true);
        const startedId = await computeJobs.startJob<BacktestResult>({
          kind: "python_script",
          title: displayFile,
          payload,
          target: { subView: "scripts", stageTab: "curve" },
          onDone: (res) => {
            setResultsByScript((prev) => ({ ...prev, [key]: res }));
            setLastRunCodeByScript((prev) => ({ ...prev, [key]: effCode }));
            if (res.causality_check) {
              setCausalityByScript((prev) => ({ ...prev, [key]: res.causality_check! }));
            }
            setExpRefreshToken((v) => v + 1);
            if (activePropRef.current) setStageTab("curve");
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
        setResultsByScript((prev) => ({ ...prev, [key]: res }));
        setLastRunCodeByScript((prev) => ({ ...prev, [key]: effCode }));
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
      benchmark,
      cashInterest,
      computeJobs,
      costBps,
      endDate,
      feeModel,
      initialCapital,
      pushNotice,
      pyCode,
      pyFilename,
      pyHypothesis,
      shareRounding,
      slippageBps,
      slippageMode,
      startDate,
      useDtb3Rf,
    ],
  );

  const handleCheckCausality = useCallback(async () => {
    if (!pyCode.trim()) {
      setError("请先编写或载入 Python 策略代码");
      return;
    }
    const key = pyFilename.trim() || "__inline__";
    const displayFile = pyFilename.trim() || "当前脚本";
    const payload = {
      script_file: pyFilename.trim() || null,
      script_code: pyCode,
      symbols: [],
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
      pushNotice(res.passed ? "未来函数体检通过" : `检测到未来函数风险：${res.reason}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "未来函数体检失败");
    } finally {
      setCheckingCausality(false);
    }
  }, [api, computeJobs, endDate, pushNotice, pyCode, pyFilename, startDate]);

  // 仅当脚本回测页处于激活状态时响应 Ctrl+Enter / Cmd+Enter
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

  // 仅同步针对脚本回测（target_view === "scripts"）的 Agent 动作，彻底不吃内置策略结果
  useEffect(() => {
    const rev = workbenchMeta?.revision ?? 0;
    if (!rev || rev <= lastSyncedRevRef.current) return;
    if (workbenchMeta?.target_view !== "scripts") return;
    let cancelled = false;
    (async () => {
      try {
        const state = await api<BacktestWorkbenchState>("/backtest/workbench");
        if (cancelled) return;
        lastSyncedRevRef.current = state.revision;
        const cfg = state.config;
        const nextFile = cfg.script_file || pyFilename;
        if (cfg.script_file) setPyFilename(cfg.script_file);
        if (cfg.script_code) setPyCode(cfg.script_code);
        if (cfg.benchmark) setBenchmark(cfg.benchmark);
        if (cfg.initial_capital != null) setInitialCapital(cfg.initial_capital);
        if (cfg.fee_model) setFeeModel(cfg.fee_model);
        if (cfg.cost_bps != null) setCostBps(cfg.cost_bps);
        if (cfg.share_rounding) setShareRounding(cfg.share_rounding);
        if (cfg.slippage_mode) setSlippageMode(cfg.slippage_mode);
        if (cfg.slippage_bps != null) setSlippageBps(cfg.slippage_bps);
        if (cfg.use_dtb3_rf != null) setUseDtb3Rf(cfg.use_dtb3_rf);
        if (cfg.cash_interest != null) setCashInterest(cfg.cash_interest);
        setStartDate(cfg.start_date ?? "");
        setEndDate(cfg.end_date ?? "");
        setDatePreset(cfg.start_date || cfg.end_date ? "custom" : "all");

        const key = (nextFile || "__inline__").trim() || "__inline__";
        if (state.last_script_backtest) {
          setResultsByScript((prev) => ({ ...prev, [key]: state.last_script_backtest! }));
          setExpRefreshToken((v) => v + 1);
        }
        if (state.last_causality) {
          setCausalityByScript((prev) => ({ ...prev, [key]: state.last_causality! }));
        }
        if (state.last_script_horizons) {
          setExternalHorizonSync({
            revision: state.revision,
            matrix: state.last_script_horizons,
            horizonMonths: cfg.horizon_months,
            windowMode: cfg.horizon_window_mode,
          });
        }
        if (state.last_script_compare) {
          setCompareResult(state.last_script_compare);
        }
        const tab = cfg.active_tab;
        if (tab === "curve" || tab === "horizons" || tab === "experiments" || tab === "compare" || tab === "report") {
          setStageTab(tab);
        }
      } catch {
        // 静默忽略网络瞬断
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [api, pyFilename, workbenchMeta?.revision, workbenchMeta?.target_view]);

  const applyDatePreset = (preset: Exclude<DatePreset, "custom">) => {
    const { start, end } = computePresetDates(preset);
    setDatePreset(preset);
    setStartDate(start);
    setEndDate(end);
    // 仅当当前脚本已有结果时重跑当前脚本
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
      applyConfigToPanel(parseScriptMetaFromCode(exp.script_code).config, true);
      setStageTab("curve");
      pushNotice(`已从实验账本载入「${exp.name}」代码至编辑器，点击「运行脚本」即可复现`);
    },
    [applyConfigToPanel, pushNotice],
  );

  const handleCompareExperimentsResult = useCallback(
    (cmp: BacktestCompareResult) => {
      setCompareResult(cmp);
      setStageTab("compare");
      pushNotice(`已完成 ${cmp.series?.length ?? 0} 轮实验同屏对比`);
    },
    [pushNotice],
  );

  const headline = result?.headline;
  const metrics = result?.metrics;
  const tradeStats = result?.trade_stats;
  const splitDiag = result?.split_diagnosis;

  const yearlyRows = useMemo(() => result?.yearly_returns ?? [], [result?.yearly_returns]);

  return (
    <div className="bt-shell sl-page">
      {/* 顶部脚本专属控制栏 */}
      <div className="bt-command-bar sl-command-bar">
        <div className="bt-cmd-left">
          <span className="sl-mode-pill">
            <Code2 size={14} aria-hidden="true" />
            <span>Python 自由脚本</span>
          </span>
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
            className={`button primary bt-cmd-run ${codeChangedSinceRun ? "is-dirty" : ""}`}
            disabled={running || dateInvalid || !pyCode.trim()}
            title="运行当前 Python 脚本策略（快捷键 Ctrl+Enter）"
            onClick={() => void handleRunScript()}
          >
            {running ? <Loader2 size={15} className="spin" aria-hidden="true" /> : <Play size={15} aria-hidden="true" />}
            <span className="tabular">
              {running
                ? `运行中${activeScriptJob ? ` ${activeScriptJob.progress}%` : "…"}`
                : codeChangedSinceRun
                  ? "重跑脚本"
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
        {/* 左侧：独立 Python 策略研发与资金费率配置 */}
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
              causalityResult={pyCausality}
              onChangeFilename={handleSelectFilename}
              onChangeCode={setPyCode}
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
              {panelOverriddenFromScript ? (
                <button
                  type="button"
                  className="bt-link-btn sl-restore-btn"
                  onClick={() => applyConfigToPanel(scriptConfig, true)}
                  title="恢复为脚本 CONFIG 中声明的默认参数"
                >
                  恢复脚本值
                </button>
              ) : scriptHasConfig ? (
                <span className="bt-step-hint">已同步脚本 CONFIG</span>
              ) : null}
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

            <div className="bt-cap-grid">
              <label className="bt-cap-field">
                <span>初始资金</span>
                <input
                  type="number"
                  min={100}
                  max={100000000}
                  step={10000}
                  value={initialCapital}
                  onChange={(e) => setInitialCapital(Math.max(100, Number(e.target.value) || 100000))}
                />
              </label>
              <label className="bt-cap-field">
                <span>费率模板</span>
                <select value={feeModel} onChange={(e) => setFeeModel(e.target.value as FeeModelId)}>
                  <option value="fixed_bps">固定基点 ({costBps} bps)</option>
                  <option value="auto">按市场自动匹配</option>
                  <option value="us_tiered">美股阶梯费率 (最低$1.99)</option>
                  <option value="hk_tiered">港股费率 (含印花税)</option>
                  <option value="cn_a_share">A股费率 (最低¥5+印花税)</option>
                </select>
              </label>
              {feeModel === "fixed_bps" && (
                <label className="bt-cap-field">
                  <span>单边费率 (bps)</span>
                  <input
                    type="number"
                    min={0}
                    max={100}
                    step={1}
                    value={costBps}
                    onChange={(e) => setCostBps(Math.max(0, Math.min(100, Number(e.target.value) || 0)))}
                  />
                </label>
              )}
              <label className="bt-cap-field">
                <span>股数取整</span>
                <select value={shareRounding} onChange={(e) => setShareRounding(e.target.value as ShareRoundingMode)}>
                  <option value="fractional">碎股（精确比例）</option>
                  <option value="whole">整股向下取整</option>
                  <option value="lot">港/A股按整手取整</option>
                </select>
              </label>
              <label className="bt-cap-field">
                <span>滑点模型</span>
                <select value={slippageMode} onChange={(e) => setSlippageMode(e.target.value as SlippageMode)}>
                  <option value="none">无额外滑点</option>
                  <option value="fixed_bps">固定滑点 ({slippageBps} bps)</option>
                  <option value="amihud">Amihud 动态流动性冲击</option>
                </select>
              </label>
              {slippageMode === "fixed_bps" && (
                <label className="bt-cap-field">
                  <span>单边滑点 (bps)</span>
                  <input
                    type="number"
                    min={0}
                    max={50}
                    step={1}
                    value={slippageBps}
                    onChange={(e) => setSlippageBps(Math.max(0, Math.min(50, Number(e.target.value) || 0)))}
                  />
                </label>
              )}
              <label className="bt-cap-field">
                <span>对照基准</span>
                <select value={benchmark} onChange={(e) => setBenchmark(e.target.value as BenchmarkId)}>
                  <option value="SPY.US">标普 500 (SPY)</option>
                  <option value="QQQ.US">纳指 100 (QQQ)</option>
                  <option value="60_40">股债 60/40 (SPY+IEF)</option>
                </select>
              </label>
            </div>
            <div className="bt-cap-checks">
              <label>
                <input
                  type="checkbox"
                  checked={useDtb3Rf}
                  onChange={(e) => setUseDtb3Rf(e.target.checked)}
                />
                <span>使用 FRED DTB3 3M 实际无风险利率</span>
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={cashInterest}
                  onChange={(e) => setCashInterest(e.target.checked)}
                />
                <span>闲置现金按 DTB3 计息</span>
              </label>
            </div>
          </section>
        </aside>

        {/* 右侧：脚本专属 5 大分析视图 */}
        <section className="bt-main-stage" aria-label="脚本回测成绩单与分析画布">
          <div className="bt-stage-tabs" role="tablist" aria-label="脚本回测分析视角">
            <button
              type="button"
              role="tab"
              aria-selected={stageTab === "curve"}
              className={stageTab === "curve" ? "active" : ""}
              onClick={() => setStageTab("curve")}
            >
              <Activity size={14} aria-hidden="true" />
              <span>收益与仓位</span>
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
                      {result.causality_check?.checked && (
                        <span
                          className={`bt-meta-pill ${result.causality_check.passed ? "tone-good" : "tone-danger"}`}
                          title={result.causality_check.reason}
                        >
                          {result.causality_check.passed ? (
                            <>
                              <ShieldCheck size={12} aria-hidden="true" /> 零未来函数通过
                            </>
                          ) : (
                            <>
                              <ShieldAlert size={12} aria-hidden="true" /> 未来函数告警
                            </>
                          )}
                        </span>
                      )}
                      {codeChangedSinceRun && (
                        <span className="bt-meta-pill tone-warn">代码已编辑 · 点「重跑脚本」刷新</span>
                      )}
                    </div>
                  </div>

                  {/* 4 张白话成绩单 */}
                  <div className="bt-kpi-grid">
                    <article className="bt-kpi-card">
                      <div className="bt-kpi-label">脚本累计收益</div>
                      <div className={`bt-kpi-value tabular ${pctToneClass(headline?.total_return_pct, reverse)}`}>
                        {fmtPct(headline?.total_return_pct, 1)}
                      </div>
                      <div className="bt-kpi-sub tabular">
                        <span>年化 {fmtPct(headline?.cagr_pct, 1)}</span>
                        <span>·</span>
                        <span>一直持有 {fmtPct(headline?.buy_hold_total_return_pct, 1)}</span>
                      </div>
                      <div className="bt-kpi-foot tabular">
                        同期 {result.benchmark_label} {fmtPct(headline?.benchmark_total_return_pct, 1)}
                      </div>
                    </article>
                    <article className="bt-kpi-card">
                      <div className="bt-kpi-label">最大回撤</div>
                      <div className="bt-kpi-value tabular">{fmtPct(headline?.max_drawdown_pct, 1, false)}</div>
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
                        前段年化 {fmtPct(splitDiag?.in_sample?.cagr_pct, 1)} → 近段{" "}
                        {fmtPct(splitDiag?.out_sample?.cagr_pct, 1)}
                      </div>
                      <div className="bt-kpi-foot tabular">
                        {splitDiag?.split_date ? `近段：${splitDiag.split_date} 起` : "需更长历史评估"}
                      </div>
                    </article>
                  </div>

                  {/* 净值与回撤主图 */}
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

                  {/* 真实资金费用条 + 每日权重堆叠图 + 脚本自建 plot_series 副图 */}
                  <WeightStackChart
                    weightsHistory={result.weights_history}
                    plotSeries={result.plot_series}
                    capitalSummary={result.capital_summary}
                    theme={theme}
                    reverse={reverse}
                    isMobile={isMobile}
                  />
                </>
              )}
            </>
          )}

          {stageTab === "horizons" && (
            <HorizonMatrixView
              api={api}
              symbols={EMPTY_SYMBOLS}
              strategyId="buy_and_hold"
              strategyName={pyFilename || "Python 脚本策略"}
              strategyParams={{}}
              overlays={EMPTY_OVERLAYS}
              defaultCostBps={costBps}
              startDate={startDate}
              endDate={endDate}
              scriptFile={pyFilename}
              scriptCode={pyCode}
              initialCapital={initialCapital}
              feeModel={feeModel}
              shareRounding={shareRounding}
              slippageMode={slippageMode}
              slippageBps={slippageBps}
              useDtb3Rf={useDtb3Rf}
              cashInterest={cashInterest}
              externalMatrix={externalHorizonSync.matrix}
              externalRevision={externalHorizonSync.revision}
              externalHorizonMonths={externalHorizonSync.horizonMonths}
              externalWindowMode={externalHorizonSync.windowMode}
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
                            <td className={pctToneClass(s.total_return_pct, reverse)}>
                              {fmtPct(s.total_return_pct, 1)}
                            </td>
                            <td className={pctToneClass(s.cagr_pct, reverse)}>{fmtPct(s.cagr_pct, 1)}</td>
                            <td>{fmtPct(s.max_drawdown_pct, 1, false)}</td>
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
                  <div className="bt-metrics-grid tabular">
                    <div><span>年化收益 (CAGR)</span><b>{fmtPct(metrics?.cagr_pct, 2)}</b></div>
                    <div><span>年化波动率</span><b>{fmtPct(metrics?.ann_vol_pct, 2, false)}</b></div>
                    <div><span>夏普比率 (Sharpe)</span><b>{fmtNum(metrics?.sharpe, 2)}</b></div>
                    <div><span>索提诺比率 (Sortino)</span><b>{fmtNum(metrics?.sortino, 2)}</b></div>
                    <div><span>卡玛比率 (Calmar)</span><b>{fmtNum(metrics?.calmar, 2)}</b></div>
                    <div><span>最大回撤</span><b>{fmtPct(metrics?.max_drawdown_pct, 2, false)}</b></div>
                    <div><span>CAPM Alpha</span><b>{fmtPct(metrics?.alpha_pct, 2)}</b></div>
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
                              <td className={pctToneClass(yr.return_pct, reverse)}>{fmtPct(yr.return_pct, 1)}</td>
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
