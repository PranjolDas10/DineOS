import type { Metadata } from "next";
import Link from "@/components/link";
import { Archive, Plus, Salad } from "lucide-react";

import { api, must } from "@/lib/api";
import { quantity } from "@/lib/format";
import { AREAS, areaLabel } from "@/lib/inventory";

export const metadata: Metadata = { title: "Ingredients" };

const one = (v: string | string[] | undefined) => (typeof v === "string" ? v : undefined);

// Owner at night: the catalogue behind recipes, stock and purchase orders. Par and reorder point
// decide what shows as low; the area decides where the phone's Count tab files it.
export default async function IngredientsPage({ searchParams }: PageProps<"/ingredients">) {
  const params = await searchParams;
  const area = AREAS.find((a) => a.id === one(params.area));
  const client = await api();
  const [all, suppliers] = await Promise.all([
    client.GET("/v1/ingredients", { params: { query: { limit: 200, include_archived: true } } }).then(must),
    client.GET("/v1/suppliers", { params: { query: { limit: 200, include_archived: true } } }).then(must),
  ]);
  const supplierName = new Map(suppliers.items.map((s) => [s.id, s.name]));
  const live = all.items.filter((i) => !i.archived_at).sort((a, b) => a.name.localeCompare(b.name));
  const archived = all.items.filter((i) => i.archived_at).sort((a, b) => a.name.localeCompare(b.name));
  const shown = area ? live.filter((i) => i.storage_area === area.id) : live;
  const inArea = (id: string) => live.filter((i) => i.storage_area === id).length;
  const unset = live.filter((i) => i.par_level === null).length;

  return (
    <div className="mx-auto grid max-w-6xl gap-6 [&>*]:min-w-0">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Ingredients</h1>
          <p className="max-w-[65ch] text-fg-muted">
            {live.length === 0
              ? "What recipes, stock and purchase orders are built from."
              : unset === 0
                ? `${live.length} ingredients, all with a par level.`
                : `${live.length} ingredients. ${unset} ${unset === 1 ? "has" : "have"} no par level, so ${unset === 1 ? "it never shows" : "they never show"} as low.`}
          </p>
        </div>
        <Link href="/ingredients/new" className="btn-primary min-h-9 text-sm">
          <Plus aria-hidden className="size-4" />
          New ingredient
        </Link>
      </div>

      {live.length === 0 && archived.length === 0 ? (
        <section className="panel grid justify-items-center gap-2 p-10 text-center">
          <Salad aria-hidden className="size-6 text-fg-muted" />
          <h2 className="font-semibold">No ingredients yet</h2>
          <p className="max-w-[45ch] text-fg-muted">Add the ones your dishes use. Ingredients you add while writing a recipe land here too, and so do receipts you check.</p>
          <Link href="/ingredients/new" className="btn-primary">
            Add your first ingredient
          </Link>
        </section>
      ) : (
        <>
          <nav aria-label="Storage area" className="flex flex-wrap gap-1.5 rounded-md border border-line bg-surface p-0.5 justify-self-start">
            {[{ id: undefined, label: "All", n: live.length }, ...AREAS.map((a) => ({ id: a.id as string | undefined, label: a.label, n: inArea(a.id) }))].map((f) => (
              <Link
                key={f.label}
                href={f.id ? `/ingredients?area=${f.id}` : "/ingredients"}
                aria-current={f.id === area?.id ? "page" : undefined}
                className="flex min-h-8 items-center gap-1.5 rounded-sm px-3 text-sm font-medium text-fg-muted transition-colors hover:text-fg aria-[current=page]:bg-surface-sunken aria-[current=page]:text-fg"
              >
                {f.label}
                <span className="tabular-nums text-fg-muted">{f.n}</span>
              </Link>
            ))}
          </nav>

          <section aria-labelledby="list" className="panel overflow-hidden">
            <h2 id="list" className="sr-only">
              {area ? `${area.label} ingredients` : "All ingredients"}
            </h2>
            {shown.length === 0 ? (
              <p className="p-8 text-center text-fg-muted">Nothing is kept in {area?.label.toLowerCase() ?? "any area"} yet. Open an ingredient to move it here.</p>
            ) : (
              <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Ingredient table">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Ingredient</th>
                      <th scope="col">Area</th>
                      <th scope="col" className="num">Par</th>
                      <th scope="col" className="num">Reorder at</th>
                      <th scope="col">Supplier</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((i) => (
                      <tr key={i.id}>
                        <th scope="row">
                          <Link href={`/ingredients/${i.id}`} className="link">
                            {i.name}
                          </Link>
                        </th>
                        <td>{areaLabel(i.storage_area)}</td>
                        <td className="num">{i.par_level === null ? <span className="text-fg-muted">Not set</span> : quantity(i.par_level, i.base_unit)}</td>
                        <td className="num">{i.reorder_point === null ? <span className="text-fg-muted">Not set</span> : quantity(i.reorder_point, i.base_unit)}</td>
                        <td>{i.default_supplier_id ? (supplierName.get(i.default_supplier_id) ?? "Unknown") : <span className="text-fg-muted">None</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {archived.length > 0 && (
            <section aria-labelledby="archived" className="panel overflow-hidden">
              <h2 id="archived" className="px-5 pt-4 text-sm font-medium text-fg-muted">
                Archived
              </h2>
              <ul className="divide-y divide-line">
                {archived.map((i) => (
                  <li key={i.id} className="px-5 py-3">
                    <Link href={`/ingredients/${i.id}`} className="link inline-flex items-center gap-2 text-fg-muted">
                      <Archive aria-hidden className="size-4" />
                      {i.name}
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}
