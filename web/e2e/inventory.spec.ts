import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { perUnit, saveError } from "../src/lib/inventory";

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`)).toEqual([]);
}

const SIZES = [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
];

/** Run a check in light and dark at desktop and phone width. */
async function inEveryLook(page: Page, check: () => Promise<void>) {
  for (const size of SIZES) {
    await page.setViewportSize(size);
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await check();
    }
  }
}

const stamp = () => `${Date.now()}`.slice(-8);

test("price per kg, litre or each; failed saves read as sentences", () => {
  expect(perUnit(10560, 10000, "g")).toEqual({ cents: 1056, label: "kg" }); // $105.60 / 10 kg
  expect(perUnit(1360, 1000, "ml")).toEqual({ cents: 1360, label: "L" });
  expect(perUnit(300, 12, "each")).toEqual({ cents: 25, label: "each" });
  expect(saveError(200, undefined, "suppliers")).toBeNull();
  expect(saveError(412, undefined, "ingredients")).toMatchObject({ conflict: true, message: expect.stringContaining("Reload") });
  expect(saveError(403, undefined, "suppliers")?.message).toContain("owner or manager");
  expect(saveError(409, { detail: "A supplier with this name already exists." }, "suppliers")?.message).toBe("A supplier with this name already exists.");
});

test("ingredients: list with par, reorder point, area and supplier; filter by area", async ({ page }) => {
  await page.goto("/ingredients");
  await expect(page.getByRole("heading", { level: 1, name: "Ingredients" })).toBeVisible();
  const table = page.getByRole("table");
  await expect(table.getByRole("columnheader", { name: "Par" })).toBeVisible();
  const row = table.getByRole("row", { name: /Chicken thigh/ });
  await expect(row).toContainText("Walk-in");
  await expect(row).toContainText("20 kg"); // par 20000 g
  await expect(row).toContainText("8 kg"); // reorder at 8000 g
  await expect(row).toContainText("Metro Meat & Dairy");

  await inEveryLook(page, async () => {
    await page.goto("/ingredients");
    await expect(page.getByRole("heading", { level: 1, name: "Ingredients" })).toBeVisible();
    await expectAccessible(page);
  });

  await page.setViewportSize(SIZES[0]);
  await page.getByRole("navigation", { name: "Storage area" }).getByRole("link", { name: /^Bar/ }).click();
  await expect(page).toHaveURL(/area=bar/);
  await expect(page.getByRole("table").getByRole("row", { name: /Mango pulp/ })).toBeVisible();
  await expect(page.getByRole("table").getByRole("row", { name: /Chicken thigh/ })).toHaveCount(0);
});

test("ingredients: add, edit, archive and restore", async ({ page }) => {
  const name = `E2E Peas ${stamp()}`;
  await page.goto("/ingredients/new");
  await expectAccessible(page);
  const add = page.getByRole("button", { name: "Add ingredient" });
  await expect(add).toBeDisabled();
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Unit").selectOption("g");
  await page.getByLabel("Storage area").selectOption("freezer");
  await page.getByLabel("Supplier").selectOption({ label: "Green Valley Produce" });
  await page.getByLabel(/^Par level/).fill("5000");
  await page.getByLabel(/^Reorder point/).fill("8000");
  await expect(page.getByText("The reorder point is above the par level")).toBeVisible();
  await page.getByLabel(/^Reorder point/).fill("2000");
  await expect(page.getByText("The reorder point is above the par level")).toHaveCount(0);
  await add.click();

  await expect(page).toHaveURL(/\/ingredients$/);
  const row = page.getByRole("row", { name: new RegExp(name) });
  await expect(row).toContainText("Freezer");
  await expect(row).toContainText("5 kg");
  await expect(row).toContainText("Green Valley Produce");

  // Edit: the unit is fixed, everything else changes.
  await row.getByRole("link", { name }).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  await expect(page.getByLabel("Unit")).toHaveCount(0); // read-only text, not a control
  await page.getByLabel("Storage area").selectOption("dry");
  await page.getByLabel(/^Par level/).fill("");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page).toHaveURL(/\/ingredients$/);
  const edited = page.getByRole("row", { name: new RegExp(name) });
  await expect(edited).toContainText("Dry store");
  await expect(edited).toContainText("Not set");

  // The stock page files it under the new area's list too (it is untracked: never counted).
  // Archive needs a second click; the ingredient leaves the list and can be restored.
  await edited.getByRole("link", { name }).click();
  await page.getByRole("button", { name: "Archive" }).click();
  await expect(page.getByText("Archived ingredients leave lists, stock and purchase orders")).toBeVisible();
  await page.getByRole("button", { name: "Yes, archive it" }).click();
  await expect(page).toHaveURL(/\/ingredients$/);
  await expect(page.getByRole("table").getByRole("row", { name: new RegExp(name) })).toHaveCount(0);
  const archived = page.getByRole("region", { name: "Archived" });
  await archived.getByRole("link", { name }).click();
  await expect(page.getByText("This ingredient is archived")).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("button", { name: "Restore" }).click();
  await expect(page.getByRole("table").getByRole("row", { name: new RegExp(name) })).toBeVisible();

  // Leave the demo as found.
  await page.getByRole("link", { name }).click();
  await page.getByRole("button", { name: "Archive" }).click();
  await page.getByRole("button", { name: "Yes, archive it" }).click();
  await expect(page).toHaveURL(/\/ingredients$/);
});

test("ingredient prices are history: read-only, newest first, with a way to the receipts", async ({ page }) => {
  await page.goto("/ingredients");
  await page.getByRole("link", { name: "Lamb shoulder" }).click();
  const history = page.getByRole("region", { name: "Price history" });
  const rows = history.getByRole("row");
  await expect(rows.nth(1)).toContainText("$154.90"); // the price move 16 days ago, after the starting price
  await expect(rows.nth(1)).toContainText("5 kg");
  await expect(rows.nth(1)).toContainText("Metro Meat & Dairy");
  await expect(history.getByRole("columnheader", { name: "Per kg" })).toBeVisible();
  await expect(history.getByRole("textbox")).toHaveCount(0);
  await inEveryLook(page, async () => {
    await expect(history).toBeVisible();
    await expectAccessible(page);
  });
  await history.getByRole("link", { name: "Open receipts" }).click();
  await expect(page).toHaveURL(/\/receipts$/);
});

test("a save after someone else saved first is refused with a way to reload", async ({ page, context }) => {
  const name = `E2E Conflict ${stamp()}`;
  await page.goto("/ingredients/new");
  await page.getByLabel("Name").fill(name);
  await page.getByRole("button", { name: "Add ingredient" }).click();
  await expect(page).toHaveURL(/\/ingredients$/);
  await page.getByRole("link", { name }).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  const url = page.url();

  // A second window (another manager) saves first.
  const other = await context.newPage();
  await other.goto(url);
  await other.getByLabel("Storage area").selectOption("bar");
  await other.getByRole("button", { name: "Save changes" }).click();
  await expect(other).toHaveURL(/\/ingredients$/);
  await other.close();

  // Ours still holds version 1.
  await page.getByLabel("Storage area").selectOption("walk_in");
  await page.getByRole("button", { name: "Save changes" }).click();
  const alert = page.getByRole("alert").filter({ hasText: "Someone changed" });
  await expect(alert).toContainText("Someone changed this ingredient after you opened it");
  await expectAccessible(page);
  await alert.getByRole("button", { name: "Reload" }).click();
  await expect(alert).toHaveCount(0);
  await expect(page.getByLabel("Storage area")).toHaveValue("bar"); // their version, now ours to change

  await page.getByRole("button", { name: "Archive" }).click();
  await page.getByRole("button", { name: "Yes, archive it" }).click();
  await expect(page).toHaveURL(/\/ingredients$/);
});

test("suppliers: contact details, duplicate names, archive and restore", async ({ page }) => {
  await page.goto("/suppliers");
  await expect(page.getByRole("heading", { level: 1, name: "Suppliers" })).toBeVisible();
  const metro = page.getByRole("listitem").filter({ hasText: "Metro Meat & Dairy" });
  await expect(metro).toContainText("Dana Whitfield");
  await expect(metro).toContainText("6 ingredients");
  await expect(metro.getByRole("link", { name: "orders@metro-meat.example" })).toHaveAttribute("href", "mailto:orders@metro-meat.example");
  await inEveryLook(page, async () => {
    await page.goto("/suppliers");
    await expect(page.getByRole("heading", { level: 1, name: "Suppliers" })).toBeVisible();
    await expectAccessible(page);
  });

  await page.setViewportSize(SIZES[0]);
  const name = `E2E Dairy ${stamp()}`;
  await page.getByRole("button", { name: "New supplier" }).click();
  const dialog = page.getByRole("dialog", { name: "New supplier" });
  await expectAccessible(page);
  await expect(dialog.getByRole("button", { name: "Save supplier" })).toBeDisabled();
  await dialog.getByLabel("Name", { exact: true }).fill("metro meat & dairy");
  await dialog.getByRole("button", { name: "Save supplier" }).click();
  await expect(dialog.getByRole("alert")).toContainText("A supplier with this name already exists");
  await dialog.getByLabel("Name", { exact: true }).fill(name);
  await dialog.getByLabel("Contact name").fill("Rosa Diaz");
  await dialog.getByLabel("Phone").fill("555-0199");
  await dialog.getByLabel("Email").fill("rosa@dairy.example");
  await dialog.getByRole("button", { name: "Save supplier" }).click();
  await expect(dialog).toBeHidden();
  const added = page.getByRole("listitem").filter({ hasText: name });
  await expect(added).toContainText("Rosa Diaz");
  await expect(added).toContainText("555-0199");

  await added.getByRole("button", { name: `Edit ${name}` }).click();
  const edit = page.getByRole("dialog", { name: "Edit supplier" });
  await edit.getByLabel("Contact name").fill("");
  await edit.getByRole("button", { name: "Save supplier" }).click();
  await expect(edit).toBeHidden();
  await expect(added).toContainText("No contact name");

  await added.getByRole("button", { name: `Edit ${name}` }).click();
  await edit.getByRole("button", { name: "Archive" }).click();
  await edit.getByRole("button", { name: "Yes, archive it" }).click();
  await expect(edit).toBeHidden();
  const archived = page.getByRole("heading", { name: "Archived" }).locator("..");
  await expect(archived).toContainText(name);
  await archived.getByRole("button", { name: `Restore ${name}` }).click();
  await expect(page.getByRole("listitem").filter({ hasText: name }).getByRole("button", { name: `Edit ${name}` })).toBeVisible();

  await page.getByRole("button", { name: `Edit ${name}` }).click();
  await edit.getByRole("button", { name: "Archive" }).click();
  await edit.getByRole("button", { name: "Yes, archive it" }).click();
  await expect(edit).toBeHidden();
});

test("a shift has a role, shown on the grid and kept when the shift moves", async ({ page }) => {
  await page.goto("/schedule");
  // The demo's servers and cooks carry a role on their shifts (not in their names any more).
  await expect(page.getByRole("button", { name: /server/ }).first()).toBeVisible();
  await expect(page.getByRole("rowheader", { name: /^Priya/ })).toBeVisible();

  await page.getByRole("button", { name: /^Add a shift for Sam/ }).first().click();
  const dialog = page.getByRole("dialog", { name: "Add shift" });
  await expect(dialog.getByLabel("Role")).toHaveValue("dish"); // starts from their usual week
  await dialog.getByLabel("Starts").fill("23:00");
  await dialog.getByLabel("Ends").fill("23:45");
  await dialog.getByLabel("Role").fill("barback");
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "Save shift" }).click();
  await expect(dialog).toBeHidden();
  const added = page.getByRole("button", { name: /23:00–23:45/ });
  await expect(added).toContainText("barback");

  await added.click();
  const edit = page.getByRole("dialog", { name: "Change shift" });
  await expect(edit.getByLabel("Role")).toHaveValue("barback");
  await edit.getByLabel("Role").fill("");
  await edit.getByRole("button", { name: "Save shift" }).click();
  await expect(edit).toBeHidden();
  await expect(page.getByRole("button", { name: /23:00–23:45/ })).not.toContainText("barback");

  await page.getByRole("button", { name: /23:00–23:45/ }).click();
  await edit.getByRole("button", { name: "Delete shift" }).click();
  await edit.getByRole("button", { name: "Yes, delete it" }).click();
  await expect(page.getByRole("button", { name: /23:00–23:45/ })).toHaveCount(0);
});
