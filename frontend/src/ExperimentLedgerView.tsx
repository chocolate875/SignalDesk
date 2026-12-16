import { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  GitCompareArrows,
  History,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import type { BacktestCompareResult, ExperimentRecord } from "./types";

type ApiFn = <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>;

type Props = {
  api: ApiFn;
  refreshToken: number;
  onCompareResult: (cmp: BacktestCompareResult) => void;
  onRollbackCode: (exp: ExperimentRecord) => void;
};

export default function ExperimentLedgerView({
  api,
  refreshToken,
  onCompareResult,
  onRollbackCode,
}: Props) {
  const [rows, setRows] = useState<ExperimentRecord[]>([]);
  const [maxTrials, setMaxTrials] = useState(0);
  const [loading, setLoading] = useState(false);
  const [comparing, setComparing] = useState(false);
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

  const handleDelete = async (id: string) => {
    try {
      const res = await api<{ experiments: ExperimentRecord[]; max_universe_trials: number }>(
        `/backtest/experiments/${encodeURIComponent(id)}`,
        { method: "DELETE" },
      );
      setRows(res.experiments ?? []);
      setMaxTrials(res.max_universe_trials ?? 0);
      setSelectedIds((prev) => prev.filter((x) => x !== id));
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
          <p>
            暂无持久化实验记录。在左侧切换至「Python 脚本」运行自由策略（或由本机 Agent 调用{" "}
            <code>run_python_script</code>）后，每轮实验的代码哈希、研究假设、因果体检状态、真实费率与绩效均会自动归档于此，支持多轮同屏 PK 与一键回滚代码。
          </p>
        </div>
      ) : (
        <div className="exp-list">
          {rows.map((exp) => {
            const checked = selectedIds.includes(exp.id);
            const caOk = exp.causality_check?.passed !== false;
            const m = exp.metrics;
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
                        {caOk ? "零未来函数✓" : "未来函数告警"}
                      </span>
                    )}
                    <span className="exp-time tabular">{exp.created_at.slice(0, 16).replace("T", " ")}</span>
                  </div>
                </div>

                {exp.hypothesis && <p className="exp-hyp">假设：{exp.hypothesis}</p>}
                {exp.overfit_warning && <p className="exp-warn">{exp.overfit_warning}</p>}

                <div className="exp-metrics tabular">
                  <span>
                    累计{" "}
                    <b className={(m.total_return_pct ?? 0) >= 0 ? "quote-up" : "quote-down"}>
                      {m.total_return_pct != null ? `${m.total_return_pct >= 0 ? "+" : ""}${m.total_return_pct.toFixed(1)}%` : "—"}
                    </b>
                  </span>
                  <span>
                    年化 <b>{m.cagr_pct != null ? `${m.cagr_pct >= 0 ? "+" : ""}${m.cagr_pct.toFixed(1)}%` : "—"}</b>
                  </span>
                  <span>
                    最大回撤 <b>{m.max_drawdown_pct != null ? `${m.max_drawdown_pct.toFixed(1)}%` : "—"}</b>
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
                  <button
                    type="button"
                    className="bt-chip-btn danger-ghost"
                    onClick={() => handleDelete(exp.id)}
                  >
                    <Trash2 size={12} aria-hidden="true" />
                    <span>删除</span>
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
