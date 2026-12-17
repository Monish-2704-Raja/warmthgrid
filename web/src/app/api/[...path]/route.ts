/**
 * Backend-for-frontend proxy. The browser only ever talks to this route; the
 * FastAPI service is private (it rejects requests without the internal key).
 *
 * - Session and 2-step challenge tokens live in httpOnly, SameSite=Strict
 *   cookies set here; page scripts can never read them.
 * - Unsafe methods must come from this origin (Origin check) and carry the
 *   X-Requested-With header (forces a CORS preflight a foreign site can't pass).
 * - Only /api/v1/* is forwarded, with an allowlist of request headers.
 */
import { NextRequest, NextResponse } from "next/server";
import { MFA_COOKIE, SESSION_COOKIE, serverConfig } from "@/server/config";

export const dynamic = "force-dynamic";

// v1/ then plain segments; "." and ".." segments are refused so nothing can climb out of /v1.
const PATH_RE = /^v1(\/(?!\.{1,2}(?:\/|$))[A-Za-z0-9._~-]+)*$/;
const FORWARD_HEADERS = ["content-type", "if-match", "idempotency-key", "x-request-id", "accept"];
const RETURN_HEADERS = ["content-type", "retry-after", "x-request-id"];
const MAX_BODY = 64 * 1024;

function clientIp(req: NextRequest): string {
  // Clients can prepend anything to X-Forwarded-For, so count from the right: each trusted
  // proxy in front of this server (CDN, load balancer) appends the address it saw.
  // WG_TRUSTED_PROXY_HOPS=0 ignores the header (the API then rate-limits by this server's address).
  const hops = serverConfig.trustedProxyHops;
  if (hops <= 0) return "";
  const chain = (req.headers.get("x-forwarded-for") ?? "").split(",").map((s) => s.trim()).filter(Boolean);
  const ip = chain[chain.length - hops] ?? "";
  return /^[0-9a-fA-F:.]{2,45}$/.test(ip) ? ip : "";
}

function sameOrigin(req: NextRequest): boolean {
  const origin = req.headers.get("origin");
  const host = req.headers.get("x-forwarded-host") ?? req.headers.get("host");
  if (!origin || !host) return false;
  try {
    return new URL(origin).host === host;
  } catch {
    return false;
  }
}

function fail(status: number, code: string, message: string) {
  return NextResponse.json({ data: null, error: { code, message, details: [] }, meta: {} }, { status, headers: { "Cache-Control": "no-store" } });
}

async function handle(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  const joined = path.join("/");
  if (!PATH_RE.test(joined)) return fail(404, "NOT_FOUND", "Not found");

  const unsafe = req.method !== "GET" && req.method !== "HEAD";
  if (unsafe && (!sameOrigin(req) || req.headers.get("x-requested-with") !== "warmthgrid")) {
    return fail(403, "FORBIDDEN", "Request blocked: it did not come from WarmthGrid.");
  }

  const headers = new Headers();
  for (const h of FORWARD_HEADERS) {
    const v = req.headers.get(h);
    if (v) headers.set(h, v);
  }
  if (serverConfig.internalKey) headers.set("x-internal-key", serverConfig.internalKey);
  const ip = clientIp(req);
  if (ip) headers.set("x-forwarded-for", ip);
  headers.set("user-agent", (req.headers.get("user-agent") ?? "").slice(0, 200));
  const session = req.cookies.get(SESSION_COOKIE)?.value;
  if (session) headers.set("x-session-token", session);
  if (joined === "v1/auth/mfa/verify") {
    const mfa = req.cookies.get(MFA_COOKIE)?.value;
    if (mfa) headers.set("x-mfa-challenge", mfa);
  }

  let body: ArrayBuffer | undefined;
  if (unsafe) {
    body = await req.arrayBuffer();
    if (body.byteLength > MAX_BODY) return fail(413, "PAYLOAD_TOO_LARGE", "Request body too large");
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${serverConfig.apiUrl}/${joined}${req.nextUrl.search}`, {
      method: req.method, headers, body, cache: "no-store", redirect: "manual", signal: AbortSignal.timeout(30_000),
    });
  } catch {
    return fail(503, "UNAVAILABLE", "WarmthGrid is temporarily unavailable. Try again in a moment.");
  }

  const res = new NextResponse(upstream.body, { status: upstream.status });
  for (const h of RETURN_HEADERS) {
    const v = upstream.headers.get(h);
    if (v) res.headers.set(h, v);
  }
  res.headers.set("Cache-Control", "no-store");

  const cookieBase = { httpOnly: true, secure: serverConfig.secureCookies, sameSite: "strict" as const, path: "/" };
  const newSession = upstream.headers.get("x-session-token");
  if (newSession) {
    const exp = upstream.headers.get("x-session-expires");
    res.cookies.set(SESSION_COOKIE, newSession, { ...cookieBase, expires: exp ? new Date(exp) : undefined });
    res.cookies.delete({ name: MFA_COOKIE, path: "/" });
  }
  const challenge = upstream.headers.get("x-mfa-challenge");
  if (challenge) res.cookies.set(MFA_COOKIE, challenge, { ...cookieBase, maxAge: 300 });
  if (upstream.headers.get("x-clear-session")) res.cookies.delete({ name: SESSION_COOKIE, path: "/" });
  if (upstream.headers.get("x-clear-mfa")) res.cookies.delete({ name: MFA_COOKIE, path: "/" });
  return res;
}

export { handle as GET, handle as POST, handle as PUT };
