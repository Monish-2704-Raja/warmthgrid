"use client";

import { Moon, Sun } from "lucide-react";
import { setPref, useTheme } from "@/lib/theme";

/** One-click switch between dark and light. "Match system" lives in Settings. */
export function ThemeToggle() {
  const theme = useTheme();
  const next = theme === "dark" ? "light" : "dark";
  return (
    <button onClick={() => setPref(next)} aria-label={`Switch to ${next} theme`} title={`Switch to ${next} theme`}
      className="grid size-9 place-items-center rounded-md text-fg-muted transition-colors hover:bg-graphite-2 hover:text-fg">
      {theme === "dark" ? <Sun aria-hidden className="size-4" /> : <Moon aria-hidden className="size-4" />}
    </button>
  );
}
