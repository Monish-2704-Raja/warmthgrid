"use client";

import { Bell, ChevronDown, CircleUser, Thermometer } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { api, setRole, useMutation, useResource, useRole } from "@/lib/api";
import { ago, severityTone } from "@/lib/format";
import type { Overview, Role, Scenario } from "@/lib/types";
import { Badge, cx } from "@/components/ui/primitives";

const ROLES: { id: Role; label: string; note: string }[] = [
  { id: "coordinator", label: "Coordinator", note: "Runs plans, approves dispatches" },
  { id: "field_volunteer", label: "Field volunteer", note: "Submits reports, confirms deliveries" },
  { id: "viewer", label: "Viewer", note: "Read-only" },
];

function useDismiss(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && close();
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && close();
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, close]);
  return ref;
}

function Popover({ label, trigger, children, className }: { label: string; trigger: ReactNode; children: (close: () => void) => ReactNode; className?: string }) {
  const [open, setOpen] = useState(false);
  const close = () => setOpen(false);
  const ref = useDismiss(open, close);
  return (
    <div ref={ref} className="relative">
      <button aria-label={label} aria-expanded={open} aria-haspopup="true" onClick={() => setOpen((o) => !o)}
        className="flex h-9 items-center gap-1.5 rounded-md px-2 text-sm text-fg-muted transition-colors hover:bg-graphite-2 hover:text-fg">
        {trigger}
      </button>
      {open && (
        <div className={cx("absolute right-0 top-11 z-30 w-72 rounded-lg border border-line-strong bg-graphite-2 p-1.5 shadow-xl shadow-black/40", className)}>
          {children(close)}
        </div>
      )}
    </div>
  );
}

function ScenarioSwitch() {
  const { data } = useResource<{ active: Scenario["id"]; items: Scenario[] }>("/v1/scenarios");
  const role = useRole();
  const m = useMutation((id: string) => api("/v1/scenario", { method: "PUT", body: { scenario_id: id } }));
  if (!data) return null;
  const canChange = role === "coordinator" || role === "admin";
  return (
    <label className="flex items-center gap-2 text-xs text-fg-muted">
      <span className="hidden xl:inline">Scenario</span>
      <span className="relative">
        <select
          aria-label="Active scenario"
          value={data.active}
          disabled={!canChange || m.pending}
          title={canChange ? undefined : "Only a coordinator can change the scenario"}
          onChange={(e) => m.run(e.target.value)}
          className={cx("h-8 max-w-[9.5rem] appearance-none truncate rounded-md border bg-graphite py-0 pl-2.5 pr-7 text-xs text-fg outline-none sm:max-w-none",
            data.active === "LIVE" ? "border-line-strong" : "border-amber/40")}
        >
          {data.items.map((s) => (
            <option key={s.id} value={s.id}>{s.id === "LIVE" ? "Live forecast" : `${s.name} (simulated)`}</option>
          ))}
        </select>
        <ChevronDown aria-hidden className="pointer-events-none absolute right-2 top-2 size-3.5" />
      </span>
    </label>
  );
}

export function Topbar({ menuButton }: { menuButton: ReactNode }) {
  const { data: o } = useResource<Overview>("/v1/overview");
  const role = useRole();
  const today = new Date().toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "Asia/Kolkata" });

  const alerts: { text: string; href: string; tone: "crit" | "warn" | "info" }[] = [];
  if (o) {
    if (o.weather.severity === "SEVERE") alerts.push({ text: `Severe cold tonight: ${o.weather.tonight_min_c} °C minimum`, href: "/weather", tone: "crit" });
    if (o.critical_locations) alerts.push({ text: `${o.critical_locations} sites at critical priority`, href: "/gaps", tone: "crit" });
    if (o.pending_approvals) alerts.push({ text: `${o.pending_approvals} dispatch plan awaiting approval`, href: "/dispatch", tone: "warn" });
    if (o.in_transit_lines) alerts.push({ text: `${o.in_transit_lines} deliveries in transit`, href: "/dispatch", tone: "info" });
    if (o.weather.stale) alerts.push({ text: "Weather feed is not live", href: "/data-quality", tone: "warn" });
  }

  return (
    <div className="sticky top-0 z-20 border-b border-line bg-ink/90 backdrop-blur supports-[backdrop-filter]:bg-ink/75">
      <div className="mx-auto flex h-14 max-w-[1440px] items-center gap-2 px-4 sm:px-6 lg:px-8">
        {menuButton}
        <span className="hidden text-sm font-semibold tracking-tight min-[420px]:inline lg:hidden">WarmthGrid</span>
        <div className="hidden min-w-0 items-center gap-3 whitespace-nowrap text-xs text-fg-muted md:flex">
          <span className="num hidden xl:inline">{today}</span>
          {o && (
            <Link href="/weather" className="flex items-center gap-1.5 rounded-md px-1.5 py-1 hover:bg-graphite-2">
              <Thermometer aria-hidden className="size-3.5" />
              <span className="num text-fg">{o.weather.tonight_min_c} °C</span>
              <span>tonight</span>
              <Badge tone={severityTone[o.weather.severity]}>{o.weather.severity.toLowerCase()}</Badge>
              {o.weather.simulated && <Badge tone="warn">simulated</Badge>}
            </Link>
          )}
          {o && (
            <span className="hidden items-center gap-1.5 lg:flex" title={`Weather fetched ${o.weather.fetched_at}`}>
              <span aria-hidden className={cx("size-1.5 rounded-full", o.weather.stale ? "bg-amber" : "bg-emerald")} />
              Data refreshed {ago(o.weather.fetched_at)}
            </span>
          )}
        </div>
        <div className="ml-auto flex min-w-0 items-center gap-0.5 sm:gap-1">
          <ScenarioSwitch />
          <Popover label={`Notifications, ${alerts.length} active`} trigger={
            <span className="relative">
              <Bell aria-hidden className="size-4" />
              {alerts.length > 0 && <span className="num absolute -right-2 -top-2 grid size-4 place-items-center rounded-full bg-red text-[9px] font-semibold text-ink">{alerts.length}</span>}
            </span>
          }>
            {(close) => alerts.length ? (
              <ul>
                {alerts.map((a) => (
                  <li key={a.text}>
                    <Link href={a.href} onClick={close} className="flex items-start gap-2 rounded-md px-2.5 py-2 text-sm text-fg hover:bg-line">
                      <span aria-hidden className={cx("mt-1.5 size-1.5 shrink-0 rounded-full", a.tone === "crit" ? "bg-red" : a.tone === "warn" ? "bg-amber" : "bg-sky")} />
                      {a.text}
                    </Link>
                  </li>
                ))}
              </ul>
            ) : <p className="px-2.5 py-2 text-sm text-fg-muted">Nothing needs attention.</p>}
          </Popover>
          <Popover label={`${ROLES.find((r) => r.id === role)?.label ?? "Viewer"}, profile and role`} trigger={<><CircleUser aria-hidden className="size-4" /><span className="hidden text-xs sm:inline">{ROLES.find((r) => r.id === role)?.label}</span></>}>
            {(close) => (
              <div>
                <p className="px-2.5 pb-1.5 pt-1 text-xs text-fg-muted">Demo sign-in. Production uses Cognito roles.</p>
                <ul role="listbox" aria-label="Role">
                  {ROLES.map((r) => (
                    <li key={r.id}>
                      <button role="option" aria-selected={role === r.id} onClick={() => { setRole(r.id); close(); }}
                        className={cx("w-full rounded-md px-2.5 py-2 text-left hover:bg-line", role === r.id && "bg-line")}>
                        <span className="block text-sm text-fg">{r.label}</span>
                        <span className="block text-xs text-fg-muted">{r.note}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Popover>
        </div>
      </div>
    </div>
  );
}
