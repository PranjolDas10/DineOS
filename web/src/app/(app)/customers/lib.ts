import type { Schemas } from "@/lib/api";
import { addDays, zoned } from "@/lib/time";

type Person = Pick<Schemas["CustomerOut"], "name" | "phone_last4">;

/** What to call someone: the name the channel gave, else the phone's last digits. */
export const who = (c: Person) => c.name ?? (c.phone_last4 ? `Phone ending ${c.phone_last4}` : "Unnamed customer");

/** "Today", "Yesterday", "5 days ago", "3 weeks ago", by restaurant-local days. */
export function ago(iso: string, today: string, tz: string): string {
  let n = 0;
  for (let d = zoned(iso, tz).day; d < today && n < 4000; d = addDays(d, 1)) n++;
  if (n === 0) return "Today";
  if (n === 1) return "Yesterday";
  if (n < 14) return `${n} days ago`;
  if (n < 60) return `${Math.floor(n / 7)} weeks ago`;
  return `${Math.floor(n / 30)} months ago`;
}

/** The window the repeat rate is read over: long enough that a regular has time to come back. */
export const REPORT_DAYS = 90;
