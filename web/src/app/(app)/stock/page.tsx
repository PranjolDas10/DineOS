import type { Metadata } from "next";
import Link from "@/components/link";
import { ArrowRight, CircleCheck, CircleHelp, CircleX, ImageOff, Package, TriangleAlert, X } from "lucide-react";

import { api, me, must, type Schemas } from "@/lib/api";
import { money, quantity } from "@/lib/format";

export const metadata: Metadata = { title: "Stock" };

type Level = Schemas["StockLevelOut"];
type Movement = Schemas["MovementOut"];

const FILTERS = [
  { id: "all", label: "All", keep: () => true },
  { id: "short", label: "Low and out", keep: (l: Level) => l.status === "low" || l.status === "out" },
  { id: "untracked", label: "Not tracked", keep: (l: Level) => l.status === "untracked" },
] as const;

// Icon and words on every status: color alone never says "low".
const STATUS = {
  ok: { label: "OK", icon: CircleCheck, tone: "text-ok", bar: "bg-ok" },
  low: { label: "Low", icon: TriangleAlert, tone: "text-warn", bar: "bg-warn" },
  out: { label: "Out", icon: CircleX, tone: "text-danger", bar: "bg-danger" },
  untracked: { label: "Not tracked", icon: CircleHelp, tone: "text-fg-muted", bar: "bg-fg-muted" },
} as const;

const KINDS: Record<Movement["kind"], string> = {
  count_adjust: "Count",
  receipt: "Delivery",
  sale_usage: "Used by sales",
  waste: "Waste",
  transfer: "Transfer",
};

const REASONS: Record<Schemas["WasteOut"]["reason"], string> = {
  spoiled: "Spoiled",
  dropped: "Dropped",
  overcooked: "Overcooked",
  expired: "Expired",
  other: "Other",
};

const PAGE = 20;
const one = (v: string | string[] | undefined) => (typeof v === "string" ? v : undefined);

// Owner on the floor and at night: what is short, what was counted, what was thrown away.
// Counting and waste entry happen on the phone (Count tab); this page is the read side.
export default async function StockPage({ searchParams }: PageProps<"/stock">) {
  const params = await searchParams;
  const filter = FILTERS.find((f) => f.id === one(params.show)) ?? FILTERS[0];
  const { timezone: tz, role } = await me();
  const stamp = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone: tz });

  const client = await api();
  const levels = await client.GET("/v1/stock").then(must);
  const picked = levels.find((l) => l.ingredient_id === one(params.ingredient));
  const [history, waste] = await Promise.all([
    picked
      ? client
          .GET("/v1/stock/movements", { params: { query: { ingredient_id: picked.ingredient_id, limit: PAGE, cursor: one(params.h) } } })
          .then(must)
      : undefined,
    client.GET("/v1/waste", { params: { query: { limit: PAGE, cursor: one(params.w) } } }).then(must),
  ]);

  const shown = levels.filter(filter.keep);
  const count = (id: Level["status"]) => levels.filter((l) => l.status === id).length;
  const short = count("low") + count("out");
  // Every link keeps the other panels' place, so paging waste doesn't close the history.
  const href = (next: Record<string, string | undefined>, hash = "") => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries({ show: filter.id === "all" ? undefined : filter.id, ingredient: picked?.ingredient_id, h: one(params.h), w: one(params.w), ...next })) {
      if (v) q.set(k, v);
    }
    return `/stock${q.size ? `?${q}` : ""}${hash}`;
  };
  // Cost is money: the API lets staff read the log, the page keeps the figures for owners.
  const seesMoney = role !== "staff";
  const wasteCents = waste.items.reduce((sum, w) => sum + (w.cost_cents ?? 0), 0);

  return (
    <div className="mx-auto grid max-w-6xl gap-6 [&>*]:min-w-0">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Stock</h1>
          <p className="max-w-[65ch] text-fg-muted">
            {levels.length === 0
              ? "On hand against par, from counts and deliveries."
              : short === 0
                ? "Nothing is low or out."
                : `${short} ${short === 1 ? "ingredient is" : "ingredients are"} low or out.`}{" "}
            Count and log waste on the phone.
            {seesMoney && (
              <>
                {" "}
                <Link href="/purchase-orders" className="link">
                  See what to order
                </Link>
                .
              </>
            )}
          </p>
        </div>
        <nav aria-label="Show" className="flex rounded-md border border-line bg-surface p-0.5">
          {FILTERS.map((f) => (
            <Link
              key={f.id}
              href={href({ show: f.id === "all" ? undefined : f.id })}
              aria-current={f.id === filter.id ? "page" : undefined}
              className="flex min-h-8 items-center rounded-sm px-3 text-sm font-medium text-fg-muted transition-colors hover:text-fg aria-[current=page]:bg-surface-sunken aria-[current=page]:text-fg"
            >
              {f.label}
            </Link>
          ))}
        </nav>
      </div>

      {levels.length === 0 ? (
        <section className="panel grid justify-items-center gap-2 p-10 text-center">
          <Package aria-hidden className="size-6 text-fg-muted" />
          <h2 className="font-semibold">No ingredients yet</h2>
          <p className="max-w-[45ch] text-fg-muted">
            Ingredients appear here once a receipt is checked or a recipe uses them, with what is on hand after each count.
          </p>
          <Link href="/ingredients/new" className="btn-primary mt-2">
            Add an ingredient
          </Link>
        </section>
      ) : (
        <section aria-labelledby="on-hand" className="panel overflow-hidden">
          <h2 id="on-hand" className="sr-only">
            On hand
          </h2>
          {shown.length === 0 ? (
            <p className="p-8 text-center text-fg-muted">Nothing here. {filter.id === "short" ? "Everything counted is at or above its reorder point." : "Every ingredient has been counted."}</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Ingredient</th>
                    <th scope="col" className="num">On hand</th>
                    <th scope="col" className="num">Par</th>
                    <th scope="col">Status</th>
                    <th scope="col">Counted</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((l) => {
                    const open = l.ingredient_id === picked?.ingredient_id;
                    return (
                      <tr key={l.ingredient_id} className={open ? "bg-surface-sunken" : undefined}>
                        <th scope="row">
                          <Link
                            href={open ? href({ ingredient: undefined, h: undefined }) : href({ ingredient: l.ingredient_id, h: undefined }, "#history")}
                            aria-current={open ? "true" : undefined}
                            className="link inline-flex items-center gap-1.5"
                          >
                            {l.name}
                            <span className="sr-only">{open ? ", close history" : ", show history"}</span>
                          </Link>
                        </th>
                        <td className="num">{l.on_hand === null ? "–" : quantity(l.on_hand, l.base_unit)}</td>
                        <td className="num text-fg-muted">{l.par_level === null ? "–" : quantity(l.par_level, l.base_unit)}</td>
                        <td>
                          <LevelStatus level={l} />
                        </td>
                        <td className="whitespace-nowrap text-fg-muted">{l.counted_at ? stamp.format(new Date(l.counted_at)) : "Never"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {picked && history && (
        <section id="history" aria-labelledby="history-title" className="panel overflow-hidden scroll-mt-6">
          <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
            <div>
              <h2 id="history-title" className="font-semibold">
                {picked.name} history
              </h2>
              <p className="text-sm text-fg-muted">Newest first: counts, deliveries and what sales used.</p>
            </div>
            <Link href={href({ ingredient: undefined, h: undefined })} className="btn-secondary min-h-9 text-sm">
              <X aria-hidden className="size-4" />
              Close
            </Link>
          </div>
          {history.items.length === 0 ? (
            <p className="p-8 text-center text-fg-muted">Nothing recorded yet. The first count or delivery shows up here.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">When</th>
                    <th scope="col">What</th>
                    <th scope="col" className="num">Change</th>
                    <th scope="col" className="num">Counted</th>
                    <th scope="col">Note</th>
                  </tr>
                </thead>
                <tbody>
                  {history.items.map((m) => (
                    <tr key={m.id}>
                      <td className="whitespace-nowrap text-fg-muted">{stamp.format(new Date(m.occurred_at))}</td>
                      <th scope="row">{KINDS[m.kind]}</th>
                      <td className="num">{quantity(m.delta, picked.base_unit, true)}</td>
                      <td className="num">{m.counted_qty === null ? "–" : quantity(m.counted_qty, picked.base_unit)}</td>
                      <td className="text-fg-muted">{m.note ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {history.next_cursor && (
            <p className="border-t border-line px-5 py-3 text-sm">
              <Link href={href({ h: history.next_cursor }, "#history")} className="inline-flex items-center gap-1 font-medium text-accent-text">
                Older
                <ArrowRight aria-hidden className="size-3.5" />
              </Link>
            </p>
          )}
        </section>
      )}

      <section id="waste" aria-labelledby="waste-title" className="panel overflow-hidden scroll-mt-6">
        <div className="border-b border-line px-5 py-4">
          <h2 id="waste-title" className="font-semibold">
            Waste log
          </h2>
          <p className="text-sm text-fg-muted">
            {waste.items.length === 0
              ? "Food thrown away, with the reason and a photo."
              : seesMoney
                ? `${money(wasteCents)} across the ${waste.items.length} shown, at the price when it was thrown away.`
                : "Newest first."}
          </p>
        </div>
        {waste.items.length === 0 ? (
          <p className="p-8 text-center text-fg-muted">No waste logged. Log it from the Count tab on the phone, so the cost reaches the books.</p>
        ) : (
          <ul className="divide-y divide-line">
            {waste.items.map((w) => (
              <li key={w.id} className="flex gap-4 px-5 py-4">
                {w.photo_url ? (
                  <a href={w.photo_url} target="_blank" rel="noreferrer" className="shrink-0">
                    {/* eslint-disable-next-line @next/next/no-img-element -- short-lived presigned URL, not optimizable */}
                    <img src={w.photo_url} alt={`Photo of ${w.ingredient_name} that was thrown away`} className="size-14 rounded-md border border-line object-cover" />
                  </a>
                ) : (
                  <span className="grid size-14 shrink-0 place-items-center rounded-md bg-surface-sunken text-fg-muted">
                    <ImageOff aria-hidden className="size-4" />
                    <span className="sr-only">No photo</span>
                  </span>
                )}
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-baseline gap-x-2">
                    <span className="font-medium">{w.ingredient_name}</span>
                    <span className="text-fg-muted">{quantity(w.quantity, w.base_unit)}</span>
                    <span className="badge bg-surface-sunken text-fg-muted">{REASONS[w.reason]}</span>
                  </p>
                  {w.note && <p className="text-sm text-fg-muted">{w.note}</p>}
                  <p className="text-sm text-fg-muted">
                    <time dateTime={w.occurred_at}>{stamp.format(new Date(w.occurred_at))}</time>
                  </p>
                </div>
                {seesMoney && (
                  <p className="shrink-0 text-right font-medium">
                    {w.cost_cents === null ? <span className="text-sm font-normal text-fg-muted">No price yet</span> : money(w.cost_cents)}
                  </p>
                )}
              </li>
            ))}
          </ul>
        )}
        {(waste.next_cursor || params.w) && (
          <p className="flex gap-4 border-t border-line px-5 py-3 text-sm">
            {params.w && (
              <Link href={href({ w: undefined }, "#waste")} className="font-medium text-accent-text">
                Newest
              </Link>
            )}
            {waste.next_cursor && (
              <Link href={href({ w: waste.next_cursor }, "#waste")} className="inline-flex items-center gap-1 font-medium text-accent-text">
                Older
                <ArrowRight aria-hidden className="size-3.5" />
              </Link>
            )}
          </p>
        )}
      </section>
    </div>
  );
}

/** Status in words and an icon, plus a meter against par when there is one. */
function LevelStatus({ level }: { level: Level }) {
  const s = STATUS[level.status];
  const par = Number(level.par_level);
  const pct = level.on_hand !== null && par > 0 ? Math.max(0, Math.min(Number(level.on_hand) / par, 1)) * 100 : null;
  return (
    <span className={`inline-flex items-center gap-2 font-medium ${s.tone}`}>
      {pct !== null && (
        <span aria-hidden className="hidden h-1.5 w-20 rounded-full bg-surface-sunken sm:block">
          <span className={`block h-full rounded-full ${s.bar}`} style={{ width: `${pct}%` }} />
        </span>
      )}
      <s.icon aria-hidden className="size-4" />
      {s.label}
    </span>
  );
}
