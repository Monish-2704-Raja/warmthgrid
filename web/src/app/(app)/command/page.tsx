"use client";

import { DataNote } from "@/components/mode";
import { Check, ExternalLink, Play, Send, ShieldCheck, ShieldX, Square } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { CheckList, EventLog, RobustTable, StepPipeline, WorkflowList, statusLabel, statusTone } from "@/components/agents/parts";
import { Badge, Button, EmptyState, ErrorState, InlineError, Loading, PageHeader, Panel } from "@/components/ui/primitives";
import { api, newKey, useMutation, useResource, useRole } from "@/lib/api";
import { ago, fmt, providerLabel } from "@/lib/format";
import type { AgentEvent, Plan, ProviderStatus, Workflow } from "@/lib/types";

const POLL_MS = 1500;

export default function CommandCentrePage() {
  const role = useRole();
  const isCoord = role === "coordinator" || role === "admin";
  const list = useResource<Workflow[]>("/v1/agent/workflows?limit=20");
  const status = useResource<ProviderStatus>("/v1/agent/status");
  const [picked, setPicked] = useState<string | null>(null);
  const activeId = picked ?? list.data?.[0]?.id ?? null;
  const detail = useResource<{ workflow: Workflow; events: AgentEvent[] }>(activeId ? `/v1/agent/workflows/${activeId}` : null);
  const [goal, setGoal] = useState("");

  const wf = detail.data?.workflow;
  const running = wf?.status === "running" || list.data?.some((w) => w.status === "running");
  const { reload: reloadDetail } = detail;
  const { reload: reloadList } = list;
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => { reloadDetail(); reloadList(); }, POLL_MS);
    return () => clearInterval(t);
  }, [running, reloadDetail, reloadList]);

  const start = useMutation(async () => {
    const { data } = await api<Workflow>("/v1/agent/workflows", { method: "POST", body: { goal: goal.trim() || null } });
    setPicked(data.id);
    return data;
  });

  if (list.error) return <ErrorState error={list.error} retry={list.reload} />;
  const st = status.data;

  return (
    <>
      <PageHeader title="Agent command centre"
        lede="Four agents plan, check and explain tonight's allocation. The optimiser sets every quantity, the Verifier's code checks decide whether the plan stands, and only you can approve it. Everything below is read from recorded execution events." />

      <div className="grid gap-4 xl:grid-cols-[18rem_minmax(0,1fr)]">
        <div className="space-y-4">
          <Panel title="Start a run" description={st ? `${st.model ?? "No model"} on ${providerLabel[st.provider] ?? st.provider}${st.available ? "" : `: unavailable, steps will use deterministic fallbacks`}` : "Checking the model"}>
            <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); start.run(); }}>
              <div>
                <label htmlFor="goal" className="text-xs font-medium text-fg-muted">Goal for this run (optional)</label>
                <input id="goal" value={goal} onChange={(e) => setGoal(e.target.value)} maxLength={300} disabled={!isCoord}
                  placeholder="For example: focus on street sites tonight"
                  className="mt-1 h-9 w-full rounded-md border border-line-strong bg-ink px-2.5 text-sm text-fg placeholder:text-fg-faint focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald/60 disabled:opacity-60" />
              </div>
              <Button type="submit" variant="primary" className="w-full" pending={start.pending} disabled={!isCoord || Boolean(running)}>
                <Play aria-hidden className="size-4" />Run agents
              </Button>
              <InlineError error={start.error} />
              {!isCoord && <p className="text-xs text-fg-muted">Only a coordinator can start a run.</p>}
              {isCoord && running && <p className="text-xs text-fg-muted">One run at a time. This one updates as each step finishes.</p>}
            </form>
          </Panel>
          <Panel title="History" description="Last 20 runs">
            {!list.data ? <Loading rows={4} /> : list.data.length === 0
              ? <p className="text-sm text-fg-muted">No runs yet.</p>
              : <WorkflowList items={list.data} active={activeId} onSelect={setPicked} />}
          </Panel>
        </div>

        <div className="min-w-0 space-y-4">
          {!activeId ? (
            <EmptyState title="No agent runs yet">
              Start a run to see each agent&rsquo;s tool calls, outputs and the Verifier&rsquo;s checks here.
            </EmptyState>
          ) : detail.error ? <ErrorState error={detail.error} retry={detail.reload} /> : !wf || !detail.data ? <Loading rows={5} /> : (
            <WorkflowDetail wf={wf} events={detail.data.events} isCoord={isCoord} />
          )}
        </div>
      </div>
      <DataNote live="Agent runs use the same real records. Nothing moves until a coordinator approves a plan.">Agent runs use the simulated pilot dataset. Nothing moves until a coordinator approves a plan.</DataNote>
    </>
  );
}

function WorkflowDetail({ wf, events, isCoord }: { wf: Workflow; events: AgentEvent[]; isCoord: boolean }) {
  const cancel = useMutation(() => api(`/v1/agent/workflows/${wf.id}/cancel`, { method: "POST" }));
  const v = wf.verification;
  const outputs = useMemo(() => Object.fromEntries(wf.steps.map((s) => [s.step, s.output ?? {}])), [wf.steps]);
  const brief = outputs.field_intelligence as { weather_summary?: string; data_warnings?: string[]; conflicts?: string[] } | undefined;
  const summary = outputs.optimiser as { summary?: string; key_points?: string[] } | undefined;

  return (
    <>
      <Panel title={<span className="flex flex-wrap items-center gap-2"><span className="num">{wf.id}</span><Badge tone={statusTone[wf.status]}>{statusLabel[wf.status]}</Badge></span>}
        description={`Started ${ago(wf.created_at)} by ${wf.created_by}, ${wf.model ?? "no model"} on ${providerLabel[wf.provider] ?? wf.provider}, scenario ${wf.scenario_id}${wf.duration_ms != null ? `, ${fmt(wf.duration_ms / 1000, 1)} s` : ""}`}
        action={wf.status === "running" && isCoord
          ? <Button size="sm" variant="danger" onClick={() => cancel.run()} pending={cancel.pending}><Square aria-hidden className="size-3.5" />Cancel run</Button>
          : undefined}>
        <div aria-live="polite" className="space-y-3">
          <StepPipeline wf={wf} events={events} />
          {wf.request.goal && <p className="text-xs text-fg-muted">Goal: {wf.request.goal}</p>}
          {wf.plan && <p className="text-xs text-fg-muted">Supervisor: {wf.plan.rationale}</p>}
          {wf.error && <p role="alert" className="text-sm text-red">{wf.error}</p>}
          <InlineError error={cancel.error} />
        </div>
      </Panel>

      {v && (
        <div className="grid gap-4 2xl:grid-cols-2">
          <Panel title="Decision" description="The verdict comes from code checks. Model text cannot change it.">
            <Decision wf={wf} isCoord={isCoord} />
            {v.model_comment && (
              <div className="mt-4 border-t border-line pt-3">
                <p className="text-xs font-medium text-fg-muted">Verifier comment{wf.steps.find((s) => s.step === "verifier")?.mode === "deterministic" ? " (deterministic)" : ""}</p>
                <p className="mt-1 text-sm text-fg">{v.model_comment.comment}</p>
                {v.model_comment.concerns.length > 0 && (
                  <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs leading-5 text-fg-muted">{v.model_comment.concerns.map((c) => <li key={c}>{c}</li>)}</ul>
                )}
              </div>
            )}
          </Panel>
          <Panel title="Checks" description={`${v.checks.filter((c) => c.passed).length} of ${v.checks.length} passed`}>
            <CheckList checks={v.checks} />
          </Panel>
        </div>
      )}

      {(summary?.summary || brief?.weather_summary) && (
        <Panel title="What the agents reported"
          description={v && !v.explanation_reliable ? "The Verifier found claims it could not support. Read the checks before relying on this text." : "Model text, checked against the data by the Verifier."}>
          <div className="grid gap-4 lg:grid-cols-2">
            {brief?.weather_summary && (
              <div>
                <p className="text-xs font-medium text-fg-muted">Field intelligence</p>
                <p className="mt-1 text-sm text-fg">{brief.weather_summary}</p>
                {(brief.data_warnings?.length ?? 0) + (brief.conflicts?.length ?? 0) > 0 && (
                  <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs leading-5 text-fg-muted">
                    {[...(brief.data_warnings ?? []), ...(brief.conflicts ?? [])].slice(0, 8).map((w) => <li key={w}>{w}</li>)}
                  </ul>
                )}
              </div>
            )}
            {summary?.summary && (
              <div>
                <p className="text-xs font-medium text-fg-muted">Optimiser</p>
                <p className="mt-1 text-sm text-fg">{summary.summary}</p>
                {(summary.key_points?.length ?? 0) > 0 && (
                  <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs leading-5 text-fg-muted">{summary.key_points!.map((k) => <li key={k}>{k}</li>)}</ul>
                )}
              </div>
            )}
          </div>
        </Panel>
      )}

      {wf.robust && (
        <Panel title="Plans tested at low, base and high demand"
          description="Severity-weighted coverage. Demand levels are stated assumptions, not forecasts.">
          <RobustTable r={wf.robust} />
        </Panel>
      )}

      <Panel title="Execution events" description={`${events.length} recorded, in order`}>
        {events.length === 0 ? <p className="text-sm text-fg-muted">Waiting for the first event.</p> : <EventLog wf={wf} events={events} />}
      </Panel>
    </>
  );
}

function Decision({ wf, isCoord }: { wf: Workflow; isCoord: boolean }) {
  const v = wf.verification!;
  const plan = useResource<Plan>(wf.dispatch_plan_id ? `/v1/dispatches/${wf.dispatch_plan_id}` : null);
  const key = useRef<string | null>(null);
  const propose = useMutation(() => api<Plan>(`/v1/agent/workflows/${wf.id}/propose`, { method: "POST" }));
  const approve = useMutation((p: Plan) => {
    key.current ??= newKey();
    return api<Plan>(`/v1/dispatches/${p.id}/approve`, { method: "POST", body: { note: `Approved from agent run ${wf.id}` }, ifMatch: p.version, idempotencyKey: key.current });
  });
  const failedErrors = v.checks.filter((c) => !c.passed && c.severity === "error" && (c.scope === "plan" || c.scope === "resource"));
  const p = plan.data;

  return (
    <div className="space-y-3">
      <div className="flex items-start gap-2.5">
        {v.verdict === "reject" ? <ShieldX aria-hidden className="mt-0.5 size-5 shrink-0 text-red" /> : <ShieldCheck aria-hidden className={v.verdict === "pass" ? "mt-0.5 size-5 shrink-0 text-emerald-strong" : "mt-0.5 size-5 shrink-0 text-amber"} />}
        <div className="text-sm">
          <p className="font-medium text-fg">
            {v.verdict === "reject" ? "Rejected: this plan cannot be dispatched" : v.verdict === "warn" ? "The plan passes every hard check, with warnings" : "The plan passes every check"}
          </p>
          <p className="text-fg-muted">
            {v.verdict === "reject"
              ? `${failedErrors.length} plan check${failedErrors.length === 1 ? "" : "s"} failed. Run the agents again after fixing the inputs.`
              : `Run ${wf.run_id}${wf.robust ? `, solved for ${wf.robust.candidates.find((c) => c.id === wf.robust!.recommended)?.solved_at ?? "base"} demand` : ""}.`}
          </p>
        </div>
      </div>

      {v.verdict !== "reject" && !wf.dispatch_plan_id && (
        <div className="space-y-1">
          <Button variant="primary" onClick={() => propose.run()} pending={propose.pending} disabled={!isCoord}>
            <Send aria-hidden className="size-4" />Propose dispatch plan
          </Button>
          <p className="text-xs text-fg-muted">Creates a proposed plan from this run. The checks are run again against current stock first.</p>
          <InlineError error={propose.error} />
        </div>
      )}

      {wf.dispatch_plan_id && (
        <div className="space-y-2 rounded-md border border-line p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm text-fg">Plan <span className="num">{wf.dispatch_plan_id}</span> {p && <Badge tone={p.status === "PROPOSED" ? "info" : p.status === "REJECTED" || p.status === "CANCELLED" ? "muted" : "ok"}>{p.status.replace("_", " ").toLowerCase()}</Badge>}</p>
            <Link href="/dispatch" className="inline-flex items-center gap-1 text-xs text-fg-muted underline-offset-2 hover:text-fg hover:underline">Open in dispatch<ExternalLink aria-hidden className="size-3" /></Link>
          </div>
          {p?.status === "PROPOSED" && (
            <>
              <Button variant="primary" onClick={() => approve.run(p)} pending={approve.pending} disabled={!isCoord}>
                <Check aria-hidden className="size-4" />Approve plan
              </Button>
              <p className="text-xs text-fg-muted">
                {p.lines.length} movements, {fmt(p.lines.reduce((s, l) => s + l.quantity, 0))} blankets. Your approval is recorded in the audit log; agents cannot approve.
              </p>
            </>
          )}
          {p && p.status !== "PROPOSED" && p.reviewed_by && <p className="text-xs text-fg-muted">Reviewed by {p.reviewed_by} {ago(p.reviewed_at)}.</p>}
          <InlineError error={approve.error} />
        </div>
      )}
      {!isCoord && <p className="text-xs text-fg-muted">Only a coordinator can propose or approve a plan.</p>}
    </div>
  );
}
