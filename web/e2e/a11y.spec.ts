import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

const PATHS = ["/", "/weather", "/map", "/gaps", "/inventory", "/optimiser", "/impact", "/command", "/dispatch", "/data-quality", "/messages", "/account", "/settings"];

for (const path of PATHS) {
  test(`WCAG 2.1 AA (axe): ${path}`, async ({ page }) => {
    await signIn(page, "coordinator");
    await page.goto(path);
    await page.waitForLoadState("networkidle");
    const { violations } = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .exclude(".maplibregl-canvas") // third-party WebGL canvas; the map has a text list equivalent
      .analyze();
    const summary = violations.map((v) => `${v.id} (${v.impact}): ${v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join(" | ")}`);
    expect(summary).toEqual([]);
  });
}

test("WCAG 2.1 AA (axe): /login", async ({ page }) => {
  await page.goto("/login");
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(violations.map((v) => v.id)).toEqual([]);
});
