import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { conversionHint, friendly, typedToBase } from "../src/lib/recipe";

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

test("amounts typed in kg, lb or litres become the stored unit, with a hint", () => {
  expect(typedToBase("2", "kg", "g")).toBe(2000);
  expect(typedToBase("0,5", "L", "ml")).toBe(500); // a decimal comma
  expect(typedToBase("1", "lb", "g")).toBe(453.5924);
  expect(typedToBase("0.25", "each", "each")).toBe(0.25); // a quarter portion is not rounded to 0.3
  expect(typedToBase("0.04", "g", "g")).toBe(0.04); // a pinch of saffron
  expect(typedToBase("", "g", "g")).toBeNull();
  expect(typedToBase("abc", "g", "g")).toBeNull();
  expect(typedToBase("2", "kg", "ml")).toBeNull(); // weight is not volume
  expect(conversionHint("1", "lb", "g")).toBe("= 453.6 g");
  expect(conversionHint("250", "g", "g")).toBeNull();
  expect(friendly(1500, "g")).toEqual({ text: "1.5", unit: "kg" });
  expect(friendly(250, "g")).toEqual({ text: "250", unit: "g" });
  expect(friendly(1234.5, "g")).toEqual({ text: "1234.5", unit: "g" }); // not 1.235 kg: re-saving keeps the amount
  expect(friendly(3, "each")).toEqual({ text: "3", unit: "each" });
});

const PASSWORD = "correct horse battery";
const email = `e2e-first-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`;

// One brand-new restaurant, set up step by step: the same journey a new owner takes.
test.describe.serial("a new restaurant sets itself up from the web", () => {
  test.slow(); // sign-up (argon2) and a server round trip for every live cost
  let page: Page;

  test.beforeAll(async ({ browser }) => {
    const context = await browser.newContext({ storageState: { cookies: [], origins: [] }, reducedMotion: "reduce" });
    page = await context.newPage();
    await page.goto("/signup");
    await page.getByLabel("Restaurant name").fill("Setup Test Kitchen");
    await page.getByLabel("Time zone").selectOption("America/Chicago");
    await page.getByLabel("Your email").fill(email);
    await page.getByLabel("Password").fill(PASSWORD);
    await page.getByRole("button", { name: "Create restaurant" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Profit" })).toBeVisible({ timeout: 20_000 });
  });
  test.afterAll(async () => {
    await page.context().close();
  });

  test("Profit opens with a setup list that ticks itself", async () => {
    await page.goto("/");
    const list = page.getByRole("region", { name: "Set up your restaurant" });
    await expect(list).toContainText("0 of 7 done");
    await expect(list.getByRole("link", { name: /Check your restaurant's basics \(to do\)/ })).toHaveAttribute("aria-current", "step");
    await expectAccessible(page);
    // Saving the restaurant settings ticks step one.
    await list.getByRole("link", { name: /basics/ }).click();
    await page.getByRole("region", { name: "Restaurant settings" }).getByRole("button", { name: "Save" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Saved." })).toBeVisible();
    await page.goto("/");
    await expect(list).toContainText("1 of 7 done");
    await expect(list.getByRole("link", { name: /basics \(done\)/ })).toBeVisible();
  });

  test("empty Menu costs offers to add a dish, and the dish gets its recipe and cost on one page", async () => {
    await page.goto("/menu");
    await expect(page.getByRole("heading", { name: "No dishes yet" })).toBeVisible();
    await expect(page.getByText("Add dishes and their recipes")).toHaveCount(0);
    await inEveryLook(page, async () => {
      await page.goto("/menu");
      await expect(page.getByRole("heading", { name: "No dishes yet" })).toBeVisible();
      await expectAccessible(page);
    });

    await page.setViewportSize(SIZES[0]);
    await page.getByRole("link", { name: "Add your first dish" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "New dish" })).toBeVisible();
    const add = page.getByRole("button", { name: "Add dish" });
    await expect(add).toBeDisabled();
    await page.getByLabel("Dish name").fill("Butter chicken");
    await page.getByLabel("Menu price").fill("18.5x");
    await expect(page.getByText("Enter dollars and cents")).toBeVisible();
    await page.getByLabel("Menu price").fill("18.50");
    await page.getByLabel("Category").fill("Mains");
    await page.getByLabel("Recipe for this dish").selectOption({ label: "Write a new recipe for this dish" });

    // No ingredients exist yet: typing a name offers to make it right there.
    const picker = page.getByRole("combobox", { name: "Ingredient 1" });
    await picker.fill("Chicken thigh");
    await page.getByRole("option", { name: /Add ingredient “Chicken thigh”/ }).click();
    const dialog = page.getByRole("dialog", { name: "New ingredient" });
    await expectAccessible(page);
    await expect(dialog.getByLabel("Name", { exact: true })).toHaveValue("Chicken thigh");
    await dialog.getByLabel("Pack size").fill("10");
    await expect(dialog.getByText("Enter both the pack size and its price")).toBeVisible();
    await dialog.getByLabel("Price of the pack").fill("60");
    await dialog.getByRole("button", { name: "Add ingredient" }).click();
    await expect(dialog).toBeHidden();
    await expect(picker).toHaveValue("Chicken thigh");

    // 250 g at $60 for 10 kg is $1.50: worked out by the server as you type.
    await page.getByLabel("Amount 1").fill("250");
    await expect(page.getByText(/^Costs \$1\.50/)).toBeVisible();
    await expect(page.getByText("At $18.50 you keep $17.00 a plate.")).toBeVisible();
    // Another unit shows what it converts to; an ingredient without a price makes the cost unknown.
    await page.getByLabel("Unit 1").selectOption("oz");
    await expect(page.getByText("= 7087.4 g")).toBeVisible();
    await page.getByLabel("Unit 1").selectOption("g");
    await page.getByRole("button", { name: "Add a line" }).click();
    await page.getByRole("combobox", { name: "Ingredient 2" }).fill("Cream");
    await page.getByRole("option", { name: /Add ingredient “Cream”/ }).click();
    const cream = page.getByRole("dialog", { name: "New ingredient" });
    await cream.getByLabel("How you measure it").selectOption("ml");
    await cream.getByRole("button", { name: "Add ingredient" }).click();
    await expect(cream).toBeHidden();
    await page.getByLabel("Amount 2").fill("100");
    await expect(page.getByText("Cost unknown yet.")).toBeVisible();
    await expect(page.getByText("No price for Cream")).toBeVisible();
    await page.getByRole("button", { name: "Remove ingredient 2, Cream" }).click();
    await expect(page.getByText(/^Costs \$1\.50/)).toBeVisible();

    await expectAccessible(page);
    await add.click();
    await expect(page).toHaveURL(/\/menu$/);
    const row = page.getByRole("row", { name: /Butter chicken/ });
    await expect(row).toContainText("Mains");
    await expect(row).toContainText("$18.50");
    await expect(row).toContainText("$1.50"); // food cost, the reason for all of this
    await expect(page.getByRole("heading", { name: "No dishes yet" })).toHaveCount(0);

    await row.getByRole("link", { name: "Butter chicken" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Butter chicken" })).toBeVisible();
    await expect(page.getByText("Cost to make").first()).toBeVisible();
    await expect(page.getByRole("link", { name: "Edit recipe" })).toBeVisible();
  });

  test("a dish with a duplicate name is refused in words", async () => {
    await page.goto("/menu/new");
    await page.getByLabel("Dish name").fill("butter chicken");
    await page.getByLabel("Menu price").fill("12");
    await page.getByRole("button", { name: "Add dish" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "A dish with this name" })).toContainText("already exists");
  });

  test("a shared recipe with a sub-recipe, and a loop is explained", async () => {
    await page.goto("/recipes/new");
    await page.getByLabel("Recipe name").fill("Makhani gravy");
    await page.getByLabel("Yield amount").fill("5");
    await page.getByLabel("Measured in").selectOption("g");
    await page.getByLabel("Yield unit").selectOption("kg");
    await page.getByRole("combobox", { name: "Ingredient 1" }).fill("Chicken");
    await page.getByRole("option", { name: /Chicken thigh/ }).click();
    await page.getByLabel("Amount 1").fill("2");
    await page.getByLabel("Unit 1").selectOption("kg");
    await expect(page.getByText("= 2000 g")).toBeVisible();
    await expect(page.getByText(/^Costs \$12\.00 for 5 kg/)).toBeVisible();
    await expect(page.getByText("That is $2.40 per kg.")).toBeVisible();
    await page.getByRole("button", { name: "Create recipe" }).click();
    await expect(page).toHaveURL(/\/recipes$/);
    await expect(page.getByRole("row", { name: /Makhani gravy/ })).toContainText("5 kg");
    await expect(page.getByRole("row", { name: /Butter chicken/ })).toContainText("Butter chicken"); // used by the dish

    // The plate recipe now uses 200 g of gravy: costs through the sub-recipe.
    await page.getByRole("link", { name: "Butter chicken" }).first().click();
    await page.getByRole("button", { name: "Add a line" }).click();
    const second = page.getByRole("combobox", { name: "Ingredient 2" });
    await second.fill("Cumi");
    await second.press("Tab"); // typed but never chosen: the box doesn't pretend it is in the recipe
    await expect(second).toHaveValue("");
    await second.fill("gravy");
    await page.getByRole("option", { name: /Makhani gravy/ }).click();
    await page.getByLabel("Amount 2").fill("200");
    await expect(page.getByText(/sub-recipe/).first()).toBeVisible();
    await expect(page.getByText(/^Costs \$1\.98/)).toBeVisible(); // $1.50 + 200 g x $0.0024/g... = $1.50 + $0.48
    await page.getByRole("button", { name: "Save recipe" }).click();
    await expect(page).toHaveURL(/\/recipes$/);

    // Now the gravy cannot use the plate: it would loop. Told as you type, and again on save.
    await page.getByRole("link", { name: "Makhani gravy" }).click();
    await page.getByRole("button", { name: "Add a line" }).click();
    await page.getByRole("combobox", { name: "Ingredient 2" }).fill("Butter");
    await page.getByRole("option", { name: /Butter chicken/ }).click();
    await page.getByLabel("Amount 2").fill("1");
    await page.getByLabel("Unit 2").selectOption("each");
    const loop = "A recipe can't use itself, directly or through sub-recipes.";
    await expect(page.getByRole("alert").filter({ hasText: loop })).toBeVisible();
    await expectAccessible(page);
    await page.getByRole("button", { name: "Save recipe" }).click();
    await expect(page.getByRole("alert").filter({ hasText: loop })).toBeVisible();
    await expect(page).toHaveURL(/\/recipes\/[0-9a-f-]+$/);
  });

  test("a price can be recorded on an ingredient, and costs follow it", async () => {
    await page.goto("/ingredients");
    await page.getByRole("link", { name: "Cream" }).click();
    await expect(page.getByText("No price yet, so dishes using Cream can't show a cost")).toBeVisible();
    await page.getByLabel("Pack size").fill("2");
    await page.getByLabel("Price of the pack").fill("9.50");
    await expect(page.getByText("That is $4.75 per L.")).toBeVisible();
    await page.getByRole("button", { name: "Record price" }).click();
    await expect(page.getByText("Saved. Dishes using this ingredient now cost it at this price.")).toBeVisible();
    await expect(page.getByRole("region", { name: "Price history" }).getByRole("row").nth(1)).toContainText("$9.50");
  });

  test("a dish can be edited, linked to a shared recipe, and a stale save reloads", async () => {
    const context = page.context();
    await page.goto("/menu");
    await page.getByRole("link", { name: "New dish" }).click();
    await page.getByLabel("Dish name").fill("Gravy bowl");
    await page.getByLabel("Menu price").fill("9");
    await page.getByLabel("Recipe for this dish").selectOption({ label: "Makhani gravy" });
    await expect(page.getByText(/of Makhani gravy, which makes 5 kg/)).toBeVisible();
    await page.getByLabel("One dish uses").fill("300");
    await page.getByLabel("Portion unit").selectOption("g");
    await page.getByRole("button", { name: "Add dish" }).click();
    await expect(page).toHaveURL(/\/menu$/);
    const row = page.getByRole("row", { name: /Gravy bowl/ });
    await expect(row).toContainText("$0.72"); // 300 g of gravy at $2.40 per kg
    await row.getByRole("link", { name: "Gravy bowl" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Gravy bowl" })).toBeVisible();
    const url = `${page.url()}/edit`;

    await page.getByRole("link", { name: "Edit dish" }).click();
    await expect(page.getByLabel("Dish name")).toHaveValue("Gravy bowl");
    await expect(page.getByLabel("Menu price")).toHaveValue("9.00");

    // Another window saves first.
    const other = await context.newPage();
    await other.goto(url);
    await other.getByLabel("Menu price").fill("9.50");
    await other.getByRole("button", { name: "Save dish" }).click();
    await expect(other).toHaveURL(/\/menu\/[0-9a-f-]+$/);
    await other.close();

    await page.getByLabel("Menu price").fill("10");
    await page.getByRole("button", { name: "Save dish" }).click();
    const alert = page.getByRole("alert").filter({ hasText: "Someone changed" });
    await expect(alert).toContainText("Someone changed this menu item after you opened it");
    await expectAccessible(page);
    await alert.getByRole("button", { name: "Reload" }).click();
    await expect(page.getByLabel("Menu price")).toHaveValue("9.50"); // theirs, now ours to change
    await page.getByLabel("Menu price").fill("10");
    await page.getByRole("button", { name: "Save dish" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Gravy bowl" })).toBeVisible();
  });

  test("an empty schedule asks for staff; staff get a wage, a change and an archive", async () => {
    await page.goto("/schedule");
    await expect(page.getByText("Add staff through the API")).toHaveCount(0);
    await expect(page.getByText("Add the people who work for you")).toBeVisible();
    await expectAccessible(page);

    await page.getByRole("button", { name: "Add your first person" }).click();
    const dialog = page.getByRole("dialog", { name: "Add staff member" });
    await expect(dialog.getByRole("button", { name: "Add", exact: true })).toBeDisabled();
    await dialog.getByLabel("Name").fill("Priya Nair");
    await dialog.getByLabel("Hourly wage").fill("16.5x");
    await expect(dialog.getByText("Enter dollars and cents")).toBeVisible();
    await dialog.getByLabel("Hourly wage").fill("16.50");
    await expectAccessible(page);
    await dialog.getByRole("button", { name: "Add", exact: true }).click();
    await expect(dialog).toBeHidden();

    // She is on the grid and in the list; labor will use her wage.
    await expect(page.getByRole("rowheader", { name: /Priya Nair/ })).toContainText("$17/h");
    const list = page.getByRole("region", { name: "Staff" });
    await expect(list).toContainText("$16.50 an hour");

    await list.getByRole("button", { name: "Edit Priya Nair" }).click();
    const edit = page.getByRole("dialog", { name: "Edit staff member" });
    await edit.getByLabel("Hourly wage").fill("18");
    await edit.getByRole("button", { name: "Save", exact: true }).click();
    await expect(edit).toBeHidden();
    await expect(list).toContainText("$18.00 an hour");

    await list.getByRole("button", { name: "Edit Priya Nair" }).click();
    await edit.getByRole("button", { name: "Archive" }).click();
    await expect(edit.getByText("They leave the grid")).toBeVisible();
    await edit.getByRole("button", { name: "Yes, archive" }).click();
    await expect(edit).toBeHidden();
    await expect(page.getByRole("rowheader", { name: /Priya Nair/ })).toHaveCount(0);
    await expect(page.getByText("Add the people who work for you")).toBeVisible();

    await page.getByText("Archived (1)").click();
    await page.getByRole("button", { name: "Edit Priya Nair" }).click();
    await edit.getByRole("button", { name: "Restore" }).click();
    await expect(edit).toBeHidden();
    await expect(page.getByRole("rowheader", { name: /Priya Nair/ })).toBeVisible();
  });

  test("channel fees: a commission and a flat fee per channel, for new sales", async () => {
    await page.goto("/settings/fees");
    await expect(page.getByRole("heading", { level: 1, name: "Channel fees" })).toBeVisible();
    await expect(page.getByText("also updates past sales")).toBeVisible();
    await expectAccessible(page);

    const uber = page.getByRole("form", { name: "Uber Eats fees" });
    await expect(uber).toContainText("Not set: counts as no fee");
    await expect(uber.getByRole("button", { name: "Save" })).toBeEnabled(); // an unset channel can be saved as it stands
    await uber.getByLabel("Commission").fill("30x");
    await expect(page.getByText("Commission is a percentage from 0 to 100")).toBeVisible();
    await uber.getByLabel("Commission").fill("27.5");
    await uber.getByLabel("Fee per order").fill("0.50");
    await uber.getByRole("button", { name: "Save" }).click();
    await expect(uber.getByText("Saved", { exact: true })).toBeVisible();

    await page.getByLabel("Another channel").fill("Grubhub");
    await page.getByRole("button", { name: "Add channel" }).click();
    await expect(page.getByRole("form", { name: "Grubhub fees" })).toBeVisible();

    await page.reload(); // what was saved is what comes back
    const again = page.getByRole("form", { name: "Uber Eats fees" });
    await expect(again.getByLabel("Commission")).toHaveValue("27.5");
    await expect(again.getByLabel("Fee per order")).toHaveValue("0.50");
  });

  test("every setup screen holds up at desktop and phone width, light and dark", async () => {
    const dish = await page.goto("/menu").then(() => page.getByRole("link", { name: "Gravy bowl" }).getAttribute("href"));
    const recipe = await page.goto("/recipes").then(() => page.getByRole("link", { name: "Makhani gravy" }).getAttribute("href"));
    for (const path of ["/menu", "/menu/new", `${dish}/edit`, "/recipes", "/recipes/new", recipe!, "/schedule", "/settings/fees"]) {
      await inEveryLook(page, async () => {
        await page.goto(path);
        await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
        await expectAccessible(page);
        // Nothing may push the page sideways on a phone.
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
      });
    }
  });

  test("the setup list can be hidden for the whole restaurant", async () => {
    await page.goto("/");
    await page.getByRole("button", { name: "Hide this list" }).click();
    await expect(page.getByRole("region", { name: "Set up your restaurant" })).toHaveCount(0);
    await page.reload();
    await expect(page.getByRole("region", { name: "Set up your restaurant" })).toHaveCount(0);
  });
});
