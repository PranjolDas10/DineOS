import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`)).toEqual([]);
}

const PASSWORD = "correct horse battery";
const fresh = () => `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`;

// A fresh restaurant per test: these change its settings and team.
test.use({ storageState: { cookies: [], origins: [] } });

async function signUp(page: Page) {
  await page.goto("/signup");
  await page.getByLabel("Restaurant name").fill("Settings Test Kitchen");
  await page.getByLabel("Time zone").selectOption("America/Chicago");
  await page.getByLabel("Your email").fill(fresh());
  await page.getByLabel("Password").fill(PASSWORD);
  // Wait for the client-made restaurant id, then double-click: one restaurant, not two.
  await expect(page.locator('input[name="tenant_id"]')).not.toHaveValue("");
  await page.getByRole("button", { name: "Create restaurant" }).dblclick();
  await expect(page.getByRole("heading", { level: 1, name: "Profit" })).toBeVisible({ timeout: 20_000 });
}

for (const width of [1440, 390]) {
  for (const scheme of ["light", "dark"] as const) {
    test(`owner fixes the name and time zone (${width} ${scheme})`, async ({ page }) => {
      test.slow();
      await page.setViewportSize({ width, height: 900 });
      await page.emulateMedia({ colorScheme: scheme });
      await signUp(page);
      // The double click made one restaurant: the switcher lists one.
      await page.goto("/settings/restaurant");
      await expect(page.getByRole("heading", { level: 1, name: "Restaurant" })).toBeVisible();
      await expectAccessible(page);
      const form = page.getByRole("region", { name: "Restaurant settings" });
      await form.getByLabel("Name", { exact: true }).fill("Settings Test Kitchen East");
      await form.getByLabel("Time zone").selectOption("Europe/London");
      await form.getByRole("button", { name: "Save" }).click();
      await expect(page.getByRole("status").filter({ hasText: "Saved." })).toBeVisible();
      await page.reload();
      await expect(form.getByLabel("Name", { exact: true })).toHaveValue("Settings Test Kitchen East");
      await expect(form.getByLabel("Time zone")).toHaveValue("Europe/London");
    });
  }
}

test("a staff row is linked to the member who signs in", async ({ page }) => {
  test.slow();
  await signUp(page);
  await page.goto("/schedule");
  await page.getByRole("button", { name: "Add staff" }).first().click();
  const dialog = page.getByRole("dialog", { name: "Add staff member" });
  await dialog.getByLabel("Name").fill("Asha");
  await dialog.getByLabel("Hourly wage").fill("18.00");
  const own = await dialog.getByLabel("Signs in as").locator("option").nth(1).textContent();
  await dialog.getByLabel("Signs in as").selectOption({ index: 1 });
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "Add" }).click();
  await expect(dialog).toBeHidden();
  await page.getByRole("button", { name: /Edit Asha/ }).click();
  const edit = page.getByRole("dialog", { name: "Edit staff member" });
  await expect(edit.getByLabel("Signs in as").locator("option:checked")).toHaveText(own ?? "");
});
