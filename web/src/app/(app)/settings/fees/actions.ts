"use server";

import { revalidatePath } from "next/cache";

import { api } from "@/lib/api";
import { saveError, type SaveError } from "@/lib/inventory";

/** Set what a channel charges per order: a share of the food total plus a flat fee. Applies to
 * sales recorded from now on; earlier sales keep the fee they were booked with. */
export async function saveFee(channel: string, commissionBps: number, fixedFeeCents: number): Promise<SaveError | null> {
  const { error, response } = await (await api()).PUT("/v1/channel-fees/{channel}", {
    params: { path: { channel } },
    body: { commission_bps: commissionBps, fixed_fee_cents: fixedFeeCents },
  });
  const failed = saveError(response.status, error, "fees");
  if (!failed) revalidatePath("/settings/fees");
  return failed;
}
