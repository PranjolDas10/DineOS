import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

import { daysLabel, dueLabel, joinDue, runKind, splitDue } from "../src/lib/checklist";

async function expectAccessible(page: Page) {
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag22aa"]).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`)).toEqual([]);
}

test("run status: on time, late, open, missed", () => {
  const due = "2026-11-30T04:00:00Z";
  const now = new Date("2026-11-30T03:00:00Z");
  expect(runKind({ due_at: due, completed_at: "2026-11-30T03:59:59Z" }, now)).toBe("on_time");
  expect(runKind({ due_at: due, completed_at: due }, now)).toBe("on_time");
  expect(runKind({ due_at: due, completed_at: "2026-11-30T04:00:01Z" }, now)).toBe("late");
  expect(runKind({ due_at: due, completed_at: null }, now)).toBe("open");
  expect(runKind({ due_at: due, completed_at: null }, new Date("2026-11-30T04:00:00Z"))).toBe("missed");
});

test("days and due time labels", () => {
  expect(daysLabel([0, 1, 2, 3, 4, 5, 6])).toBe("Every day");
  expect(daysLabel([4, 0, 3, 2, 1])).toBe("Mon to Fri");
  expect(daysLabel([6, 5])).toBe("Sat and Sun");
  expect(daysLabel([0, 2, 4])).toBe("Mon, Wed, Fri");
  expect(dueLabel(23 * 60)).toBe("11:00 PM");
  expect(dueLabel(0)).toBe("12:00 AM");
  expect(dueLabel(12 * 60 + 5)).toBe("12:05 PM");
  expect(dueLabel(1440 + 60)).toBe("1:00 AM next day");
  expect(splitDue(1500)).toEqual({ time: "01:00", nextDay: true });
  expect(joinDue("01:00", true)).toBe(1500);
  expect(joinDue("23:30", false)).toBe(23 * 60 + 30);
});

test("the page shows tonight's progress, who ticked what, and the history", async ({ page }) => {
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/checklists");
    await expect(page.getByRole("heading", { level: 1, name: "Checklists" })).toBeVisible();
    await expectAccessible(page);
  }
  const tonight = page.getByRole("article");
  await expect(tonight.first()).toContainText(/\d+ of \d+ done/);
  await expect(tonight.first().getByText(/^(demo|staff) at /).first()).toBeVisible();

  // History: on time, late and missed, each with an icon and words, newest first.
  const history = page.getByRole("region", { name: "History" });
  for (const status of ["On time", "Late", "Missed"]) await expect(history.getByText(status, { exact: true }).first()).toBeVisible();
  await history.locator("summary").first().click();
  await expect(history.locator("details[open]").getByText(/^(demo|staff) at /).first()).toBeVisible();
  await expectAccessible(page);
});

test("photo proof opens in a dialog that closes with Escape", async ({ page }) => {
  await page.goto("/checklists");
  await page.getByRole("button", { name: /^Show photo proof for/ }).first().click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("img")).toBeVisible();
  await expectAccessible(page);
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await expect(page.getByRole("button", { name: /^Show photo proof for/ }).first()).toBeFocused();
});

test("a manager creates, edits and archives a checklist", async ({ page }) => {
  await page.goto("/checklists");
  const setup = page.getByRole("region", { name: "Set up checklists" });
  await setup.getByRole("button", { name: "New checklist" }).click();
  const dialog = page.getByRole("dialog", { name: "New checklist" });
  await expectAccessible(page);

  const save = dialog.getByRole("button", { name: "Save checklist" });
  await expect(save).toBeDisabled(); // no name, no items
  await dialog.getByLabel("Name").fill("Opening checklist");
  await dialog.getByLabel("Due at").fill("10:30");
  await dialog.getByLabel("New item").fill("Lights on");
  await dialog.getByLabel("New item").press("Enter"); // adds, does not save
  await expect(dialog).toBeVisible();
  await dialog.getByLabel("New item").fill("Ovens on");
  await dialog.getByRole("button", { name: "Add", exact: true }).click();
  await dialog.getByRole("button", { name: 'Move "Ovens on" up' }).click();
  await expect(dialog.getByLabel("Item 1")).toHaveValue("Ovens on");
  await dialog.getByText("Sat", { exact: true }).click(); // the chip is the label of a visually hidden checkbox
  await save.click();
  await expect(dialog).toBeHidden();
  const row = setup.getByRole("listitem").filter({ hasText: "Opening checklist" });
  await expect(row).toContainText("Mon, Tue, Wed, Thu, Fri, Sun, due 10:30 AM, 2 items");

  await row.getByRole("button", { name: "Edit" }).click();
  const edit = page.getByRole("dialog", { name: "Edit checklist" });
  await edit.getByLabel("Name").fill("Opening routine");
  await edit.getByRole("button", { name: 'Remove "Lights on"' }).click();
  await edit.getByRole("button", { name: "Save checklist" }).click();
  await expect(edit).toBeHidden();
  const renamed = setup.getByRole("listitem").filter({ hasText: "Opening routine" });
  await expect(renamed).toContainText("1 item");

  // Archive is two clicks; archived checklists can be restored, then archived for good.
  await renamed.getByRole("button", { name: "Edit" }).click();
  await page.getByRole("button", { name: "Archive" }).click();
  await page.getByRole("button", { name: "Yes, archive it" }).click();
  await expect(setup.getByRole("heading", { name: "Archived" })).toBeVisible();
  await setup.getByRole("button", { name: "Restore Opening routine" }).click();
  await expect(setup.getByRole("heading", { name: "Archived" })).toHaveCount(0);
  await setup.getByRole("listitem").filter({ hasText: "Opening routine" }).getByRole("button", { name: "Edit" }).click();
  await page.getByRole("button", { name: "Archive" }).click();
  await page.getByRole("button", { name: "Yes, archive it" }).click();
  await expect(setup.getByRole("heading", { name: "Archived" })).toBeVisible();
});
