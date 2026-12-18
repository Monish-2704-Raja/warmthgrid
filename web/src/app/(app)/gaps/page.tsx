"use client";

import { DataNote } from "@/components/mode";
import { ArrowDownUp } from "lucide-react";
import { useMemo, useState } from "react";
import { GapBars, PriorityBars } from "@/components/charts/charts";
import { ExplainPanel, FieldReportButton, SiteDetail } from "@/components/ops";
import { RequirementsPanel, SiteStatesPanel } from "@/components/resources";
import { Badge, ErrorState, Loading, PageHeader, Panel, ProvTag, cx } from "@/components/ui/primitives";
import { useResource } from "@/lib/api";
import { fmt, hoursLabel, kindLabel, tierTone } from "@/lib/format";
import type { Assessment } from "@/lib/types";

type SortKey = "priority" | "gap" | "confidence";

export default function GapsPage() {
  const { data, error, reload } = useResource<{ items: Assessment[]; tonight_min_c: number; weather_severity: string }>("/v1/assessments");
  const [sort, setSort] = useState<SortKey>("priority");
  const [sel, setSel] = useState<string | null>(null);
  const sites = useMemo(() => (data?.items ?? []).filter((a) => a.kind !== "depot"), [data]);
  const rows = useMemo(() => [...sites].sort((a, b) =>
    sort === "gap" ? (b.gap ?? -1) - (a.gap ?? -1) : sort === "confidence" ? a.confidence - b.confidence : (b.priority_score ?? -1) - (a.priority_score ?? -1)), [sites, sort]);
  const selected = sites.find((a) => a.location_id === sel);

  if (error) return <ErrorState error={error} retry={reload} />;
  return (
    <>
      <PageHeader title="Warmth gap radar"
        lede={<>Expected people = latest headcount + cold-night allowance (set in Settings). Gap = expected people − blankets on site, never below zero.</>}
        actions={data && <FieldReportButton sites={data.items} defaultSite={sel ?? undefined} />} />
      {!data ? <Loading rows={8} /> : (
        <div className="space-y-4">
          <div className="grid gap-4 xl:grid-cols-[1fr_360px]">
            <RequirementsPanel />
            <SiteStatesPanel />
          </div>
          <div className="grid gap-4 xl:grid-cols-2">
            <Panel title="People without blankets" description="Grey: expected people with a blanket. Amber: the gap.">
              <GapBars items={sites} />
            </Panel>
            <Panel title="Priority ranking" description="Prototype index, 0 to 100. Not a medical risk assessment.">
              <PriorityBars items={sites} />
            </Panel>
          </div>

          <div className="grid gap-4 xl:grid-cols-[1fr_380px]">
            <Panel title="All sites" bodyClassName="overflow-x-auto p-0"
              action={
                <label className="flex items-center gap-1.5 text-xs text-fg-muted">
                  <ArrowDownUp aria-hidden className="size-3.5" />
                  <span className="sr-only">Sort by</span>
                  <select value={sort} onChange={(e) => setSort(e.target.value as SortKey)} className="h-7 rounded-md border border-line-strong bg-ink px-2 text-xs text-fg">
                    <option value="priority">Priority</option><option value="gap">Largest gap</option><option value="confidence">Lowest confidence</option>
                  </select>
                </label>
              }>
              <table className="w-full min-w-[720px] text-sm">
                <caption className="sr-only">Warmth gap per site with data provenance</caption>
                <thead className="text-left text-xs text-fg-muted">
                  <tr className="border-b border-line">
                    <th className="px-4 py-2 font-normal">Site</th><th className="px-3 py-2 font-normal">Headcount</th>
                    <th className="px-3 py-2 text-right font-normal">Expected</th><th className="px-3 py-2 font-normal">Blankets</th>
                    <th className="px-3 py-2 text-right font-normal">Gap</th><th className="px-4 py-2 font-normal">Priority</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((a) => (
                    <tr key={a.location_id} aria-selected={sel === a.location_id} className={cx("border-b border-line last:border-0", sel === a.location_id && "bg-graphite-2")}>
                      <td className="px-4 py-2">
                        <button onClick={() => setSel(a.location_id)} className="text-left hover:text-emerald-strong">
                          <span className="block">{a.name}</span><span className="block text-xs text-fg-muted">{kindLabel[a.kind]}</span>
                        </button>
                      </td>
                      <td className="px-3 py-2"><span className="num mr-2">{fmt(a.headcount.value)}</span><ProvTag p={a.headcount.provenance} title={hoursLabel(a.headcount.age_hours)} /></td>
                      <td className="num px-3 py-2 text-right">{fmt(a.expected_people)}{a.scenario_adjustment ? <span className="block text-2xs text-fg-faint">+{a.scenario_adjustment} adj.</span> : null}</td>
                      <td className="px-3 py-2"><span className="num mr-2">{fmt(a.stock.value)}</span><ProvTag p={a.stock.provenance} /></td>
                      <td className={cx("num px-3 py-2 text-right font-medium", a.gap === null ? "text-fg-faint" : a.gap > 0 ? "text-amber" : "text-emerald-strong")}>{a.gap === null ? "unknown" : a.gap}</td>
                      <td className="px-4 py-2">{a.priority_score === null ? <Badge>n/a</Badge> : <span className="flex items-center gap-2"><span className="num w-6 text-right">{a.priority_score.toFixed(0)}</span><Badge tone={tierTone[a.priority_tier]}>{a.priority_tier.toLowerCase()}</Badge></span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Panel>
            <div className="space-y-4">
              <Panel title="Site detail">
                {selected ? <SiteDetail a={selected} onClose={() => setSel(null)} /> : <p className="text-sm text-fg-muted">Select a site in the table to see how its gap and priority were calculated.</p>}
              </Panel>
              <DataNote />
            </div>
          </div>
          <ExplainPanel topic="priorities" locationId={sel ?? undefined} title={selected ? `Why ${selected.name} scores ${selected.priority_score ?? "n/a"}` : "How priorities are set"} />
        </div>
      )}
    </>
  );
}
