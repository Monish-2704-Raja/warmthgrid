import { expect, test } from "@playwright/test";
import { resetDemo, signIn } from "./helpers";

// The test API runs with DUSIB off, so Live data has no real sites: every figure must say so, not borrow demo data.
test.beforeAll(async () => resetDemo());
test.afterAll(async () => resetDemo()); // back to the demo dataset for the other specs

test("switching to Live data hides the simulated pilot and says what is real", async ({ page }) => {
  await signIn(page, "coordinator");
  await page.goto("/");
  const picker = page.getByRole("combobox", { name: /data mode and scenario/i });
  await expect(page.getByText(/simulated delhi pilot dataset/i)).toBeVisible();

  await picker.selectOption("REAL");
  await expect(page.getByText(/live data\. real sources only/i)).toBeVisible();
  await expect(page.getByText(/simulated delhi pilot dataset/i)).toHaveCount(0);
  await expect(page.getByText("Live data: real sources only. Unknown values stay unknown.")).toBeVisible();

  const locs = await page.request.get("/api/v1/locations");
  const data = (await locs.json()).data as { simulated: boolean }[];
  expect(data.every((l) => !l.simulated)).toBeTruthy(); // no demo record leaks into Live mode

  await picker.selectOption("A");
  await expect(page.getByText(/simulated delhi pilot dataset/i)).toBeVisible();
});
