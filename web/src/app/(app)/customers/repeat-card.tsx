import type { Schemas } from "@/lib/api";
import { percent } from "@/lib/format";

type Report = Schemas["CustomerReport"];

const week = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
const weekOf = (start: string | undefined) => (start ? week.format(new Date(`${start}T00:00Z`)) : "");

/** Repeat rate and new vs returning customers per week. Also says how many orders a channel let
 * us recognise: a rate read off 15% of the orders is a hint, not a fact, and the card shows which. */
export function RepeatCard({ report, days }: { report: Report; days: number }) {
  const top = Math.max(...report.weeks.map((w) => w.new_customers + w.returning_customers), 1);
  return (
    <section aria-labelledby="repeat" className="panel grid gap-6 p-6 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:gap-8">
      <div className="grid content-start gap-2">
        <h2 id="repeat" className="eyebrow">
          Customers who came back
        </h2>
        <p className="text-5xl font-semibold tracking-tighter">
          {report.repeat_rate === null ? "–" : `${Math.round(report.repeat_rate * 100)}%`}
        </p>
        <p className="text-fg-muted">
          {report.customers === 0
            ? `No known customers ordered in the last ${days} days.`
            : `${report.repeat_customers} of ${report.customers} known customers ordered two or more times in the last ${days} days.`}
        </p>
        <p className="text-sm text-fg-muted">
          We can tell who ordered on {report.identified_orders} of {report.orders} orders (
          {percent(report.identified_orders, report.orders)}). Pickup orders with a phone number and DoorDash orders are
          recognised; dine-in and Uber Eats are not.
        </p>
      </div>
      <div className="grid content-start gap-3">
        <ul aria-label="Legend" className="flex flex-wrap gap-x-5 gap-y-1 text-sm text-fg-muted">
          <li className="flex items-center gap-2">
            <span aria-hidden className="size-3 rounded-sm bg-fg" />
            Returning
          </li>
          <li className="flex items-center gap-2">
            <span aria-hidden className="size-3 rounded-sm bg-line-strong" />
            New
          </li>
        </ul>
        <ol aria-label="Known customers per week" className="flex h-40 items-end gap-[3px] sm:gap-1.5">
          {report.weeks.map((w) => {
            const total = w.new_customers + w.returning_customers;
            return (
              <li key={w.week_start} className="flex h-full min-w-0 flex-1 flex-col justify-end">
                <div
                  className="mx-auto flex min-h-px w-full max-w-9 flex-col gap-px overflow-hidden rounded-sm"
                  style={{ height: `${(total / top) * 100}%` }}
                >
                  <div className="bg-line-strong" style={{ flexGrow: w.new_customers, flexBasis: 0 }} />
                  <div className="bg-fg" style={{ flexGrow: w.returning_customers, flexBasis: 0 }} />
                </div>
                <span className="sr-only">
                  Week of {weekOf(w.week_start)}: {w.new_customers} new, {w.returning_customers} returning
                </span>
              </li>
            );
          })}
        </ol>
        <p aria-hidden className="flex justify-between text-xs text-fg-muted">
          <span>{weekOf(report.weeks[0]?.week_start)}</span>
          <span>Week starting</span>
          <span>{weekOf(report.weeks.at(-1)?.week_start)}</span>
        </p>
      </div>
    </section>
  );
}
