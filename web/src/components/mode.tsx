"use client";

import { MapPin, PackageCheck, Radio } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { Button, InlineError, SimulatedNote } from "@/components/ui/primitives";
import { api, invalidate, useMutation, useResource, useRole } from "@/lib/api";
import type { Assessment, DataMode, Location, Scenario } from "@/lib/types";

/** Current data mode. LIVE = real records only; DEMO = the simulated pilot dataset. */
export function useMode(): DataMode | undefined {
  const { data } = useResource<{ active: Scenario["id"]; mode: DataMode; items: Scenario[] }>("/v1/scenarios");
  return data?.mode;
}

/** The data-source note for a page: the simulated-data warning in DEMO, a plain statement of sources in LIVE. */
export function DataNote({ children, live }: { children?: ReactNode; live?: ReactNode }) {
  const mode = useMode();
  if (!mode) return null;
  if (mode === "DEMO") return <SimulatedNote>{children}</SimulatedNote>;
  return (
    <p className="flex items-start gap-2 rounded-md border border-emerald/25 bg-emerald-wash/60 px-3 py-2 text-xs leading-5 text-emerald-strong">
      <Radio aria-hidden className="mt-0.5 size-3.5 shrink-0" />
      <span>
        <strong className="font-semibold">Live data.</strong> Real sources only: DUSIB shelter occupancy, the Open-Meteo
        forecast, SACHET alerts and your team&apos;s field reports and stock counts. Blanket stock stays unknown until it is counted.
        {live ? <> {live}</> : null}
      </span>
    </p>
  );
}

const input = "h-8 w-full rounded-md border border-line-strong bg-ink px-2 text-sm text-fg outline-none focus:border-emerald";

/** Coordinator tools for a real site: place it on the map and record a blanket count. */
export function RealSiteTools({ a }: { a: Assessment }) {
  const role = useRole();
  const { data: locs } = useResource<Location[]>("/v1/locations");
  const loc = locs?.find((x) => x.id === a.location_id);
  const [lat, setLat] = useState("");
  const [lon, setLon] = useState("");
  const [stock, setStock] = useState("");
  const done = () => invalidate();
  const pos = useMutation((v: number) => api(`/v1/locations/${a.location_id}/position`, {
    method: "PUT", body: { lat: Number(lat), lon: Number(lon) }, ifMatch: v }).then(done));
  const count = useMutation((v: number) => api(`/v1/locations/${a.location_id}/stock-count`, {
    method: "PUT", body: { stock: Number(stock) }, ifMatch: v }).then(done));
  if (a.simulated || (role !== "coordinator" && role !== "admin") || !loc) return null;

  const onPos = (e: FormEvent) => { e.preventDefault(); pos.run(loc.version); };
  const onCount = (e: FormEvent) => { e.preventDefault(); count.run(loc.version); };
  return (
    <div className="space-y-3 rounded-md border border-line p-3">
      {a.lat === null && (
        <form onSubmit={onPos} className="space-y-2">
          <p className="flex items-center gap-1.5 text-xs text-fg-muted"><MapPin aria-hidden className="size-3.5" />Not on the map yet. Enter the shelter&apos;s coordinates.</p>
          <div className="grid grid-cols-[1fr_1fr_auto] items-end gap-2">
            <label className="text-2xs text-fg-muted">Latitude<input className={input} type="number" step="any" min={28.2} max={29} required value={lat} onChange={(e) => setLat(e.target.value)} /></label>
            <label className="text-2xs text-fg-muted">Longitude<input className={input} type="number" step="any" min={76.7} max={77.6} required value={lon} onChange={(e) => setLon(e.target.value)} /></label>
            <Button size="sm" type="submit" pending={pos.pending}>Place</Button>
          </div>
          <InlineError error={pos.error} />
        </form>
      )}
      <form onSubmit={onCount} className="space-y-2">
        <p className="flex items-center gap-1.5 text-xs text-fg-muted"><PackageCheck aria-hidden className="size-3.5" />{a.stock.value === null ? "Blankets never counted here." : "Record a new blanket count."}</p>
        <div className="grid grid-cols-[1fr_auto] items-end gap-2">
          <label className="text-2xs text-fg-muted">Blankets counted<input className={input} type="number" inputMode="numeric" min={0} max={100000} required value={stock} onChange={(e) => setStock(e.target.value)} /></label>
          <Button size="sm" type="submit" pending={count.pending}>Save count</Button>
        </div>
        <InlineError error={count.error} />
      </form>
    </div>
  );
}
