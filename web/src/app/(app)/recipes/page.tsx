import type { Metadata } from "next";
import Link from "@/components/link";
import { BookOpen, Plus } from "lucide-react";

import { loadCatalog } from "@/lib/catalog";
import { api, must } from "@/lib/api";
import { quantity } from "@/lib/format";

export const metadata: Metadata = { title: "Recipes" };

// Owner at night: what each recipe makes, and which dishes (and other recipes) depend on it.
export default async function RecipesPage() {
  const client = await api();
  const [{ recipes }, dishes] = await Promise.all([loadCatalog(), client.GET("/v1/menu-items", { params: { query: { limit: 200 } } }).then(must)]);
  const used = new Map<string, string[]>();
  for (const d of dishes.items) if (d.recipe_id) used.set(d.recipe_id, [...(used.get(d.recipe_id) ?? []), d.name]);
  const rows = recipes.toSorted((a, b) => a.name.localeCompare(b.name));

  return (
    <div className="mx-auto grid max-w-6xl gap-6 [&>*]:min-w-0">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Recipes</h1>
          <p className="max-w-[65ch] text-fg-muted">What goes into each dish, and the sauces and bases several dishes share. Costs follow today&apos;s ingredient prices.</p>
        </div>
        <Link href="/recipes/new" className="btn-primary min-h-9 text-sm">
          <Plus aria-hidden className="size-4" />
          New recipe
        </Link>
      </div>

      {rows.length === 0 ? (
        <section className="panel grid justify-items-center gap-3 p-10 text-center">
          <BookOpen aria-hidden className="size-6 text-fg-muted" />
          <h2 className="font-semibold">No recipes yet</h2>
          <p className="max-w-[45ch] text-fg-muted">Start with your best seller: list what goes in, and the cost appears as you type.</p>
          <Link href="/recipes/new" className="btn-primary">
            Write the first recipe
          </Link>
        </section>
      ) : (
        <section aria-labelledby="list" className="panel overflow-hidden">
          <h2 id="list" className="sr-only">
            All recipes
          </h2>
          <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Recipe table">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Recipe</th>
                  <th scope="col" className="num">Makes</th>
                  <th scope="col">Used by</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <th scope="row">
                      <Link href={`/recipes/${r.id}`} className="link">
                        {r.name}
                      </Link>
                    </th>
                    <td className="num">{quantity(r.yield_qty, r.yield_unit)}</td>
                    <td>{used.get(r.id)?.join(", ") ?? <span className="text-fg-muted">No dish yet</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
