"use client";

import { ArrowLeft, Hash, Lock, MapPin, Send, Trash2, Truck } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, ApiError, useMe, useResource } from "@/lib/api";
import { roleLabel } from "@/lib/format";
import type { Role } from "@/lib/types";
import { Button, EmptyState, ErrorState, InlineError, Loading, PageHeader, cx } from "@/components/ui/primitives";
import { refreshChannels, useChannels, type ChannelSummary } from "@/components/messages/useUnread";

type Ref = { type: "location" | "dispatch"; id: string };
type Msg = { id: string; channel_id: string; author_id: string; author_name: string; author_role: string; body: string;
  ref: Ref | null; kind: "user" | "system"; created_at: string; deleted: boolean };
type Loc = { id: string; name: string };

const time = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata" });
const day = (iso: string) => {
  const d = new Date(iso);
  const today = new Date();
  const y = new Date(Date.now() - 864e5);
  const same = (a: Date, b: Date) => a.toDateString() === b.toDateString();
  return same(d, today) ? "Today" : same(d, y) ? "Yesterday" : d.toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" });
};

function ChannelList({ list, active, onPick }: { list: ChannelSummary[]; active: string | null; onPick: (id: string) => void }) {
  return (
    <nav aria-label="Channels">
      <ul className="space-y-0.5">
        {list.map((c) => {
          const restricted = !c.read_roles.includes("viewer");
          return (
            <li key={c.id}>
              <button onClick={() => onPick(c.id)} aria-current={active === c.id ? "page" : undefined}
                className={cx("flex w-full items-start gap-2 rounded-md px-2.5 py-2 text-left transition-colors", active === c.id ? "bg-graphite-2" : "hover:bg-graphite-2/60")}>
                {restricted ? <Lock aria-hidden className="mt-0.5 size-3.5 shrink-0 text-fg-faint" /> : <Hash aria-hidden className="mt-0.5 size-3.5 shrink-0 text-fg-faint" />}
                <span className="min-w-0 flex-1">
                  <span className={cx("block truncate text-sm", c.unread ? "font-semibold text-fg" : "text-fg-muted")}>{c.name}</span>
                  {c.last_message && <span className="block truncate text-xs text-fg-faint">{c.last_message.deleted ? "Message deleted" : `${c.last_message.author_name}: ${c.last_message.body}`}</span>}
                </span>
                {c.unread > 0 && <span className="num mt-0.5 rounded-full bg-emerald px-1.5 text-2xs font-semibold leading-4 text-on-accent">{c.unread}<span className="sr-only"> unread</span></span>}
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}

function RefChip({ r, locs }: { r: Ref; locs: Map<string, string> }) {
  const Icon = r.type === "location" ? MapPin : Truck;
  const href = r.type === "location" ? `/map?location=${encodeURIComponent(r.id)}` : "/dispatch";
  return (
    <Link href={href} className="mt-1.5 inline-flex items-center gap-1 rounded-md border border-line bg-graphite-2 px-2 py-0.5 text-xs text-fg-muted hover:border-line-strong hover:text-fg">
      <Icon aria-hidden className="size-3" />{r.type === "location" ? locs.get(r.id) ?? r.id : `Plan ${r.id}`}
    </Link>
  );
}

function Thread({ channel, locs }: { channel: ChannelSummary; locs: Map<string, string> }) {
  const me = useMe();
  const myId = me?.user.id;
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [older, setOlder] = useState<string | null>(null);
  const [err, setErr] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(true);
  const [body, setBody] = useState("");
  const [ref, setRef] = useState("");
  const [sending, setSending] = useState(false);
  const [sendErr, setSendErr] = useState<ApiError | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);

  const load = useCallback(async () => {
    try {
      const r = await api<Msg[]>(`/v1/channels/${channel.id}/messages?limit=50`);
      setMsgs((prev) => {
        // keep any earlier pages already loaded
        const ids = new Set(r.data.map((m) => m.id));
        const keep = prev.filter((m) => !ids.has(m.id) && m.created_at < (r.data[0]?.created_at ?? ""));
        return [...keep, ...r.data];
      });
      setOlder((o) => o ?? r.meta.next_before ?? null);
      setErr(null);
      if (channel.unread) {
        await api(`/v1/channels/${channel.id}/read`, { method: "POST" });
        refreshChannels();
      }
    } catch (e) {
      setErr(e as ApiError);
    } finally {
      setLoading(false);
    }
  }, [channel.id, channel.unread]);

  useEffect(() => {
    setMsgs([]); setOlder(null); setLoading(true); stick.current = true;
  }, [channel.id]);

  useEffect(() => {
    load();
    const t = setInterval(() => document.visibilityState === "visible" && load(), 8000);
    return () => clearInterval(t);
  }, [load]);

  useLayoutEffect(() => {
    const el = scroller.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [msgs]);

  const loadOlder = async () => {
    if (!older) return;
    const el = scroller.current;
    const h = el?.scrollHeight ?? 0;
    const r = await api<Msg[]>(`/v1/channels/${channel.id}/messages?limit=50&before=${encodeURIComponent(older)}`);
    stick.current = false;
    setMsgs((p) => [...r.data, ...p]);
    setOlder(r.meta.next_before ?? null);
    requestAnimationFrame(() => el && (el.scrollTop = el.scrollHeight - h));
  };

  const send = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const text = body.trim();
    if (!text || sending) return;
    setSending(true); setSendErr(null);
    try {
      const { data } = await api<Msg>(`/v1/channels/${channel.id}/messages`, { method: "POST",
        body: { body: text, ref: ref ? { type: "location", id: ref } : null } });
      stick.current = true;
      setMsgs((p) => [...p, data]);
      setBody(""); setRef("");
      refreshChannels();
    } catch (e) {
      setSendErr(e as ApiError);
    } finally {
      setSending(false);
    }
  };

  const remove = async (m: Msg) => {
    if (!confirm("Delete this message? Others will see that a message was removed.")) return;
    try {
      const { data } = await api<Msg>(`/v1/channels/${channel.id}/messages/${m.id}/delete`, { method: "POST" });
      setMsgs((p) => p.map((x) => (x.id === m.id ? data : x)));
    } catch (e) {
      setSendErr(e as ApiError);
    }
  };

  let lastDay = "";
  return (
    <section aria-label={`#${channel.name}`} className="flex h-full min-h-0 flex-col">
      <header className="border-b border-line px-4 py-3">
        <h2 className="text-sm font-semibold text-fg">#{channel.name}</h2>
        <p className="text-xs text-fg-muted">{channel.topic} Visible to {channel.read_roles.map((r) => roleLabel[r as Role] ?? r).join(", ").toLowerCase()}.</p>
      </header>
      <div ref={scroller} onScroll={(e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40; }}
        className="min-h-0 flex-1 overflow-y-auto px-4 py-3" role="log" aria-live="polite" aria-relevant="additions" tabIndex={0}>
        {older && <div className="pb-3 text-center"><Button size="sm" variant="ghost" onClick={loadOlder}>Load earlier messages</Button></div>}
        {err ? <ErrorState error={err} retry={load} /> : loading ? <Loading rows={4} /> : msgs.length === 0 ? (
          <p className="py-10 text-center text-sm text-fg-muted">No messages yet.{channel.can_post ? " Start the conversation below." : ""}</p>
        ) : (
          <ol className="space-y-1">
            {msgs.map((m) => {
              const d = day(m.created_at);
              const sep = d !== lastDay;
              lastDay = d;
              const mine = m.author_id === myId;
              return (
                <li key={m.id}>
                  {sep && <div className="my-3 flex items-center gap-3 text-2xs text-fg-faint"><span className="h-px flex-1 bg-line" />{d}<span className="h-px flex-1 bg-line" /></div>}
                  {m.kind === "system" ? (
                    <div className="flex items-start gap-2 rounded-md px-2 py-1.5 text-xs text-fg-muted">
                      <Truck aria-hidden className="mt-0.5 size-3.5 shrink-0 text-emerald" />
                      <span className="flex-1">{m.body}{m.ref && <> <RefChip r={m.ref} locs={locs} /></>}</span>
                      <time dateTime={m.created_at} className="num shrink-0 text-fg-faint">{time(m.created_at)}</time>
                    </div>
                  ) : (
                    <div className="group flex gap-3 rounded-md px-2 py-2 hover:bg-graphite-2/50">
                      <span aria-hidden className="mt-0.5 grid size-7 shrink-0 place-items-center rounded-full bg-graphite-2 text-2xs font-semibold text-fg ring-1 ring-line-strong">
                        {m.author_name.split(/\s+/).slice(0, 2).map((p) => p[0]).join("").toUpperCase()}
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className="flex flex-wrap items-baseline gap-x-2 text-xs">
                          <span className="text-sm font-medium text-fg">{m.author_name}</span>
                          <span className="text-fg-faint">{roleLabel[m.author_role as Role] ?? m.author_role}</span>
                          <time dateTime={m.created_at} className="num text-fg-faint">{time(m.created_at)}</time>
                        </p>
                        {m.deleted ? <p className="text-sm italic text-fg-faint">Message deleted</p> : (
                          <>
                            <p className="whitespace-pre-wrap break-words text-sm leading-6 text-fg">{m.body}</p>
                            {m.ref && <RefChip r={m.ref} locs={locs} />}
                          </>
                        )}
                      </div>
                      {!m.deleted && (mine || me?.user.role === "admin") && (
                        <button onClick={() => remove(m)} aria-label="Delete message" title="Delete message"
                          className="grid size-7 shrink-0 place-items-center rounded-md text-fg-faint opacity-0 transition-opacity hover:bg-graphite-2 hover:text-red focus-visible:opacity-100 group-hover:opacity-100">
                          <Trash2 aria-hidden className="size-3.5" />
                        </button>
                      )}
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        )}
      </div>
      {channel.can_post ? (
        <form onSubmit={send} className="border-t border-line p-3">
          <label htmlFor="composer" className="sr-only">Message #{channel.name}</label>
          <textarea id="composer" value={body} onChange={(e) => setBody(e.target.value.slice(0, 2000))} rows={2}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }}
            placeholder={`Message #${channel.name}`}
            className="block w-full resize-none rounded-md border border-line-strong bg-graphite px-3 py-2 text-sm text-fg outline-none placeholder:text-fg-faint focus:border-emerald" />
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <label className="flex items-center gap-1.5 text-xs text-fg-muted">
              <MapPin aria-hidden className="size-3.5" />
              <span className="sr-only">Link a location</span>
              <select value={ref} onChange={(e) => setRef(e.target.value)} className="h-8 max-w-[14rem] rounded-md border border-line-strong bg-graphite px-2 text-xs text-fg outline-none">
                <option value="">No location</option>
                {[...locs].map(([id, name]) => <option key={id} value={id}>{name}</option>)}
              </select>
            </label>
            <span className="num ml-auto text-2xs text-fg-faint">{body.length > 1800 ? `${2000 - body.length} left` : "Enter to send, Shift+Enter for a new line"}</span>
            <Button type="submit" variant="primary" size="sm" pending={sending} disabled={!body.trim()}><Send aria-hidden className="size-3.5" />Send</Button>
          </div>
          <InlineError error={sendErr} />
        </form>
      ) : (
        <p className="border-t border-line px-4 py-3 text-xs text-fg-muted">You can read this channel. Posting is limited to {channel.post_roles.map((r) => roleLabel[r as Role] ?? r).join(", ").toLowerCase()}.</p>
      )}
    </section>
  );
}

export function Messages() {
  const list = useChannels();
  const params = useSearchParams();
  const router = useRouter();
  const active = params.get("c");
  const { data: locations } = useResource<Loc[]>("/v1/locations");
  const locs = new Map((locations ?? []).map((l) => [l.id, l.name]));
  const current = list.find((c) => c.id === active) ?? null;
  const pick = (id: string) => router.replace(`/messages?c=${encodeURIComponent(id)}`, { scroll: false });

  useEffect(() => {
    if (!active && list.length && window.matchMedia("(min-width: 768px)").matches) pick(list[0].id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, list.length]);

  return (
    <>
      <PageHeader title="Messages" lede="Coordinate with field teams. Dispatch updates are posted here automatically." />
      <div className="grid h-[calc(100dvh-13rem)] min-h-[480px] overflow-hidden rounded-lg border border-line bg-graphite md:grid-cols-[260px_1fr]">
        <div className={cx("min-h-0 overflow-y-auto border-line p-2 md:border-r", current && "hidden md:block")}>
          {list.length === 0 ? <Loading rows={3} /> : <ChannelList list={list} active={active} onPick={pick} />}
        </div>
        <div className={cx("min-h-0", !current && "hidden md:block")}>
          {current ? (
            <div className="flex h-full flex-col">
              <button onClick={() => router.replace("/messages")} className="flex items-center gap-1 border-b border-line px-4 py-2 text-xs text-fg-muted md:hidden">
                <ArrowLeft aria-hidden className="size-3.5" />Channels
              </button>
              <div className="min-h-0 flex-1"><Thread key={current.id} channel={current} locs={locs} /></div>
            </div>
          ) : <div className="p-6"><EmptyState title="Pick a channel">Choose a channel to read and reply.</EmptyState></div>}
        </div>
      </div>
    </>
  );
}
