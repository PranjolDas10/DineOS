import { createHmac } from "node:crypto";

import { expect, test } from "@playwright/test";

const API = process.env.API_URL ?? "http://localhost:8000";

// The whole path: signed webhook -> event + outbox -> relay -> Celery -> Redis -> SSE -> page.
test("a pickup order shows up on the Orders page without a reload", async ({ page }) => {
  await page.goto("/orders");
  await expect(page.getByRole("status").filter({ hasText: "Live" })).toBeVisible({ timeout: 15_000 });

  // Act as the restaurant's own ordering site: connect pickup, then post a signed order.
  // The access cookie is httpOnly for page scripts, not for the test runner.
  const token = (await page.context().cookies()).find((c) => c.name === "dineos_access")?.value;
  const auth = { Authorization: `Bearer ${token}` };
  const me = await (await page.request.get(`${API}/v1/auth/me`, { headers: auth })).json();
  const pickup = await page.request.post(`${API}/v1/integrations`, { headers: auth, data: { provider: "pickup" } });
  const { secret } = await pickup.json();
  const orderId = `e2e-${Date.now()}`;
  const body = JSON.stringify({
    order_id: orderId,
    version: 1,
    placed_at: new Date().toISOString(),
    items: [{ name: "Garlic Naan", quantity: 3, unit_price_cents: 399 }],
  });
  const sent = await page.request.post(`${API}/v1/webhooks/pickup/${me.tenant_id}`, {
    headers: { "Content-Type": "application/json", "X-DineOS-Signature": createHmac("sha256", secret).update(body).digest("hex") },
    data: body,
  });
  expect(await sent.json()).toEqual({ result: "new" });

  await expect(page.getByRole("cell", { name: orderId })).toBeVisible({ timeout: 20_000 });
});
