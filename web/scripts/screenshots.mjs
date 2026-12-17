// Captures the README / submission screenshots from the running app.
// Usage: node scripts/screenshots.mjs   (API on :8787, web on :3000)
import { chromium } from "@playwright/test";

const API = process.env.E2E_API_URL ?? "http://localhost:8787";
const WEB = process.env.E2E_WEB_URL ?? "http://localhost:3000";
const OUT = new URL("../../docs/screenshots/", import.meta.url).pathname;
const H = { "Content-Type": "application/json", "X-Demo-Role": "admin" };

const post = (p, body) => fetch(API + p, { method: "POST", headers: H, body: body && JSON.stringify(body) }).then((r) => r.json());
const put = (p, body) => fetch(API + p, { method: "PUT", headers: H, body: JSON.stringify(body) }).then((r) => r.json());

await post("/v1/admin/reset");
await put("/v1/scenario", { scenario_id: "B" });
const run = (await post("/v1/optimizations", {})).data;
const plan = (await post("/v1/dispatches", { run_id: run.id })).data;
await fetch(`${API}/v1/dispatches/${plan.id}/approve`, { method: "POST", headers: { ...H, "If-Match": String(plan.version) }, body: "{}" });

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 });
await page.addInitScript(() => localStorage.setItem("wg.role", "coordinator"));
for (const [name, path] of [["overview", "/"], ["weather", "/weather"], ["map", "/map"], ["gaps", "/gaps"],
  ["optimiser", "/optimiser"], ["impact", "/impact"], ["dispatch", "/dispatch"], ["data-quality", "/data-quality"]]) {
  await page.goto(WEB + path);
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(path === "/map" ? 2500 : 900);
  await page.screenshot({ path: `${OUT}${name}.png` });
  console.log("saved", name);
}
await browser.close();
await post("/v1/admin/reset"); // leave the demo in its clean starting state
