"use client";

import { Check, Eye, EyeOff, X } from "lucide-react";
import { useId, useState, type InputHTMLAttributes, type ReactNode } from "react";
import { cx } from "@/components/ui/primitives";

export const inputCls =
  "h-10 w-full rounded-md border border-line-strong bg-graphite px-3 text-sm text-fg outline-none transition-colors placeholder:text-fg-faint focus:border-emerald aria-[invalid=true]:border-red";

export function Field({ label, hint, error, children, id }: { label: string; hint?: ReactNode; error?: string | null; children: (id: string, describedBy?: string) => ReactNode; id?: string }) {
  const auto = useId();
  const fid = id ?? auto;
  const hid = hint ? `${fid}-hint` : undefined;
  const eid = error ? `${fid}-err` : undefined;
  return (
    <div className="space-y-1.5">
      <label htmlFor={fid} className="block text-sm font-medium text-fg">{label}</label>
      {children(fid, [hid, eid].filter(Boolean).join(" ") || undefined)}
      {hint && !error && <p id={hid} className="text-xs text-fg-muted">{hint}</p>}
      {error && <p id={eid} className="text-xs text-red">{error}</p>}
    </div>
  );
}

export function PasswordInput(props: InputHTMLAttributes<HTMLInputElement>) {
  const [show, setShow] = useState(false);
  return (
    <div className="relative">
      <input {...props} type={show ? "text" : "password"} className={cx(inputCls, "pr-10", props.className)} spellCheck={false} />
      <button type="button" onClick={() => setShow((s) => !s)} aria-label={show ? "Hide password" : "Show password"} aria-pressed={show}
        className="absolute right-1 top-1 grid size-8 place-items-center rounded-md text-fg-muted hover:bg-graphite-2 hover:text-fg">
        {show ? <EyeOff aria-hidden className="size-4" /> : <Eye aria-hidden className="size-4" />}
      </button>
    </div>
  );
}

/** Mirrors the server policy so people see what's missing as they type. The server
 *  remains the authority and returns its own reasons. */
export function passwordChecks(pw: string, email = "", name = "") {
  const classes = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter((r) => r.test(pw)).length;
  const local = email.split("@")[0]?.toLowerCase() ?? "";
  const lower = pw.toLowerCase();
  const personal = (local.length >= 4 && lower.includes(local)) || name.toLowerCase().split(/\s+/).some((p) => p.length >= 4 && lower.includes(p));
  return [
    { ok: pw.length >= 12, label: "At least 12 characters" },
    { ok: classes >= 3, label: "Three of: lowercase, uppercase, number, symbol" },
    { ok: pw.length > 0 && !personal, label: "Doesn't contain your name or email" },
  ];
}

export function PasswordRules({ password, email, name }: { password: string; email?: string; name?: string }) {
  return (
    <ul className="space-y-1 text-xs" aria-label="Password requirements">
      {passwordChecks(password, email, name).map((c) => (
        <li key={c.label} className={cx("flex items-center gap-1.5", c.ok ? "text-emerald" : "text-fg-muted")}>
          {c.ok ? <Check aria-hidden className="size-3.5" /> : <X aria-hidden className="size-3.5 text-fg-faint" />}
          {c.label}
          <span className="sr-only">{c.ok ? "(met)" : "(not met)"}</span>
        </li>
      ))}
    </ul>
  );
}

export function FormError({ message, details }: { message?: string | null; details?: string[] }) {
  if (!message) return null;
  return (
    <div role="alert" className="rounded-md border border-red/30 bg-red-wash px-3 py-2.5 text-sm text-red">
      <p>{message}</p>
      {details && details.length > 0 && <ul className="mt-1 list-disc pl-4 text-xs">{details.map((d) => <li key={d}>{d}</li>)}</ul>}
    </div>
  );
}
