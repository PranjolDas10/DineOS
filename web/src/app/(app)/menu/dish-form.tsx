"use client";

import { useState, useTransition } from "react";
import Link from "@/components/link";
import { useRouter } from "next/navigation";
import { CircleAlert } from "lucide-react";

import { toast } from "@/components/toast";

import type { Schemas } from "@/lib/api";
import { money, parseDollars } from "@/lib/format";
import type { SaveError } from "@/lib/inventory";
import { friendly, typedToBase, UNIT_CHOICES } from "@/lib/recipe";
import { uuidv7 } from "@/lib/uuid";

import { saveRecipe, type Preview } from "../recipes/actions";
import type { Item } from "../recipes/item-picker";
import { blankLine, payloadOf, RecipeLines, type LineDraft } from "../recipes/recipe-lines";
import { createDish, updateDish } from "./actions";

type Dish = Schemas["MenuItemOut"];
const NEW = "new";

/** Create or edit a dish: name, price, category and its recipe. A dish can use a recipe you
 * already have, or you write one right here ("new"), which is the fast way to cost a first dish.
 * The parent keys this by version, so Reload after a 412 remounts it with the saved dish. */
export function DishForm({
  dish,
  ingredients,
  recipes,
  categories,
}: {
  dish: Dish | null;
  ingredients: Schemas["IngredientOut"][];
  recipes: Schemas["RecipeOut"][];
  categories: string[];
}) {
  const router = useRouter();
  const [id] = useState(() => dish?.id ?? uuidv7());
  const [plateId] = useState(uuidv7); // the recipe written here, if any: one id, so retries make one
  const [plateVersion, setPlateVersion] = useState<number | null>(null);
  const [name, setName] = useState(dish?.name ?? "");
  const [price, setPrice] = useState(dish ? (dish.price_cents / 100).toFixed(2) : "");
  const [category, setCategory] = useState(dish?.category ?? "");
  const [recipeId, setRecipeId] = useState(dish?.recipe_id ?? "");
  const linked = recipes.find((r) => r.id === recipeId);
  const shown = dish && linked ? friendly(Number(dish.portion_qty), linked.yield_unit) : null;
  const [portion, setPortion] = useState(shown?.text ?? "");
  const [portionUnit, setPortionUnit] = useState(shown?.unit ?? "each");
  const [lines, setLines] = useState<LineDraft[]>([blankLine()]);
  const [items, setItems] = useState<Item[]>(() => [
    ...ingredients.filter((i) => !i.archived_at).map((i) => ({ id: i.id, kind: "ingredient" as const, name: i.name, unit: i.base_unit })),
    ...recipes.map((r) => ({ id: r.id, kind: "recipe" as const, name: r.name, unit: r.yield_unit })),
  ]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<SaveError | null>(null);
  const [pending, startTransition] = useTransition();

  const cents = parseDollars(price);
  const writing = recipeId === NEW;
  const portionQty = writing ? 1 : linked ? (linked.yield_unit === "each" && portion === "" ? 1 : typedToBase(portion, portionUnit, linked.yield_unit)) : 1;
  const plate = writing ? payloadOf(lines) : [];
  const valid = Boolean(name.trim()) && cents !== null && portionQty !== null && (!writing || (plate?.length ?? 0) > 0);
  const margin = writing && preview?.ok && preview.total !== null && cents !== null ? cents - preview.total : null;

  function save(e: React.FormEvent) {
    e.preventDefault();
    if (!valid || cents === null || portionQty === null) return;
    startTransition(async () => {
      let recipe: string | null = recipeId && !writing ? recipeId : null;
      if (writing && plate) {
        const made = await saveRecipe({ id: plateId, version: plateVersion, name: name.trim(), yieldQty: 1, yieldUnit: "each", lines: plate });
        if (!made.ok) {
          if (made.version !== undefined) setPlateVersion(made.version);
          return setError(made.error);
        }
        recipe = made.id;
      }
      const fields = { name: name.trim(), price_cents: cents, category: category.trim() || null, recipe_id: recipe, portion_qty: portionQty };
      const failed = await (dish ? updateDish(dish.id, dish.version, fields) : createDish(id, fields));
      if (failed) return setError(failed);
      toast(dish ? "Dish saved" : `${fields.name} added to the menu`);
      router.push(dish ? `/menu/${dish.id}` : "/menu");
    });
  }

  return (
    <form onSubmit={save} className="grid gap-6">
      <section className="panel grid gap-5 p-6">
        <label className="grid gap-1.5 text-sm font-medium">
          Dish name
          <input required className="field" value={name} maxLength={200} placeholder="Butter chicken" onChange={(e) => setName(e.target.value)} />
        </label>
        <div className="grid gap-5 sm:grid-cols-2">
          <label className="grid gap-1.5 text-sm font-medium">
            Menu price
            <input
              required
              inputMode="decimal"
              placeholder="$18.50"
              className="field tabular-nums"
              value={price}
              aria-invalid={price !== "" && cents === null}
              aria-describedby={price !== "" && cents === null ? "price-error" : undefined}
              onChange={(e) => setPrice(e.target.value)}
            />
            {price !== "" && cents === null && (
              <span id="price-error" className="text-sm font-normal text-danger">
                Enter dollars and cents, like 18.50.
              </span>
            )}
          </label>
          <label className="grid gap-1.5 text-sm font-medium">
            Category <span className="font-normal text-fg-muted">(optional)</span>
            <input className="field" list="categories" placeholder="Mains, Drinks" value={category} maxLength={50} autoComplete="off" onChange={(e) => setCategory(e.target.value)} />
            <datalist id="categories">
              {categories.map((c) => (
                <option key={c} value={c} />
              ))}
            </datalist>
          </label>
        </div>
      </section>

      <section className="panel grid gap-5 p-6" aria-labelledby="recipe-title">
        <div>
          <h2 id="recipe-title" className="text-xl font-semibold">
            Recipe
          </h2>
          <p className="text-sm text-fg-muted">What goes into the dish. It is how DineOS knows what a plate costs to make.</p>
        </div>
        <label className="grid gap-1.5 text-sm font-medium">
          Recipe for this dish
          <select
            className="field"
            value={recipeId}
            onChange={(e) => {
              setRecipeId(e.target.value);
              setPortion(""); // a portion is measured in the recipe's own unit
              setPortionUnit(recipes.find((r) => r.id === e.target.value)?.yield_unit ?? "each");
            }}
          >
            <option value="">No recipe yet</option>
            <option value={NEW}>Write a new recipe for this dish</option>
            {recipes.length > 0 && (
              <optgroup label="Use a recipe you already have">
                {recipes
                  .toSorted((a, b) => a.name.localeCompare(b.name))
                  .map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name}
                    </option>
                  ))}
              </optgroup>
            )}
          </select>
        </label>

        {linked && (linked.yield_unit !== "each" || Number(linked.yield_qty) !== 1) && (
          <div className="grid gap-1.5 text-sm font-medium">
            <label htmlFor="portion">One dish uses</label>
            <span className="flex gap-2 sm:max-w-xs">
              <input
                id="portion"
                inputMode="decimal"
                className="field w-full min-w-0 tabular-nums"
                value={portion}
                placeholder={linked.yield_unit === "each" ? "1" : ""}
                onChange={(e) => setPortion(e.target.value)}
              />
              <select aria-label="Portion unit" className="field" value={portionUnit} onChange={(e) => setPortionUnit(e.target.value)}>
                {UNIT_CHOICES[linked.yield_unit].map((u) => (
                  <option key={u}>{u}</option>
                ))}
              </select>
            </span>
            <span className="text-sm font-normal text-fg-muted">
              of {linked.name}, which makes {friendly(Number(linked.yield_qty), linked.yield_unit).text} {friendly(Number(linked.yield_qty), linked.yield_unit).unit}.
            </span>
          </div>
        )}
        {linked && (
          <p className="text-sm">
            <Link href={`/recipes/${linked.id}`} className="link">
              Open the recipe
            </Link>
          </p>
        )}

        {writing && (
          <div className="grid gap-4">
            <RecipeLines
              lines={lines}
              onChange={setLines}
              items={items}
              onItemCreated={(item) => setItems((all) => [...all, item])}
              recipeId={null}
              yieldQty={1}
              perLabel="one plate"
              onPreview={setPreview}
            />
            {margin !== null && (
              <p className="text-sm text-fg-muted">
                At {money(cents ?? 0)} you keep {money(margin)} a plate.
              </p>
            )}
          </div>
        )}
      </section>

      {error && (
        <div role="alert" className="grid gap-2 rounded-md bg-danger-bg p-3 text-danger">
          <p className="flex gap-2">
            <CircleAlert aria-hidden className="mt-0.5 size-5 shrink-0" />
            {error.message}
          </p>
          {error.conflict && (
            <button type="button" onClick={() => router.refresh()} className="btn-secondary justify-self-start">
              Reload
            </button>
          )}
        </div>
      )}
      <div className="flex flex-wrap justify-end gap-3">
        <Link href={dish ? `/menu/${dish.id}` : "/menu"} className="btn-secondary">
          Cancel
        </Link>
        <button type="submit" disabled={pending || !valid} className="btn-primary">
          {pending ? "Saving…" : dish ? "Save dish" : "Add dish"}
        </button>
      </div>
    </form>
  );
}
