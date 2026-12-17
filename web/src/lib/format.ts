import type { Provenance, Severity, Tier } from "./types";

export const nf = new Intl.NumberFormat("en-IN");
export const fmt = (n: number | null | undefined, digits = 0) =>
  n === null || n === undefined || Number.isNaN(n) ? "—" : n.toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: digits });

export function ago(iso: string | null | undefined): string {
  if (!iso) return "never";
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  const h = Math.round(mins / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} d ago`;
}

export function hoursLabel(h: number | null | undefined) {
  if (h === null || h === undefined) return "no record";
  return h < 1 ? `${Math.round(h * 60)} min old` : `${h.toFixed(h < 10 ? 1 : 0)} h old`;
}

export function clock(iso: string) {
  return new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" });
}

export const severityTone: Record<Severity, "ok" | "warn" | "crit"> = { NORMAL: "ok", COLD: "warn", SEVERE: "crit" };
export const tierTone: Record<Tier, "crit" | "warn" | "info" | "muted"> = {
  CRITICAL: "crit", HIGH: "warn", MODERATE: "info", LOW: "muted", "N/A": "muted",
};
export const provTone: Record<Provenance, "ok" | "info" | "warn" | "crit"> = {
  VERIFIED: "ok", ESTIMATED: "info", STALE: "warn", UNKNOWN: "crit",
};
export const kindLabel = { shelter: "Shelter", street: "Street site", depot: "Collection point" } as const;

/** Chart colours resolved from CSS tokens (ECharts needs literal values). */
export const C = {
  ink: "#000000", graphite: "#161b1f", graphite2: "#1c2227", line: "#262e34", lineStrong: "#34404a",
  fg: "#e6eaed", muted: "#93a1ad", faint: "#6b7884", emerald: "#34c38f", emeraldStrong: "#5fd9aa",
  amber: "#f0a73a", red: "#ec5a5f", sky: "#7fb5e0",
  // categorical series (validated dark-surface pair: proportional, optimised)
  seriesBlue: "#5f93d6", seriesGreen: "#2fae7f",
};
export const tierColor: Record<Tier, string> = { CRITICAL: C.red, HIGH: C.amber, MODERATE: C.sky, LOW: C.faint, "N/A": C.faint };
// nearest-source is the grey context baseline; proportional/optimised are a validated categorical pair
export const strategyColor = { nearest: C.faint, proportional: C.seriesBlue, optimised: C.seriesGreen } as const;

export const roleLabel: Record<"admin" | "coordinator" | "field_volunteer" | "viewer", string> = {
  admin: "Administrator", coordinator: "Coordinator", field_volunteer: "Field volunteer", viewer: "Viewer",
};

export const providerLabel: Record<string, string> = {
  ollama: "Ollama (self-hosted)",
  bedrock: "Amazon Bedrock",
  sagemaker: "Amazon SageMaker",
  deterministic: "Deterministic (no model)",
};
