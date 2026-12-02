import type { Metadata } from "next";
import Link from "@/components/link";
import { Truck } from "lucide-react";

import { api, me, must } from "@/lib/api";
import { money } from "@/lib/format";
import { OrderSheet } from "./order-sheet";

export const metadata: Metadata = { title: "Purchase orders" };

export default async function PurchaseOrdersPage() {
  const [{ restaurant, timezone }, orders] = await Promise.all([me(), (await api()).GET("/v1/stock/suggested-orders").then(must)]);
  const date = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: timezone }).format(new Date());
  const total = orders.reduce((sum, o) => sum + o.cost_cents, 0);

  return (
    <div className="mx-auto grid max-w-6xl gap-6 [&>*]:min-w-0">
      <div>
        <h1 className="text-2xl font-semibold">Purchase orders</h1>
        <p className="max-w-[65ch] text-fg-muted">
          {orders.length === 0
            ? "What to order to bring stock back to par, per supplier."
            : `${orders.length} ${orders.length === 1 ? "supplier" : "suppliers"}, about ${money(total)}. Each order tops low and out items back up to par in whole packs.`}{" "}
          Change any amount, then copy the message to the supplier.
        </p>
      </div>
      {orders.length === 0 ? (
        <section className="panel grid justify-items-center gap-2 p-10 text-center">
          <Truck aria-hidden className="size-6 text-fg-muted" />
          <h2 className="font-semibold">Nothing to order</h2>
          <p className="max-w-[45ch] text-fg-muted">
            Nothing is below its reorder point. Ingredients show up here once they have a par, a reorder point and a count on{" "}
            <Link href="/stock" className="link">
              Stock
            </Link>
            .
          </p>
        </section>
      ) : (
        orders.map((o) => <OrderSheet key={o.supplier_id ?? "none"} order={o} restaurant={restaurant} date={date} />)
      )}
    </div>
  );
}
