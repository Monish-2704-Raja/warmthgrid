"use client";

import { useEffect, useRef, useState, useMemo } from "react";
import type { GeoJSONSource, Map as MLMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { C, tierColor } from "@/lib/format";
import { tint, useTheme } from "@/lib/theme";
import type { Assessment, Line } from "@/lib/types";

// CARTO basemaps on OpenStreetMap data (attribution rendered by MapLibre); one per theme.
const STYLES = {
  dark: process.env.NEXT_PUBLIC_MAP_STYLE ?? "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json",
  light: process.env.NEXT_PUBLIC_MAP_STYLE_LIGHT ?? "https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
};
const DELHI: [number, number] = [77.225, 28.625];

function toGeo(items: Placed[], selected?: string | null) {
  return {
    type: "FeatureCollection" as const,
    features: items.map((a) => ({
      type: "Feature" as const,
      id: a.location_id,
      geometry: { type: "Point" as const, coordinates: [a.lon, a.lat] },
      properties: {
        id: a.location_id, name: a.name, kind: a.kind, gap: a.gap ?? 0, status: a.gap_status,
        color: a.kind === "depot" ? (a.supply_eligible ? C.emerald : C.faint) : a.gap_status === "UNKNOWN" ? C.faint : a.gap_status === "COVERED" || a.gap_status === "SOURCE" ? C.emerald : tierColor[a.priority_tier],
        radius: a.kind === "depot" ? 7 : 5 + Math.sqrt(a.gap ?? 0) * 1.6,
        selected: a.location_id === selected ? 1 : 0,
      },
    })),
  };
}

function toLines(items: Placed[], lines: Line[]) {
  const pos = new Map(items.map((a) => [a.location_id, [a.lon, a.lat] as [number, number]]));
  return {
    type: "FeatureCollection" as const,
    features: lines.filter((l) => pos.has(l.source_id) && pos.has(l.destination_id)).map((l) => ({
      type: "Feature" as const,
      geometry: { type: "LineString" as const, coordinates: [pos.get(l.source_id)!, pos.get(l.destination_id)!] },
      properties: { q: l.quantity, w: 1 + Math.sqrt(l.quantity) / 2.5 },
    })),
  };
}

type Placed = Assessment & { lat: number; lon: number };

export function OpsMap({ items: all, lines = [], selected, onSelect, height = 420 }: {
  items: Assessment[]; lines?: Line[]; selected?: string | null; onSelect?: (id: string) => void; height?: number | string;
}) {
  // sites without a position (real shelters before a coordinator places them) are listed elsewhere, not guessed
  const items = useMemo(() => all.filter((a): a is Placed => a.lat !== null && a.lon !== null), [all]);
  const ref = useRef<HTMLDivElement>(null);
  const map = useRef<MLMap | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const theme = useTheme();

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const ml = await import("maplibre-gl");
      ml.setWorkerUrl("/maplibre/maplibre-gl-worker.mjs");
      if (cancelled || !ref.current) return;
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      setLoaded(false);
      const m = new ml.Map({ container: ref.current, style: STYLES[theme], center: DELHI, zoom: 10.6, attributionControl: { compact: true },
        fadeDuration: reduce ? 0 : 200, cooperativeGestures: false });
      map.current = m;
      m.addControl(new ml.NavigationControl({ showCompass: false }), "top-right");
      m.on("error", (e) => {
        if (!m.isStyleLoaded()) setFailed(`Basemap unavailable (${e.error?.message ?? "network"}). Locations remain listed alongside.`);
      });
      m.on("load", () => {
        const P = <T,>(v: T) => tint(v, theme);
        m.addSource("routes", { type: "geojson", data: toLines([], []) });
        m.addLayer({ id: "routes", type: "line", source: "routes", layout: { "line-cap": "round" },
          paint: { "line-color": P(C.emerald), "line-width": ["get", "w"], "line-opacity": 0.55, "line-dasharray": [2, 1.5] } });
        m.addSource("sites", { type: "geojson", data: toGeo([]) });
        m.addLayer({ id: "sites-halo", type: "circle", source: "sites", filter: ["==", ["get", "selected"], 1],
          paint: { "circle-radius": ["+", ["get", "radius"], 6], "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": P(C.fg), "circle-stroke-width": 1.5 } });
        m.addLayer({ id: "sites", type: "circle", source: "sites",
          paint: { "circle-radius": ["get", "radius"], "circle-color": ["get", "color"], "circle-opacity": 0.85,
            "circle-stroke-color": P(C.ink), "circle-stroke-width": 2 } });
        m.addLayer({ id: "labels", type: "symbol", source: "sites", minzoom: 11.2,
          layout: { "text-field": ["get", "name"], "text-size": 11, "text-offset": [0, 1.4], "text-anchor": "top", "text-font": ["Open Sans Regular"] },
          paint: { "text-color": P(C.muted), "text-halo-color": P(C.ink), "text-halo-width": 1.2 } });
        m.on("click", "sites", (e) => {
          const id = e.features?.[0]?.properties?.id as string | undefined;
          if (id) onSelectRef.current?.(id);
        });
        m.on("mouseenter", "sites", () => (m.getCanvas().style.cursor = "pointer"));
        m.on("mouseleave", "sites", () => (m.getCanvas().style.cursor = ""));
        setLoaded(true);
      });
    })().catch((e) => setFailed(`Map failed to start: ${(e as Error).message}`));
    return () => {
      cancelled = true;
      map.current?.remove();
      map.current = null;
    };
  }, [theme]);

  useEffect(() => {
    if (!loaded || !map.current) return;
    (map.current.getSource("sites") as GeoJSONSource).setData(tint(toGeo(items, selected), theme));
    (map.current.getSource("routes") as GeoJSONSource).setData(toLines(items, lines));
  }, [loaded, items, lines, selected, theme]);

  useEffect(() => {
    if (!loaded || !map.current || !selected) return;
    const a = items.find((x) => x.location_id === selected);
    if (!a) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    map.current.easeTo({ center: [a.lon, a.lat], zoom: Math.max(map.current.getZoom(), 11.5), duration: reduce ? 0 : 600 });
  }, [loaded, selected, items]);

  return (
    <div className="relative overflow-hidden rounded-md border border-line bg-ink" style={{ height }}>
      <div ref={ref} className="h-full w-full" aria-label="Map of Delhi locations; the same data is available in the list" role="region" />
      {failed && <p role="status" className="absolute inset-x-3 top-3 rounded-md border border-amber/30 bg-amber-wash px-3 py-2 text-xs text-amber">{failed}</p>}
      <div aria-hidden className="pointer-events-none absolute left-2 top-2 mr-12 flex flex-wrap gap-x-3 gap-y-1 rounded-md bg-ink/80 px-2.5 py-1.5 text-2xs text-fg-muted">
        <span className="flex items-center gap-1"><i className="size-2 rounded-full bg-red" />Critical</span>
        <span className="flex items-center gap-1"><i className="size-2 rounded-full bg-amber" />High</span>
        <span className="flex items-center gap-1"><i className="size-2 rounded-full bg-sky" />Moderate</span>
        <span className="flex items-center gap-1"><i className="size-2 rounded-full bg-emerald" />Covered or source</span>
        <span className="flex items-center gap-1"><i className="size-2 rounded-full bg-fg-faint" />Unknown or blocked</span>
        <span>Circle size = people without blankets</span>
      </div>
    </div>
  );
}
