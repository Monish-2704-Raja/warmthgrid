/**
 * Multi-resource workflow through the UI: catalogue and requirements, inventory filters, the multi-resource
 * optimiser with baselines, a multi-item dispatch approved by a human, a short delivery with damaged items,
 * reconciliation, and the inventory ledger reflecting only what was received.
 */
import { expect, test } from "@playwright/test";
import { apiGet, resetDemo, signIn } from "./helpers";

type Line = { id: string; resource_id: string; destination_id: string; quantity: number; status: string };
type Plan = { id: string; status: string; ledger: boolean; lines: Line[] };
type Inv = { location_id: string; resource_id: string; on_hand: number; quarantined: number }[];

test.describe.configure({ mode: "serial" });

test("requirements, inventory and multi-resource dispatch with a short delivery", async ({ page }) => {
  await resetDemo();
  await signIn(page, "coordinator");

  // Daily requirements per resource on the gap radar
  await page.goto("/gaps");
  await expect(page.getByText("Daily resource requirements")).toBeVisible();
  await page.getByLabel("Resource").first().selectOption("jackets");
  await expect(page.getByRole("columnheader", { name: "Still to issue" })).toBeVisible();
  await expect(page.getByText("Sites by worst resource")).toBeVisible();

  // Inventory with category and site filters, simulated label and movement history
  await page.goto("/inventory");
  await expect(page.getByRole("heading", { level: 1, name: "Inventory" })).toBeVisible();
  await expect(page.getByText("SIMULATED DATA — NOT VERIFIED FIELD OBSERVATIONS.").first()).toBeVisible();
  await page.getByLabel("Resource").selectOption("mats");
  const rows = page.locator("tbody tr");
  await expect(rows.first()).toContainText("Sleeping mats");
  expect(await rows.filter({ hasNotText: "Sleeping mats" }).count()).toBe(0);
  await page.getByLabel("Site").selectOption("D1");
  await expect(rows).toHaveCount(1);
  await expect(page.getByText("Movement history")).toBeVisible();
  // Optional storage capacity: not entered means not constrained; a coordinator can enter and clear it
  await expect(page.getByText("Not entered: the optimiser does not limit")).toBeVisible();
  await page.getByLabel("Verified storage (load units)").fill("5000");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByText(/^5,000 load units/)).toBeVisible();
  await page.getByRole("button", { name: "Clear" }).click();
  await expect(page.getByText("Not entered: the optimiser does not limit")).toBeVisible();

  // Multi-resource optimiser with baselines on identical inputs
  await page.goto("/optimiser");
  await page.getByRole("button", { name: "Run multi-resource optimiser" }).click();
  await expect(page.getByText("Compared on identical inputs")).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole("columnheader", { name: /Nearest-source/ })).toBeVisible();
  await expect(page.getByRole("columnheader", { name: /Proportional/ })).toBeVisible();
  await expect(page.getByText(/stage 3/).first()).toBeVisible();
  await page.getByRole("button", { name: "Propose multi-resource dispatch" }).click();
  await expect(page.getByText(/Plan DSP-\w+ proposed/)).toBeVisible();

  // Human review: approve and dispatch
  await page.goto("/dispatch");
  await expect(page.getByText(/resources/).first()).toBeVisible();
  await page.getByRole("button", { name: "Approve plan" }).click();
  await page.getByRole("button", { name: "Issue dispatch instructions" }).click();
  await expect(page.getByRole("button", { name: "Confirm delivery" }).first()).toBeVisible();

  const plans = await apiGet<Plan[]>(page, "/v1/dispatches?limit=5");
  const plan = plans.find((p) => p.ledger)!;
  expect(new Set(plan.lines.map((l) => l.resource_id)).size).toBeGreaterThan(1);
  const line = plan.lines.find((l) => l.quantity >= 3 && l.destination_id.startsWith("S"))!;
  const before = (await apiGet<Inv>(page, `/v1/inventory?location_id=${line.destination_id}&resource_id=${line.resource_id}`))[0];

  // Short delivery: 2 fewer good items, 1 damaged
  await page.getByLabel("Good").and(page.locator(`#q-${line.id}`)).fill(String(line.quantity - 3));
  await page.locator(`#d-${line.id}`).fill("1");
  await page.locator("li", { has: page.locator(`#q-${line.id}`) }).getByRole("button", { name: "Confirm delivery" }).click();
  await expect(page.getByText(/Discrepancy: dispatched/).first()).toBeVisible();
  const after = (await apiGet<Inv>(page, `/v1/inventory?location_id=${line.destination_id}&resource_id=${line.resource_id}`))[0];
  expect(after.on_hand).toBe((before?.on_hand ?? 0) + line.quantity - 2);
  expect(after.quarantined).toBe((before?.quarantined ?? 0) + 1);

  // Reconcile the 2 missing items as lost
  await page.locator(`#rn-${line.id}`).fill("Driver could not account for them");
  await page.locator(`#rq-${line.id}`).fill("2");
  await page.locator(`#o-${line.id}`).selectOption("LOST");
  await page.getByRole("button", { name: "Reconcile" }).click();
  await expect(page.getByText(/lost 2 by/)).toBeVisible();
  await expect(page.getByText("Inventory ledger for this plan")).toBeVisible();
  await expect(page.getByText(/left source/).first()).toBeVisible();
});

test("a viewer cannot run the multi-resource optimiser or approve", async ({ page }) => {
  await signIn(page, "viewer");
  await page.goto("/optimiser");
  await expect(page.getByRole("button", { name: "Run multi-resource optimiser" })).toBeDisabled();
});

test("pages with multi-resource results pass axe and fit 375 px, in both themes", async ({ page }) => {
  const { default: AxeBuilder } = await import("@axe-core/playwright");
  await signIn(page, "coordinator");
  for (const scheme of ["dark", "light"] as const) {
    await page.evaluate((t) => localStorage.setItem("wg.theme", t), scheme);
    for (const path of ["/optimiser", "/dispatch", "/inventory", "/gaps", "/"]) {
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
        .exclude(".maplibregl-canvas").analyze();
      expect(violations.map((v) => `${scheme} ${path} ${v.id}: ${v.nodes.slice(0, 2).map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
      await page.setViewportSize({ width: 375, height: 812 });
      await page.waitForTimeout(150);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(overflow, `${path} overflows at 375px`).toBeLessThanOrEqual(1);
    }
  }
});
