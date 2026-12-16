import { useEffect, useMemo, useRef } from "react";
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

function fmtMoney(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "—";
  return v.toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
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

  const hasWeights = Boolean(weightsHistory && weightsHistory.length >= 2);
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
    // 按总权重占比排序，保留前 7 只标的 + 其余归入「其他标的」+ 现金
    const totals = new Map<string, number>();
    for (const p of weightsHistory) {
      for (const [sym, w] of Object.entries(p.weights || {})) {
        totals.set(sym, (totals.get(sym) ?? 0) + w);
      }
    }
    const sortedSyms = Array.from(totals.entries())
      .sort((a, b) => b[1] - a[1])
      .map(([s]) => s);
    const topSyms = sortedSyms.slice(0, 7);
    const otherSyms = sortedSyms.slice(7);

    const series: echarts.SeriesOption[] = topSyms.map((sym, idx) => ({
      name: sym.replace(/\.US$/, ""),
      type: "line",
      stack: "alloc",
      areaStyle: { opacity: 0.72 },
      lineStyle: { width: 1 },
      symbol: "none",
      emphasis: { focus: "series" },
      itemStyle: { color: PALETTE[idx % PALETTE.length] },
      data: weightsHistory.map((p) => Number((p.weights?.[sym] ?? 0).toFixed(2))),
    }));

    if (otherSyms.length > 0) {
      series.push({
        name: "其他标的",
        type: "line",
        stack: "alloc",
        areaStyle: { opacity: 0.6 },
        lineStyle: { width: 1 },
        symbol: "none",
        itemStyle: { color: "#64748b" },
        data: weightsHistory.map((p) =>
          Number(otherSyms.reduce((s, sym) => s + (p.weights?.[sym] ?? 0), 0).toFixed(2)),
        ),
      });
    }

    series.push({
      name: "现金",
      type: "line",
      stack: "alloc",
      areaStyle: { opacity: dark ? 0.25 : 0.35 },
      lineStyle: { width: 1, type: "dashed" },
      symbol: "none",
      itemStyle: { color: dark ? "#475569" : "#cbd5e1" },
      data: weightsHistory.map((p) => Number((p.cash_pct ?? 0).toFixed(2))),
    });

    chart.setOption(
      {
        animation: false,
        tooltip: {
          trigger: "axis",
          backgroundColor: dark ? "#111720" : "#ffffff",
          borderColor: dark ? "#33455c" : "#e5e7eb",
          textStyle: { color: textCol, fontSize: 12 },
          valueFormatter: (val: unknown) => `${Number(val).toFixed(1)}%`,
        },
        legend: {
          top: 0,
          left: 0,
          textStyle: { color: textCol, fontSize: 12 },
          itemWidth: 10,
          itemHeight: 8,
        },
        grid: {
          left: isMobile ? 38 : 46,
          right: 14,
          top: isMobile ? 44 : 32,
          bottom: 24,
        },
        xAxis: {
          type: "category",
          data: dates,
          boundaryGap: false,
          axisLabel: { color: subCol, fontSize: 12 },
          axisLine: { lineStyle: { color: gridCol } },
        },
        yAxis: {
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

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [hasWeights, isMobile, theme, weightsHistory]);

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
      stackInst.current?.dispose();
      stackInst.current = null;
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
              <h3>每日标的权重与现金占比堆叠</h3>
            </div>
            <span className="bt-sub-hint">纯多头零杠杆约束（总仓位 + 现金 = 100%）</span>
          </div>
          <div ref={stackRef} className="bt-echart-sub" />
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
