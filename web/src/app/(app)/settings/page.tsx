"use client";

import { ModelRegistry } from "@/components/model-registry";
import { Monitor, Moon, RotateCcw, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge, Button, ErrorState, InlineError, Loading, PageHeader, Panel, cx } from "@/components/ui/primitives";
import { api, useMutation, useResource, useRole } from "@/lib/api";
import { setPref, useThemePref, type ThemePref } from "@/lib/theme";
import { providerLabel } from "@/lib/format";
import type { OpSettings, ProviderStatus, Scenario, Severity } from "@/lib/types";

const SEV: Severity[] = ["NORMAL", "COLD", "SEVERE"];

function NumField({ id, label, hint, value, onChange, step = 1, min, max, disabled }: {
  id: string; label: string; hint?: string; value: number; onChange: (v: number) => void; step?: number; min?: number; max?: number; disabled?: boolean;
}) {
  return (
    <div>
      <label htmlFor={id} className="block text-xs text-fg-muted">{label}</label>
      <input id={id} type="number" step={step} min={min} max={max} value={value} disabled={disabled}
        onChange={(e) => onChange(e.target.value === "" ? 0 : Number(e.target.value))}
        className="num mt-1 h-9 w-full rounded-md border border-line-strong bg-ink px-2.5 text-sm disabled:text-fg-faint" />
      {hint && <p className="mt-1 text-2xs text-fg-faint">{hint}</p>}
    </div>
  );
}

function Scenarios({ canEdit }: { canEdit: boolean }) {
  const { data } = useResource<{ active: string; items: Scenario[] }>("/v1/scenarios");
  const m = useMutation((id: string) => api("/v1/scenario", { method: "PUT", body: { scenario_id: id } }));
  if (!data) return <Loading />;
  return (
    <div role="radiogroup" aria-label="Winter scenario" className="grid gap-2 sm:grid-cols-2">
      {data.items.map((s) => {
        const on = data.active === s.id;
        return (
          <button key={s.id} role="radio" aria-checked={on} disabled={!canEdit || m.pending} onClick={() => m.run(s.id)}
            className={cx("rounded-md border p-3 text-left transition-colors disabled:cursor-not-allowed", on ? "border-emerald/50 bg-emerald-wash" : "border-line hover:border-line-strong hover:bg-graphite-2")}>
            <span className="flex items-center justify-between gap-2 text-sm font-medium">{s.name}{s.simulated_weather ? <Badge tone="warn">simulated</Badge> : <Badge tone="ok">live</Badge>}</span>
            <span className="mt-1 block text-xs leading-5 text-fg-muted">{s.description}</span>
          </button>
        );
      })}
      <InlineError error={m.error} />
    </div>
  );
}

const THEMES: { id: ThemePref; label: string; icon: typeof Sun }[] = [
  { id: "dark", label: "Dark", icon: Moon }, { id: "light", label: "Light", icon: Sun }, { id: "system", label: "Match system", icon: Monitor },
];

function Appearance() {
  const pref = useThemePref();
  return (
    <div role="radiogroup" aria-label="Theme" className="grid grid-cols-3 gap-2">
      {THEMES.map(({ id, label, icon: Icon }) => (
        <button key={id} role="radio" aria-checked={pref === id} onClick={() => setPref(id)}
          className={cx("flex h-10 items-center justify-center gap-2 rounded-md border text-sm transition-colors", pref === id ? "border-emerald/50 bg-emerald-wash text-fg" : "border-line text-fg-muted hover:border-line-strong hover:bg-graphite-2 hover:text-fg")}>
          <Icon aria-hidden className="size-4" />{label}
        </button>
      ))}
    </div>
  );
}

function ModelStatus() {
  const { data, error, reload } = useResource<ProviderStatus>("/v1/agent/status?fresh=true");
  if (error) return <InlineError error={error} />;
  if (!data) return <Loading rows={2} />;
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
      <dt className="text-fg-muted">Provider</dt>
      <dd>{providerLabel[data.provider] ?? data.provider}</dd>
      <dt className="text-fg-muted">Model</dt>
      <dd className="num">{data.model ?? "None"}</dd>
      <dt className="text-fg-muted">Status</dt>
      <dd className="flex flex-wrap items-center gap-2">
        <Badge tone={data.available ? "ok" : "warn"}>{data.available ? "Reachable" : "Unavailable"}</Badge>
        {data.reason && <span className="text-xs text-fg-muted">{data.reason}</span>}
        <button onClick={reload} className="text-xs text-fg-muted underline-offset-2 hover:text-fg hover:underline">Check again</button>
      </dd>
    </dl>
  );
}

export default function SettingsPage() {
  const role = useRole();
  const canEdit = role === "coordinator" || role === "admin";
  const { data, error, reload } = useResource<OpSettings>("/v1/settings");
  const [s, setS] = useState<OpSettings | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => { if (data) setS(data); }, [data]);
  const save = useMutation(async () => { await api("/v1/settings", { method: "PUT", body: s }); setSaved(true); });
  const reset = useMutation(() => api("/v1/admin/reset", { method: "POST" }));

  if (error) return <ErrorState error={error} retry={reload} />;
  const set = <K extends keyof OpSettings>(k: K, v: OpSettings[K]) => { setSaved(false); setS((p) => (p ? { ...p, [k]: v } : p)); };
  const setSurge = (kind: string, sev: Severity, pct: number) => {
    setSaved(false);
    setS((p) => p ? { ...p, surge_pct: { ...p.surge_pct, [kind]: { ...p.surge_pct[kind], [sev]: pct / 100 } } } : p);
  };

  return (
    <>
      <PageHeader title="Settings" lede="Scenario simulator, planning assumptions and access. Every change is written to the audit log." />
      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Winter scenario simulator" description="Switching the scenario recalculates weather, demand, gaps, priorities and the map. Run the optimiser again afterwards.">
          <Scenarios canEdit={canEdit} />
        </Panel>

        <div className="space-y-4">
          <Panel title="Language model" description="Models explain and check plans. They never set quantities, change stock or approve dispatches. When the model is unavailable, explanations are deterministic and labelled.">
            <ModelStatus />
            <ModelRegistry />
          </Panel>
          <Panel title="Appearance" description="Applies to this browser only.">
            <Appearance />
          </Panel>
          <Panel title="Pilot dataset" description="Restores the simulated Delhi pilot locations and stock. Accounts, messages and the audit history are kept.">
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="danger" onClick={() => { if (confirm("Restore the simulated pilot dataset? Optimisation runs, dispatch plans and field reports will be cleared. Accounts, messages and the audit history are kept.")) reset.run(); }} pending={reset.pending} disabled={role !== "admin"}>
                <RotateCcw aria-hidden className="size-4" />Restore pilot data
              </Button>
              {reset.error ? <InlineError error={reset.error} /> : <span className="text-xs text-fg-muted">{role === "admin" ? "Recorded in the audit log." : "Administrators only."}</span>}
            </div>
          </Panel>
        </div>
      </div>

      <Panel className="mt-4" title="Planning assumptions" description="Prototype values. Change them to match your organisation's field experience.">
        {!s ? <Loading /> : (
          <form onSubmit={(e) => { e.preventDefault(); save.run(); }} className="space-y-6">
            <fieldset>
              <legend className="mb-2 text-sm font-medium">Scenario adjustment: extra people expected, by weather class</legend>
              <div className="grid gap-4 sm:grid-cols-2">
                {(["street", "shelter"] as const).map((kind) => (
                  <div key={kind} className="grid grid-cols-3 gap-2">
                    {SEV.map((sev) => <NumField key={sev} id={`${kind}-${sev}`} label={`${kind === "street" ? "Street" : "Shelter"}, ${sev.toLowerCase()} (%)`} value={Math.round(s.surge_pct[kind][sev] * 100)} min={0} max={200} onChange={(v) => setSurge(kind, sev, v)} disabled={!canEdit} />)}
                  </div>
                ))}
              </div>
            </fieldset>
            <fieldset className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <legend className="mb-2 text-sm font-medium">Optimiser</legend>
              <NumField id="phi" label="Fairness floor φ" hint="Share of the proportional allocation every site is guaranteed (0 to 1)" step={0.05} min={0} max={1} value={s.fairness_floor} onChange={(v) => set("fairness_floor", v)} disabled={!canEdit} />
              <NumField id="lambda" label="Distance weight λ" hint="Penalty per blanket-km; kept below 1/max distance so coverage always wins" step={0.001} min={0} max={0.05} value={s.distance_weight} onChange={(v) => set("distance_weight", v)} disabled={!canEdit} />
              <NumField id="maxkm" label="Longest route (km)" min={1} max={200} value={s.max_route_km} onChange={(v) => set("max_route_km", v)} disabled={!canEdit} />
              <NumField id="road" label="Road distance factor" hint="Straight-line distance × this factor" step={0.05} min={1} max={2.5} value={s.road_factor} onChange={(v) => set("road_factor", v)} disabled={!canEdit} />
            </fieldset>
            <fieldset className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <legend className="mb-2 text-sm font-medium">Data freshness and stock</legend>
              <NumField id="fresh" label="Verified if newer than (h)" min={1} max={72} value={s.fresh_hours} onChange={(v) => set("fresh_hours", v)} disabled={!canEdit} />
              <NumField id="stale" label="Stale after (h)" min={1} max={168} value={s.stale_hours} onChange={(v) => set("stale_hours", v)} disabled={!canEdit} />
              <NumField id="approval" label="Approval valid for (h)" hint="An approved plan not dispatched within this time must be re-planned" step={0.5} min={0.5} max={48} value={s.approval_valid_hours} onChange={(v) => set("approval_valid_hours", v)} disabled={!canEdit} />
              <NumField id="reserve" label="Shelter walk-in reserve (%)" hint="Kept back at each shelter before its stock counts as spare" min={0} max={100} value={Math.round(s.shelter_reserve_pct * 100)} onChange={(v) => set("shelter_reserve_pct", v / 100)} disabled={!canEdit} />
            </fieldset>
            <div className="flex flex-wrap items-center gap-3">
              <Button type="submit" variant="primary" pending={save.pending} disabled={!canEdit}>Save assumptions</Button>
              {saved && <span role="status" className="text-sm text-emerald-strong">Assumptions saved. Gaps and priorities have been recalculated.</span>}
              <InlineError error={save.error} />
            </div>
          </form>
        )}
      </Panel>
    </>
  );
}
