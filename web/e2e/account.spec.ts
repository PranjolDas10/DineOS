import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Browser, type Page } from "@playwright/test";

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`)).toEqual([]);
}

const PASSWORD = "correct horse battery";
const NEW_PASSWORD = "a brand new password";
const fresh = () => `e2e-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@example.com`;

async function signedOut(browser: Browser) {
  const context = await browser.newContext({ storageState: { cookies: [], origins: [] }, reducedMotion: "reduce" });
  return { context, page: await context.newPage() };
}

async function signUp(page: Page, email: string) {
  await page.goto("/signup");
  await page.getByLabel("Restaurant name").fill("Reset Test Kitchen");
  await page.getByLabel("Your email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create restaurant" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Profit" })).toBeVisible({ timeout: 20_000 });
}

async function signIn(page: Page, email: string, password: string) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test.describe("signed out", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("forgot password answers the same for any email", async ({ page }) => {
    await page.goto("/login");
    await page.getByRole("link", { name: "Forgot password?" }).click();
    await expect(page.getByRole("heading", { level: 1, name: "Reset your password" })).toBeVisible();
    await expectAccessible(page);
    const email = fresh();
    await page.getByLabel("Email").fill(email);
    await page.getByRole("button", { name: "Email me a reset link" }).click();
    await expect(page.getByRole("status")).toContainText(`Check ${email}`);
    await expect(page.getByRole("status")).toContainText("Ask an owner or manager");
    await expectAccessible(page);
  });

  test("a used or made-up reset link says so", async ({ page }) => {
    await page.goto("/reset-password/not-a-real-token");
    await expect(page.getByRole("heading", { level: 1, name: "Choose a new password" })).toBeVisible();
    await expectAccessible(page);
    await page.getByLabel("New password").fill(NEW_PASSWORD);
    await page.getByRole("button", { name: "Save and sign in" }).click();
    await expect(page.getByRole("alert").filter({ hasText: "already used or is older than 30 minutes" })).toBeVisible();
  });
});

test("an owner makes a reset link for staff with no email, who resets and signs in", async ({ browser }) => {
  test.slow(); // three browsers, a sign-up and two password hashes
  const owner = await signedOut(browser);
  await signUp(owner.page, fresh());
  await owner.page.goto("/settings/team");
  const staffEmail = fresh();
  await owner.page.getByLabel("Email").fill(staffEmail);
  await owner.page.getByRole("button", { name: "Create invite link" }).click();
  const invite = await owner.page.getByLabel("Invite link").inputValue();

  const staff = await signedOut(browser);
  await staff.page.goto(new URL(invite).pathname);
  await staff.page.getByLabel("Choose a password").fill(PASSWORD);
  await staff.page.getByRole("button", { name: "Join the team" }).click();
  await expect(staff.page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 20_000 });

  await owner.page.reload();
  await owner.page.getByRole("button", { name: `Make a password reset link for ${staffEmail}` }).click();
  const reset = await owner.page.getByLabel(`Reset link for ${staffEmail}`, { exact: true }).inputValue();
  await expectAccessible(owner.page);

  const later = await signedOut(browser);
  await later.page.goto(new URL(reset).pathname);
  await later.page.getByLabel("New password").fill(NEW_PASSWORD);
  await later.page.getByRole("button", { name: "Save and sign in" }).click();
  await expect(later.page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 20_000 });
  await expect(later.page).not.toHaveURL(/reset-password|login/);

  // The phone that knew the old password is signed out at its next refresh.
  await staff.context.clearCookies({ name: "dineos_access" });
  await staff.page.reload();
  await expect(staff.page).toHaveURL(/login/);
  for (const c of [owner, staff, later]) await c.context.close();
});

test("an owner changes their password, then signs out everywhere", async ({ browser }) => {
  test.slow();
  const email = fresh();
  const laptop = await signedOut(browser);
  await signUp(laptop.page, email);
  const phone = await signedOut(browser);
  await signIn(phone.page, email, PASSWORD);
  await expect(phone.page.getByRole("heading", { level: 1, name: "Profit" })).toBeVisible({ timeout: 20_000 });

  await laptop.page.goto("/settings/account");
  await expect(laptop.page.getByRole("heading", { level: 1, name: "Account" })).toBeVisible();
  await expectAccessible(laptop.page);
  await laptop.page.getByLabel("Current password").fill("not my password");
  await laptop.page.getByLabel("New password").fill(NEW_PASSWORD);
  await laptop.page.getByRole("button", { name: "Change password" }).click();
  await expect(laptop.page.getByRole("alert").filter({ hasText: "current password isn't right" })).toBeVisible();
  await laptop.page.getByLabel("Current password").fill(PASSWORD);
  await laptop.page.getByLabel("New password").fill(NEW_PASSWORD);
  await laptop.page.getByRole("button", { name: "Change password" }).click();
  await expect(laptop.page.getByRole("status").filter({ hasText: "Password changed" })).toBeVisible();

  // This browser kept its session; the phone's is gone once its access token is refreshed.
  await laptop.page.reload();
  await expect(laptop.page.getByRole("heading", { level: 1, name: "Account" })).toBeVisible();
  await phone.page.context().clearCookies({ name: "dineos_access" });
  await phone.page.reload();
  await expect(phone.page).toHaveURL(/login/);

  laptop.page.once("dialog", (d) => d.accept());
  await laptop.page.getByRole("button", { name: "Sign out everywhere" }).click();
  await expect(laptop.page).toHaveURL(/login/);
  for (const c of [laptop, phone]) await c.context.close();
});
