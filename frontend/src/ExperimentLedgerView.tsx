import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  Eye,
  GitCompareArrows,
  History,
  Loader2,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import type { BacktestCompareResult, BacktestResult, ExperimentRecord } from "./types";

type ApiFn = <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>;

type Props = {
  api: ApiFn;
  refreshToken: number;
  onCompareResult: (cmp: BacktestCompareResult) => void;
  onRollbackCode: (exp: ExperimentRecord) => void;
  onViewExperiment?: (exp: ExperimentRecord, result: BacktestResult) => void;
};

const EXP_FEE_LABELS: Record<string, string> = {
  longbridge: "长桥标准",
  longbridge_promo: "长桥免佣",
  fixed_bps: "固定bps",
  auto: "通用阶梯",
  us_tiered: "美股阶梯",
  hk_tiered: "港股阶梯",
  cn_a_share: "A股费率",
  custom: "自定义费率",
};

function returnToneClass(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v) || Math.abs(v) < 1e-6) return "";
  return v > 0 ? "quote-up" : "quote-down";
}

export default function ExperimentLedgerView({
  api,
  refreshToken,
  onCompareResult,
  onRollbackCode,
  onViewExperiment,
}: Props) {
  const [rows, setRows] = useState<ExperimentRecord[]>([]);
  const [maxTrials, setMaxTrials] = useState(0);
  const [loading, setLoading] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [viewingId, setViewingId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [error, setError] = useState("");

  const loadLedger = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await api<{ experiments: ExperimentRecord[]; max_universe_trials: number }>(
        "/backtest/experiments",
      );
      setRows(res.experiments ?? []);
      setMaxTrials(res.max_universe_trials ?? 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "读取实验账本失败");
    } finally {
      setLoading(false);
    }
  }, [api]);

  useEffect(() => {
    void loadLedger();
  }, [loadLedger, refreshToken]);

  useEffect(() => {
    if (!confirmDeleteId) return;
    const t = window.setTimeout(() => setConfirmDeleteId(null), 5000);
    return () => window.clearTimeout(t);
  }, [confirmDeleteId]);

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id);
      if (prev.length >= 4) return [...prev.slice(1), id];
      return [...prev, id];
    });
  };

  const handleCompare = async () => {
    if (selectedIds.length < 2) return;
    setComparing(true);
    setError("");
    try {
      const cmp = await api<BacktestCompareResult>("/backtest/experiments/compare", {
        method: "POST",
        body: JSON.stringify({ experiment_ids: selectedIds }),
      });
      if (!cmp.available) {
        setError(cmp.reason || "所选实验无法对比");
      } else {
        onCompareResult(cmp);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "实验对比失败");
    } finally {
      setComparing(false);
    }
  };

  const handleView = async (exp: ExperimentRecord) => {
    if (!onViewExperiment) return;
    setViewingId(exp.id);
    setError("");
    try {
      const res = await api<BacktestResult>(
        `/backtest/experiments/${encodeURIComponent(exp.id)}/result`,
      );
      if (!res.available) {
        setError(res.reason || "该历史实验未保存完整回放快照，请点击「回滚载入代码」重新运行");
        return;
      }
      onViewExperiment(exp, res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "读取历史实验快照失败");
    } finally {
      setViewingId(null);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      const res = await api<{ experiments: ExperimentRecord[]; max_universe_trials: number }>(
        `/backtest/experiments/${encodeURIComponent(id)}`,
        { method: "DELETE" },
      );
      setRows(res.experiments ?? []);
      setMaxTrials(res.max_universe_trials ?? 0);
      setSelectedIds((prev) => prev.filter((x) => x !== id));
      setConfirmDeleteId(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除实验记录失败");
    }
  };

  return (
    <section className="bt-chart-card exp-root">
      <div className="bt-card-bar">
        <div className="bt-card-title">
          <History size={16} aria-hidden="true" />
          <h3>本地研究实验账本（{rows.length} 条记录）</h3>
        </div>
        <div className="fa-controls">
          <button
            type="button"
            className="bt-primary-btn compact"
            disabled={selectedIds.length < 2 || comparing}
            onClick={handleCompare}
          >
            <GitCompareArrows size={13} aria-hidden="true" />
            <span>{comparing ? "对比中…" : `送入同屏 PK (${selectedIds.length}/4)`}</span>
          </button>
          <button type="button" className="bt-link-btn" onClick={loadLedger} disabled={loading}>
            <RefreshCw size={13} className={loading ? "spin" : ""} aria-hidden="true" />
            <span>刷新</span>
          </button>
        </div>
      </div>

      {maxTrials >= 10 && (
        <div className="bt-inline-alert warning">
          <AlertTriangle size={14} aria-hidden="true" />
          <span>
            防过拟合提醒：同一标的池累计试错已达 <b>{maxTrials}</b> 轮，请结合「多起点回测」与独立样本外检验核实策略稳健性，谨防数据窥探。
          </span>
        </div>
      )}

      {error && <div className="bt-inline-alert danger">{error}</div>}

      {rows.length === 0 ? (
        <div className="fa-empty">
          <p>暂无实验记录。运行脚本策略后将自动归档，支持直接回看、多轮 PK 与代码回滚。</p>
        </div>
      ) : (
        <div className="exp-list">
          {rows.map((exp) => {
            const checked = selectedIds.includes(exp.id);
            const caOk = exp.causality_check?.passed !== false;
            const m = exp.metrics;
            const cap = exp.capital_config || {};
            const capLabel = cap.initial_capital ? `${cap.capital_currency ?? "旧口径"} ${Number(cap.initial_capital).toLocaleString()}` : "";
            const feeLabel = cap.fee_model ? EXP_FEE_LABELS[cap.fee_model] || cap.fee_model : "";
            return (
              <article key={exp.id} className={`exp-card ${checked ? "selected" : ""}`}>
                <div className="exp-head">
                  <label className="exp-check">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleSelect(exp.id)}
                    />
                    <strong>{exp.name}</strong>
                  </label>
                  <div className="exp-badges">
                    <span className="bt-meta-pill">{exp.actor}</span>
                    <span className="bt-meta-pill tabular">第 {exp.trial_count} 轮</span>
                    {exp.causality_check?.checked && (
                      <span className={`exp-ca-badge ${caOk ? "ok" : "err"}`}>
                        {caOk ? (
                          <CheckCircle2 size={12} aria-hidden="true" />
                        ) : (
                          <ShieldAlert size={12} aria-hidden="true" />
                        )}
                        {caOk ? "因果抽查通过" : "未来函数告警"}
                      </span>
                    )}
                    <span className="exp-time tabular">{exp.created_at.slice(0, 16).replace("T", " ")}</span>
                  </div>
                </div>

                <div className="exp-range-row tabular">
                  <span className="exp-range-pill">
                    <Calendar size={12} aria-hidden="true" />
                    <span>
                      仿真区间：
                      {exp.start_date && exp.end_date
                        ? `${exp.start_date} ~ ${exp.end_date}`
                        : "全样本"}
                      {exp.trading_days > 0 ? `（${exp.trading_days} 个交易日）` : ""}
                    </span>
                  </span>
                  {(capLabel || feeLabel) && (
                    <span className="bt-meta-pill">
                      {[capLabel, feeLabel].filter(Boolean).join(" · ")}
                    </span>
                  )}
                </div>

                {exp.hypothesis && <p className="exp-hyp">假设：{exp.hypothesis}</p>}
                {exp.overfit_warning && <p className="exp-warn">{exp.overfit_warning}</p>}

                <div className="exp-metrics tabular">
                  <span>
                    累计{" "}
                    <b className={returnToneClass(m.total_return_pct)}>
                      {m.total_return_pct != null ? `${m.total_return_pct >= 0 ? "+" : ""}${m.total_return_pct.toFixed(1)}%` : "—"}
                    </b>
                  </span>
                  <span>
                    年化{" "}
                    <b className={returnToneClass(m.cagr_pct)}>
                      {m.cagr_pct != null ? `${m.cagr_pct >= 0 ? "+" : ""}${m.cagr_pct.toFixed(1)}%` : "—"}
                    </b>
                  </span>
                  <span>
                    最大回撤{" "}
                    <b className="tone-text-danger">
                      {m.max_drawdown_pct != null ? `${m.max_drawdown_pct.toFixed(1)}%` : "—"}
                    </b>
                  </span>
                  <span>
                    夏普 <b>{m.sharpe != null ? m.sharpe.toFixed(2) : "—"}</b>
                  </span>
                  <span>
                    手续费 <b>{m.total_cost != null ? m.total_cost.toFixed(0) : "—"}</b>
                  </span>
                  <span>
                    标的 <b>{exp.symbols.map((s) => s.replace(/\.US$/, "")).join(" / ")}</b>
                  </span>
                </div>

                <div className="exp-actions">
                  {onViewExperiment && (
                    <button
                      type="button"
                      className="bt-chip-btn primary-ghost"
                      disabled={viewingId === exp.id || exp.has_snapshot === false}
                      title={
                        exp.has_snapshot === false
                          ? "较早版本记录无完整快照，请用「回滚载入代码」重新运行"
                          : "直接读取归档结果，无需重复计算"
                      }
                      onClick={() => void handleView(exp)}
                    >
                      {viewingId === exp.id ? (
                        <Loader2 size={12} className="spin" aria-hidden="true" />
                      ) : (
                        <Eye size={12} aria-hidden="true" />
                      )}
                      <span>{viewingId === exp.id ? "读取中…" : "回看结果"}</span>
                    </button>
                  )}
                  {exp.script_code && (
                    <button
                      type="button"
                      className="bt-chip-btn"
                      onClick={() => onRollbackCode(exp)}
                    >
                      <RotateCcw size={12} aria-hidden="true" />
                      <span>回滚载入代码</span>
                    </button>
                  )}
                  {confirmDeleteId === exp.id ? (
                    <span className="py-del-confirm" role="group" aria-label="确认删除实验">
                      <button
                        type="button"
                        className="bt-chip-btn danger-solid"
                        onClick={() => void handleDelete(exp.id)}
                      >
                        确认删除
                      </button>
                      <button
                        type="button"
                        className="bt-chip-btn"
                        onClick={() => setConfirmDeleteId(null)}
                      >
                        取消
                      </button>
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="bt-chip-btn danger-ghost"
                      onClick={() => setConfirmDeleteId(exp.id)}
                    >
                      <Trash2 size={12} aria-hidden="true" />
                      <span>删除</span>
                    </button>
                  )}
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
