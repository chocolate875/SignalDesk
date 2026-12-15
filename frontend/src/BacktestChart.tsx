import { useEffect, useMemo, useRef } from "react";
import * as echarts from "echarts/core";
import { LineChart } from "echarts/charts";
import {
  AxisPointerComponent,
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { BacktestCompareResult, BacktestResult } from "./types";

echarts.use([
  LineChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  AxisPointerComponent,
  MarkLineComponent,
  CanvasRenderer,
]);

type ChartViewMode = "equity" | "drawdown" | "compare";

type Props = {
  result: BacktestResult | null;
  compareResult: BacktestCompareResult | null;
  mode: ChartViewMode;
  theme: string;
  isMobile?: boolean;
};

const COMPARE_PALETTE = ["#2563eb", "#059669", "#d97706", "#7c3aed"];

export function BacktestChart({
  result,
  compareResult,
  mode,
  theme,
  isMobile = false,
}: Props) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  const option = useMemo(() => {
    const dark = theme === "dark";
    const textColor = dark ? "#cbd5e1" : "#475569";
    const mutedColor = dark ? "#94a3b8" : "#64748b";
    const gridLine = dark ? "rgba(148,163,184,0.14)" : "rgba(15,23,42,0.08)";
    const tooltipBg = dark ? "rgba(15,23,42,0.96)" : "rgba(255,255,255,0.98)";
    const tooltipBorder = dark ? "#334155" : "#e2e8f0";
    const primaryLine = dark ? "#60a5fa" : "#1e40af";
    const buyHoldLine = dark ? "#f59e0b" : "#d97706";
    const benchLine = dark ? "#94a3b8" : "#64748b";
    const ddArea = dark ? "rgba(239,95,108,0.18)" : "rgba(220,38,38,0.12)";
    const ddLine = dark ? "#f87171" : "#dc2626";

    if (mode === "compare" && compareResult?.available && compareResult.series?.length) {
      const dates = compareResult.series[0].points.map((p) => p.date);
      const series = compareResult.series.map((item, idx) => {
        const color = COMPARE_PALETTE[idx % COMPARE_PALETTE.length];
        return {
          name: item.label,
          type: "line",
          showSymbol: false,
          smooth: false,
          lineStyle: { width: idx === 0 ? 2.4 : 1.9, color },
          itemStyle: { color },
          data: item.points.map((p) => Number(((p.nav - 1) * 100).toFixed(2))),
        };
      });
      return {
        animation: false,
        grid: {
          left: isMobile ? 46 : 56,
          right: 16,
          top: 36,
          bottom: 42,
        },
        legend: {
          top: 4,
          left: 8,
          textStyle: { color: textColor, fontSize: 12 },
          itemWidth: 14,
          itemHeight: 8,
        },
        tooltip: {
          trigger: "axis",
          backgroundColor: tooltipBg,
          borderColor: tooltipBorder,
          textStyle: { color: dark ? "#f1f5f9" : "#0f172a", fontSize: 12 },
          valueFormatter: (val: unknown) => {
            const n = Number(val);
            return Number.isFinite(n) ? `${n >= 0 ? "+" : ""}${n.toFixed(2)}%` : "—";
          },
        },
        xAxis: {
          type: "category",
          data: dates,
          boundaryGap: false,
          axisLine: { lineStyle: { color: gridLine } },
          axisLabel: { color: mutedColor, fontSize: 12, hideOverlap: true },
        },
        yAxis: {
          type: "value",
          scale: true,
          splitLine: { lineStyle: { color: gridLine } },
          axisLabel: {
            color: mutedColor,
            fontSize: 12,
            formatter: (v: number) => `${v >= 0 ? "+" : ""}${v.toFixed(0)}%`,
          },
        },
        dataZoom: [
          { type: "inside", start: 0, end: 100 },
          {
            type: "slider",
            height: 18,
            bottom: 6,
            borderColor: "transparent",
            backgroundColor: dark ? "rgba(30,41,59,0.5)" : "rgba(226,232,240,0.5)",
            fillerColor: dark ? "rgba(59,130,246,0.22)" : "rgba(30,64,175,0.14)",
            textStyle: { color: mutedColor, fontSize: 12 },
          },
        ],
        series,
      };
    }

    if (!result?.available || !result.equity_curve.length) return null;

    const dates = result.equity_curve.map((p) => p.date);
    const splitDate = result.split_diagnosis?.split_date;
    const isDD = mode === "drawdown";

    const stratData = result.equity_curve.map((p) =>
      isDD ? p.strategy_dd_pct : Number(((p.strategy - 1) * 100).toFixed(2)),
    );
    const bhData = result.equity_curve.map((p) =>
      isDD
        ? p.buy_hold_dd_pct
        : p.buy_hold != null
          ? Number(((p.buy_hold - 1) * 100).toFixed(2))
          : null,
    );
    const bmData = result.equity_curve.map((p) =>
      isDD
        ? p.benchmark_dd_pct
        : p.benchmark != null
          ? Number(((p.benchmark - 1) * 100).toFixed(2))
          : null,
    );

    const series: Record<string, unknown>[] = [
      {
        name: isDD ? "策略回撤" : "策略收益",
        type: "line",
        showSymbol: false,
        lineStyle: { width: 2.3, color: isDD ? ddLine : primaryLine },
        itemStyle: { color: isDD ? ddLine : primaryLine },
        areaStyle: isDD
          ? { color: ddArea }
          : {
              color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                {
                  offset: 0,
                  color: dark ? "rgba(96,165,250,0.22)" : "rgba(30,64,175,0.14)",
                },
                {
                  offset: 1,
                  color: dark ? "rgba(96,165,250,0.01)" : "rgba(30,64,175,0.01)",
                },
              ]),
            },
        data: stratData,
        markLine: splitDate
          ? {
              silent: true,
              symbol: "none",
              lineStyle: {
                type: "dashed",
                color: dark ? "#64748b" : "#94a3b8",
                width: 1.2,
              },
              label: {
                formatter: "样本外起点",
                color: mutedColor,
                fontSize: 12,
                position: "insideEndTop",
              },
              data: [{ xAxis: splitDate }],
            }
          : undefined,
      },
    ];

    if (bhData.some((v) => v !== null)) {
      series.push({
        name: isDD ? "一直持有回撤" : "一直拿着不动",
        type: "line",
        showSymbol: false,
        lineStyle: { width: 1.7, type: "dashed", color: buyHoldLine },
        itemStyle: { color: buyHoldLine },
        data: bhData,
      });
    }
    if (bmData.some((v) => v !== null)) {
      series.push({
        name: isDD ? `${result.benchmark_label} 回撤` : result.benchmark_label,
        type: "line",
        showSymbol: false,
        lineStyle: { width: 1.5, type: "dotted", color: benchLine },
        itemStyle: { color: benchLine },
        data: bmData,
      });
    }

    return {
      animation: false,
      grid: {
        left: isMobile ? 48 : 58,
        right: 16,
        top: isMobile ? 54 : 36,
        bottom: 42,
      },
      legend: {
        top: 4,
        left: 8,
        textStyle: { color: textColor, fontSize: 12 },
        itemWidth: 14,
        itemHeight: 8,
      },
      tooltip: {
        trigger: "axis",
        backgroundColor: tooltipBg,
        borderColor: tooltipBorder,
        textStyle: { color: dark ? "#f1f5f9" : "#0f172a", fontSize: 12 },
        formatter: (params: unknown) => {
          const items = Array.isArray(params) ? params : [];
          if (!items.length) return "";
          const first = items[0] as { axisValue?: string; dataIndex?: number };
          const idx = first.dataIndex ?? 0;
          const pt = result.equity_curve[idx];
          const lines = [`<div style="font-weight:600;margin-bottom:4px">${first.axisValue ?? ""}</div>`];
          for (const it of items as { marker?: string; seriesName?: string; value?: number }[]) {
            const v = Number(it.value);
            const txt = Number.isFinite(v) ? `${v > 0 ? "+" : ""}${v.toFixed(2)}%` : "—";
            lines.push(
              `<div style="display:flex;justify-content:space-between;gap:14px"><span>${it.marker ?? ""}${it.seriesName ?? ""}</span><strong style="font-variant-numeric:tabular-nums">${txt}</strong></div>`,
            );
          }
          if (pt) {
            lines.push(
              `<div style="margin-top:4px;padding-top:4px;border-top:1px solid ${tooltipBorder};color:${mutedColor};font-size:12px">当日策略仓位暴露：${pt.exposure_pct.toFixed(0)}%</div>`,
            );
          }
          return lines.join("");
        },
      },
      xAxis: {
        type: "category",
        data: dates,
        boundaryGap: false,
        axisLine: { lineStyle: { color: gridLine } },
        axisLabel: { color: mutedColor, fontSize: 12, hideOverlap: true },
      },
      yAxis: {
        type: "value",
        scale: true,
        max: isDD ? 0 : undefined,
        splitLine: { lineStyle: { color: gridLine } },
        axisLabel: {
          color: mutedColor,
          fontSize: 12,
          formatter: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(0)}%`,
        },
      },
      dataZoom: [
        { type: "inside", start: 0, end: 100 },
        {
          type: "slider",
          height: 18,
          bottom: 6,
          borderColor: "transparent",
          backgroundColor: dark ? "rgba(30,41,59,0.5)" : "rgba(226,232,240,0.5)",
          fillerColor: dark ? "rgba(59,130,246,0.22)" : "rgba(30,64,175,0.14)",
          textStyle: { color: mutedColor, fontSize: 12 },
        },
      ],
      series,
    };
  }, [result, compareResult, mode, theme, isMobile]);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    if (!chartRef.current) {
      chartRef.current = echarts.init(el, undefined, { renderer: "canvas" });
    }
    const chart = chartRef.current;
    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(el);
    return () => {
      ro.disconnect();
    };
  }, []);

  useEffect(() => {
    return () => {
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) return;
    if (!option) {
      chart.clear();
      return;
    }
    chart.setOption(option, { notMerge: true });
    chart.resize();
  }, [option]);

  return <div className="bt-chart-canvas" ref={hostRef} aria-label="策略净值与回撤图表" />;
}
