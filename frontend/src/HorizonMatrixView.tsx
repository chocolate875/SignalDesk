import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BookmarkPlus,
  CandlestickChart as CandleIcon,
  Grid2x2,
  Loader2,
  Play,
  RefreshCw,
} from "lucide-react";
import type {
  BacktestOverlayOptions,
  FeeModelId,
  HorizonCell,
  HorizonCellStatus,
  HorizonMatrixRequestPayload,
  HorizonMatrixResult,
  HorizonWindowMode,
  RebalanceFreq,
  ShareRoundingMode,
  SlippageMode,
  StrategyId,
  StrategyPortfolioItem,
  WeightMode,
} from "./types";
import type { ComputeJobsController } from "./useComputeJobs";

type ApiFn = <T = Record<string, unknown>>(
  path: string,
  init?: RequestInit & { timeoutMs?: number },
) => Promise<T>;

type Props = {
  api: ApiFn;
  prepareExecution: () => Record<string, unknown> | null;
  executionSignature?: string;
  minWarmupBars?: number;
  symbols: string[];
  items?: StrategyPortfolioItem[];
  weightMode?: WeightMode;
  rebalance?: RebalanceFreq;
  includePortfolioRow?: boolean;
  strategyId: StrategyId;
  strategyName: string;
  strategyParams: Record<string, number | boolean | string>;
  overlays: BacktestOverlayOptions;
  defaultCostBps: number;
  startDate: string;
  endDate: string;
  scriptFile?: string | null;
  scriptCode?: string | null;
  capitalCurrency?: "USD" | "HKD" | "CNY";
  initialCapital?: number;
  feeModel?: FeeModelId;
  shareRounding?: ShareRoundingMode;
  slippageMode?: SlippageMode;
  slippageBps?: number;
  useDtb3Rf?: boolean;
  cashInterest?: boolean;
  externalMatrix?: HorizonMatrixResult | null;
  externalRevision?: number;
  externalHorizonMonths?: number;
  externalWindowMode?: HorizonWindowMode;
  persistedMatrix?: HorizonMatrixResult | null;
  persistedSig?: string;
  persistedHorizonMonths?: number;
  persistedWindowMode?: HorizonWindowMode;
  cacheScopeKey?: string;
  onMatrixPersist?: (
    matrix: HorizonMatrixResult,
    sig: string,
    horizonMonths: number,
    windowMode: HorizonWindowMode,
    scopeKey: string,
  ) => void;
  onJumpReplay?: (symbol: string, startDate: string, endDate: string) => void;
  onJumpPortfolioCurve?: (startDate: string, endDate: string) => void;
  onPrefillDraft?: (symbol: string, effectiveDate: string) => void;
  computeJobs?: ComputeJobsController;
  subView?: "builtin" | "scripts";
};

const HORIZON_OPTIONS: { months: number; label: string }[] = [
  { months: 3, label: "3 个月" },
  { months: 6, label: "6 个月" },
  { months: 12, label: "12 个月" },
  { months: 24, label: "24 个月" },
  { months: 36, label: "36 个月" },
  { months: 60, label: "60 个月" },
  { months: 120, label: "120 个月" },
  { months: 0, label: "完整样本" },
];

const STATUS_META: Record<
  HorizonCellStatus,
  { code: string; label: string; symbol: string }
> = {
  dual_pass: { code: "j", label: "跑赢且回撤不增（双达标）", symbol: "★" },
  beat_return_only: { code: "w", label: "只跑赢收益", symbol: "▲" },
  lower_dd_only: { code: "d", label: "只降回撤", symbol: "◆" },
  flat: { code: "e", label: "持平", symbol: "=" },
  worse: { code: "l", label: "未改善", symbol: "▼" },
  no_entry: { code: "n", label: "未入场（计入分母）", symbol: "—" },
  missing: { code: "m", label: "数据不足（排除分母）", symbol: "缺" },
};

function fmtSigned(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const prefix = v > 0 ? "+" : v < 0 ? "−" : "";
  return `${prefix}${Math.abs(v).toFixed(digits)}`;
}

function hmToneClass(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v) || Math.abs(v) < 1e-6) return "";
  return v > 0 ? "quote-up" : "quote-down";
}

function shortMonth(ym: string): string {
  return ym.length >= 7 ? `${ym.slice(2, 4)}.${ym.slice(5, 7)}` : ym;
}

function todayIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function HorizonMatrixView({
  api,
  prepareExecution,
  executionSignature,
  minWarmupBars = 252,
  symbols,
  items,
  weightMode,
  rebalance,
  includePortfolioRow = false,
  strategyId,
  strategyName,
  strategyParams,
  overlays,
  defaultCostBps,
  startDate,
  endDate,
  scriptFile,
  scriptCode,
  capitalCurrency,
  initialCapital,
  feeModel,
  shareRounding,
  slippageMode,
  slippageBps,
  useDtb3Rf,
  cashInterest,
  externalMatrix,
  externalRevision = 0,
  externalHorizonMonths,
  externalWindowMode,
  persistedMatrix = null,
  persistedSig = "",
  persistedHorizonMonths,
  persistedWindowMode,
  cacheScopeKey = "default",
  onMatrixPersist,
  onJumpReplay,
  onJumpPortfolioCurve,
  onPrefillDraft,
  computeJobs,
  subView,
}: Props) {
  const initMat = persistedMatrix ?? externalMatrix ?? null;
  const [horizonMonths, setHorizonMonths] = useState<number>(
    () => persistedHorizonMonths ?? externalHorizonMonths ?? initMat?.horizon_months ?? 12,
  );
  const [windowMode, setWindowMode] = useState<HorizonWindowMode>(
    () => persistedWindowMode ?? externalWindowMode ?? initMat?.window_mode ?? "rolling",
  );
  const [costChoice, setCostChoice] = useState<"sync" | "10" | "25">("sync");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [matrix, setMatrix] = useState<HorizonMatrixResult | null>(() => initMat);
  useEffect(() => {
    const invalidate = () => setMatrix((prev) => prev && { ...prev, cached: false });
    window.addEventListener("signaldesk-cache-cleared", invalidate);
    return () => window.removeEventListener("signaldesk-cache-cleared", invalidate);
  }, []);
  const [selectedCell, setSelectedCell] = useState<HorizonCell | null>(() => {
    if (!initMat) return null;
    const allCells = (initMat.rows ?? []).flatMap((r) => r.cells);
    return allCells.find((c) => c.status !== "missing") ?? allCells[0] ?? null;
  });
  const reqIdRef = useRef(0);
  const scopeRef = useRef(cacheScopeKey);
  scopeRef.current = cacheScopeKey;
  const lastExternalRevRef = useRef<number>(0);
  const [lastRunSig, setLastRunSig] = useState<string>(() => persistedSig || "");

  // 切回多起点页签或切换不同脚本时，立即恢复父级保留的该作用域多起点结果（绝不丢失）
  useEffect(() => {
    setMatrix(persistedMatrix ?? null);
    setLastRunSig(persistedSig || "");
    if (persistedHorizonMonths !== undefined) setHorizonMonths(persistedHorizonMonths);
    if (persistedWindowMode !== undefined) setWindowMode(persistedWindowMode);
    if (persistedMatrix) {
      const allCells = (persistedMatrix.rows ?? []).flatMap((r) => r.cells);
      setSelectedCell(allCells.find((c) => c.status !== "missing") ?? allCells[0] ?? null);
    } else {
      setSelectedCell(null);
    }
    setError("");
  }, [cacheScopeKey, persistedMatrix, persistedSig, persistedHorizonMonths, persistedWindowMode]);

  const activeCostBps =
    costChoice === "10" ? 10 : costChoice === "25" ? 25 : defaultCostBps;

  const isScriptMode = subView === "scripts" || Boolean(scriptCode?.trim() || scriptFile?.trim());

  const configSig = useMemo(
    () =>
      JSON.stringify({
        symbols,
        executionSignature,
        minWarmupBars,
        items: isScriptMode ? null : items,
        weightMode: isScriptMode ? null : weightMode,
        rebalance: isScriptMode ? null : rebalance,
        includePortfolioRow: isScriptMode ? false : includePortfolioRow,
        strategyId,
        strategyParams,
        overlays,
        horizonMonths,
        windowMode,
        activeCostBps: isScriptMode ? undefined : activeCostBps,
        startDate,
        endDate,
        scriptFile: isScriptMode ? scriptFile : null,
        scriptCode: isScriptMode ? scriptCode : null,
        capitalCurrency,
        initialCapital: initialCapital ?? null,
        feeModel: feeModel ?? null,
        shareRounding: shareRounding ?? null,
        slippageMode: slippageMode ?? null,
        slippageBps: slippageBps ?? null,
        useDtb3Rf: useDtb3Rf ?? null,
        cashInterest: cashInterest ?? null,
      }),
    [
      activeCostBps,
      minWarmupBars,
      executionSignature,
      cashInterest,
      endDate,
      feeModel,
      horizonMonths,
      includePortfolioRow,
      capitalCurrency,
      initialCapital,
      isScriptMode,
      items,
      overlays,
      rebalance,
      scriptCode,
      scriptFile,
      shareRounding,
      slippageBps,
      slippageMode,
      startDate,
      strategyId,
      strategyParams,
      symbols,
      useDtb3Rf,
      weightMode,
      windowMode,
    ],
  );

  const isDirty = Boolean(matrix && lastRunSig && lastRunSig !== configSig);

  const activeHorizonJob = computeJobs?.getRunningByKind(
    "horizon_matrix",
    subView ?? (isScriptMode ? "scripts" : "builtin"),
  );
  const busy = loading || Boolean(activeHorizonJob);

  const runMatrix = useCallback(async () => {
    if (!isScriptMode && !symbols.length) {
      setError("请先在左侧至少选择 1 只标的");
      return;
    }
    if (isScriptMode && !scriptCode?.trim() && !scriptFile?.trim()) {
      setError("请先在左侧载入或编写 Python 策略脚本");
      return;
    }
    const submitted = prepareExecution();
    if (!submitted) return;
    if (!isScriptMode && costChoice !== "sync") submitted.cost_bps = activeCostBps;
    const myId = ++reqIdRef.current;
    const runSig = configSig;
    const startScopeKey = cacheScopeKey;
    const runMonths = horizonMonths;
    const runWindowMode = windowMode;
    setError("");
    const scriptOverrideFields: Partial<HorizonMatrixRequestPayload> = {};
    if (capitalCurrency) scriptOverrideFields.capital_currency = capitalCurrency;
    if (isScriptMode) {
      scriptOverrideFields.script_file = scriptFile?.trim() || null;
      scriptOverrideFields.script_code = scriptCode?.trim() || null;
    } else {
      if (items && items.length > 0) scriptOverrideFields.items = items;
      if (weightMode) scriptOverrideFields.weight_mode = weightMode;
      if (rebalance) scriptOverrideFields.rebalance = rebalance;
      if (includePortfolioRow && symbols.length >= 2) {
        scriptOverrideFields.include_portfolio_row = true;
      }
      if (initialCapital !== undefined) scriptOverrideFields.initial_capital = initialCapital;
      if (feeModel !== undefined) scriptOverrideFields.fee_model = feeModel;
      if (shareRounding !== undefined) scriptOverrideFields.share_rounding = shareRounding;
      if (slippageMode !== undefined) scriptOverrideFields.slippage_mode = slippageMode;
      if (slippageBps !== undefined) scriptOverrideFields.slippage_bps = slippageBps;
      if (useDtb3Rf !== undefined) scriptOverrideFields.use_dtb3_rf = useDtb3Rf;
      if (cashInterest !== undefined) scriptOverrideFields.cash_interest = cashInterest;
    }
    const payload: HorizonMatrixRequestPayload = {
      symbols,
      strategy_id: strategyId,
      strategy_params: strategyParams,
      overlays,
      horizon_months: runMonths,
      window_mode: runWindowMode,
      ...(isScriptMode ? {} : { cost_bps: activeCostBps }),
      start_date: startDate || null,
      end_date: endDate || null,
      min_warmup_bars: minWarmupBars,
      ...scriptOverrideFields,
      ...submitted,
    };

    const applyResult = (res: HorizonMatrixResult) => {
      if (!res.available) {
        setMatrix(null);
        setSelectedCell(null);
        setError(res.reason || "未能生成多起点回测矩阵，请检查历史日线长度或缩短评价期限");
        return;
      }
      onMatrixPersist?.(res, runSig, runMonths, runWindowMode, startScopeKey);
      if (scopeRef.current !== startScopeKey) return;
      setMatrix(res);
      setLastRunSig(runSig);
      const allCells = (res.rows ?? []).flatMap((r) => r.cells);
      const firstValid =
        allCells.find((c) => c.status !== "missing") ?? allCells[0] ?? null;
      setSelectedCell(firstValid);
    };

    if (computeJobs) {
      setLoading(true);
      const title = isScriptMode
        ? `${scriptFile?.trim() || "脚本"} · ${horizonMonths ? `${horizonMonths}月` : "全样本"}`
        : `${strategyName} · ${horizonMonths ? `${horizonMonths}月` : "全样本"}`;
      const startedId = await computeJobs.startJob<HorizonMatrixResult>({
        kind: "horizon_matrix",
        title,
        payload: payload as unknown as Record<string, unknown>,
        target: {
          subView: subView ?? (isScriptMode ? "scripts" : "builtin"),
          stageTab: "horizons",
        },
        onDone: (res) => {
          if (myId !== reqIdRef.current) return;
          setLoading(false);
          applyResult(res);
        },
        onError: (reason) => {
          if (myId !== reqIdRef.current) return;
          setLoading(false);
          if (scopeRef.current === startScopeKey) setError(reason || "多起点回测未完成");
        },
      });
      if (!startedId && myId === reqIdRef.current) {
        setLoading(false);
      }
      return;
    }

    setLoading(true);
    try {
      const res = await api<HorizonMatrixResult>("/backtest/horizons", {
        method: "POST",
        body: JSON.stringify(payload),
        timeoutMs: 60000,
      });
      if (myId !== reqIdRef.current) return;
      applyResult(res);
    } catch (err) {
      if (myId !== reqIdRef.current) return;
      setError(err instanceof Error ? err.message : "多起点回测请求失败");
    } finally {
      if (myId === reqIdRef.current) {
        setLoading(false);
      }
    }
  }, [
    activeCostBps,
    prepareExecution,
    costChoice,
    api,
    cacheScopeKey,
    cashInterest,
    computeJobs,
    configSig,
    endDate,
    feeModel,
    horizonMonths,
    includePortfolioRow,
    capitalCurrency,
    initialCapital,
    isScriptMode,
    items,
    onMatrixPersist,
    overlays,
    rebalance,
    scriptCode,
    scriptFile,
    shareRounding,
    slippageBps,
    slippageMode,
    startDate,
    strategyId,
    strategyName,
    strategyParams,
    subView,
    symbols,
    useDtb3Rf,
    weightMode,
    windowMode,
  ]);

  // 当本机 Agent 通过工作台接口更新多起点矩阵时，直接采用推送结果（不自动触发前端重算）
  useEffect(() => {
    if (!externalMatrix || !externalRevision || externalRevision <= lastExternalRevRef.current) {
      return;
    }
    lastExternalRevRef.current = externalRevision;
    ++reqIdRef.current;
    const nextMonths = externalHorizonMonths ?? externalMatrix.horizon_months ?? 12;
    const nextMode = externalWindowMode ?? externalMatrix.window_mode ?? "rolling";
    setHorizonMonths(nextMonths);
    setWindowMode(nextMode);
    setCostChoice("sync");
    setMatrix(externalMatrix);
    const signature = JSON.stringify({ ...JSON.parse(configSig), horizonMonths: nextMonths, windowMode: nextMode,
      activeCostBps: isScriptMode ? undefined : defaultCostBps });
    setLastRunSig(signature);
    onMatrixPersist?.(externalMatrix, signature, nextMonths, nextMode, cacheScopeKey);
    setError("");
    setLoading(false);
    const allCells = (externalMatrix.rows ?? []).flatMap((r) => r.cells);
    setSelectedCell(allCells.find((c) => c.status !== "missing") ?? allCells[0] ?? null);
  }, [
    configSig,
    externalHorizonMonths,
    externalMatrix,
    externalRevision,
    externalWindowMode,
  ]);

  const summary = matrix?.summary;
  const rows = matrix?.rows ?? [];
  const startMonths = matrix?.start_months ?? [];

  return (
    <section className="hm-root" aria-label="多起点多周期回测看板">
      <div className="hm-header">
        <div className="hm-title-wrap">
          <div className="hm-title-row">
            <Grid2x2 size={16} aria-hidden="true" />
            <h3>多起点回测矩阵</h3>
            <span className="hm-fixed-pill" title="切换评价期限时严格固定同一策略与参数，绝不重选参">
              固定策略：{strategyName}
            </span>
            {matrix?.cached && <span className="hm-cache-pill">命中本地缓存</span>}
          </div>
          <p className="hm-subtitle">
            回答「如果换一个月开始，这套规则还成立吗？」— 每格独立从 100% 现金起算、同标的同区间同成本对照买入持有。
          </p>
        </div>

        <div className="hm-controls" aria-label="多起点回测控制栏">
          <label className="hm-ctrl-field">
            <span>评价期限</span>
            <select
              aria-label="选择评价期限"
              value={horizonMonths}
              disabled={busy}
              onChange={(e) => setHorizonMonths(Number(e.target.value))}
            >
              {HORIZON_OPTIONS.map((opt) => (
                <option key={opt.months} value={opt.months}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>

          <div className="hm-mode-toggle" role="group" aria-label="窗口切分方式">
            <button
              type="button"
              className={windowMode === "rolling" ? "active" : ""}
              disabled={busy || horizonMonths === 0}
              onClick={() => setWindowMode("rolling")}
            >
              逐月滚动
            </button>
            <button
              type="button"
              className={windowMode === "disjoint" ? "active" : ""}
              disabled={busy || horizonMonths === 0}
              onClick={() => setWindowMode("disjoint")}
            >
              不重叠
            </button>
          </div>

          {!isScriptMode && <label className="hm-ctrl-field">
            <span>单边成本</span>
            <select
              aria-label="选择单边交易成本"
              value={costChoice}
              disabled={busy}
              onChange={(e) => setCostChoice(e.target.value as "sync" | "10" | "25")}
            >
              <option value="sync">跟随配置 ({defaultCostBps} bp)</option>
              <option value="10">10 bp（标准对照）</option>
              <option value="25">25 bp（高成本压力）</option>
            </select>
          </label>}

          <button
            type="button"
            className={`button ${!matrix || isDirty ? "primary" : "secondary"} hm-refresh-btn`}
            disabled={busy}
            onClick={() => void runMatrix()}
          >
            {busy ? (
              <Loader2 size={14} className="spin" aria-hidden="true" />
            ) : !matrix ? (
              <Play size={14} aria-hidden="true" />
            ) : (
              <RefreshCw size={14} aria-hidden="true" />
            )}
            <span className="tabular">
              {busy
                ? `计算中${activeHorizonJob ? ` ${activeHorizonJob.progress}%` : "…"}`
                : !matrix
                  ? "开始计算"
                  : isDirty
                    ? "重新计算"
                    : "重算"}
            </span>
          </button>
        </div>
      </div>

      {isDirty && !busy && (
        <div className="bt-dirty-banner" role="status">
          <span>参数已变更，点击重新计算以刷新矩阵。</span>
          <button
            type="button"
            className="bt-link-btn"
            onClick={() => void runMatrix()}
          >
            立即重新计算
          </button>
        </div>
      )}

      {error && (
        <div className="bt-warn-inline" role="status">
          <AlertTriangle size={14} aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {matrix?.data_notes && matrix.data_notes.length > 0 && (
        <div className="bt-warn-inline" role="status">
          {matrix.data_notes.join("；")}
        </div>
      )}

      {busy && !matrix ? (
        <div className="hm-loading-box">
          <Loader2 size={22} className="spin" aria-hidden="true" />
          <span className="tabular">
            {activeHorizonJob
              ? `${activeHorizonJob.stage}（${activeHorizonJob.progress}%）· ${activeHorizonJob.detail}`
              : "正在计算多起点矩阵…"}
          </span>
        </div>
      ) : summary ? (
        <>
          {/* 汇总指标条 */}
          <div className="hm-summary-strip" aria-label="多起点回测汇总指标">
            <div className="hm-stat primary">
              <span>双达标率</span>
              <strong className="tabular">
                {summary.dual_pass_rate_pct != null ? `${summary.dual_pass_rate_pct.toFixed(1)}%` : "—"}
              </strong>
              <small className="tabular">
                {summary.dual_pass_count} / {summary.comparable_count} 可比窗口
              </small>
            </div>
            <div className="hm-stat">
              <span>收益差中位数</span>
              <strong className="tabular">
                {fmtSigned(summary.median_excess_pp, 2)} pp
              </strong>
              <small>相对同窗买入持有</small>
            </div>
            <div className="hm-stat">
              <span>回撤改善中位数</span>
              <strong className="tabular">
                {fmtSigned(summary.median_dd_improvement_pp, 2)} pp
              </strong>
              <small>正值代表回撤更浅</small>
            </div>
            <div className="hm-stat">
              <span>窗口入场率</span>
              <strong className="tabular">
                {summary.entry_rate_pct != null ? `${summary.entry_rate_pct.toFixed(1)}%` : "—"}
              </strong>
              <small className="tabular">未入场 {summary.no_entry_count} 格（计入分母）</small>
            </div>
            <div className="hm-stat">
              <span>数据不足</span>
              <strong className="tabular">{summary.missing_count} 格</strong>
              <small>排除分母 · 绝不补零</small>
            </div>
          </div>

          {/* 整体组合多起点对比高亮条（当包含当前整个组合时） */}
          {matrix.portfolio_summary && matrix.portfolio_summary.comparable_count > 0 && (
            <div className="hm-portfolio-bar tabular">
              <span className="hm-port-badge">当前整个组合对比</span>
              <span>
                双达标{" "}
                <b>
                  {matrix.portfolio_summary.dual_pass_count}/{matrix.portfolio_summary.comparable_count}
                  {matrix.portfolio_summary.dual_pass_rate_pct != null
                    ? ` (${matrix.portfolio_summary.dual_pass_rate_pct.toFixed(1)}%)`
                    : ""}
                </b>
              </span>
              <span>
                收益差中位数{" "}
                <b className={hmToneClass(matrix.portfolio_summary.median_excess_pp)}>
                  {fmtSigned(matrix.portfolio_summary.median_excess_pp, 2)} pp
                </b>
              </span>
              <span>
                回撤改善中位数{" "}
                <b className={hmToneClass(matrix.portfolio_summary.median_dd_improvement_pp)}>
                  {fmtSigned(matrix.portfolio_summary.median_dd_improvement_pp, 2)} pp
                </b>
              </span>
              {matrix.cached && (
                <span className="bt-meta-pill tone-cache">相同仿真直读 · 免重算</span>
              )}
            </div>
          )}
          {!matrix.portfolio_summary && matrix.cached && (
            <div className="hm-cache-bar">
              <span className="bt-meta-pill tone-cache">已命中多起点缓存 · 免重复计算</span>
            </div>
          )}

          {/* 矩阵滚动容器（窄屏固定股票列，矩阵内部横向滚动） */}
          <div
            className="hm-scroll"
            tabIndex={0}
            aria-label="按标的和起始月份查看相对买入持有的累计收益差"
          >
            <table className="hm-table">
              <thead>
                <tr>
                  <th className="hm-sticky-col" scope="col">
                    标的 \ 起始月
                  </th>
                  {startMonths.map((ym) => (
                    <th key={ym} scope="col" className="tabular">
                      {shortMonth(ym)}
                    </th>
                  ))}
                  <th scope="col" className="hm-tail-col">
                    达标
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.symbol} className={row.is_portfolio ? "hm-row-portfolio" : ""}>
                    <th className="hm-sticky-col" scope="row" title={`${row.symbol} ${row.name}`}>
                      <span className="hm-sym" translate="no">
                        {row.is_portfolio ? "整个组合" : row.symbol.replace(/\.US$/, "")}
                      </span>
                      <span className="hm-sym-name">{row.name}</span>
                    </th>
                    {row.cells.map((cell) => {
                      const meta = STATUS_META[cell.status];
                      const isPressed =
                        selectedCell?.symbol === cell.symbol &&
                        selectedCell?.start_month === cell.start_month;
                      const cellText =
                        cell.status === "missing"
                          ? "缺"
                          : cell.status === "no_entry"
                            ? "—"
                            : fmtSigned(cell.excess_return_pp, 1);
                      const ariaText =
                        cell.status === "missing"
                          ? `${cell.symbol} ${cell.start_month} 数据不足：${cell.missing_reason ?? ""}`
                          : cell.status === "no_entry"
                            ? `${cell.symbol} ${cell.start_month} 未入场，基准收益 ${fmtSigned(cell.hold_return_pct, 1)}%`
                            : `${cell.symbol} ${cell.start_month} 超额 ${fmtSigned(cell.excess_return_pp, 1)} 个百分点，${meta.label}`;
                      return (
                        <td key={`${row.symbol}-${cell.start_month}`}>
                          <button
                            type="button"
                            className={`hm-cell hm-c-${meta.code} tabular`}
                            aria-pressed={isPressed}
                            aria-label={ariaText}
                            onClick={() => setSelectedCell(cell)}
                            onFocus={() => setSelectedCell(cell)}
                          >
                            {cellText}
                          </button>
                        </td>
                      );
                    })}
                    <td className="hm-tail-col tabular">
                      {row.comparable_count > 0
                        ? `${row.dual_pass_count}/${row.comparable_count}`
                        : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* 7 状态图例 */}
          <div className="hm-legend" aria-label="矩阵色块图例">
            {(
              [
                "dual_pass",
                "beat_return_only",
                "lower_dd_only",
                "flat",
                "worse",
                "no_entry",
                "missing",
              ] as HorizonCellStatus[]
            ).map((st) => (
              <span className="hm-legend-item" key={st}>
                <i className={`hm-swatch hm-c-${STATUS_META[st].code}`} aria-hidden="true" />
                <span>{STATUS_META[st].label}</span>
              </span>
            ))}
          </div>

          {/* 选中单格详情与快捷操作 */}
          {selectedCell && (
            <div className="hm-inspector" aria-live="polite">
              <div className="hm-insp-head">
                <div className="hm-insp-title">
                  <strong translate="no">{selectedCell.symbol}</strong>
                  {selectedCell.start_date && selectedCell.end_date ? (
                    <span className="tabular">
                      {selectedCell.start_date} 至 {selectedCell.end_date}（
                      {selectedCell.trading_days} 个交易日）
                    </span>
                  ) : (
                    <span>起始月 {selectedCell.start_month}</span>
                  )}
                  <span
                    className={`hm-status-pill hm-c-${STATUS_META[selectedCell.status].code}`}
                  >
                    {STATUS_META[selectedCell.status].label}
                  </span>
                </div>

                {selectedCell.status !== "missing" &&
                  selectedCell.start_date &&
                  selectedCell.end_date &&
                  (onJumpReplay || onJumpPortfolioCurve || onPrefillDraft) && (
                    <div className="hm-insp-actions">
                      {selectedCell.symbol === "PORTFOLIO" && onJumpPortfolioCurve ? (
                        <button
                          type="button"
                          className="button secondary hm-act-btn"
                          onClick={() =>
                            onJumpPortfolioCurve(
                              selectedCell.start_date!,
                              selectedCell.end_date!,
                            )
                          }
                        >
                          <Activity size={14} aria-hidden="true" />
                          <span>查看组合该窗曲线</span>
                        </button>
                      ) : (
                        <>
                          {onJumpReplay && selectedCell.symbol !== "PORTFOLIO" && (
                            <button
                              type="button"
                              className="button secondary hm-act-btn"
                              onClick={() =>
                                onJumpReplay(
                                  selectedCell.symbol,
                                  selectedCell.start_date!,
                                  selectedCell.end_date!,
                                )
                              }
                            >
                              <CandleIcon size={14} aria-hidden="true" />
                              <span>同窗 K 线复盘</span>
                            </button>
                          )}
                          {onPrefillDraft && selectedCell.symbol !== "PORTFOLIO" && (
                            <button
                              type="button"
                              className="button secondary hm-act-btn"
                              title="用该标的预填模拟组合草稿，生效日起自今日起显式指定（绝不追认历史生效）"
                              onClick={() => onPrefillDraft(selectedCell.symbol, todayIso())}
                            >
                              <BookmarkPlus size={14} aria-hidden="true" />
                              <span>预填组合草稿</span>
                            </button>
                          )}
                        </>
                      )}
                    </div>
                  )}
              </div>

              {selectedCell.status === "missing" ? (
                <p className="hm-insp-missing">
                  不可比原因：{selectedCell.missing_reason || "数据不足"}
                </p>
              ) : (
                <div className="hm-insp-metrics tabular">
                  <div>
                    <span>策略收益</span>
                    <strong className={hmToneClass(selectedCell.strategy_return_pct)}>
                      {fmtSigned(selectedCell.strategy_return_pct, 2)}%
                    </strong>
                  </div>
                  <div>
                    <span>持有收益</span>
                    <strong className={hmToneClass(selectedCell.hold_return_pct)}>
                      {fmtSigned(selectedCell.hold_return_pct, 2)}%
                    </strong>
                  </div>
                  <div>
                    <span>收益差</span>
                    <strong className={hmToneClass(selectedCell.excess_return_pp)}>
                      {fmtSigned(selectedCell.excess_return_pp, 2)} pp
                    </strong>
                  </div>
                  <div>
                    <span>策略最大回撤</span>
                    <strong className="tone-text-danger">
                      {fmtSigned(selectedCell.strategy_max_dd_pct, 2)}%
                    </strong>
                  </div>
                  <div>
                    <span>持有最大回撤</span>
                    <strong className="tone-text-danger">
                      {fmtSigned(selectedCell.hold_max_dd_pct, 2)}%
                    </strong>
                  </div>
                  <div>
                    <span>平均在场 / 平仓</span>
                    <strong>
                      {selectedCell.avg_exposure_pct != null
                        ? `${selectedCell.avg_exposure_pct.toFixed(1)}%`
                        : "—"}{" "}
                      · {selectedCell.closed_trades} 次
                    </strong>
                  </div>
                </div>
              )}
            </div>
          )}

          {/* 严谨统计边界提示 */}
          <p className="hm-footnote">
            {matrix.overlapping_warning} 按 T 日收盘决策、T+1 开盘执行、期末收盘净值结算，现金不计息。
          </p>
        </>
      ) : (
        <div className="bt-chart-card sl-empty-stage">
          <Grid2x2 size={28} aria-hidden="true" />
          <h3>多起点回测</h3>
          <p>选好上方评价期限与成本后，点击按钮开始模拟。</p>
          <div className="sl-empty-actions">
            <button
              type="button"
              className="button primary"
              disabled={busy}
              onClick={() => void runMatrix()}
            >
              {busy ? (
                <Loader2 size={14} className="spin" aria-hidden="true" />
              ) : (
                <Play size={14} aria-hidden="true" />
              )}
              <span className="tabular">
                {busy
                  ? `计算中${activeHorizonJob ? ` ${activeHorizonJob.progress}%` : "…"}`
                  : "开始计算"}
              </span>
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
