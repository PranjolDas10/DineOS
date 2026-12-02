"use client";

import { useEffect, useRef, useState, useTransition } from "react";
import { createPortal } from "react-dom";
import { CircleAlert } from "lucide-react";

import { parseDollars } from "@/lib/format";
import type { SaveError } from "@/lib/inventory";
import { typedToBase, UNIT_CHOICES, type Base } from "@/lib/recipe";
import { uuidv7 } from "@/lib/uuid";

import { createIngredientHere } from "./actions";
import type { Item } from "./item-picker";

const BASES: { id: Base; label: string }[] = [
  { id: "g", label: "Weight (grams, kg, lb)" },
  { id: "ml", label: "Liquid (ml, litres)" },
  { id: "each", label: "Counted (eggs, naan)" },
];

/** Make an ingredient without leaving the recipe. The price is optional but it is what lets the
 * recipe show a cost, so it is asked for here: "I paid $24 for 10 kg". */
export function NewIngredient({ name: first, onCreated, onClose }: { name: string; onCreated: (item: Item) => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []);

  const [id] = useState(uuidv7); // one id per dialog: pressing Add twice, or retrying, makes one ingredient
  const [priceId] = useState(uuidv7);
  const [name, setName] = useState(first);
  const [base, setBase] = useState<Base>("g");
  const [packQty, setPackQty] = useState("");
  const [packUnit, setPackUnit] = useState("kg");
  const [packPrice, setPackPrice] = useState("");
  const [error, setError] = useState<SaveError | null>(null);
  const [pending, startTransition] = useTransition();

  const qty = typedToBase(packQty, packUnit, base);
  const cents = parseDollars(packPrice);
  const asked = packQty.trim() !== "" || packPrice.trim() !== "";
  const priceOk = !asked || (qty !== null && cents !== null);

  function chooseBase(next: Base) {
    setBase(next);
    setPackUnit(next === "g" ? "kg" : next === "ml" ? "L" : "each");
  }
  function add(e: React.FormEvent) {
    e.preventDefault();
    e.stopPropagation();
    startTransition(async () => {
      const result = await createIngredientHere({
        id,
        name: name.trim(),
        base_unit: base,
        price: asked && qty !== null && cents !== null ? { id: priceId, pack_qty: qty, pack_price_cents: cents } : null,
      });
      if (!result.ok) return setError(result.error);
      onCreated({ id, kind: "ingredient", name: name.trim(), unit: base });
      dialog.current?.close();
    });
  }

  // In the body, not inside the recipe's form: a form can't sit inside a form.
  return createPortal(
    <dialog
      ref={dialog}
      onClose={onClose}
      aria-labelledby="new-ingredient-title"
      className="m-auto max-h-[calc(100dvh-2rem)] w-[min(30rem,calc(100vw-2rem))] rounded-lg border border-line bg-surface p-0 text-fg shadow-pop"
    >
      <form onSubmit={add} className="grid gap-5 p-6">
        <h2 id="new-ingredient-title" className="text-xl font-semibold">
          New ingredient
        </h2>
        <label className="grid gap-1.5 text-sm font-medium">
          Name
          <input required className="field" value={name} maxLength={200} autoComplete="off" onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          How you measure it
          <select className="field" value={base} onChange={(e) => chooseBase(e.target.value as Base)}>
            {BASES.map((b) => (
              <option key={b.id} value={b.id}>
                {b.label}
              </option>
            ))}
          </select>
        </label>

        <fieldset className="grid gap-3 rounded-md border border-line p-4">
          <legend className="px-1 text-sm font-medium">What you last paid (optional)</legend>
          <div className="grid grid-cols-[1fr_auto_1fr] items-end gap-2 max-sm:grid-cols-1">
            <label className="grid gap-1.5 text-sm font-medium">
              Pack size
              <span className="flex gap-2">
                <input inputMode="decimal" className="field w-full min-w-0 tabular-nums" value={packQty} onChange={(e) => setPackQty(e.target.value)} />
                <select aria-label="Pack unit" className="field" value={packUnit} onChange={(e) => setPackUnit(e.target.value)}>
                  {UNIT_CHOICES[base].map((u) => (
                    <option key={u}>{u}</option>
                  ))}
                </select>
              </span>
            </label>
            <span aria-hidden className="pb-2 text-fg-muted max-sm:hidden">
              for
            </span>
            <label className="grid gap-1.5 text-sm font-medium">
              Price of the pack
              <input inputMode="decimal" placeholder="$" className="field min-w-0 tabular-nums" value={packPrice} onChange={(e) => setPackPrice(e.target.value)} />
            </label>
          </div>
          <p className="text-sm text-fg-muted">
            {asked && !priceOk
              ? "Enter both the pack size and its price, like 10 kg for $24.00, or leave both empty."
              : "Without a price, dishes using this ingredient show their cost as unknown. A scanned receipt fills it in later."}
          </p>
        </fieldset>

        {error && (
          <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
            <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
            {error.message}
          </p>
        )}
        <div className="flex justify-end gap-3">
          <button type="button" onClick={() => dialog.current?.close()} className="btn-secondary">
            Cancel
          </button>
          <button type="submit" disabled={pending || !name.trim() || !priceOk} className="btn-primary">
            {pending ? "Adding…" : "Add ingredient"}
          </button>
        </div>
      </form>
    </dialog>,
    document.body,
  );
}
