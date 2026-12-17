"use client";

import { useState } from "react";
import { api, ApiError, setMe, type Me } from "@/lib/api";
import { Button } from "@/components/ui/primitives";
import { Field, FormError, PasswordInput, PasswordRules, passwordChecks } from "./fields";

export async function signOut() {
  try {
    await api("/v1/auth/logout", { method: "POST" });
  } finally {
    setMe(null);
    window.location.assign("/login?reason=signed_out");
  }
}

export function ChangePassword({ me, onDone, temporary }: { me: Me; onDone: (me: Me) => void; temporary?: boolean }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [err, setErr] = useState<ApiError | null>(null);
  const [pending, setPending] = useState(false);
  const [saved, setSaved] = useState(false);
  const ok = passwordChecks(next, me.user.email, me.user.name).every((c) => c.ok) && next === confirm && current.length > 0;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setPending(true);
    try {
      const { data } = await api<Me>("/v1/auth/password", { method: "POST", body: { current_password: current, new_password: next } });
      setCurrent(""); setNext(""); setConfirm("");
      setSaved(true);
      onDone(data);
    } catch (e) {
      setErr(e as ApiError);
    } finally {
      setPending(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-4">
      <FormError message={err?.message} details={err?.details?.map((d) => d.message).filter(Boolean)} />
      {saved && !temporary && <p role="status" className="text-sm text-emerald">Password changed. Your other sessions were signed out.</p>}
      <Field label={temporary ? "Temporary password" : "Current password"}>
        {(id) => <PasswordInput id={id} value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" required />}
      </Field>
      <Field label="New password">
        {(id) => <PasswordInput id={id} value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" required maxLength={128} />}
      </Field>
      <PasswordRules password={next} email={me.user.email} name={me.user.name} />
      <Field label="Confirm new password" error={confirm && next !== confirm ? "Passwords don't match." : null}>
        {(id, d) => <PasswordInput id={id} aria-describedby={d} aria-invalid={!!confirm && next !== confirm} value={confirm}
          onChange={(e) => setConfirm(e.target.value)} autoComplete="new-password" required />}
      </Field>
      <Button type="submit" variant="primary" pending={pending} disabled={!ok}>{temporary ? "Save and continue" : "Change password"}</Button>
    </form>
  );
}
