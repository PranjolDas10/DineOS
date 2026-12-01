import { readFileSync } from "node:fs";

import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`)).toEqual([]);
}

/** The fixture with this run's order ids (so "new" is really new) and a date three days back
 * (so it never lands on today's list, which other specs count). */
function salesCsv() {
  const day = new Date(Date.now() - 3 * 86_400_000).toISOString().slice(0, 10);
  const text = readFileSync("e2e/fixtures/sales.csv", "utf8").replaceAll("{{RUN}}", String(Date.now())).replaceAll("{{DAY}}", day);
  return { name: "sales.csv", mimeType: "text/csv", buffer: Buffer.from(text) };
}

test("a sales CSV goes straight to storage, is imported, and a re-upload changes nothing", async ({ page }) => {
  // The PUT must go to storage, not to the API or the web server.
  const puts: string[] = [];
  page.on("request", (r) => r.method() === "PUT" && puts.push(new URL(r.url()).host));

  await page.goto("/orders");
  const panel = page.getByRole("region", { name: "Import a sales export" });
  const file = salesCsv();
  await panel.getByLabel("CSV file").setInputFiles(file);
  await panel.getByRole("button", { name: "Import" }).click();

  const status = panel.getByRole("status");
  await expect(status).toContainText("Imported 3 orders.", { timeout: 30_000 });
  await expect(status).toContainText("3 new");
  await expect(status).toContainText("0 already here");
  expect(puts).toEqual(["localhost:8333"]);
  // "Chef's Special" is the demo till's item that no menu item matches.
  await expect(status.getByRole("link", { name: /add to the menu/ })).toHaveAttribute("href", "#unmatched");
  await expect(page.getByRole("region", { name: "Latest imports" }).getByText("3 new, 0 corrected, 0 already here").first()).toBeVisible();
  await expectAccessible(page);

  // The same file again: every order is a duplicate.
  await panel.getByLabel("CSV file").setInputFiles(file);
  await panel.getByRole("button", { name: "Import" }).click();
  await expect(status).toContainText("0 new", { timeout: 30_000 });
  await expect(status).toContainText("3 already here");
});

test("a file with the wrong columns is refused with the reason", async ({ page }) => {
  await page.goto("/orders");
  const panel = page.getByRole("region", { name: "Import a sales export" });
  await panel.getByLabel("CSV file").setInputFiles({ name: "bad.csv", mimeType: "text/csv", buffer: Buffer.from("when,what\n1,2\n") });
  await panel.getByRole("button", { name: "Import" }).click();
  await expect(panel.getByRole("status")).toContainText("Nothing was added", { timeout: 30_000 });
  await expect(panel.getByRole("status")).toContainText("missing columns");
});

for (const viewport of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
]) {
  for (const scheme of ["light", "dark"] as const) {
    test(`the import panel is accessible at ${viewport.width}px, ${scheme}`, async ({ page }) => {
      await page.setViewportSize(viewport);
      await page.emulateMedia({ colorScheme: scheme });
      await page.goto("/orders");
      await expect(page.getByRole("region", { name: "Import a sales export" })).toBeVisible();
      await expectAccessible(page);
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
      expect(overflow).toBeLessThanOrEqual(0);
    });
  }
}
