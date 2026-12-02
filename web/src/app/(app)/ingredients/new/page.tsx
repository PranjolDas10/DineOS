import type { Metadata } from "next";
import Link from "@/components/link";

import { api, must } from "@/lib/api";
import { IngredientForm } from "../ingredient-form";

export const metadata: Metadata = { title: "New ingredient" };

export default async function NewIngredientPage() {
  const suppliers = await (await api()).GET("/v1/suppliers", { params: { query: { limit: 200 } } }).then(must);
  return (
    <div className="mx-auto grid max-w-2xl gap-6 [&>*]:min-w-0">
      <div>
        <Link href="/ingredients" className="link text-sm">
          Ingredients
        </Link>
        <h1 className="text-2xl font-semibold">New ingredient</h1>
      </div>
      <IngredientForm ingredient={null} suppliers={suppliers.items} />
    </div>
  );
}
