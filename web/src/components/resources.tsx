"use client";

import { Cpu, Send } from "lucide-react";
import Link from "next/link";
import { Fragment, useMemo, useState, type ReactNode } from "react";
import { Badge, Button, EmptyState, ErrorState, InlineError, Loading, Panel, ProvTag, SimulatedNote, Stat, cx } from "@/components/ui/primitives";
import { api, useMutation, useResource, useRole } from "@/lib/api";
import { ago, clock, fmt, hoursLabel, kindLabel } from "@/lib/format";
import type {
  MultiRun, MultiStrategy, Plan, RequirementsView, ResourceOverview, ShortageState, StockMovement,
} from "@/lib/types";

export const RESOURCES: { id: string; name: string; cls: "REUSABLE" | "ISSUED" }[] = [
  { id: "blankets", name: "Blankets and quilts", cls: "REUSABLE" },
  { id: "mats", name: "Sleeping mats", cls: "REUSABLE" },
  { id: "jackets", name: "Jackets and coats", cls: "ISSUED" },
  { id: "thermals", name: "Sweaters and thermal wear", cls: "ISSUED" },
  { id: "socks", name: "Socks", cls: "ISSUED" },
  { id: "caps", name: "Winter caps", cls: "ISSUED" },
  { id: "gloves", name: "Gloves", cls: "ISSUED" },
  { id: "shawls", name: "Shawls and scarves", cls: "ISSUED" },
];
/** Keyboard-reachable horizontal scroll container for wide tables (axe: scrollable-region-focusable). */
export function ScrollRegion({ children, tall }: { children: ReactNode; tall?: boolean }) {
  // tall: long lists scroll inside the panel (header stays visible) instead of stretching the page
  return <div className={cx("overflow-x-auto focus-visible:outline-2 focus-visible:outline-emerald", tall && "max-h-[70vh] overflow-y-auto [&_thead]:sticky [&_thead]:top-0 [&_thead]:z-10 [&_thead]:bg-graphite")}
    tabIndex={0} role="region" aria-label="Scrollable table">{children}</div>;
}
export const resName = (id: string) => RESOURCES.find((r) => r.id === id)?.name ?? id;

const stateTone: Record<ShortageState, "ok" | "warn" | "crit" | "info" | "muted"> = {
  CRITICAL_SHORTAGE: "crit", MODERATE_SHORTAGE: "warn", ADEQUATE: "ok", SURPLUS: "info", UNKNOWN: "muted", STALE: "muted",
};
const stateLabel: Record<ShortageState, string> = {
  CRITICAL_SHORTAGE: "critical shortage", MODERATE_SHORTAGE: "moderate shortage", ADEQUATE: "adequate", SURPLUS: "surplus",
  UNKNOWN: "unknown", STALE: "stale",
};
export function StateBadge({ s }: { s: ShortageState }) {
  return <Badge tone={stateTone[s]}>{stateLabel[s]}</Badge>;
}

export function ResourcePicker({ value, onChange, includeAll = false, id = "resource-filter" }: {
  value: string; onChange: (v: string) => void; includeAll?: boolean; id?: string;
}) {
  return (
    <label htmlFor={id} className="flex items-center gap-1.5 text-xs text-fg-muted">
      Resource
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className="h-7 rounded-md border border-line-strong bg-ink px-2 text-xs text-fg">
        {includeAll && <option value="">All resources</option>}
        {RESOURCES.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
      </select>
    </label>
  );
}

/** Daily requirement, supply and state for one resource across every site, with low/base/high bands. */
export function RequirementsPanel() {
  const [res, setRes] = useState("blankets");
  const [open, setOpen] = useState<string | null>(null);
  const { data, error, reload } = useResource<RequirementsView>("/v1/resource-requirements");
  const rows = useMemo(() => (data?.requirements ?? []).filter((r) => r.resource_id === res && r.kind !== "depot")
    .sort((a, b) => (b.net_shortage ?? -1) - (a.net_shortage ?? -1)), [data, res]);
  const def = RESOURCES.find((r) => r.id === res)!;
  if (error) return <ErrorState error={error} retry={reload} />;
  return (
    <Panel title="Daily resource requirements" bodyClassName="p-0"
      description={`${def.cls === "REUSABLE" ? "Held at the site as a service level (not consumed nightly)." : `Issued and kept; items already issued in the last ${data?.settings.issue_window_days ?? 7} days are not counted again.`} ${data?.label ?? ""}.`}
      action={<ResourcePicker value={res} onChange={setRes} id="req-resource" />}>
      {!data ? <div className="p-4"><Loading rows={6} /></div> : (
        <>
          {data.simulated && <div className="px-4 pt-3"><SimulatedNote>Stock, headcounts and issues are from the pilot dataset.</SimulatedNote></div>}
          <ScrollRegion><table className="mt-2 w-full min-w-[860px] text-sm">
            <caption className="sr-only">{def.name}: requirement, projected supply and shortage per site for {data.planning_date}</caption>
            <thead className="text-left text-xs text-fg-muted">
              <tr className="border-b border-line">
                <th className="px-4 py-2 font-normal">Site</th>
                <th className="px-3 py-2 text-right font-normal">{def.cls === "REUSABLE" ? "Target stock" : "Still to issue"}</th>
                <th className="px-3 py-2 font-normal">Usable stock</th>
                <th className="px-3 py-2 text-right font-normal">Incoming</th>
                <th className="px-3 py-2 text-right font-normal">Shortage (low / base / high)</th>
                <th className="px-4 py-2 font-normal">State</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((q) => (
                <Fragment key={q.location_id}>
                  <tr className="border-b border-line">
                    <td className="px-4 py-2">
                      <button onClick={() => setOpen(open === q.location_id ? null : q.location_id)} aria-expanded={open === q.location_id}
                        className="text-left hover:text-emerald-strong">
                        <span className="block">{q.location_name}</span>
                        <span className="block text-xs text-fg-muted">{kindLabel[q.kind]}{q.expected_people !== null ? `, ${q.expected_people} expected` : ""}</span>
                      </button>
                    </td>
                    <td className="num px-3 py-2 text-right">{fmt(q.remaining_requirement)}</td>
                    <td className="px-3 py-2"><span className="num mr-2">{fmt(q.usable)}</span><ProvTag p={q.stock_provenance} title={hoursLabel(q.stock_age_hours)} />
                      {q.quarantined > 0 && <span className="block text-2xs text-fg-faint">{q.quarantined} damaged excluded</span>}</td>
                    <td className="num px-3 py-2 text-right">{q.incoming_confirmed + q.in_transit_inbound || "—"}</td>
                    <td className={cx("num px-3 py-2 text-right", q.net_shortage ? "text-amber" : "text-fg-muted")}>
                      {q.net_shortage === null ? "unknown" : `${fmt(q.low)} / ${q.net_shortage} / ${fmt(q.high)}`}</td>
                    <td className="px-4 py-2"><StateBadge s={q.state} /></td>
                  </tr>
                  {open === q.location_id && (
                    <tr className="border-b border-line bg-graphite-2/50">
                      <td colSpan={6} className="px-4 py-3 text-xs leading-5 text-fg-muted">{q.explanation}</td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table></ScrollRegion>
          {!rows.length && <p className="p-4 text-sm text-fg-muted">No sites in this data mode.</p>}
        </>
      )}
    </Panel>
  );
}

/** Per-site state: the worst essential resource decides, so surplus of one item never hides a critical gap. */
export function SiteStatesPanel() {
  const { data } = useResource<RequirementsView>("/v1/resource-requirements");
  if (!data) return null;
  return (
    <Panel title="Sites by worst resource" description="A site is only adequate when every essential resource is.">
      <ul className="space-y-2 text-sm">
        {data.sites.filter((s) => s.kind !== "depot").map((s) => (
          <li key={s.location_id} className="flex items-start justify-between gap-3">
            <span><span className="block">{s.location_name}</span><span className="block text-xs text-fg-muted">{s.explanation}</span></span>
            <StateBadge s={s.state} />
          </li>
        ))}
      </ul>
    </Panel>
  );
}

export function ResourceOverviewPanel() {
  const { data, error, reload } = useResource<ResourceOverview>("/v1/resource-overview");
  if (error) return <ErrorState error={error} retry={reload} />;
  return (
    <Panel title="Resources tonight" bodyClassName="p-0"
      description="Per resource, never blended: usable stock, today's requirement, shortages and what is moving."
      action={data ? <span className="text-xs text-fg-muted">{data.discrepancies} delivery discrepanc{data.discrepancies === 1 ? "y" : "ies"}</span> : undefined}>
      {!data ? <div className="p-4"><Loading rows={8} /></div> : (
        <ScrollRegion><table className="w-full min-w-[860px] text-sm">
          <caption className="sr-only">Resource-wise stock, requirement, shortage, surplus and dispatch quantities</caption>
          <thead className="text-left text-xs text-fg-muted">
            <tr className="border-b border-line">
              <th className="px-4 py-2 font-normal">Resource</th><th className="px-3 py-2 text-right font-normal">Usable</th>
              <th className="px-3 py-2 text-right font-normal">Requirement</th><th className="px-3 py-2 text-right font-normal">Shortage</th>
              <th className="px-3 py-2 text-right font-normal">Movable surplus</th><th className="px-3 py-2 text-right font-normal">Critical sites</th>
              <th className="px-3 py-2 text-right font-normal">Unknown / stale</th>
              <th className="px-4 py-2 text-right font-normal">Pending · approved · in transit · received</th>
            </tr>
          </thead>
          <tbody>
            {data.resources.map((r) => (
              <tr key={r.resource_id} className="border-b border-line last:border-0">
                <td className="px-4 py-2">{r.name}<span className="block text-2xs text-fg-faint">{r.class.toLowerCase()}</span></td>
                <td className="num px-3 py-2 text-right">{fmt(r.usable_stock)}</td>
                <td className="num px-3 py-2 text-right">{fmt(r.requirement)}</td>
                <td className={cx("num px-3 py-2 text-right", r.net_shortage ? "text-amber" : "text-fg-muted")}>{fmt(r.net_shortage)}</td>
                <td className="num px-3 py-2 text-right">{fmt(r.eligible_surplus)}{r.blocked_surplus ? <span className="block text-2xs text-fg-faint">+{r.blocked_surplus} blocked</span> : null}</td>
                <td className={cx("num px-3 py-2 text-right", r.critical_sites ? "text-red" : "text-fg-muted")}>{r.critical_sites}</td>
                <td className="num px-3 py-2 text-right text-fg-muted">{r.unknown_or_stale_sites}</td>
                <td className="num px-4 py-2 text-right text-fg-muted">{r.pending} · {r.approved} · {r.in_transit} · {r.received}{r.damaged ? ` (+${r.damaged} damaged)` : ""}</td>
              </tr>
            ))}
          </tbody>
        </table></ScrollRegion>
      )}
    </Panel>
  );
}

function StrategyTable({ run }: { run: MultiRun }) {
  const strategies: MultiStrategy[] = [run.baselines.nearest, run.baselines.proportional, run.optimised];
  return (
    <ScrollRegion><table className="w-full min-w-[900px] text-sm">
      <caption className="sr-only">Nearest-source, proportional and optimised allocation compared per resource on identical inputs</caption>
      <thead className="text-left text-xs text-fg-muted">
        <tr className="border-b border-line">
          <th className="px-4 py-2 font-normal">Resource</th><th className="px-3 py-2 text-right font-normal">Shortage</th>
          <th className="px-3 py-2 text-right font-normal">Movable</th>
          {strategies.map((s) => <th key={s.strategy} className="px-3 py-2 text-right font-normal">{s.label}<span className="block text-2xs">covered · unmet · item-km · Jain · critical left</span></th>)}
        </tr>
      </thead>
      <tbody>
        {run.optimised.by_resource.map((m, i) => (
          <tr key={m.resource_id} className="border-b border-line last:border-0">
            <td className="px-4 py-2">{resName(m.resource_id)}</td>
            <td className="num px-3 py-2 text-right">{m.demand}</td>
            <td className="num px-3 py-2 text-right">{m.supply}</td>
            {strategies.map((s) => {
              const x = s.by_resource[i];
              return (
                <td key={s.strategy} className="num px-3 py-2 text-right">
                  {x.coverage_pct}% · {x.unmet} · {fmt(x.item_km)} · {x.fairness_jain.toFixed(2)} · <span className={x.critical_sites_unresolved ? "text-red" : undefined}>{x.critical_sites_unresolved}</span>
                </td>
              );
            })}
          </tr>
        ))}
        <tr className="text-xs text-fg-muted">
          <td className="px-4 py-2" colSpan={3}>Total load-km · routes</td>
          {strategies.map((s) => <td key={s.strategy} className="num px-3 py-2 text-right">{fmt(s.load_km)} · {s.routes}</td>)}
        </tr>
      </tbody>
    </table></ScrollRegion>
  );
}

export function MultiOptimiserPanel() {
  const role = useRole();
  const canRun = role === "coordinator" || role === "admin";
  const runs = useResource<{ id: string }[]>("/v1/optimizations/multi?limit=1");
  const [runId, setRunId] = useState<string | null>(null);
  const [level, setLevel] = useState<"low" | "base" | "high">("base");
  const [plan, setPlan] = useState<Plan | null>(null);
  const [filter, setFilter] = useState("");
  const activeId = runId ?? runs.data?.[0]?.id ?? null;
  const run = useResource<MultiRun>(activeId ? `/v1/optimizations/multi/${activeId}` : null);
  const solve = useMutation(async () => {
    const { data } = await api<MultiRun>("/v1/optimizations/multi", { method: "POST", body: { demand_level: level } });
    setRunId(data.id);
    setPlan(null);
    return data;
  });
  const propose = useMutation(async (id: string) => {
    const { data } = await api<Plan>("/v1/dispatches/multi", { method: "POST", body: { run_id: id } });
    setPlan(data);
    return data;
  });
  const r = run.data;
  const lines = (r?.optimised.lines ?? []).filter((l) => !filter || l.resource_id === filter);
  return (
    <section aria-labelledby="multi-h" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="multi-h" className="text-base font-semibold">Multi-resource allocation</h2>
          <p className="max-w-3xl text-sm text-fg-muted">One MILP over x[source, destination, resource] for all eight resources. Resources never substitute for each other; vehicle and source capacity are in load units (1 = one folded blanket). The solver decides quantities; no language model does.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor="multi-level" className="text-xs text-fg-muted">Demand</label>
          <select id="multi-level" value={level} onChange={(e) => setLevel(e.target.value as typeof level)} className="h-9 rounded-md border border-line-strong bg-ink px-2 text-sm">
            <option value="low">Low</option><option value="base">Base</option><option value="high">High</option>
          </select>
          <Button variant="primary" onClick={() => solve.run()} pending={solve.pending} disabled={!canRun} title={canRun ? undefined : "Only a coordinator can run the optimiser"}>
            <Cpu aria-hidden className="size-4" />Run multi-resource optimiser
          </Button>
        </div>
      </div>
      <InlineError error={solve.error} />
      {run.error ? <ErrorState error={run.error} retry={run.reload} /> : !activeId ? (
        <EmptyState title="No multi-resource run yet">Run the optimiser to allocate all eight resources at once.</EmptyState>
      ) : !r ? <Loading rows={5} /> : (
        <>
          <div className="grid gap-4 xl:grid-cols-[1fr_360px]">
            <Panel title="Compared on identical inputs" bodyClassName="p-0"
              description={`Run ${r.id}, ${ago(r.created_at)}, scenario ${r.scenario_id}, ${r.demand_level} demand. Input digest ${r.inputs_digest}. The optimiser does not win every measure; look at each resource.`}>
              <StrategyTable run={r} />
            </Panel>
            <Panel title="Solver">
              <div className="flex items-center justify-between gap-3">
                <Badge tone={r.fallback_used ? "crit" : r.solver_status === "optimal" ? "ok" : "warn"}>{r.fallback_used ? "fallback" : r.solver_status === "optimal" ? "optimal" : "not proven optimal"}</Badge>
                <dl><Stat label="Runtime" value={r.runtime_ms} unit="ms" /></dl>
              </div>
              <p className="mt-3 text-xs text-fg-muted">{r.solver}: {r.solver_status}</p>
              {r.fallback_used && <p className="mt-2 text-xs text-red">Fallback heuristic used — not optimal. {r.fallback_reason}</p>}
              <ol className="mt-3 space-y-1 text-xs text-fg-muted">
                {r.stages.map((s) => <li key={String(s.stage)}><Badge tone={s.optimal ? "ok" : "warn"}>stage {s.stage}</Badge> {s.objective}{s.note ? ` — ${s.note}` : ""}</li>)}
              </ol>
              {r.fairness_relaxed.length > 0 && (
                <div className="mt-3 text-xs"><p className="font-medium text-amber">Fairness floors relaxed ({r.fairness_relaxed.length})</p>
                  <p className="text-fg-muted">{r.fairness_relaxed[0].reason}</p></div>
              )}
              {r.limiting_constraints.length > 0 && (
                <div className="mt-3 text-xs"><p className="font-medium">Limiting constraints</p>
                  <ul className="list-disc pl-4 text-fg-muted">{r.limiting_constraints.slice(0, 8).map((c) => <li key={c}>{c}</li>)}</ul></div>
              )}
              {r.excluded_sources.length > 0 && (
                <div className="mt-3 text-xs"><p className="font-medium">Stock not used</p>
                  <ul className="list-disc pl-4 text-fg-muted">{r.excluded_sources.slice(0, 6).map((x) => <li key={x.id + x.resource}>{x.name}: {x.surplus} {resName(x.resource).toLowerCase()} — {x.reason}</li>)}</ul></div>
              )}
            </Panel>
          </div>
          <Panel title={`Recommended movements (${r.optimised.lines.length})`} bodyClassName="p-0"
            action={<div className="flex flex-wrap items-center gap-3"><ResourcePicker value={filter} onChange={setFilter} includeAll id="line-resource" />
              <Button size="sm" variant="primary" onClick={() => propose.run(r.id)} pending={propose.pending} disabled={!canRun || !r.optimised.lines.length || !!plan}>
                <Send aria-hidden className="size-3.5" />Propose multi-resource dispatch</Button></div>}>
            {r.simulated && <div className="px-4 pt-3"><SimulatedNote /></div>}
            <InlineError error={propose.error} />
            {plan && <p className="px-4 pt-3 text-sm text-emerald-strong">Plan {plan.id} proposed. A coordinator must review it on <Link href="/dispatch" className="underline underline-offset-2">Dispatch</Link>.</p>}
            <ScrollRegion tall={lines.length > 15}><table className="mt-2 w-full min-w-[900px] text-sm">
              <caption className="sr-only">Each recommended movement with the reason and any compromise</caption>
              <thead className="text-left text-xs text-fg-muted">
                <tr className="border-b border-line"><th className="px-4 py-2 font-normal">From → to</th><th className="px-3 py-2 font-normal">Resource</th>
                  <th className="px-3 py-2 text-right font-normal">Qty</th><th className="px-3 py-2 text-right font-normal">km</th><th className="px-4 py-2 font-normal">Why</th></tr>
              </thead>
              <tbody>
                {lines.map((l) => (
                  <tr key={l.source_id + l.destination_id + l.resource_id} className="border-b border-line align-top last:border-0">
                    <td className="px-4 py-2 whitespace-nowrap">{l.source_id} → {l.destination_id}</td>
                    <td className="px-3 py-2">{resName(l.resource_id)}</td>
                    <td className="num px-3 py-2 text-right">{l.quantity}</td>
                    <td className="num px-3 py-2 text-right">{l.distance_km.toFixed(1)}</td>
                    <td className="px-4 py-2 text-xs leading-5 text-fg-muted">{l.reason.replace(/^\[[^\]]*\]\s*/, "")} {l.fairness}.{l.compromise ? <span className="block text-amber">{l.compromise}</span> : null}</td>
                  </tr>
                ))}
              </tbody>
            </table></ScrollRegion>
          </Panel>
        </>
      )}
    </section>
  );
}

const moveLabel: Record<string, string> = {
  MIGRATED: "migrated", COUNT: "counted", RESERVE: "reserved", RELEASE: "released", DISPATCH_OUT: "left source", RECEIVE: "received",
  RECEIVE_DAMAGED: "received damaged", RETURN: "returned", LOST: "lost", ISSUE: "issued",
};
export function MovementList({ query }: { query: string }) {
  const { data, error } = useResource<StockMovement[]>(`/v1/inventory/movements?limit=80${query}`);
  if (error) return <ErrorState error={error} />;
  if (!data) return <Loading />;
  if (!data.length) return <p className="text-sm text-fg-muted">No movements recorded yet.</p>;
  return (
    <ol className="max-h-[70vh] space-y-2.5 overflow-y-auto pr-1" tabIndex={0} aria-label="Stock movements">
      {data.map((m) => (
        <li key={m.id} className="grid grid-cols-[64px_1fr] gap-2 text-xs">
          <time dateTime={m.at} className="num whitespace-nowrap text-fg-faint">{clock(m.at)}</time>
          <div>
            <p className="text-fg">{moveLabel[m.kind] ?? m.kind} <span className="num">{m.quantity}</span> {resName(m.resource_id).toLowerCase()} at {m.location_id}
              {m.on_hand_after !== null ? <span className="text-fg-muted"> → on hand {m.on_hand_after}</span> : null}</p>
            <p className="text-fg-muted">{m.actor}{m.plan_id ? `, ${m.plan_id}${m.line_id ? `/${m.line_id}` : m.line_ids?.length ? ` (${m.line_ids.length} lines)` : ""}` : ""}{m.note ? ` — ${m.note}` : ""}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}
