"use client";

import { AlertTriangle, CheckCircle2, CircleDashed, Loader2, XCircle } from "lucide-react";
import { Badge, cx } from "@/components/ui/primitives";
import { ago, fmt, providerLabel } from "@/lib/format";
import type { AgentEvent, AgentName, RobustAnalysis, WfCheck, WfStep, Workflow, WorkflowStatus } from "@/lib/types";

export const AGENTS: AgentName[] = ["supervisor", "field_intelligence", "optimiser", "verifier"];
export const agentLabel: Record<AgentName, string> = {
  supervisor: "Supervisor", field_intelligence: "Field intelligence", optimiser: "Optimiser", verifier: "Verifier",
};
const agentJob: Record<AgentName, string> = {
  supervisor: "Plans the run",
  field_intelligence: "Weather, stock, freshness",
  optimiser: "Runs the solver at three demand levels",
  verifier: "Code checks decide",
};
export const statusLabel: Record<WorkflowStatus, string> = {
  running: "Running", verified: "Verified", verified_with_warnings: "Verified with warnings", rejected: "Rejected",
  failed: "Failed", cancelled: "Cancelled",
};
export const statusTone: Record<WorkflowStatus, "ok" | "warn" | "crit" | "info" | "muted"> = {
  running: "info", verified: "ok", verified_with_warnings: "warn", rejected: "crit", failed: "crit", cancelled: "muted",
};

const secs = (ms: number | null | undefined) => (ms == null ? "" : `${fmt(ms / 1000, 1)} s`);

// ----------------------------------------------------------------- history
export function WorkflowList({ items, active, onSelect }: { items: Workflow[]; active: string | null; onSelect: (id: string) => void }) {
  return (
    <ul className="-mx-1 space-y-1">
      {items.map((w) => (
        <li key={w.id}>
          <button onClick={() => onSelect(w.id)} aria-current={w.id === active ? "true" : undefined}
            className={cx("w-full rounded-md px-2.5 py-2 text-left transition-colors hover:bg-graphite-2 focus-visible:bg-graphite-2",
              w.id === active && "bg-graphite-2 ring-1 ring-inset ring-line-strong")}>
            <span className="flex items-center justify-between gap-2">
              <span className="num whitespace-nowrap text-sm text-fg">{w.id}</span>
              <Badge tone={statusTone[w.status]}>{statusLabel[w.status]}</Badge>
            </span>
            <span className="mt-0.5 block text-xs text-fg-muted">
              {ago(w.created_at)}, {w.created_by}{w.duration_ms != null ? `, ${secs(w.duration_ms)}` : ""}
            </span>
            <span className="block text-xs text-fg-faint">{w.model ?? providerLabel[w.provider]}, scenario {w.scenario_id}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

// ----------------------------------------------------------------- step pipeline
type StepState = "waiting" | "running" | WfStep["status"];

export function stepStates(wf: Workflow, events: AgentEvent[]): Record<AgentName, StepState> {
  const out = {} as Record<AgentName, StepState>;
  for (const a of AGENTS) {
    const rec = wf.steps.find((s) => s.step === a);
    const started = events.some((e) => e.agent === a && e.kind === "step_started");
    const finished = events.some((e) => e.agent === a && e.kind === "step_finished");
    out[a] = rec ? rec.status : started && !finished ? (wf.status === "running" ? "running" : "failed") : "waiting";
  }
  if (wf.status === "cancelled") for (const a of AGENTS) if (out[a] === "waiting" || out[a] === "running") out[a] = "cancelled";
  return out;
}

function StateIcon({ s }: { s: StepState }) {
  if (s === "ok") return <CheckCircle2 aria-hidden className="size-4 text-emerald-strong" />;
  if (s === "fallback") return <AlertTriangle aria-hidden className="size-4 text-amber" />;
  if (s === "running") return <Loader2 aria-hidden className="size-4 animate-spin text-sky" />;
  if (s === "failed") return <XCircle aria-hidden className="size-4 text-red" />;
  return <CircleDashed aria-hidden className="size-4 text-fg-faint" />;
}

const stateText: Record<StepState, string> = {
  waiting: "Waiting", running: "Running", ok: "Model answer", fallback: "Deterministic fallback", failed: "Failed",
  skipped: "Skipped", cancelled: "Cancelled",
};

export function StepPipeline({ wf, events }: { wf: Workflow; events: AgentEvent[] }) {
  const st = stepStates(wf, events);
  return (
    <ol className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
      {AGENTS.map((a, i) => {
        const rec = wf.steps.find((s) => s.step === a);
        const tools = events.filter((e) => e.agent === a && e.kind === "tool_call").length;
        return (
          <li key={a} className={cx("rounded-md border p-3", st[a] === "running" ? "border-sky/40" : "border-line")}>
            <div className="flex items-center gap-2">
              <StateIcon s={st[a]} />
              <span className="text-sm font-medium text-fg"><span className="sr-only">Step {i + 1}: </span>{agentLabel[a]}</span>
            </div>
            <p className="mt-0.5 text-xs text-fg-muted">{agentJob[a]}</p>
            <p className="mt-2 text-xs text-fg">{stateText[st[a]]}</p>
            {rec && (
              <p className="num mt-0.5 text-xs text-fg-faint">
                {secs(rec.duration_ms)}, {tools} tool call{tools === 1 ? "" : "s"}{rec.attempts > 1 ? `, ${rec.attempts} attempts` : ""}
              </p>
            )}
            {rec?.fallback_reason && <p className="mt-1 text-xs leading-5 text-amber">{rec.fallback_reason}</p>}
          </li>
        );
      })}
    </ol>
  );
}

// ----------------------------------------------------------------- checks
export function CheckList({ checks }: { checks: WfCheck[] }) {
  const sorted = [...checks].sort((a, b) => Number(a.passed) - Number(b.passed) || (a.severity === "error" ? -1 : 1));
  const scope = { plan: "Plan", data: "Data", explanation: "Explanation", resource: "Multi-resource" } as const;
  return (
    <ul className="divide-y divide-line">
      {sorted.map((c) => (
        <li key={c.id} className="flex gap-2.5 py-2">
          {c.passed ? <CheckCircle2 aria-hidden className="mt-0.5 size-4 shrink-0 text-emerald-strong" />
            : c.severity === "error" ? <XCircle aria-hidden className="mt-0.5 size-4 shrink-0 text-red" />
              : <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0 text-amber" />}
          <div className="min-w-0 text-sm">
            <p className="text-fg">
              <span className="sr-only">{c.passed ? "Passed" : c.severity === "error" ? "Failed" : "Warning"}: </span>
              {c.label} <span className="text-xs text-fg-faint">{scope[c.scope]}</span>
            </p>
            <p className="break-words text-xs text-fg-muted">{c.detail}</p>
          </div>
        </li>
      ))}
    </ul>
  );
}

// ----------------------------------------------------------------- robust table
export function RobustTable({ r }: { r: RobustAnalysis }) {
  const lv = ["low", "base", "high"] as const;
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[34rem] text-sm">
          <caption className="sr-only">Severity-weighted coverage of each plan at each demand level</caption>
          <thead>
            <tr className="border-b border-line text-left text-xs text-fg-muted">
              <th scope="col" className="py-2 pr-3 font-medium">Plan</th>
              {r.assumptions.map((a) => (
                <th key={a.level} scope="col" className="py-2 pr-3 text-right font-medium">
                  {a.level[0].toUpperCase() + a.level.slice(1)} <span className="text-fg-faint">×{a.multiplier}</span>
                </th>
              ))}
              <th scope="col" className="py-2 pr-3 text-right font-medium">Worst case</th>
              <th scope="col" className="py-2 text-right font-medium">Blanket-km</th>
            </tr>
          </thead>
          <tbody className="num">
            {r.candidates.map((c) => (
              <tr key={c.id} className={cx("border-b border-line/60", c.id === r.recommended && "bg-emerald-wash/40")}>
                <th scope="row" className="py-2 pr-3 text-left font-normal">
                  <span className="text-fg">{c.label}</span>
                  {c.id === r.recommended && <Badge tone="ok" className="ml-2">Recommended</Badge>}
                  {c.id === r.best_overall && c.id !== r.recommended && <Badge tone="warn" className="ml-2">Best worst case</Badge>}
                </th>
                {lv.map((l) => <td key={l} className="py-2 pr-3 text-right text-fg">{fmt(c.outcomes[l].severity_weighted_coverage_pct, 1)}%</td>)}
                <td className="py-2 pr-3 text-right font-medium text-fg">{fmt(c.worst_swc_pct, 1)}%</td>
                <td className="py-2 text-right text-fg-muted">{fmt(c.blanket_km, 0)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-sm text-fg">{r.rationale}</p>
      <ul className="list-disc space-y-1 pl-5 text-xs leading-5 text-fg-muted">
        {r.caveats.map((c) => <li key={c}>{c}</li>)}
      </ul>
    </div>
  );
}

// ----------------------------------------------------------------- event log
function eventDetail(e: AgentEvent): string {
  if (e.error) return e.error;
  if (e.kind === "tool_call") return `${e.tool}(${e.input_ref && e.input_ref !== "{}" ? e.input_ref : ""})`;
  if (e.kind === "model_call") {
    const o = (e.output ?? {}) as { stop_reason?: string; usage?: { totalTokens?: number } };
    return `${e.model ?? e.provider}${o.usage?.totalTokens ? `, ${fmt(o.usage.totalTokens)} tokens` : ""}${o.stop_reason ? `, ${o.stop_reason}` : ""}`;
  }
  if (e.kind === "validation" && e.validation) {
    const v = e.validation;
    const notes = Object.entries(v).filter(([k, x]) => k !== "valid" && x !== null && x !== false && !(Array.isArray(x) && x.length === 0));
    return `${v.valid === false ? "Rejected" : "Valid"}${notes.length ? `: ${notes.map(([k, x]) => `${k.replace(/_/g, " ")} ${Array.isArray(x) ? x.join(", ") : String(x)}`).join("; ")}` : ""}`;
  }
  if (e.kind === "step_started") return e.input_ref?.replace("tools:", "Tools: ").replace(/,/g, ", ") ?? "";
  if (e.kind === "retry") return `Attempt ${e.attempt}`;
  if (e.kind === "output") return "Typed output recorded";
  return "";
}

const kindLabel: Record<AgentEvent["kind"], string> = {
  step_started: "Step started", model_call: "Model call", tool_call: "Tool call", output: "Output", validation: "Validation",
  retry: "Retry", fallback: "Fallback", error: "Error", step_finished: "Step finished", cancelled: "Cancelled",
};

export function EventLog({ wf, events }: { wf: Workflow; events: AgentEvent[] }) {
  const t0 = new Date(wf.created_at).getTime();
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[40rem] text-sm">
        <caption className="sr-only">Execution events for workflow {wf.id}, in order</caption>
        <thead>
          <tr className="border-b border-line text-left text-xs text-fg-muted">
            <th scope="col" className="py-2 pr-3 font-medium">#</th>
            <th scope="col" className="py-2 pr-3 font-medium">At</th>
            <th scope="col" className="py-2 pr-3 font-medium">Agent</th>
            <th scope="col" className="py-2 pr-3 font-medium">Event</th>
            <th scope="col" className="py-2 pr-3 text-right font-medium">Took</th>
            <th scope="col" className="py-2 font-medium">Detail</th>
          </tr>
        </thead>
        <tbody>
          {events.map((e) => (
            <tr key={e.id} className="border-b border-line/60 align-top">
              <td className="num whitespace-nowrap py-1.5 pr-3 text-fg-faint">{e.seq}</td>
              <td className="num whitespace-nowrap py-1.5 pr-3 text-fg-muted">+{fmt((new Date(e.at).getTime() - t0) / 1000, 1)} s</td>
              <td className="whitespace-nowrap py-1.5 pr-3 text-fg">{agentLabel[e.agent]}</td>
              <td className={cx("py-1.5 pr-3", e.kind === "error" ? "text-red" : e.kind === "fallback" || e.kind === "retry" ? "text-amber" : "text-fg")}>
                {kindLabel[e.kind]}{e.provider === "deterministic" && e.kind !== "error" ? " (deterministic)" : ""}
              </td>
              <td className="num whitespace-nowrap py-1.5 pr-3 text-right text-fg-muted">{e.duration_ms != null ? secs(e.duration_ms) : ""}</td>
              <td className="py-1.5 text-xs leading-5 text-fg-muted">
                <span className="break-words">{eventDetail(e)}</span>
                {(e.kind === "output" || (e.kind === "tool_call" && Boolean(e.output))) && (
                  <details className="mt-1">
                    <summary className="cursor-pointer text-fg-faint hover:text-fg">Show data</summary>
                    <pre className="mt-1 max-h-60 overflow-auto whitespace-pre-wrap break-all rounded bg-ink p-2 text-2xs text-fg-muted">
                      {typeof e.output === "string" ? e.output : JSON.stringify(e.output, null, 2)}
                    </pre>
                  </details>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
