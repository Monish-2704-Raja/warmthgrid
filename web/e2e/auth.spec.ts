/** Sign-in, two-step verification, session and access-control behaviour through the real UI and proxy. */
import { expect, test } from "@playwright/test";
import { E2E_PASSWORD, WEB } from "../playwright.config";
import { signIn } from "./helpers";

test("signed-out visitors are sent to sign-in and returned afterwards", async ({ page }) => {
  await page.goto("/dispatch");
  await expect(page).toHaveURL(/\/login\?next=%2Fdispatch/);
  await page.getByLabel("Email").fill("coordinator@example.org");
  await page.getByLabel("Password", { exact: true }).fill(E2E_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Dispatch" })).toBeVisible();
});

test("a wrong password gives one generic message", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Email").fill("viewer@example.org");
  await page.getByLabel("Password", { exact: true }).fill("not-the-password-1A!");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert").filter({ hasText: /\w/ })).toContainText(/email or password/i);
  await page.getByLabel("Email").fill("nobody@example.org");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert").filter({ hasText: /\w/ })).toContainText(/email or password/i);
});

test("the next parameter cannot redirect off-site", async ({ page }) => {
  await page.goto("/login?next=//evil.example/x");
  await page.getByLabel("Email").fill("viewer@example.org");
  await page.getByLabel("Password", { exact: true }).fill(E2E_PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((u) => u.pathname === "/");
  expect(new URL(page.url()).origin).toBe(WEB);
});

test("sign out ends the session on the server", async ({ page }) => {
  await signIn(page, "viewer");
  await page.getByRole("button", { name: /account menu/i }).click();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
  const r = await page.request.get("/api/v1/auth/me");
  expect(r.status()).toBe(401);
  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
});

test("the session cookie is httpOnly and SameSite=Strict", async ({ page, context }) => {
  await signIn(page, "viewer");
  const c = (await context.cookies()).find((x) => x.name === "wg_session")!;
  expect(c.httpOnly).toBe(true);
  expect(c.sameSite).toBe("Strict");
  expect(await page.evaluate(() => document.cookie)).not.toContain("wg_session");
});

test("cross-site and scripted writes are refused by the proxy", async ({ page }) => {
  await signIn(page, "coordinator");
  const noHeader = await page.request.post("/api/v1/optimizations", { data: {} });
  expect(noHeader.status()).toBe(403);
  const wrongOrigin = await page.request.post("/api/v1/optimizations", {
    data: {}, headers: { "X-Requested-With": "warmthgrid", Origin: "https://evil.example" },
  });
  expect(wrongOrigin.status()).toBe(403);
  for (const p of ["/api/..%2F..%2Fhealth", "/api/v1/..%2Fhealth", "/api/v1/%2E%2E/docs"]) {
    expect([400, 404], p).toContain((await page.request.get(p)).status());
  }
});

test("non-admins cannot open user management", async ({ page }) => {
  await signIn(page, "coordinator");
  const r = await page.request.get("/api/v1/users");
  expect(r.status()).toBe(403);
  await page.goto("/users");
  await expect(page.getByText(/Administrators only/i)).toBeVisible();
});

test("the administrator must enrol two-step verification before using the app", async ({ page }) => {
  await signIn(page, "admin"); // enrols on first sign-in, verifies with TOTP afterwards
  await page.goto("/users");
  await expect(page.getByRole("heading", { level: 1, name: /people|users/i })).toBeVisible();
});

test("team messages post and appear in the channel", async ({ page }) => {
  await signIn(page, "field_volunteer");
  await page.goto("/messages?c=CH-field-reports");
  const text = `Kashmere Gate count done ${Date.now()}`;
  await page.getByLabel("Message #field-reports").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("log").getByText(text)).toBeVisible();
});
