"use client";

import { KeyRound, LockOpen, ShieldOff, UserPlus } from "lucide-react";
import { useState } from "react";
import { api, ApiError, useMe, useMutation, useResource, type SessionUser } from "@/lib/api";
import { ago, roleLabel } from "@/lib/format";
import type { Role } from "@/lib/types";
import { Badge, Button, EmptyState, ErrorState, InlineError, Loading, PageHeader, Panel, cx } from "@/components/ui/primitives";
import { Field, FormError, inputCls } from "@/components/account/fields";

const ROLES: Role[] = ["viewer", "field_volunteer", "coordinator", "admin"];
const ROLE_NOTE: Record<Role, string> = {
  viewer: "Reads dashboards and messages", field_volunteer: "Reports conditions, confirms deliveries",
  coordinator: "Plans, approves and dispatches", admin: "Everything, plus accounts",
};
const selectCls = "h-9 rounded-md border border-line-strong bg-graphite px-2.5 text-sm text-fg outline-none focus:border-emerald";

/** Shows a one-time password exactly once, for the admin to pass on in person or by phone. */
function OneTimePassword({ who, password, onClose }: { who: string; password: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div role="alert" className="space-y-3 rounded-md border border-emerald/40 bg-emerald-wash p-4">
      <p className="text-sm text-fg">Temporary password for <strong className="font-medium">{who}</strong>. It&rsquo;s shown only once; they&rsquo;ll choose their own at first sign-in.</p>
      <div className="flex flex-wrap items-center gap-2">
        <code className="num rounded-md border border-line bg-graphite px-3 py-2 text-sm tracking-wide text-fg">{password}</code>
        <Button size="sm" onClick={() => navigator.clipboard.writeText(password).then(() => setCopied(true))}>{copied ? "Copied" : "Copy"}</Button>
        <Button size="sm" variant="ghost" onClick={onClose}>Done</Button>
      </div>
      <p className="text-xs text-fg-muted">Share it over a separate channel, such as a phone call. Never post it in WarmthGrid messages.</p>
    </div>
  );
}

function Invite({ onCreated }: { onCreated: (who: string, pw: string) => void }) {
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState<Role>("field_volunteer");
  const [err, setErr] = useState<ApiError | null>(null);
  const create = useMutation(async () => {
    setErr(null);
    try {
      const { data } = await api<{ user: SessionUser; temporary_password: string }>("/v1/users", { method: "POST", body: { email: email.trim(), name: name.trim(), role } });
      onCreated(data.user.email, data.temporary_password);
      setEmail(""); setName("");
    } catch (e) {
      setErr(e as ApiError);
    }
  });
  return (
    <form onSubmit={(e) => { e.preventDefault(); create.run(); }} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[1fr_1fr_14rem_auto] lg:items-end">
      <Field label="Full name">{(id) => <input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={80} required autoComplete="off" className={inputCls} />}</Field>
      <Field label="Work email">{(id) => <input id={id} type="email" value={email} onChange={(e) => setEmail(e.target.value)} maxLength={254} required autoComplete="off" className={inputCls} />}</Field>
      <Field label="Role">{(id) => (
        <select id={id} value={role} onChange={(e) => setRole(e.target.value as Role)} className={cx(selectCls, "h-10 w-full")}>
          {ROLES.map((r) => <option key={r} value={r}>{roleLabel[r]}</option>)}
        </select>
      )}</Field>
      <Button type="submit" variant="primary" pending={create.pending} disabled={!email || !name} className="h-10"><UserPlus aria-hidden className="size-4" />Add person</Button>
      <p className="text-xs text-fg-muted sm:col-span-2 lg:col-span-4">{ROLE_NOTE[role]}.</p>
      {err && <div className="sm:col-span-2 lg:col-span-4"><FormError message={err.message} /></div>}
    </form>
  );
}

export default function UsersPage() {
  const me = useMe();
  const { data, error, loading, reload } = useResource<SessionUser[]>(me?.user.role === "admin" ? "/v1/users" : null);
  const [otp, setOtp] = useState<{ who: string; pw: string } | null>(null);
  const update = useMutation((id: string, body: Partial<{ role: Role; status: "active" | "disabled" }>) => api(`/v1/users/${id}`, { method: "PUT", body }));
  const action = useMutation(async (u: SessionUser, what: "reset-password" | "reset-mfa" | "unlock") => {
    const { data } = await api<{ temporary_password?: string }>(`/v1/users/${u.id}/${what}`, { method: "POST" });
    if (data.temporary_password) setOtp({ who: u.email, pw: data.temporary_password });
  });

  if (me && me.user.role !== "admin") return <EmptyState title="Administrators only">Ask an administrator to add or change accounts.</EmptyState>;
  if (error) return <ErrorState error={error} retry={reload} />;

  return (
    <>
      <PageHeader title="Users" lede="Add staff, set their role, and recover locked accounts. Every change is recorded in the audit log." />
      <div className="space-y-4">
        <Panel title="Add a person" description="They sign in with a temporary password, then choose their own. Coordinators and administrators must also set up two-step verification.">
          <Invite onCreated={(who, pw) => setOtp({ who, pw })} />
        </Panel>
        {otp && <OneTimePassword who={otp.who} password={otp.pw} onClose={() => setOtp(null)} />}
        <Panel title="People" bodyClassName="p-0" description={data ? `${data.length} account${data.length === 1 ? "" : "s"}` : undefined}>
          {loading && !data ? <div className="p-4"><Loading /></div> : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] text-sm">
                <thead className="text-left text-xs text-fg-muted">
                  <tr className="border-b border-line">
                    <th scope="col" className="px-4 py-2.5 font-normal">Person</th>
                    <th scope="col" className="px-4 py-2.5 font-normal">Role</th>
                    <th scope="col" className="px-4 py-2.5 font-normal">Status</th>
                    <th scope="col" className="px-4 py-2.5 font-normal">Last sign-in</th>
                    <th scope="col" className="px-4 py-2.5 text-right font-normal"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {(data ?? []).map((u) => {
                    const self = u.id === me?.user.id;
                    return (
                      <tr key={u.id} className={cx(u.status === "disabled" && "text-fg-muted")}>
                        <td className="px-4 py-3">
                          <p className="font-medium text-fg">{u.name}{self && <span className="ml-1.5 text-xs font-normal text-fg-muted">(you)</span>}</p>
                          <p className="text-xs text-fg-muted">{u.email}</p>
                        </td>
                        <td className="px-4 py-3">
                          <select aria-label={`Role for ${u.name}`} value={u.role} disabled={self || update.pending}
                            onChange={(e) => update.run(u.id, { role: e.target.value as Role })} className={selectCls}>
                            {ROLES.map((r) => <option key={r} value={r}>{roleLabel[r]}</option>)}
                          </select>
                        </td>
                        <td className="px-4 py-3">
                          <span className="flex flex-wrap gap-1">
                            {u.status === "disabled" ? <Badge tone="muted">Disabled</Badge> : u.locked ? <Badge tone="crit">Locked</Badge> : <Badge tone="ok">Active</Badge>}
                            {u.mfa_enabled ? <Badge tone="info">2-step</Badge> : null}
                            {u.must_change_password && <Badge tone="warn">Awaiting first sign-in</Badge>}
                          </span>
                        </td>
                        <td className="num px-4 py-3 text-fg-muted">{ago(u.last_login_at)}</td>
                        <td className="px-4 py-3">
                          {!self && (
                            <span className="flex justify-end gap-1">
                              {u.locked && <Button size="sm" variant="ghost" onClick={() => action.run(u, "unlock")} title="Unlock"><LockOpen aria-hidden className="size-3.5" />Unlock</Button>}
                              <Button size="sm" variant="ghost" title="Issue a new temporary password" onClick={() => confirm(`Reset ${u.name}'s password? They'll be signed out everywhere.`) && action.run(u, "reset-password")}>
                                <KeyRound aria-hidden className="size-3.5" />Reset password</Button>
                              {u.mfa_enabled && <Button size="sm" variant="ghost" title="Remove their authenticator so they can set it up again" onClick={() => confirm(`Reset two-step verification for ${u.name}? Use this only if they've lost their phone and recovery codes.`) && action.run(u, "reset-mfa")}>
                                <ShieldOff aria-hidden className="size-3.5" />Reset 2-step</Button>}
                              <Button size="sm" variant={u.status === "active" ? "danger" : "secondary"}
                                onClick={() => (u.status === "active" ? confirm(`Disable ${u.name}? They'll be signed out and can't sign in until re-enabled.`) : true) && update.run(u.id, { status: u.status === "active" ? "disabled" : "active" })}>
                                {u.status === "active" ? "Disable" : "Enable"}
                              </Button>
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <div className="px-4 pb-3"><InlineError error={update.error ?? action.error} /></div>
        </Panel>
      </div>
    </>
  );
}
