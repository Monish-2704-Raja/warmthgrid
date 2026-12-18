"use client";

import { DataNote } from "@/components/mode";
import { AnimatePresence, motion } from "motion/react";
import { CheckCircle2, Cpu, Send, ShieldAlert } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { OpsMap } from "@/components/map/OpsMap";
import { DemandEvaluationPanel, ExperimentPanel } from "@/components/experiments";
import { ExplainPanel } from "@/components/ops";
import { MultiOptimiserPanel } from "@/components/resources";
import { Badge, Button, EmptyState, ErrorState, InlineError, Loading, PageHeader, Panel, Stat } from "@/components/ui/primitives";
import { api, useMutation, useResource, useRole } from "@/lib/api";
import { ago, fmt } from "@/lib/format";
import type { Assessment, Plan, Run } from "@/lib/types";

export default function OptimiserPage() {
  const role = useRole();
  const canRun = role === "coordinator" || role === "admin";
  const as = useResource<{ items: Assessment[]; scenario: string }>("/v1/assessments");
  const runs = useResource<{ id: string; created_at: string }[]>("/v1/optimizations?limit=1");
  const [runId, setRunId] = useState<string | null>(null);
  const activeId = runId ?? runs.data?.[0]?.id ?? null;
  const run = useResource<Run>(activeId ? `/v1/optimizations/${activeId}` : null);
  const [approved, setApproved] = useState<string[]>([]);
  const [plan, setPlan] = useState<Plan | null>(null);

  const items = useMemo(() => as.data?.items ?? [], [as.data]);
  const names = useMemo(() => Object.fromEntries(items.map((a) => [a.location_id, a.name])), [items]);
  const eligible = items.filter((a) => a.supply_eligible);
  const blocked = items.filter((a) => a.surplus > 0 && !a.supply_eligible && a.supply_block_reason);
  const short = items.filter((a) => a.gap_status === "SHORTAGE");

  const solve = useMutation(async () => {
    const { data } = await api<Run>("/v1/optimizations", { method: "POST", body: { approved_unverified_sources: approved } });
    setRunId(data.id);
    setPlan(null);
    return data;
  });
  const propose = useMutation(async (id: string) => {
    const { data } = await api<Plan>("/v1/dispatches", { method: "POST", body: { run_id: id } });
    setPlan(data);
    return data;
  });

  if (as.error) return <ErrorState error={as.error} retry={as.reload} />;
  const r = run.data;
  const m = r?.optimised.metrics;

  return (
    <>
      <PageHeader title="Allocation optimiser"
        lede="A mixed-integer linear programme decides how many blankets move from each source to each site. It runs without the AI agent and every result is checked against the constraints."
        actions={<Button variant="primary" onClick={() => solve.run()} pending={solve.pending} disabled={!canRun} title={canRun ? undefined : "Only a coordinator can run the optimiser"}><Cpu aria-hidden className="size-4" />{r ? "Re-run optimiser" : "Run optimiser"}</Button>} />

      <MultiOptimiserPanel />
      <h2 className="mt-8 mb-3 text-base font-semibold">Blanket-only allocation (original model)</h2>
      <div className="grid gap-4 xl:grid-cols-3">
        <Panel title="Inputs for this run" description={`Scenario: ${as.data?.scenario === "LIVE" ? "live forecast" : `simulated ${as.data?.scenario ?? ""}`}`}>
          {!as.data ? <Loading /> : (
            <div className="space-y-4 text-sm">
              <dl className="grid grid-cols-3 gap-3">
                <Stat label="Sources" value={eligible.length} />
                <Stat label="Spare blankets" value={eligible.reduce((s, a) => s + a.surplus, 0)} tone="ok" />
                <Stat label="Sites short" value={short.length} tone={short.length ? "warn" : "ok"} />
              </dl>
              {blocked.length > 0 && (
                <fieldset className="rounded-md border border-amber/25 bg-amber-wash/40 p-3">
                  <legend className="flex items-center gap-1.5 px-1 text-xs text-amber"><ShieldAlert aria-hidden className="size-3.5" />Unverified stock is held back</legend>
                  <p className="mb-2 text-xs text-fg-muted">Tick a source only if you have confirmed its stock by other means. Your approval is recorded in the audit log.</p>
                  {blocked.map((a) => (
                    <label key={a.location_id} className="flex items-start gap-2 py-1 text-sm">
                      <input type="checkbox" className="mt-0.5 size-4 accent-amber" disabled={!canRun} checked={approved.includes(a.location_id)}
                        onChange={(e) => setApproved((p) => e.target.checked ? [...p, a.location_id] : p.filter((x) => x !== a.location_id))} />
                      <span><span className="block">{a.name}, {a.surplus} blankets</span><span className="block text-xs text-fg-muted">{a.supply_block_reason}</span></span>
                    </label>
                  ))}
                </fieldset>
              )}
              <InlineError error={solve.error} />
            </div>
          )}
        </Panel>

        <Panel className="xl:col-span-2" title="Result" description={r ? `Run ${r.id}, ${ago(r.created_at)}, scenario ${r.scenario_id}` : undefined}
          action={r && <Badge tone={r.fallback_used ? "warn" : "ok"}>{r.solver_status}</Badge>}>
          <AnimatePresence mode="wait">
            {solve.pending ? (
              <motion.div key="solving" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} role="status" className="flex items-center gap-3 py-10 text-sm text-fg-muted">
                <span className="relative flex size-3"><span className="absolute inline-flex size-full animate-ping rounded-full bg-emerald/60" /><span className="relative inline-flex size-3 rounded-full bg-emerald" /></span>
                Solving the allocation model…
              </motion.div>
            ) : !r ? (
              <EmptyState key="empty" title="No allocation yet">Run the optimiser to propose tonight&rsquo;s blanket movements and compare them with two conventional strategies.</EmptyState>
            ) : (
              <motion.div key={r.id} initial={{ opacity: 0, y: 4 }} animate={{ opacity: 1, y: 0 }} className="space-y-4">
                <dl className="grid grid-cols-2 gap-4 sm:grid-cols-5">
                  <Stat label="Blankets moved" value={m!.blankets_moved} hint={`of ${r.total_supply} available`} />
                  <Stat label="Routes" value={m!.routes} hint={`${fmt(m!.route_km, 1)} km est.`} />
                  <Stat label="People covered" value={m!.people_covered} hint={`of ${m!.people_expected}`} tone="ok" />
                  <Stat label="Sites still short" value={m!.shortage_locations} tone={m!.shortage_locations ? "warn" : "ok"} />
                  <Stat label="Weighted coverage" value={m!.severity_weighted_coverage_pct} digits={1} unit="%" />
                </dl>
                <p className="flex items-center gap-1.5 text-xs text-fg-muted"><CheckCircle2 aria-hidden className="size-3.5 text-emerald" />{r.solver}, {r.formulation.variables} variables, solved and verified in {r.runtime_ms} ms. Input digest {r.inputs_digest}.</p>
                {r.fallback_used && <p className="rounded-md border border-amber/30 bg-amber-wash px-3 py-2 text-xs text-amber">Fallback used: {r.fallback_reason}</p>}
                <div className="flex flex-wrap items-center gap-2 border-t border-line pt-4">
                  {plan ? (
                    <p role="status" className="text-sm text-emerald-strong">Plan {plan.id} proposed. <Link href="/dispatch" className="underline underline-offset-2">Review it in Dispatch</Link></p>
                  ) : (
                    <Button variant="primary" onClick={() => propose.run(r.id)} pending={propose.pending} disabled={!canRun || !r.optimised.lines.length}><Send aria-hidden className="size-4" />Propose dispatch plan</Button>
                  )}
                  <Link href="/impact" className="inline-flex h-9 items-center rounded-md px-3 text-sm text-fg-muted hover:bg-graphite-2 hover:text-fg">Compare with conventional strategies</Link>
                  <InlineError error={propose.error} />
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </Panel>
      </div>

      {r && (
        <div className="mt-4 space-y-4">
          <div className="grid gap-4 xl:grid-cols-2">
            <Panel title="Proposed movements" bodyClassName="p-0">
              <div tabIndex={0} role="region" aria-label="Proposed movements table" className="max-h-[460px] overflow-auto rounded-b-lg focus-visible:outline-offset-[-2px]">
              <table className="w-full text-sm">
                <caption className="sr-only">Blankets to move from each source to each site</caption>
                <thead className="sticky top-0 bg-graphite text-left text-xs text-fg-muted"><tr className="border-b border-line"><th className="px-4 py-2 font-normal">From</th><th className="px-4 py-2 font-normal">To</th><th className="px-4 py-2 text-right font-normal">Blankets</th><th className="px-4 py-2 text-right font-normal">Est. km</th></tr></thead>
                <tbody>
                  {r.optimised.lines.map((l) => (
                    <tr key={l.source_id + l.destination_id} className="border-b border-line last:border-0">
                      <td className="px-4 py-2">{names[l.source_id] ?? l.source_id}</td><td className="px-4 py-2">{names[l.destination_id] ?? l.destination_id}</td>
                      <td className="num px-4 py-2 text-right font-medium">{l.quantity}</td><td className="num px-4 py-2 text-right text-fg-muted">{l.distance_km.toFixed(1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              </div>
            </Panel>
            <OpsMap items={items} lines={r.optimised.lines} height={460} />
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <Panel title="Mathematical formulation" description="Auditable: every parameter below fed this run">
              <div className="space-y-3 text-sm">
                <p className="rounded-md bg-ink px-3 py-2 font-medium">{r.formulation.objective}</p>
                <ul className="space-y-1 text-fg-muted">{r.formulation.constraints.map((c) => <li key={c}>{c}</li>)}</ul>
                <dl className="grid grid-cols-2 gap-2 border-t border-line pt-3 text-xs sm:grid-cols-3">
                  {Object.entries(r.formulation.parameters).map(([k, v]) => <div key={k}><dt className="text-fg-faint">{k.replaceAll("_", " ")}</dt><dd className="num text-fg">{v}</dd></div>)}
                </dl>
                <details className="text-xs">
                  <summary className="cursor-pointer text-fg-muted hover:text-fg">Per-site demand d, weight w and fairness floor f</summary>
                  <table className="mt-2 w-full"><thead className="text-left text-fg-faint"><tr><th className="py-1 font-normal">Site</th><th className="text-right font-normal">d</th><th className="text-right font-normal">w</th><th className="text-right font-normal">f</th></tr></thead>
                    <tbody>{r.formulation.destinations.map((d) => <tr key={d.id}><td className="py-0.5">{names[d.id] ?? d.id}</td><td className="num text-right">{d.d_j}</td><td className="num text-right">{d.w_j.toFixed(2)}</td><td className="num text-right">{d.f_j}</td></tr>)}</tbody></table>
                </details>
                {(r.excluded_sources.length > 0 || r.excluded_destinations.length > 0) && (
                  <div className="border-t border-line pt-3 text-xs text-fg-muted">
                    {r.excluded_sources.map((e) => <p key={e.id}>Excluded source: {e.name} ({e.surplus}). {e.reason}</p>)}
                    {r.excluded_destinations.map((e) => <p key={e.id}>Excluded site: {e.name}. {e.reason}</p>)}
                  </div>
                )}
              </div>
            </Panel>
            <ExplainPanel topic="allocation" runId={r.id} title="Why this allocation" />
          </div>
          <DataNote live="Only placed sites with counted stock can be optimised. Nothing moves until a coordinator approves the plan.">Allocations are computed from the simulated pilot dataset. Nothing moves until a coordinator approves the plan.</DataNote>
        </div>
      )}
      <div className="mt-4 grid items-start gap-4 xl:grid-cols-3">
        <div className="xl:col-span-2"><ExperimentPanel canRun={canRun} /></div>
        <DemandEvaluationPanel />
      </div>
    </>
  );
}
