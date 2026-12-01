import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`)).toEqual([]);
}

test("pages pass axe in light and dark", async ({ page }) => {
  test.setTimeout(120_000); // every page twice: past the default 30s as pages are added
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    for (const path of ["/", "/menu", "/orders", "/alerts", "/receipts", "/schedule", "/stock", "/checklists", "/purchase-orders"]) {
      await page.goto(path);
      await expectAccessible(page);
    }
  }
});

test("reviewing a receipt saves its prices", async ({ page }) => {
  await page.goto("/receipts");
  await page.getByRole("link", { name: /Ready to review/ }).first().click();
  await expect(page.getByRole("heading", { name: "Check this receipt" })).toBeVisible();
  await expectAccessible(page);

  const save = page.getByRole("button", { name: /^(Decide|Save receipt)/ });
  await expect(save).toBeDisabled(); // nothing is accepted by default

  const accept = page.getByRole("button", { name: /^Accept \d+$/ });
  if (await accept.isVisible()) await accept.click();
  // Every line still undecided gets an explicit decision in the dialog.
  const undecided = page.locator("section").getByRole("button").filter({ hasText: /Check this|What is it/ });
  while ((await undecided.count()) > 0) {
    await undecided.first().click();
    const dialog = page.getByRole("dialog", { name: "Check this line" });
    await expectAccessible(page);
    await dialog.getByLabel("What is it?").selectOption("none");
    await dialog.getByRole("button", { name: "Save line" }).click();
    await expect(dialog).toBeHidden();
  }

  await expect(save).toBeEnabled();
  await save.click();
  await expect(page.getByRole("status")).toContainText("Saved.");
});

test("the schedule refuses an overlap, explains it, then adds and deletes a shift", async ({ page }) => {
  await page.goto("/schedule");
  await page.getByRole("button", { name: /^Add a shift for Ravi/ }).first().click();
  const dialog = page.getByRole("dialog", { name: "Add shift" });
  await expectAccessible(page);

  // Ravi works 10:30-21:30 every day in the demo: the database refuses, the dialog says why.
  await dialog.getByLabel("Starts").fill("12:00");
  await dialog.getByLabel("Ends").fill("14:00");
  await dialog.getByRole("button", { name: "Save shift" }).click();
  await expect(dialog.getByRole("alert")).toContainText("already works 10:30 to 21:30");

  await dialog.getByLabel("Starts").fill("22:00");
  await dialog.getByLabel("Ends").fill("23:30");
  await dialog.getByRole("button", { name: "Save shift" }).click();
  await expect(dialog).toBeHidden();
  const added = page.getByRole("button", { name: /22:00–23:30/ });
  await expect(added).toBeVisible();

  await added.click();
  const change = page.getByRole("dialog", { name: "Change shift" });
  await change.getByRole("button", { name: "Delete shift" }).click();
  await change.getByRole("button", { name: "Yes, delete it" }).click();
  await expect(added).toBeHidden();
});

test("the command menu jumps to a page from the keyboard", async ({ page }) => {
  await page.goto("/");
  await page.keyboard.press("Control+k");
  const menu = page.getByRole("dialog", { name: "Command menu" });
  await expectAccessible(page);
  await menu.getByRole("combobox").fill("sched");
  await expect(menu.getByRole("option")).toHaveCount(1);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/schedule$/);
});

test("menu costs shows what ingredient price changes did to dishes", async ({ page }) => {
  await page.goto("/menu");
  const watch = page.getByRole("region", { name: /Ingredient prices are costing about \$\d+ more a week/ });
  await expect(watch.getByText("Butter", { exact: true })).toBeVisible();
  await expect(watch.getByText(/keeps your margin/).first()).toBeVisible();
  // The matrix lists every placed dish by kind, beside the plot.
  const matrix = page.getByRole("region", { name: "What to push, reprice or rethink" });
  await expect(matrix.getByText("Stars", { exact: true }).last()).toBeVisible();
});

test("a dish opens to its ingredients and a price calculator", async ({ page }) => {
  await page.goto("/menu");
  await page.getByRole("table").getByRole("link", { name: "Butter Chicken" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Butter Chicken" })).toBeVisible();
  // Sub-recipes are opened up: an ingredient names the sub-recipe it arrives in.
  const plate = page.getByRole("region", { name: /% of what this plate costs/ });
  await expect(plate.getByRole("row").nth(1)).toContainText(/\d+(\.\d)?%/);
  await expect(plate.getByText(/^in /).first()).toBeVisible();

  const calc = page.getByRole("region", { name: "What would a different menu price do?" });
  await expect(calc).toContainText("No change");
  await calc.getByRole("slider", { name: "Menu price" }).press("ArrowRight");
  await expect(calc).toContainText(/\+\$\d+ kept/);
  await calc.getByRole("button", { name: /hits 30%/ }).click();
  await expect(calc).toContainText("under target");
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await expectAccessible(page);
  }
});

test("orders lists a day, opens an order and flags sales the menu doesn't have", async ({ page }) => {
  await page.goto("/orders");
  await expect(page.getByRole("heading", { name: /^Busiest from \d+:00/ })).toBeVisible();
  // The demo has one cancelled Uber Eats order today: listed and marked, but not in the sales.
  await expect(page.getByRole("table").getByText("Cancelled")).toHaveCount(1);
  await expect(page.getByRole("heading", { name: /not counting 1 cancelled/ })).toBeVisible();
  const first = page.getByRole("table").getByRole("link").first();
  await first.click();
  await expect(first).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByRole("table").getByText(/^Tax \$/)).toBeVisible();
  await expectAccessible(page);

  await page.getByRole("link", { name: "Previous day" }).click();
  await expect(page.getByRole("link", { name: "Today" })).toBeVisible();

  // The demo till sells a "Chef's Special" that no menu item matches.
  const unmatched = page.getByRole("region", { name: /of sales is from an item the menu doesn't have/ });
  await expect(unmatched.getByText("Chef's Special")).toBeVisible();
  await expect(unmatched.getByRole("button", { name: /^Add to menu at \$/ })).toBeVisible();
  await unmatched.getByRole("button", { name: "Rebuild orders" }).click(); // idempotent: safe on every run
  await expect(page.getByRole("status").filter({ hasText: "Rebuilding orders" })).toBeVisible(); // the live badge is a status too
});

test("stock shows what is short, an ingredient's history and the waste log", async ({ page }) => {
  await page.goto("/stock");
  // The demo seed leaves Tomatoes and Paneer low and Mango pulp out; status is icon plus words.
  const table = page.getByRole("table").first();
  await expect(table.getByRole("row", { name: /Mango pulp/ })).toContainText("Out");
  await expect(table.getByRole("row", { name: /Tomatoes/ })).toContainText("Low");
  await page.getByRole("navigation", { name: "Show" }).getByRole("link", { name: "Low and out" }).click();
  await expect(table.getByRole("row", { name: /Butter Chicken|Basmati/ })).toHaveCount(0);

  await table.getByRole("link", { name: /^Tomatoes/ }).click();
  const history = page.getByRole("region", { name: "Tomatoes history" });
  await expect(history.getByRole("row").nth(1)).toBeVisible();
  await expectAccessible(page);

  const waste = page.getByRole("region", { name: "Waste log" });
  await expect(waste.getByRole("listitem").first()).toContainText(/Spoiled|Dropped|Overcooked|Expired|Other/);
  await expect(waste.getByRole("listitem").first()).toContainText("$");

  // Profit points at it: waste is booked, but outside the profit figure.
  await page.goto("/");
  await page.getByRole("link", { name: /of food was thrown away/ }).click();
  await expect(page).toHaveURL(/\/stock#waste$/);
});

test("purchase orders suggest what is low, take edits and drop lines, and write the message", async ({ page }) => {
  await page.goto("/purchase-orders");
  // The demo seed leaves Tomatoes and Paneer low and Mango pulp out; each supplier has its own sheet.
  const produce = page.getByRole("region", { name: "Green Valley Produce" });
  await expect(produce.getByRole("row", { name: /Tomatoes/ })).toBeVisible();
  await expect(produce.getByRole("row", { name: /Onion/ })).toHaveCount(0); // at par: not on the order
  await expectAccessible(page);

  await produce.getByRole("spinbutton", { name: "Tomatoes" }).fill("2");
  const message = produce.getByLabel("Order message for Green Valley Produce");
  await expect(message).toContainText("Hi Green Valley Produce, here is our order for");
  await expect(message).toContainText("- Tomatoes: 2 ×");
  await expect(message).toContainText("Estimated total: $");
  await expect(produce.getByRole("button", { name: "Copy as text" })).toBeEnabled();

  await produce.getByRole("button", { name: "Drop Tomatoes from this order" }).click();
  await expect(produce.getByRole("row", { name: /Tomatoes/ })).toHaveCount(0);
  await expect(message).toHaveText("Nothing to order.");
  await expect(produce.getByRole("button", { name: "Copy as text" })).toBeDisabled();
  await produce.getByRole("button", { name: "Back to suggested" }).click();
  await expect(produce.getByRole("row", { name: /Tomatoes/ })).toBeVisible();
});

// Last: it empties the inbox the earlier tests (and the axe pass) expect to have content.
test("alerts show in the sidebar and can be marked read", async ({ page }) => {
  await page.goto("/");
  const link = page.getByRole("link", { name: /^Alerts/ });
  await expect(link).toContainText(/\d+ new/);
  await link.click();
  await expect(page.getByText("Butter is up 19%")).toBeVisible();
  await page.getByRole("button", { name: "Mark all read" }).click();
  await expect(page.getByText("Nothing new.")).toBeVisible();
  await expect(link).not.toContainText("new");
});
