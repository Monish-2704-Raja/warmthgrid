"use client";

import { MotionConfig } from "motion/react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Menu, X } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { cx } from "@/components/ui/primitives";
import { NAV } from "./nav";
import { Topbar } from "./Topbar";

function Mark() {
  // a grid of four cells, one lit — "the warm cell in the grid"
  return (
    <svg aria-hidden viewBox="0 0 20 20" className="size-5">
      <rect x="1" y="1" width="8" height="8" rx="1.5" className="fill-line-strong" />
      <rect x="11" y="1" width="8" height="8" rx="1.5" className="fill-line-strong" />
      <rect x="1" y="11" width="8" height="8" rx="1.5" className="fill-line-strong" />
      <rect x="11" y="11" width="8" height="8" rx="1.5" className="fill-emerald" />
    </svg>
  );
}

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  const path = usePathname();
  return (
    <ul className="space-y-0.5">
      {NAV.map(({ href, label, icon: Icon }) => {
        const active = href === "/" ? path === "/" : path.startsWith(href);
        return (
          <li key={href}>
            <Link
              href={href}
              onClick={onNavigate}
              aria-current={active ? "page" : undefined}
              className={cx(
                "group relative flex h-9 items-center gap-2.5 rounded-md px-2.5 text-sm transition-colors duration-150",
                active ? "bg-graphite-2 text-fg" : "text-fg-muted hover:bg-graphite-2/60 hover:text-fg",
              )}
            >
              <span aria-hidden className={cx("absolute inset-y-2 left-0 w-0.5 rounded-full transition-colors", active ? "bg-emerald" : "bg-transparent")} />
              <Icon aria-hidden className={cx("size-4 shrink-0", active ? "text-emerald" : "text-fg-faint group-hover:text-fg-muted")} />
              {label}
            </Link>
          </li>
        );
      })}
    </ul>
  );
}

export function Brand() {
  return (
    <Link href="/" className="flex items-center gap-2 rounded-md">
      <Mark />
      <span className="text-[15px] font-semibold tracking-tight">WarmthGrid</span>
    </Link>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const path = usePathname();
  useEffect(() => setOpen(false), [path]);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <MotionConfig reducedMotion="user">
      <a href="#main" className="sr-only z-50 rounded-md bg-emerald px-3 py-2 text-ink focus:not-sr-only focus:fixed focus:left-3 focus:top-3">
        Skip to content
      </a>
      <div className="flex min-h-dvh">
        <aside aria-label="Primary" className="sticky top-0 hidden h-dvh w-60 shrink-0 flex-col border-r border-line bg-ink px-3 py-4 lg:flex">
          <div className="px-2.5 pb-5"><Brand /></div>
          <nav aria-label="Sections"><NavList /></nav>
          <p className="mt-auto px-2.5 text-2xs leading-4 text-fg-faint">
            Delhi pilot. Operational data is simulated.
            <br />Team Nexora, Winter Hacks 2026
          </p>
        </aside>

        {open && (
          <div className="fixed inset-0 z-40 lg:hidden" role="dialog" aria-modal="true" aria-label="Navigation">
            <button aria-label="Close navigation" className="absolute inset-0 bg-ink/70" onClick={() => setOpen(false)} />
            <div className="absolute inset-y-0 left-0 w-72 border-r border-line bg-ink p-3">
              <div className="flex items-center justify-between px-2.5 pb-4">
                <Brand />
                <button aria-label="Close navigation" onClick={() => setOpen(false)} className="grid size-9 place-items-center rounded-md text-fg-muted hover:bg-graphite-2">
                  <X className="size-4" />
                </button>
              </div>
              <nav aria-label="Sections"><NavList onNavigate={() => setOpen(false)} /></nav>
            </div>
          </div>
        )}

        <div className="flex min-w-0 flex-1 flex-col">
          <Topbar menuButton={
            <button aria-label="Open navigation" onClick={() => setOpen(true)} className="grid size-9 place-items-center rounded-md text-fg-muted hover:bg-graphite-2 lg:hidden">
              <Menu className="size-4" />
            </button>
          } />
          <main id="main" tabIndex={-1} className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 sm:px-6 lg:px-8">
            {children}
          </main>
        </div>
      </div>
    </MotionConfig>
  );
}
