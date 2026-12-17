/**
 * Agent command centre: start a run, watch the four steps, read the Verifier's checks,
 * propose the verified plan and approve it. The e2e API runs the agents in deterministic
 * mode, so every step must say so.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { apiGet, resetDemo, signIn } from "./helpers";

const SHOTS = process.env.WG_SHOTS_DIR;

test.describe.configure({ mode: "serial" });

test("coordinator runs the agents, then proposes and approves the verified plan", async ({ page }) => {
  await resetDemo();
  await signIn(page, "coordinator");
  await page.goto("/command");
  await expect(page.getByRole("heading", { level: 1, name: "Agent command centre" })).toBeVisible();

  await page.getByLabel("Goal for this run (optional)").fill("Focus on street sites tonight");
  await page.getByRole("button", { name: "Run agents" }).click();

  await expect(page.getByText(/^Verified( with warnings)?$/).first()).toBeVisible({ timeout: 30_000 });
  for (const step of ["Supervisor", "Field intelligence", "Optimiser", "Verifier"]) {
    await expect(page.getByRole("listitem").filter({ hasText: step }).filter({ hasText: "Deterministic fallback" }).first()).toBeVisible();
  }
  await expect(page.getByText("Goal: Focus on street sites tonight")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Checks" })).toBeVisible();
  await expect(page.getByText("No source sends more than its counted spare stock")).toBeVisible();
  await expect(page.getByRole("table", { name: /coverage of each plan/ }).getByText("Recommended")).toBeVisible();
  const log = page.getByRole("table", { name: /Execution events/ });
  await expect(log.getByRole("row").nth(1)).toContainText("Step started");
  await expect(log).toContainText("Fallback (deterministic)");

  // events on screen are the persisted ones
  const runs = await apiGet<{ id: string; run_id: string }[]>(page, "/v1/agent/workflows");
  const detail = await apiGet<{ events: unknown[] }>(page, `/v1/agent/workflows/${runs[0].id}`);
  await expect(log.getByRole("row")).toHaveCount(detail.events.length + 1);

  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.slice(0, 2).map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);

  if (SHOTS) {
    await page.screenshot({ path: `${SHOTS}/command-dark.png`, fullPage: true });
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "light"));
    await page.screenshot({ path: `${SHOTS}/command-light.png`, fullPage: true });
    await page.evaluate(() => document.documentElement.setAttribute("data-theme", "dark"));
  }

  await page.getByRole("button", { name: "Propose dispatch plan" }).click();
  await expect(page.getByRole("button", { name: "Approve plan" })).toBeVisible();
  await expect(page.getByText(/agents cannot approve/)).toBeVisible();
  await page.getByRole("button", { name: "Approve plan" }).click();
  await expect(page.getByText(/^approved$/)).toBeVisible();

  const plans = await apiGet<{ id: string; run_id: string; status: string; reviewed_by: string }[]>(page, "/v1/dispatches");
  const plan = plans.find((p) => p.run_id === runs[0].run_id)!;
  expect(plan.status).toBe("APPROVED");
  expect(plan.reviewed_by).toBe("coordinator@example.org");
});

test("viewers can read agent runs but not start, propose or approve", async ({ page }) => {
  await signIn(page, "viewer");
  await page.goto("/command");
  await expect(page.getByRole("button", { name: "Run agents" })).toBeDisabled();
  await expect(page.getByText("Only a coordinator can start a run.")).toBeVisible();
  await expect(page.getByRole("table", { name: /Execution events/ })).toBeVisible();
});

test("command centre fits a 375px screen", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await signIn(page, "coordinator");
  await page.goto("/command");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.waitForLoadState("networkidle");
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  expect(overflow).toBeLessThanOrEqual(0);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/command-mobile.png`, fullPage: true });
});
