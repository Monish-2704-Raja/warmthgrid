"use client";

import QRCode from "qrcode";
import { Copy, Download, KeyRound } from "lucide-react";
import { useEffect, useState } from "react";
import { api, ApiError, type Me } from "@/lib/api";
import { Button } from "@/components/ui/primitives";
import { Field, FormError, inputCls } from "./fields";

type Setup = { secret: string; otpauth_uri: string };

/** Authenticator enrolment: scan → confirm a code → save recovery codes. */
export function MfaSetup({ onDone }: { onDone: (me: Me) => void }) {
  const [setup, setSetup] = useState<Setup | null>(null);
  const [qr, setQr] = useState<string | null>(null);
  const [code, setCode] = useState("");
  const [err, setErr] = useState<ApiError | null>(null);
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<{ me: Me; codes: string[] } | null>(null);

  const start = async () => {
    setErr(null);
    setPending(true);
    try {
      const { data } = await api<Setup>("/v1/auth/mfa/setup", { method: "POST" });
      setSetup(data);
      setQr(await QRCode.toDataURL(data.otpauth_uri, { margin: 1, width: 192, color: { dark: "#000000", light: "#ffffff" } }));
    } catch (e) {
      setErr(e as ApiError);
    } finally {
      setPending(false);
    }
  };

  const confirm = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(null);
    setPending(true);
    try {
      const { data } = await api<Me & { recovery_codes: string[] }>("/v1/auth/mfa/enable", { method: "POST", body: { code } });
      setResult({ me: data, codes: data.recovery_codes });
    } catch (e) {
      setErr(e as ApiError);
    } finally {
      setPending(false);
    }
  };

  if (result) return <RecoveryCodes codes={result.codes} onContinue={() => onDone(result.me)} />;

  if (!setup) {
    return (
      <div className="space-y-4">
        <p className="text-sm text-fg-muted">
          You&rsquo;ll need an authenticator app on your phone, such as Google Authenticator, Microsoft Authenticator or 1Password.
          Each sign-in will ask for the 6-digit code it shows.
        </p>
        <FormError message={err?.message} />
        <Button variant="primary" onClick={start} pending={pending}><KeyRound aria-hidden className="size-4" />Set up authenticator</Button>
      </div>
    );
  }

  return (
    <form onSubmit={confirm} className="space-y-5">
      <ol className="space-y-5 text-sm">
        <li className="space-y-3">
          <p><span className="font-medium text-fg">Scan this code</span> <span className="text-fg-muted">with your authenticator app.</span></p>
          <div className="flex flex-wrap items-start gap-4">
            {/* eslint-disable-next-line @next/next/no-img-element -- local data: URL, nothing to optimise */}
            {qr && <img src={qr} alt="QR code for your authenticator app" width={160} height={160} className="rounded-md border border-line bg-white p-1" />}
            <div className="min-w-0 flex-1 space-y-1.5">
              <p className="text-xs text-fg-muted">Can&rsquo;t scan? Enter this key instead:</p>
              <code className="num block break-all rounded-md border border-line bg-graphite-2 px-2.5 py-2 text-xs tracking-wider text-fg">
                {setup.secret.match(/.{1,4}/g)?.join(" ")}
              </code>
            </div>
          </div>
        </li>
        <li>
          <Field label="Enter the 6-digit code from the app" error={err?.message}>
            {(id, d) => (
              <input id={id} aria-describedby={d} aria-invalid={!!err} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                inputMode="numeric" autoComplete="one-time-code" pattern="\d{6}" required className={`${inputCls} num max-w-40 tracking-[0.3em]`} />
            )}
          </Field>
        </li>
      </ol>
      <Button type="submit" variant="primary" pending={pending} disabled={code.length !== 6}>Turn on two-step verification</Button>
    </form>
  );
}

export function RecoveryCodes({ codes, onContinue, continueLabel = "I've saved my codes" }: { codes: string[]; onContinue?: () => void; continueLabel?: string }) {
  const [copied, setCopied] = useState(false);
  const text = `WarmthGrid recovery codes\nEach code works once. Keep them somewhere safe.\n\n${codes.join("\n")}\n`;
  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 2000);
    return () => clearTimeout(t);
  }, [copied]);
  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: "warmthgrid-recovery-codes.txt" });
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="space-y-4">
      <div>
        <p className="text-sm font-medium text-fg">Save your recovery codes</p>
        <p className="mt-1 text-sm text-fg-muted">If you lose your phone, each of these codes signs you in once. You won&rsquo;t see them again.</p>
      </div>
      <ul className="num grid grid-cols-2 gap-x-6 gap-y-1.5 rounded-md border border-line bg-graphite-2 p-4 text-sm tracking-wide text-fg">
        {codes.map((c) => <li key={c}>{c}</li>)}
      </ul>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={() => navigator.clipboard.writeText(text).then(() => setCopied(true))}>
          <Copy aria-hidden className="size-3.5" />{copied ? "Copied" : "Copy"}
        </Button>
        <Button size="sm" onClick={download}><Download aria-hidden className="size-3.5" />Download</Button>
        {onContinue && <Button variant="primary" size="sm" className="ml-auto" onClick={onContinue}>{continueLabel}</Button>}
      </div>
      <p aria-live="polite" className="sr-only">{copied ? "Recovery codes copied" : ""}</p>
    </div>
  );
}
