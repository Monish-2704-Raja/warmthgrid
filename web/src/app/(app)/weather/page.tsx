"use client";

import { CloudFog, Droplets, RefreshCw, Wind } from "lucide-react";
import { useState } from "react";
import { TempRibbon } from "@/components/charts/charts";
import { ExplainPanel } from "@/components/ops";
import { Badge, Button, ErrorState, Loading, PageHeader, Panel, SimulatedNote } from "@/components/ui/primitives";
import { api, invalidate, useResource } from "@/lib/api";
import { ago, clock, fmt, severityTone } from "@/lib/format";
import type { Weather } from "@/lib/types";

const WMO: Record<number, string> = { 0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Rime fog", 51: "Drizzle", 61: "Rain", 63: "Rain", 80: "Showers" };

export default function WeatherPage() {
  const { data, error, reload } = useResource<{ active: Weather; live: Weather; scenario: string; last_error: string | null }>("/v1/weather");
  const [refreshing, setRefreshing] = useState(false);
  const refresh = async () => {
    setRefreshing(true);
    try { await api("/v1/weather?refresh=true"); invalidate(); } finally { setRefreshing(false); }
  };
  if (error) return <ErrorState error={error} retry={reload} />;
  const w = data?.active;
  const live = data?.live;

  return (
    <>
      <PageHeader title="Winter intelligence" lede="Tonight's forecast, how it is classified, and how fresh the feed is."
        actions={<Button onClick={refresh} pending={refreshing}><RefreshCw aria-hidden className="size-4" />Refresh forecast</Button>} />
      {!w || !live ? <Loading rows={6} /> : (
        <div className="space-y-4">
          {w.simulated && <SimulatedNote>{w.note} The live Open-Meteo minimum tonight is {live.tonight_min_c} °C ({live.severity.toLowerCase()}).</SimulatedNote>}
          {!w.simulated && w.stale && <SimulatedNote>{w.note}</SimulatedNote>}

          <div className="grid gap-4 lg:grid-cols-[minmax(0,340px)_1fr]">
            <Panel title="Tonight">
              <div className="flex items-end gap-3">
                <span className="num text-6xl font-semibold leading-none tracking-tighter">{w.tonight_min_c}<span className="text-3xl text-fg-muted">°C</span></span>
              </div>
              <p className="mt-2 text-sm text-fg-muted">Lowest temperature in the next 24 hours</p>
              <dl className="mt-5 grid grid-cols-3 gap-3 border-t border-line pt-4 text-sm">
                <div><dt className="flex items-center gap-1 text-xs text-fg-muted"><CloudFog aria-hidden className="size-3.5" />Now</dt><dd className="num mt-1">{fmt(w.current_temp_c, 1)} °C</dd><dd className="text-2xs text-fg-faint">{w.weather_label}</dd></div>
                <div><dt className="flex items-center gap-1 text-xs text-fg-muted"><Wind aria-hidden className="size-3.5" />Wind</dt><dd className="num mt-1">{fmt(w.wind_kmh, 0)} km/h</dd></div>
                <div><dt className="flex items-center gap-1 text-xs text-fg-muted"><Droplets aria-hidden className="size-3.5" />Humidity</dt><dd className="num mt-1">{fmt(w.humidity_pct, 0)}%</dd></div>
              </dl>
              <div className="mt-5 space-y-3 border-t border-line pt-4">
                <div>
                  <p className="flex items-center gap-2 text-sm">WarmthGrid class <Badge tone={severityTone[w.severity]}>{w.severity.toLowerCase()}</Badge></p>
                  <p className="mt-1 text-xs leading-5 text-fg-muted">{w.severity_basis}</p>
                </div>
                <div>
                  <p className="flex items-center gap-2 text-sm">IMD reference <Badge tone={w.imd_reference === "NONE" ? "muted" : "crit"}>{w.imd_reference === "NONE" ? "not met" : w.imd_reference.replaceAll("_", " ").toLowerCase()}</Badge></p>
                  <p className="mt-1 text-xs leading-5 text-fg-muted">{w.imd_basis} This is a reference indicator, not an official IMD warning.</p>
                </div>
              </div>
            </Panel>

            <Panel title="Next 36 hours" description="Air temperature (solid) and feels-like (dotted) against the classification thresholds">
              <TempRibbon hourly={w.hourly} minC={w.tonight_min_c} height={320} />
            </Panel>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Panel title="Three-day outlook" bodyClassName="p-0">
              <table className="w-full text-sm">
                <caption className="sr-only">Daily minimum and maximum temperature</caption>
                <thead className="text-left text-xs text-fg-muted"><tr className="border-b border-line"><th className="px-4 py-2 font-normal">Date</th><th className="px-4 py-2 font-normal">Conditions</th><th className="px-4 py-2 text-right font-normal">Min</th><th className="px-4 py-2 text-right font-normal">Max</th></tr></thead>
                <tbody>
                  {w.daily.map((d) => (
                    <tr key={d.date} className="border-b border-line last:border-0">
                      <td className="px-4 py-2.5">{new Date(d.date + "T00:00:00").toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" })}</td>
                      <td className="px-4 py-2.5 text-fg-muted">{WMO[d.weather_code ?? -1] ?? "—"}</td>
                      <td className="num px-4 py-2.5 text-right">{d.min_c} °C</td>
                      <td className="num px-4 py-2.5 text-right text-fg-muted">{d.max_c} °C</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Panel>
            <Panel title="Feed status">
              <dl className="grid grid-cols-2 gap-4 text-sm">
                <div><dt className="text-xs text-fg-muted">Source</dt><dd className="mt-1">{live.source === "open-meteo" ? "Open-Meteo forecast API" : "Bundled reference values"}</dd></div>
                <div><dt className="text-xs text-fg-muted">Last fetched</dt><dd className="mt-1">{clock(live.fetched_at)} IST ({ago(live.fetched_at)})</dd></div>
                <div><dt className="text-xs text-fg-muted">Location</dt><dd className="num mt-1">{live.latitude.toFixed(3)}, {live.longitude.toFixed(3)}</dd></div>
                <div><dt className="text-xs text-fg-muted">Status</dt><dd className="mt-1">{data.last_error ? <span className="text-amber">Degraded: {data.last_error}</span> : live.stale ? <span className="text-amber">Not live</span> : <span className="text-emerald-strong">Live, cached for 15 min</span>}</dd></div>
              </dl>
              <p className="mt-4 text-xs leading-5 text-fg-faint">Requests time out after 6 s and retry twice with backoff. If the API is down, the last good forecast is shown and marked stale.</p>
            </Panel>
          </div>
          <ExplainPanel topic="weather" title="What tonight's weather means" />
        </div>
      )}
    </>
  );
}
