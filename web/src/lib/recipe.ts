import { toBase } from "./units";

export type Base = "g" | "ml" | "each";

// What a person can type an amount in, by what the thing is stored in. Factors live in units.ts.
export const UNIT_CHOICES: Record<Base, string[]> = {
  g: ["g", "kg", "oz", "lb"],
  ml: ["ml", "L", "fl oz", "qt", "gal"],
  each: ["each"],
};

/** The amount typed, in the stored base unit; null while it isn't a positive number. Four
 * decimals, not the receipt screen's one: 0.25 each or 0.04 g of saffron must survive. */
export function typedToBase(text: string, unit: string, base: Base): number | null {
  const n = Number(text.replace(",", "."));
  return text.trim() === "" || !Number.isFinite(n) ? null : toBase(n, unit, base, 4);
}

/** A stored amount in the unit a person would say it in: 1500 g -> 1.5 kg, 250 g -> 250 g.
 * Only whole grams (or ml) move to kg (L), so opening and saving a recipe never nudges a quantity. */
export function friendly(qty: number, base: Base): { text: string; unit: string } {
  const big = base !== "each" && qty >= 1000 && Number.isInteger(qty);
  return { text: String(big ? qty / 1000 : qty), unit: big ? (base === "g" ? "kg" : "L") : base };
}

/** "= 453.6 g" under an amount typed in another unit; null when it is already the base unit. */
export function conversionHint(text: string, unit: string, base: Base): string | null {
  if (unit === base) return null;
  const qty = typedToBase(text, unit, base);
  return qty === null ? null : `= ${Math.round(qty * 10) / 10} ${base}`; // shown to 0.1; stored to 0.0001
}
