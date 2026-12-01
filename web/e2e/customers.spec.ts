import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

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

// The demo seed gives pickup orders a phone and DoorDash orders a customer id, with a few regulars
// and a long tail; dine-in and Uber Eats stay anonymous.
test("customers: repeat rate, list, sort, search, and a customer's page", async ({ page }) => {
  await page.goto("/customers");
  await expect(page.getByRole("heading", { level: 1, name: "Customers" })).toBeVisible();

  const card = page.getByRole("region", { name: "Customers who came back" });
  await expect(card).toContainText(/\d+%/);
  await expect(card).toContainText(/known customers ordered two or more times in the last 90 days/);
  await expect(card).toContainText(/We can tell who ordered on \d+ of \d+ orders/);

  const list = page.getByRole("region", { name: "All customers" });
  const table = list.getByRole("table");
  await expect(table.getByRole("columnheader", { name: "Last order" })).toBeVisible();
  // Minimal data: a first name and last initial, the phone's last four digits, nothing else.
  await expect(table.getByRole("row", { name: /Aarav M\./ }).first()).toContainText(/Today|Yesterday|days ago|weeks ago/);
  const cells = await table.locator("tbody tr").first().innerText();
  expect(cells).not.toMatch(/@|\+1|\d{3}[ -]\d{3}/);

  await inEveryLook(page, async () => {
    await expect(card).toBeVisible();
    await expectAccessible(page);
  });

  // Most orders first: the counts only go down the column.
  await page.getByRole("navigation", { name: "Sort by" }).getByRole("link", { name: "Most orders" }).click();
  await expect(page).toHaveURL(/sort=orders/);
  const counts = (await table.locator("tbody tr td:nth-child(2)").allInnerTexts()).map(Number);
  expect(counts.length).toBeGreaterThan(5);
  expect(counts).toEqual([...counts].sort((a, b) => b - a));

  // Search by name keeps the sort, and a name nobody has says so.
  await page.getByRole("searchbox", { name: "Search by name" }).fill("aarav");
  await list.getByRole("button", { name: "Search" }).click();
  await expect(page).toHaveURL(/q=aarav/);
  await expect(table.locator("tbody tr").first()).toContainText("Aarav M.");
  await page.getByRole("searchbox", { name: "Search by name" }).fill("zzzz");
  await list.getByRole("button", { name: "Search" }).click();
  await expect(list).toContainText("Nobody called");

  // Open a customer.
  await page.goto("/customers?sort=orders");
  await table.getByRole("link", { name: /Aarav M\./ }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: "Aarav M." })).toBeVisible();
  await expect(page.getByText(/^Phone ending \d{4}\.|Cancelled orders are left out/).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "What they order" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Where they order" })).toBeVisible();
  const history = page.getByRole("region", { name: "Orders" });
  expect(await history.locator("tbody tr").count()).toBeGreaterThan(1);
  await inEveryLook(page, async () => {
    await expect(history).toBeVisible();
    await expectAccessible(page);
  });

  // An order in the history opens on the Orders page.
  await history.getByRole("link").first().click();
  await expect(page).toHaveURL(/\/orders\?day=\d{4}-\d{2}-\d{2}&order=/);

  // An id that is not a customer shows the not-found page, not an error.
  await page.goto("/customers/00000000-0000-7000-8000-000000000000");
  await expect(page.getByText("This page could not be found")).toBeVisible();
});

test("the Profit page links to the repeat rate", async ({ page }) => {
  await page.goto("/");
  const link = page.getByRole("link", { name: /of known customers came back/ });
  await expect(link).toContainText(/ordered twice or more in the last 90 days/);
  await link.click();
  await expect(page.getByRole("heading", { level: 1, name: "Customers" })).toBeVisible();
});

test("Customers is in the sidebar and the command menu, not the phone's bottom bar", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect(page.getByRole("link", { name: "Customers", exact: true })).toBeVisible();
  await page.keyboard.press("Control+k");
  const menu = page.getByRole("dialog", { name: "Command menu" });
  await menu.getByRole("combobox").fill("custom");
  await expect(menu.getByRole("option")).toHaveCount(1);
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/customers$/);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("link", { name: "Customers", exact: true })).toBeHidden();
});
