"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";

/** Hides the setup list for the whole restaurant (stored once; progress itself is never stored). */
export async function dismissFirstRun() {
  await (await api()).POST("/v1/onboarding/dismiss");
  revalidatePath("/");
}
