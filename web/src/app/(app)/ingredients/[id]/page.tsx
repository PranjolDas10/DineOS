import type { Metadata } from "next";
import Link from "@/components/link";
import { notFound } from "next/navigation";

import { api, must } from "@/lib/api";
import { money, quantity } from "@/lib/format";
import { perUnit } from "@/lib/inventory";
import { IngredientForm } from "../ingredient-form";
import { PriceForm } from "../price-form";

export const metadata: Metadata = { title: "Ingredient" };

const SHOWN = 12;

// Edit one ingredient, and read what suppliers charged for it. Prices are never edited here:
// each one is a line on a checked receipt, so history stays a record of what was paid.
export default async function IngredientPage({ params }: PageProps<"/ingredients/[id]">) {
  const { id } = await params;
  const client = await api();
  const found = await client.GET("/v1/ingredients/{ingredient_id}", { params: { path: { ingredient_id: id } } });
  if (found.response.status === 404 || found.response.status === 422) notFound();
  const ingredient = must(found);
  const [suppliers, prices] = await Promise.all([
    client.GET("/v1/suppliers", { params: { query: { limit: 200, include_archived: true } } }).then(must),
    client.GET("/v1/ingredients/{ingredient_id}/prices", { params: { path: { ingredient_id: id }, query: { limit: 200 } } }).then(must),
  ]);
  const supplierName = new Map(suppliers.items.map((s) => [s.id, s.name]));
  // Newest first: the API pages in creation order, but a backdated receipt is older than its row.
  const history = [...prices.items].sort((a, b) => Date.parse(b.observed_at) - Date.parse(a.observed_at));
  const day = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
  const pickable = suppliers.items.filter((s) => !s.archived_at || s.id === ingredient.default_supplier_id);

  return (
    <div className="mx-auto grid max-w-2xl gap-6 [&>*]:min-w-0">
      <div>
        <Link href="/ingredients" className="link text-sm">
          Ingredients
        </Link>
        <h1 className="text-2xl font-semibold">{ingredient.name}</h1>
      </div>
      <IngredientForm key={ingredient.version} ingredient={ingredient} suppliers={pickable} />

      <section aria-labelledby="prices" className="panel overflow-hidden">
        <div className="border-b border-line px-5 py-4">
          <h2 id="prices" className="font-semibold">
            Price history
          </h2>
          <p className="text-sm text-fg-muted">
            Added when a receipt is checked, or when you record one below.{" "}
            <Link href="/receipts" className="link">
              Open receipts
            </Link>
          </p>
        </div>
        {history.length === 0 ? (
          <p className="p-8 text-center text-fg-muted">No price yet, so dishes using {ingredient.name} can&apos;t show a cost. Record one below, or check a receipt that lists it.</p>
        ) : (
          <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Price table">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Date</th>
                  <th scope="col">Supplier</th>
                  <th scope="col" className="num">Pack</th>
                  <th scope="col" className="num">Price</th>
                  <th scope="col" className="num">Per {perUnit(1, 1, ingredient.base_unit).label}</th>
                </tr>
              </thead>
              <tbody>
                {history.slice(0, SHOWN).map((p) => (
                  <tr key={p.id}>
                    <th scope="row">{day.format(new Date(p.observed_at))}</th>
                    <td>{p.supplier_id ? (supplierName.get(p.supplier_id) ?? "Unknown") : <span className="text-fg-muted">None</span>}</td>
                    <td className="num">{quantity(p.pack_qty, ingredient.base_unit)}</td>
                    <td className="num">{money(p.pack_price_cents)}</td>
                    <td className="num">{money(perUnit(p.pack_price_cents, Number(p.pack_qty), ingredient.base_unit).cents)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {history.length > SHOWN && <p className="border-t border-line px-5 py-3 text-sm text-fg-muted">Showing the latest {SHOWN} of {history.length} prices.</p>}
      </section>
      {!ingredient.archived_at && <PriceForm ingredient={ingredient} suppliers={pickable} />}
    </div>
  );
}
