import type { Metadata } from "next";
import Link from "@/components/link";
import { ArrowRight, Search, UserRound } from "lucide-react";

import { api, me, must } from "@/lib/api";
import { money, moneyWhole } from "@/lib/format";
import { addDays } from "@/lib/time";

import { ago, REPORT_DAYS, who } from "./lib";
import { RepeatCard } from "./repeat-card";

export const metadata: Metadata = { title: "Customers" };

const SORTS = [
  { id: "last_order", label: "Most recent" },
  { id: "orders", label: "Most orders" },
  { id: "spend", label: "Top spenders" },
] as const;
const one = (v: string | string[] | undefined) => (typeof v === "string" ? v : undefined);

// Owner at night: who orders from us again and again, and who has gone quiet. Only customers a
// channel can identify are here (see the card), so this is a floor, not the whole guest list.
export default async function CustomersPage({ searchParams }: PageProps<"/customers">) {
  const params = await searchParams;
  const sort = SORTS.find((s) => s.id === one(params.sort)) ?? SORTS[0];
  const q = one(params.q)?.trim().slice(0, 100) || undefined;
  const { timezone: tz, today } = await me();
  const client = await api();
  const [page, report] = await Promise.all([
    client.GET("/v1/customers", { params: { query: { sort: sort.id, q, cursor: one(params.after), limit: 25 } } }).then(must),
    client
      .GET("/v1/reports/customers", { params: { query: { from: addDays(today, -(REPORT_DAYS - 1)), to: today } } })
      .then(must),
  ]);
  const href = (next: Record<string, string | undefined>) => {
    const query = new URLSearchParams();
    for (const [k, v] of Object.entries({ sort: sort.id === "last_order" ? undefined : sort.id, q, ...next })) if (v) query.set(k, v);
    return `/customers${query.size ? `?${query}` : ""}`;
  };
  const empty = page.items.length === 0 && !q && !params.after && report.customers === 0;

  return (
    <div className="mx-auto grid max-w-6xl gap-6 [&>*]:min-w-0">
      <div>
        <h1 className="text-2xl font-semibold">Customers</h1>
        <p className="max-w-[65ch] text-fg-muted">
          People a channel can recognise. Only a first name, a last initial and the last four phone digits are kept.
        </p>
      </div>

      {empty ? (
        <section className="panel grid justify-items-center gap-2 p-10 text-center">
          <UserRound aria-hidden className="size-6 text-fg-muted" />
          <h2 className="font-semibold">No customers yet</h2>
          <p className="max-w-[55ch] text-fg-muted">
            A customer appears once an order carries a phone number (pickup) or a customer id (DoorDash). Dine-in and Uber Eats
            orders do not say who ordered, so they stay anonymous.
          </p>
        </section>
      ) : (
        <>
          <RepeatCard report={report} days={REPORT_DAYS} />
          <section aria-labelledby="list-title" className="panel overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-4">
              <h2 id="list-title" className="font-semibold">
                All customers
              </h2>
              <div className="flex flex-wrap items-center gap-3">
                <form action="/customers" role="search" className="flex gap-2">
                  {sort.id !== "last_order" && <input type="hidden" name="sort" value={sort.id} />}
                  <label className="sr-only" htmlFor="customer-search">
                    Search by name
                  </label>
                  <input id="customer-search" name="q" type="search" defaultValue={q} placeholder="Search by name" maxLength={100} className="field w-48" />
                  <button type="submit" className="btn-secondary min-h-10 px-3">
                    <Search aria-hidden className="size-4" />
                    <span className="sr-only">Search</span>
                  </button>
                </form>
                <nav aria-label="Sort by" className="flex rounded-md border border-line bg-surface p-0.5">
                  {SORTS.map((s) => (
                    <Link
                      key={s.id}
                      href={href({ sort: s.id === "last_order" ? undefined : s.id })}
                      aria-current={s.id === sort.id ? "page" : undefined}
                      className="flex min-h-8 items-center rounded-sm px-3 text-sm font-medium text-fg-muted transition-colors hover:text-fg aria-[current=page]:bg-surface-sunken aria-[current=page]:text-fg"
                    >
                      {s.label}
                    </Link>
                  ))}
                </nav>
              </div>
            </div>
            {page.items.length === 0 ? (
              <p className="p-8 text-center text-fg-muted">{q ? `Nobody called “${q}”.` : "No more customers."}</p>
            ) : (
              <div className="overflow-x-auto">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Customer</th>
                      <th scope="col" className="num">Orders</th>
                      <th scope="col" className="num">Spent</th>
                      <th scope="col" className="num">Average</th>
                      <th scope="col">Last order</th>
                    </tr>
                  </thead>
                  <tbody>
                    {page.items.map((c) => (
                      <tr key={c.id}>
                        <th scope="row">
                          <Link href={`/customers/${c.id}`} className="link">
                            {who(c)}
                          </Link>
                          {c.name && c.phone_last4 && (
                            <span className="ml-2 font-normal text-fg-muted tabular-nums">
                              <span aria-hidden>···· {c.phone_last4}</span>
                              <span className="sr-only">phone ending {c.phone_last4}</span>
                            </span>
                          )}
                        </th>
                        <td className="num tabular-nums">{c.orders}</td>
                        <td className="num tabular-nums">{moneyWhole(c.spend_cents)}</td>
                        <td className="num tabular-nums text-fg-muted">{money(c.avg_ticket_cents)}</td>
                        <td className="whitespace-nowrap text-fg-muted">
                          <time dateTime={c.last_order_at}>{ago(c.last_order_at, today, tz)}</time>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {(page.next_cursor || params.after) && (
              <p className="flex justify-between border-t border-line px-5 py-3 text-sm">
                {params.after ? (
                  <Link href={href({})} className="font-medium text-accent-text">
                    Back to the first page
                  </Link>
                ) : (
                  <span />
                )}
                {page.next_cursor && (
                  <Link href={href({ after: page.next_cursor })} className="inline-flex items-center gap-1 font-medium text-accent-text">
                    Next
                    <ArrowRight aria-hidden className="size-3.5" />
                  </Link>
                )}
              </p>
            )}
          </section>
        </>
      )}
    </div>
  );
}
