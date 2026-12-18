"use client";

import { Badge, InlineError } from "@/components/ui/primitives";
import { useResource } from "@/lib/api";
import { ago } from "@/lib/format";

type Entry = {
  provider: string; model: string | null; family: string; licence: string | null; deployment: string; role: string;
  active: boolean; available: boolean; unavailable_reason: string | null; quantisation: string | null;
  native_context: number | null; configured_context: number | null; tool_calling: boolean | null;
  last_successful_invocation: string | null;
  measured: { benchmark?: { pass_rate: number; latency_s: { median: number } | number | null };
    evaluation?: { passed: number; cases: number; workflow_latency_s: { median: number } | null } };
};
type Registry = { configured: { provider: string; model: string | null };
  routing: { will_use: string; model: string | null; reason: string | null }; models: Entry[] };

const yn = (v: boolean | null) => (v === null ? "not verified" : v ? "yes" : "no");

export function ModelRegistry() {
  const { data, error } = useResource<Registry>("/v1/agent/models");
  if (error) return <InlineError error={error} />;
  if (!data) return null;
  return (
    <details className="mt-4 border-t border-line pt-3 text-xs">
      <summary className="cursor-pointer text-fg-muted hover:text-fg">Model registry ({data.models.length} entries)</summary>
      <p className="mt-2 text-fg-muted">
        Runs will use <span className="text-fg">{data.routing.will_use}{data.routing.model ? ` (${data.routing.model})` : ""}</span>.
        {data.routing.reason ? ` ${data.routing.reason}` : " The provider is never switched automatically."}
      </p>
      <div className="mt-2 overflow-x-auto" tabIndex={0} role="region" aria-label="Model registry, scrolls sideways">
        <table className="w-full">
          <caption className="sr-only">Registered models with licence, availability and measured results</caption>
          <thead className="text-left text-fg-faint"><tr>
            <th className="py-1 pr-3 font-normal">Model</th><th className="pr-3 font-normal">Licence</th><th className="pr-3 font-normal">Deployment</th>
            <th className="pr-3 font-normal">Now</th><th className="pr-3 font-normal">Quant / context</th><th className="pr-3 font-normal">Tools</th>
            <th className="pr-3 font-normal">Evaluation</th><th className="font-normal">Last model answer</th></tr></thead>
          <tbody>{data.models.map((m) => (
            <tr key={`${m.provider}-${m.model}`} className="border-t border-line align-top">
              <td className="py-1.5 pr-3"><span className="text-fg">{m.model ?? m.family}</span>{m.active && <Badge tone="info" className="ml-1">configured</Badge>}
                <div className="text-fg-faint">{m.provider} · {m.role}</div></td>
              <td className="pr-3">{m.licence ?? "-"}</td>
              <td className="pr-3">{m.deployment}</td>
              <td className="pr-3"><Badge tone={m.available ? "ok" : "muted"}>{m.available ? "available" : m.unavailable_reason ?? "unavailable"}</Badge></td>
              <td className="num pr-3">{m.quantisation ?? "-"}{m.native_context ? ` / ${m.native_context.toLocaleString()} (using ${m.configured_context?.toLocaleString()})` : ""}</td>
              <td className="pr-3">{yn(m.tool_calling)}</td>
              <td className="num pr-3">{m.measured.evaluation ? `${m.measured.evaluation.passed}/${m.measured.evaluation.cases}, median ${m.measured.evaluation.workflow_latency_s?.median ?? "-"} s` : "-"}</td>
              <td>{m.last_successful_invocation ? ago(m.last_successful_invocation) : "never"}</td>
            </tr>))}</tbody>
        </table>
      </div>
    </details>
  );
}
