import { expect, type APIRequestContext, type Page } from "@playwright/test";
import { API } from "../playwright.config";

export async function resetDemo(request: APIRequestContext) {
  const r = await request.post(`${API}/v1/admin/reset`, { headers: { "X-Demo-Role": "admin" } });
  expect(r.ok()).toBeTruthy();
}

export async function asRole(page: Page, role: "viewer" | "field_volunteer" | "coordinator" | "admin") {
  await page.addInitScript((r) => localStorage.setItem("wg.role", r), role);
}

export async function apiGet<T>(request: APIRequestContext, path: string): Promise<T> {
  const r = await request.get(`${API}${path}`, { headers: { "X-Demo-Role": "coordinator" } });
  expect(r.ok()).toBeTruthy();
  return (await r.json()).data as T;
}
