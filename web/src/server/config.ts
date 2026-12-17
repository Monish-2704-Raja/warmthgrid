import "server-only";

/** Server-side settings. Nothing here is ever sent to the browser. */
export const serverConfig = {
  apiUrl: (process.env.WG_API_URL ?? "http://127.0.0.1:8787").replace(/\/$/, ""),
  internalKey: process.env.WG_INTERNAL_API_KEY ?? "",
  // Proxies in front of the web server that append to X-Forwarded-For (CloudFront/ALB/Amplify: 1).
  trustedProxyHops: Math.max(0, Math.min(5, Number(process.env.WG_TRUSTED_PROXY_HOPS ?? "1") || 0)),
  secureCookies: process.env.NODE_ENV === "production" && process.env.WG_INSECURE_COOKIES !== "true",
};

export const SESSION_COOKIE = "wg_session";
export const MFA_COOKIE = "wg_mfa";
