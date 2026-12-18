"use client";

import { RefreshCw } from "lucide-react";
import { Badge, Button, InlineError, Loading, Panel, ProvTag, Stat } from "@/components/ui/primitives";
import { api, invalidate, useMutation, useResource, useRole } from "@/lib/api";
import { ago } from "@/lib/format";
import type { AlertsResponse, CloudOperations, DelhiAlert, OpsMetrics, ScheduledRun, SourceHealth, SourceStatus } from "@/lib/types";

const statusTone: Record<SourceStatus, "ok" | "warn" | "crit" | "muted"> = {
  HEALTHY: "ok", DEGRADED: "warn", STALE: "warn", FAILING: "crit", DISABLED: "muted", NEVER_RUN: "muted",
};
const statusLabel: Record<SourceStatus, string> = {
  HEALTHY: "Healthy", DEGRADED: "Degraded", STALE: "Stale", FAILING: "Failing", DISABLED: "Off", NEVER_RUN: "Not yet run",
};

function every(s: number) {
  return s >= 3600 ? `every ${Math.round(s / 3600)} h` : `every ${Math.round(s / 60)} min`;
}

function RefreshButton({ src }: { src: SourceHealth }) {
  const role = useRole();
  const m = useMutation(() => api(`/v1/sources/${src.id}/refresh`, { method: "POST" }).then(() => invalidate()));
  const allowed = role === "coordinator" || role === "admin";
  return (
    <div className="text-right">
      <Button size="sm" onClick={() => m.run()} pending={m.pending} disabled={!allowed || !src.enabled}
        title={!allowed ? "Coordinator only" : !src.enabled ? src.disabled_reason ?? "Off" : `Refresh ${src.name} now`}>
        <RefreshCw aria-hidden className="size-3.5" />Refresh
      </Button>
      <InlineError error={m.error} />
    </div>
  );
}

export function SourcesPanel() {
  const { data } = useResource<SourceHealth[]>("/v1/sources");
  return (
    <Panel title="External sources" description="Every refresh is recorded. A failed refresh never makes old data look current." bodyClassName="relative overflow-x-auto p-0">
      {!data ? <div className="p-4"><Loading rows={3} /></div> : (
        <table className="w-full min-w-[760px] text-sm">
          <caption className="sr-only">Health, provenance and last refresh of each external source</caption>
          <thead className="text-left text-xs text-fg-muted">
            <tr className="border-b border-line">
              <th className="px-4 py-2 font-normal">Source</th><th className="px-3 py-2 font-normal">Status</th>
              <th className="px-3 py-2 font-normal">Data</th><th className="px-3 py-2 font-normal">Last refresh</th>
              <th className="px-4 py-2 font-normal"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {data.map((s) => (
              <tr key={s.id} className="border-b border-line align-top last:border-0">
                <td className="px-4 py-2.5">
                  <a href={s.url} target="_blank" rel="noreferrer noopener" className="underline decoration-line-strong underline-offset-2 hover:decoration-fg-muted">{s.name}</a>
                  <span className="block text-xs text-fg-muted">{s.publisher}</span>
                  <span className="block pt-0.5 text-2xs text-fg-faint">{s.terms}</span>
                </td>
                <td className="px-3 py-2.5">
                  <Badge tone={statusTone[s.status]}>{statusLabel[s.status]}</Badge>
                  <span className="block pt-1 text-2xs text-fg-faint">{s.enabled ? every(s.schedule_s) : s.disabled_reason}</span>
                </td>
                <td className="px-3 py-2.5">
                  <ProvTag p={s.provenance} />
                  <span className="block pt-1 text-2xs text-fg-faint">{s.fetched_at ? `fetched ${ago(s.fetched_at)}` : "never fetched"}</span>
                  {s.source_time && <span className="block text-2xs text-fg-faint">source time {ago(s.source_time)}</span>}
                </td>
                <td className="px-3 py-2.5 text-xs">
                  {s.last_refresh ? (
                    <>
                      <span className={s.last_refresh.ok ? "text-fg" : "text-amber"}>{s.last_refresh.outcome === "updated" ? "Updated" : s.last_refresh.outcome === "error" ? "Failed" : s.last_refresh.outcome === "disabled" ? "Skipped (off)" : "Unchanged"}</span>
                      <span className="text-fg-muted">, {ago(s.last_refresh.started_at)}{s.last_refresh.items !== null ? `, ${s.last_refresh.items} ${s.last_refresh.items === 1 ? "item" : "items"}` : ""}</span>
                      {s.last_error && <span className="block pt-0.5 text-amber">{s.last_error}</span>}
                    </>
                  ) : <span className="text-fg-muted">None yet</span>}
                </td>
                <td className="px-4 py-2.5"><RefreshButton src={s} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}

const relevanceLabel: Record<DelhiAlert["relevance"], string> = { cold: "Cold warning", related: "Related", other: "Other hazard" };

export function AlertsPanel() {
  const { data } = useResource<AlertsResponse>("/v1/alerts");
  const live = data?.alerts.filter((a) => a.active) ?? [];
  return (
    <Panel title="Official alerts for Delhi" description="NDMA SACHET (CAP). Only alerts whose own area is Delhi; the type comes from the alert, never guessed.">
      {!data ? <Loading rows={2} /> : (
        <>
          <p className="mb-3 flex flex-wrap items-center gap-2 text-xs text-fg-muted">
            <ProvTag p={data.source.provenance} />
            {data.source.fetched_at ? `Checked ${ago(data.source.fetched_at)}` : "Not checked yet"}
            {data.checked_feed_items !== null && `, ${data.checked_feed_items} national alerts read`}
            {data.unchecked_items ? <span className="text-amber">, {data.unchecked_items} not read yet</span> : null}
          </p>
          {data.alerts.length === 0 ? (
            <p className="text-sm text-fg-muted">{data.source.fetched_at ? "No current SACHET alert names Delhi." : "No data: the alert source has not been refreshed."}</p>
          ) : (
            <ul className="space-y-3">
              {data.alerts.map((a) => (
                <li key={a.identifier} className="border-b border-line pb-3 last:border-0 last:pb-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge tone={a.relevance === "cold" ? "crit" : a.relevance === "related" ? "warn" : "muted"}>{relevanceLabel[a.relevance]}</Badge>
                    <span className="text-sm">{a.event}</span>
                    {!a.active && <Badge>Expired</Badge>}
                  </div>
                  <p className="mt-1 text-sm text-fg-muted">{a.headline}</p>
                  <p className="mt-0.5 text-2xs text-fg-faint">{a.sender}, sent {ago(a.sent)}{a.expires ? `, until ${new Date(a.expires).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short" })}` : ""}. {a.areas.join("; ")}</p>
                </li>
              ))}
            </ul>
          )}
          {live.length > 0 && <p className="mt-3 text-2xs text-fg-faint">{live.length} active now.</p>}
        </>
      )}
    </Panel>
  );
}

const runLabel: Record<ScheduledRun["outcome"], string> = {
  ok: "Refreshed", nothing_due: "Nothing due", ignored: "Ignored", failed: "Failed",
};

/** S3/SNS calls and EventBridge-triggered runs, exactly as recorded by the API. Coordinators and admins only. */
export function CloudPanel() {
  const { data, error } = useResource<CloudOperations>("/v1/cloud/operations");
  const emulated = data?.endpoint !== "aws";
  return (
    <Panel title="AWS services"
      description={data ? (emulated ? `Emulated by LocalStack at ${data.endpoint} on this machine. Nothing here is real AWS.` : "Calls to AWS from this deployment.") : undefined}>
      {error ? <InlineError error={error} /> : !data ? <Loading rows={2} /> : !data.bucket && !data.topic && !data.eventbridge ? (
        <p className="text-sm text-fg-muted">No S3 bucket, SNS topic or EventBridge schedule is configured for this server.</p>
      ) : (
        <div className="grid gap-5 lg:grid-cols-2">
          <section aria-labelledby="eb-runs">
            <h3 id="eb-runs" className="text-xs text-fg-muted">EventBridge schedule{data.eventbridge ? `: ${data.eventbridge.rule}` : ""}</h3>
            {!data.eventbridge ? <p className="mt-2 text-sm text-fg-muted">Not connected on this server.</p>
              : data.eventbridge.runs.length === 0 ? <p className="mt-2 text-sm text-fg-muted">No scheduled event received yet.</p> : (
              <ul className="mt-2 space-y-2">
                {data.eventbridge.runs.slice(0, 6).map((r) => (
                  <li key={r.message_id} className="text-sm">
                    <Badge tone={r.outcome === "ok" ? "ok" : r.outcome === "failed" ? "crit" : r.outcome === "ignored" ? "warn" : "muted"}>{runLabel[r.outcome]}</Badge>
                    <span className="ml-2 text-fg-muted">{ago(r.received_at)}</span>
                    <span className="block pt-0.5 text-2xs text-fg-faint">
                      {r.outcome === "ok" && r.sources ? r.sources.map((x) => `${x.source} ${x.outcome}`).join(", ")
                        : r.outcome === "nothing_due" ? "No source was due, so no snapshot or alert."
                        : r.error ?? r.reason ?? ""}
                      {r.dropped ? " Dropped after 3 attempts." : ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section aria-labelledby="cloud-calls">
            <h3 id="cloud-calls" className="text-xs text-fg-muted">S3 and SNS calls</h3>
            {data.operations.length === 0 ? <p className="mt-2 text-sm text-fg-muted">None since this server started.</p> : (
              <ul className="mt-2 space-y-2">
                {data.operations.slice(0, 6).map((o) => (
                  <li key={`${o.at}-${o.target}`} className="text-sm">
                    <span className={o.ok ? "text-fg" : "text-amber"}>{o.service.toUpperCase()} {o.operation}</span>
                    <span className="ml-2 text-fg-muted">{ago(o.at)}</span>
                    <span className="block break-all pt-0.5 text-2xs text-fg-faint">{o.ok ? o.target.replace(/^arn:aws:sns:[^:]+:\d+:/, "topic ") : o.error}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      )}
    </Panel>
  );
}

function uptime(s: number) {
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min`;
  if (s < 86400) return `${Math.round(s / 3600)} h`;
  return `${Math.round(s / 86400)} d`;
}

/** Request rate, errors and latency measured by this API server, plus sign-in refusals and agent runs. */
export function OpsPanel() {
  const { data, error } = useResource<OpsMetrics>("/v1/ops/metrics");
  const refused = data?.events["auth.rate_limited"] ?? 0;
  const runs = data ? Object.values(data.agent_workflows_last_100).reduce((a, b) => a + b, 0) : 0;
  const failedRuns = data ? (data.agent_workflows_last_100.failed ?? 0) + (data.agent_workflows_last_100.rejected ?? 0) : 0;
  return (
    <Panel title="Server health"
      description={data ? `Measured by this API server over the last ${uptime(data.uptime_s)}. Counts reset when it restarts.` : undefined}
      bodyClassName="p-0">
      {error ? <div className="p-4"><InlineError error={error} /></div> : !data ? <div className="p-4"><Loading rows={2} /></div> : (
        <>
          <dl className="grid grid-cols-2 gap-4 border-b border-line p-4 sm:grid-cols-4">
            <Stat label="Requests" value={data.requests} />
            <Stat label="Server errors" value={data.errors_5xx} tone={data.errors_5xx ? "crit" : undefined}
              hint={data.requests ? `${(data.error_rate * 100).toFixed(2)} % of requests` : undefined} />
            <Stat label="Sign-ins refused" value={refused} tone={refused ? "warn" : undefined}
              hint={data.sign_in_limiter.shared ? (data.sign_in_limiter.degraded ? "Shared limit unavailable" : "Limit shared by all servers") : "Limit counted on this server"} />
            <Stat label="Agent runs" value={runs} tone={failedRuns ? "warn" : undefined}
              hint={failedRuns ? `${failedRuns} failed or rejected` : "Last 100"} />
          </dl>
          <div className="relative overflow-x-auto">
            <table className="w-full min-w-[560px] text-sm">
              <caption className="sr-only">Busiest API routes with request counts and response times</caption>
              <thead className="text-left text-xs text-fg-muted">
                <tr className="border-b border-line">
                  <th className="px-4 py-2 font-normal">Route</th><th className="px-3 py-2 text-right font-normal">Requests</th>
                  <th className="px-3 py-2 text-right font-normal">Errors</th><th className="px-3 py-2 text-right font-normal">Median</th>
                  <th className="px-4 py-2 text-right font-normal">95th percentile</th>
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {data.routes.slice(0, 8).map((r) => (
                  <tr key={`${r.method} ${r.route}`} className="border-b border-line last:border-0">
                    <td className="px-4 py-2"><span className="text-fg-muted">{r.method}</span> {r.route.replace(/^\/v1/, "")}</td>
                    <td className="px-3 py-2 text-right">{r.requests.toLocaleString()}</td>
                    <td className={r.errors_5xx ? "px-3 py-2 text-right text-red" : "px-3 py-2 text-right text-fg-muted"}>{r.errors_5xx}</td>
                    <td className="px-3 py-2 text-right">{r.p50_ms ?? "–"} ms</td>
                    <td className="px-4 py-2 text-right">{r.p95_ms ?? "–"} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Panel>
  );
}
