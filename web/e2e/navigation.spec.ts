import { expect, test } from "@playwright/test";
import { resetDemo, signIn } from "./helpers";

const PAGES = [
  ["Overview", "/", "Tonight in Delhi"],
  ["Winter intelligence", "/weather", "Winter intelligence"],
  ["Vulnerability map", "/map", "Vulnerability map"],
  ["Warmth gap radar", "/gaps", "Warmth gap radar"],
  ["Inventory", "/inventory", "Inventory"],
  ["Allocation optimiser", "/optimiser", "Allocation optimiser"],
  ["Impact analysis", "/impact", "Impact analysis"],
  ["Dispatch", "/dispatch", "Dispatch"],
  ["Messages", "/messages", "Messages"],
  ["Data quality", "/data-quality", "Data quality"],
  ["Settings", "/settings", "Settings"],
] as const;

test.beforeAll(async () => resetDemo());
test.beforeEach(async ({ page }) => signIn(page, "coordinator"));

test("sidebar reaches every section without console errors", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Sections" });
  for (const [label, path, heading] of PAGES) {
    await nav.getByRole("link", { name: label, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`${path === "/" ? "/$" : path}`));
    await expect(page.getByRole("heading", { level: 1, name: heading })).toBeVisible();
  }
  expect(errors.filter((e) => !/favicon|Failed to load resource.*(tiles|basemaps)/i.test(e))).toEqual([]);
});

test("simulated data is labelled and a weather status is shown", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByText(/SIMULATED DATA/i).first()).toBeVisible();
  await expect(page.getByRole("link", { name: /tonight (normal|cold|severe)/i })).toBeVisible();
});

test("keyboard users can skip to content", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: /skip to/i })).toBeFocused();
});

test.describe("reduced motion", () => {
  test.use({ reducedMotion: "reduce" });
  test("page entrance is static and CSS animations are neutralised", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Tonight in Delhi" })).toBeVisible();
    const state = await page.evaluate(() => {
      const main = document.querySelector("main")!;
      const probe = document.createElement("div");
      probe.style.animation = "spin 2s linear infinite";
      document.body.appendChild(probe);
      const dur = getComputedStyle(probe).animationDuration;
      probe.remove();
      return { mainTransform: getComputedStyle(main.firstElementChild ?? main).transform, dur };
    });
    expect(["none", "matrix(1, 0, 0, 1, 0, 0)"]).toContain(state.mainTransform);
    expect(parseFloat(state.dur)).toBeLessThan(0.01);
  });
});

test("data quality shows measured server health to coordinators", async ({ page }) => {
  await page.goto("/");   // the overview page makes counted API requests
  await page.goto("/data-quality");
  const panel = page.getByRole("region", { name: "Server health" }).or(page.locator("section", { hasText: "Server health" })).first();
  await expect(panel).toBeVisible();
  await expect(panel.getByRole("term").filter({ hasText: /^Requests$/ })).toBeVisible();
  await expect(panel.getByRole("table", { name: /busiest api routes/i })).toBeVisible();
  await expect(panel.getByRole("cell", { name: /\/overview/ }).first()).toBeVisible();
});
