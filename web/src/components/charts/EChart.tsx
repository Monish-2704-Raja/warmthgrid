"use client";

import { useEffect, useRef, useState } from "react";
import type { EChartsCoreOption, ECharts } from "echarts/core";
import { useReducedMotion } from "motion/react";
import { C } from "@/lib/format";
import { cx } from "@/components/ui/primitives";
import { tint, useTheme } from "@/lib/theme";

// Tree-shaken ECharts, loaded once on the client.
let loader: Promise<typeof import("echarts/core")> | null = null;
function loadEcharts() {
  loader ??= (async () => {
    const core = await import("echarts/core");
    const [charts, comps, renderers] = await Promise.all([
      import("echarts/charts"), import("echarts/components"), import("echarts/renderers"),
    ]);
    core.use([
      charts.BarChart, charts.LineChart, charts.ScatterChart,
      comps.GridComponent, comps.TooltipComponent, comps.LegendComponent, comps.MarkLineComponent,
      comps.MarkAreaComponent, comps.AriaComponent, comps.DatasetComponent,
      renderers.CanvasRenderer,
    ]);
    return core;
  })();
  return loader;
}

export const baseAxis = {
  axisLine: { lineStyle: { color: C.line } },
  axisTick: { show: false },
  axisLabel: { color: C.muted, fontSize: 11, fontFamily: "var(--font-geist-sans)" },
  splitLine: { lineStyle: { color: C.line, type: "dashed" as const } },
};

export const tooltip = {
  backgroundColor: C.graphite2, borderColor: C.lineStrong, borderWidth: 1, padding: [8, 10],
  textStyle: { color: C.fg, fontSize: 12 }, extraCssText: "border-radius:8px;box-shadow:none;",
};

export function EChart({ option, height = 260, label, className }: { option: EChartsCoreOption; height?: number; label: string; className?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const chart = useRef<ECharts | null>(null);
  const [ready, setReady] = useState(false);
  const reduce = useReducedMotion();
  const theme = useTheme();

  useEffect(() => {
    let disposed = false;
    let ro: ResizeObserver | null = null;
    loadEcharts().then((ec) => {
      if (disposed || !ref.current) return;
      chart.current = ec.init(ref.current, undefined, { renderer: "canvas" });
      ro = new ResizeObserver(() => chart.current?.resize());
      ro.observe(ref.current);
      setReady(true);
    });
    return () => {
      disposed = true;
      ro?.disconnect();
      chart.current?.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    if (!ready || !chart.current) return;
    chart.current.setOption(
      tint({ animation: !reduce, animationDuration: 500, animationDurationUpdate: 400, aria: { enabled: true, label: { description: label } },
        textStyle: { fontFamily: "var(--font-geist-sans)" }, ...option }, theme),
      { notMerge: true, lazyUpdate: true },
    );
  }, [ready, option, reduce, label, theme]);

  return (
    <div className={cx("relative", className)} style={{ height }}>
      <div ref={ref} role="img" aria-label={label} className="absolute inset-0" />
      {!ready && <div aria-hidden className="absolute inset-0 animate-pulse rounded-md bg-graphite-2/60" />}
    </div>
  );
}
