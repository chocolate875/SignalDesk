import { useEffect, useMemo, useRef } from "react";
import * as echarts from "echarts/core";
import { CandlestickChart, LineChart, ScatterChart } from "echarts/charts";
import {
  AxisPointerComponent,
  DataZoomComponent,
  GridComponent,
  LegendComponent,
  TooltipComponent,
} from "echarts/components";
import { CanvasRenderer } from "echarts/renderers";
import type { BacktestReplayBar, BacktestReplayEvent } from "./types";

echarts.use([
  CandlestickChart,
  LineChart,
  ScatterChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  DataZoomComponent,
  AxisPointerComponent,
  CanvasRenderer,
]);

type Props = {
  symbol: string;
  bars: BacktestReplayBar[];
  events: BacktestReplayEvent[];
  showChannel: boolean;
  showLevels: boolean;
  showMa: boolean;
  theme: string;
  reverse: boolean;
  isMobile?: boolean;
};

export function SignalReplayChart({
  symbol,
  bars,
  events,
  showChannel,
  showLevels,
  showMa,
  theme,
  reverse,
  isMobile = false,
}: Props) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  const option = useMemo(() => {
    if (!bars.length) return null;
    const dark = theme === "dark";
    const upColor = reverse ? (dark ? "#ef5f6c" : "#dc2626") : "#10b981";
    const downColor = reverse ? "#10b981" : (dark ? "#ef5f6c" : "#dc2626");
    const textColor = dark ? "#cbd5e1" : "#475569";
    const mutedColor = dark ? "#94a3b8" : "#64748b";
    const gridLine = dark ? "rgba(148,163,184,0.14)" : "rgba(15,23,42,0.08)";
    const tooltipBg = dark ? "rgba(15,23,42,0.96)" : "rgba(255,255,255,0.98)";
    const tooltipBorder = dark ? "#334155" : "#e2e8f0";

    const dates = bars.map((b) => b.date);
    const ohlc = bars.map((b) => [b.open, b.close, b.low, b.high]);
    const barByDate = new Map(bars.map((b) => [b.date, b]));
    const eventsByDate = new Map<string, BacktestReplayEvent[]>();
    for (const ev of events) {
      const list = eventsByDate.get(ev.date) ?? [];
      list.push(ev);
      eventsByDate.set(ev.date, list);
    }

    const buyPts = events
      .filter((e) => e.kind === "B")
      .map((e) => ({
        name: "买入",
        value: [e.date, e.price],
        reason: e.reason,
        pnl_pct: e.pnl_pct,
      }));
    const sellPts = events
      .filter((e) => e.kind === "S")
      .map((e) => ({
        name: "卖出",
        value: [e.date, e.price],
        reason: e.reason,
        pnl_pct: e.pnl_pct,
      }));
    const stopPts = events
      .filter((e) => e.kind === "X")
      .map((e) => ({
        name: "止损",
        value: [e.date, e.price],
        reason: e.reason,
        pnl_pct: e.pnl_pct,
      }));

    const series: Record<string, unknown>[] = [
      {
        name: symbol,
        type: "candlestick",
        data: ohlc,
        itemStyle: {
          color: upColor,
          color0: downColor,
          borderColor: upColor,
          borderColor0: downColor,
        },
      },
    ];

    if (showMa) {
      series.push(
        {
          name: "MA50",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1.3, color: "#f59e0b" },
          itemStyle: { color: "#f59e0b" },
          data: bars.map((b) => b.ma50),
        },
        {
          name: "MA200",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1.6, color: dark ? "#a78bfa" : "#6d28d9" },
          itemStyle: { color: dark ? "#a78bfa" : "#6d28d9" },
          data: bars.map((b) => b.ma200),
        },
      );
    }

    if (showChannel) {
      series.push(
        {
          name: "通道上轨",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1.1, type: "dashed", color: dark ? "#60a5fa" : "#2563eb" },
          itemStyle: { color: dark ? "#60a5fa" : "#2563eb" },
          data: bars.map((b) => b.channel_upper),
        },
        {
          name: "通道下轨",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1.1, type: "dashed", color: dark ? "#38bdf8" : "#0284c7" },
          itemStyle: { color: dark ? "#38bdf8" : "#0284c7" },
          data: bars.map((b) => b.channel_lower),
        },
      );
    }

    if (showLevels) {
      series.push(
        {
          name: "参考买点上沿",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1.0, type: "dotted", color: "#10b981" },
          itemStyle: { color: "#10b981" },
          data: bars.map((b) => b.buy_high),
        },
        {
          name: "防守止损参考",
          type: "line",
          showSymbol: false,
          lineStyle: { width: 1.0, type: "dotted", color: "#ef4444" },
          itemStyle: { color: "#ef4444" },
          data: bars.map((b) => b.stop_loss),
        },
      );
    }

    series.push(
      {
        name: "买入 (B)",
        type: "scatter",
        z: 10,
        symbol: "circle",
        symbolSize: 18,
        itemStyle: {
          color: "#1e40af",
          borderColor: "#ffffff",
          borderWidth: 1.5,
        },
        label: {
          show: true,
          formatter: "B",
          color: "#ffffff",
          fontSize: 12,
          fontWeight: 700,
        },
        data: buyPts,
      },
      {
        name: "卖出 (S)",
        type: "scatter",
        z: 10,
        symbol: "circle",
        symbolSize: 18,
        itemStyle: {
          color: "#d97706",
          borderColor: "#ffffff",
          borderWidth: 1.5,
        },
        label: {
          show: true,
          formatter: "S",
          color: "#ffffff",
          fontSize: 12,
          fontWeight: 700,
        },
        data: sellPts,
      },
      {
        name: "止损 (X)",
        type: "scatter",
        z: 11,
        symbol: "circle",
        symbolSize: 18,
        itemStyle: {
          color: "#dc2626",
          borderColor: "#ffffff",
          borderWidth: 1.5,
        },
        label: {
          show: true,
          formatter: "X",
          color: "#ffffff",
          fontSize: 12,
          fontWeight: 700,
        },
        data: stopPts,
      },
    );

    const startPct = bars.length > 260 ? Math.max(0, Math.round((1 - 260 / bars.length) * 100)) : 0;

    return {
      animation: false,
      grid: {
        left: isMobile ? 48 : 58,
        right: 16,
        top: 36,
        bottom: 42,
      },
      legend: {
        top: 4,
        left: 8,
        textStyle: { color: textColor, fontSize: 12 },
        itemWidth: 12,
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
          const first = items[0] as { axisValue?: string };
          const d = first.axisValue ?? "";
          const bar = barByDate.get(d);
          const evs = eventsByDate.get(d) ?? [];
          const lines: string[] = [
            `<div style="font-weight:600;margin-bottom:4px">${d} · ${symbol}</div>`,
          ];
          if (bar) {
            lines.push(
              `<div style="font-variant-numeric:tabular-nums">开 ${bar.open.toFixed(2)} · 高 ${bar.high.toFixed(2)} · 低 ${bar.low.toFixed(2)} · 收 <strong>${bar.close.toFixed(2)}</strong></div>`,
            );
            const fmtSh = (v: number) =>
              Math.abs(v - Math.round(v)) < 1e-4 ? Math.round(v).toLocaleString("en-US") : Number(v.toFixed(4)).toString();
            const holdLabel =
              bar.shares != null && bar.shares > 1e-6
                ? `持有 <strong>${fmtSh(bar.shares)} 股</strong>${bar.weight_pct != null && bar.weight_pct > 0 ? `（组合占比 ${bar.weight_pct.toFixed(1)}%）` : ""}`
                : bar.position > 0.01
                  ? `${(bar.position * 100).toFixed(0)}% 在仓`
                  : "空仓观望";
            lines.push(
              `<div style="color:${mutedColor};font-size:12px;margin-top:2px;font-variant-numeric:tabular-nums">策略持仓状态：${holdLabel}</div>`,
            );
          }
          for (const ev of evs) {
            const tag = ev.kind === "B" ? "买入 (B)" : ev.kind === "X" ? "止损 (X)" : "卖出 (S)";
            const badgeColor = ev.kind === "B" ? "#1e40af" : ev.kind === "X" ? "#dc2626" : "#d97706";
            const shTxt =
              ev.shares != null && ev.shares > 1e-6
                ? ` ${Math.abs(ev.shares - Math.round(ev.shares)) < 1e-4 ? Math.round(ev.shares).toLocaleString("en-US") : Number(ev.shares.toFixed(4))} 股`
                : "";
            const feeTxt = ev.fee != null && ev.fee > 0 ? ` · 费用 ${ev.fee.toFixed(2)}` : "";
            const pnlTxt =
              ev.pnl_pct != null
                ? ` · 净盈亏 ${ev.pnl_pct >= 0 ? "+" : ""}${ev.pnl_pct.toFixed(2)}%`
                : "";
            lines.push(
              `<div style="margin-top:6px;padding:6px 8px;border-radius:6px;background:${dark ? "rgba(30,41,59,0.85)" : "#f8fafc"};border-left:3px solid ${badgeColor}">` +
                `<div style="font-weight:600;color:${badgeColor};font-variant-numeric:tabular-nums">${tag}${shTxt} @ 开盘价 ${ev.price.toFixed(2)}${feeTxt}${pnlTxt}</div>` +
                `<div style="margin-top:2px;white-space:normal;max-width:260px">${ev.reason}</div>` +
                `</div>`,
            );
          }
          return lines.join("");
        },
      },
      xAxis: {
        type: "category",
        data: dates,
        axisLine: { lineStyle: { color: gridLine } },
        axisLabel: { color: mutedColor, fontSize: 12, hideOverlap: true },
      },
      yAxis: {
        type: "value",
        scale: true,
        splitLine: { lineStyle: { color: gridLine } },
        axisLabel: { color: mutedColor, fontSize: 12 },
      },
      dataZoom: [
        { type: "inside", start: startPct, end: 100 },
        {
          type: "slider",
          height: 18,
          bottom: 6,
          start: startPct,
          end: 100,
          borderColor: "transparent",
          backgroundColor: dark ? "rgba(30,41,59,0.5)" : "rgba(226,232,240,0.5)",
          fillerColor: dark ? "rgba(59,130,246,0.22)" : "rgba(30,64,175,0.14)",
          textStyle: { color: mutedColor, fontSize: 12 },
        },
      ],
      series,
    };
  }, [symbol, bars, events, showChannel, showLevels, showMa, theme, reverse, isMobile]);

  useEffect(() => {
    const el = hostRef.current;
    if (!el) return;
    if (!chartRef.current) {
      chartRef.current = echarts.init(el, undefined, { renderer: "canvas" });
    }
    const chart = chartRef.current;
    const ro = new ResizeObserver(() => chart.resize());
    ro.observe(el);
    return () => ro.disconnect();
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

  return <div className="bt-replay-canvas" ref={hostRef} aria-label="单股 K 线买卖点复盘图" />;
}
