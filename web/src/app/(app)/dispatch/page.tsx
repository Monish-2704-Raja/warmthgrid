"use client";

import { Check, PackageCheck, Truck, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { Badge, Button, EmptyState, ErrorState, InlineError, Loading, PageHeader, Panel, cx } from "@/components/ui/primitives";
import { api, newKey, useMutation, useResource, useRole } from "@/lib/api";
import { ago, clock } from "@/lib/format";
import { MovementList, resName } from "@/components/resources";
import type { AuditEvent, DispatchLine, Plan, PlanStatus } from "@/lib/types";

const STEPS: { label: string; done: PlanStatus[] }[] = [
  { label: "Proposed", done: ["PROPOSED", "APPROVED", "DISPATCHED", "PARTIALLY_DELIVERED", "COMPLETED"] },
  { label: "Approved by coordinator", done: ["APPROVED", "DISPATCHED", "PARTIALLY_DELIVERED", "COMPLETED"] },
  { label: "Instructions issued", done: ["DISPATCHED", "PARTIALLY_DELIVERED", "COMPLETED"] },
  { label: "All deliveries confirmed", done: ["COMPLETED"] },
];
const statusTone: Record<PlanStatus, "ok" | "warn" | "crit" | "info" | "muted"> = {
  PROPOSED: "warn", APPROVED: "info", DISPATCHED: "info", PARTIALLY_DELIVERED: "info", COMPLETED: "ok", REJECTED: "crit", CANCELLED: "muted",
};
const pretty = (s: string) => s.replaceAll("_", " ").toLowerCase();

const openQty = (l: DispatchLine) => l.status === "IN_TRANSIT" ? l.quantity : (l.status === "SHORT" || l.status === "FAILED")
  ? l.quantity - (l.delivered_quantity ?? 0) - (l.received_damaged ?? 0) - l.reconciled.reduce((s, r) => s + r.quantity, 0) : 0;

function ReconcileForm({ plan, line }: { plan: Plan; line: DispatchLine }) {
  const open = openQty(line);
  const [outcome, setOutcome] = useState<"RETURNED" | "LOST">("RETURNED");
  const [qty, setQty] = useState(String(open));
  const [note, setNote] = useState("");
  const key = useRef(newKey());
  const m = useMutation(() => api<Plan>(`/v1/dispatches/${plan.id}/lines/${line.id}/reconcile`, {
    method: "POST", body: { outcome, quantity: Number(qty), note }, idempotencyKey: key.current,
  }));
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 text-xs">
      <span className="text-amber"><span className="num">{open}</span> missing items still open.</span>
      <label className="sr-only" htmlFor={`o-${line.id}`}>Outcome for {line.id}</label>
      <select id={`o-${line.id}`} value={outcome} onChange={(e) => setOutcome(e.target.value as "RETURNED" | "LOST")} className="h-7 rounded-md border border-line-strong bg-ink px-1.5">
        <option value="RETURNED">Returned to source</option><option value="LOST">Lost</option>
      </select>
      <label className="sr-only" htmlFor={`rq-${line.id}`}>Quantity to reconcile on {line.id}</label>
      <input id={`rq-${line.id}`} type="number" min={1} max={open} value={qty} onChange={(e) => setQty(e.target.value)} className="num h-7 w-16 rounded-md border border-line-strong bg-ink px-1.5 text-right" />
      <label className="sr-only" htmlFor={`rn-${line.id}`}>Reason for {line.id}</label>
      <input id={`rn-${line.id}`} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Reason (required)" maxLength={500} className="h-7 w-44 rounded-md border border-line-strong bg-ink px-1.5" />
      <Button size="sm" onClick={() => m.run()} pending={m.pending} disabled={note.trim().length < 3 || qty === ""}>Reconcile</Button>
      <InlineError error={m.error} />
    </div>
  );
}

function DeliveryRow({ plan, line, canConfirm, isCoord }: { plan: Plan; line: DispatchLine; canConfirm: boolean; isCoord: boolean }) {
  const [qty, setQty] = useState(String(line.quantity));
  const [damaged, setDamaged] = useState("0");
  const key = useRef(newKey());
  const item = plan.ledger ? resName(line.resource_id).toLowerCase() : "blankets";
  const m = useMutation(() => api<Plan>(`/v1/dispatches/${plan.id}/lines/${line.id}/deliveries`, {
    method: "POST", body: { delivered_quantity: Number(qty), received_damaged: plan.ledger ? Number(damaged) : 0 }, idempotencyKey: key.current,
  }));
  const tone = line.status === "DELIVERED" ? "ok" : line.status === "CANCELLED" ? "muted" : line.status === "SHORT" || line.status === "FAILED" ? "warn" : "info";
  return (
    <li className="grid gap-2 border-b border-line px-4 py-3 last:border-0 sm:grid-cols-[1fr_auto] sm:items-center">
      <div className="min-w-0">
        <p className="text-sm"><span className="text-fg-muted">{line.id}</span> {line.source_name} <span className="text-fg-faint">to</span> {line.destination_name}</p>
        <p className="text-xs text-fg-muted"><span className="num">{line.quantity}</span> {item}, about {line.distance_km.toFixed(1)} km by road{line.status === "IN_TRANSIT" ? ". Count on arrival and confirm." : ""}</p>
        {(line.status === "DELIVERED" || line.status === "SHORT") && <p className="mt-0.5 text-xs text-emerald-strong">{plan.ledger ? "Received" : "Delivered"} <span className="num">{line.delivered_quantity}</span>{plan.ledger ? " usable" : ""}{line.received_damaged ? <>, <span className="num">{line.received_damaged}</span> damaged (quarantined)</> : null} at {clock(line.delivered_at!)} IST, confirmed by {line.confirmed_by}</p>}
        {line.discrepancy && <p className="mt-0.5 text-xs text-amber">Discrepancy: {line.discrepancy}</p>}
        {line.reconciled.map((r) => <p key={r.at} className="text-xs text-fg-muted">{r.outcome.toLowerCase()} <span className="num">{r.quantity}</span> by {r.by}: {r.note}</p>)}
        {plan.ledger && openQty(line) > 0 && line.status !== "IN_TRANSIT" && (isCoord ? <ReconcileForm plan={plan} line={line} /> :
          <p className="mt-1 text-xs text-amber">{openQty(line)} missing items await a coordinator&rsquo;s reconciliation.</p>)}
        <InlineError error={m.error} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {line.status === "IN_TRANSIT" ? (
          <>
            <label className="text-xs text-fg-muted" htmlFor={`q-${line.id}`}>{plan.ledger ? "Good" : <span className="sr-only">Blankets delivered on {line.id}</span>}</label>
            <input id={`q-${line.id}`} type="number" min={0} max={line.quantity} value={qty} onChange={(e) => setQty(e.target.value)} disabled={!canConfirm}
              className="num h-8 w-20 rounded-md border border-line-strong bg-ink px-2 text-right text-sm" />
            {plan.ledger && <>
              <label className="text-xs text-fg-muted" htmlFor={`d-${line.id}`}>Damaged</label>
              <input id={`d-${line.id}`} type="number" min={0} max={line.quantity} value={damaged} onChange={(e) => setDamaged(e.target.value)} disabled={!canConfirm}
                className="num h-8 w-16 rounded-md border border-line-strong bg-ink px-2 text-right text-sm" />
            </>}
            <Button size="sm" variant="primary" onClick={() => m.run()} pending={m.pending} disabled={!canConfirm || qty === ""}><PackageCheck aria-hidden className="size-3.5" />Confirm delivery</Button>
          </>
        ) : <Badge tone={tone}>{pretty(line.status)}</Badge>}
      </div>
    </li>
  );
}

function PlanDetail({ plan }: { plan: Plan }) {
  const role = useRole();
  const isCoord = role === "coordinator" || role === "admin";
  const canConfirm = isCoord || role === "field_volunteer";
  const [note, setNote] = useState("");
  const keys = useRef<Record<string, string>>({});
  const act = useMutation((action: string) => {
    keys.current[action + plan.version] ??= newKey();
    return api<Plan>(`/v1/dispatches/${plan.id}/${action}`, { method: "POST", body: { note: note || null }, ifMatch: plan.version, idempotencyKey: keys.current[action + plan.version] });
  });
  const delivered = plan.lines.filter((l) => l.status === "DELIVERED" || l.status === "SHORT" || l.status === "FAILED");
  const total = plan.lines.reduce((s, l) => s + l.quantity, 0);
  const closed = plan.status === "REJECTED" || plan.status === "CANCELLED";

  return (
    <div className="space-y-4">
      <Panel title={`Plan ${plan.id}`} description={`Proposed by ${plan.created_by} ${ago(plan.created_at)} from run ${plan.run_id}, scenario ${plan.scenario_id}`}
        action={<Badge tone={statusTone[plan.status]}>{pretty(plan.status)}</Badge>}>
        <p className="text-sm text-fg">{plan.summary}</p>
        {!closed && (
          <ol className="mt-4 grid gap-2 sm:grid-cols-4" aria-label="Dispatch progress">
            {STEPS.map((s, i) => {
              const done = s.done.includes(plan.status);
              return (
                <li key={s.label} className={cx("flex items-center gap-2 rounded-md border px-2.5 py-2 text-xs", done ? "border-emerald/30 bg-emerald-wash text-emerald-strong" : "border-line text-fg-muted")}>
                  <span className={cx("grid size-5 shrink-0 place-items-center rounded-full text-2xs", done ? "bg-emerald text-on-accent" : "bg-graphite-2")}>{done ? <Check aria-hidden className="size-3" /> : i + 1}</span>
                  {s.label}<span className="sr-only">{done ? " (done)" : " (pending)"}</span>
                </li>
              );
            })}
          </ol>
        )}
        {plan.reviewed_by && <p className="mt-3 text-xs text-fg-muted">Reviewed by {plan.reviewed_by} at {clock(plan.reviewed_at!)} IST{plan.review_note ? `: “${plan.review_note}”` : ""}</p>}

        {plan.status === "PROPOSED" && (
          <div className="mt-4 space-y-2 border-t border-line pt-4">
            <label htmlFor="review-note" className="block text-xs text-fg-muted">Review note (optional, kept in the audit log)</label>
            <input id="review-note" value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} disabled={!isCoord}
              className="h-9 w-full rounded-md border border-line-strong bg-ink px-2.5 text-sm" placeholder="e.g. Checked stock with Karol Bagh by phone" />
            <div className="flex flex-wrap gap-2">
              <Button variant="primary" onClick={() => act.run("approve")} pending={act.pending} disabled={!isCoord}><Check aria-hidden className="size-4" />Approve plan</Button>
              <Button variant="danger" onClick={() => act.run("reject")} disabled={!isCoord || act.pending}><X aria-hidden className="size-4" />Reject plan</Button>
            </div>
            {!isCoord && <p className="text-xs text-fg-muted">Only a coordinator can approve. The AI agent never approves dispatches.</p>}
          </div>
        )}
        {plan.status === "APPROVED" && (
          <div className="mt-4 flex flex-wrap gap-2 border-t border-line pt-4">
            <Button variant="primary" onClick={() => act.run("issue")} pending={act.pending} disabled={!isCoord}><Truck aria-hidden className="size-4" />Issue dispatch instructions</Button>
            <Button variant="ghost" onClick={() => act.run("cancel")} disabled={!isCoord || act.pending}>Cancel plan</Button>
          </div>
        )}
        <div className="mt-2"><InlineError error={act.error} /></div>
      </Panel>

      <Panel title="Movements" bodyClassName="p-0"
        description={plan.ledger
          ? `${delivered.length} of ${plan.lines.length} confirmed. Approval reserves stock; dispatch takes it out of the source; only received items reach the destination. Missing items stay open until reconciled.`
          : `${delivered.length} of ${plan.lines.length} delivered. Inventory changes only when a delivery is confirmed.`}
        action={<span className="num text-xs text-fg-muted">{total} {plan.ledger ? `items, ${new Set(plan.lines.map((l) => l.resource_id)).size} resources` : "blankets"}</span>}>
        <LineList plan={plan} canConfirm={canConfirm} isCoord={isCoord} />
      </Panel>
      {plan.ledger && (
        <Panel title="Inventory ledger for this plan" description="Immutable stock movements written with each step.">
          <MovementList query={`&plan_id=${plan.id}`} />
        </Panel>
      )}
    </div>
  );
}

function AuditLog({ entityId }: { entityId?: string }) {
  const { data, error } = useResource<AuditEvent[]>(`/v1/audit-events?limit=60${entityId ? `&entity_id=${entityId}` : ""}`);
  if (error) return <ErrorState error={error} />;
  if (!data) return <Loading />;
  if (!data.length) return <p className="text-sm text-fg-muted">No events recorded yet.</p>;
  return (
    <ol className="space-y-3">
      {data.map((e) => (
        <li key={e.id} className="grid grid-cols-[64px_1fr] gap-2 text-xs">
          <time dateTime={e.at} className="num whitespace-nowrap text-fg-faint">{clock(e.at)}</time>
          <div><p className="text-fg">{pretty(e.action.replace(".", " "))} <span className="text-fg-muted">{e.entity_id}</span></p><p className="text-fg-muted">{e.actor} ({pretty(e.role)})</p></div>
        </li>
      ))}
    </ol>
  );
}

const LINE_STATUS: Record<string, string> = { PENDING: "Pending", IN_TRANSIT: "In transit", DELIVERED: "Delivered", SHORT: "Short", FAILED: "Failed", CANCELLED: "Cancelled" };

/** Plan lines, with destination, resource and status filters once a plan is long enough to need them. */
function LineList({ plan, canConfirm, isCoord }: { plan: Plan; canConfirm: boolean; isCoord: boolean }) {
  const [dest, setDest] = useState("");
  const [res, setRes] = useState("");
  const [st, setSt] = useState("");
  const dests = useMemo(() => [...new Map(plan.lines.map((l) => [l.destination_id, l.destination_name])).entries()].sort((a, b) => a[1].localeCompare(b[1])), [plan.lines]);
  const resources = useMemo(() => [...new Set(plan.lines.map((l) => l.resource_id))], [plan.lines]);
  const statuses = useMemo(() => [...new Set(plan.lines.map((l) => l.status))], [plan.lines]);
  const shown = plan.lines.filter((l) => (!dest || l.destination_id === dest) && (!res || l.resource_id === res) && (!st || l.status === st));
  const long = plan.lines.length > 12;
  const sel = "h-7 rounded-md border border-line-strong bg-ink px-2 text-xs text-fg";
  return (
    <>
      {long && (
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-2.5 text-xs text-fg-muted">
          <label htmlFor="line-dest" className="flex items-center gap-1.5">Destination
            <select id="line-dest" value={dest} onChange={(e) => setDest(e.target.value)} className={sel}>
              <option value="">All ({dests.length})</option>
              {dests.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
            </select></label>
          {resources.length > 1 && <label htmlFor="line-res" className="flex items-center gap-1.5">Resource
            <select id="line-res" value={res} onChange={(e) => setRes(e.target.value)} className={sel}>
              <option value="">All</option>
              {resources.map((r) => <option key={r} value={r}>{resName(r)}</option>)}
            </select></label>}
          <label htmlFor="line-status" className="flex items-center gap-1.5">Status
            <select id="line-status" value={st} onChange={(e) => setSt(e.target.value)} className={sel}>
              <option value="">All</option>
              {statuses.map((x) => <option key={x} value={x}>{LINE_STATUS[x] ?? x}</option>)}
            </select></label>
          <span className="num ml-auto" aria-live="polite">{shown.length} of {plan.lines.length} lines</span>
        </div>
      )}
      <ul className={cx(long && "max-h-[70vh] overflow-y-auto")} tabIndex={long ? 0 : undefined} aria-label={long ? "Plan lines" : undefined}>
        {shown.map((l) => <DeliveryRow key={l.id + l.status + l.reconciled.length} plan={plan} line={l} canConfirm={canConfirm} isCoord={isCoord} />)}
      </ul>
      {!shown.length && <p className="p-4 text-sm text-fg-muted">No lines match these filters.</p>}
    </>
  );
}

export default function DispatchPage() {
  const { data, error, reload } = useResource<Plan[]>("/v1/dispatches?limit=50");
  const [sel, setSel] = useState<string | null>(null);
  const active = useMemo(() => data?.find((p) => p.id === sel) ?? data?.[0], [data, sel]);
  useEffect(() => { if (!sel && data?.[0]) setSel(data[0].id); }, [data, sel]);

  if (error) return <ErrorState error={error} retry={reload} />;
  return (
    <>
      <PageHeader title="Dispatch" lede="Every plan needs a coordinator's approval before instructions go out. Stock moves only when the receiving team confirms delivery." />
      {!data ? <Loading rows={6} /> : !data.length ? (
        <EmptyState title="No dispatch plans yet" action={<Link href="/optimiser" className="text-sm text-emerald-strong underline underline-offset-2">Open the optimiser</Link>}>
          Run the optimiser and propose a plan to start tonight&rsquo;s dispatch.
        </EmptyState>
      ) : (
        <div className="grid gap-4 xl:grid-cols-[280px_1fr_300px]">
          <Panel title="Plans" bodyClassName="p-1.5">
            <ul>
              {data.map((p) => (
                <li key={p.id}>
                  <button onClick={() => setSel(p.id)} aria-current={active?.id === p.id || undefined}
                    className={cx("w-full rounded-md px-2.5 py-2 text-left", active?.id === p.id ? "bg-graphite-2" : "hover:bg-graphite-2/60")}>
                    <span className="flex items-center justify-between gap-2 text-sm"><span className="num truncate">{p.id}</span><Badge tone={statusTone[p.status]}>{pretty(p.status)}</Badge></span>
                    <span className="block text-xs text-fg-muted">{p.lines.length} movements, {ago(p.created_at)}</span>
                  </button>
                </li>
              ))}
            </ul>
          </Panel>
          {active && <PlanDetail plan={active} />}
          <Panel title="Audit history" description={active ? `Events for ${active.id}` : undefined}>
            <AuditLog entityId={active?.id} />
          </Panel>
        </div>
      )}
    </>
  );
}
