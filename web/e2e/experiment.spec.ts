/**
 * Strategy experiment and demand-estimate accuracy on the optimiser page: real API, real solver.
 */
import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { resetDemo, signIn } from "./helpers";

const SHOTS = process.env.WG_SHOTS_DIR;

test("coordinator runs the strategy experiment and sees five strategies and the sensitivity sweeps", async ({ page }) => {
  await resetDemo();
  await signIn(page, "coordinator");
  await page.goto("/optimiser");
  await expect(page.getByText("Demand estimate accuracy")).toBeVisible();
  await expect(page.getByText(/insufficient data/i)).toBeVisible();
  await page.getByRole("button", { name: "Run experiment" }).click();
  const table = page.getByRole("table", { name: "Strategy comparison on identical inputs" });
  await expect(table).toBeVisible({ timeout: 30_000 });
  for (const s of ["Nearest-source", "Proportional", "WarmthGrid MILP (base demand)", "Robust worst-case pick", "CVaR-MILP"]) {
    await expect(table.getByText(s, { exact: false })).toBeVisible();
  }
  await expect(table.getByText("lowest tail risk").first()).toBeVisible();
  await expect(page.getByText(/Reproduce: seed 20261218/)).toBeVisible();
  for (const p of ["fairness floor", "distance weight", "max route km", "supply factor"]) {
    await expect(page.getByText(p, { exact: true })).toBeVisible();
  }
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(' ')).slice(0, 3).join(' | ')}`)).toEqual([]);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/experiment.png`, fullPage: true });
});

test("viewers cannot run experiments", async ({ page }) => {
  await signIn(page, "viewer");
  await page.goto("/optimiser");
  await expect(page.getByRole("button", { name: "Run experiment" })).toBeDisabled();
});
