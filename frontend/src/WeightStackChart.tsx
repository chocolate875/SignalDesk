import { useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts";
import { Coins, Layers, LineChart } from "lucide-react";
import type { CapitalSummary, WeightHistoryPoint } from "./types";

type Props = {
  weightsHistory?: WeightHistoryPoint[];
  plotSeries?: Record<string, [string, number][]>;
  capitalSummary?: CapitalSummary | null;
  theme: "light" | "dark";
  reverse: boolean;
  isMobile?: boolean;
};

const PALETTE = [
  "#1e40af",
  "#2563eb",
  "#0891b2",
  "#059669",
  "#d97706",
  "#7c3aed",
  "#db2777",
  "#475569",
];

const HOLDING_COLORS = [
  ...PALETTE,
  "#dc2626", "#0d9488", "#9333ea", "#65a30d",
  "#ea580c", "#0284c7", "#be185d", "#a16207",
  "#4f46e5", "#16a34a", "#c2410c", "#0e7490",
];

function fmtMoney(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return v.toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
}

function fmtShares(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "0";
  if (Math.abs(v - Math.round(v)) < 1e-4) return Math.round(v).toLocaleString("en-US");
  return Number(v.toFixed(4)).toString();
}

export default function WeightStackChart({
  weightsHistory,
  plotSeries,
  capitalSummary,
  theme,
  reverse,
  isMobile = false,
}: Props) {
  const stackRef = useRef<HTMLDivElement | null>(null);
  const stackInst = useRef<echarts.ECharts | null>(null);
  const plotRef = useRef<HTMLDivElement | null>(null);
  const plotInst = useRef<echarts.ECharts | null>(null);
  const [stackMode, setStackMode] = useState<"weights" | "shares">("weights");

  const hasWeights = Boolean(weightsHistory && weightsHistory.length >= 2);
  const holdings = useMemo(() => {
    // 使用整段历史，保留已清仓、后来换入以及权重舍入为零的持仓。
    const totals = new Map<string, number>();
    for (const point of weightsHistory ?? []) {
      for (const [symbol, weight] of Object.entries(point.weights ?? {})) {
        totals.set(symbol, (totals.get(symbol) ?? 0) + weight);
      }
      for (const [symbol, shares] of Object.entries(point.shares ?? {})) {
        if (shares > 0 && !totals.has(symbol)) totals.set(symbol, 0);
      }
    }
    return Array.from(totals)
      .sort((a, b) => b[1] - a[1])
      .map(([symbol], index) => ({
        symbol,
        name: symbol.replace(/\.US$/, ""),
        color: HOLDING_COLORS[index] ?? `hsl(${(index * 137.5) % 360}, 65%, 45%)`,
      }));
  }, [weightsHistory]);
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  useEffect(() => {
    setSelected((previous) => Object.keys(previous).length ? {} : previous);
  }, [weightsHistory]);
  const hasSharesData = useMemo(
    () =>
      Boolean(
        weightsHistory?.some(
          (p) => p.shares && Object.values(p.shares).some((v) => Number.isFinite(v) && v > 0),
        ),
      ),
    [weightsHistory],
  );
  const effectiveStackMode = hasSharesData ? stackMode : "weights";
  const cashColor = theme === "dark" ? "#64748b" : "#94a3b8";
  const legend = effectiveStackMode === "shares" ? holdings : [...holdings, { name: "现金", color: cashColor }];
  const plotKeys = useMemo(
    () => Object.keys(plotSeries ?? {}).filter((k) => (plotSeries?.[k]?.length ?? 0) >= 2),
    [plotSeries],
  );
  const hasPlot = plotKeys.length > 0;

  useEffect(() => {
    if (!hasWeights || !stackRef.current || !weightsHistory) return;
    if (!stackInst.current) {
      stackInst.current = echarts.init(stackRef.current);
    }
    const chart = stackInst.current;
    const dark = theme === "dark";
    const textCol = dark ? "#cbd5e1" : "#334155";
    const subCol = dark ? "#94a3b8" : "#64748b";
    const gridCol = dark ? "rgba(148,163,184,0.12)" : "rgba(15,23,42,0.08)";

    const dates = weightsHistory.map((p) => p.date);
    const pointByDate = new Map(weightsHistory.map((p) => [p.date, p]));
    const shares = effectiveStackMode === "shares";
    const series: echarts.SeriesOption[] = holdings.map(({ symbol, name, color }) => ({
      name,
      type: "line",
      ...(shares ? { step: "end" as const } : { stack: "alloc", areaStyle: { opacity: 0.72 } }),
      lineStyle: { width: shares ? 2 : 1 },
      symbol: "none",
      emphasis: { focus: "series" },
      itemStyle: { color },
      data: weightsHistory.map((p) => (shares ? p.shares : p.weights)?.[symbol] ?? 0),
    }));
    if (!shares) {
      series.push({
        name: "现金",
        type: "line",
        stack: "alloc",
        areaStyle: { opacity: dark ? 0.25 : 0.35 },
        lineStyle: { width: 1, type: "dashed" },
        symbol: "none",
        itemStyle: { color: cashColor },
        data: weightsHistory.map((p) => p.cash_pct ?? 0),
      });
    }
    const symByLabel = new Map(holdings.map(({ name, symbol }) => [name, symbol]));

    chart.setOption(
      {
        animation: false,
        tooltip: {
          trigger: "axis",
          confine: true,
          // 只有明细需要滚动时才让浮层接收指针，避免遮住相邻日期的悬停事件。
          enterable: holdings.length > (isMobile ? 10 : 20),
          extraCssText: "max-height: 258px; overflow: auto; line-height: 18px;",
          backgroundColor: dark ? "#111720" : "#ffffff",
          borderColor: dark ? "#33455c" : "#e5e7eb",
          textStyle: { color: textCol, fontSize: 12 },
          formatter: (params: unknown) => {
            const list = Array.isArray(params) ? params : [];
            if (!list.length) return "";
            const d = String((list[0] as { axisValue?: string }).axisValue ?? "");
            const pt = pointByDate.get(d);
            const lines: string[] = [`<div style="font-weight:700;margin-bottom:4px">${d}</div>`];
            for (const item of list as Array<{ seriesName: string; marker: string; value: number }>) {
              const name = item.seriesName;
              if (name === "现金") {
                const cashAmt = pt?.cash != null ? ` (${fmtMoney(pt.cash)})` : "";
                lines.push(
                  `<div style="font-variant-numeric:tabular-nums">${item.marker}${name}：<b>${Number(item.value).toFixed(2)}%</b>${cashAmt}</div>`,
                );
                continue;
              }
              const fullSym = symByLabel.get(name);
              const wVal = fullSym ? pt?.weights?.[fullSym] : undefined;
              const shVal = fullSym ? pt?.shares?.[fullSym] : undefined;
              if (effectiveStackMode === "shares") {
                const wTxt = wVal != null && wVal > 0 ? `（占比 ${wVal.toFixed(2)}%）` : "";
                lines.push(
                  `<div style="font-variant-numeric:tabular-nums">${item.marker}${name}：<b>${fmtShares(item.value)} 股</b>${wTxt}</div>`,
                );
              } else {
                const shTxt = shVal != null && shVal > 0 ? `（${fmtShares(shVal)} 股）` : "";
                lines.push(
                  `<div style="font-variant-numeric:tabular-nums">${item.marker}${name}：<b>${Number(item.value).toFixed(2)}%</b>${shTxt}</div>`,
                );
              }
            }
            if (effectiveStackMode === "shares" && pt) {
              const cashAmt = pt.cash != null ? `${fmtMoney(pt.cash)} · ` : "";
              lines.push(
                `<div style="margin-top:4px;color:${subCol};font-variant-numeric:tabular-nums">现金：${cashAmt}${Number(pt.cash_pct ?? 0).toFixed(2)}%</div>`,
              );
            }
            const columns = !isMobile && list.length > 10 ? 2 : 1;
            return lines[0] + `<div style="column-count:${columns};column-gap:16px">${lines.slice(1).join("")}</div>`;
          },
        },
        legend: { show: false, selected },
        grid: {
          left: isMobile ? 10 : 14,
          right: 42,
          top: 12,
          bottom: 12,
          containLabel: true,
        },
        xAxis: {
          type: "category",
          data: dates,
          boundaryGap: false,
          axisLabel: { color: subCol, fontSize: 12 },
          axisLine: { lineStyle: { color: gridCol } },
        },
        yAxis:
          effectiveStackMode === "shares"
            ? {
                type: "value",
                min: 0,
                axisLabel: { color: subCol, fontSize: 12, formatter: "{value}股" },
                splitLine: { lineStyle: { color: gridCol } },
              }
            : {
                type: "value",
                min: 0,
                max: 100,
                axisLabel: { color: subCol, fontSize: 12, formatter: "{value}%" },
                splitLine: { lineStyle: { color: gridCol } },
              },
        series,
      },
      true,
    );
  }, [cashColor, effectiveStackMode, hasWeights, holdings, isMobile, selected, theme, weightsHistory]);

  useEffect(() => {
    if (!hasWeights || !stackRef.current) return;
    const observer = new ResizeObserver(() => stackInst.current?.resize());
    observer.observe(stackRef.current);
    return () => {
      observer.disconnect();
      stackInst.current?.dispose();
      stackInst.current = null;
    };
  }, [hasWeights]);

  useEffect(() => {
    if (!hasPlot || !plotRef.current || !plotSeries) return;
    if (!plotInst.current) {
      plotInst.current = echarts.init(plotRef.current);
    }
    const chart = plotInst.current;
    const dark = theme === "dark";
    const textCol = dark ? "#cbd5e1" : "#334155";
    const subCol = dark ? "#94a3b8" : "#64748b";
    const gridCol = dark ? "rgba(148,163,184,0.12)" : "rgba(15,23,42,0.08)";

    const dateSet = new Set<string>();
    for (const k of plotKeys) {
      for (const [d] of plotSeries[k]) dateSet.add(d);
    }
    const dates = Array.from(dateSet).sort();

    const series: echarts.SeriesOption[] = plotKeys.map((k, idx) => {
      const m = new Map(plotSeries[k]);
      return {
        name: k,
        type: "line",
        symbol: "none",
        smooth: false,
        lineStyle: { width: 1.8 },
        itemStyle: { color: PALETTE[idx % PALETTE.length] },
        data: dates.map((d) => m.get(d) ?? null),
      };
    });

    chart.setOption(
      {
        animation: false,
        tooltip: {
          trigger: "axis",
          backgroundColor: dark ? "#111720" : "#ffffff",
          borderColor: dark ? "#33455c" : "#e5e7eb",
          textStyle: { color: textCol, fontSize: 12 },
        },
        legend: { top: 0, left: 0, textStyle: { color: textCol, fontSize: 12 } },
        grid: { left: isMobile ? 42 : 52, right: 16, top: 32, bottom: 24 },
        xAxis: {
          type: "category",
          data: dates,
          axisLabel: { color: subCol, fontSize: 12 },
          axisLine: { lineStyle: { color: gridCol } },
        },
        yAxis: {
          type: "value",
          scale: true,
          axisLabel: { color: subCol, fontSize: 12 },
          splitLine: { lineStyle: { color: gridCol } },
        },
        series,
      },
      true,
    );

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [hasPlot, isMobile, plotKeys, plotSeries, theme]);

  useEffect(() => {
    return () => {
      plotInst.current?.dispose();
      plotInst.current = null;
    };
  }, []);

  if (!capitalSummary && !hasWeights && !hasPlot) return null;

  const netPos = (capitalSummary?.net_profit ?? 0) >= 0;
  const pnlClass =
    Math.abs(capitalSummary?.net_profit ?? 0) < 1e-6
      ? ""
      : netPos
        ? "quote-up"
        : "quote-down";

  return (
    <div className="bt-exec-extras">
      {capitalSummary && (
        <section className="bt-capital-strip" aria-label="真实资金与手续费拆解">
          <div className="bt-capital-head">
            <span className="bt-capital-title">
              <Coins size={15} aria-hidden="true" />
              <strong>真实资金与成本明细</strong>
            </span>
            <div className="bt-capital-tags">
              <span className="bt-meta-pill">本金与费用 · {capitalSummary.base_currency ?? "旧口径"}</span>
              <span className="bt-meta-pill">{capitalSummary.fee_model_label}</span>
              <span className="bt-meta-pill">{capitalSummary.share_rounding_label}</span>
              {capitalSummary.slippage_mode !== "none" && (
                <span className="bt-meta-pill">{capitalSummary.slippage_mode_label}</span>
              )}
              {capitalSummary.use_dtb3_rf && (
                <span className="bt-meta-pill accent">DTB3 无风险利率</span>
              )}
              {capitalSummary.cash_interest && (
                <span className="bt-meta-pill accent">现金计息</span>
              )}
            </div>
          </div>
          <div className="bt-capital-grid tabular">
            <div className="bt-cap-cell">
              <span>初始资金</span>
              <b>{fmtMoney(capitalSummary.initial_capital)}</b>
            </div>
            <div className="bt-cap-cell">
              <span>期末总权益</span>
              <b>{fmtMoney(capitalSummary.final_capital)}</b>
            </div>
            <div className="bt-cap-cell">
              <span>净盈亏</span>
              <b className={pnlClass}>
                {capitalSummary.net_profit >= 0 ? "+" : ""}
                {fmtMoney(capitalSummary.net_profit)}
              </b>
            </div>
            <div className="bt-cap-cell">
              <span>显性手续费</span>
              <b>{fmtMoney(capitalSummary.commission_total)}</b>
            </div>
            <div className="bt-cap-cell">
              <span>滑点冲击</span>
              <b>{fmtMoney(capitalSummary.slippage_total)}</b>
            </div>
            <div className="bt-cap-cell">
              <span>期末现金（占比）</span>
              <b>
                {fmtMoney(capitalSummary.ending_cash)}（{capitalSummary.ending_cash_pct.toFixed(1)}%）
              </b>
            </div>
          </div>
        </section>
      )}

      {hasWeights && (
        <section className="bt-chart-card bt-subchart-card">
          <div className="bt-card-bar">
            <div className="bt-card-title">
              <Layers size={15} aria-hidden="true" />
              <h3>
                {effectiveStackMode === "shares"
                  ? "每日各标的持有股数变化"
                  : "每日标的权重与现金占比堆叠"}
              </h3>
            </div>
            {hasSharesData ? (
              <div className="bt-seg-tabs" role="tablist" aria-label="仓位视图切换">
                <button
                  type="button"
                  role="tab"
                  aria-selected={effectiveStackMode === "weights"}
                  className={effectiveStackMode === "weights" ? "active" : ""}
                  onClick={() => setStackMode("weights")}
                >
                  权重占比 %
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={effectiveStackMode === "shares"}
                  className={effectiveStackMode === "shares" ? "active" : ""}
                  onClick={() => setStackMode("shares")}
                >
                  持有股数
                </button>
              </div>
            ) : (
              <span className="bt-sub-hint">纯多头零杠杆约束（总仓位 + 现金 = 100%）</span>
            )}
          </div>
          <div className="bt-holdings-legend" role="group" aria-label="切换持仓曲线">
            {legend.map(({ name, color }) => (
              <button
                key={name}
                type="button"
                aria-pressed={selected[name] !== false}
                onClick={() => setSelected((prev) => ({ ...prev, [name]: prev[name] === false }))}
              >
                <span style={{ backgroundColor: color }} aria-hidden="true" />
                {name}
              </button>
            ))}
          </div>
          <div ref={stackRef} className="bt-echart-sub bt-holdings-chart" />
        </section>
      )}

      {hasPlot && (
        <section className="bt-chart-card bt-subchart-card">
          <div className="bt-card-bar">
            <div className="bt-card-title">
              <LineChart size={15} aria-hidden="true" />
              <h3>脚本自建指标叠加曲线</h3>
            </div>
            <span className="bt-sub-hint">来自策略 on_bar(ctx) 返回的 plot 字段</span>
          </div>
          <div ref={plotRef} className="bt-echart-sub" />
        </section>
      )}
    </div>
  );
}
