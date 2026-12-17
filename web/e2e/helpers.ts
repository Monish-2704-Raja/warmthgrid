import { createHmac } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { STATE_FILE } from "./global-setup";
import { expect, request as pwRequest, type APIRequestContext, type Page } from "@playwright/test";
import { E2E_PASSWORD, WEB } from "../playwright.config";

export type Role = "viewer" | "field_volunteer" | "coordinator" | "admin";
const EMAIL: Record<Role, string> = {
  admin: "admin@example.org", coordinator: "coordinator@example.org", field_volunteer: "field@example.org", viewer: "viewer@example.org",
};
const HEADERS = { Origin: WEB, "X-Requested-With": "warmthgrid" };

// ---------------------------------------------------------------- TOTP (RFC 6238)
// Persisted per run (global-setup clears it) so a restarted worker still knows each enrolled secret.
type State = { secrets: Partial<Record<Role, string>>; lastStep: Partial<Record<Role, number>> };
const load = (): State => { try { return JSON.parse(readFileSync(STATE_FILE, "utf8")); } catch { return { secrets: {}, lastStep: {} }; } };
const save = (s: State) => writeFileSync(STATE_FILE, JSON.stringify(s), { mode: 0o600 });
const secrets = {
  get: (r: Role) => load().secrets[r],
  has: (r: Role) => !!load().secrets[r],
  set: (r: Role, v: string) => { const s = load(); s.secrets[r] = v; save(s); },
};
function b32(s: string): Buffer {
  const A = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const ch of s.replace(/[\s=]/g, "").toUpperCase()) bits += A.indexOf(ch).toString(2).padStart(5, "0");
  return Buffer.from(bits.match(/.{8}/g)!.map((b) => parseInt(b, 2)));
}
export async function totp(role: Role, secret: string): Promise<string> {
  // each code is single-use server-side; wait for a fresh window if this role already used this one
  const used = load().lastStep[role] ?? 0;
  let step = Math.floor(Date.now() / 30000);
  if (step <= used) {
    await new Promise((r) => setTimeout(r, (used + 1) * 30000 - Date.now() + 200));
    step = Math.floor(Date.now() / 30000);
  }
  const st = load(); st.lastStep[role] = step; save(st);
  const msg = Buffer.alloc(8);
  msg.writeBigUInt64BE(BigInt(step));
  const h = createHmac("sha1", b32(secret)).update(msg).digest();
  const o = h[h.length - 1] & 0xf;
  return String((h.readUInt32BE(o) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

// ---------------------------------------------------------------- sign-in
/** Signs in through the real form (enrolling 2-step on first sign-in when the role requires it). */
export async function signIn(page: Page, role: Role) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(EMAIL[role]);
  await page.getByLabel("Password", { exact: true }).fill(E2E_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((u) => !u.pathname.startsWith("/login") || u.search.includes("never"), { timeout: 5000 }).catch(() => undefined);
  if (await page.getByLabel("Authentication code").isVisible().catch(() => false)) {
    await page.getByLabel("Authentication code").fill(await totp(role, secrets.get(role)!));
    await page.getByRole("button", { name: "Verify and sign in" }).click();
  }
  if (page.url().includes("/setup")) {
    await page.getByRole("button", { name: "Set up authenticator" }).click();
    const key = (await page.locator("code").first().innerText()).replace(/\s/g, "");
    secrets.set(role, key);
    await page.getByLabel("Enter the 6-digit code from the app").fill(await totp(role, key));
    await page.getByRole("button", { name: "Turn on two-step verification" }).click();
    await page.getByRole("button", { name: "I've saved my codes" }).click();
  }
  await page.waitForURL((u) => u.pathname === "/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
}

/** An API client that holds an admin session (via the same proxy the browser uses). */
let adminCtx: APIRequestContext | null = null;
export async function adminApi(): Promise<APIRequestContext> {
  if (adminCtx) return adminCtx;
  const ctx = await pwRequest.newContext({ baseURL: WEB, extraHTTPHeaders: HEADERS });
  const r = await ctx.post("/api/v1/auth/login", { data: { email: EMAIL.admin, password: E2E_PASSWORD } });
  expect(r.ok(), await r.text()).toBeTruthy();
  if ((await r.json()).data.status === "mfa_required") {
    const v = await ctx.post("/api/v1/auth/mfa/verify", { data: { code: await totp("admin", secrets.get("admin")!) } });
    expect(v.ok(), await v.text()).toBeTruthy();
  } else if (!secrets.has("admin")) {
    const s = (await (await ctx.post("/api/v1/auth/mfa/setup")).json()).data.secret as string;
    secrets.set("admin", s);
    const e = await ctx.post("/api/v1/auth/mfa/enable", { data: { code: await totp("admin", s) } });
    expect(e.ok(), await e.text()).toBeTruthy();
  }
  adminCtx = ctx;
  return ctx;
}

export async function resetDemo() {
  const r = await (await adminApi()).post("/api/v1/admin/reset");
  expect(r.ok(), await r.text()).toBeTruthy();
}

/** GET through the proxy with the page's own session cookie. */
export async function apiGet<T>(page: Page, path: string): Promise<T> {
  const r = await page.request.get(`/api${path}`);
  expect(r.ok(), await r.text()).toBeTruthy();
  return (await r.json()).data as T;
}
