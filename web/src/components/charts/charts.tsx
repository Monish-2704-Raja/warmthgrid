"use client";

import { useMemo } from "react";
import { C, strategyColor, tierColor } from "@/lib/format";
import type { Assessment, HourRow, Metrics } from "@/lib/types";
import { EChart, baseAxis, tooltip } from "./EChart";

const escapeHtml = (v: string) =>
  v.replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]!);

const hourLabel = (t: string) => t.slice(11, 16);

/** 36-hour temperature curve with the two classification thresholds drawn in. */
export function TempRibbon({ hourly, minC, height = 220 }: { hourly: HourRow[]; minC: number; height?: number }) {
  const option = useMemo(() => {
    const minIdx = hourly.findIndex((h) => h.temp_c === Math.min(...hourly.slice(0, 25).map((r) => r.temp_c)));
    const lo = Math.min(...hourly.map((h) => h.apparent_c ?? h.temp_c), 2) - 1;
    return {
      grid: { left: 36, right: 64, top: 16, bottom: 28 },
      tooltip: { ...tooltip, trigger: "axis", axisPointer: { type: "line", lineStyle: { color: C.lineStrong } },
        valueFormatter: (v: number) => `${v} °C` },
      xAxis: { ...baseAxis, type: "category", boundaryGap: false, data: hourly.map((h) => hourLabel(h.time)),
        axisLabel: { ...baseAxis.axisLabel, interval: 5 }, splitLine: { show: false } },
      yAxis: { ...baseAxis, type: "value", min: Math.floor(lo), axisLabel: { ...baseAxis.axisLabel, formatter: "{value}°" } },
      series: [
        {
          name: "Air temperature", type: "line", smooth: 0.35, showSymbol: false, data: hourly.map((h) => h.temp_c),
          lineStyle: { width: 2, color: C.sky },
          areaStyle: { color: { type: "linear", x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: "rgba(127,181,224,0.18)" }, { offset: 1, color: "rgba(127,181,224,0)" }] } },
          markLine: {
            symbol: "none", silent: true,
            label: { color: C.muted, fontSize: 10, position: "end", formatter: "{b}" },
            data: [
              { name: "Cold ≤10°", yAxis: 10, lineStyle: { color: C.amber, type: "dashed", width: 1, opacity: 0.7 } },
              { name: "Severe ≤4°", yAxis: 4, lineStyle: { color: C.red, type: "dashed", width: 1, opacity: 0.7 } },
            ],
          },
          markPoint: undefined,
        },
        {
          name: "Feels like", type: "line", smooth: 0.35, showSymbol: false, data: hourly.map((h) => h.apparent_c),
          lineStyle: { width: 1, color: C.faint, type: "dotted" },
        },
        {
          name: "Tonight's minimum", type: "scatter", symbolSize: 9, z: 5,
          data: minIdx >= 0 ? [[minIdx, minC]] : [],
          itemStyle: { color: C.fg, borderColor: C.graphite, borderWidth: 2 },
          label: { show: true, position: "bottom", color: C.fg, fontSize: 11, formatter: `${minC}°` },
        },
      ],
    };
  }, [hourly, minC]);
  return <EChart option={option} height={height} label={`Hourly temperature for the next 36 hours; tonight's minimum ${minC} degrees Celsius`} />;
}

/** Priority ranking, coloured by tier (status colours ship with a text label in the tooltip and axis). */
export function PriorityBars({ items, height }: { items: Assessment[]; height?: number }) {
  const ranked = useMemo(() => items.filter((a) => a.priority_score !== null).sort((a, b) => (a.priority_score! - b.priority_score!)), [items]);
  const option = useMemo(() => ({
    grid: { left: 4, right: 40, top: 4, bottom: 4, containLabel: true },
    tooltip: { ...tooltip, trigger: "item", formatter: (p: { dataIndex: number }) => {
      const a = ranked[p.dataIndex];
      return `<b>${escapeHtml(a.name)}</b><br/>Score ${a.priority_score} (${a.priority_tier.toLowerCase()})<br/>Gap ${a.gap} of ${a.expected_people}`;
    } },
    xAxis: { ...baseAxis, type: "value", max: 100, splitNumber: 4 },
    yAxis: { ...baseAxis, type: "category", data: ranked.map((a) => a.name), axisLabel: { ...baseAxis.axisLabel, width: 150, overflow: "truncate" } },
    series: [{
      type: "bar", barWidth: 10, data: ranked.map((a) => ({ value: a.priority_score, itemStyle: { color: tierColor[a.priority_tier], borderRadius: [0, 4, 4, 0] } })),
      label: { show: true, position: "right", color: C.muted, fontSize: 11, formatter: "{c}" },
    }],
  }), [ranked]);
  return <EChart option={option} height={height ?? Math.max(220, ranked.length * 26)} label="Locations ranked by prototype priority score" />;
}

/** Expected people split into "has a blanket" and "gap" per site. */
export function GapBars({ items }: { items: Assessment[] }) {
  const rows = useMemo(() => items.filter((a) => a.expected_people !== null && a.kind !== "depot")
    .sort((a, b) => (b.gap ?? 0) - (a.gap ?? 0)), [items]);
  const option = useMemo(() => ({
    grid: { left: 4, right: 16, top: 28, bottom: 4, containLabel: true },
    legend: { top: 0, left: 0, textStyle: { color: C.muted, fontSize: 11 }, itemWidth: 10, itemHeight: 10, icon: "roundRect" },
    tooltip: { ...tooltip, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(255,255,255,0.03)" } } },
    xAxis: { ...baseAxis, type: "value" },
    yAxis: { ...baseAxis, type: "category", inverse: true, data: rows.map((a) => a.name), axisLabel: { ...baseAxis.axisLabel, width: 150, overflow: "truncate" } },
    series: [
      { name: "Has a blanket", type: "bar", stack: "p", barWidth: 10, data: rows.map((a) => (a.expected_people ?? 0) - (a.gap ?? 0)),
        itemStyle: { color: C.lineStrong, borderColor: C.graphite, borderWidth: 1 } },
      { name: "Without a blanket", type: "bar", stack: "p", barWidth: 10, data: rows.map((a) => a.gap ?? 0),
        itemStyle: { color: C.amber, borderRadius: [0, 4, 4, 0], borderColor: C.graphite, borderWidth: 1 } },
    ],
  }), [rows]);
  return <EChart option={option} height={Math.max(240, rows.length * 24 + 40)} label="Expected people per site split by whether they have a blanket" />;
}

const METRICS: { key: keyof Metrics; label: string; better: "high" | "low"; unit?: string }[] = [
  { key: "severity_weighted_coverage_pct", label: "Severity-weighted coverage", better: "high", unit: "%" },
  { key: "min_coverage_pct", label: "Worst-site coverage", better: "high", unit: "%" },
  { key: "people_covered", label: "People covered", better: "high" },
  { key: "shortage_locations", label: "Sites still short", better: "low" },
  { key: "blanket_km", label: "Blanket-km moved", better: "low" },
];

/** Small multiples: one bar chart per metric, three strategies each (single axis per chart). */
export function StrategyMultiples({ metrics }: { metrics: Metrics[] }) {
  return (
    <div className="grid gap-x-6 gap-y-5 sm:grid-cols-2 xl:grid-cols-3">
      {METRICS.map((m) => {
        const vals = metrics.map((s) => s[m.key] as number);
        const best = m.better === "high" ? Math.max(...vals) : Math.min(...vals);
        return (
          <figure key={m.key}>
            <figcaption className="mb-2 flex items-baseline justify-between text-xs">
              <span className="text-fg-muted">{m.label}</span>
              <span className="text-fg-faint">{m.better === "high" ? "higher is better" : "lower is better"}</span>
            </figcaption>
            <ul className="space-y-1.5">
              {metrics.map((s) => {
                const v = s[m.key] as number;
                const max = Math.max(...vals, 1);
                return (
                  <li key={s.strategy} className="grid grid-cols-[96px_1fr_64px] items-center gap-2 text-xs">
                    <span className="truncate text-fg-muted">{s.strategy === "optimised" ? "WarmthGrid" : s.label}</span>
                    <span className="h-2.5 rounded-r-[4px] bg-graphite-2">
                      <span className="block h-full rounded-r-[4px] transition-[width] duration-500 ease-out" style={{ width: `${(v / max) * 100}%`, background: strategyColor[s.strategy] }} />
                    </span>
                    <span className={`num text-right ${v === best ? "font-semibold text-fg" : "text-fg-muted"}`}>
                      {v.toLocaleString("en-IN", { maximumFractionDigits: 1 })}{m.unit ?? ""}
                    </span>
                  </li>
                );
              })}
            </ul>
          </figure>
        );
      })}
    </div>
  );
}

/** Per-site coverage after each strategy (dot plot). */
export function CoverageDots({ rows }: { rows: { name: string; nearest: number; proportional: number; optimised: number }[] }) {
  const option = useMemo(() => ({
    grid: { left: 4, right: 16, top: 28, bottom: 24, containLabel: true },
    legend: { top: 0, left: 0, textStyle: { color: C.muted, fontSize: 11 }, itemWidth: 10, itemHeight: 10 },
    tooltip: { ...tooltip, trigger: "axis", axisPointer: { type: "shadow", shadowStyle: { color: "rgba(255,255,255,0.03)" } },
      valueFormatter: (v: number) => `${v}%` },
    xAxis: { ...baseAxis, type: "value", max: 100, axisLabel: { ...baseAxis.axisLabel, formatter: "{value}%" } },
    yAxis: { ...baseAxis, type: "category", inverse: true, data: rows.map((r) => r.name), axisLabel: { ...baseAxis.axisLabel, width: 150, overflow: "truncate" }, splitLine: { show: true, lineStyle: { color: C.line } } },
    series: (["nearest", "proportional", "optimised"] as const).map((k) => ({
      name: k === "nearest" ? "Nearest-source" : k === "proportional" ? "Proportional" : "WarmthGrid",
      type: "scatter", symbolSize: k === "optimised" ? 10 : 8, symbol: k === "nearest" ? "diamond" : k === "proportional" ? "triangle" : "circle",
      data: rows.map((r) => r[k]), itemStyle: { color: strategyColor[k], borderColor: C.graphite, borderWidth: 2 }, z: k === "optimised" ? 3 : 2,
    })),
  }), [rows]);
  return <EChart option={option} height={Math.max(260, rows.length * 24 + 56)} label="Coverage per site under each strategy" />;
}
