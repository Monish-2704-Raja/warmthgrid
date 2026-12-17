"use client";

import { useEffect, useState } from "react";
import { api, setMe, type Me } from "@/lib/api";
import { FormError } from "@/components/account/fields";
import { ChangePassword, signOut } from "@/components/account/ChangePassword";
import { MfaSetup } from "@/components/account/MfaSetup";

/** Required first-run steps: replace a temporary password, then enrol two-step
 *  verification when the role requires it. The rest of the app stays locked until done. */
export default function SetupPage() {
  const [me, setLocal] = useState<Me | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);

  useEffect(() => { document.title = "Finish setting up | WarmthGrid"; }, []);
  useEffect(() => {
    api<Me>("/v1/auth/me").then(({ data }) => {
      if (!data.restriction) window.location.replace("/");
      else setLocal(data);
    }).catch((e) => e.status !== 401 && setLoadErr((e as Error).message));
  }, []);

  const advance = (next: Me) => {
    if (!next.restriction) {
      setMe(next);
      window.location.replace("/");
    } else setLocal(next);
  };

  if (loadErr) return <FormError message={loadErr} />;
  if (!me) return <p role="status" className="text-sm text-fg-muted">Loading your account…</p>;
  const steps = [me.user.must_change_password && "password", me.mfa_required && "mfa"].filter(Boolean) as string[];
  const current = me.restriction === "password_change" ? "password" : "mfa";

  return (
    <div className="space-y-6">
      <div>
        {steps.length > 1 && <p className="mb-1 text-xs text-fg-muted">Step {steps.indexOf(current) + 1} of {steps.length}</p>}
        <h1 className=" text-xl font-semibold tracking-tight text-fg">
          {current === "password" ? "Choose your own password" : "Protect your account with two-step verification"}
        </h1>
        <p className="mt-1.5 text-sm text-fg-muted">
          {current === "password"
            ? `Welcome, ${me.user.name.split(" ")[0]}. You signed in with a temporary password; replace it before continuing.`
            : "Your role can approve dispatches and change inventory, so WarmthGrid asks for a code from your phone at each sign-in."}
        </p>
      </div>
      {current === "password" ? <ChangePassword me={me} onDone={advance} temporary /> : <MfaSetup onDone={advance} />}
      <button onClick={signOut} className="rounded text-sm text-fg-muted hover:text-fg">Sign out</button>
    </div>
  );
}
