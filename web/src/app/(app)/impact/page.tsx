"use client";

import { DataNote } from "@/components/mode";
import Link from "next/link";
import { useMemo } from "react";
import { CoverageDots, StrategyMultiples } from "@/components/charts/charts";
import { ExplainPanel } from "@/components/ops";
import { EmptyState, ErrorState, Loading, PageHeader, Panel, cx } from "@/components/ui/primitives";
import { useResource } from "@/lib/api";
import { ago, strategyColor } from "@/lib/format";
import type { Assessment, Line, Metrics, Run } from "@/lib/types";

const ROWS: { key: keyof Metrics; label: string; better: "high" | "low"; unit?: string; digits?: number }[] = [
  { key: "people_covered", label: "People covered", better: "high" },
  { key: "people_uncovered", label: "People left without blankets", better: "low" },
  { key: "shortage_locations", label: "Sites still short", better: "low" },
  { key: "severity_weighted_coverage_pct", label: "Severity-weighted coverage", better: "high", unit: "%", digits: 1 },
  { key: "min_coverage_pct", label: "Worst-site coverage", better: "high", unit: "%", digits: 1 },
  { key: "fairness_jain", label: "Fairness (Jain index, 1 = equal)", better: "high", digits: 3 },
  { key: "utilisation_pct", label: "Spare stock used", better: "high", unit: "%", digits: 1 },
  { key: "blanket_km", label: "Blanket-km moved", better: "low", digits: 1 },
  { key: "route_km", label: "Route distance (km)", better: "low", digits: 1 },
  { key: "routes", label: "Routes", better: "low" },
];

function coverage(items: Assessment[], lines: Line[]) {
  const rec: Record<string, number> = {};
  lines.forEach((l) => (rec[l.destination_id] = (rec[l.destination_id] ?? 0) + l.quantity));
  return Object.fromEntries(items.map((a) => {
    const exp = a.expected_people ?? 0;
    const cov = Math.min(exp, exp - (a.gap ?? 0) + (rec[a.location_id] ?? 0));
    return [a.location_id, exp ? Math.round((cov / exp) * 1000) / 10 : 100];
  }));
}

export default function ImpactPage() {
  const runs = useResource<{ id: string }[]>("/v1/optimizations?limit=1");
  const id = runs.data?.[0]?.id;
  const run = useResource<Run>(id ? `/v1/optimizations/${id}` : null);
  const as = useResource<{ items: Assessment[] }>("/v1/assessments");
  const r = run.data;

  const metrics = useMemo(() => (r ? [r.baselines.nearest.metrics, r.baselines.proportional.metrics, r.optimised.metrics] : []), [r]);
  const dots = useMemo(() => {
    if (!r || !as.data) return [];
    const sites = as.data.items.filter((a) => a.expected_people && a.kind !== "depot" && a.gap !== null && (a.gap > 0 || r.formulation.destinations.some((d) => d.id === a.location_id)));
    const n = coverage(sites, r.baselines.nearest.lines), p = coverage(sites, r.baselines.proportional.lines), o = coverage(sites, r.optimised.lines);
    return sites.filter((a) => r.formulation.destinations.some((d) => d.id === a.location_id))
      .sort((a, b) => b.severity_weight - a.severity_weight)
      .map((a) => ({ name: a.name, nearest: n[a.location_id], proportional: p[a.location_id], optimised: o[a.location_id] }));
  }, [r, as.data]);

  if (runs.error) return <ErrorState error={runs.error} retry={runs.reload} />;
  return (
    <>
      <PageHeader title="Impact analysis" lede="The same inputs, solved three ways: the nearest-source habit, an even proportional split, and the WarmthGrid optimiser. Every number below is calculated, not assumed." />
      {runs.loading && !runs.data ? <Loading rows={6} /> : !id ? (
        <EmptyState title="Nothing to compare yet" action={<Link href="/optimiser" className="text-sm text-emerald-strong underline underline-offset-2">Run the optimiser</Link>}>
          The comparison appears after the first optimisation run.
        </EmptyState>
      ) : !r ? <Loading rows={6} /> : (
        <div className="space-y-4">
          <p className="text-xs text-fg-muted">Run {r.id}, scenario {r.scenario_id}, {ago(r.created_at)}. Input digest {r.inputs_digest}: all three strategies used identical supply, demand and distances.</p>
          <Panel title="Head to head" description="Each bar chart has its own scale. The best value in each metric is bold.">
            <div className="mb-4 flex flex-wrap gap-4 text-xs text-fg-muted">
              {metrics.map((m) => <span key={m.strategy} className="flex items-center gap-1.5"><i className="size-2.5 rounded-sm" style={{ background: strategyColor[m.strategy] }} />{m.label}</span>)}
            </div>
            <StrategyMultiples metrics={metrics} />
          </Panel>

          <div className="grid gap-4 xl:grid-cols-[1fr_1fr]">
            <Panel title="All metrics" bodyClassName="overflow-x-auto p-0">
              <table className="w-full min-w-[520px] text-sm">
                <caption className="sr-only">Strategy comparison metrics</caption>
                <thead className="text-left text-xs text-fg-muted"><tr className="border-b border-line"><th className="px-4 py-2 font-normal">Metric</th>{metrics.map((m) => <th key={m.strategy} className="px-3 py-2 text-right font-normal">{m.strategy === "optimised" ? "WarmthGrid" : m.label}</th>)}</tr></thead>
                <tbody>
                  {ROWS.map((row) => {
                    const vals = metrics.map((m) => m[row.key] as number);
                    const best = row.better === "high" ? Math.max(...vals) : Math.min(...vals);
                    return (
                      <tr key={row.key} className="border-b border-line last:border-0">
                        <th scope="row" className="px-4 py-2 text-left font-normal text-fg-muted">{row.label}</th>
                        {vals.map((v, i) => <td key={i} className={cx("num px-3 py-2 text-right", v === best ? "font-semibold text-fg" : "text-fg-muted")}>{v.toLocaleString("en-IN", { maximumFractionDigits: row.digits ?? 0 })}{row.unit ?? ""}</td>)}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </Panel>
            <Panel title="Coverage at each site short of blankets" description="Sorted by severity weight, most vulnerable first">
              <CoverageDots rows={dots} />
            </Panel>
          </div>
          <ExplainPanel topic="comparison" runId={r.id} title="What the comparison shows" />
          <DataNote>Results describe the simulated pilot dataset. When supply exceeds need, all three strategies can reach full coverage; the differences then show up in distance and fairness.</DataNote>
        </div>
      )}
    </>
  );
}
