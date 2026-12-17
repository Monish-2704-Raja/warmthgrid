import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests drive the real Next.js UI against the real FastAPI backend
 * (in-memory storage, deterministic agent). Locally they reuse running dev
 * servers; in CI they start both.
 */
const API = process.env.E2E_API_URL ?? "http://localhost:8787";
const WEB = process.env.E2E_WEB_URL ?? "http://localhost:3000";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false, // the workflow mutates shared demo state
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 60_000,
  reporter: [["list"], ["html", { open: "never", outputFolder: "playwright-report" }]],
  use: { baseURL: WEB, trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } } }],
  webServer: [
    {
      command: "cd ../backend && WG_AGENT_MODE=deterministic python -m uvicorn app.main:app --port 8787",
      url: `${API}/health`,
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
    {
      command: process.env.CI ? "npm run start -- --port 3000" : "npm run dev -- --port 3000",
      url: WEB,
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
});

export { API };
