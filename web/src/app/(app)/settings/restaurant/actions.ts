"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";
import { saveError, type SaveError } from "@/lib/inventory";

export type RestaurantResult = { saved: true } | SaveError | null;

export async function saveRestaurant(_: RestaurantResult, form: FormData): Promise<RestaurantResult> {
  const { error, response } = await (await api()).PATCH("/v1/restaurant", {
    params: { header: { "if-match": `"${String(form.get("version") ?? "")}"` } },
    body: {
      name: String(form.get("name") ?? ""),
      timezone: String(form.get("timezone") ?? ""),
      currency: String(form.get("currency") ?? ""),
    },
  });
  if (response.status === 403) return { message: "Only an owner can change the restaurant's settings." };
  const failed = saveError(response.status, error, "settings");
  if (failed) return failed;
  // The name is in the sidebar and the switcher; the zone moves "today" on every page.
  revalidatePath("/", "layout");
  return { saved: true };
}
