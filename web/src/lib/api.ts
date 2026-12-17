"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { Envelope, Role } from "./types";

/** All requests go to this app's own server, which proxies to the private API. */
const BASE = "/api";

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: { field: string; reason?: string; message: string }[]) {
    super(message);
  }
}

// ----------------------------------------------------------------- session
export type SessionUser = {
  id: string; email: string; name: string; role: Role; status: "active" | "disabled"; must_change_password: boolean;
  mfa_enabled: boolean; recovery_codes_left: number; created_at: string; last_login_at: string | null; locked: boolean;
};
export type Me = { user: SessionUser; restriction: "password_change" | "mfa_enrollment" | null; mfa_required: boolean;
  session: { idle_minutes: number; absolute_hours: number } };

let me: Me | null = null;
const meListeners = new Set<() => void>();
export function setMe(next: Me | null) {
  me = next;
  meListeners.forEach((l) => l());
}
export function useMe(): Me | null {
  return useSyncExternalStore((cb) => (meListeners.add(cb), () => meListeners.delete(cb)), () => me, () => null);
}
export function useRole(): Role {
  return useMe()?.user.role ?? "viewer";
}

let redirecting = false;
function onAuthFailure(err: ApiError, path: string) {
  if (typeof window === "undefined" || redirecting || path.startsWith("/v1/auth/login") || path.startsWith("/v1/auth/mfa/verify")) return;
  if (err.status === 401) {
    redirecting = true;
    const here = window.location.pathname + window.location.search;
    window.location.assign(`/login?reason=expired&next=${encodeURIComponent(here)}`);
  } else if (err.code === "ACTION_REQUIRED" && window.location.pathname !== "/setup") {
    redirecting = true;
    window.location.assign("/setup");
  }
}

// ----------------------------------------------------------------- fetch
export function newKey() {
  return crypto.randomUUID();
}

export async function api<T>(
  path: string,
  init: { method?: string; body?: unknown; ifMatch?: number; idempotencyKey?: string; signal?: AbortSignal } = {},
): Promise<{ data: T; meta: Envelope<T>["meta"] }> {
  const headers: Record<string, string> = { "X-Requested-With": "warmthgrid", Accept: "application/json" };
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  if (init.ifMatch !== undefined) headers["If-Match"] = String(init.ifMatch);
  if (init.idempotencyKey) headers["Idempotency-Key"] = init.idempotencyKey;
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      method: init.method ?? "GET",
      headers,
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
      signal: init.signal,
      cache: "no-store",
      credentials: "same-origin",
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "NETWORK", "Can't reach WarmthGrid. Check your connection and try again.");
  }
  let body: Envelope<T> | null = null;
  try {
    body = (await res.json()) as Envelope<T>;
  } catch {
    /* non-JSON */
  }
  if (!res.ok || !body || body.error) {
    const err = body?.error;
    const e = new ApiError(res.status, err?.code ?? "HTTP_" + res.status, err?.message ?? "Something went wrong. Try again.", err?.details);
    onAuthFailure(e, path);
    throw e;
  }
  return { data: body.data, meta: body.meta };
}

// ----------------------------------------------------------------- resource cache
// Tiny stale-while-revalidate cache: every mounted useResource refetches after a mutation calls invalidate().
let epoch = 0;
const epochListeners = new Set<() => void>();
const cache = new Map<string, unknown>();

export function invalidate() {
  epoch += 1;
  epochListeners.forEach((l) => l());
}

function useEpoch() {
  return useSyncExternalStore(
    (cb) => (epochListeners.add(cb), () => epochListeners.delete(cb)),
    () => epoch,
    () => 0,
  );
}

export function useResource<T>(path: string | null) {
  const ep = useEpoch();
  const [data, setData] = useState<T | undefined>(() => (path ? (cache.get(path) as T | undefined) : undefined));
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(!data);
  const [tick, setTick] = useState(0);
  const pathRef = useRef(path);
  pathRef.current = path;

  useEffect(() => {
    if (!path) return;
    const ctrl = new AbortController();
    if (cache.has(path)) setData(cache.get(path) as T);
    setLoading(true);
    api<T>(path, { signal: ctrl.signal })
      .then(({ data }) => {
        cache.set(path, data);
        if (pathRef.current === path) {
          setData(data);
          setError(null);
        }
      })
      .catch((e) => {
        if ((e as Error).name !== "AbortError") setError(e as ApiError);
      })
      .finally(() => !ctrl.signal.aborted && setLoading(false));
    return () => ctrl.abort();
  }, [path, ep, tick]);

  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload };
}

/** Run a mutation, then refresh every mounted resource. */
export function useMutation<A extends unknown[], R>(fn: (...args: A) => Promise<R>) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  // Keep the latest fn in a ref so `run` has a stable identity: callers pass
  // inline closures, and an unstable `run` re-fires effects that depend on it.
  const fnRef = useRef(fn);
  useEffect(() => { fnRef.current = fn; });
  const run = useCallback(
    async (...args: A): Promise<R | undefined> => {
      setPending(true);
      setError(null);
      try {
        const r = await fnRef.current(...args);
        invalidate();
        return r;
      } catch (e) {
        setError(e as ApiError);
        return undefined;
      } finally {
        setPending(false);
      }
    },
    [],
  );
  return { run, pending, error, clearError: () => setError(null) };
}
