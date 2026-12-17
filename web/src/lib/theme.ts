"use client";

import { useSyncExternalStore } from "react";

export type ThemePref = "dark" | "light" | "system";
export type Theme = "dark" | "light";

const KEY = "wg.theme";
const listeners = new Set<() => void>();

/** Runs before first paint (inlined in <head>) so the page never flashes the wrong theme. */
export const THEME_BOOT = `(function(){try{var p=localStorage.getItem("${KEY}")||"dark";var t=p==="system"?(matchMedia("(prefers-color-scheme: light)").matches?"light":"dark"):p;document.documentElement.dataset.theme=t;}catch(e){document.documentElement.dataset.theme="dark";}})();`;

export function getPref(): ThemePref {
  if (typeof window === "undefined") return "dark";
  const v = localStorage.getItem(KEY);
  return v === "light" || v === "system" ? v : "dark";
}

function resolve(p: ThemePref): Theme {
  if (p !== "system") return p;
  return window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

function apply() {
  const t = resolve(getPref());
  document.documentElement.dataset.theme = t;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", t === "light" ? "#f4f6f7" : "#000000");
  listeners.forEach((l) => l());
}

export function setPref(p: ThemePref) {
  localStorage.setItem(KEY, p);
  apply();
}

if (typeof window !== "undefined") {
  window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => getPref() === "system" && apply());
  window.addEventListener("storage", (e) => e.key === KEY && apply());
}

const subscribe = (cb: () => void) => (listeners.add(cb), () => listeners.delete(cb));

export function useTheme(): Theme {
  return useSyncExternalStore(subscribe, () => (document.documentElement.dataset.theme as Theme) || "dark", () => "dark");
}

export function useThemePref(): ThemePref {
  return useSyncExternalStore(subscribe, getPref, () => "dark");
}

/** Dark-palette hex → light-palette hex, used to re-tint chart and map options. */
const LIGHT: Record<string, string> = {
  "#000000": "#f4f6f7", "#0f1316": "#f4f6f7", "#161b1f": "#ffffff", "#1c2227": "#eef1f3", "#262e34": "#e2e6e9",
  "#34404a": "#c8d0d6", "#e6eaed": "#0f1519", "#93a1ad": "#4a5863", "#6b7884": "#8a96a0", "#808d99": "#5b6974",
  "#34c38f": "#0b7a52", "#5fd9aa": "#08663f", "#f0a73a": "#b06a00", "#ec5a5f": "#bd3238", "#7fb5e0": "#2a69a0",
  "#5f93d6": "#3f74b8", "#2fae7f": "#138a5f",
};
const RGBA: [RegExp, string][] = [[/rgba\(127,\s*181,\s*224/g, "rgba(42,105,160"], [/rgba\(52,\s*195,\s*143/g, "rgba(11,122,82"]];

export function tint<T>(value: T, theme: Theme): T {
  if (theme === "dark") return value;
  const walk = (v: unknown): unknown => {
    if (typeof v === "string") {
      const hit = LIGHT[v.toLowerCase()];
      if (hit) return hit;
      return RGBA.reduce((s, [re, rep]) => s.replace(re, rep), v);
    }
    if (Array.isArray(v)) return v.map(walk);
    if (v && typeof v === "object" && Object.getPrototypeOf(v) === Object.prototype) {
      return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, walk(x)]));
    }
    return v;
  };
  return walk(value) as T;
}
