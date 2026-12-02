import type { Metadata } from "next";
import Link from "@/components/link";
import { notFound } from "next/navigation";
import { Ban, ChevronLeft } from "lucide-react";

import { api, me, must } from "@/lib/api";
import { amount, channelName, money, moneyWhole, percent } from "@/lib/format";
import { zoned } from "@/lib/time";

import { ago, who } from "../lib";

export const metadata: Metadata = { title: "Customer" };

// Owner at night: one regular, opened from the list. What do they order, where, how often, and
// what is a visit worth? Totals leave out cancelled orders; the history shows them, marked.
export default async function CustomerPage({ params }: PageProps<"/customers/[id]">) {
  const { id } = await params;
  const { timezone: tz, today } = await me();
  const result = await (await api()).GET("/v1/customers/{customer_id}", { params: { path: { customer_id: id } } });
  if ([404, 422].includes(result.response.status)) notFound(); // unknown id, or not an id at all
  const c = must(result);
  const stamp = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: tz });
  const day = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: tz });
  const top = Math.max(...c.channels.map((ch) => ch.spend_cents), 1);

  const facts = [
    { label: "Orders", value: String(c.orders) },
    { label: "Spent", value: moneyWhole(c.spend_cents) },
    { label: "Average order", value: c.orders ? money(c.avg_ticket_cents) : "–" },
    { label: "First order", value: c.first_order_at ? day.format(new Date(c.first_order_at)) : "–" },
    { label: "Last order", value: c.last_order_at ? ago(c.last_order_at, today, tz) : "–" },
  ];

  return (
    <div className="mx-auto grid max-w-6xl gap-6 [&>*]:min-w-0">
      <div className="grid gap-2">
        <Link href="/customers" className="inline-flex min-h-8 w-fit items-center gap-1 rounded-sm text-sm font-medium text-fg-muted transition-colors hover:text-fg">
          <ChevronLeft aria-hidden className="size-4" />
          Customers
        </Link>
        <h1 className="text-2xl font-semibold">{who(c)}</h1>
        <p className="max-w-[65ch] text-fg-muted">
          {c.phone_last4 && (
            <>
              Phone ending {c.phone_last4}.{" "}
            </>
          )}
          {c.orders === 0 ? "Every order from this customer was cancelled." : "Cancelled orders are left out of the totals."}
        </p>
      </div>

      <dl className="grid grid-cols-2 gap-4 lg:grid-cols-5">
        {facts.map((f) => (
          <div key={f.label} className="panel grid gap-1 p-5">
            <dt className="eyebrow">{f.label}</dt>
            <dd className="text-2xl font-semibold tracking-tight tabular-nums">{f.value}</dd>
          </div>
        ))}
      </dl>

      <div className="grid items-start gap-6 lg:grid-cols-2">
        <section aria-labelledby="dishes" className="panel overflow-hidden">
          <div className="border-b border-line px-5 py-4">
            <h2 id="dishes" className="font-semibold">
              What they order
            </h2>
            <p className="text-sm text-fg-muted">Top five dishes by quantity.</p>
          </div>
          {c.top_dishes.length === 0 ? (
            <p className="p-8 text-center text-fg-muted">Nothing counted yet.</p>
          ) : (
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Dish</th>
                  <th scope="col" className="num">Ordered</th>
                  <th scope="col" className="num">Sales</th>
                </tr>
              </thead>
              <tbody>
                {c.top_dishes.map((d) => (
                  <tr key={d.name}>
                    <th scope="row">{d.name}</th>
                    <td className="num tabular-nums">{amount(Number(d.quantity))}</td>
                    <td className="num tabular-nums text-fg-muted">{money(d.sales_cents)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        <section aria-labelledby="channels" className="panel overflow-hidden">
          <div className="border-b border-line px-5 py-4">
            <h2 id="channels" className="font-semibold">
              Where they order
            </h2>
            <p className="text-sm text-fg-muted">Spend by channel.</p>
          </div>
          {c.channels.length === 0 ? (
            <p className="p-8 text-center text-fg-muted">Nothing counted yet.</p>
          ) : (
            <ul className="grid gap-4 p-5">
              {c.channels.map((ch) => (
                <li key={ch.channel} className="grid gap-1.5">
                  <p className="flex flex-wrap items-baseline justify-between gap-x-4">
                    <span className="font-medium">{channelName(ch.channel)}</span>
                    <span className="text-sm text-fg-muted tabular-nums">
                      {ch.orders} {ch.orders === 1 ? "order" : "orders"}, {moneyWhole(ch.spend_cents)} ({percent(ch.spend_cents, c.spend_cents)})
                    </span>
                  </p>
                  <div aria-hidden className="h-2 overflow-hidden rounded-full bg-surface-sunken">
                    <div className="h-full rounded-full bg-fg" style={{ width: `${(ch.spend_cents / top) * 100}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <section aria-labelledby="history" className="panel overflow-hidden">
        <div className="border-b border-line px-5 py-4">
          <h2 id="history" className="font-semibold">
            Orders
          </h2>
          <p className="text-sm text-fg-muted">Newest first{c.recent_orders.length >= 50 && ", the latest 50"}.</p>
        </div>
        <div className="overflow-x-auto">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">When</th>
                <th scope="col">Channel</th>
                <th scope="col">Status</th>
                <th scope="col" className="num">Total</th>
              </tr>
            </thead>
            <tbody>
              {c.recent_orders.map((o) => {
                const cancelled = o.status === "cancelled";
                return (
                  <tr key={o.id}>
                    <td className="whitespace-nowrap">
                      <Link href={`/orders?day=${zoned(o.placed_at, tz).day}&order=${o.id}`} className="link">
                        {stamp.format(new Date(o.placed_at))}
                      </Link>
                    </td>
                    <td>{channelName(o.channel)}</td>
                    <td>
                      {cancelled ? (
                        <span className="badge inline-flex items-center gap-1 bg-danger-bg text-danger">
                          <Ban aria-hidden className="size-3" />
                          Cancelled
                        </span>
                      ) : (
                        <span className="text-fg-muted">Completed</span>
                      )}
                    </td>
                    <td className={`num tabular-nums ${cancelled ? "text-fg-muted line-through" : ""}`}>{money(o.total_cents)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
