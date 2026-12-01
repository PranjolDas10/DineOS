import { expect, test } from "@playwright/test";

import { parseDollars, quantity } from "../src/lib/format";
import { orderText } from "../src/lib/purchase-order";
import { suggestIngredient, toBase } from "../src/lib/units";

// Pure functions behind the receipt review: no browser needed.
test("converts receipt units to an ingredient's base unit", () => {
  expect(toBase(40, "lb", "g")).toBe(18143.7);
  expect(toBase(4, "L", "ml")).toBe(4000);
  expect(toBase(2, " kg ", "g")).toBe(2000);
  expect(toBase(12, "ea", "each")).toBe(12);
  expect(toBase(2, "each", "g")).toBeNull(); // a pack of unknown size
  expect(toBase(1, "case", "g")).toBeNull();
  expect(toBase(3, "kg", "ml")).toBeNull(); // weight is not volume
  expect(toBase(0, "kg", "g")).toBeNull();
});

test("suggests the ingredient named in a receipt line", () => {
  const ingredients = [{ name: "Cream" }, { name: "Chicken thigh" }, { name: "Onion" }];
  expect(suggestIngredient("Heavy cream 36%", ingredients)?.name).toBe("Cream");
  expect(suggestIngredient("CHICKEN THIGH BNLS", ingredients)?.name).toBe("Chicken thigh");
  expect(suggestIngredient("Onions red", ingredients)).toBeUndefined(); // whole words only
  expect(suggestIngredient("Trash bags", ingredients)).toBeUndefined();
});

test("parses dollar amounts to cents", () => {
  expect(parseDollars("61.50")).toBe(6150);
  expect(parseDollars("$1,299.99")).toBe(129999);
  expect(parseDollars("0.1")).toBe(10);
  expect(parseDollars("1.005")).toBeNull();
  expect(parseDollars("-3")).toBeNull();
  expect(parseDollars("")).toBeNull();
});

test("reads stock amounts in the unit a person says", () => {
  expect(quantity("22680.000", "g")).toBe("22.7 kg");
  expect(quantity("450", "g")).toBe("450 g");
  expect(quantity("1500", "ml")).toBe("1.5 L");
  expect(quantity("6", "each")).toBe("6 each");
  expect(quantity("2500", "each")).toBe("2,500 each"); // only grams and ml scale up
  expect(quantity("-250", "g", true)).toBe("\u2212250 g");
  expect(quantity("250", "g", true)).toBe("+250 g");
  expect(quantity("0", "g", true)).toBe("0 g");
});

test("writes a purchase order as a message, without the items set to zero", () => {
  const items = [
    { name: "Tomatoes", base_unit: "g", pack_qty: "5000.000", count: 3, cents: 6000 },
    { name: "Mango pulp", base_unit: "ml", pack_qty: null, count: 750, cents: null },
    { name: "Onion", base_unit: "g", pack_qty: "22680", count: 0, cents: 0 },
  ];
  expect(orderText("Spice Route Kitchen", "Nov 30, 2026", "Green Valley Produce", items)).toBe(
    "Hi Green Valley Produce, here is our order for Spice Route Kitchen (Nov 30, 2026):\n\n- Tomatoes: 3 × 5 kg\n- Mango pulp: 750 ml\n\nEstimated total: $60.00 plus unpriced items\n\nThank you!",
  );
  const loose = orderText("Spice Route Kitchen", "Nov 30, 2026", null, items.slice(1, 2));
  expect(loose).toMatch(/^Hi, here is our order/);
  expect(loose).not.toContain("Estimated total");
});
