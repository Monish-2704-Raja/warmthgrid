"use client";

import { useEffect, useState, type ReactNode } from "react";
import { api, setMe, useMe, type Me } from "@/lib/api";
import { Brand } from "./Brand";

/** Loads the signed-in account before rendering the app. An expired session or a
 *  required setup step redirects (handled centrally by the API client). */
export function SessionGate({ children }: { children: ReactNode }) {
  const me = useMe();
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    if (me) return;
    api<Me>("/v1/auth/me")
      .then(({ data }) => {
        if (data.restriction) window.location.assign("/setup");
        else setMe(data);
      })
      .catch((e) => e.status !== 401 && setFailed((e as Error).message));
  }, [me]);

  if (me && !me.restriction) return <>{children}</>;
  return (
    <div className="grid min-h-dvh place-items-center bg-ink">
      <div className="flex flex-col items-center gap-4 text-sm text-fg-muted" role="status" aria-live="polite">
        <Brand />
        {failed ? (
          <>
            <p>{failed}</p>
            <button onClick={() => location.reload()} className="h-9 rounded-md border border-line-strong px-3.5 text-fg hover:bg-graphite-2">Try again</button>
          </>
        ) : <span className="h-1 w-24 overflow-hidden rounded-full bg-graphite-2"><span className="block h-full w-1/3 animate-[wg-load_1.1s_ease-in-out_infinite] rounded-full bg-emerald" /></span>}
      </div>
    </div>
  );
}
