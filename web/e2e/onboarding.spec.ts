import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`)).toEqual([]);
}

const PASSWORD = "correct horse battery";
const fresh = () => `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`;

async function signUp(page: Page, restaurant: string, email: string) {
  await page.goto("/signup");
  await page.getByLabel("Restaurant name").fill(restaurant);
  await page.getByLabel("Time zone").selectOption("America/Chicago");
  await page.getByLabel("Your email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create restaurant" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Profit" })).toBeVisible({ timeout: 20_000 });
}

test.describe("signed out", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("a new owner signs up, adds a second restaurant and switches between them", async ({ page }) => {
    test.slow(); // two sign-ups (argon2) and a switch, each a full page load
    await page.goto("/signup");
    await expectAccessible(page);
    const email = fresh();
    await signUp(page, "Masala Corner", email);
    await expect(page.getByRole("button", { name: /^Masala Corner, Owner/ })).toBeVisible();

    // Same account, its password: the second restaurant is added to it.
    await signUp(page, "Masala Corner East", email);
    const card = page.getByRole("button", { name: /^Masala Corner East, Owner/ });
    await card.click();
    await expectAccessible(page);
    await page.getByRole("button", { name: /^Masala Corner\s*Owner$/ }).click();
    await expect(page.getByRole("button", { name: /^Masala Corner, Owner/ })).toBeVisible();
  });
});

test("an owner invites staff, who join from the link and see only staff pages", async ({ page, browser }) => {
  test.slow(); // two browsers and an account creation
  await page.goto("/settings/team");
  await expect(page.getByRole("heading", { level: 1, name: "Team" })).toBeVisible();
  await expectAccessible(page);
  const email = fresh();
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Create invite link" }).click();
  const link = await page.getByLabel("Invite link").inputValue();
  await expect(page.getByRole("region", { name: /Waiting to join/ })).toContainText(email);

  // The invitee, on their own phone: no session, just the link.
  const invitee = await browser.newContext({ storageState: { cookies: [], origins: [] }, reducedMotion: "reduce" });
  const phone = await invitee.newPage();
  await phone.goto(new URL(link).pathname);
  await expect(phone.getByRole("heading", { level: 1, name: /^Join / })).toBeVisible();
  await expectAccessible(phone);
  await phone.getByLabel("Choose a password").fill(PASSWORD);
  await phone.getByRole("button", { name: "Join the team" }).click();
  // Staff land on how to get the phone app, and money pages are not in the nav.
  await expect(phone.getByRole("heading", { level: 1, name: "Get DineOS on your phone" })).toBeVisible({ timeout: 20_000 });
  await expectAccessible(phone);
  const nav = phone.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "Alerts" })).toBeVisible();
  await expect(nav.getByRole("link", { name: "Profit" })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Receipts" })).toHaveCount(0);
  await expect(nav.getByRole("link", { name: "Team" })).toHaveCount(0);

  // Staff can follow tonight's checklist, but not change what gets checked.
  await nav.getByRole("link", { name: "Checklists" }).click();
  await expect(phone.getByRole("heading", { level: 1, name: "Checklists" })).toBeVisible();
  await expect(phone.getByRole("article", { name: "Closing checklist" })).toBeVisible();
  await expect(phone.getByRole("button", { name: "New checklist" })).toHaveCount(0);
  await expectAccessible(phone);

  // An owner page opened by address says why it's closed, instead of "didn't load, try again".
  for (const path of ["/menu", "/settings/team"]) {
    await phone.goto(path);
    await expect(phone.getByRole("heading", { level: 1, name: "Not available for your role" })).toBeVisible();
  }
  await expectAccessible(phone);

  // The link worked once.
  await phone.goto(new URL(link).pathname);
  await expect(phone.getByRole("heading", { level: 1, name: "This invite can't be used" })).toBeVisible();
  await invitee.close();
});
