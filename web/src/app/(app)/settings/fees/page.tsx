import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { api, me, must } from "@/lib/api";
import { addDays } from "@/lib/time";

import { FeeEditor, type Fee } from "./fee-editor";

export const metadata: Metadata = { title: "Channel fees" };

// The channels most restaurants sell through; any channel seen in the sales is added to them.
const USUAL = ["dine_in", "pickup", "ubereats", "doordash"];

// Owner at night: what each delivery app takes from a sale. It sets how much profit each channel keeps.
export default async function FeesPage() {
  const who = await me();
  if (who.role === "staff") redirect("/not-allowed");
  const client = await api();
  const [fees, report] = await Promise.all([
    client.GET("/v1/channel-fees").then(must),
    client.GET("/v1/reports/profit", { params: { query: { from: addDays(who.today, -30), to: who.today } } }).then(must),
  ]);
  const saved = new Map(fees.map((f) => [f.channel, f]));
  const channels = [...new Set([...USUAL, ...report.channels.map((c) => c.channel), ...saved.keys()])];
  const rows: Fee[] = channels.map((channel) => ({
    channel,
    commission_bps: saved.get(channel)?.commission_bps ?? 0,
    fixed_fee_cents: saved.get(channel)?.fixed_fee_cents ?? 0,
    saved: saved.has(channel),
  }));

  return (
    <div className="rise mx-auto grid max-w-3xl gap-6 [&>*]:min-w-0">
      <div>
        <h1 className="text-2xl font-semibold">Channel fees</h1>
        <p className="max-w-[65ch] text-fg-muted">
          What each channel takes from a sale: a commission on the food total, and a flat fee per order if there is one. Profit by channel uses these to show what you really keep.
        </p>
      </div>
      <p className="max-w-[65ch] rounded-md bg-surface-sunken p-3 text-sm">
        A change also updates past sales from that channel within a minute or two: each is corrected in the books (reversed and booked again at the new fee), never edited. Food cost stays what it was when sold.
      </p>
      <FeeEditor fees={rows} />
    </div>
  );
}
