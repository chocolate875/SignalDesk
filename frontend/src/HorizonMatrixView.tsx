import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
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
  ShareRoundingMode,
  SlippageMode,
  StrategyId,
} from "./types";
import type { ComputeJobsController } from "./useComputeJobs";

type ApiFn = <T = Record<string, unknown>>(
  path: string,
  init?: RequestInit & { timeoutMs?: number },
) => Promise<T>;

type Props = {
  api: ApiFn;
  symbols: string[];
  strategyId: StrategyId;
  strategyName: string;
  strategyParams: Record<string, number | boolean | string>;
  overlays: BacktestOverlayOptions;
  defaultCostBps: number;
  startDate: string;
  endDate: string;
  scriptFile?: string | null;
  scriptCode?: string | null;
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
  onJumpReplay?: (symbol: string, startDate: string, endDate: string) => void;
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
  symbols,
  strategyId,
  strategyName,
  strategyParams,
  overlays,
  defaultCostBps,
  startDate,
  endDate,
  scriptFile,
  scriptCode,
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
  onJumpReplay,
  onPrefillDraft,
  computeJobs,
  subView,
}: Props) {
  const [horizonMonths, setHorizonMonths] = useState<number>(
    () => externalHorizonMonths ?? externalMatrix?.horizon_months ?? 12,
  );
  const [windowMode, setWindowMode] = useState<HorizonWindowMode>(
    () => externalWindowMode ?? externalMatrix?.window_mode ?? "rolling",
  );
  const [costChoice, setCostChoice] = useState<"sync" | "10" | "25">("sync");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [matrix, setMatrix] = useState<HorizonMatrixResult | null>(() => externalMatrix ?? null);
  const [selectedCell, setSelectedCell] = useState<HorizonCell | null>(() => {
    if (!externalMatrix) return null;
    const allCells = (externalMatrix.rows ?? []).flatMap((r) => r.cells);
    return allCells.find((c) => c.status !== "missing") ?? allCells[0] ?? null;
  });
  const reqIdRef = useRef(0);
  const lastExternalRevRef = useRef<number>(externalMatrix ? externalRevision : 0);
  const [lastRunSig, setLastRunSig] = useState<string>("");

  const activeCostBps =
    costChoice === "10" ? 10 : costChoice === "25" ? 25 : defaultCostBps;

  const isScriptMode = Boolean(scriptCode?.trim() || scriptFile?.trim());

  const configSig = useMemo(
    () =>
      JSON.stringify({
        symbols,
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
        initialCapital: isScriptMode ? initialCapital : null,
        feeModel: isScriptMode ? feeModel : null,
        shareRounding: isScriptMode ? shareRounding : null,
        slippageMode: isScriptMode ? slippageMode : null,
        slippageBps: isScriptMode ? slippageBps : null,
        useDtb3Rf: isScriptMode ? useDtb3Rf : null,
        cashInterest: isScriptMode ? cashInterest : null,
      }),
    [
      activeCostBps,
      cashInterest,
      endDate,
      feeModel,
      horizonMonths,
      initialCapital,
      isScriptMode,
      overlays,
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
    const myId = ++reqIdRef.current;
    const runSig = configSig;
    setError("");
    const scriptOverrideFields: Partial<HorizonMatrixRequestPayload> = {};
    if (isScriptMode) {
      scriptOverrideFields.script_file = scriptFile?.trim() || null;
      scriptOverrideFields.script_code = scriptCode?.trim() || null;
      if (initialCapital !== undefined) scriptOverrideFields.initial_capital = initialCapital;
      if (feeModel !== undefined) scriptOverrideFields.fee_model = feeModel;
      if (feeModel === "fixed_bps" && activeCostBps !== undefined) scriptOverrideFields.cost_bps = activeCostBps;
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
      horizon_months: horizonMonths,
      window_mode: windowMode,
      ...(isScriptMode ? {} : { cost_bps: activeCostBps }),
      start_date: startDate || null,
      end_date: endDate || null,
      min_warmup_bars: 252,
      ...scriptOverrideFields,
    };

    const applyResult = (res: HorizonMatrixResult) => {
      if (!res.available) {
        setMatrix(null);
        setSelectedCell(null);
        setError(res.reason || "未能生成多起点回测矩阵，请检查历史日线长度或缩短评价期限");
        return;
      }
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
          if (myId === reqIdRef.current) setLoading(false);
          applyResult(res);
        },
        onError: (reason) => {
          if (myId === reqIdRef.current) setLoading(false);
          setError(reason || "多起点回测未完成");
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
    api,
    cashInterest,
    computeJobs,
    configSig,
    endDate,
    feeModel,
    horizonMonths,
    initialCapital,
    isScriptMode,
    overlays,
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
    windowMode,
  ]);

  // 当本机 Agent 通过工作台接口更新多起点矩阵时，直接采用推送结果（不自动触发前端重算）
  useEffect(() => {
    if (!externalMatrix || !externalRevision || externalRevision <= lastExternalRevRef.current) {
      return;
    }
    lastExternalRevRef.current = externalRevision;
    const nextMonths = externalHorizonMonths ?? externalMatrix.horizon_months ?? 12;
    const nextMode = externalWindowMode ?? externalMatrix.window_mode ?? "rolling";
    setHorizonMonths(nextMonths);
    setWindowMode(nextMode);
    setCostChoice("sync");
    setMatrix(externalMatrix);
    setLastRunSig(configSig);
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

          <label className="hm-ctrl-field">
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
          </label>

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
                  <tr key={row.symbol}>
                    <th className="hm-sticky-col" scope="row" title={`${row.symbol} ${row.name}`}>
                      <span className="hm-sym" translate="no">
                        {row.symbol.replace(/\.US$/, "")}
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
                  (onJumpReplay || onPrefillDraft) && (
                    <div className="hm-insp-actions">
                      {onJumpReplay && (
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
                      {onPrefillDraft && (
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
                    <strong>{fmtSigned(selectedCell.strategy_return_pct, 2)}%</strong>
                  </div>
                  <div>
                    <span>持有收益</span>
                    <strong>{fmtSigned(selectedCell.hold_return_pct, 2)}%</strong>
                  </div>
                  <div>
                    <span>收益差</span>
                    <strong>{fmtSigned(selectedCell.excess_return_pp, 2)} pp</strong>
                  </div>
                  <div>
                    <span>策略最大回撤</span>
                    <strong>{fmtSigned(selectedCell.strategy_max_dd_pct, 2)}%</strong>
                  </div>
                  <div>
                    <span>持有最大回撤</span>
                    <strong>{fmtSigned(selectedCell.hold_max_dd_pct, 2)}%</strong>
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
