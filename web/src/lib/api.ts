"use client";

import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";
import type { Envelope, Role } from "./types";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8787").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: { field: string; message: string }[]) {
    super(message);
  }
}

// ----------------------------------------------------------------- role (demo auth)
const ROLE_KEY = "wg.role";
const roleListeners = new Set<() => void>();

export function getRole(): Role {
  if (typeof window === "undefined") return "coordinator";
  return (localStorage.getItem(ROLE_KEY) as Role) || "coordinator";
}

export function setRole(r: Role) {
  localStorage.setItem(ROLE_KEY, r);
  roleListeners.forEach((l) => l());
  invalidate();
}

export function useRole(): Role {
  return useSyncExternalStore(
    (cb) => (roleListeners.add(cb), () => roleListeners.delete(cb)),
    getRole,
    () => "coordinator" as Role,
  );
}

// ----------------------------------------------------------------- fetch
export function newKey() {
  return crypto.randomUUID();
}

export async function api<T>(
  path: string,
  init: { method?: string; body?: unknown; ifMatch?: number; idempotencyKey?: string; signal?: AbortSignal } = {},
): Promise<{ data: T; meta: Envelope<T>["meta"] }> {
  const headers: Record<string, string> = { "X-Demo-Role": getRole(), "X-Demo-User": `demo-${getRole()}` };
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  if (init.ifMatch !== undefined) headers["If-Match"] = String(init.ifMatch);
  if (init.idempotencyKey) headers["Idempotency-Key"] = init.idempotencyKey;
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method: init.method ?? "GET",
      headers,
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
      signal: init.signal,
      cache: "no-store",
    });
  } catch (e) {
    if ((e as Error).name === "AbortError") throw e;
    throw new ApiError(0, "NETWORK", `Can't reach the WarmthGrid API at ${API_URL}. Start the backend and retry.`);
  }
  let body: Envelope<T> | null = null;
  try {
    body = (await res.json()) as Envelope<T>;
  } catch {
    /* non-JSON */
  }
  if (!res.ok || !body || body.error) {
    const err = body?.error;
    throw new ApiError(res.status, err?.code ?? "HTTP_" + res.status, err?.message ?? res.statusText, err?.details);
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
