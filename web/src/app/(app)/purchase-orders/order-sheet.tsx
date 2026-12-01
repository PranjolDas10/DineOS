"use client";

import { useState, useSyncExternalStore } from "react";
import { Check, Copy, RotateCcw, Share2, X } from "lucide-react";

import type { Schemas } from "@/lib/api";
import { money, quantity } from "@/lib/format";
import { orderText, type OrderItem } from "@/lib/purchase-order";

type Order = Schemas["SupplierOrderOut"];

const suggested = (order: Order) =>
  Object.fromEntries(order.lines.map((l) => [l.ingredient_id, String(l.packs ?? Number(l.order_qty))]));
const noop = () => () => {};

// Owner at night with the laptop, or on the floor with the phone: check the suggestion, change
// what they know better (a delivery due tomorrow, a slow week), drop what they don't need, then
// send it the way this supplier takes orders. Nothing is saved; the message is the order.
export function OrderSheet({ order, restaurant, date }: { order: Order; restaurant: string; date: string }) {
  const [counts, setCounts] = useState(() => suggested(order));
  const [dropped, setDropped] = useState<string[]>([]);
  const [copied, setCopied] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);
  const canShare = useSyncExternalStore(noop, () => "share" in navigator, () => false);

  const lines = order.lines.filter((l) => !dropped.includes(l.ingredient_id));
  const items: (OrderItem & { id: string })[] = lines.map((l) => {
    const typed = Math.max(Number(counts[l.ingredient_id]) || 0, 0);
    const count = l.pack_qty === null ? typed : Math.round(typed); // whole packs
    const cents = l.pack_price_cents === null ? null : count * l.pack_price_cents;
    return { id: l.ingredient_id, name: l.name, base_unit: l.base_unit, pack_qty: l.pack_qty, count, cents };
  });
  const text = orderText(restaurant, date, order.supplier_name, items);
  const total = items.reduce((sum, i) => sum + (i.cents ?? 0), 0);
  const unpriced = items.some((i) => i.count > 0 && i.cents === null);
  const empty = items.every((i) => i.count === 0);
  const edited = dropped.length > 0 || items.some((i) => counts[i.id] !== suggested(order)[i.id]);
  const title = order.supplier_name ?? "No supplier set";
  const headingId = `order-${order.supplier_id ?? "none"}`;

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      setCopyFailed(true); // no clipboard (insecure page, permission denied): the message above can be selected
      return;
    }
    setCopyFailed(false);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }

  return (
    <section aria-labelledby={headingId} className="panel overflow-hidden">
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-line px-5 py-4">
        <div>
          <h2 id={headingId} className="font-semibold">
            {title}
          </h2>
          <p className="text-sm text-fg-muted">
            {order.supplier_id === null
              ? "Pick a default supplier for these ingredients to group them."
              : order.phone ?? "No phone number saved."}
          </p>
        </div>
        <p className="text-right">
          <span className="block text-xl font-semibold tabular-nums">{money(total)}</span>
          <span className="text-sm text-fg-muted">{unpriced ? "plus items with no price yet" : "at the last price paid"}</span>
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className="data-table">
          <thead>
            <tr>
              <th scope="col">Ingredient</th>
              <th scope="col">Order</th>
              <th scope="col">
                <span className="sr-only">Drop</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {lines.map((l, n) => {
              const inputId = `qty-${l.ingredient_id}`;
              return (
                <tr key={l.ingredient_id}>
                  <th scope="row">
                    <label htmlFor={inputId}>{l.name}</label>
                    <span className="block text-sm font-normal text-fg-muted">
                      {quantity(l.on_hand, l.base_unit)} on hand, par {quantity(l.par_level, l.base_unit)}
                    </span>
                  </th>
                  <td>
                    <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <input
                        id={inputId}
                        type="number"
                        min={0}
                        step={l.pack_qty === null ? "any" : 1}
                        inputMode={l.pack_qty === null ? "decimal" : "numeric"}
                        className="field w-24 tabular-nums"
                        value={counts[l.ingredient_id]}
                        onChange={(e) => setCounts({ ...counts, [l.ingredient_id]: e.target.value })}
                        aria-describedby={`${inputId}-unit`}
                      />
                      <span id={`${inputId}-unit`} className="text-sm text-fg-muted">
                        {l.pack_qty === null
                          ? l.base_unit
                          : `× ${quantity(l.pack_qty, l.base_unit)}${items[n].count > 0 ? ` = ${quantity(items[n].count * Number(l.pack_qty), l.base_unit)}` : ""}`}
                      </span>
                    </span>
                  </td>
                  <td>
                    <button
                      type="button"
                      className="btn-secondary"
                      aria-label={`Drop ${l.name} from this order`}
                      onClick={() => setDropped([...dropped, l.ingredient_id])}
                    >
                      <X aria-hidden className="size-4" />
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="grid gap-3 border-t border-line px-5 py-4">
        <h3 className="eyebrow">Message</h3>
        <pre className="rounded-md bg-surface-sunken p-3 font-sans text-sm whitespace-pre-wrap" aria-label={`Order message for ${title}`}>
          {empty ? "Nothing to order." : text}
        </pre>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="btn-primary" onClick={copy} disabled={empty}>
            {copied ? <Check aria-hidden className="size-4" /> : <Copy aria-hidden className="size-4" />}
            Copy as text
          </button>
          {canShare && (
            <button type="button" className="btn-secondary" disabled={empty} onClick={() => navigator.share({ title: `Order for ${title}`, text }).catch(() => {})}>
              <Share2 aria-hidden className="size-4" />
              Share
            </button>
          )}
          {edited && (
            <button
              type="button"
              className="btn-secondary"
              onClick={() => {
                setCounts(suggested(order));
                setDropped([]);
              }}
            >
              <RotateCcw aria-hidden className="size-4" />
              Back to suggested
            </button>
          )}
          <span role="status" className="text-sm text-ok">
            {copied && "Copied. Paste it into WhatsApp, a text or an email."}
          </span>
          {copyFailed && (
            <span role="alert" className="text-sm text-danger">
              Could not copy. Select the message above and copy it by hand.
            </span>
          )}
        </div>
      </div>
    </section>
  );
}
