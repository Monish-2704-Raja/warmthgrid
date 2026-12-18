import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

const PATHS = ["/", "/weather", "/map", "/gaps", "/inventory", "/optimiser", "/impact", "/dispatch", "/data-quality", "/messages", "/account", "/settings"];

test.use({ viewport: { width: 375, height: 812 } });
test.beforeEach(async ({ page }) => signIn(page, "coordinator"));

for (const path of PATHS) {
  test(`no horizontal overflow at 375px: ${path}`, async ({ page }) => {
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    expect(width).toBeLessThanOrEqual(375);
  });
}

test("mobile navigation drawer opens and navigates", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.getByRole("link", { name: "Dispatch", exact: true }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Dispatch" })).toBeVisible();
});
