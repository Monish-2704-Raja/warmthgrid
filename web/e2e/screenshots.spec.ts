/**
 * Refreshes docs/screenshots from the running app. Runs only when WG_SHOTS_DIR is set.
 */
import { expect, test } from "@playwright/test";
import { resetDemo, signIn } from "./helpers";

const SHOTS = process.env.WG_SHOTS_DIR;
const PAGES: [string, string, string][] = [
  ["overview", "/", "Operations overview"], ["weather", "/weather", "Weather"], ["map", "/map", "map"],
  ["gaps", "/gaps", "Warmth gap"], ["optimiser", "/optimiser", "Allocation optimiser"], ["impact", "/impact", "impact"],
  ["dispatch", "/dispatch", "Dispatch"], ["data-quality", "/data-quality", "Data quality"],
];

test.skip(!SHOTS, "set WG_SHOTS_DIR to refresh screenshots");

test("refresh page screenshots (demo mode, dark theme)", async ({ page }) => {
  await resetDemo();
  await signIn(page, "coordinator");
  await page.goto("/optimiser");
  await page.getByRole("button", { name: /Run optimiser|Re-run optimiser/ }).click();
  await expect(page.getByText("Proposed movements")).toBeVisible({ timeout: 30_000 });
  for (const [name, path] of PAGES) {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(800);
    await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false });
  }
});
