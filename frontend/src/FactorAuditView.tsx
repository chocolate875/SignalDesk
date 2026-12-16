import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts";
import { AlertTriangle, BarChart3, PieChart, RefreshCw } from "lucide-react";
import type { FactorAuditItem, FactorAuditResult } from "./types";
import type { ComputeJobsController } from "./useComputeJobs";

type ApiFn = <T = unknown>(path: string, init?: RequestInit & { timeoutMs?: number }) => Promise<T>;

type Props = {
  api: ApiFn;
  symbols: string[];
  theme: "light" | "dark";
  cachedResult?: FactorAuditResult | null;
  onResultChange?: (res: FactorAuditResult | null) => void;
  externalResult?: FactorAuditResult | null;
  externalRevision?: number;
  computeJobs?: ComputeJobsController;
};

export default function FactorAuditView({
  api,
  symbols,
  theme,
  cachedResult = null,
  onResultChange,
  externalResult,
  externalRevision = 0,
  computeJobs,
}: Props) {
  const [result, setResult] = useState<FactorAuditResult | null>(cachedResult ?? externalResult ?? null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [useAllCached, setUseAllCached] = useState(true);
  const [step, setStep] = useState(5);
  const [selectedKey, setSelectedKey] = useState<string>("");
  const [sortBy, setSortBy] = useState<"ic20" | "icir20" | "ls20" | "turnover">("ic20");

  const decayRef = useRef<HTMLDivElement | null>(null);
  const decayInst = useRef<echarts.ECharts | null>(null);
  const quintRef = useRef<HTMLDivElement | null>(null);
  const quintInst = useRef<echarts.ECharts | null>(null);
  const lastExtRef = useRef<number>(0);

  useEffect(() => {
    if (externalRevision > lastExtRef.current && externalResult) {
      lastExtRef.current = externalRevision;
      setResult(externalResult);
      onResultChange?.(externalResult);
      setError("");
    }
  }, [externalResult, externalRevision, onResultChange]);

  const activeFactorJob = computeJobs?.getRunningByKind("factor_audit");
  const busy = loading || Boolean(activeFactorJob);

  const runAudit = useCallback(async () => {
    setError("");
    const payload = {
      symbols: useAllCached ? [] : symbols,
      step,
    };
    if (computeJobs) {
      setLoading(true);
      const startedId = await computeJobs.startJob<FactorAuditResult>({
        kind: "factor_audit",
        title: `因子体检（每 ${step} 日）`,
        payload,
        target: { subView: "builtin", stageTab: "factors" },
        onDone: (res) => {
          setLoading(false);
          setResult(res);
          onResultChange?.(res);
          if (!res.available) {
            setError(res.reason || "横截面因子体检样本不足");
          }
        },
        onError: (reason) => {
          setLoading(false);
          setError(reason || "因子体检运行失败");
        },
      });
      if (!startedId) setLoading(false);
      return;
    }

    setLoading(true);
    try {
      const res = await api<FactorAuditResult>("/backtest/factor-audit", {
        method: "POST",
        body: JSON.stringify(payload),
        timeoutMs: 120000,
      });
      setResult(res);
      onResultChange?.(res);
      if (!res.available) {
        setError(res.reason || "横截面因子体检样本不足");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "因子体检运行失败");
    } finally {
      setLoading(false);
    }
  }, [api, computeJobs, onResultChange, step, symbols, useAllCached]);

  const factorRows = useMemo(() => {
    const map = result?.factor_ic ?? {};
    const list: { key: string; item: FactorAuditItem }[] = Object.entries(map).map(([k, v]) => ({
      key: k,
      item: v,
    }));
    list.sort((a, b) => {
      if (sortBy === "icir20") {
        return Math.abs(b.item.fwd_20?.icir ?? 0) - Math.abs(a.item.fwd_20?.icir ?? 0);
      }
      if (sortBy === "ls20") {
        return Math.abs(b.item.long_short_20d_pct ?? 0) - Math.abs(a.item.long_short_20d_pct ?? 0);
      }
      if (sortBy === "turnover") {
        return (a.item.rank_turnover_20d_pct ?? 999) - (b.item.rank_turnover_20d_pct ?? 999);
      }
      return Math.abs(b.item.fwd_20?.mean_ic ?? 0) - Math.abs(a.item.fwd_20?.mean_ic ?? 0);
    });
    return list;
  }, [result, sortBy]);

  useEffect(() => {
    if (factorRows.length > 0 && (!selectedKey || !result?.factor_ic?.[selectedKey])) {
      setSelectedKey(factorRows[0].key);
    }
  }, [factorRows, result, selectedKey]);

  const activeFactor = selectedKey ? result?.factor_ic?.[selectedKey] ?? null : null;

  useEffect(() => {
    if (!activeFactor || !decayRef.current) return;
    if (!decayInst.current) decayInst.current = echarts.init(decayRef.current);
    const chart = decayInst.current;
    const dark = theme === "dark";
    const textCol = dark ? "#cbd5e1" : "#334155";
    const subCol = dark ? "#94a3b8" : "#64748b";
    const gridCol = dark ? "rgba(148,163,184,0.12)" : "rgba(15,23,42,0.08)";
    const decay = activeFactor.ic_decay ?? [];

    chart.setOption(
      {
        animation: false,
        tooltip: {
          trigger: "axis",
          backgroundColor: dark ? "#111720" : "#ffffff",
          borderColor: dark ? "#33455c" : "#e5e7eb",
          textStyle: { color: textCol, fontSize: 12 },
        },
        grid: { left: 46, right: 14, top: 18, bottom: 26 },
        xAxis: {
          type: "category",
          data: decay.map((d) => `${d.horizon_days}日`),
          axisLabel: { color: subCol, fontSize: 12 },
          axisLine: { lineStyle: { color: gridCol } },
        },
        yAxis: {
          type: "value",
          axisLabel: { color: subCol, fontSize: 12 },
          splitLine: { lineStyle: { color: gridCol } },
        },
        series: [
          {
            name: "Mean RankIC",
            type: "bar",
            barMaxWidth: 32,
            data: decay.map((d) => ({
              value: d.mean_ic ?? 0,
              itemStyle: { color: (d.mean_ic ?? 0) >= 0 ? "#1e40af" : "#dc2626", borderRadius: [4, 4, 0, 0] },
            })),
          },
        ],
      },
      true,
    );
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [activeFactor, theme]);

  useEffect(() => {
    if (!activeFactor || !quintRef.current) return;
    if (!quintInst.current) quintInst.current = echarts.init(quintRef.current);
    const chart = quintInst.current;
    const dark = theme === "dark";
    const textCol = dark ? "#cbd5e1" : "#334155";
    const subCol = dark ? "#94a3b8" : "#64748b";
    const gridCol = dark ? "rgba(148,163,184,0.12)" : "rgba(15,23,42,0.08)";
    const qs = activeFactor.quintiles_20d_pct ?? [];

    chart.setOption(
      {
        animation: false,
        tooltip: {
          trigger: "axis",
          backgroundColor: dark ? "#111720" : "#ffffff",
          borderColor: dark ? "#33455c" : "#e5e7eb",
          textStyle: { color: textCol, fontSize: 12 },
          valueFormatter: (v: unknown) => `${Number(v).toFixed(2)}%`,
        },
        grid: { left: 48, right: 14, top: 18, bottom: 26 },
        xAxis: {
          type: "category",
          data: ["Q1 最低", "Q2", "Q3", "Q4", "Q5 最高"],
          axisLabel: { color: subCol, fontSize: 12 },
          axisLine: { lineStyle: { color: gridCol } },
        },
        yAxis: {
          type: "value",
          axisLabel: { color: subCol, fontSize: 12, formatter: "{value}%" },
          splitLine: { lineStyle: { color: gridCol } },
        },
        series: [
          {
            name: "未来20日均收益",
            type: "bar",
            barMaxWidth: 32,
            data: qs.map((v, i) => ({
              value: v ?? 0,
              itemStyle: {
                color: i === 4 ? "#059669" : i === 0 ? "#64748b" : "#3b82f6",
                borderRadius: [4, 4, 0, 0],
              },
            })),
          },
        ],
      },
      true,
    );
    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [activeFactor, theme]);

  useEffect(() => {
    return () => {
      decayInst.current?.dispose();
      decayInst.current = null;
      quintInst.current?.dispose();
      quintInst.current = null;
    };
  }, []);

  return (
    <section className="bt-chart-card fa-root">
      <div className="bt-card-bar">
        <div className="bt-card-title">
          <BarChart3 size={16} aria-hidden="true" />
          <h3>因子体检与分板块集中度归因（16 因子 · 零未来函数）</h3>
        </div>
        <div className="fa-controls">
          <label className="fa-inline-ctl">
            <input
              type="checkbox"
              checked={useAllCached}
              onChange={(e) => setUseAllCached(e.target.checked)}
            />
            <span>扫描全部本地已缓存美股</span>
          </label>
          <select
            className="bt-mini-select"
            aria-label="采样步长"
            value={step}
            onChange={(e) => setStep(Number(e.target.value))}
          >
            <option value={5}>每 5 交易日采样</option>
            <option value={10}>每 10 交易日采样</option>
            <option value={20}>每 20 交易日采样</option>
          </select>
          <button type="button" className="bt-primary-btn compact" onClick={runAudit} disabled={busy}>
            <RefreshCw size={13} className={busy ? "spin" : ""} aria-hidden="true" />
            <span className="tabular">
              {busy
                ? `体检中${activeFactorJob ? ` ${activeFactorJob.progress}%` : "…"}`
                : result
                  ? "重新体检"
                  : "开始体检"}
            </span>
          </button>
        </div>
      </div>

      {error && <div className="bt-inline-alert danger">{error}</div>}

      {busy && activeFactorJob && (
        <div className="bt-inline-progress tabular" role="status" aria-live="polite">
          <div className="bt-inline-progress-row">
            <span>
              {activeFactorJob.detail || activeFactorJob.stage || "正在横截面评估 16 项学术因子…"}
            </span>
            <b>{activeFactorJob.progress}%</b>
          </div>
          <div className="bt-inline-progress-track">
            <div
              className="bt-inline-progress-fill"
              style={{ width: `${Math.max(4, Math.min(100, activeFactorJob.progress))}%` }}
            />
          </div>
        </div>
      )}

      {!result && !busy && (
        <div className="fa-empty">
          <p>点击上方「开始体检」，评估 16 项因子的 IC、衰减与板块集中度。</p>
        </div>
      )}

      {result?.available && (
        <>
          <div className="fa-summary-strip tabular">
            <span>纳入美股 <b>{result.included_symbols_count}</b> 只</span>
            <span>横截面样本 <b>{result.panel_observations?.toLocaleString()}</b> 条</span>
            <span>最小截面 <b>{result.min_cross_section}</b> 只</span>
            {result.elapsed_ms != null && (
              <span>耗时 <b>{(result.elapsed_ms / 1000).toFixed(2)}s</b></span>
            )}
            <div className="fa-sort-pills">
              <span>排序：</span>
              {(
                [
                  ["ic20", "|IC 20d|"],
                  ["icir20", "|ICIR 20d|"],
                  ["ls20", "|Q5-Q1|"],
                  ["turnover", "低换手"],
                ] as const
              ).map(([k, lbl]) => (
                <button
                  key={k}
                  type="button"
                  className={`bt-chip-btn ${sortBy === k ? "active" : ""}`}
                  onClick={() => setSortBy(k)}
                >
                  {lbl}
                </button>
              ))}
            </div>
          </div>

          {result.universe_sectors && result.universe_sectors.length > 0 && (
            <div className="fa-sector-baseline">
              <span className="fa-sec-lbl">样本池板块底色：</span>
              {result.universe_sectors.slice(0, 8).map((s) => (
                <span key={s.code} className="bt-meta-pill tabular">
                  {s.label} {s.count}只 ({s.share_pct}%)
                </span>
              ))}
            </div>
          )}

          <div className="fa-table-wrap">
            <table className="bt-table fa-table tabular">
              <thead>
                <tr>
                  <th>因子</th>
                  <th>5日 IC</th>
                  <th>20日 IC</th>
                  <th>60日 IC</th>
                  <th>20日 ICIR (t)</th>
                  <th>Q5−Q1 (20d)</th>
                  <th>20日换手</th>
                  <th>Top20% 板块集中度</th>
                </tr>
              </thead>
              <tbody>
                {factorRows.map(({ key, item }) => {
                  const conc = item.sector_concentration;
                  const ic20 = item.fwd_20?.mean_ic;
                  const ls = item.long_short_20d_pct;
                  return (
                    <tr
                      key={key}
                      className={selectedKey === key ? "fa-row-active" : ""}
                      onClick={() => setSelectedKey(key)}
                    >
                      <td>
                        <strong>{item.label}</strong>
                      </td>
                      <td>{item.fwd_5?.mean_ic != null ? item.fwd_5.mean_ic.toFixed(4) : "—"}</td>
                      <td className={ic20 != null ? (ic20 > 0 ? "quote-up" : "quote-down") : ""}>
                        <b>{ic20 != null ? ic20.toFixed(4) : "—"}</b>
                      </td>
                      <td>{item.fwd_60?.mean_ic != null ? item.fwd_60.mean_ic.toFixed(4) : "—"}</td>
                      <td>
                        {item.fwd_20?.icir != null ? item.fwd_20.icir.toFixed(2) : "—"}
                        {item.fwd_20?.t_stat != null ? ` (${item.fwd_20.t_stat.toFixed(1)})` : ""}
                      </td>
                      <td className={ls != null ? (ls > 0 ? "quote-up" : "quote-down") : ""}>
                        {ls != null ? `${ls >= 0 ? "+" : ""}${ls.toFixed(2)}%` : "—"}
                      </td>
                      <td>
                        {item.rank_turnover_20d_pct != null ? `${item.rank_turnover_20d_pct.toFixed(1)}%` : "—"}
                      </td>
                      <td>
                        {conc?.dominant_sector ? (
                          <span className={`fa-conc-pill ${conc.concentrated ? "warn" : ""}`}>
                            {conc.concentrated && <AlertTriangle size={12} aria-hidden="true" />}
                            {conc.dominant_sector} {conc.dominant_share_pct}%
                            {conc.dominant_overweight != null ? ` (${conc.dominant_overweight}x)` : ""}
                          </span>
                        ) : (
                          "—"
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {activeFactor && (
            <div className="fa-detail-grid">
              <div className="fa-detail-card">
                <h4>IC 衰减曲线（{activeFactor.label}）</h4>
                <div ref={decayRef} className="fa-mini-chart" />
              </div>
              <div className="fa-detail-card">
                <h4>五分位未来 20 日均收益（Q1 → Q5）</h4>
                <div ref={quintRef} className="fa-mini-chart" />
              </div>
              <div className="fa-detail-card">
                <h4>
                  <PieChart size={14} aria-hidden="true" />
                  <span>分板块 RankIC 与 Top20% 集中度归因</span>
                </h4>
                {activeFactor.sector_concentration?.hhi != null && (
                  <p className="fa-conc-note tabular">
                    Top20% 信号 HHI = <b>{activeFactor.sector_concentration.hhi}</b>
                    {activeFactor.sector_concentration.concentrated
                      ? " · 存在明显单一板块集中，选股时建议搭配行业中性防扎堆。"
                      : " · 板块分布相对均衡。"}
                  </p>
                )}
                {activeFactor.sector_ic && activeFactor.sector_ic.length > 0 ? (
                  <ul className="fa-sec-ic-list tabular">
                    {activeFactor.sector_ic.map((s) => (
                      <li key={s.sector_code}>
                        <span>
                          {s.sector_label}（{s.symbol_count}只）
                        </span>
                        <b className={s.mean_ic >= 0 ? "quote-up" : "quote-down"}>
                          IC {s.mean_ic.toFixed(4)} · ICIR {s.icir.toFixed(2)}
                        </b>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="fa-conc-note">单个板块内满 3 只标的时将自动展示板块内 RankIC 拆解。</p>
                )}
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
