"use client";

import { ArrowLeft } from "lucide-react";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { Button } from "@/components/ui/primitives";
import { Field, FormError, PasswordInput, inputCls } from "@/components/account/fields";

type LoginResult = { status: "signed_in"; restriction: string | null } | { status: "mfa_required"; expires_at: string };

/** Only same-site paths: never redirect to another origin after sign-in. */
function safeNext(raw: string | null): string {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || raw.startsWith("/\\") || raw.startsWith("/login")) return "/";
  return raw;
}

export function LoginForm() {
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const [step, setStep] = useState<"password" | "code">("password");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const [err, setErr] = useState<ApiError | null>(null);
  const [pending, setPending] = useState(false);
  const codeRef = useRef<HTMLInputElement>(null);
  const notice = params.get("reason") === "expired" ? "Your session ended. Sign in again to continue." :
    params.get("reason") === "signed_out" ? "You've signed out." : null;

  useEffect(() => {
    if (step === "code") codeRef.current?.focus();
  }, [step, useRecovery]);

  const finish = (restriction: string | null) => window.location.assign(restriction ? "/setup" : next);

  const submitPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setPending(true);
    try {
      const { data } = await api<LoginResult>("/v1/auth/login", { method: "POST", body: { email: email.trim(), password } });
      if (data.status === "mfa_required") {
        setPassword("");
        setStep("code");
      } else finish(data.restriction);
    } catch (e) {
      const ae = e as ApiError;
      setErr(ae.code === "VALIDATION_ERROR" ? new ApiError(400, ae.code, "Enter a valid email address and your password.") : ae);
    } finally {
      setPending(false);
    }
  };

  const submitCode = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setPending(true);
    try {
      const { data } = await api<{ restriction: string | null }>("/v1/auth/mfa/verify", { method: "POST", body: { code: code.trim() } });
      finish(data.restriction);
    } catch (e) {
      const ae = e as ApiError;
      if (ae.code === "CHALLENGE_EXPIRED") {
        setStep("password");
        setCode("");
      }
      setErr(ae);
    } finally {
      setPending(false);
    }
  };

  if (step === "code") {
    return (
      <form onSubmit={submitCode} className="space-y-6" noValidate>
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-fg">Two-step verification</h1>
          <p className="mt-1.5 text-sm text-fg-muted">
            {useRecovery ? "Enter one of the recovery codes you saved when you set up two-step verification."
              : "Open your authenticator app and enter the 6-digit code for WarmthGrid."}
          </p>
        </div>
        <FormError message={err?.message} />
        <Field label={useRecovery ? "Recovery code" : "Authentication code"}>
          {(id) => useRecovery ? (
            <input ref={codeRef} id={id} value={code} onChange={(e) => setCode(e.target.value.slice(0, 32))} autoComplete="off"
              autoCapitalize="none" spellCheck={false} placeholder="xxxxx-xxxxx" required className={`${inputCls} num tracking-wider`} />
          ) : (
            <input ref={codeRef} id={id} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
              inputMode="numeric" autoComplete="one-time-code" pattern="\d{6}" required className={`${inputCls} num text-base tracking-[0.4em]`} />
          )}
        </Field>
        <Button type="submit" variant="primary" pending={pending} disabled={useRecovery ? code.trim().length < 10 : code.length !== 6} className="h-10 w-full">
          Verify and sign in
        </Button>
        <div className="flex items-center justify-between text-sm">
          <button type="button" onClick={() => { setStep("password"); setCode(""); setErr(null); }} className="inline-flex items-center gap-1 rounded text-fg-muted hover:text-fg">
            <ArrowLeft aria-hidden className="size-3.5" />Back
          </button>
          <button type="button" onClick={() => { setUseRecovery((r) => !r); setCode(""); setErr(null); }} className="rounded text-emerald hover:underline">
            {useRecovery ? "Use authenticator app" : "Use a recovery code"}
          </button>
        </div>
      </form>
    );
  }

  return (
    <form onSubmit={submitPassword} className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-fg">Sign in to WarmthGrid</h1>
        <p className="mt-1.5 text-sm text-fg-muted">Use the work email your coordinator registered for you.</p>
      </div>
      {notice && !err && <p role="status" className="rounded-md border border-line bg-graphite px-3 py-2.5 text-sm text-fg-muted">{notice}</p>}
      <FormError message={err?.message} />
      <div className="space-y-4">
        <Field label="Email">
          {(id) => <input id={id} type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username"
            autoCapitalize="none" spellCheck={false} required maxLength={254} className={inputCls} />}
        </Field>
        <Field label="Password">
          {(id) => <PasswordInput id={id} value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" required maxLength={256} />}
        </Field>
      </div>
      <Button type="submit" variant="primary" pending={pending} disabled={!email || !password} className="h-10 w-full">Sign in</Button>
      <p className="text-xs leading-5 text-fg-muted">
        Forgotten your password or lost your phone? Ask a WarmthGrid administrator to reset it. For your security, passwords can&rsquo;t be reset by email.
      </p>
    </form>
  );
}
