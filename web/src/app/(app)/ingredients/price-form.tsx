"use client";

import { useState, useTransition } from "react";
import { useRouter } from "next/navigation";
import { CircleAlert } from "lucide-react";

import type { Schemas } from "@/lib/api";
import { money, parseDollars } from "@/lib/format";
import { perUnit, type SaveError } from "@/lib/inventory";
import { typedToBase, UNIT_CHOICES } from "@/lib/recipe";
import { uuidv7 } from "@/lib/uuid";

import { addPrice } from "./actions";

/** "I paid $24 for a 10 kg bag." The cost of every dish using this ingredient follows it. */
export function PriceForm({ ingredient, suppliers }: { ingredient: Schemas["IngredientOut"]; suppliers: Schemas["SupplierOut"][] }) {
  const router = useRouter();
  const base = ingredient.base_unit;
  const [id, setId] = useState(uuidv7);
  const [qty, setQty] = useState("");
  const [unit, setUnit] = useState<string>(base === "g" ? "kg" : base === "ml" ? "L" : "each");
  const [price, setPrice] = useState("");
  const [supplier, setSupplier] = useState(ingredient.default_supplier_id ?? "");
  const [error, setError] = useState<SaveError | null>(null);
  const [saved, setSaved] = useState(false);
  const [pending, startTransition] = useTransition();

  const packQty = typedToBase(qty, unit, base);
  const cents = parseDollars(price);
  const per = packQty && cents !== null ? perUnit(cents, packQty, base) : null;

  function save(e: React.FormEvent) {
    e.preventDefault();
    if (!packQty || cents === null) return;
    startTransition(async () => {
      const failed = await addPrice(ingredient.id, { id, supplier_id: supplier || null, pack_qty: packQty, pack_price_cents: cents });
      if (failed) return setError(failed);
      setError(null);
      setSaved(true);
      setQty("");
      setPrice("");
      setId(uuidv7()); // the next price is a new one
      router.refresh();
    });
  }

  return (
    <form onSubmit={save} aria-labelledby="record-price" className="panel grid gap-4 p-5">
      <div>
        <h2 id="record-price" className="font-semibold">
          Record a price
        </h2>
        <p className="text-sm text-fg-muted">What you last paid for one pack of {ingredient.name}.</p>
      </div>
      <div className="grid gap-4 sm:grid-cols-3">
        <label className="grid gap-1.5 text-sm font-medium">
          Pack size
          <span className="flex gap-2">
            <input inputMode="decimal" className="field w-full min-w-0 tabular-nums" value={qty} onChange={(e) => (setQty(e.target.value), setSaved(false))} />
            <select aria-label="Pack measured in" className="field" value={unit} onChange={(e) => setUnit(e.target.value)}>
              {UNIT_CHOICES[base].map((u) => (
                <option key={u}>{u}</option>
              ))}
            </select>
          </span>
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Price of the pack
          <input inputMode="decimal" placeholder="$24.00" className="field tabular-nums" value={price} onChange={(e) => (setPrice(e.target.value), setSaved(false))} />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Bought from
          <select className="field" value={supplier} onChange={(e) => setSupplier(e.target.value)}>
            <option value="">None</option>
            {suppliers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="text-sm text-fg-muted" role="status">
        {saved ? "Saved. Dishes using this ingredient now cost it at this price." : per ? `That is ${money(per.cents)} per ${per.label}.` : "Enter the pack size and its price."}
      </p>
      {error && (
        <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
          {error.message}
        </p>
      )}
      <div>
        <button type="submit" disabled={pending || !packQty || cents === null} className="btn-primary">
          {pending ? "Saving…" : "Record price"}
        </button>
      </div>
    </form>
  );
}
