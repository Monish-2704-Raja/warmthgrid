"use client";

import { FlaskConical } from "lucide-react";
import { useState } from "react";
import { Badge, Button, InlineError, Panel } from "@/components/ui/primitives";
import { api, useMutation, useResource } from "@/lib/api";
import { fmt } from "@/lib/format";

type Strategy = {
  id: string; label: string; solver_status: string; solve_ms: number | null;
  base: { people_covered: number; people_uncovered: number; blanket_km: number; location_coverage_pct: number;
    severity_weighted_coverage_pct: number; utilisation_pct: number; fairness_jain: number };
  worst_level_swc_pct: number; worst_level_people_uncovered: number;
  held_out: { mean_unmet: number; var_unmet: number; cvar_unmet: number; max_unmet: number; cvar_weighted_unmet: number };
};
type SweepRow = { value: number; solver_status: string; fallback: boolean; people_uncovered: number;
  severity_weighted_coverage_pct: number; blanket_km: number; fairness_jain: number; solve_ms: number };
type Experiment = {
  id: string; inputs_digest: string; scenario_id: string; sites_counted: number; total_supply: number;
  reproduce: { seed: number; train_samples: number; test_samples: number; alpha: number; supply_error: number; numpy: string; scipy: string };
  assumptions: string[]; strategies: Strategy[]; lowest_tail_risk: string[]; tail_risk_measure: string;
  cvar_solver: { status: string; runtime_ms: number; variables?: number };
  sensitivity: { sweeps: Record<string, SweepRow[]>; runs: number; fallback_or_infeasible: number; infeasibility_rate: number };
  runtime_ms: number;
};

const th = "px-3 py-2 text-right font-normal";

export function ExperimentPanel({ canRun }: { canRun: boolean }) {
  const [exp, setExp] = useState<Experiment | null>(null);
  const go = useMutation(async () => {
    const { data } = await api<Experiment>("/v1/optimizations/experiment", { method: "POST" });
    setExp(data);
    return data;
  });
  return (
    <Panel title="Strategy experiment under uncertainty"
      description="Same inputs for every strategy. Demand and counted stock are sampled from stated assumptions; each plan is scored on the same held-out samples."
      action={<Button size="sm" onClick={() => go.run()} pending={go.pending} disabled={!canRun}
        title={canRun ? undefined : "Only a coordinator can run experiments"}><FlaskConical aria-hidden className="size-4" />Run experiment</Button>}
      bodyClassName="p-0">
      {go.error && <div className="p-4"><InlineError error={go.error} /></div>}
      {!exp && !go.error && <p className="p-4 text-sm text-fg-muted">Compares nearest-source, proportional, the WarmthGrid MILP, the robust worst-case pick and a CVaR-MILP. Nothing here is dispatched.</p>}
      {exp && (
        <div className="space-y-4">
          <div className="overflow-x-auto focus-visible:outline-2 focus-visible:outline-emerald" tabIndex={0} role="region" aria-label="Strategy comparison, scrolls sideways">
            <table className="w-full text-sm">
              <caption className="sr-only">Strategy comparison on identical inputs</caption>
              <thead className="bg-graphite text-xs text-fg-muted"><tr className="border-b border-line">
                <th className="px-3 py-2 text-left font-normal">Strategy</th><th className={th}>Covered</th><th className={th}>Uncovered</th>
                <th className={th}>Severity-wtd %</th><th className={th}>Sites covered %</th><th className={th}>Blanket-km</th>
                <th className={th}>Jain</th><th className={th}>Worst level %</th><th className={th}>Mean unmet</th>
                <th className={th} title={exp.tail_risk_measure}>CVaR unmet</th><th className={th}>Solve ms</th></tr></thead>
              <tbody>{exp.strategies.map((s) => (
                <tr key={s.id} className="border-b border-line last:border-0">
                  <td className="px-3 py-2">{s.label}{exp.lowest_tail_risk.includes(s.id) && <Badge tone="ok" className="ml-2">lowest tail risk</Badge>}
                    {!s.solver_status.startsWith("optimal") && s.solver_status !== "heuristic" && <Badge tone="warn" className="ml-2">{s.solver_status}</Badge>}</td>
                  <td className="num px-3 text-right">{fmt(s.base.people_covered)}</td><td className="num px-3 text-right">{fmt(s.base.people_uncovered)}</td>
                  <td className="num px-3 text-right">{s.base.severity_weighted_coverage_pct.toFixed(1)}</td><td className="num px-3 text-right">{s.base.location_coverage_pct.toFixed(1)}</td>
                  <td className="num px-3 text-right">{fmt(s.base.blanket_km)}</td><td className="num px-3 text-right">{s.base.fairness_jain.toFixed(3)}</td>
                  <td className="num px-3 text-right">{s.worst_level_swc_pct.toFixed(1)}</td><td className="num px-3 text-right">{s.held_out.mean_unmet.toFixed(1)}</td>
                  <td className="num px-3 text-right">{s.held_out.cvar_unmet.toFixed(1)}</td><td className="num px-3 text-right">{s.solve_ms ?? "-"}</td>
                </tr>))}</tbody>
            </table>
          </div>
          <div className="grid gap-4 px-4 pb-4 text-xs lg:grid-cols-2">
            <div className="space-y-1 text-fg-muted">
              <p className="text-fg">Assumptions</p>
              <ul className="list-disc space-y-0.5 pl-4">{exp.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
              <p>Tail measure: {exp.tail_risk_measure}. {exp.sites_counted} sites counted, {fmt(exp.total_supply)} blankets available.</p>
              <p className="num">Reproduce: seed {exp.reproduce.seed}, {exp.reproduce.train_samples} training / {exp.reproduce.test_samples} held-out samples, numpy {exp.reproduce.numpy}, scipy {exp.reproduce.scipy}. Inputs {exp.inputs_digest.slice(0, 16)}. Record {exp.id}.</p>
            </div>
            <div>
              <p className="mb-1 text-fg">Sensitivity of the MILP <span className="text-fg-muted">({exp.sensitivity.runs} solves, {exp.sensitivity.fallback_or_infeasible} fell back)</span></p>
              {Object.entries(exp.sensitivity.sweeps).map(([param, rows]) => (
                <details key={param} className="border-t border-line py-1">
                  <summary className="cursor-pointer text-fg-muted hover:text-fg">{param.replaceAll("_", " ")}</summary>
                  <table className="mt-1 w-full"><thead className="text-fg-faint"><tr><th className="text-left font-normal">Value</th><th className="text-right font-normal">Uncovered</th><th className="text-right font-normal">Severity-wtd %</th><th className="text-right font-normal">Blanket-km</th><th className="text-right font-normal">Jain</th><th className="text-right font-normal">Status</th></tr></thead>
                    <tbody>{rows.map((r) => <tr key={r.value}><td className="num">{r.value}</td><td className="num text-right">{r.people_uncovered}</td><td className="num text-right">{r.severity_weighted_coverage_pct.toFixed(1)}</td><td className="num text-right">{fmt(r.blanket_km)}</td><td className="num text-right">{r.fairness_jain.toFixed(3)}</td><td className="text-right">{r.fallback ? <Badge tone="warn">fallback</Badge> : r.solver_status}</td></tr>)}</tbody></table>
                </details>))}
            </div>
          </div>
        </div>
      )}
    </Panel>
  );
}

type DemandEval = {
  pairs_found: number; status: "INSUFFICIENT_DATA" | "PRELIMINARY" | "MEASURED"; estimates_stored: number;
  observations_considered: number; note: string; max_lag_hours: number;
  thresholds: { preliminary: number; measured: number };
  metrics: { mae: number; bias_actual_minus_estimate: number; mape_pct: number | null; band_coverage_pct: number; above_high_pct: number; below_low_pct: number } | null;
  baseline: { name: string; pairs: number; mae_current: number; mae_persistence: number } | null;
};

export function DemandEvaluationPanel() {
  const ev = useResource<DemandEval>("/v1/evaluations/demand");
  const d = ev.data;
  const tone = d?.status === "MEASURED" ? "ok" : d?.status === "PRELIMINARY" ? "warn" : "muted";
  return (
    <Panel title="Demand estimate accuracy" description="Stored low/base/high estimates scored against headcounts reported after them."
      action={d && <Badge tone={tone}>{d.status.replaceAll("_", " ").toLowerCase()}</Badge>}>
      {ev.error && <InlineError error={ev.error} />}
      {d && (
        <div className="space-y-2 text-sm">
          <p className="text-fg-muted">{d.pairs_found} estimate–headcount pairs within {d.max_lag_hours} h ({d.estimates_stored} estimates stored). {d.note}</p>
          {d.metrics && (
            <dl className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-3">
              <div><dt className="text-fg-faint">Mean absolute error</dt><dd className="num">{d.metrics.mae} people</dd></div>
              <div><dt className="text-fg-faint">Bias (actual − estimate)</dt><dd className="num">{d.metrics.bias_actual_minus_estimate}</dd></div>
              <div><dt className="text-fg-faint">Inside low–high band</dt><dd className="num">{d.metrics.band_coverage_pct}%</dd></div>
              {d.baseline && <div className="col-span-2"><dt className="text-fg-faint">Versus {d.baseline.name}</dt><dd className="num">MAE {d.baseline.mae_current} vs {d.baseline.mae_persistence} on {d.baseline.pairs} pairs</dd></div>}
            </dl>
          )}
          <p className="text-xs text-fg-faint">Accuracy is reported as preliminary from {d.thresholds.preliminary} pairs and measured from {d.thresholds.measured}. No model is changed automatically.</p>
        </div>
      )}
    </Panel>
  );
}
