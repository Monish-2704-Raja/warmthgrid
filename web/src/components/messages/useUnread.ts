"use client";

import { useSyncExternalStore } from "react";
import { api } from "@/lib/api";

export type ChannelSummary = {
  id: string; name: string; topic: string; read_roles: string[]; post_roles: string[]; unread: number; can_post: boolean;
  last_message: { body: string; author_name: string; created_at: string; deleted: boolean } | null;
};

// One shared poller for the unread badge and the channel list.
let channels: ChannelSummary[] = [];
const listeners = new Set<() => void>();
let subscribers = 0;
let timer: ReturnType<typeof setInterval> | null = null;
let inflight = false;

export async function refreshChannels() {
  if (inflight || document.visibilityState === "hidden") return;
  inflight = true;
  try {
    channels = (await api<ChannelSummary[]>("/v1/channels")).data;
    listeners.forEach((l) => l());
  } catch {
    /* badge is best-effort; the messages page shows errors */
  } finally {
    inflight = false;
  }
}

function subscribe(cb: () => void) {
  listeners.add(cb);
  if (subscribers++ === 0) {
    refreshChannels();
    timer = setInterval(refreshChannels, 20_000);
    document.addEventListener("visibilitychange", refreshChannels);
  }
  return () => {
    listeners.delete(cb);
    if (--subscribers === 0) {
      if (timer) clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshChannels);
    }
  };
}

export function useChannels(): ChannelSummary[] {
  return useSyncExternalStore(subscribe, () => channels, () => channels);
}

export function useUnread(): number {
  const list = useChannels();
  return list.reduce((n, c) => n + c.unread, 0);
}
