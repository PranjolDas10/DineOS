"use client";

import { useState, useTransition } from "react";
import Link from "@/components/link";
import { useRouter } from "next/navigation";
import { CircleAlert } from "lucide-react";

import { toast } from "@/components/toast";

import type { Schemas } from "@/lib/api";
import { money } from "@/lib/format";
import type { SaveError } from "@/lib/inventory";
import { friendly, typedToBase, UNIT_CHOICES, type Base } from "@/lib/recipe";
import { uuidv7 } from "@/lib/uuid";

import { saveRecipe, type Preview } from "./actions";
import type { Item } from "./item-picker";
import { blankLine, draftFrom, payloadOf, RecipeLines, type LineDraft } from "./recipe-lines";

type Recipe = Schemas["RecipeOut"];

const YIELDS: { id: Base; label: string }[] = [
  { id: "each", label: "Portions or pieces" },
  { id: "g", label: "Weight" },
  { id: "ml", label: "Liquid" },
];

/** Cost of one kg / L / each, from the server's cents per base unit. */
function perBase(perUnitCents: string, base: Base) {
  const cents = Number(perUnitCents) * (base === "each" ? 1 : 1000);
  return `${money(Math.round(cents))} per ${base === "g" ? "kg" : base === "ml" ? "L" : "each"}`;
}

/** Create or edit one recipe: what goes in, how much it makes, what it costs. Sub-recipes are
 * lines like any other (a gravy used by three dishes). The parent keys this by version, so a
 * Reload after a 412 remounts it with the other person's saved recipe. */
export function RecipeEditor({
  recipe,
  lines: saved,
  ingredients,
  recipes,
}: {
  recipe: Recipe | null;
  lines: { ingredient_id: string | null; sub_recipe_id: string | null; qty: string }[];
  ingredients: Schemas["IngredientOut"][];
  recipes: Recipe[];
}) {
  const router = useRouter();
  const [id] = useState(() => recipe?.id ?? uuidv7());
  const [version, setVersion] = useState<number | null>(recipe?.version ?? null);
  const [items, setItems] = useState<Item[]>(() => [
    // An archived ingredient stays pickable only where this recipe already uses it.
    ...ingredients.filter((i) => !i.archived_at || saved.some((l) => l.ingredient_id === i.id)).map((i) => ({ id: i.id, kind: "ingredient" as const, name: i.name, unit: i.base_unit })),
    ...recipes.filter((r) => r.id !== recipe?.id).map((r) => ({ id: r.id, kind: "recipe" as const, name: r.name, unit: r.yield_unit })),
  ]);
  const [name, setName] = useState(recipe?.name ?? "");
  const [base, setBase] = useState<Base>(recipe?.yield_unit ?? "each");
  const shown = recipe ? friendly(Number(recipe.yield_qty), recipe.yield_unit) : { text: "1", unit: "each" };
  const [yieldText, setYieldText] = useState(shown.text);
  const [yieldUnit, setYieldUnit] = useState(shown.unit);
  const [lines, setLines] = useState<LineDraft[]>(() => (saved.length ? saved.map((l) => draftFrom(l, items)) : [blankLine()]));
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState<SaveError | null>(null);
  const [pending, startTransition] = useTransition();

  const yieldQty = typedToBase(yieldText, yieldUnit, base);
  const payload = payloadOf(lines);
  const complete = Boolean(name.trim() && yieldQty && payload?.length);

  function save(e: React.FormEvent) {
    e.preventDefault();
    if (!complete || !payload || !yieldQty) return;
    startTransition(async () => {
      const result = await saveRecipe({ id, version, name: name.trim(), yieldQty, yieldUnit: base, lines: payload });
      if (result.ok) {
        toast(version === null ? "Recipe added" : "Recipe saved");
        return router.push("/recipes");
      }
      setError(result.error);
      if (result.version !== undefined) setVersion(result.version);
    });
  }

  return (
    <form onSubmit={save} className="grid gap-6">
      <section className="panel grid gap-5 p-6">
        <label className="grid gap-1.5 text-sm font-medium">
          Recipe name
          <input required className="field" value={name} maxLength={200} placeholder="Butter chicken gravy" onChange={(e) => setName(e.target.value)} />
        </label>
        <div className="grid gap-5 sm:grid-cols-2">
          <label className="grid gap-1.5 text-sm font-medium">
            This makes
            <span className="flex gap-2">
              <input inputMode="decimal" aria-label="Yield amount" className="field w-full min-w-0 tabular-nums" value={yieldText} onChange={(e) => setYieldText(e.target.value)} />
              <select aria-label="Yield unit" className="field" value={yieldUnit} onChange={(e) => setYieldUnit(e.target.value)}>
                {UNIT_CHOICES[base].map((u) => (
                  <option key={u}>{u}</option>
                ))}
              </select>
            </span>
            <span className="text-sm font-normal text-fg-muted">
              {recipe ? "What the lines below add up to. The kind of unit is fixed once other recipes use it." : "What one batch of the lines below makes: 1 portion, or 5 kg of gravy."}
            </span>
          </label>
          {!recipe && (
            <label className="grid gap-1.5 text-sm font-medium">
              Measured in
              <select
                className="field"
                value={base}
                disabled={version !== null} // already created (a first save half worked): its unit is fixed
                onChange={(e) => {
                  const next = e.target.value as Base;
                  setBase(next);
                  setYieldUnit(next === "g" ? "kg" : next === "ml" ? "L" : "each");
                }}
              >
                {YIELDS.map((y) => (
                  <option key={y.id} value={y.id}>
                    {y.label}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      </section>

      <section className="panel grid gap-4 p-6" aria-labelledby="lines-title">
        <div>
          <h2 id="lines-title" className="text-xl font-semibold">
            What goes in
          </h2>
          <p className="text-sm text-fg-muted">Type to find an ingredient or another recipe. Not on the list? Add it right there.</p>
        </div>
        <RecipeLines
          lines={lines}
          onChange={setLines}
          items={items}
          onItemCreated={(item) => setItems((all) => [...all, item])}
          recipeId={recipe?.id ?? null}
          yieldQty={yieldQty}
          perLabel={yieldQty ? `${yieldText} ${yieldUnit}` : "one batch"}
          onPreview={setPreview}
        />
        {preview?.ok && preview.perUnit !== null && <p className="text-sm text-fg-muted">That is {perBase(preview.perUnit, base)}.</p>}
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
        <Link href="/recipes" className="btn-secondary">
          Cancel
        </Link>
        <button type="submit" disabled={pending || !complete} className="btn-primary">
          {pending ? "Saving…" : recipe ? "Save recipe" : "Create recipe"}
        </button>
      </div>
    </form>
  );
}
