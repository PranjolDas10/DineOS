"use client";

import { useEffect, useMemo, useState, type Dispatch, type SetStateAction } from "react";
import { CircleAlert, Plus, X } from "lucide-react";

import { money } from "@/lib/format";
import { conversionHint, friendly, typedToBase, UNIT_CHOICES } from "@/lib/recipe";
import { uuidv7 } from "@/lib/uuid";

import { previewCost, type DraftLine, type Preview } from "./actions";
import { ItemPicker, type Item } from "./item-picker";
import { NewIngredient } from "./new-ingredient";

export type LineDraft = { key: string; item: Item | null; qty: string; unit: string };

export const blankLine = (): LineDraft => ({ key: uuidv7(), item: null, qty: "", unit: "g" });

/** A saved line as the editor shows it: 1500 g reads "1.5 kg". */
export function draftFrom(line: { ingredient_id: string | null; sub_recipe_id: string | null; qty: string }, items: Item[]): LineDraft {
  const item = items.find((i) => i.id === (line.ingredient_id ?? line.sub_recipe_id)) ?? null;
  if (!item) return { ...blankLine(), qty: line.qty };
  const shown = friendly(Number(line.qty), item.unit);
  return { key: uuidv7(), item, qty: shown.text, unit: shown.unit };
}

const isBlank = (l: LineDraft) => !l.item && l.qty.trim() === "";

/** The lines to save: every filled-in row, or null while one is half done (an item with no
 * amount, or an amount with no item). */
export function payloadOf(lines: LineDraft[]): DraftLine[] | null {
  const out: DraftLine[] = [];
  for (const l of lines.filter((x) => !isBlank(x))) {
    const qty = l.item && typedToBase(l.qty, l.unit, l.item.unit);
    if (!l.item || !qty) return null;
    const recipe = l.item.kind === "recipe";
    out.push({ ingredient_id: recipe ? null : l.item.id, sub_recipe_id: recipe ? l.item.id : null, qty });
  }
  return out;
}

/** The rows of a recipe, with the cost of each line and of the whole thing worked out by the
 * server as you type (it knows today's prices and every sub-recipe). `onPreview` hands the
 * result up so the page can show margin next to it. */
export function RecipeLines({
  lines,
  onChange,
  items,
  onItemCreated,
  recipeId,
  yieldQty,
  perLabel,
  onPreview,
}: {
  lines: LineDraft[];
  onChange: Dispatch<SetStateAction<LineDraft[]>>; // updater form: a slow "add ingredient" must not undo later typing
  items: Item[];
  onItemCreated: (item: Item) => void;
  recipeId: string | null;
  yieldQty: number | null;
  perLabel: string; // "plate" or the yield, for the cost sentence
  onPreview?: (p: Preview | null) => void;
}) {
  const [creating, setCreating] = useState<{ name: string; row: string } | null>(null);
  const payload = payloadOf(lines);
  const key = payload && yieldQty ? JSON.stringify([recipeId, yieldQty, payload]) : null;
  const [preview, setPreview] = useState<{ key: string; result: Preview } | null>(null);
  const current = preview && preview.key === key ? preview.result : null;

  useEffect(() => {
    if (!key || !payload?.length || !yieldQty) return;
    let live = true;
    const wait = setTimeout(async () => {
      const result = await previewCost(recipeId, yieldQty, payload);
      if (!live) return;
      setPreview({ key, result });
      onPreview?.(result);
    }, 350);
    return () => {
      live = false;
      clearTimeout(wait);
    };
    // payload is derived from key; key changes whenever it does
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => {
    if (!key || !payload?.length) onPreview?.(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  // Preview line costs line up with the filled-in rows, in order.
  const filled = lines.filter((l) => !isBlank(l));
  const costOf = (l: LineDraft) => (current?.ok ? current.lineCosts[filled.indexOf(l)] : undefined);

  const set = (key: string, patch: Partial<LineDraft>) => onChange((all) => all.map((l) => (l.key === key ? { ...l, ...patch } : l)));
  const nameFor = useMemo(() => new Map(items.map((i) => [i.id, i.name])), [items]);

  return (
    <div className="grid gap-3">
      <ul className="grid gap-3">
        {lines.map((line, i) => {
          const base = line.item?.unit ?? "g";
          const hint = line.item ? conversionHint(line.qty, line.unit, base) : null;
          const cost = costOf(line);
          return (
            <li key={line.key} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-2 gap-y-1 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)_7rem_2rem] sm:items-start">
              <ItemPicker
                label={`Ingredient ${i + 1}`}
                items={items}
                selected={line.item}
                onPick={(item) => set(line.key, { item, unit: item.unit === line.item?.unit ? line.unit : item.unit })}
                onCreate={(name) => setCreating({ name, row: line.key })}
              />
              <button
                type="button"
                aria-label={`Remove ingredient ${i + 1}${line.item ? `, ${line.item.name}` : ""}`}
                onClick={() => onChange((all) => (all.length > 1 ? all.filter((l) => l.key !== line.key) : [blankLine()]))}
                className="grid size-10 cursor-pointer place-items-center rounded-md text-fg-muted transition-colors hover:bg-surface-sunken hover:text-fg sm:col-start-4 sm:row-start-1"
              >
                <X aria-hidden className="size-4" />
              </button>
              <input
                aria-label={`Amount ${i + 1}`}
                inputMode="decimal"
                placeholder="Amount"
                className="field min-w-0 tabular-nums"
                value={line.qty}
                onChange={(e) => set(line.key, { qty: e.target.value })}
              />
              <select aria-label={`Unit ${i + 1}`} className="field" value={line.unit} onChange={(e) => set(line.key, { unit: e.target.value })}>
                {UNIT_CHOICES[base].map((u) => (
                  <option key={u}>{u}</option>
                ))}
              </select>
              <p className="col-span-2 min-h-5 text-sm text-fg-muted tabular-nums sm:col-span-4 sm:pl-1" aria-live="polite">
                {[
                  hint,
                  line.item?.kind === "recipe" ? `${line.item.name} is a sub-recipe` : null,
                  cost === undefined ? null : cost === null ? "No price yet" : cost === 0 ? "under 1¢" : money(cost),
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </p>
            </li>
          );
        })}
      </ul>
      <button type="button" onClick={() => onChange((all) => [...all, blankLine()])} className="btn-secondary justify-self-start">
        <Plus aria-hidden className="size-4" />
        Add a line
      </button>

      {current && !current.ok && (
        <p role="alert" className="flex gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
          {current.message}
        </p>
      )}
      {current?.ok && (
        <p className="rounded-md bg-surface-sunken p-3" aria-live="polite">
          {current.total === null ? (
            <>
              <span className="font-medium">Cost unknown yet.</span>{" "}
              <span className="text-fg-muted">
                No price for {current.unpriced.map((id) => nameFor.get(id) ?? "an ingredient").join(", ")}. Scan a receipt that includes {current.unpriced.length === 1 ? "it" : "them"}, or add a price on the ingredient.
              </span>
            </>
          ) : (
            <>
              <span className="font-medium">Costs {money(current.total)}</span> <span className="text-fg-muted">for {perLabel}.</span>
            </>
          )}
        </p>
      )}

      {creating && (
        <NewIngredient
          name={creating.name}
          onClose={() => setCreating(null)}
          onCreated={(item) => {
            onItemCreated(item);
            set(creating.row, { item, unit: item.unit });
          }}
        />
      )}
    </div>
  );
}
