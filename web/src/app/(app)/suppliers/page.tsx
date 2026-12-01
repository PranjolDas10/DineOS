import type { Metadata } from "next";

import { api, must } from "@/lib/api";
import { SupplierList } from "./supplier-list";

export const metadata: Metadata = { title: "Suppliers" };

// Owner at night: who to call, who supplies what. Edits are owner/manager only (the API enforces it).
export default async function SuppliersPage() {
  const client = await api();
  const [suppliers, ingredients] = await Promise.all([
    client.GET("/v1/suppliers", { params: { query: { limit: 200, include_archived: true } } }).then(must),
    client.GET("/v1/ingredients", { params: { query: { limit: 200 } } }).then(must),
  ]);
  const counts: Record<string, number> = {};
  for (const i of ingredients.items) if (i.default_supplier_id) counts[i.default_supplier_id] = (counts[i.default_supplier_id] ?? 0) + 1;

  return (
    <div className="rise mx-auto grid max-w-6xl gap-6 [&>*]:min-w-0">
      <div>
        <h1 className="text-2xl font-semibold">Suppliers</h1>
        <p className="max-w-[65ch] text-fg-muted">Who you order from, and the person to call. Purchase orders are grouped by these suppliers.</p>
      </div>
      <SupplierList suppliers={suppliers.items} counts={counts} />
    </div>
  );
}
