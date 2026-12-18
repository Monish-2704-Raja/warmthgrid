import { randomBytes } from "node:crypto";
import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests drive the real Next.js UI against the real FastAPI backend.
 * They start their own isolated pair of servers (in-memory storage, seeded test
 * accounts, deterministic agent) on ports 8788/3011, so they never touch a
 * developer's running app or data.
 */
export const E2E_PASSWORD = process.env.E2E_PASSWORD ?? "E2e-Only-Passw0rd!";
// Fresh per run: set once in the main process, inherited by workers and both test servers.
process.env.WG_E2E_INTERNAL_KEY ??= randomBytes(32).toString("hex");
const KEY = process.env.WG_E2E_INTERNAL_KEY;
const API_PORT = 8788;
const WEB_PORT = 3011; // 3001 is sam local start-lambda
export const WEB = `http://localhost:${WEB_PORT}`;

export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false, // the workflow mutates shared state
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 90_000,
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: { baseURL: WEB, trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: [
    {
      command: `cd ../backend && WG_ENV_FILE= WG_ENV=local WG_AGENT_MODE=deterministic WG_WEATHER_OFFLINE=true WG_INTERNAL_API_KEY=${KEY} ` +
        `WG_SEED_DEMO_USERS=true WG_DEMO_USER_PASSWORD='${E2E_PASSWORD}' WG_MFA_REQUIRED_ROLES=admin WG_LOGIN_RATE_LIMIT=1000 ` +
        `${process.env.CI ? "python" : ".venv/bin/python"} -m uvicorn app.main:app --host 127.0.0.1 --port ${API_PORT}`,
      url: `http://127.0.0.1:${API_PORT}/health`,
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: `WG_API_URL=http://127.0.0.1:${API_PORT} WG_INTERNAL_API_KEY=${KEY} WG_INSECURE_COOKIES=true NEXT_DIST_DIR=.next-e2e ` +
        (process.env.CI ? `npm run start -- --port ${WEB_PORT}` : `npx next dev --port ${WEB_PORT}`),
      url: `${WEB}/login`,
      reuseExistingServer: false,
      timeout: 180_000,
    },
  ],
});
