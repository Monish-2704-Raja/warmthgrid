"use client";

import { DataNote } from "@/components/mode";
import Link from "next/link";
import { useState } from "react";
import { TempRibbon } from "@/components/charts/charts";
import { OpsMap } from "@/components/map/OpsMap";
import { ExplainPanel, SiteDetail } from "@/components/ops";
import { ResourceOverviewPanel } from "@/components/resources";
import { Badge, ErrorState, Loading, PageHeader, Panel, Stat, cx } from "@/components/ui/primitives";
import { useResource } from "@/lib/api";
import { fmt, severityTone, tierTone } from "@/lib/format";
import type { Assessment, Overview, Weather } from "@/lib/types";

const sevCopy = {
  NORMAL: "Tonight is within normal winter range.",
  COLD: "A cold night. Street sites need blankets before dark.",
  SEVERE: "Severe cold tonight. People outside shelters are at highest risk.",
};

export default function OverviewPage() {
  const ov = useResource<Overview>("/v1/overview");
  const wx = useResource<{ active: Weather }>("/v1/weather");
  const as = useResource<{ items: Assessment[] }>("/v1/assessments");
  const [sel, setSel] = useState<string | null>(null);

  if (ov.error) return <ErrorState error={ov.error} retry={ov.reload} />;
  const o = ov.data;
  const items = as.data?.items ?? [];
  const ranked = items.filter((a) => a.priority_score !== null).sort((a, b) => b.priority_score! - a.priority_score!);
  const selected = items.find((a) => a.location_id === sel);

  return (
    <>
      <PageHeader
        title="Tonight in Delhi"
        lede={o ? sevCopy[o.weather.severity] : "Loading tonight's picture…"}
        actions={<Link href="/optimiser" className="inline-flex h-9 items-center rounded-md bg-emerald px-3.5 text-sm font-medium text-on-accent transition-colors hover:bg-emerald-strong">Plan tonight&rsquo;s dispatch</Link>}
      />

      <div className="grid gap-4 xl:grid-cols-3">
        <Panel
          className="xl:col-span-2"
          title="Temperature, next 36 hours"
          description={wx.data ? `${wx.data.active.simulated ? "Simulated scenario curve" : "Open-Meteo forecast"} for ${wx.data.active.forecast_for}` : undefined}
          action={o && <div className="flex gap-1.5"><Badge tone={severityTone[o.weather.severity]}>{o.weather.severity.toLowerCase()}</Badge>{o.weather.imd_reference !== "NONE" && <Badge tone="crit">IMD {o.weather.imd_reference.replaceAll("_", " ").toLowerCase()} criterion met</Badge>}</div>}
        >
          {wx.data ? <TempRibbon hourly={wx.data.active.hourly} minC={wx.data.active.tonight_min_c} /> : <Loading rows={4} />}
        </Panel>

        <Panel title="Tonight's numbers">
          {o ? (
            <dl className="grid grid-cols-2 gap-x-4 gap-y-5">
              <Stat label="Tonight's minimum" value={o.weather.tonight_min_c} digits={1} unit="°C" tone={o.weather.severity === "SEVERE" ? "crit" : o.weather.severity === "COLD" ? "warn" : "ok"} hint={o.weather.label} />
              <Stat label="People expected" value={o.people_expected} hint={`${o.registered_locations.shelters + o.registered_locations.street} sites`} />
              <Stat label="Without blankets" value={o.people_without_blankets} tone={o.people_without_blankets ? "warn" : "ok"} hint={o.unknown_demand_sites ? `${o.unknown_demand_sites} sites unknown` : "all sites estimated"} />
              <Stat label="Dispatchable blankets" value={o.inventory.dispatchable_verified} tone="ok" hint={`${o.inventory.blocked_unverified} awaiting verification`} />
              <Stat label="Sites short" value={o.shortage_locations} tone={o.shortage_locations ? "warn" : "ok"} hint={`${o.critical_locations} critical`} />
              <Stat label="Awaiting approval" value={o.pending_approvals} hint={`${o.in_transit_lines} in transit`} />
              <Stat label="Deliveries confirmed" value={o.confirmed_deliveries} hint={`${fmt(o.blankets_delivered)} blankets`} />
              <Stat label="Registered locations" value={o.registered_locations.total} hint={`${o.registered_locations.depots} collection points`} />
            </dl>
          ) : <Loading rows={6} />}
        </Panel>
      </div>

      <div className="mt-4"><ResourceOverviewPanel /></div>

      <div className="mt-4 grid gap-4 xl:grid-cols-3">
        <Panel className="xl:col-span-2" title="Where the gaps are" description="Select a site for its score breakdown." bodyClassName="p-0 sm:p-4">
          {as.data ? <OpsMap items={items} selected={sel} onSelect={setSel} height={440} /> : <Loading rows={8} />}
        </Panel>
        <Panel title={selected ? "Site detail" : "Highest priority"} description={selected ? undefined : "Prototype score from cold exposure, gap, scale and data confidence"}>
          {selected ? <SiteDetail a={selected} onClose={() => setSel(null)} /> : (
            <ol className="-mx-2 space-y-0.5">
              {ranked.slice(0, 8).map((a) => (
                <li key={a.location_id}>
                  <button onClick={() => setSel(a.location_id)} className="flex w-full items-center gap-3 rounded-md px-2 py-2 text-left transition-colors hover:bg-graphite-2">
                    <span className="num w-8 text-right text-sm font-semibold">{a.priority_score?.toFixed(0)}</span>
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm">{a.name}</span>
                      <span className="block text-xs text-fg-muted">{a.gap === null ? "gap unknown" : `${a.gap} of ${a.expected_people} without blankets`}</span>
                    </span>
                    <Badge tone={tierTone[a.priority_tier]}>{a.priority_tier.toLowerCase()}</Badge>
                  </button>
                </li>
              ))}
            </ol>
          )}
        </Panel>
      </div>

      <div className={cx("mt-4 grid gap-4 lg:grid-cols-2")}>
        <ExplainPanel topic="priorities" title="Why these sites come first" />
        <div className="space-y-3">
          <DataNote>
            Shelter, street-site and inventory figures are a simulated Delhi pilot dataset, not verified field observations or DUSIB records. Weather is {o?.weather.simulated ? "a simulated scenario" : "the live Open-Meteo forecast"}.
          </DataNote>
        </div>
      </div>
    </>
  );
}
