"use client";

import { DataNote } from "@/components/mode";
import { BadgeCheck } from "lucide-react";
import { ExplainPanel, FieldReportButton } from "@/components/ops";
import { AlertsPanel, CloudPanel, OpsPanel, SourcesPanel } from "@/components/sources";
import { Button, ErrorState, InlineError, Loading, PageHeader, Panel, ProvTag, cx } from "@/components/ui/primitives";
import { api, useMutation, useResource, useRole } from "@/lib/api";
import { ago, hoursLabel, kindLabel } from "@/lib/format";
import type { Assessment, DataQuality, Observation, Provenance } from "@/lib/types";

const ORDER: Provenance[] = ["VERIFIED", "ESTIMATED", "STALE", "UNKNOWN"];
const BAR: Record<Provenance, string> = { VERIFIED: "bg-emerald", ESTIMATED: "bg-sky", STALE: "bg-amber", UNKNOWN: "bg-red" };

function Mix({ label, counts }: { label: string; counts: Partial<Record<Provenance, number>> }) {
  const total = ORDER.reduce((s, p) => s + (counts[p] ?? 0), 0) || 1;
  return (
    <figure>
      <figcaption className="mb-2 text-xs text-fg-muted">{label}</figcaption>
      <div className="flex h-3 gap-0.5 overflow-hidden rounded-[4px]" role="img" aria-label={`${label}: ${ORDER.map((p) => `${counts[p] ?? 0} ${p.toLowerCase()}`).join(", ")}`}>
        {ORDER.map((p) => (counts[p] ?? 0) > 0 && <span key={p} className={BAR[p]} style={{ width: `${((counts[p] ?? 0) / total) * 100}%` }} />)}
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-fg-muted">
        {ORDER.map((p) => <li key={p} className="flex items-center gap-1"><i className={cx("size-2 rounded-sm", BAR[p])} />{p.toLowerCase()} <span className="num text-fg">{counts[p] ?? 0}</span></li>)}
      </ul>
    </figure>
  );
}

function VerifyButton({ obs }: { obs: Observation }) {
  const role = useRole();
  const m = useMutation(() => api(`/v1/observations/${obs.id}/verify`, { method: "POST" }));
  return (
    <div className="text-right">
      <Button size="sm" onClick={() => m.run()} pending={m.pending} disabled={role !== "coordinator" && role !== "admin"} title="Coordinator only"><BadgeCheck aria-hidden className="size-3.5" />Verify</Button>
      <InlineError error={m.error} />
    </div>
  );
}

export default function DataQualityPage() {
  const { data, error, reload } = useResource<DataQuality>("/v1/data-quality");
  const as = useResource<{ items: Assessment[] }>("/v1/assessments");
  const role = useRole();
  if (error) return <ErrorState error={error} retry={reload} />;
  return (
    <>
      <PageHeader title="Data quality" lede={data ? `Verified means a coordinator-checked record under ${data.thresholds.fresh_hours} h old. Records over ${data.thresholds.stale_hours} h are stale. Unknown values are flagged, never counted as zero.` : undefined}
        actions={as.data && <FieldReportButton sites={as.data.items} />} />
      {!data ? <Loading rows={6} /> : (
        <div className="space-y-4">
          <div className="grid gap-4 lg:grid-cols-3">
            <Panel title="Provenance mix" className="lg:col-span-2">
              <div className="grid gap-6 sm:grid-cols-2">
                <Mix label="Headcounts" counts={data.provenance_counts.headcount} />
                <Mix label="Blanket counts" counts={data.provenance_counts.stock} />
              </div>
            </Panel>
            <Panel title="Overall confidence">
              <p className="num text-4xl font-semibold tracking-tight">{data.mean_confidence !== null ? Math.round(data.mean_confidence * 100) : "—"}<span className="text-xl text-fg-muted">%</span></p>
              <p className="mt-1 text-xs text-fg-muted">Mean of per-site confidence (verified 100, estimated 70, stale 45, unknown 20)</p>
              <p className="mt-3 text-xs">{data.weather.last_error ? <span className="text-amber">Weather feed degraded: {data.weather.last_error}</span> : <span className="text-emerald-strong">Weather feed healthy</span>}</p>
            </Panel>
          </div>

          <SourcesPanel />
          <AlertsPanel />
          {(role === "coordinator" || role === "admin") && <CloudPanel />}
          {(role === "coordinator" || role === "admin") && <OpsPanel />}

          <Panel title={`Field reports awaiting verification (${data.unverified_reports.length})`} bodyClassName="p-0">
            {data.unverified_reports.length === 0 ? <p className="p-4 text-sm text-fg-muted">All field reports are verified.</p> : (
              <ul>
                {data.unverified_reports.map((o) => (
                  <li key={o.id} className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-2.5 last:border-0">
                    <div className="min-w-0 flex-1 text-sm">
                      <p>{as.data?.items.find((a) => a.location_id === o.location_id)?.name ?? o.location_id}: <span className="num">{o.headcount}</span> people{o.blankets_observed !== null ? <>, <span className="num">{o.blankets_observed}</span> blankets</> : null}</p>
                      <p className="text-xs text-fg-muted">{o.id} from {o.reporter}, {ago(o.observed_at)}{o.simulated ? " (simulated)" : ""}{o.notes ? `. ${o.notes}` : ""}</p>
                    </div>
                    <VerifyButton obs={o} />
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title="Sites by confidence" description="Lowest confidence first" bodyClassName="overflow-x-auto p-0">
            <table className="w-full min-w-[720px] text-sm">
              <caption className="sr-only">Per-site data provenance and warnings</caption>
              <thead className="text-left text-xs text-fg-muted"><tr className="border-b border-line"><th className="px-4 py-2 font-normal">Site</th><th className="px-3 py-2 font-normal">Headcount</th><th className="px-3 py-2 font-normal">Blankets</th><th className="px-3 py-2 text-right font-normal">Confidence</th><th className="px-4 py-2 font-normal">Warnings</th></tr></thead>
              <tbody>
                {data.locations.map((l) => (
                  <tr key={l.location_id} className="border-b border-line align-top last:border-0">
                    <td className="px-4 py-2.5"><span className="block">{l.name}</span><span className="text-xs text-fg-muted">{kindLabel[l.kind]}</span></td>
                    <td className="px-3 py-2.5"><ProvTag p={l.headcount.provenance} /><span className="block pt-1 text-2xs text-fg-faint">{hoursLabel(l.headcount.age_hours)}</span></td>
                    <td className="px-3 py-2.5"><ProvTag p={l.stock.provenance} /><span className="block pt-1 text-2xs text-fg-faint">{hoursLabel(l.stock.age_hours)}</span></td>
                    <td className="num px-3 py-2.5 text-right">{Math.round(l.confidence * 100)}%</td>
                    <td className="px-4 py-2.5 text-xs text-fg-muted">{l.warnings.length ? <ul className="space-y-0.5">{l.warnings.map((w) => <li key={w}>{w}</li>)}</ul> : "None"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Panel>
          <div className="grid gap-4 lg:grid-cols-2">
            <ExplainPanel topic="data_quality" title="What to verify first" />
            <DataNote />
          </div>
        </div>
      )}
    </>
  );
}
