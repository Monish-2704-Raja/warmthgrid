"use client";

import { useEffect, useMemo, useState } from "react";
import { OpsMap } from "@/components/map/OpsMap";
import { SiteDetail } from "@/components/ops";
import { Badge, ErrorState, Loading, PageHeader, Panel, cx } from "@/components/ui/primitives";
import { useResource } from "@/lib/api";
import { kindLabel, tierTone } from "@/lib/format";
import type { Assessment, Kind, Run } from "@/lib/types";

const FILTERS: { id: "all" | Kind; label: string }[] = [
  { id: "all", label: "All" }, { id: "street", label: "Street sites" }, { id: "shelter", label: "Shelters" }, { id: "depot", label: "Collection points" },
];

export default function MapPage() {
  const { data, error, reload } = useResource<{ items: Assessment[] }>("/v1/assessments");
  const runs = useResource<{ id: string }[]>("/v1/optimizations?limit=1");
  const latest = useResource<Run>(runs.data?.[0] ? `/v1/optimizations/${runs.data[0].id}` : null);
  const [filter, setFilter] = useState<"all" | Kind>("all");
  const [routes, setRoutes] = useState(true);
  const [sel, setSel] = useState<string | null>(null);
  // deep link from messages: /map?location=T1
  useEffect(() => {
    const id = new URLSearchParams(window.location.search).get("location");
    if (id && /^[A-Za-z0-9_-]{1,64}$/.test(id)) setSel(id);
  }, []);

  const items = useMemo(() => (data?.items ?? []).filter((a) => filter === "all" || a.kind === filter), [data, filter]);
  const sorted = useMemo(() => [...items].sort((a, b) => (b.priority_score ?? -1) - (a.priority_score ?? -1)), [items]);
  const selected = data?.items.find((a) => a.location_id === sel);
  const unplaced = (data?.items ?? []).filter((a) => a.lat === null).length;

  if (error) return <ErrorState error={error} retry={reload} />;
  return (
    <>
      <PageHeader title="Vulnerability map" lede="Every placed location, coloured by priority and sized by the number of people without blankets." />
      {unplaced > 0 && (
        <p className="mb-3 text-xs text-fg-muted">
          <span className="num text-fg">{unplaced}</span> of <span className="num">{data?.items.length}</span> sites are not on the map yet. They are in the list; a coordinator can place each one from its detail panel.
        </p>
      )}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div role="radiogroup" aria-label="Location type" className="flex rounded-md border border-line bg-graphite p-0.5">
          {FILTERS.map((f) => (
            <button key={f.id} role="radio" aria-checked={filter === f.id} onClick={() => setFilter(f.id)}
              className={cx("h-8 rounded-[5px] px-3 text-xs transition-colors", filter === f.id ? "bg-graphite-2 text-fg" : "text-fg-muted hover:text-fg")}>
              {f.label}
            </button>
          ))}
        </div>
        <label className="ml-auto flex items-center gap-2 text-xs text-fg-muted">
          <input type="checkbox" checked={routes} onChange={(e) => setRoutes(e.target.checked)} className="size-4 accent-emerald" disabled={!latest.data} />
          Show latest allocation routes {latest.data ? `(${latest.data.optimised.lines.length})` : "(run the optimiser first)"}
        </label>
      </div>
      {!data ? <Loading rows={8} /> : (
        <div className="grid gap-4 xl:grid-cols-[1fr_360px]">
          <OpsMap items={items} lines={routes && latest.data ? latest.data.optimised.lines : []} selected={sel} onSelect={setSel} height="min(70vh, 680px)" />
          <Panel title={selected ? "Site detail" : `${sorted.length} locations`} bodyClassName="max-h-[min(70vh,680px)] overflow-y-auto p-2">
            {selected ? <div className="p-2"><SiteDetail a={selected} onClose={() => setSel(null)} /></div> : (
              <ul>
                {sorted.map((a) => (
                  <li key={a.location_id}>
                    <button onClick={() => setSel(a.location_id)} className="flex w-full items-center gap-3 rounded-md px-2 py-2 text-left hover:bg-graphite-2">
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm">{a.name}</span>
                        <span className="block text-xs text-fg-muted">{kindLabel[a.kind]}{a.kind === "depot" ? `, ${a.surplus} spare` : a.gap === null ? ", gap unknown" : `, gap ${a.gap}`}</span>
                      </span>
                      {a.priority_tier !== "N/A" ? <Badge tone={tierTone[a.priority_tier]}>{a.priority_tier.toLowerCase()}</Badge>
                        : a.kind === "depot" ? <Badge tone={a.supply_eligible ? "ok" : "muted"}>{a.supply_eligible ? "source" : "blocked"}</Badge>
                        : <Badge>{a.lat === null ? "not placed" : "unknown"}</Badge>}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
      )}
    </>
  );
}
