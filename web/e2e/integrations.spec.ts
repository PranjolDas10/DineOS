import { createHmac } from "node:crypto";

import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const API = process.env.API_URL ?? "http://localhost:8000";

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`)).toEqual([]);
}

/** The signed webhook, the way the page's curl example does it. A body that fails validation
 * (422) was still accepted by the signature check; a wrong secret is refused first (401). */
async function post(url: string, secret: string) {
  const body = '{"order_id":"e2e","version":0}';
  const signature = createHmac("sha256", secret).update(body).digest("hex");
  return fetch(url, { method: "POST", headers: { "X-DineOS-Signature": signature }, body });
}

test.beforeEach(({ page }) => page.on("dialog", (d) => d.accept()));

test("pickup: the secret is shown once, rotating replaces it, and the curl example is signed right", async ({ page }) => {
  await page.goto("/settings/integrations");
  await expect(page.getByRole("heading", { level: 1, name: "Integrations" })).toBeVisible();
  const pickup = page.getByRole("region", { name: "Pickup website or phone system" });
  await expect(pickup.getByText("Off", { exact: true })).toBeVisible();
  const url = await pickup.getByRole("textbox", { name: "Webhook URL" }).inputValue();
  expect(url).toMatch(/\/v1\/webhooks\/pickup\/[0-9a-f-]{36}$/);
  expect(url.startsWith(API)).toBe(true);

  await pickup.getByRole("button", { name: "Turn on and make a secret" }).click();
  const secret = await pickup.getByRole("textbox", { name: "Signing secret" }).inputValue();
  expect(secret.length).toBeGreaterThanOrEqual(32);
  await expect(pickup.getByText("It is shown only this once")).toBeVisible();
  await expect(pickup.getByRole("textbox", { name: "Test with curl" })).toHaveValue(new RegExp(`SECRET='${secret}'[\\s\\S]*X-DineOS-Signature`));
  expect((await post(url, secret)).status).toBe(422);
  expect((await post(url, "not-the-secret")).status).toBe(401);
  await expectAccessible(page);

  // Gone after a reload: the API never lists it.
  await page.reload();
  await expect(pickup.getByText("On", { exact: true })).toBeVisible();
  await expect(pickup.getByRole("textbox", { name: "Signing secret" })).toHaveCount(0);
  await expect(page.getByText(secret)).toHaveCount(0);

  await pickup.getByRole("button", { name: "Rotate secret" }).click();
  const rotated = await pickup.getByRole("textbox", { name: "Signing secret" }).inputValue();
  expect(rotated).not.toBe(secret);
  expect((await post(url, secret)).status).toBe(401); // the old one stopped working
  expect((await post(url, rotated)).status).toBe(422);

  await pickup.getByRole("button", { name: /^Disconnect/ }).click();
  await expect(pickup.getByText("Off", { exact: true })).toBeVisible();
  expect((await post(url, rotated)).status).toBe(404); // not connected
});

test("Uber Eats: connect a store, switch auto-accept off and back, disconnect", async ({ page }) => {
  const store = `e2e-store-${Date.now()}`;
  await page.goto("/settings/integrations");
  const uber = page.getByRole("region", { name: "Uber Eats" });
  await expect(uber.getByText("Not connected")).toBeVisible();
  await expect(uber.getByRole("textbox", { name: "Webhook URL" })).toHaveValue(`${API}/v1/webhooks/uber-eats`);

  await uber.getByRole("textbox", { name: "Store ID" }).fill(store);
  await uber.getByRole("button", { name: "Connect store" }).click();
  await expect(uber.getByText("Store connected")).toBeVisible();
  await expect(uber.getByText(store, { exact: true })).toBeVisible();

  const accept = uber.getByRole("checkbox", { name: "Accept new orders automatically" }).first();
  await expect(accept).toBeChecked();
  await accept.uncheck();
  await expect(accept).not.toBeChecked();
  await page.reload();
  await expect(accept).not.toBeChecked(); // saved, not just toggled on screen
  await accept.check();
  await expect(accept).toBeChecked();

  await uber.getByRole("button", { name: new RegExp(`^Disconnect.*${store}`) }).click();
  await expect(uber.getByText("Not connected")).toBeVisible();
  await expect(uber.getByText(store, { exact: true })).toHaveCount(0);
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
]) {
  for (const scheme of ["light", "dark"] as const) {
    test(`accessible at ${viewport.width}px, ${scheme}, with no horizontal scroll`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto("/settings/integrations");
      await expect(page.getByRole("region", { name: "DoorDash" }).getByText("Needs partner access")).toBeVisible();
      await expectAccessible(page);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow).toBeLessThanOrEqual(0);
    });
  }
}
