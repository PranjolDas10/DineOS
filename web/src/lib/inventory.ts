// Where an ingredient lives in the kitchen. The ids are the API's; Android Count groups by them.
export const AREAS = [
  { id: "walk_in", label: "Walk-in" },
  { id: "freezer", label: "Freezer" },
  { id: "dry", label: "Dry store" },
  { id: "bar", label: "Bar" },
  { id: "other", label: "Other" },
] as const;

export type Area = (typeof AREAS)[number]["id"];

export const areaLabel = (id: string) => AREAS.find((a) => a.id === id)?.label ?? id;

/** Price of 1 kg / 1 L / 1 each, in cents, from a pack price: the figure suppliers compare. */
export function perUnit(packCents: number, packQty: number, baseUnit: string) {
  const per = baseUnit === "each" ? 1 : 1000;
  return { cents: Math.round((packCents / packQty) * per), label: baseUnit === "g" ? "kg" : baseUnit === "ml" ? "L" : "each" };
}

/** What a failed save means for the person, from the API's status and problem body.
 * `conflict` = 412: someone saved first, so the only fix is to reload. */
export type SaveError = { message: string; conflict?: true };

export function saveError(status: number, error: unknown, what: string): SaveError | null {
  if (status < 300) return null;
  if (status === 403) return { message: `Only an owner or manager can change ${what}.` };
  if (status === 412) {
    return { message: `Someone changed this ${what.replace(/s$/, "")} after you opened it. Reload to see their version, then make your change again.`, conflict: true };
  }
  const detail = (error as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === "string") return { message: detail };
  if (Array.isArray(detail) && typeof detail[0]?.msg === "string") return { message: detail[0].msg.replace(/^Value error, /, "") };
  return { message: `The server didn't save this. Try again.` };
}
