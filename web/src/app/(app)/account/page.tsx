"use client";

import { Laptop, LogOut } from "lucide-react";
import { useState } from "react";
import { api, ApiError, setMe, useMe, useMutation, useResource, type Me } from "@/lib/api";
import { ago, roleLabel } from "@/lib/format";
import { Badge, Button, ErrorState, InlineError, Loading, PageHeader, Panel } from "@/components/ui/primitives";
import { Field, FormError, PasswordInput, inputCls } from "@/components/account/fields";
import { ChangePassword } from "@/components/account/ChangePassword";
import { MfaSetup, RecoveryCodes } from "@/components/account/MfaSetup";

type Session = { id: string; created_at: string; last_seen_at: string; expires_at: string; ip: string | null; user_agent: string | null; current: boolean };

function device(ua: string | null) {
  if (!ua) return "Unknown device";
  const browser = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Browser";
  const os = /iPhone|iPad/.test(ua) ? "iOS" : /Android/.test(ua) ? "Android" : /Mac OS X/.test(ua) ? "macOS" : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}

function Profile({ me }: { me: Me }) {
  const [name, setName] = useState(me.user.name);
  const save = useMutation(async () => setMe((await api<Me>("/v1/auth/me/profile", { method: "PUT", body: { name: name.trim() } })).data));
  return (
    <form onSubmit={(e) => { e.preventDefault(); save.run(); }} className="space-y-4">
      <Field label="Display name" hint="Shown on messages, approvals and the audit log.">
        {(id, d) => <input id={id} aria-describedby={d} value={name} onChange={(e) => setName(e.target.value)} maxLength={80} required className={`${inputCls} max-w-sm`} />}
      </Field>
      <dl className="grid max-w-sm grid-cols-2 gap-3 text-sm">
        <div><dt className="text-xs text-fg-muted">Email</dt><dd className="truncate text-fg">{me.user.email}</dd></div>
        <div><dt className="text-xs text-fg-muted">Role</dt><dd className="text-fg">{roleLabel[me.user.role]}</dd></div>
      </dl>
      <div className="flex items-center gap-3">
        <Button type="submit" variant="primary" pending={save.pending} disabled={!name.trim() || name.trim() === me.user.name}>Save</Button>
        <InlineError error={save.error} />
      </div>
    </form>
  );
}

function TwoStep({ me }: { me: Me }) {
  const [mode, setMode] = useState<"idle" | "setup" | "codes" | "disable">("idle");
  const [code, setCode] = useState("");
  const [pw, setPw] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [err, setErr] = useState<ApiError | null>(null);
  const [pending, setPending] = useState(false);
  const reset = () => { setMode("idle"); setCode(""); setPw(""); setErr(null); };

  const run = async (fn: () => Promise<void>) => {
    setErr(null); setPending(true);
    try { await fn(); } catch (e) { setErr(e as ApiError); } finally { setPending(false); }
  };

  if (codes) return <RecoveryCodes codes={codes} onContinue={() => setCodes(null)} continueLabel="Done" />;
  if (!me.user.mfa_enabled) {
    return mode === "setup" ? <MfaSetup onDone={(m) => { setMe(m); reset(); }} /> : (
      <div className="space-y-3">
        <p className="text-sm text-fg-muted">Two-step verification is off. Anyone with your password can sign in as you.</p>
        <Button variant="primary" onClick={() => setMode("setup")}>Turn on two-step verification</Button>
      </div>
    );
  }
  return (
    <div className="space-y-4">
      <p className="flex flex-wrap items-center gap-2 text-sm text-fg">
        <Badge tone="ok">On</Badge> Authenticator app
        <span className="text-fg-muted">({me.user.recovery_codes_left} recovery code{me.user.recovery_codes_left === 1 ? "" : "s"} left)</span>
      </p>
      {me.user.recovery_codes_left <= 3 && <p className="text-sm text-amber">You&rsquo;re running low on recovery codes. Generate a new set.</p>}
      {mode === "idle" && (
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => setMode("codes")}>New recovery codes</Button>
          {!me.mfa_required && <Button variant="danger" onClick={() => setMode("disable")}>Turn off</Button>}
        </div>
      )}
      {mode === "codes" && (
        <form className="max-w-sm space-y-3" onSubmit={(e) => { e.preventDefault(); run(async () => {
          const { data } = await api<{ recovery_codes: string[] }>("/v1/auth/mfa/recovery-codes", { method: "POST", body: { code } });
          setCodes(data.recovery_codes); setMe({ ...me, user: { ...me.user, recovery_codes_left: data.recovery_codes.length } }); reset();
        }); }}>
          <p className="text-sm text-fg-muted">Your old recovery codes stop working as soon as new ones are made.</p>
          <FormError message={err?.message} />
          <Field label="Code from your authenticator app">
            {(id) => <input id={id} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))} inputMode="numeric" autoComplete="one-time-code" className={`${inputCls} num max-w-40 tracking-[0.3em]`} />}
          </Field>
          <div className="flex gap-2"><Button type="submit" variant="primary" pending={pending} disabled={code.length !== 6}>Generate</Button><Button type="button" variant="ghost" onClick={reset}>Cancel</Button></div>
        </form>
      )}
      {mode === "disable" && (
        <form className="max-w-sm space-y-3" onSubmit={(e) => { e.preventDefault(); run(async () => {
          setMe((await api<Me>("/v1/auth/mfa/disable", { method: "POST", body: { password: pw, code } })).data); reset();
        }); }}>
          <FormError message={err?.message} />
          <Field label="Password">{(id) => <PasswordInput id={id} value={pw} onChange={(e) => setPw(e.target.value)} autoComplete="current-password" />}</Field>
          <Field label="Authenticator or recovery code">{(id) => <input id={id} value={code} onChange={(e) => setCode(e.target.value.slice(0, 32))} autoComplete="one-time-code" className={inputCls} />}</Field>
          <div className="flex gap-2"><Button type="submit" variant="danger" pending={pending} disabled={!pw || code.length < 6}>Turn off two-step verification</Button><Button type="button" variant="ghost" onClick={reset}>Cancel</Button></div>
        </form>
      )}
    </div>
  );
}

function Sessions() {
  const { data, error, loading, reload } = useResource<Session[]>("/v1/auth/sessions");
  const revoke = useMutation((id: string) => api(`/v1/auth/sessions/${id}/revoke`, { method: "POST" }));
  const others = useMutation(() => api("/v1/auth/sessions/revoke-others", { method: "POST" }));
  if (error) return <ErrorState error={error} retry={reload} />;
  if (loading && !data) return <Loading />;
  const list = data ?? [];
  return (
    <div className="space-y-3">
      <ul className="divide-y divide-line">
        {list.map((s) => (
          <li key={s.id} className="flex flex-wrap items-center gap-3 py-3">
            <Laptop aria-hidden className="size-4 text-fg-muted" />
            <div className="min-w-0 flex-1">
              <p className="text-sm text-fg">{device(s.user_agent)} {s.current && <Badge tone="ok" className="ml-1">This device</Badge>}</p>
              <p className="text-xs text-fg-muted">Signed in {ago(s.created_at)}, last active {ago(s.last_seen_at)}{s.ip ? `, from ${s.ip}` : ""}</p>
            </div>
            {!s.current && <Button size="sm" variant="ghost" onClick={() => revoke.run(s.id)} pending={revoke.pending}><LogOut aria-hidden className="size-3.5" />Sign out</Button>}
          </li>
        ))}
      </ul>
      {list.length > 1 && <Button size="sm" onClick={() => others.run()} pending={others.pending}>Sign out all other sessions</Button>}
      <InlineError error={revoke.error ?? others.error} />
    </div>
  );
}

export default function AccountPage() {
  const me = useMe();
  if (!me) return <Loading />;
  return (
    <>
      <PageHeader title="Account and security" lede="Your profile, password, two-step verification and signed-in devices." />
      <div className="grid gap-4 xl:grid-cols-2">
        <Panel title="Profile"><Profile me={me} /></Panel>
        <Panel title="Two-step verification" description={me.mfa_required ? "Required for your role." : "Recommended for everyone."}><TwoStep me={me} /></Panel>
        <Panel title="Password" description="Changing it signs out your other sessions."><div className="max-w-sm"><ChangePassword me={me} onDone={setMe} /></div></Panel>
        <Panel title="Where you're signed in" description={`Sessions end after ${me.session.idle_minutes} minutes of inactivity or ${me.session.absolute_hours} hours in total.`}><Sessions /></Panel>
      </div>
    </>
  );
}
