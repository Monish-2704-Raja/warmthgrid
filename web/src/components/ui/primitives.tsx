"use client";

import { animate, useReducedMotion } from "motion/react";
import { AlertTriangle, FlaskConical, Loader2, RefreshCw } from "lucide-react";
import { useEffect, useRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import type { ApiError } from "@/lib/api";
import type { Provenance } from "@/lib/types";
import { provTone } from "@/lib/format";

export function cx(...c: (string | false | null | undefined)[]) {
  return c.filter(Boolean).join(" ");
}

// ----------------------------------------------------------------- layout
export function PageHeader({ title, lede, actions }: { title: string; lede?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="flex flex-wrap items-end justify-between gap-4 pb-5">
      <div className="max-w-2xl">
        <h1 className="text-xl font-semibold tracking-tight text-fg sm:text-2xl">{title}</h1>
        {lede && <p className="mt-1.5 text-sm leading-6 text-fg-muted">{lede}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

export function Panel({ title, description, action, children, className, bodyClassName, id }: {
  title?: ReactNode; description?: ReactNode; action?: ReactNode; children: ReactNode; className?: string;
  bodyClassName?: string; id?: string;
}) {
  return (
    <section aria-labelledby={id} className={cx("min-w-0 rounded-lg border border-line bg-graphite", className)}>
      {(title || action) && (
        <div className="flex flex-wrap items-start justify-between gap-x-3 gap-y-2 border-b border-line px-4 py-3">
          <div>
            {title && <h2 id={id} className="text-sm font-medium text-fg">{title}</h2>}
            {description && <p className="mt-0.5 text-xs text-fg-muted">{description}</p>}
          </div>
          {action}
        </div>
      )}
      <div className={cx("p-4", bodyClassName)}>{children}</div>
    </section>
  );
}

// ----------------------------------------------------------------- badges
type Tone = "ok" | "warn" | "crit" | "info" | "muted";
const toneCls: Record<Tone, string> = {
  ok: "bg-emerald-wash text-emerald-strong ring-emerald/25",
  warn: "bg-amber-wash text-amber ring-amber/25",
  crit: "bg-red-wash text-red ring-red/30",
  info: "bg-graphite-2 text-sky ring-sky/20",
  muted: "bg-graphite-2 text-fg-muted ring-line-strong",
};

export function Badge({ tone = "muted", children, className, title }: { tone?: Tone; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={cx("inline-flex items-center gap-1 whitespace-nowrap rounded-sm px-1.5 py-0.5 text-2xs font-medium ring-1 ring-inset", toneCls[tone], className)}>
      {children}
    </span>
  );
}

const provLabel: Record<Provenance, string> = { VERIFIED: "Verified", ESTIMATED: "Estimated", STALE: "Stale", UNKNOWN: "Unknown" };
const provGlyph: Record<Provenance, string> = { VERIFIED: "●", ESTIMATED: "◐", STALE: "◌", UNKNOWN: "?" };

export function ProvTag({ p, title }: { p: Provenance; title?: string }) {
  return (
    <Badge tone={provTone[p]} title={title}>
      <span aria-hidden>{provGlyph[p]}</span>
      {provLabel[p]}
    </Badge>
  );
}

export function SimulatedNote({ children }: { children?: ReactNode }) {
  return (
    <p className="flex items-start gap-2 rounded-md border border-amber/25 bg-amber-wash/60 px-3 py-2 text-xs leading-5 text-amber">
      <FlaskConical aria-hidden className="mt-0.5 size-3.5 shrink-0" />
      <span>
        <strong className="font-semibold">SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS.</strong>
        {children ? <> {children}</> : null}
      </span>
    </p>
  );
}

// ----------------------------------------------------------------- buttons
type BtnVariant = "primary" | "secondary" | "ghost" | "danger";
const btnCls: Record<BtnVariant, string> = {
  primary: "bg-emerald text-on-accent hover:bg-emerald-strong disabled:bg-emerald/40",
  secondary: "bg-graphite-2 text-fg ring-1 ring-inset ring-line-strong hover:bg-line disabled:text-fg-faint",
  ghost: "text-fg-muted hover:bg-graphite-2 hover:text-fg disabled:text-fg-faint",
  danger: "bg-red-wash text-red ring-1 ring-inset ring-red/30 hover:bg-red/20 disabled:opacity-50",
};

export function Button({ variant = "secondary", pending, size = "md", className, children, ...rest }:
  ButtonHTMLAttributes<HTMLButtonElement> & { variant?: BtnVariant; pending?: boolean; size?: "sm" | "md" }) {
  return (
    <button
      {...rest}
      disabled={rest.disabled || pending}
      aria-busy={pending || undefined}
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded-md font-medium transition-[background-color,color,transform] duration-150 ease-out active:scale-[0.98] disabled:cursor-not-allowed disabled:active:scale-100",
        size === "sm" ? "h-8 px-2.5 text-xs" : "h-9 px-3.5 text-sm",
        btnCls[variant], className,
      )}
    >
      {pending && <Loader2 aria-hidden className="size-3.5 animate-spin" />}
      {children}
    </button>
  );
}

// ----------------------------------------------------------------- numbers
export function AnimatedNumber({ value, digits = 0, className }: { value: number | null | undefined; digits?: number; className?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const prev = useRef<number | null>(null);
  const reduce = useReducedMotion();
  useEffect(() => {
    const el = ref.current;
    if (!el || value === null || value === undefined) return;
    const format = (n: number) => n.toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: digits });
    const from = prev.current;
    prev.current = value;
    if (reduce || from === null || from === value) {
      el.textContent = format(value);
      return;
    }
    const ctl = animate(from, value, { duration: 0.6, ease: [0.25, 1, 0.5, 1], onUpdate: (v) => (el.textContent = format(v)) });
    return () => ctl.stop();
  }, [value, digits, reduce]);
  return <span ref={ref} className={cx("num", className)}>{value === null || value === undefined ? "—" : value.toLocaleString("en-IN", { maximumFractionDigits: digits, minimumFractionDigits: digits })}</span>;
}

export function Stat({ label, value, unit, hint, tone, digits }: {
  label: string; value: number | null | undefined; unit?: string; hint?: ReactNode; tone?: "crit" | "warn" | "ok"; digits?: number;
}) {
  const color = tone === "crit" ? "text-red" : tone === "warn" ? "text-amber" : tone === "ok" ? "text-emerald-strong" : "text-fg";
  return (
    <div className="min-w-0">
      <dt className="truncate text-xs text-fg-muted">{label}</dt>
      <dd className="mt-1 flex items-baseline gap-1">
        <AnimatedNumber value={value} digits={digits} className={cx("text-2xl font-semibold tracking-tight", color)} />
        {unit && <span className="text-xs text-fg-muted">{unit}</span>}
      </dd>
      {hint && <dd className="mt-0.5 truncate text-xs text-fg-faint">{hint}</dd>}
    </div>
  );
}

// ----------------------------------------------------------------- states
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden className={cx("animate-pulse rounded-md bg-graphite-2", className)} />;
}

export function Loading({ label = "Loading", rows = 3 }: { label?: string; rows?: number }) {
  return (
    <div role="status" aria-label={label} className="space-y-2">
      {Array.from({ length: rows }).map((_, i) => <Skeleton key={i} className="h-10" />)}
    </div>
  );
}

export function ErrorState({ error, retry }: { error: ApiError | Error; retry?: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-start gap-3 rounded-md border border-red/30 bg-red-wash/60 p-3 text-sm">
      <AlertTriangle aria-hidden className="mt-0.5 size-4 shrink-0 text-red" />
      <p className="min-w-0 flex-1 text-fg">{error.message}</p>
      {retry && <Button size="sm" onClick={retry}><RefreshCw aria-hidden className="size-3.5" />Retry</Button>}
    </div>
  );
}

export function InlineError({ error }: { error: ApiError | null }) {
  if (!error) return null;
  return <p role="alert" className="text-xs leading-5 text-red">{error.message}</p>;
}

export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-2 rounded-md border border-dashed border-line-strong p-5">
      <p className="text-sm font-medium text-fg">{title}</p>
      {children && <p className="max-w-prose text-sm text-fg-muted">{children}</p>}
      {action}
    </div>
  );
}
