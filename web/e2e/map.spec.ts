import { expect, test } from "@playwright/test";
import { resetDemo, signIn } from "./helpers";

test.beforeAll(async () => resetDemo());
test.beforeEach(async ({ page }) => signIn(page, "coordinator"));

test("map renders a canvas and list selection opens the site detail", async ({ page }) => {
  await page.goto("/map");
  await expect(page.locator(".maplibregl-canvas")).toBeVisible({ timeout: 20_000 });
  const box = await page.locator(".maplibregl-canvas").boundingBox();
  expect(box!.height).toBeGreaterThan(200);

  await page.getByRole("button", { name: /ISBT/ }).first().click();
  await expect(page.getByText("Site detail")).toBeVisible();
  await page.getByRole("button", { name: "Close details" }).click();
  await expect(page.getByText(/\d+ locations/)).toBeVisible();
});

test("kind filter narrows the list", async ({ page }) => {
  await page.goto("/map");
  const group = page.getByRole("radiogroup", { name: "Location type" });
  const all = await page.getByText(/^\d+ locations$/).textContent();
  await group.getByRole("radio").nth(1).click();
  await expect(page.getByText(/^\d+ locations$/)).not.toHaveText(all!);
});
