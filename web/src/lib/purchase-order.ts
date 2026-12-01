import { amount, money, quantity } from "./format";

/** `count` is whole packs when the pack size is known, else the amount in the base unit.
 * `cents` is the line's price (null = no price known). */
export type OrderItem = { name: string; base_unit: string; pack_qty: string | null; count: number; cents: number | null };

/** One item as a supplier reads it: "3 × 5 kg" for packs, "750 g" for a loose amount. */
const itemAmount = (i: OrderItem) =>
  i.pack_qty === null ? quantity(i.count, i.base_unit) : `${amount(i.count)} × ${quantity(i.pack_qty, i.base_unit)}`;

/** The order as a plain-text message (WhatsApp, SMS, email). Items at zero are left out. The
 * total covers only items with a known price, and says so when others have none. */
export function orderText(restaurant: string, date: string, supplier: string | null, items: OrderItem[]): string {
  const kept = items.filter((i) => i.count > 0);
  const total = kept.reduce((sum, i) => sum + (i.cents ?? 0), 0);
  const unpriced = kept.some((i) => i.cents === null);
  return [
    `Hi${supplier ? ` ${supplier}` : ""}, here is our order for ${restaurant} (${date}):`,
    "",
    ...kept.map((i) => `- ${i.name}: ${itemAmount(i)}`),
    "",
    ...(total > 0 ? [`Estimated total: ${money(total)}${unpriced ? " plus unpriced items" : ""}`, ""] : []),
    "Thank you!",
  ].join("\n");
}
